#!/usr/bin/env python3
"""
catalog/kits.json -> real shulker box items, written into Librarian hotbar pages.

  python3 tools/kits.py                      # writes hotbars/hotbar.{4,5,6}.nbt (the project copy)
  python3 tools/kits.py --also DIR [DIR..]   # and the same pages into other hotbar folders (game instances)
  python3 tools/kits.py --check              # build everything, write nothing

kits.json:
  {"pages": {"4": "PvP Kits", ...},
   "kits": [{"name": "Meta PvP Kit", "page": "4", "color": "red", "price": 0.29,
             "lore": ["optional", "lines"], "blast": true,
             "slots": [{"s": 0, "id": "netherite_helmet", "c": 1, "ench": true, "trim": ["silence", "amethyst"]},
                       {"s": 9, "id": "splash_potion", "potion": "strong_turtle_master"}, ...]}]}

Gear marked ench gets the usual maxed "god" enchants for its type (see GOD below). The kit's
"blast" flag swaps leggings/boots protection for blast protection, "swift"/"soul" add
swift sneak / soul speed, "wb" gives maces wind burst 3. Kits fill pages in order, 81 per page
(9 rows x 9), and only pages listed in "pages" are ever written. Everything else in the hotbar
folder is left alone. Back up first: the old pages are overwritten.
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from build_catalog import (BYTE, COMPOUND, INT, LIST, STRING, encode_canonical, max_stack,  # noqa: E402
                           read_hotbar_page)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAGE_SLOTS = 81

COLORS = {"white", "orange", "magenta", "light_blue", "yellow", "lime", "pink", "gray", "light_gray",
          "cyan", "purple", "blue", "brown", "green", "red", "black"}

# glints on their own, "ench" on these means nothing
NATURAL_GLINT = {"enchanted_golden_apple", "end_crystal", "experience_bottle", "nether_star", "written_book",
                 "debug_stick", "enchanted_book", "potion", "splash_potion", "lingering_potion"}


def god(sid, kit, nth):
    """maxed enchants for a piece of gear. nth = how many of this id came before it in the kit"""
    e = {}
    blast = kit.get("blast")
    if sid.endswith("_helmet") or sid == "turtle_helmet":
        e = {"protection": 4, "respiration": 3, "aqua_affinity": 1}
    elif sid.endswith("_chestplate"):
        e = {"protection": 4}
    elif sid.endswith("_leggings"):
        e = {"blast_protection" if blast else "protection": 4}
        if kit.get("swift"):
            e["swift_sneak"] = 3
    elif sid.endswith("_boots"):
        e = {"blast_protection" if blast else "protection": 4, "feather_falling": 4, "depth_strider": 3}
        if kit.get("soul"):
            e["soul_speed"] = 3
    elif sid.endswith("_sword"):
        e = {"sharpness": 5, "looting": 3, "fire_aspect": 2, "sweeping_edge": 3}
    elif sid.endswith("_pickaxe"):
        e = {"efficiency": 5, "silk_touch" if nth % 2 == 0 else "fortune": 1 if nth % 2 == 0 else 3}
    elif sid.endswith("_axe"):
        e = {"efficiency": 5, "sharpness": 5}
    elif sid.endswith("_shovel"):
        e = {"efficiency": 5, "silk_touch": 1}
    elif sid.endswith("_hoe"):
        e = {"efficiency": 5, "fortune": 3}
    elif sid == "bow":
        e = {"power": 5, "punch": 2, "flame": 1, "infinity": 1}
    elif sid == "crossbow":
        e = {"quick_charge": 3, "multishot": 1}
    elif sid == "trident":
        e = {"loyalty": 3, "impaling": 5, "channeling": 1}
    elif sid == "mace":
        e = {"density" if nth % 2 == 0 else "breach": 5 if nth % 2 == 0 else 4}
        if kit.get("wb"):
            e["wind_burst"] = 3
    elif sid == "fishing_rod":
        e = {"lure": 3, "luck_of_the_sea": 3}
    elif sid == "shears":
        e = {"efficiency": 5}
    elif sid in ("elytra", "shield", "flint_and_steel", "brush", "carrot_on_a_stick", "warped_fungus_on_a_stick"):
        e = {}
    else:
        return None
    e.setdefault("unbreaking", 3)
    if not (sid == "bow" and "infinity" in e):  # vanilla: infinity and mending don't mix
        e["mending"] = 1
    return e


def text(t, color=None, bold=False):
    c = {"text": (STRING, t), "italic": (BYTE, 0)}
    if color:
        c["color"] = (STRING, color)
    if bold:
        c["bold"] = (BYTE, 1)
    return (COMPOUND, c)


def ns(x):
    return x if ":" in x else "minecraft:" + x


def inner_item(slot, kit, seen):
    sid = slot["id"].split(":")[-1]
    count = int(slot.get("c", 1))
    count = max(1, min(count, max_stack(sid)))  # kits stay survival-legal
    comp = {}
    nth = seen.get(sid, 0)
    seen[sid] = nth + 1
    if slot.get("ench") and sid not in NATURAL_GLINT:
        e = god(sid, kit, nth)
        if e:
            comp["minecraft:enchantments"] = (COMPOUND, {ns(k): (INT, v) for k, v in e.items()})
    if sid == "enchanted_book":
        books = slot.get("book") or {"mending": 1}
        comp["minecraft:stored_enchantments"] = (COMPOUND, {ns(k): (INT, v) for k, v in books.items()})
    if slot.get("potion"):
        comp["minecraft:potion_contents"] = (COMPOUND, {"potion": (STRING, ns(slot["potion"]))})
    if sid == "firework_rocket":
        comp["minecraft:fireworks"] = (COMPOUND, {"flight_duration": (BYTE, int(slot.get("flight", 3)))})
    if slot.get("trim"):
        pattern, material = slot["trim"]
        comp["minecraft:trim"] = (COMPOUND, {"pattern": (STRING, ns(pattern)), "material": (STRING, ns(material))})
    if slot.get("color") and sid.startswith("leather_"):
        comp["minecraft:dyed_color"] = (INT, int(slot["color"].lstrip("#"), 16))
    it = {"id": (STRING, ns(sid))}
    if count > 1:
        it["count"] = (INT, count)
    if comp:
        it["components"] = (COMPOUND, comp)
    return (COMPOUND, it)


def kit_item(kit):
    color = kit.get("color", "")
    box = "minecraft:%s_shulker_box" % color if color in COLORS else "minecraft:shulker_box"
    seen, rows, used = {}, [], set()
    for slot in sorted(kit["slots"], key=lambda x: x["s"]):
        s = int(slot["s"])
        if not 0 <= s < 27 or s in used:
            raise ValueError("%s: bad or duplicate slot %s" % (kit["name"], s))
        used.add(s)
        rows.append((COMPOUND, {"slot": (INT, s), "item": inner_item(slot, kit, seen)}))
    comp = {
        "minecraft:custom_name": text(kit["name"], kit.get("name_color", "gold"), bold=True),
        "minecraft:container": (LIST, (COMPOUND, [r[1] for r in rows])),
    }
    lore = kit.get("lore") or []
    if lore:
        comp["minecraft:lore"] = (LIST, (COMPOUND, [text(line, "gray")[1] for line in lore]))
    return {"id": (STRING, box), "count": (INT, 1), "components": (COMPOUND, comp)}


def page_bytes(items, data_version):
    """9 rows of 9, empty slots as {} like vanilla writes them"""
    items = items + [None] * (PAGE_SLOTS - len(items))
    root = {"DataVersion": (INT, data_version)}
    for r in range(9):
        row = [it if it is not None else {} for it in items[r * 9:(r + 1) * 9]]
        root[str(r)] = (LIST, (COMPOUND, row))
    return b"\x0a\x00\x00" + encode_canonical(COMPOUND, root)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--kits", default=os.path.join(ROOT, "catalog", "kits.json"))
    ap.add_argument("--hotbars", default=os.path.join(ROOT, "hotbars"))
    ap.add_argument("--also", nargs="*", default=[], help="more hotbar folders to write the same pages into")
    ap.add_argument("--check", action="store_true", help="build, don't write")
    args = ap.parse_args()

    spec = json.load(open(args.kits, encoding="utf-8"))
    pages = [p for p in spec["pages"]]
    by_page = {p: [] for p in pages}
    for k in spec["kits"]:
        p = str(k["page"])
        if p not in by_page:
            sys.exit("%s: page %s isn't in pages %s (only those get written)" % (k["name"], p, pages))
        by_page[p].append(kit_item(k))
    for p, its in by_page.items():
        if len(its) > PAGE_SLOTS:
            sys.exit("page %s has %d kits, max %d" % (p, len(its), PAGE_SLOTS))

    # match the DataVersion the other pages were saved with, so the game datafixes them the same way
    dv = None
    for name in sorted(os.listdir(args.hotbars)):
        if name.startswith("hotbar.") and name.endswith(".nbt"):
            dv, _ = read_hotbar_page(os.path.join(args.hotbars, name))
            break
    if dv is None:
        sys.exit("no hotbar pages in %s to copy the DataVersion from" % args.hotbars)

    for p, its in by_page.items():
        print("page %s (%s): %d kits" % (p, spec["pages"][p], len(its)))
    if args.check:
        return
    for d in [args.hotbars] + args.also:
        for p, its in by_page.items():
            path = os.path.join(d, "hotbar.%s.nbt" % p)
            tmp = path + ".tmp"
            with open(tmp, "wb") as f:
                f.write(page_bytes(its, dv))
            os.replace(tmp, path)
        print("wrote pages %s into %s" % (",".join(by_page), d))


if __name__ == "__main__":
    main()
