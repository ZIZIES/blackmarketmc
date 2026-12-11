#!/usr/bin/env python3
"""
build_catalog.py - turn Librarian hotbar pages into the shop catalog.

    python3 tools/build_catalog.py

reads   hotbars/hotbar.*.nbt      (Librarian pages, uncompressed NBT, 1.20.5+ component format)
        catalog/shop.json         (YOU edit this: prices, page names, hidden flags, fee rules)
writes  catalog/shop.json         (new items appended with the next free idx + default price)
        site/catalog.json         (display data for the static site, no raw NBT)
        plugin/catalog.json       (idx -> price + exact item bytes for the Paper plugin)

indexes are stable: an item is identified by a hash of its canonical NBT (compound keys
sorted), new items get max(idx)+1, and an idx is never reused. so a command copied from an
old version of the site can't buy a different item than the one it was made for.

item bytes for the plugin are sliced straight out of the hotbar file (no re-encode), wrapped
as {<item fields>, DataVersion} and gzipped: exactly what Paper's ItemStack.deserializeBytes
reads, and Paper datafixes them up to the server's version on load.
"""

import argparse
import base64
import glob
import gzip
import hashlib
import json
import os
import re
import struct
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# ---------------------------------------------------------------- nbt reader
# values: byte/short/int/long/float/double -> int/float, string -> str,
# list -> (elem_type, [values]), compound -> {name: (type, value)}, arrays -> [ints]

END, BYTE, SHORT, INT, LONG, FLOAT, DOUBLE, BYTE_ARRAY, STRING, LIST, COMPOUND, INT_ARRAY, LONG_ARRAY = range(13)
_FMT = {BYTE: ">b", SHORT: ">h", INT: ">i", LONG: ">q", FLOAT: ">f", DOUBLE: ">d"}


def _read_str(b, p):
    n = struct.unpack_from(">H", b, p)[0]
    p += 2
    # java "modified utf-8"; plain utf-8 decode is right for everything but lone surrogates / NULs
    return b[p:p + n].decode("utf-8", "surrogatepass"), p + n


def read_payload(b, p, t):
    if t in _FMT:
        f = _FMT[t]
        return struct.unpack_from(f, b, p)[0], p + struct.calcsize(f)
    if t == STRING:
        return _read_str(b, p)
    if t == BYTE_ARRAY:
        n = struct.unpack_from(">i", b, p)[0]
        return list(b[p + 4:p + 4 + n]), p + 4 + n
    if t == INT_ARRAY or t == LONG_ARRAY:
        n = struct.unpack_from(">i", b, p)[0]
        f = ">%d%s" % (n, "i" if t == INT_ARRAY else "q")
        return list(struct.unpack_from(f, b, p + 4)), p + 4 + struct.calcsize(f)
    if t == LIST:
        et, n = struct.unpack_from(">Bi", b, p)
        p += 5
        out = []
        for _ in range(n):
            v, p = read_payload(b, p, et)
            out.append(v)
        return (et, out), p
    if t == COMPOUND:
        d = {}
        while True:
            tt = b[p]
            p += 1
            if tt == END:
                return d, p
            k, p = _read_str(b, p)
            v, p = read_payload(b, p, tt)
            d[k] = (tt, v)
    raise ValueError("bad nbt tag type %d at %d" % (t, p))


def encode_canonical(t, v):
    """re-encode with compound keys sorted. only used for hashing, never shipped."""
    if t in _FMT:
        return struct.pack(_FMT[t], v)
    if t == STRING:
        e = v.encode("utf-8", "surrogatepass")
        return struct.pack(">H", len(e)) + e
    if t == BYTE_ARRAY:
        return struct.pack(">i", len(v)) + bytes(x & 0xFF for x in v)
    if t == INT_ARRAY:
        return struct.pack(">i%di" % len(v), len(v), *v)
    if t == LONG_ARRAY:
        return struct.pack(">i%dq" % len(v), len(v), *v)
    if t == LIST:
        et, items = v
        return struct.pack(">Bi", et, len(items)) + b"".join(encode_canonical(et, x) for x in items)
    if t == COMPOUND:
        out = []
        for k in sorted(v):
            tt, vv = v[k]
            ke = k.encode("utf-8", "surrogatepass")
            out.append(struct.pack(">BH", tt, len(ke)) + ke + encode_canonical(tt, vv))
        return b"".join(out) + b"\x00"
    raise ValueError(t)


