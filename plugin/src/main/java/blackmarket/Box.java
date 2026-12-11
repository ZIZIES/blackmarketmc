package blackmarket;

import org.bukkit.Location;
import org.bukkit.World;
import org.bukkit.util.BoundingBox;

import java.util.Random;

/** Axis-aligned x/z rectangle, inclusive, always stored min..max. */
record Box(int x1, int x2, int z1, int z2) {

    static Box of(int xa, int xb, int za, int zb) {
        return new Box(Math.min(xa, xb), Math.max(xa, xb), Math.min(za, zb), Math.max(za, zb));
    }

    static Box square(int radius) {
        return new Box(-radius, radius, -radius, radius);
    }

    int width() { return x2 - x1; }

    int depth() { return z2 - z1; }

    boolean contains(double x, double z) {
        return x >= x1 && x <= x2 + 1 && z >= z1 && z <= z2 + 1;
    }

    boolean contains(Location l) {
        return contains(l.getX(), l.getZ());
    }

    /** true if the block column (x, z) is inside */
    boolean containsBlock(int x, int z) {
        return x >= x1 && x <= x2 && z >= z1 && z <= z2;
    }

    boolean intersectsChunk(int cx, int cz) {
        return (cx << 4) + 15 >= x1 && (cx << 4) <= x2 && (cz << 4) + 15 >= z1 && (cz << 4) <= z2;
    }

    boolean overlaps(BoundingBox b) {
        return b.getMaxX() >= x1 && b.getMinX() <= x2 + 1 && b.getMaxZ() >= z1 && b.getMinZ() <= z2 + 1;
    }

    /** half of the longer side, in chunks, rounded up */
    int halfExtentChunks() {
        return (Math.max(width(), depth()) / 2 + 15) >> 4;
    }

    Location center(World w) {
        return new Location(w, (x1 + x2) / 2.0, 64, (z1 + z2) / 2.0);
    }

    Location randomPoint(World w, Random r) {
        return new Location(w, x1 + r.nextInt(width() + 1), 64, z1 + r.nextInt(depth() + 1));
    }

    @Override
    public String toString() {
        return "x " + x1 + ".." + x2 + ", z " + z1 + ".." + z2;
    }
}
