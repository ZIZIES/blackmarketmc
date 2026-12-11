package blackmarket;

import io.papermc.paper.registry.RegistryAccess;
import io.papermc.paper.registry.RegistryKey;
import net.milkbowl.vault.economy.Economy;
import net.milkbowl.vault.economy.EconomyResponse;
import org.bukkit.Bukkit;
import org.bukkit.Chunk;
import org.bukkit.Location;
import org.bukkit.Material;
import org.bukkit.NamespacedKey;
import org.bukkit.OfflinePlayer;
import org.bukkit.World;
import org.bukkit.block.Block;
import org.bukkit.block.BlockFace;
import org.bukkit.block.BlockState;
import org.bukkit.block.Chest;
import org.bukkit.block.Container;
import org.bukkit.command.CommandSender;
import org.bukkit.entity.Entity;
import org.bukkit.entity.minecart.StorageMinecart;
import org.bukkit.generator.structure.GeneratedStructure;
import org.bukkit.generator.structure.Structure;
import org.bukkit.generator.structure.StructurePiece;
import org.bukkit.inventory.Inventory;
import org.bukkit.inventory.ItemStack;
import org.bukkit.loot.Lootable;
import org.bukkit.scheduler.BukkitRunnable;
import org.bukkit.util.BoundingBox;
import org.bukkit.util.StructureSearchResult;
import org.bukkit.util.Vector;

import java.security.SecureRandom;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.Comparator;
import java.util.Deque;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Random;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.CompletableFuture;
import java.util.function.Predicate;
import java.util.logging.Level;
import net.kyori.adventure.text.Component;
import net.kyori.adventure.text.format.NamedTextColor;

/**
 * Order pipeline. Every step runs on the main thread; the only async part is Paper loading /
 * generating chunks, and its futures complete back on the main thread.
 *
 * <pre>
 *  pick search center ─> source.locate()      (main, locateNearestStructure or a chunk square)
 *                    ─> load + ticket chunks   (async gen, tickets keep them loaded)
 *                    ─> wait entities loaded   (minecarts live in entity chunks)
 *                    ─> site.collect()         (find fresh/empty containers + spare spots)
 *                    ─> withdraw money         (first time money moves; nothing before this charges)
 *                    ─> fill, DM coords, release tickets
 * </pre>
 * collect, withdraw and fill run in one main-thread task, so nothing changes in between.
 */
final class Delivery {

    static final int CHEST_SIZE = 27;

    private final BlackMarket plugin;
    private final Random rng = new Random();
    /** lootbox rolls: players are paying for these odds, so no guessable seed */
    private final Random lootRng = new SecureRandom();
    private final Map<Long, Integer> ticketRefs = new HashMap<>();
    private final Set<UUID> inFlight = new HashSet<>();
    /** recent stash spots (x, z), so two orders to the same area don't land next to each other */
    private final Deque<int[]> recent = new ArrayDeque<>();
    private List<Source> sources = List.of();
    private int running;

    Delivery(BlackMarket plugin) {
        this.plugin = plugin;
    }

    boolean busy(UUID player) { return inFlight.contains(player); }

    boolean full() { return running >= plugin.settings().maxConcurrent(); }

    void remember(int x, int z) {
        recent.addLast(new int[]{x, z});
        while (recent.size() > 1000) recent.removeFirst();
    }

    /** true if a stash was dropped within stash-spacing blocks of l */
    private boolean taken(Location l) {
        long s = plugin.settings().stashSpacing();
        if (s <= 0) return false;
        for (int[] r : recent) {
            long dx = r[0] - l.getBlockX(), dz = r[1] - l.getBlockZ();
            if (dx * dx + dz * dz < s * s) return true;
        }
        return false;
    }

    /** (re)read sources from config. "dungeon" or any structure key like minecraft:mineshaft */
    void reload(Settings s) {
        List<Source> out = new ArrayList<>();
        for (String name : s.sources()) {
            String n = name.trim().toLowerCase(Locale.ROOT);
            if (n.equals("dungeon")) {
                out.add(new DungeonSource());
                continue;
            }
            NamespacedKey key = NamespacedKey.fromString(n);
            Structure st = key == null ? null : RegistryAccess.registryAccess().getRegistry(RegistryKey.STRUCTURE).get(key);
            if (st == null) {
                plugin.getLogger().warning("config sources: unknown structure '" + name + "', skipped");
                continue;
            }
            out.add(new StructureSource(st, key.getKey().replace('_', ' ')));
        }
        if (out.isEmpty()) plugin.getLogger().severe("config sources: nothing usable, deliveries will fail");
        sources = List.copyOf(out);
    }