def plain(t, v):
    """typed tree -> plain python (dict/list/str/num) for reading text components etc."""
    if t == COMPOUND:
        return {k: plain(tt, vv) for k, (tt, vv) in v.items()}
    if t == LIST:
        et, items = v
        return [plain(et, x) for x in items]
    return v


def read_hotbar_page(path):
    """-> (data_version, [(row, slot, raw_item_payload_bytes, typed_compound)])"""
    b = open(path, "rb").read()
    if b[:2] == b"\x1f\x8b":
        b = gzip.decompress(b)
    if b[0] != COMPOUND:
        raise ValueError("%s: root is not a compound" % path)
    _, p = _read_str(b, 1)
    dv = None
    items = []
    while True:
        t = b[p]
        p += 1
        if t == END:
            break
        key, p = _read_str(b, p)
        if t == LIST and key.isdigit():
            et, n = struct.unpack_from(">Bi", b, p)
            p += 5
            for slot in range(n):
                start = p
                v, p = read_payload(b, p, et)
                if et == COMPOUND and v.get("id"):
                    items.append((int(key), slot, b[start:p], v))
        else:
            v, p = read_payload(b, p, t)
            if key == "DataVersion":
                dv = v
    return dv, items


# ---------------------------------------------------------------- text components

COLORS = {
    "black": "#000000", "dark_blue": "#0000AA", "dark_green": "#00AA00", "dark_aqua": "#00AAAA",
    "dark_red": "#AA0000", "dark_purple": "#AA00AA", "gold": "#FFAA00", "gray": "#AAAAAA",
    "dark_gray": "#555555", "blue": "#5555FF", "green": "#55FF55", "aqua": "#55FFFF",
    "red": "#FF5555", "light_purple": "#FF55FF", "yellow": "#FFFF55", "white": "#FFFFFF",
}
LEGACY = dict(zip("0123456789abcdef", COLORS.values()))
FLAG_KEYS = (("bold", "b"), ("italic", "i"), ("underlined", "u"), ("strikethrough", "s"), ("obfuscated", "k"))
LEGACY_FLAGS = {"l": "b", "o": "i", "n": "u", "m": "s", "k": "k"}


def _style(comp, base):
    st = dict(base)
    c = comp.get("color")
    if isinstance(c, str):
        st["c"] = COLORS.get(c, c if c.startswith("#") else st.get("c"))
    for k, f in FLAG_KEYS:
        if k in comp:
            st[f] = bool(comp[k])
    return st


def _emit(out, text, st):
    """split legacy section-sign codes out of literal text, append [text, color, flags] segs."""
    parts = re.split("(§.)", text)
    for part in parts:
        if len(part) == 2 and part[0] == "§":
            code = part[1].lower()
            if code in LEGACY:
                st = {"c": LEGACY[code]}
            elif code in LEGACY_FLAGS:
                st = dict(st, **{LEGACY_FLAGS[code]: True})
            elif code == "r":
                st = {}
            continue
        if not part:
            continue
        flags = "".join(f for _, f in FLAG_KEYS if st.get(f))
        seg = [part, st.get("c"), flags]
        if out and out[-1][1] == seg[1] and out[-1][2] == seg[2]:
            out[-1][0] += part
        else:
            out.append(seg)
    return st


def flatten(comp, base=None, out=None):
    """text component (string | list | compound) -> [[text, color|None, flags], ...]"""
    out = [] if out is None else out
    base = base or {}
    if isinstance(comp, str):
        _emit(out, comp, base)
    elif isinstance(comp, list):
        if comp:
            # list form: first element is the parent, the rest inherit its style
            first = comp[0]
            st = _style(first, base) if isinstance(first, dict) else base
            flatten(first, base, out)
            for x in comp[1:]:
                flatten(x, st, out)
    elif isinstance(comp, dict):
        st = _style(comp, base)
        if "text" in comp:
            _emit(out, str(comp["text"]), st)
        elif "translate" in comp:
            fb = comp.get("fallback")
            _emit(out, fb if fb else pretty_id(str(comp["translate"]).split(".")[-1]), st)
        elif "keybind" in comp:
            _emit(out, "[" + str(comp["keybind"]) + "]", st)
        for x in comp.get("extra", []):
            flatten(x, st, out)
    return out


def seg_text(segs):
    return "".join(s[0] for s in segs)


def pretty_id(i):
    return i.split(":")[-1].replace("_", " ").title()


def short_id(i):
    return i[10:] if i.startswith("minecraft:") else i


