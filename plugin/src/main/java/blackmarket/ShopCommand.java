package blackmarket;

import net.milkbowl.vault.economy.Economy;
import org.bukkit.Bukkit;
import org.bukkit.Location;
import org.bukkit.World;
import org.bukkit.WorldBorder;
import org.bukkit.command.Command;
import org.bukkit.command.CommandSender;
import org.bukkit.command.TabExecutor;
import org.bukkit.entity.Player;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.UUID;

/**
 * /bm 12:2,4,31:5 [r x1 x2 z1 z2]   quote (prices from OUR catalog, never from the command)
 * /bm ok | cancel                   confirm / drop the quote
 * /bm test <cart> [r ...]           admin dry run: real search + fill, no money (works from console)
 * /bm reload                        config.yml + catalog.json
 */
final class ShopCommand implements TabExecutor {

    private static final int SHOW_LINES = 8;

    private final BlackMarket plugin;
    private final Map<UUID, Quote> pending = new HashMap<>();
    private final Map<UUID, Long> lastOrder = new HashMap<>();

    ShopCommand(BlackMarket plugin) {
        this.plugin = plugin;
    }

    @Override
    public boolean onCommand(CommandSender sender, Command command, String label, String[] args) {
        String cmd = "/" + label;
        if (args.length == 0 || args[0].equalsIgnoreCase("help")) {
            help(sender, cmd);
            return true;
        }
        switch (args[0].toLowerCase(Locale.ROOT)) {
            case "ok", "y", "yes", "confirm" -> confirm(sender);
            case "cancel", "no", "n" -> {
                if (sender instanceof Player p && pending.remove(p.getUniqueId()) != null)
                    sender.sendMessage(Msg.info("dropped it"));
                else sender.sendMessage(Msg.info("nothing to cancel"));
            }
            case "reload" -> {
                if (!admin(sender)) return true;
                String problem = plugin.reloadAll();
                Catalog c = plugin.catalog();
                sender.sendMessage(problem == null ? Msg.ok("reloaded, catalog " + c.version + " (" + c.size() + " items)")
                        : Msg.err(problem));
            }
            case "test" -> {
                if (!admin(sender)) return true;
                Quote q = price(sender, Arrays.copyOfRange(args, 1, args.length), cmd);
                if (q == null) return true;
                show(sender, q);
                sender.sendMessage(Msg.warn("test run: real search + real chests, no money taken"));
                plugin.delivery().start(null, sender, q);
            }
            default -> quote(sender, args, cmd);
        }
        return true;
    }

    private void help(CommandSender s, String cmd) {
        String url = plugin.settings().siteUrl();
        Catalog c = plugin.catalog();
        int radius = c == null ? 10000 : c.rules.randomRadius();
        if (!url.isBlank()) s.sendMessage(Msg.ok("black market: " + url + " (build a cart, paste the command)"));
        s.sendMessage(Msg.info(cmd + " 12:2,4,31 = buy items 12 x2, 4, 31"));
        s.sendMessage(Msg.info(cmd + " 12 r 5000 10000 -3000 2000 = drop inside x 5000..10000 z -3000..2000 (extra fee)"));
        s.sendMessage(Msg.info("no r = free random drop within " + radius + " of 0,0. then " + cmd + " ok to pay"));
    }

    private boolean admin(CommandSender s) {
        if (s.hasPermission("blackmarket.admin")) return true;
        s.sendMessage(Msg.err("no permission"));
        return false;
    }

    private void quote(CommandSender sender, String[] args, String cmd) {
        if (!(sender instanceof Player p)) {
            sender.sendMessage(Msg.err("players only. console can dry-run with " + cmd + " test <cart> [r ...]"));
            return;
        }
        Quote q = price(p, args, cmd);
        if (q == null) return;
        show(p, q);
        if (!plugin.settings().confirm()) {
            execute(p, q);
            return;
        }
        pending.put(p.getUniqueId(), q);
        p.sendMessage(Msg.warn("type " + cmd + " ok within " + plugin.settings().confirmTimeoutSec() + "s to buy, "
                + cmd + " cancel to drop it"));
    }