    // ------------------------------------------------------------------ job

    private static final class Job {
        final String id;
        final UUID buyer;               // null = /bm test (no money, report to the admin)
        final CommandSender admin;
        final Quote quote;
        final World world;
        final Box box;
        final boolean random;
        final List<ItemStack> stacks = new ArrayList<>();
        /** rolled up front so collect() knows the slot count, revealed only once it's delivered */
        final List<Lootbox.Roll> rolls = new ArrayList<>();
        final List<Source> sources;
        final Set<Long> held = new HashSet<>();
        int attempt;
        boolean done;

        Job(String id, UUID buyer, CommandSender admin, Quote quote, World world, Box box, boolean random,
            List<Source> sources) {
            this.id = id;
            this.buyer = buyer;
            this.admin = admin;
            this.quote = quote;
            this.world = world;
            this.box = box;
            this.random = random;
            this.sources = sources;
        }
    }

    /** buyer == null means an admin test run: same search + fill, no money, verbose report. */
    void start(UUID buyer, CommandSender admin, Quote q) {
        Settings s = plugin.settings();
        World w = Bukkit.getWorld(s.world());
        if (w == null) {
            plugin.tell(buyer, admin, Msg.err("delivery world '" + s.world() + "' isn't loaded, tell an admin"));
            return;
        }
        boolean random = q.order().region() == null;
        Box box = random ? Box.square(q.rules().randomRadius()) : q.order().region();
        List<Source> src = new ArrayList<>(sources);
        Collections.shuffle(src, rng);  // spread drops across mineshafts / dungeons
        String id = Long.toString(System.currentTimeMillis() % 2176782336L, 36) + Integer.toString(rng.nextInt(36), 36);
        Job job = new Job(id, buyer, admin, q, w, box, random, src);
        for (Quote.Priced p : q.lines()) {
            Lootbox lb = p.entry().box();
            for (int i = 0; i < p.qty(); i++) {
                if (lb == null) {
                    job.stacks.add(p.entry().newStack());
                } else {
                    for (Lootbox.Roll r : lb.open(lootRng)) {
                        job.rolls.add(r);
                        job.stacks.add(r.newStack());
                    }
                }
            }
        }

        running++;
        if (buyer != null) inFlight.add(buyer);
        guard(job, () -> nextAttempt(job));
    }

    private void nextAttempt(Job job) {
        if (job.attempt >= plugin.settings().attempts()) {
            finish(job, false, List.of(Msg.err("couldn't find a hiding spot"
                    + (job.random ? "" : " in " + job.box) + ". you weren't charged"
                    + (job.random ? ", try again" : ", try a bigger region"))));
            return;
        }
        Location center = (job.attempt == 0 && !job.random) ? job.box.center(job.world)
                : job.box.randomPoint(job.world, rng);
        job.attempt++;
        trySource(job, center, 0);
    }

    private void trySource(Job job, Location center, int i) {
        if (i >= job.sources.size()) {
            nextAttempt(job);
            return;
        }
        Source src = job.sources.get(i);
        Site site;
        try {
            site = src.locate(job.world, job.box, center, plugin.settings(), this::taken);
        } catch (Exception e) {
            plugin.getLogger().log(Level.WARNING, "order " + job.id + ": locating " + src.name() + " failed", e);
            site = null;
        }
        if (site == null) {
            trySource(job, center, i + 1);
            return;
        }
        Site found = site;
        hold(job, found.chunks()).whenComplete((v, err) -> Bukkit.getScheduler().runTask(plugin, () -> guard(job, () -> {
            if (err != null) {
                plugin.getLogger().log(Level.WARNING, "order " + job.id + ": chunk load failed", err);
                release(job);
                trySource(job, center, i + 1);
                return;
            }
            awaitEntities(job, found.chunks(), () -> {
                Drop drop = found.collect(job.box, job.stacks.size(), this::taken);
                if (drop == null) {
                    release(job);
                    trySource(job, center, i + 1);
                    return;
                }
                deliver(job, drop);
            });
        })));
    }

