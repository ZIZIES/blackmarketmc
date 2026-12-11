package blackmarket;

import com.google.gson.JsonArray;
import com.google.gson.JsonObject;
import com.google.gson.JsonParser;
import net.kyori.adventure.text.Component;
import net.milkbowl.vault.economy.Economy;
import org.bukkit.Bukkit;
import org.bukkit.Location;
import org.bukkit.command.CommandSender;
import org.bukkit.command.PluginCommand;
import org.bukkit.entity.Player;
import org.bukkit.event.EventHandler;
import org.bukkit.event.Listener;
import org.bukkit.event.player.PlayerJoinEvent;
import org.bukkit.plugin.RegisteredServiceProvider;
import org.bukkit.plugin.java.JavaPlugin;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;
import java.time.Instant;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.logging.Level;

public final class BlackMarket extends JavaPlugin implements Listener {

    private Settings settings;
    private Catalog catalog;
    private Delivery delivery;
    private Economy economy;
    /** delivery messages for buyers who logged off while their order was in flight (memory only, orders.log has it too) */
    private final Map<UUID, List<Component>> mailbox = new HashMap<>();
    private final Object logLock = new Object();

    @Override
    public void onEnable() {
        saveDefaultConfig();
        delivery = new Delivery(this);
        String problem = reloadAll();
        if (problem != null) getLogger().warning(problem);
        rememberPastStashes();

        ShopCommand cmd = new ShopCommand(this);
        PluginCommand pc = getCommand("bm");
        if (pc == null) throw new IllegalStateException("plugin.yml is missing the bm command");
        pc.setExecutor(cmd);
        pc.setTabCompleter(cmd);
        getServer().getPluginManager().registerEvents(this, this);

        if (economy() == null) getLogger().warning("no Vault economy provider yet (EssentialsX not loaded?), orders will be refused until there is one");
    }

    Settings settings() { return settings; }

    Catalog catalog() { return catalog; }

    Delivery delivery() { return delivery; }

    /** looked up lazily: the economy plugin may register its provider after we enable */
    Economy economy() {
        if (economy == null) {
            RegisteredServiceProvider<Economy> rsp = getServer().getServicesManager().getRegistration(Economy.class);
            if (rsp != null) economy = rsp.getProvider();
        }
        return economy;
    }

    /** reload config.yml + catalog.json. a broken catalog keeps the old one. returns a problem or null */
    String reloadAll() {
        reloadConfig();
        settings = Settings.from(getConfig());
        delivery.reload(settings);
        Path f = getDataFolder().toPath().resolve("catalog.json");
        if (!Files.exists(f)) {
            return "no catalog at " + f + ": run tools/build_catalog.py and copy plugin/catalog.json there (or plugin/build.sh --deploy)";
        }
        try {
            long t = System.nanoTime();
            Catalog c = Catalog.load(f, getLogger(), settings.keepOversized());
            catalog = c;
            getLogger().info("catalog " + c.version + ": " + c.size() + " items in " + (System.nanoTime() - t) / 1_000_000 + " ms");
            return null;
        } catch (Exception e) {
            getLogger().log(Level.SEVERE, "catalog.json failed to load", e);
            return "catalog.json failed to load (" + e.getMessage() + ")" + (catalog != null ? ", kept the old one" : "");
        }
    }

    /** buyer null -> message the admin who ran /bm test. offline buyer -> mailbox */
    void tell(UUID buyer, CommandSender admin, Component line) {
        if (buyer == null) {
            if (admin != null) admin.sendMessage(line);
            return;
        }
        Player p = Bukkit.getPlayer(buyer);
        if (p != null) p.sendMessage(line);
        else mailbox.computeIfAbsent(buyer, k -> new ArrayList<>()).add(line);
    }

    @EventHandler
    public void onJoin(PlayerJoinEvent e) {
        List<Component> mail = mailbox.remove(e.getPlayer().getUniqueId());
        if (mail == null) return;
        Player p = e.getPlayer();
        getServer().getScheduler().runTaskLater(this, () -> {
            p.sendMessage(Msg.warn("while you were gone:"));
            mail.forEach(p::sendMessage);
        }, 40L);
    }

    /** feed old stash spots from orders.log back into the spacing check, so a restart doesn't forget them */
    private void rememberPastStashes() {
        Path f = getDataFolder().toPath().resolve("orders.log");
        if (!Files.exists(f)) return;
        try {
            List<String> lines = Files.readAllLines(f, StandardCharsets.UTF_8);
            int n = 0;
            for (String line : lines.subList(Math.max(0, lines.size() - 1000), lines.size())) {
                try {
                    JsonObject o = JsonParser.parseString(line).getAsJsonObject();
                    if (!o.has("anchor")) continue;
                    JsonArray a = o.getAsJsonArray("anchor");
                    delivery.remember(a.get(0).getAsInt(), a.get(2).getAsInt());
                    n++;
                } catch (RuntimeException ignored) {
                    // half-written or hand-edited line
                }
            }
            getLogger().info("remembered " + n + " past stash spot(s) from orders.log");
        } catch (IOException e) {
            getLogger().log(Level.WARNING, "couldn't read orders.log", e);
        }
    }

    /** one JSON object per line in plugins/BlackMarket/orders.log, written off the main thread */
    void logOrder(String id, UUID buyer, Quote q, String site, Location anchor, List<String> where, List<String> rolls) {
        JsonObject o = new JsonObject();
        o.addProperty("time", Instant.now().toString());
        o.addProperty("id", id);
        o.addProperty("buyer", buyer == null ? "TEST" : buyer.toString());
        o.addProperty("name", buyer == null ? null : Bukkit.getOfflinePlayer(buyer).getName());
        o.addProperty("cart", q.cartString());
        o.addProperty("items_ct", q.itemsCt());
        o.addProperty("fee_ct", q.feeCt());
        o.addProperty("money", buyer == null ? 0 : q.rules().money(q.totalCt()));
        o.addProperty("region", q.order().region() == null ? null : q.order().region().toString());
        o.addProperty("catalog", q.catalogVersion());
        o.addProperty("site", site);
        JsonArray an = new JsonArray();
        an.add(anchor.getBlockX());
        an.add(anchor.getBlockY());
        an.add(anchor.getBlockZ());
        o.add("anchor", an);
        JsonArray w = new JsonArray();
        where.forEach(w::add);
        o.add("where", w);
        if (!rolls.isEmpty()) {
            JsonArray rl = new JsonArray();
            rolls.forEach(rl::add);
            o.add("rolls", rl);
        }
        String line = o + "\n";
        Path f = getDataFolder().toPath().resolve("orders.log");
        getServer().getScheduler().runTaskAsynchronously(this, () -> {
            synchronized (logLock) {
                try {
                    Files.writeString(f, line, StandardCharsets.UTF_8, StandardOpenOption.CREATE, StandardOpenOption.APPEND);
                } catch (IOException ex) {
                    getLogger().log(Level.WARNING, "couldn't write orders.log: " + line.trim(), ex);
                }
            }
        });
    }
}
