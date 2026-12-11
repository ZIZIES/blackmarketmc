package blackmarket;

import com.google.gson.JsonObject;

import java.util.Locale;

/**
 * Shop rules. They come from catalog/shop.json through catalog.json, so the site and the
 * plugin always agree on them. Money is kept in centitokens (ct): 1 ct = 0.01 token, integers only.
 */
record Rules(String command, long tokenMoney, long minOrderCt, int maxSlots, int maxCommandLen,
             int randomRadius, long regionFeeCt, int farThreshold, long farFeePer1000Ct, int regionMinSide) {

    static Rules fromJson(JsonObject o) {
        return new Rules(
                o.get("command").getAsString(),
                o.get("token_money").getAsLong(),
                o.get("min_order_ct").getAsLong(),
                o.get("max_slots").getAsInt(),
                o.get("max_command_len").getAsInt(),
                o.get("random_radius").getAsInt(),
                o.get("region_fee_ct").getAsLong(),
                o.get("far_threshold").getAsInt(),
                o.get("far_fee_per_1000_ct").getAsLong(),
                o.get("region_min_side").getAsInt());
    }

    /** Same math, same operation order as deliveryFee() in site/app.js. Change both or neither. */
    long deliveryFeeCt(Box region) {
        if (region == null) return 0;
        double cx = (region.x1() + region.x2()) / 2.0;
        double cz = (region.z1() + region.z2()) / 2.0;
        double dist = Math.sqrt(cx * cx + cz * cz);
        long far = dist > farThreshold ? (long) Math.ceil((dist - farThreshold) / 1000.0 * farFeePer1000Ct) : 0;
        return regionFeeCt + far;
    }

    /** ct -> vault money. token_money is a multiple of 100 (the builder enforces it), so this is exact. */
    double money(long ct) {
        return (double) (ct * (tokenMoney / 100));
    }

    static String tokens(long ct) {
        return String.format(Locale.ROOT, "%d.%02d", ct / 100, ct % 100);
    }

    /** "3.25 tk ($3,250)" */
    String fmt(long ct) {
        return tokens(ct) + " tk ($" + String.format(Locale.ROOT, "%,d", ct * (tokenMoney / 100)) + ")";
    }
}