    private void deliver(Job job, Drop drop) {
        Economy econ = null;
        OfflinePlayer payer = null;
        double amount = job.quote.rules().money(job.quote.totalCt());
        if (job.buyer != null) {
            econ = plugin.economy();
            if (econ == null) {
                finish(job, false, List.of(Msg.err("economy is down, you weren't charged")));
                return;
            }
            payer = Bukkit.getOfflinePlayer(job.buyer);
            EconomyResponse r = econ.withdrawPlayer(payer, amount);
            if (r == null || !r.transactionSuccess()) {
                finish(job, false, List.of(Msg.err("payment failed" + (r != null && r.errorMessage != null
                        ? " (" + r.errorMessage + ")" : "") + ", nothing was delivered")));
                return;
            }
        }

        FillResult res;
        try {
            res = fill(job, drop);
        } catch (Exception e) {
            plugin.getLogger().log(Level.SEVERE, "order " + job.id + " broke while filling"
                    + (econ != null ? ", refunding " + amount : ""), e);
            if (econ != null) econ.depositPlayer(payer, amount);
            finish(job, false, List.of(Msg.err("delivery broke halfway, refunded. tell an admin: order " + job.id)));
            return;
        }

        remember(drop.anchor().getBlockX(), drop.anchor().getBlockZ());
        plugin.logOrder(job.id, job.buyer, job.quote, drop.label(), drop.anchor(), res.where(),
                job.rolls.stream().map(r -> r.box().name + ": " + r.tier().name() + " " + r.prize().label()).toList());
        List<net.kyori.adventure.text.Component> lines = new ArrayList<>();
        Rules rules = job.quote.rules();
        lines.add(Msg.ok("order " + job.id + " delivered" + (job.buyer != null ? ", paid " + rules.fmt(job.quote.totalCt()) : " (test, no charge)")));
        lines.add(Msg.info("stash: " + drop.label() + " near " + xz(drop.anchor())));
        for (String w : res.where()) lines.add(Msg.info("  " + w));
        lines.addAll(revealRolls(job));
        if (job.buyer == null) {
            lines.add(Msg.info("verify: " + res.identical() + "/" + job.stacks.size() + " stacks identical to the catalog item after placing"));
            for (String c : res.changed()) lines.add(Msg.warn("  changed: " + c));
        } else {
            lines.add(Msg.info("first one there keeps it. move"));
        }
        finish(job, true, lines);
        if (job.buyer != null) announceRolls(job);
    }

    private static final int SHOW_ROLLS = 8;

    /** "you pulled: 2x Shulker of Dirt (junk), Beacon Box (jackpot, 1 in 2000)", rarest first */
    private static List<Component> revealRolls(Job job) {
        if (job.rolls.isEmpty()) return List.of();
        Map<String, Integer> count = new LinkedHashMap<>();
        Map<String, Lootbox.Roll> first = new HashMap<>();
        job.rolls.stream()
                .sorted(Comparator.comparingDouble(Lootbox.Roll::chance))
                .forEach(r -> {
                    String k = r.box().name + "\0" + r.tier().name() + "\0" + r.prize().label();
                    count.merge(k, 1, Integer::sum);
                    first.putIfAbsent(k, r);
                });
        boolean mixed = job.rolls.stream().map(Lootbox.Roll::box).distinct().count() > 1;
        List<Component> out = new ArrayList<>();
        out.add(Msg.ok("lootbox" + (job.rolls.size() > 1 ? "es (" + job.rolls.size() + ")" : "") + " opened:"));
        int shown = 0;
        for (var e : count.entrySet()) {
            if (shown++ == SHOW_ROLLS) {
                out.add(Msg.info("  +" + (count.size() - SHOW_ROLLS) + " more, all in the stash"));
                break;
            }
            Lootbox.Roll r = first.get(e.getKey());
            String s = "  " + (mixed ? r.box().name + ": " : "") + (e.getValue() > 1 ? e.getValue() + "x " : "") + r.prize().label()
                    + " (" + r.tier().name() + (r.chance() < 0.05 ? ", " + r.odds() : "") + ")";
            NamedTextColor c = r.tier().announce() ? NamedTextColor.GOLD
                    : r.chance() < 0.05 ? NamedTextColor.LIGHT_PURPLE : NamedTextColor.GRAY;
            out.add(Msg.line(s, c));
        }
        return out;
    }

