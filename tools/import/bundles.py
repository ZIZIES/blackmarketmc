#!/usr/bin/env python3
"""dubs (54 shulkers) and echest setups (27 shulkers) -> site/bundles.json.
site only: adding one just fills the cart with its shulkers, the plugin prices each as usual."""
import json

cat = json.load(open('site/catalog.json'))['items']
by_name = {''.join(s[0] for s in i['n']): i['i'] for i in cat if not i.get('x') and not i.get('lb')}
builds = [i['i'] for i in cat if i['pg'] == '5' and not i.get('x')]
PVP = "Neth Meta PvP Kit W Blast Boots/Leggings"


def parts(*rows):
    return [[by_name[name], qty] for name, qty in rows]


def spread(ids, total):
    out = {}
    for n in range(total):
        out[ids[n % len(ids)]] = out.get(ids[n % len(ids)], 0) + 1
    return [[i, q] for i, q in out.items()]


bundles = [
    ("PvP Echest Setup", "a full ender chest ready for a fight.", parts(
        (PVP, 9), ("Totem Shulker", 6), ("End Crystal Shulker", 4), ("Gapple Shulker", 2), ("God Apple Shulker", 1),
        ("XP Bottle Shulker", 2), ("Obsidian Shulker", 1), ("Ender Pearl Shulker", 1), ("Elytra Shulker", 1))),
    ("Traveler Echest Setup", "everything for a million block trip.", parts(
        ("Rocket Shulker", 12), ("Elytra Shulker", 6), ("Golden Carrot Shulker", 3), ("Totem Shulker", 3),
        ("XP Bottle Shulker", 2), (PVP, 1))),
    ("Builder Echest Setup", "27 shulkers of different blocks.", spread(builds, 27)),
    ("Building Dub", "a double chest of blocks.", spread(builds, 54)),
    ("PvP Kit Dub", "54 PvP kits. die all you want.", parts((PVP, 54))),
] + [("%s Dub" % name.replace(" Shulker", ""), "a double chest: 54 %ss." % name.lower(), parts((name, 54)))
     for name in ("Sand Shulker", "Obsidian Shulker", "Rocket Shulker", "XP Bottle Shulker", "Totem Shulker",
                  "End Crystal Shulker", "Elytra Shulker", "God Apple Shulker", "Netherite Block Shulker")]
json.dump([{"name": n, "desc": d, "parts": p} for n, d, p in bundles], open('site/bundles.json', 'w'))
print(len(bundles), "bundles")