def enchant_list(c):
    out = []
    for key in ("minecraft:enchantments", "minecraft:stored_enchantments"):
        e = c.get(key)
        if not isinstance(e, dict):
            continue
        levels = e.get("levels", e)  # pre-1.21.5 nested {levels:{}}, newer is the map itself
        for name, lvl in levels.items():
            if isinstance(lvl, int):
                out.append("%s %d" % (pretty_id(name), lvl))
    return out


def item_name_segs(item):
    """display name, falling back past blank custom names (lore-art items love those)"""
    c = item.get("components", {}) or {}
    cands = []
    if "minecraft:custom_name" in c:
        cands.append(flatten(c["minecraft:custom_name"], {"i": True}))
    if "minecraft:item_name" in c:
        cands.append(flatten(c["minecraft:item_name"]))
    wb = c.get("minecraft:written_book_content")
    if isinstance(wb, dict) and wb.get("title"):
        title = wb["title"]
        cands.append([[title.get("raw", "") if isinstance(title, dict) else str(title), "#FFFF55", ""]])
    for segs in cands:
        if seg_text(segs).strip():
            return segs
    return [[pretty_id(item["id"]), None, ""]]


def container_slots(c):
    """[(slot, item_dict)] from container / bundle components"""
    out = []
    for s in c.get("minecraft:container", []) or []:
        if isinstance(s, dict) and isinstance(s.get("item"), dict):
            out.append((s.get("slot", len(out)), s["item"]))
    for i, it in enumerate(c.get("minecraft:bundle_contents", []) or []):
        if isinstance(it, dict):
            out.append((i, it))
    return out


# ---------------------------------------------------------------- legality
# what no_illegal blocks: stuff that can't exist in survival AND is op or admin-only.
VANILLA_MAX = {
    "protection": 4, "fire_protection": 4, "feather_falling": 4, "blast_protection": 4, "projectile_protection": 4,
    "respiration": 3, "aqua_affinity": 1, "thorns": 3, "depth_strider": 3, "frost_walker": 2, "binding_curse": 1,
    "soul_speed": 3, "swift_sneak": 3, "sharpness": 5, "smite": 5, "bane_of_arthropods": 5, "knockback": 2,
    "fire_aspect": 2, "looting": 3, "sweeping_edge": 3, "efficiency": 5, "silk_touch": 1, "unbreaking": 3,
    "fortune": 3, "power": 5, "punch": 2, "flame": 1, "infinity": 1, "luck_of_the_sea": 3, "lure": 3,
    "loyalty": 3, "impaling": 5, "riptide": 3, "channeling": 1, "multishot": 1, "quick_charge": 3,
    "piercing": 4, "mending": 1, "vanishing_curse": 1, "density": 5, "breach": 4, "wind_burst": 3, "lunge": 3,
}
ADMIN = {
    "command_block", "chain_command_block", "repeating_command_block", "command_block_minecart", "structure_block",
    "structure_void", "jigsaw", "barrier", "bedrock", "light", "debug_stick", "spawner", "trial_spawner", "vault",
    "end_portal_frame", "reinforced_deepslate", "knowledge_book", "test_block", "test_instance_block",
    "petrified_oak_slab",
}
ONE = {
    "totem_of_undying", "potion", "splash_potion", "lingering_potion", "enchanted_book", "elytra", "bow", "crossbow",
    "trident", "mace", "shield", "fishing_rod", "saddle", "cake", "minecart", "carrot_on_a_stick",
    "warped_fungus_on_a_stick", "flint_and_steel", "shears", "spyglass", "brush", "goat_horn", "bundle",
    "writable_book", "turtle_helmet", "wolf_armor", "suspicious_stew", "mushroom_stew", "rabbit_stew",
    "beetroot_soup", "debug_stick",
}
ONE_SUFFIX = ("_helmet", "_chestplate", "_leggings", "_boots", "_sword", "_pickaxe", "_axe", "_shovel", "_hoe",
              "shulker_box", "_bucket", "_boat", "_raft", "_bed", "_minecart", "_horse_armor", "_harness", "_spear",
              "_bundle")
SIXTEEN = {"ender_pearl", "snowball", "egg", "blue_egg", "brown_egg", "armor_stand", "bucket", "honey_bottle",
           "written_book"}
SIXTEEN_SUFFIX = ("_sign", "_banner")


def max_stack(sid):
    if sid in ONE or sid.endswith(ONE_SUFFIX) or sid.startswith("music_disc_"):
        return 1
    if sid in SIXTEEN or sid.endswith(SIXTEEN_SUFFIX):
        return 16
    return 64