    /** server-wide flex for announce tiers. no coords, it's still a race */
    private void announceRolls(Job job) {
        String who = Bukkit.getOfflinePlayer(job.buyer).getName();
        for (Lootbox.Roll r : job.rolls) {
            if (!r.tier().announce()) continue;
            Bukkit.broadcast(Msg.line((who == null ? "someone" : who) + " pulled " + r.prize().label()
                    + " out of a " + r.box().name + " (" + r.odds() + ")", NamedTextColor.GOLD));
        }
    }

    // ------------------------------------------------------------------ fill

    record FillResult(List<String> where, int identical, List<String> changed) {}

    private FillResult fill(Job job, Drop drop) {
        Deque<ItemStack> left = new ArrayDeque<>(job.stacks);
        List<String> where = new ArrayList<>();
        List<String> changed = new ArrayList<>();
        for (Target t : drop.targets()) {
            if (left.isEmpty()) break;
            if (put(t.open(), left, changed) > 0) where.add(t.kind() + " at " + xyz(t.location()));
        }
        for (Block b : drop.spots()) {
            if (left.isEmpty()) break;
            b.setType(Material.CHEST, false);
            if (put(((Chest) b.getState()).getBlockInventory(), left, changed) > 0) where.add("chest at " + xyz(b.getLocation()));
        }
        if (!left.isEmpty()) throw new IllegalStateException(left.size() + " stack(s) didn't fit, collect() lied");
        return new FillResult(where, job.stacks.size() - changed.size(), changed);
    }

    /** fills empty slots, reads each one back and notes anything the game changed. -> stacks placed */
    private static int put(Inventory inv, Deque<ItemStack> left, List<String> changed) {
        int placed = 0;
        for (int slot = 0; slot < inv.getSize() && !left.isEmpty(); slot++) {
            ItemStack cur = inv.getItem(slot);
            if (cur != null && !cur.isEmpty()) continue;
            ItemStack s = left.poll();
            inv.setItem(slot, s);
            placed++;
            ItemStack back = inv.getItem(slot);
            if (back == null || !back.isSimilar(s)) {
                changed.add(s.getType().getKey().getKey() + ": data changed");
            } else if (back.getAmount() != s.getAmount()) {
                changed.add(s.getType().getKey().getKey() + ": count " + s.getAmount() + " -> " + back.getAmount()
                        + " (max stack " + s.getMaxStackSize() + ")");
            }
        }
        return placed;
    }

    // ------------------------------------------------------------------ chunks

    static long key(int x, int z) { return (x & 0xffffffffL) | ((z & 0xffffffffL) << 32); }

    static int kx(long k) { return (int) k; }

    static int kz(long k) { return (int) (k >>> 32); }

    /** chunk keys in a (2r+1)^2 square around (cx, cz) that touch the box, nearest first */
    static List<Long> square(int cx, int cz, int r, Box box) {
        List<long[]> c = new ArrayList<>();
        for (int dx = -r; dx <= r; dx++)
            for (int dz = -r; dz <= r; dz++)
                if (box.intersectsChunk(cx + dx, cz + dz)) c.add(new long[]{key(cx + dx, cz + dz), (long) dx * dx + (long) dz * dz});
        c.sort(Comparator.comparingLong(a -> a[1]));
        List<Long> out = new ArrayList<>(c.size());
        for (long[] a : c) out.add(a[0]);
        return out;
    }

    private CompletableFuture<Void> hold(Job job, List<Long> keys) {
        List<CompletableFuture<?>> fs = new ArrayList<>(keys.size());
        for (long k : keys) {
            fs.add(job.world.getChunkAtAsync(kx(k), kz(k), true).thenAccept(c -> {
                if (Bukkit.isPrimaryThread()) ticket(job, c.getX(), c.getZ());
                else Bukkit.getScheduler().runTask(plugin, () -> ticket(job, c.getX(), c.getZ()));
            }));
        }
        return CompletableFuture.allOf(fs.toArray(CompletableFuture[]::new));
    }

    private void ticket(Job job, int x, int z) {
        if (job.done) return;
        long k = key(x, z);
        if (job.held.add(k) && ticketRefs.merge(k, 1, Integer::sum) == 1) job.world.addPluginChunkTicket(x, z, plugin);
    }

