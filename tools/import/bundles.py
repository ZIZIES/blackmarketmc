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


# an echest is 27 slots: a few shulkers up front, then loose stuff you grab and go with
SHULKERS = [("God Armor Shulker", 1), ("God Tools Shulker", 1), ("Totem Shulker", 2), ("Elytra Shulker", 1),
            ("Rocket Shulker", 2), ("XP Bottle Shulker", 1)]
LOOSE = [("God Helmet", 1), ("God Chestplate", 1), ("God Leggings", 1), ("God Boots", 1), ("God Elytra", 1),
         ("God Sword", 1), ("God Pickaxe", 1), ("Totem of Undying", 2), ("Ender Chests x64", 2),
         ("God Apples x64", 1), ("Golden Carrots x64", 1), ("Rockets x64", 1), ("Ender Pearls x16", 1)]


def echest(extras):
    return parts(*SHULKERS) + extras + parts(*LOOSE)


bundles = [
    ("PvP Echest Setup", "shulkers of armor, tools, totems and crystals, plus a full set to put on right away.",
     echest(parts(("End Crystal Shulker", 2), ("Obsidian Shulker", 1), ("Gapple Shulker", 1)))),
    ("Traveler Echest Setup", "gear up and fly: extra rockets and elytras for a million block trip.",
     echest(parts(("Rocket Shulker", 2), ("Elytra Shulker", 2)))),
    ("Builder Echest Setup", "your gear, some loose essentials and 4 shulkers of blocks.",
     echest(spread(builds, 4))),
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
