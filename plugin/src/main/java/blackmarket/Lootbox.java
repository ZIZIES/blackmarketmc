package blackmarket;

import org.bukkit.inventory.ItemStack;

import java.util.ArrayList;
import java.util.List;
import java.util.Random;

/**
 * A catalog entry that rolls prizes instead of being one fixed item. The builder resolved
 * shop.json's tiers (idx lists, price ranges, give strings) into explicit prize lists, so what
 * the site shows is exactly what can roll here. One roll = pick a tier by weight, then a prize
 * uniformly. One unit bought = {@code rolls} rolls (27 = a full chest), and if {@code guarantee}
 * is set and no roll reached that tier, one random roll is redone from that tier up.
 */
final class Lootbox {

    record Prize(String label, ItemStack stack) {}

    record Tier(String name, int weight, boolean announce, List<Prize> prizes) {}

    record Roll(Lootbox box, Tier tier, Prize prize) {
        ItemStack newStack() { return prize.stack().clone(); }

        double chance() { return (double) tier.weight() / box.total; }

        /** "1 in 2000" odds of this tier */
        String odds() {
            long n = Math.round((double) box.total / tier.weight());
            return n <= 1 ? "100%" : "1 in " + n;
        }
    }

    final String name;
    final List<Tier> tiers;
    /** stacks per unit, 1 slot each */
    final int rolls;
    /** tier index (tiers go worst -> best), -1 = none */
    final int guarantee;
    private final int total;

    Lootbox(String name, List<Tier> tiers, int rolls, int guarantee) {
        if (tiers.isEmpty()) throw new IllegalArgumentException("no tiers");
        if (rolls < 1) throw new IllegalArgumentException("rolls < 1");
        if (guarantee >= tiers.size()) throw new IllegalArgumentException("guarantee past the last tier");
        this.name = name;
        this.tiers = List.copyOf(tiers);
        this.rolls = rolls;
        this.guarantee = guarantee;
        int t = 0;
        for (Tier tier : tiers) {
            if (tier.weight() <= 0) throw new IllegalArgumentException("tier " + tier.name() + " weight <= 0");
            t += tier.weight();
        }
        this.total = t;
    }

    /** everything one unit gives */
    List<Roll> open(Random rng) {
        List<Roll> out = new ArrayList<>(rolls);
        boolean hit = guarantee < 0;
        for (int i = 0; i < rolls; i++) {
            int t = pickTier(rng, 0);
            if (t >= Math.max(guarantee, 0)) hit = true;
            out.add(prize(rng, t));
        }
        if (!hit) out.set(rng.nextInt(rolls), prize(rng, pickTier(rng, guarantee)));
        return out;
    }

    /** a tier index >= from, by weight among those */
    private int pickTier(Random rng, int from) {
        int sum = 0;
        for (int i = from; i < tiers.size(); i++) sum += tiers.get(i).weight();
        int x = rng.nextInt(sum);
        for (int i = from; i < tiers.size(); i++) {
            x -= tiers.get(i).weight();
            if (x < 0) return i;
        }
        throw new IllegalStateException("unreachable: x < sum");
    }

    private Roll prize(Random rng, int t) {
        Tier tier = tiers.get(t);
        return new Roll(this, tier, tier.prizes().get(rng.nextInt(tier.prizes().size())));
    }
}
