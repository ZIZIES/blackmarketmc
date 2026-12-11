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


# every echest setup has the essentials, then its own extras. each adds up to 27
ESSENTIALS = [("God Armor Shulker", 2), ("God Tools Shulker", 2), ("Totem Shulker", 4), ("Elytra Shulker", 1),
              ("Rocket Shulker", 2), ("Golden Carrot Shulker", 1), ("XP Bottle Shulker", 2), ("Ender Pearl Shulker", 1)]


def echest(*extras):
    return parts(*ESSENTIALS, *extras)


bundles = [
    ("PvP Echest Setup", "everything for a fight: armor, tools, totems, elytras, crystals, gapples.", echest(
        (PVP, 5), ("End Crystal Shulker", 3), ("Obsidian Shulker", 1), ("Gapple Shulker", 2), ("God Apple Shulker", 1))),
    ("Traveler Echest Setup", "everything you need plus a mountain of rockets and spare elytras.", echest(
        ("Rocket Shulker", 7), ("Elytra Shulker", 3), ("Gapple Shulker", 1), (PVP, 1))),
    ("Builder Echest Setup", "your gear plus 12 shulkers of blocks.",
     echest() + spread(builds, 12)),
    ("Building Dub", "a double chest of blocks.", spread(builds, 54)),
    ("PvP Kit Dub", "54 PvP kits. die all you want.", parts((PVP, 54))),
] + [("%s Dub" % name.replace(" Shulker", ""), "a double chest: 54 %ss." % name.lower(), parts((name, 54)))
     for name in ("Sand Shulker", "Obsidian Shulker", "Rocket Shulker", "XP Bottle Shulker", "Totem Shulker",
                  "End Crystal Shulker", "Elytra Shulker", "God Apple Shulker", "Netherite Block Shulker")]
def merge(p):
    out = {}
    for i, q in p:
        out[i] = out.get(i, 0) + q
    return [[i, q] for i, q in out.items()]


bundles = [(n, d, merge(p)) for n, d, p in bundles]
for n, _, p in bundles:
    assert sum(q for _, q in p) == (27 if "Echest" in n else 54), (n, sum(q for _, q in p))
json.dump([{"name": n, "desc": d, "parts": p} for n, d, p in bundles], open('site/bundles.json', 'w'))
print(len(bundles), "bundles")