    private void release(Job job) {
        for (long k : job.held) {
            int n = ticketRefs.merge(k, -1, Integer::sum);
            if (n <= 0) {
                ticketRefs.remove(k);
                job.world.removePluginChunkTicket(kx(k), kz(k), plugin);
            }
        }
        job.held.clear();
    }

    /** minecarts are entities, and entity data loads separately from blocks. wait for it (capped). */
    private void awaitEntities(Job job, List<Long> keys, Runnable then) {
        int timeout = plugin.settings().entityTimeoutTicks();
        new BukkitRunnable() {
            int waited;

            @Override
            public void run() {
                boolean ready = true;
                for (long k : keys) {
                    if (!job.world.isChunkLoaded(kx(k), kz(k)) || !job.world.getChunkAt(kx(k), kz(k)).isEntitiesLoaded()) {
                        ready = false;
                        break;
                    }
                }
                if (ready || waited++ >= timeout) {
                    cancel();
                    guard(job, then);
                }
            }
        }.runTaskTimer(plugin, 1L, 1L);
    }

    // ------------------------------------------------------------------ finish

    private void guard(Job job, Runnable r) {
        try {
            r.run();
        } catch (Throwable t) {
            plugin.getLogger().log(Level.SEVERE, "order " + job.id + " crashed", t);
            finish(job, false, List.of(Msg.err("something broke on our end (order " + job.id + ")")));
        }
    }

    private void finish(Job job, boolean ok, List<net.kyori.adventure.text.Component> lines) {
        if (job.done) return;
        job.done = true;
        running--;
        if (job.buyer != null) inFlight.remove(job.buyer);
        release(job);
        plugin.getLogger().info("order " + job.id + (ok ? " ok" : " failed") + ": "
                + lines.stream().map(Msg::plain).reduce((a, b) -> a + " | " + b).orElse(""));
        for (var line : lines) plugin.tell(job.buyer, job.admin, line);
    }

    // ------------------------------------------------------------------ where things go

    interface Source {
        String name();

        /** main thread. null = nothing here, try the next source */
        Site locate(World w, Box box, Location center, Settings s, Predicate<Location> taken);
    }

    interface Site {
        List<Long> chunks();

        /** main thread, chunks loaded. null = can't fit the order here */
        Drop collect(Box box, int stacks, Predicate<Location> taken);
    }

    record Drop(String label, Location anchor, List<Target> targets, List<Block> spots) {}

    interface Target {
        Location location();

        String kind();

        /** clears the vanilla loot table and returns the live inventory */
        Inventory open();
    }

    record BlockTarget(Block block) implements Target {
        public Location location() { return block.getLocation(); }

        public String kind() { return block.getType() == Material.BARREL ? "barrel" : "chest"; }

        public Inventory open() {
            BlockState st = block.getState();
            if (st instanceof Lootable l && l.hasLootTable()) {
                l.clearLootTable();
                st.update(true, false);
                st = block.getState();
            }
            return st instanceof Chest c ? c.getBlockInventory() : ((Container) st).getInventory();
        }
    }

    record CartTarget(StorageMinecart cart) implements Target {
        public Location location() { return cart.getLocation(); }

        public String kind() { return "chest minecart"; }

        public Inventory open() {
            cart.clearLootTable();
            return cart.getInventory();
        }
    }

    static boolean isStorage(Material m) {
        return m == Material.CHEST || m == Material.TRAPPED_CHEST || m == Material.BARREL;
    }

    /** never touch a container with someone's stuff in it. fresh = vanilla loot not rolled yet */
    static boolean fresh(BlockState st) {
        return st instanceof Lootable l && l.hasLootTable();
    }

    static boolean usable(BlockState st) {
        if (!(st instanceof Container c)) return false;
        if (fresh(st)) return true;  // checked first: reading a lootable inventory rolls its loot
        return (st instanceof Chest ch ? ch.getBlockInventory() : c.getInventory()).isEmpty();
    }

    static boolean usable(StorageMinecart m) {
        return m.isValid() && (m.hasLootTable() || m.getInventory().isEmpty());
    }

