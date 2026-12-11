package blackmarket;

import com.google.gson.JsonElement;
import com.google.gson.JsonObject;
import com.google.gson.JsonParser;
import io.papermc.paper.datacomponent.DataComponentTypes;
import org.bukkit.Bukkit;
import org.bukkit.inventory.ItemStack;

import java.io.IOException;
import java.io.Reader;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.Base64;
import java.util.Collections;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.logging.Logger;

/**
 * plugin/catalog.json from tools/build_catalog.py: idx -> price + the exact item, or a lootbox.
 * Items are gzipped NBT + DataVersion, which ItemStack.deserializeBytes reads and datafixes
 * to the running server version, so custom components come out byte-for-byte as saved.
 * Items with "sale":false are only there as lootbox prizes and can't be bought directly.
 */
final class Catalog {

    /** box != null: a lootbox, template is null and every unit rolls a prize instead */
    record Entry(int idx, long priceCt, String name, ItemStack template, Lootbox box) {
        /** container slots one unit takes */
        int slots() { return box == null ? 1 : box.rolls; }

        ItemStack newStack() {
            if (box != null) throw new IllegalStateException("#" + idx + " is a lootbox, roll it");
            return template.clone();
        }
    }

    final String version;
    final Rules rules;
    private final Map<Integer, Entry> items;

    private Catalog(String version, Rules rules, Map<Integer, Entry> items) {
        this.version = version;
        this.rules = rules;
        this.items = items;
    }

    /** for-sale entries only */
    Entry get(int idx) { return items.get(idx); }

    int size() { return items.size(); }

    /**
     * Runs on the main thread (deserializeBytes touches registries + the datafixer).
     *
     * @param keepOversized a hotbar can hold stacks bigger than the item's max stack (99 shulkers in
     *     one slot). containers clamp those to the max on insert. true = add a max_stack_size
     *     component so the count survives, false = sell them clamped to the normal max.
     */
    static Catalog load(Path file, Logger log, boolean keepOversized) throws IOException {
        JsonObject root;
        try (Reader r = Files.newBufferedReader(file, StandardCharsets.UTF_8)) {
            root = JsonParser.parseReader(r).getAsJsonObject();
        }
        Rules rules = Rules.fromJson(root.getAsJsonObject("rules"));
        Map<Integer, Entry> all = new HashMap<>();
        Map<Integer, Entry> forSale = new HashMap<>();
        List<JsonObject> boxes = new ArrayList<>();
        int failed = 0;
        for (JsonElement el : root.getAsJsonArray("items")) {
            JsonObject o = el.getAsJsonObject();
            if (o.has("box")) {
                boxes.add(o);  // after the items, their prizes point at items
                continue;
            }
            int idx = o.get("i").getAsInt();
            String name = o.get("n").getAsString();
            try {
                ItemStack stack;
                if (o.has("give")) {  // a loose item, written in /give syntax
                    stack = Bukkit.getItemFactory().createItemStack(o.get("give").getAsString());
                    stack.setAmount(Math.max(1, Math.min(o.get("c").getAsInt(), stack.getMaxStackSize())));
                } else {
                    stack = ItemStack.deserializeBytes(Base64.getDecoder().decode(o.get("nbt").getAsString()));
                }
                if (stack.isEmpty()) throw new IllegalStateException("deserialized to air");
                fixOversized(stack, idx, name, keepOversized, log);
                String shown = name.isBlank() ? stack.getType().getKey().getKey() : name;
                Entry e = new Entry(idx, o.get("p").getAsLong(), shown, stack, null);
                all.put(idx, e);
                if (!o.has("sale") || o.get("sale").getAsBoolean()) forSale.put(idx, e);
            } catch (Exception e) {
                failed++;
                log.warning("catalog: item #" + idx + " (" + name + ") failed to load, not for sale: " + e);
            }
        }
        for (JsonObject o : boxes) {
            int idx = o.get("i").getAsInt();
            String name = o.get("n").getAsString();
            try {
                Lootbox box = loadBox(name, o, all, log);
                forSale.put(idx, new Entry(idx, o.get("p").getAsLong(), name, null, box));
            } catch (Exception e) {
                failed++;
                log.warning("catalog: lootbox #" + idx + " (" + name + ") failed to load, not for sale: " + e);
            }
        }
        if (failed > 0) log.warning("catalog: " + failed + " item(s) skipped");
        return new Catalog(root.get("v").getAsString(), rules, Collections.unmodifiableMap(forSale));
    }

    /**
     * prizes are {"i":idx} (a catalog item) or {"g":"minecraft:dirt", "c":64, "n":label} (/give syntax).
     * a prize that fails is dropped from its tier with a warning, an empty tier fails the box:
     * a box that can't pay out what the site advertises shouldn't be sold.
     */
    private static Lootbox loadBox(String name, JsonObject o, Map<Integer, Entry> items, Logger log) {
        List<Lootbox.Tier> tiers = new ArrayList<>();
        for (JsonElement te : o.getAsJsonArray("box")) {
            JsonObject t = te.getAsJsonObject();
            String tier = t.get("t").getAsString();
            List<Lootbox.Prize> prizes = new ArrayList<>();
            for (JsonElement pe : t.getAsJsonArray("x")) {
                JsonObject p = pe.getAsJsonObject();
                if (p.has("i")) {
                    Entry e = items.get(p.get("i").getAsInt());
                    if (e == null) {
                        log.warning("catalog: lootbox " + name + " / " + tier + ": item #" + p.get("i") + " didn't load, dropped");
                        continue;
                    }
                    prizes.add(new Lootbox.Prize(e.name(), e.template()));
                } else {
                    String give = p.get("g").getAsString();
                    try {
                        ItemStack s = Bukkit.getItemFactory().createItemStack(give);
                        s.setAmount(Math.max(1, Math.min(p.get("c").getAsInt(), s.getMaxStackSize())));
                        prizes.add(new Lootbox.Prize(p.get("n").getAsString(), s));
                    } catch (Exception ex) {
                        log.warning("catalog: lootbox " + name + " / " + tier + ": can't make '" + give + "' (" + ex.getMessage() + "), dropped");
                    }
                }
            }
            if (prizes.isEmpty()) throw new IllegalStateException("tier " + tier + " has no prizes left");
            tiers.add(new Lootbox.Tier(tier, t.get("w").getAsInt(), t.get("a").getAsBoolean(), List.copyOf(prizes)));
        }
        int rolls = o.has("r") ? o.get("r").getAsInt() : 1;
        int guarantee = o.has("g") ? o.get("g").getAsInt() : -1;
        return new Lootbox(name, tiers, rolls, guarantee);
    }

    private static void fixOversized(ItemStack stack, int idx, String name, boolean keep, Logger log) {
        int count = stack.getAmount(), max = stack.getMaxStackSize();
        if (count <= max) return;
        String what = "#" + idx + " " + name + " (" + stack.getType().getKey().getKey() + " x" + count + ", max stack " + max + ")";
        if (keep) {
            try {
                stack.setData(DataComponentTypes.MAX_STACK_SIZE, Math.min(99, count));
                if (stack.getAmount() == count) {
                    log.info("catalog: " + what + ": added max_stack_size " + Math.min(99, count) + " so the count survives");
                    return;
                }
            } catch (Exception e) {
                // e.g. damageable items can't be stackable
                log.info("catalog: " + what + ": can't make it stack (" + e.getMessage() + ")");
            }
        }
        stack.setAmount(max);
        log.info("catalog: " + what + ": sold as x" + max + ", like the game would clamp it");
    }
}
