#!/usr/bin/env python3
"""single loose items that go inside echest setups -> shop.json "loose". run, then build_catalog.py."""
import json
import sys

sys.path.insert(0, 'tools')
sys.path.insert(0, 'tools/import')
from kits import god  # noqa: E402
from prices import unit  # noqa: E402

LOOSE = [  # name, item id, count, enchanted
    ("God Helmet", "netherite_helmet", 1, True), ("God Chestplate", "netherite_chestplate", 1, True),
    ("God Leggings", "netherite_leggings", 1, True), ("God Boots", "netherite_boots", 1, True),
    ("God Elytra", "elytra", 1, True), ("God Sword", "netherite_sword", 1, True),
    ("God Pickaxe", "netherite_pickaxe", 1, True), ("Totem of Undying", "totem_of_undying", 1, False),
    ("Ender Chests", "ender_chest", 64, False), ("God Apples", "enchanted_golden_apple", 64, False),
    ("Golden Carrots", "golden_carrot", 64, False), ("Rockets", "firework_rocket", 64, False),
    ("Ender Pearls", "ender_pearl", 16, False),
]
shop = json.load(open('catalog/shop.json'))
old = {o['name']: o for o in shop.get('loose', [])}
out = []
for name, sid, count, ench in LOOSE:
    give, labels = "minecraft:" + sid, []
    if ench:
        e = god(sid, {}, 0)
        give += "[enchantments={%s}]" % ",".join("%s:%d" % kv for kv in e.items())
        labels = ["%s %d" % (k.replace("_", " ").title(), v) for k, v in e.items()]
    if sid == "firework_rocket":
        give += "[fireworks={flight_duration:3}]"
    o = {"name": name, "id": sid, "count": count, "give": give,
         "price": max(100, round(unit({"id": sid, "e": labels}) * count, -1)) / 1000}
    if labels:
        o["ench"] = labels
    if name in old and "idx" in old[name]:
        o["idx"] = old[name]["idx"]
    out.append(o)
shop['loose'] = out
json.dump(shop, open('catalog/shop.json', 'w'), ensure_ascii=False, indent=2)
open('catalog/shop.json', 'a').write('\n')
