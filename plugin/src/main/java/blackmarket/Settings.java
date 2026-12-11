package blackmarket;

import org.bukkit.configuration.file.FileConfiguration;

import java.util.List;

/** config.yml: server-side knobs only. Prices and fees live in catalog.json. */
record Settings(String world, String siteUrl, boolean confirm, int confirmTimeoutSec, int cooldownSec,
                int maxConcurrent, boolean keepOversized, int stashSpacing, List<String> sources, int attempts, int locateRadiusChunks,
                int structureScanRadius, int dungeonScanRadius, int entityTimeoutTicks) {

    static Settings from(FileConfiguration c) {
        return new Settings(
                c.getString("world", "world"),
                c.getString("site-url", ""),
                c.getBoolean("confirm", true),
                Math.max(5, c.getInt("confirm-timeout-seconds", 60)),
                Math.max(0, c.getInt("cooldown-seconds", 5)),
                Math.max(1, c.getInt("max-concurrent-deliveries", 2)),
                !"clamp".equalsIgnoreCase(c.getString("oversized-stacks", "keep")),
                Math.max(0, c.getInt("stash-spacing", 96)),
                c.getStringList("sources"),
                Math.max(1, c.getInt("search.attempts", 4)),
                Math.clamp(c.getInt("search.locate-radius-chunks", 48), 1, 256),
                Math.clamp(c.getInt("search.structure-scan-radius-chunks", 2), 0, 6),
                Math.clamp(c.getInt("search.dungeon-scan-radius-chunks", 3), 0, 6),
                Math.max(1, c.getInt("search.entity-load-timeout-ticks", 100)));
    }
}