def illegal_reason(item, depth=0):
    """first reason this item (or anything inside it) can't exist in survival, else None"""
    sid = short_id(item.get("id", "?"))
    c = item.get("components", {}) or {}
    if sid in ADMIN:
        return sid.replace("_", " ")
    if sid.endswith("_spawn_egg"):
        return "spawn eggs"
    # overstacked unstackables (63 swords, 64 totems in a slot) are op. 64 signs instead of 16 aren't
    if depth > 0 and (item.get("count", 1) > 64 or (max_stack(sid) == 1 and item.get("count", 1) > 1)):
        return "%s stacked to %d" % (sid.replace("_", " "), item.get("count", 1))
    if "minecraft:max_stack_size" in c:
        return "modified stack size"
    if "minecraft:attribute_modifiers" in c:
        return "attribute-modded %s" % sid.replace("_", " ")
    for key in ("minecraft:enchantments", "minecraft:stored_enchantments"):
        e = c.get(key)
        if isinstance(e, dict):
            for name, lvl in e.get("levels", e).items():
                if isinstance(lvl, int) and lvl > VANILLA_MAX.get(name.split(":")[-1], 5):
                    return "%s %d" % (name.split(":")[-1].replace("_", " "), lvl)
    pc = c.get("minecraft:potion_contents")
    if isinstance(pc, dict):
        for eff in pc.get("custom_effects", []) or []:
            if isinstance(eff, dict) and eff.get("amplifier", 0) > 4:
                return "potion amplifier %d" % eff.get("amplifier", 0)
    for _, sub in container_slots(c):
        r = illegal_reason(sub, depth + 1)
        if r:
            return r
    return None


# ---------------------------------------------------------------- catalog

LORE_MAX_LINES = 64
LORE_MAX_CHARS = 12000  # per item; pixel-art lore is huge and the site doesn't need all of it


def lore_segs(c):
    lines, chars, cut = [], 0, 0
    for line in c.get("minecraft:lore", []) or []:
        segs = flatten(line, {"c": COLORS["dark_purple"], "i": True})
        n = len(seg_text(segs))
        if len(lines) >= LORE_MAX_LINES or chars + n > LORE_MAX_CHARS:
            cut += 1
            continue
        chars += n
        lines.append(segs)
    return lines, cut


def inner_view(c):
    rows = []
    for slot, it in container_slots(c):
        ic = it.get("components", {}) or {}
        nested = len(container_slots(ic))
        row = {"s": slot, "id": short_id(it.get("id", "?")), "c": it.get("count", 1)}
        if "minecraft:custom_name" in ic or "minecraft:item_name" in ic:
            row["n"] = seg_text(item_name_segs(it))[:80]
        ench = enchant_list(ic)
        if ench:
            row["e"] = ench[:12]
        if nested:
            row["k"] = nested
        rows.append(row)
    return rows