    /**
     * Air blocks with something solid under them near the anchors, for extra chests when the
     * existing containers are too small. Only looks at loaded chunks, never next to another pick.
     */
    static List<Block> spareSpots(World w, List<Location> anchors, int want, int radius, Box box) {
        List<Block> out = new ArrayList<>();
        if (want <= 0) return out;
        for (Location a : anchors) {
            for (int r = 1; r <= radius && out.size() < want; r++) {
                for (int dy = -1; dy <= 1 && out.size() < want; dy++)
                    for (int dx = -r; dx <= r && out.size() < want; dx++)
                        for (int dz = -r; dz <= r && out.size() < want; dz++) {
                            if (Math.max(Math.abs(dx), Math.abs(dz)) != r) continue;  // ring only
                            int x = a.getBlockX() + dx, y = a.getBlockY() + dy, z = a.getBlockZ() + dz;
                            if (!box.containsBlock(x, z) || !w.isChunkLoaded(x >> 4, z >> 4)) continue;
                            if (y <= w.getMinHeight() || y >= w.getMaxHeight() - 1) continue;
                            Block b = w.getBlockAt(x, y, z);
                            if (!b.getType().isAir() || !b.getRelative(BlockFace.DOWN).getType().isSolid()) continue;
                            boolean near = false;
                            for (Block o : out) if (o.getLocation().distanceSquared(b.getLocation()) < 4) near = true;
                            if (!near) out.add(b);
                        }
            }
            if (out.size() >= want) break;
        }
        return out;
    }

    static int chestsFor(int stacks) { return (stacks + CHEST_SIZE - 1) / CHEST_SIZE; }

    static double distXZ(Location a, Location b) {
        double dx = a.getX() - b.getX(), dz = a.getZ() - b.getZ();
        return dx * dx + dz * dz;
    }

    // ------------------------------------------------------------------ structures

    record StructureSource(Structure structure, String name) implements Source {
        public Site locate(World w, Box box, Location center, Settings s, Predicate<Location> taken) {
            int radius = Math.min(s.locateRadiusChunks(), box.halfExtentChunks() + 1);
            StructureSearchResult r = w.locateNearestStructure(center, structure, radius, false);
            if (r == null || !box.contains(r.getLocation()) || taken.test(r.getLocation())) return null;
            Location at = r.getLocation();
            List<Long> chunks = square(at.getBlockX() >> 4, at.getBlockZ() >> 4, s.structureScanRadius(), box);
            return new StructureSite(w, structure, name, at, chunks);
        }
    }

    record StructureSite(World w, Structure structure, String name, Location at, List<Long> chunks) implements Site {
        public Drop collect(Box box, int stacks, Predicate<Location> taken) {
            GeneratedStructure gs = null;
            double best = Double.MAX_VALUE;
            for (GeneratedStructure g : w.getChunkAt(at).getStructures(structure)) {
                Vector c = g.getBoundingBox().getCenter();
                double d = (c.getX() - at.getX()) * (c.getX() - at.getX()) + (c.getZ() - at.getZ()) * (c.getZ() - at.getZ());
                if (d < best) {
                    best = d;
                    gs = g;
                }
            }
            if (gs == null) return null;
            BoundingBox bb = gs.getBoundingBox();

            List<Target> found = new ArrayList<>();
            List<Boolean> isFresh = new ArrayList<>();
            for (long k : chunks) {
                if (!w.isChunkLoaded(kx(k), kz(k))) continue;
                Chunk c = w.getChunkAt(kx(k), kz(k));
                for (BlockState st : c.getTileEntities(b -> isStorage(b.getType()), false)) {
                    if (!bb.contains(st.getX() + .5, st.getY() + .5, st.getZ() + .5)) continue;
                    if (!box.containsBlock(st.getX(), st.getZ()) || !usable(st)) continue;
                    found.add(new BlockTarget(st.getBlock()));
                    isFresh.add(fresh(st));
                }
                for (Entity e : c.getEntities()) {
                    if (!(e instanceof StorageMinecart m)) continue;
                    Location l = m.getLocation();
                    if (!bb.contains(l.toVector()) || !box.contains(l) || !usable(m)) continue;
                    found.add(new CartTarget(m));
                    isFresh.add(m.hasLootTable());
                }
            }
            // fresh loot containers first, then closest to the structure start
            List<Integer> order = new ArrayList<>();
            for (int i = 0; i < found.size(); i++) order.add(i);
            order.sort(Comparator.<Integer, Boolean>comparing(i -> !isFresh.get(i))
                    .thenComparingDouble(i -> distXZ(found.get(i).location(), at)));
            List<Target> targets = new ArrayList<>();
            for (int i : order) {
                if (targets.size() * CHEST_SIZE >= stacks) break;
                targets.add(found.get(i));
            }

            int extra = chestsFor(stacks - targets.size() * CHEST_SIZE);
            List<Location> anchors = new ArrayList<>();
            for (Target t : targets) anchors.add(t.location().toBlockLocation());
            if (anchors.isEmpty()) {  // no containers at all: hide a chest in the structure itself
                List<StructurePiece> pieces = new ArrayList<>(gs.getPieces());
                pieces.sort(Comparator.comparingDouble(p -> distXZ(p.getBoundingBox().getCenter().toLocation(w), at)));
                for (StructurePiece p : pieces) {
                    Vector c = p.getBoundingBox().getCenter();
                    anchors.add(new Location(w, Math.floor(c.getX()), Math.floor(p.getBoundingBox().getMinY()) + 1, Math.floor(c.getZ())));
                    if (anchors.size() >= 12) break;
                }
            }
            List<Block> spots = spareSpots(w, anchors, extra, 3, box);
            if (spots.size() < extra || (targets.isEmpty() && spots.isEmpty())) return null;
            return new Drop(name, targets.isEmpty() ? spots.getFirst().getLocation() : targets.getFirst().location(), targets, spots);
        }
    }

