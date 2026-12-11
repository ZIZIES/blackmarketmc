package blackmarket;

import net.kyori.adventure.text.Component;
import net.kyori.adventure.text.format.NamedTextColor;
import net.kyori.adventure.text.format.TextColor;
import net.kyori.adventure.text.serializer.plain.PlainTextComponentSerializer;

/** Chat lines. Plain ASCII on purpose: Bedrock (Geyser) fonts are picky. */
final class Msg {
    private static final Component PREFIX = Component.text("[bm] ", NamedTextColor.DARK_GREEN);

    private Msg() {}

    static Component line(String s, TextColor c) {
        return PREFIX.append(Component.text(s, c));
    }

    static Component ok(String s) { return line(s, NamedTextColor.GREEN); }

    static Component info(String s) { return line(s, NamedTextColor.GRAY); }

    static Component warn(String s) { return line(s, NamedTextColor.YELLOW); }

    static Component err(String s) { return line(s, NamedTextColor.RED); }

    static String plain(Component c) {
        return PlainTextComponentSerializer.plainText().serialize(c);
    }
}
