package blackmarket;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * What the player typed, parsed but NOT priced. Prices only ever come from the Catalog.
 *
 * <pre>
 *   12:2,4,31:5                  idx[:qty] list, qty defaults to 1 ("x" or "*" also work as the separator)
 *   12:2,4 r 5000 10000 -3000 2000   same, delivered inside x 5000..10000, z -3000..2000
 * </pre>
 */
record Order(List<Line> lines, Box region) {

    record Line(int idx, int qty) {}

    private static final Pattern REGION =
            Pattern.compile("^(.*?)\\s+r\\s+(-?\\d{1,8})\\s+(-?\\d{1,8})\\s+(-?\\d{1,8})\\s+(-?\\d{1,8})\\s*$");
    private static final Pattern LINE = Pattern.compile("^(\\d{1,6})(?:[:x*](\\d{1,4}))?$");

    int slots() {
        int n = 0;
        for (Line l : lines) n += l.qty();
        return n;
    }

    /** @throws IllegalArgumentException with a message that's fine to show the player */
    static Order parse(String[] args) {
        String s = String.join(" ", args).trim().toLowerCase(Locale.ROOT);
        Box region = null;
        Matcher m = REGION.matcher(s);
        if (m.matches()) {
            s = m.group(1);
            region = Box.of(Integer.parseInt(m.group(2)), Integer.parseInt(m.group(3)),
                    Integer.parseInt(m.group(4)), Integer.parseInt(m.group(5)));
        } else if (s.matches("(.*\\s)?r(\\s.*)?")) {
            throw new IllegalArgumentException("region needs 4 numbers: r <x1> <x2> <z1> <z2>");
        }

        String cart = s.replaceAll("\\s+", "");
        Map<Integer, Integer> merged = new LinkedHashMap<>();
        for (String part : cart.split(",")) {
            if (part.isEmpty()) continue;
            Matcher pm = LINE.matcher(part);
            if (!pm.matches()) throw new IllegalArgumentException("can't read '" + part + "', expected idx or idx:qty");
            int idx = Integer.parseInt(pm.group(1));
            int qty = pm.group(2) == null ? 1 : Integer.parseInt(pm.group(2));
            if (qty < 1) throw new IllegalArgumentException("qty for #" + idx + " must be at least 1");
            merged.merge(idx, qty, Integer::sum);
        }
        if (merged.isEmpty()) throw new IllegalArgumentException("empty cart");

        List<Line> lines = new ArrayList<>(merged.size());
        merged.forEach((idx, qty) -> lines.add(new Line(idx, qty)));
        return new Order(List.copyOf(lines), region);
    }
}