    // ------------------------------------------------------------------ dungeons
    // monster rooms are a placed feature, not a structure, so locateNearestStructure can't see them.
    // instead: load a square of chunks around the center and look for a spawner with a chest by it.

    record DungeonSource() implements Source {
        public String name() { return "dungeon"; }

        public Site locate(World w, Box box, Location center, Settings s, Predicate<Location> taken) {
            List<Long> chunks = square(center.getBlockX() >> 4, center.getBlockZ() >> 4, s.dungeonScanRadius(), box);
            return chunks.isEmpty() ? null : new DungeonSite(w, center, chunks);
        }
    }

    record DungeonSite(World w, Location center, List<Long> chunks) implements Site {
        public Drop collect(Box box, int stacks, Predicate<Location> taken) {
            List<BlockState> spawners = new ArrayList<>(), chests = new ArrayList<>();
            for (long k : chunks) {
                if (!w.isChunkLoaded(kx(k), kz(k))) continue;
                for (BlockState st : w.getChunkAt(kx(k), kz(k)).getTileEntities(
                        b -> b.getType() == Material.SPAWNER || b.getType() == Material.CHEST, false)) {
                    (st.getType() == Material.SPAWNER ? spawners : chests).add(st);
                }
            }
            spawners.sort(Comparator.comparingDouble(st -> distXZ(st.getLocation(), center)));
            for (BlockState sp : spawners) {
                if (!box.containsBlock(sp.getX(), sp.getZ()) || taken.test(sp.getLocation())) continue;
                List<Target> targets = new ArrayList<>();
                for (BlockState ch : chests) {
                    if (Math.abs(ch.getX() - sp.getX()) > 5 || Math.abs(ch.getZ() - sp.getZ()) > 5
                            || Math.abs(ch.getY() - sp.getY()) > 1) continue;
                    if (!box.containsBlock(ch.getX(), ch.getZ()) || !usable(ch)) continue;
                    if (targets.size() * CHEST_SIZE < stacks) targets.add(new BlockTarget(ch.getBlock()));
                }
                if (targets.isEmpty()) continue;  // cave spider spawner, or someone took the chest
                int extra = chestsFor(stacks - targets.size() * CHEST_SIZE);
                List<Block> spots = spareSpots(w, List.of(sp.getLocation()), extra, 3, box);
                if (spots.size() < extra) continue;
                return new Drop("dungeon", sp.getLocation(), targets, spots);
            }
            return null;
        }
    }

    // ------------------------------------------------------------------ fmt

    static String xyz(Location l) {
        return l.getBlockX() + " " + l.getBlockY() + " " + l.getBlockZ();
    }

    static String xz(Location l) {
        return "x " + l.getBlockX() + ", z " + l.getBlockZ();
    }
}
