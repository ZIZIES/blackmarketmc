package blackmarket;

import java.util.List;

/** An order priced against one catalog version. Confirming re-checks that version. */
record Quote(Order order, List<Priced> lines, long itemsCt, long feeCt, Rules rules, String catalogVersion,
             long expiresAtMillis) {

    record Priced(Catalog.Entry entry, int qty) {
        long ct() { return entry.priceCt() * qty; }
    }

    long totalCt() { return itemsCt + feeCt; }

    /** container slots the whole order fills (a 27-roll lootbox is 27) */
    int slots() {
        int n = 0;
        for (Priced p : lines) n += p.entry().slots() * p.qty();
        return n;
    }

    /** "12:2,4" the way the site writes it, for logs */
    String cartString() {
        StringBuilder sb = new StringBuilder();
        for (Priced p : lines) {
            if (!sb.isEmpty()) sb.append(',');
            sb.append(p.entry().idx());
            if (p.qty() > 1) sb.append(':').append(p.qty());
        }
        return sb.toString();
    }
}