    /** parse + validate + price. sends the reason and returns null when the order is no good */
    private Quote price(CommandSender to, String[] args, String cmd) {
        Catalog cat = plugin.catalog();
        if (cat == null) {
            to.sendMessage(Msg.err("shop is closed right now (no catalog loaded)"));
            return null;
        }
        Rules r = cat.rules;
        Order o;
        try {
            o = Order.parse(args);
        } catch (IllegalArgumentException e) {
            to.sendMessage(Msg.err(e.getMessage() + ". usage: " + cmd + " 12:2,4 [r x1 x2 z1 z2]"));
            return null;
        }
        if (o.slots() > r.maxSlots()) {
            to.sendMessage(Msg.err("that's " + o.slots() + " slots, max is " + r.maxSlots()
                    + " per order. split it up (the site does that for you)"));
            return null;
        }

        List<Quote.Priced> lines = new ArrayList<>();
        List<String> unknown = new ArrayList<>();
        long items = 0;
        for (Order.Line l : o.lines()) {
            Catalog.Entry e = cat.get(l.idx());
            if (e == null) {
                unknown.add("#" + l.idx());
                continue;
            }
            lines.add(new Quote.Priced(e, l.qty()));
            items += e.priceCt() * l.qty();
        }
        if (!unknown.isEmpty()) {
            to.sendMessage(Msg.err("not for sale: " + String.join(", ", unknown) + ". refresh the site, it might be outdated"));
            return null;
        }
        int slots = 0;
        for (Quote.Priced p : lines) slots += p.entry().slots() * p.qty();
        if (slots > r.maxSlots()) {
            to.sendMessage(Msg.err("that's " + slots + " slots (a lootbox chest takes 27), max is "
                    + r.maxSlots() + " per order. split it up (the site does that for you)"));
            return null;
        }

        Box reg = o.region();
        if (reg != null) {
            if (reg.width() < r.regionMinSide() || reg.depth() < r.regionMinSide()) {
                to.sendMessage(Msg.err("region must be at least " + r.regionMinSide() + " x " + r.regionMinSide() + " blocks"));
                return null;
            }
            World w = Bukkit.getWorld(plugin.settings().world());
            if (w != null) {
                WorldBorder wb = w.getWorldBorder();
                if (!wb.isInside(new Location(w, reg.x1(), 64, reg.z1())) || !wb.isInside(new Location(w, reg.x2(), 64, reg.z2()))) {
                    to.sendMessage(Msg.err("that region goes past the world border"));
                    return null;
                }
            }
        }
        long fee = r.deliveryFeeCt(reg);
        if (items + fee < r.minOrderCt()) {
            to.sendMessage(Msg.err("minimum order is " + r.fmt(r.minOrderCt())));
            return null;
        }
        long expires = System.currentTimeMillis() + plugin.settings().confirmTimeoutSec() * 1000L;
        return new Quote(o, List.copyOf(lines), items, fee, r, cat.version, expires);
    }

    private void show(CommandSender s, Quote q) {
        Rules r = q.rules();
        Box reg = q.order().region();
        s.sendMessage(Msg.ok("order: " + q.slots() + " slot(s), " + (reg == null
                ? "random drop within " + r.randomRadius() + " of 0,0 (free)"
                : "drop in " + reg + " (+" + Rules.tokens(q.feeCt()) + " tk)")));
        int shown = 0;
        for (Quote.Priced p : q.lines()) {
            if (shown++ == SHOW_LINES) {
                s.sendMessage(Msg.info("  +" + (q.lines().size() - SHOW_LINES) + " more"));
                break;
            }
            String name = p.entry().name();
            if (name.length() > 32) name = name.substring(0, 31) + "~";
            s.sendMessage(Msg.info("  " + p.qty() + "x #" + p.entry().idx() + " " + name + "  " + Rules.tokens(p.ct()) + " tk"));
        }
        s.sendMessage(Msg.ok("total: " + r.fmt(q.totalCt())));
    }

    private void confirm(CommandSender sender) {
        if (!(sender instanceof Player p)) {
            sender.sendMessage(Msg.err("players only"));
            return;
        }
        Quote q = pending.remove(p.getUniqueId());
        if (q == null) {
            p.sendMessage(Msg.err("nothing to confirm, paste your order first"));
            return;
        }
        if (q.expiresAtMillis() < System.currentTimeMillis()) {
            p.sendMessage(Msg.err("that quote expired, paste the order again"));
            return;
        }
        Catalog cat = plugin.catalog();
        if (cat == null || !cat.version.equals(q.catalogVersion())) {
            p.sendMessage(Msg.err("prices changed since your quote, paste the order again"));
            return;
        }
        execute(p, q);
    }

    private void execute(Player p, Quote q) {
        UUID u = p.getUniqueId();
        long now = System.currentTimeMillis();
        long cd = plugin.settings().cooldownSec() * 1000L;
        Long last = lastOrder.get(u);
        if (last != null && now - last < cd && !p.hasPermission("blackmarket.admin")) {
            p.sendMessage(Msg.err("slow down, " + (cd - (now - last) + 999) / 1000 + "s cooldown"));
            return;
        }
        if (plugin.delivery().busy(u)) {
            p.sendMessage(Msg.err("you already have an order on the way, wait for it"));
            return;
        }
        if (plugin.delivery().full()) {
            p.sendMessage(Msg.warn("too many deliveries running, try again in a few seconds"));
            return;
        }
        Economy econ = plugin.economy();
        if (econ == null) {
            p.sendMessage(Msg.err("economy isn't available, tell an admin"));
            return;
        }
        double amount = q.rules().money(q.totalCt());
        if (!econ.has(p, amount)) {
            p.sendMessage(Msg.err("you need " + q.rules().fmt(q.totalCt()) + ", you have " + econ.format(econ.getBalance(p))));
            return;
        }
        lastOrder.put(u, now);
        p.sendMessage(Msg.info("finding a hiding spot, few seconds... (you pay when it's placed)"));
        plugin.delivery().start(u, null, q);
    }

    @Override
    public List<String> onTabComplete(CommandSender sender, Command command, String alias, String[] args) {
        if (args.length != 1) return List.of();
        List<String> opts = new ArrayList<>(List.of("ok", "cancel", "help"));
        if (sender.hasPermission("blackmarket.admin")) opts.addAll(List.of("test", "reload"));
        String pre = args[0].toLowerCase(Locale.ROOT);
        opts.removeIf(o -> !o.startsWith(pre));
        return opts;
    }
}