def fmt_tokens(ct):
    return "%d.%02d" % (ct // 100, ct % 100)


def tokens_to_ct(x, what):
    ct = round(float(x) * 100)
    if ct < 0 or abs(ct - float(x) * 100) > 1e-6:
        sys.exit("%s: %r is not a non-negative amount with at most 2 decimals" % (what, x))
    return ct


DEFAULT_SHOP = {
    "_readme": [
        "edit prices/page names/rules here, then rerun tools/build_catalog.py.",
        "prices are in tokens (1 token = rules.token_money of vault money), 2 decimals max.",
        "items: idx is permanent. set hidden:true to pull an item from sale, title:\"...\" to rename it on the site + in chat.",
        "filters: only_shulkers / no_illegal block items automatically (new ones too). blocked:\"why\" shows the reason.",
        "  sale:true on an item overrides the filters (hidden:true still wins).",
        "name/page are refreshed by the script from the item itself, don't bother editing them.",
        "items marked missing:true are no longer in any hotbar and are left out of the catalogs.",
        "lootboxes: each unit rolls one prize server-side. tier weights are relative. a tier's prizes come from",
        "  idx:[...] (hidden items allowed, makes lootbox-exclusives), from/to (every for-sale item in that price",
        "  range, so new items join automatically) and give:[\"minecraft:dirt 64\"] (/give syntax + count).",
        "  every prize in a tier is equally likely. announce:true broadcasts the pull to the server.",
    ],
    "default_price": 1.0,
    "rules": {
        "command": "bm",
        "token_money": 1000,
        "min_order": 0.01,
        "max_slots": 54,
        "max_command_len": 256,
        "random_radius": 10000,
        "region_fee": 0.25,
        "far_threshold": 20000,
        "far_fee_per_1000": 0.05,
        "region_min_side": 64,
    },
    "filters": {"only_shulkers": False, "no_illegal": False},
    "pages": {},
    "items": [],
    "lootboxes": [],
}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--hotbars", default=os.path.join(ROOT, "hotbars"))
    ap.add_argument("--shop", default=os.path.join(ROOT, "catalog", "shop.json"))
    ap.add_argument("--site-out", default=os.path.join(ROOT, "site", "catalog.json"))
    ap.add_argument("--plugin-out", default=os.path.join(ROOT, "plugin", "catalog.json"))
    args = ap.parse_args()

    shop = DEFAULT_SHOP
    if os.path.exists(args.shop):
        with open(args.shop, encoding="utf-8") as f:
            shop = json.load(f)
    for k, v in DEFAULT_SHOP["rules"].items():
        shop.setdefault("rules", {}).setdefault(k, v)
    shop.setdefault("pages", {})
    shop.setdefault("items", [])
    shop.setdefault("lootboxes", [])
    shop.setdefault("filters", dict(DEFAULT_SHOP["filters"]))
    shop.setdefault("default_price", 1.0)

    # ---- read every page, dedupe identical items
    pages = sorted(glob.glob(os.path.join(args.hotbars, "hotbar.*.nbt")),
                   key=lambda p: int(re.search(r"hotbar\.(-?\d+)\.nbt$", p).group(1)))
    if not pages:
        sys.exit("no hotbar.*.nbt in " + args.hotbars)

    found = {}  # key -> dict
    data_version = None
    for path in pages:
        page = re.search(r"hotbar\.(-?\d+)\.nbt$", path).group(1)
        dv, items = read_hotbar_page(path)
        if dv is None:
            sys.exit("%s has no DataVersion" % path)
        if data_version not in (None, dv):
            # different MC versions per page would need per-item DataVersion; we store it per item anyway
            print("note: %s has DataVersion %d (others %d)" % (path, dv, data_version))
        data_version = dv
        shop["pages"].setdefault(page, "Page " + page)
        for row, slot, raw, typed in items:
            key = hashlib.sha256(encode_canonical(COMPOUND, typed)).hexdigest()[:16]
            if key in found:
                found[key]["dupes"] += 1
                continue
            found[key] = {"page": page, "row": row, "slot": slot, "raw": raw, "dv": dv,
                          "item": plain(COMPOUND, typed), "dupes": 0}

    # ---- stable indexes
    by_key = {e["key"]: e for e in shop["items"]}
    next_idx = max([o["idx"] for o in shop.get("loose", []) if "idx" in o] + [e["idx"] for e in shop["items"]] + [b["idx"] for b in shop["lootboxes"] if "idx" in b]
                   + [z["idx"] for b in shop["lootboxes"] for z in b.get("sizes", []) if "idx" in z]
                   + list(shop.get("retired_idx", [])),
                   default=-1) + 1
    new = []
    for key, f in found.items():  # dict order = page, row, slot order
        e = by_key.get(key)
        if e is None:
            e = {"idx": next_idx, "key": key, "price": shop["default_price"], "hidden": False}
            next_idx += 1
            shop["items"].append(e)
            by_key[key] = e
            new.append(e)
        e["name"] = seg_text(item_name_segs(f["item"]))[:80]
        e["page"] = f["page"]
        e.pop("missing", None)
    missing = [e for e in shop["items"] if e["key"] not in found]
    for e in missing:
        e["missing"] = True

    rules = shop["rules"]
    rules_out = {
        "command": str(rules["command"]),
        "token_money": int(rules["token_money"]),
        "min_order_ct": tokens_to_ct(rules["min_order"], "rules.min_order"),
        "max_slots": int(rules["max_slots"]),
        "max_command_len": int(rules["max_command_len"]),
        "random_radius": int(rules["random_radius"]),
        "region_fee_ct": tokens_to_ct(rules["region_fee"], "rules.region_fee"),
        "far_threshold": int(rules["far_threshold"]),
        "far_fee_per_1000_ct": tokens_to_ct(rules["far_fee_per_1000"], "rules.far_fee_per_1000"),
        "region_min_side": int(rules["region_min_side"]),
    }
    if rules_out["token_money"] % 100:
        sys.exit("rules.token_money must be a multiple of 100 so 0.01 token is a whole amount")

    # ---- filters: blocked items stay in shop.json (idx kept) but aren't sold
    filters = shop["filters"]
    for e in shop["items"]:
        e.pop("blocked", None)
        if e.get("missing") or e.get("sale"):
            continue
        it = found[e["key"]]["item"]
        reason = None
        if filters.get("only_shulkers") and not it["id"].endswith("shulker_box"):
            reason = "not a shulker"
        elif filters.get("no_illegal"):
            r = illegal_reason(it)
            reason = r and "illegal: " + r
        if reason:
            e["blocked"] = reason

    def on_sale(e):
        return not (e.get("missing") or e.get("hidden") or e.get("blocked"))

    # ---- outputs
    site_items, plugin_items = [], []
    by_idx = {e["idx"]: e for e in shop["items"] if not e.get("missing")}

    def display_name(e):
        return str(e.get("title") or "").strip() or e["name"] or pretty_id(found[e["key"]]["item"]["id"])

    def plugin_item(e, sale):
        f = found[e["key"]]
        blob = (b"\x0a\x00\x00" + f["raw"][:-1]  # item compound minus its TAG_End
                + b"\x03\x00\x0bDataVersion" + struct.pack(">i", f["dv"]) + b"\x00")
        o = {"i": e["idx"], "p": tokens_to_ct(e["price"], "price of idx %d" % e["idx"]), "n": display_name(e),
             "nbt": base64.b64encode(gzip.compress(blob, 9, mtime=0)).decode()}
        if not sale:
            o["sale"] = False
        return o

    def site_item(e):
        f = found[e["key"]]
        it = f["item"]
        c = it.get("components", {}) or {}
        title = str(e.get("title") or "").strip()
        lore, lore_cut = lore_segs(c)
        s = {"i": e["idx"], "p": tokens_to_ct(e["price"], "price of idx %d" % e["idx"]), "pg": f["page"],
             "id": short_id(it["id"]), "c": it.get("count", 1),
             "n": [[title, None, ""]] if title else item_name_segs(it)}
        if lore:
            s["l"] = lore
        if lore_cut:
            s["lc"] = lore_cut
        inner = inner_view(c)
        if inner:
            s["in"] = inner
        ench = enchant_list(c)
        if ench:
            s["e"] = ench
        return s

    for e in sorted(shop["items"], key=lambda e: e["idx"]):
        if not on_sale(e):
            continue
        site_items.append(site_item(e))
        plugin_items.append(plugin_item(e, True))

    # ---- lootboxes: resolve every tier into an explicit prize list, same for site + plugin.
    # a box sells as itself (1 roll) plus any "sizes": more rolls per unit, optionally with a
    # guaranteed minimum tier. every size has its own permanent idx and costs 1 slot per roll.
    exclusive = {}  # idx -> [box names], prizes you can't buy on their own
    ev_report = []
    box_idx = set()

    def claim_idx(o, what):
        nonlocal next_idx
        if "idx" not in o:
            o["idx"] = next_idx
            next_idx += 1
        if o["idx"] in by_idx or o["idx"] in box_idx or o["idx"] in shop.get("retired_idx", []):
            sys.exit("%s: idx %d is already taken" % (what, o["idx"]))
        box_idx.add(o["idx"])
        return o["idx"]

    for bn, b in enumerate(shop["lootboxes"]):
        name = b.get("name") or "Lootbox"
        total = sum(int(t["weight"]) for t in b["tiers"])
        if total <= 0:
            sys.exit("lootbox %s: weights add up to 0" % name)
        site_tiers, plugin_tiers, probs, avgs = [], [], [], []
        for t in b["tiers"]:
            w = int(t["weight"])
            if w <= 0:
                sys.exit("lootbox %s tier %s: weight must be > 0" % (name, t.get("name")))
            site_x, plugin_x, values = [], [], []
            seen = set()
            ids = list(t.get("idx", []))
            if "from" in t or "to" in t:
                lo = tokens_to_ct(t.get("from", 0), "from")
                hi = tokens_to_ct(t["to"], "to") if "to" in t else 1 << 60
                ids += [e["idx"] for e in sorted(by_idx.values(), key=lambda e: e["idx"])
                        if on_sale(e) and lo <= tokens_to_ct(e["price"], "price") <= hi]
            for i in ids:
                if i in seen:
                    continue
                seen.add(i)
                e = by_idx.get(i)
                if e is None:
                    sys.exit("lootbox %s tier %s: no item #%s" % (name, t.get("name"), i))
                if not on_sale(e):  # explicit idx = lootbox-exclusive, allowed
                    if name not in exclusive.setdefault(i, []):
                        exclusive[i].append(name)
                it = found[e["key"]]["item"]
                site_x.append({"i": i, "n": display_name(e), "id": short_id(it["id"]), "c": it.get("count", 1)})
                plugin_x.append({"i": i})
                values.append(tokens_to_ct(e["price"], "price"))
            for fl in t.get("fill", []):
                # "brown minecraft:dirt [count]" -> a brown shulker with 27 stacks of dirt
                m = re.fullmatch(r"(\w+)\s+(\S+?)(?:\s+(\d+))?", fl.strip())
                if not m:
                    sys.exit("lootbox %s: can't read fill %r, expected '<color> <item> [count]'" % (name, fl))
                color, iid, n = m.group(1), m.group(2), m.group(3)
                iid = iid if ":" in iid else "minecraft:" + iid
                n = int(n) if n else max_stack(short_id(iid))
                slots = ",".join('{slot:%d,item:{id:"%s",count:%d}}' % (k, iid, n) for k in range(27))
                box_id = "minecraft:%s_shulker_box" % color if color != "plain" else "minecraft:shulker_box"
                label = "Shulker of " + pretty_id(iid)
                site_x.append({"n": label, "id": short_id(box_id), "c": 1})
                plugin_x.append({"g": "%s[container=[%s]]" % (box_id, slots), "c": 1, "n": label})
                values.append(float(t.get("worth", 0)) * 100)
            worth = float(t.get("worth", 0)) * 100  # ct, fractions ok: only used for the payout estimate
            for g in t.get("give", []):
                # "minecraft:dirt 64" or {"give": "minecraft:netherite_sword[enchantments={...}]", "n": "God Sword"}
                g, glabel = (g["give"], g.get("n")) if isinstance(g, dict) else (g, None)
                m = re.fullmatch(r"(.+?)(?:\s+(\d+))?", g.strip())
                give, count = m.group(1), int(m.group(2) or 1)
                gid = give.split("[", 1)[0]
                label = (glabel or pretty_id(gid)) + (" x%d" % count if count > 1 else "")
                sx = {"n": label, "id": short_id(gid), "c": count}
                if "enchantments=" in give:
                    sx["e"] = 1
                site_x.append(sx)
                plugin_x.append({"g": give, "c": count, "n": label})
                values.append(worth)
            if not plugin_x:
                sys.exit("lootbox %s tier %s: no prizes (empty price range?)" % (name, t.get("name")))
            probs.append(w / total)
            avgs.append(sum(values) / len(values))
            site_tiers.append({"t": t.get("name", "?"), "w": w, "a": bool(t.get("announce")), "x": site_x})
            plugin_tiers.append({"t": t.get("name", "?"), "w": w, "a": bool(t.get("announce")), "x": plugin_x})
        tier_names = [t.get("name", "?") for t in b["tiers"]]
        ev1 = sum(p * v for p, v in zip(probs, avgs))

        variants = [dict(b, sizes=None)] + [dict(sz) for sz in b.get("sizes", [])]
        for k, v in enumerate(variants):
            src = b if k == 0 else b["sizes"][k - 1]  # where the idx gets written back
            rolls = int(v.get("rolls", 1))
            vname = v.get("name") or (name if rolls == 1 or k == 0 else "%s x%d" % (name, rolls))
            idx = claim_idx(src, "lootbox " + vname)
            if not 1 <= rolls <= rules_out["max_slots"]:
                sys.exit("lootbox %s: rolls must be 1..%d" % (vname, rules_out["max_slots"]))
            price_ct = tokens_to_ct(v["price"], "lootbox %s price" % vname)
            g = -1
            ev = rolls * ev1
            if v.get("guarantee"):
                if v["guarantee"] not in tier_names:
                    sys.exit("lootbox %s: guarantee %r isn't one of its tiers %s" % (vname, v["guarantee"], tier_names))
                g = tier_names.index(v["guarantee"])
                # all rolls below g -> one gets rerolled from tiers >= g. exact expected value:
                q = sum(probs[:g])
                if 0 < q < 1:
                    lo = sum(p * a for p, a in zip(probs[:g], avgs[:g])) / q
                    hi = sum(p * a for p, a in zip(probs[g:], avgs[g:])) / (1 - q)
                    ev += q ** rolls * (hi - lo)
            si = {"i": idx, "p": price_ct, "pg": "loot", "id": "lootbox", "c": 1,
                  "n": [[vname, b.get("color"), "b"]], "d": v.get("description", b.get("description", "")),
                  "lb": site_tiers, "tw": total, "ev": round(ev), "o": bn * 100 + k}  # o: shop.json order
            pi = {"i": idx, "p": price_ct, "n": vname, "box": plugin_tiers}
            if rolls > 1:
                si["r"] = si["s"] = pi["r"] = rolls
            if g >= 0:
                si["g"] = pi["g"] = g
            site_items.append(si)
            plugin_items.append(pi)
            ev_report.append("  lootbox #%d %s: %s tk, expected value %s tk (%d%%)"
                             % (idx, vname, fmt_tokens(price_ct), fmt_tokens(round(ev)),
                                round(100 * ev / price_ct) if price_ct else 0))
    # ---- loose items: plain /give stacks, only sold as part of the site's bundles
    for o in shop.get("loose", []):
        idx = claim_idx(o, "loose item " + o["name"])
        price_ct = tokens_to_ct(o["price"], "price of " + o["name"])
        plugin_items.append({"i": idx, "p": price_ct, "n": o["name"], "give": o["give"], "c": o["count"]})
        s = {"i": idx, "p": price_ct, "pg": "loose", "loose": 1, "id": o["id"], "c": o["count"],
             "n": [[o["name"] + (" x%d" % o["count"] if o["count"] > 1 else ""), None, ""]]}
        if o.get("ench"):
            s["e"] = o["ench"]
        site_items.append(s)

    for i in sorted(exclusive):
        plugin_items.append(plugin_item(by_idx[i], False))
        s = site_item(by_idx[i])
        s["pg"] = "excl"
        s["x"] = exclusive[i]
        site_items.append(s)

    vh = hashlib.sha256(json.dumps([rules_out, plugin_items], sort_keys=True).encode()).hexdigest()[:8]
    page_list = [{"id": p, "name": shop["pages"][p]} for p in
                 sorted(shop["pages"], key=lambda x: int(x) if re.fullmatch(r"-?\d+", x) else 1 << 30)]
    if shop["lootboxes"]:
        page_list.insert(0, {"id": "loot", "name": "Lootboxes"})

    os.makedirs(os.path.dirname(args.site_out), exist_ok=True)
    os.makedirs(os.path.dirname(args.plugin_out), exist_ok=True)
    os.makedirs(os.path.dirname(args.shop), exist_ok=True)
    with open(args.site_out, "w", encoding="utf-8") as f:
        json.dump({"v": vh, "rules": rules_out, "pages": page_list, "items": site_items},
                  f, ensure_ascii=False, separators=(",", ":"))
    with open(args.plugin_out, "w", encoding="utf-8") as f:
        json.dump({"v": vh, "rules": rules_out, "items": plugin_items}, f, separators=(",", ":"))
    with open(args.shop, "w", encoding="utf-8") as f:
        json.dump(shop, f, ensure_ascii=False, indent=2)
        f.write("\n")

    dupes = sum(x["dupes"] for x in found.values())
    print("catalog %s: %d for sale (%d duplicate slots merged, %d hidden, %d blocked by filters, %d missing), DataVersion %s"
          % (vh, sum(1 for x in site_items if "x" not in x), dupes, sum(1 for e in shop["items"] if e.get("hidden")),
             sum(1 for e in shop["items"] if e.get("blocked") and not e.get("hidden")), len(missing), data_version))
    print("  site   -> %s (%.1f KiB)" % (os.path.relpath(args.site_out, ROOT), os.path.getsize(args.site_out) / 1024))
    print("  plugin -> %s (%.1f KiB)" % (os.path.relpath(args.plugin_out, ROOT), os.path.getsize(args.plugin_out) / 1024))
    if exclusive:
        print("  %d lootbox-exclusive prize(s): %s" % (len(exclusive), ", ".join("#%d" % i for i in sorted(exclusive))))
    for line in ev_report:
        print(line)
    if new:
        print("  %d new item(s) got default_price %s, set real prices in %s:"
              % (len(new), shop["default_price"], os.path.relpath(args.shop, ROOT)))
        for e in new[:15]:
            print("    #%-4d %s" % (e["idx"], e["name"] or "(unnamed)"))
        if len(new) > 15:
            print("    ... and %d more" % (len(new) - 15))


if __name__ == "__main__":
    main()
