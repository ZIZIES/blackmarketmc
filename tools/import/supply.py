#!/usr/bin/env python3
"""add single-item supply shulkers (the things dubs are made of) to catalog/kits.json."""
import json

SUPPLY = [  # name, color, item, count per slot, enchanted
    ("Elytra Shulker", "purple", "elytra", 1, True),
    ("Totem Shulker", "yellow", "totem_of_undying", 1, False),
    ("God Apple Shulker", "orange", "enchanted_golden_apple", 64, False),
    ("Gapple Shulker", "yellow", "golden_apple", 64, False),
    ("End Crystal Shulker", "magenta", "end_crystal", 64, False),
    ("Obsidian Shulker", "black", "obsidian", 64, False),
    ("XP Bottle Shulker", "lime", "experience_bottle", 64, False),
    ("Ender Pearl Shulker", "cyan", "ender_pearl", 16, False),
    ("Rocket Shulker", "red", "firework_rocket", 64, False),
    ("Netherite Block Shulker", "gray", "netherite_block", 64, False),
    ("Beacon Shulker", "light_blue", "beacon", 64, False),
    ("Golden Carrot Shulker", "orange", "golden_carrot", 64, False),
    ("Sand Shulker", "yellow", "sand", 64, False),
]
spec = json.load(open('catalog/kits.json'))
have = {k['name'] for k in spec['kits']}
for name, color, sid, n, ench in SUPPLY:
    if name in have:
        continue
    slot = {"id": sid, "c": n}
    if ench:
        slot["ench"] = True
    if sid == "firework_rocket":
        slot["flight"] = 3
    spec['kits'].append({"name": name, "page": "6", "color": color, "price": 1.0, "lore": ["27 slots of " + sid.replace("_", " ")],
                         "slots": [dict(slot, s=s) for s in range(27)]})
json.dump(spec, open('catalog/kits.json', 'w'), ensure_ascii=False, indent=1)
