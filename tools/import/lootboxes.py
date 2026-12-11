#!/usr/bin/env python3
"""rewrite shop.json lootboxes: chests of 27 random stacks. run from the project root."""
import json
import sys

sys.path.insert(0, 'tools')
from kits import god  # noqa: E402

OP = [1, 72, 79, 80, 84, 86, 87]              # illegal but not insane (no 83: it has /op @a commands in it)
OPOP = [0, 2, 4, 78, 82, 85, 89]              # tesla, E255, admin blocks (no forceop kits: 3, 71)
MYTH = [6, 7, 8, 10]                         # tesla 99-stacks (no forceop kit: 9)


def gear(item, label, **kit):
    e = god(item, kit, 0)
    ench = ",".join("%s:%d" % kv for kv in e.items())
    return {"give": "minecraft:%s[enchantments={%s}]" % (item, ench), "n": label}


def pot(kind, potion, label, n=1):
    return {"give": 'minecraft:%s[potion_contents={potion:"minecraft:%s"}]%s' % (kind, potion, " %d" % n if n > 1 else ""),
            "n": label}


ROCKETS = {"give": "minecraft:firework_rocket[fireworks={flight_duration:3}] 64", "n": "Rockets"}

JUNK = ["minecraft:dirt 64", "minecraft:cobblestone 64", "minecraft:rotten_flesh 64", "minecraft:gravel 64",
        "minecraft:sand 64", "minecraft:bone 64", "minecraft:string 64", "minecraft:arrow 64", "minecraft:coal 64",
        "minecraft:torch 64", "minecraft:bread 64", "minecraft:oak_log 64", "minecraft:netherrack 64",
        "minecraft:spider_eye 64", "minecraft:wheat_seeds 64", "minecraft:stick 64"]

USEFUL = ["minecraft:obsidian 64", "minecraft:ender_pearl 16", "minecraft:experience_bottle 64",
          "minecraft:golden_carrot 64", ROCKETS, "minecraft:iron_ingot 64", "minecraft:glowstone 64",
          "minecraft:cobweb 64", "minecraft:tnt 64", "minecraft:diamond 16", "minecraft:golden_apple 16",
          "minecraft:scaffolding 64", "minecraft:crying_obsidian 64", "minecraft:chorus_fruit 64",
          "minecraft:shulker_shell 4", "minecraft:blaze_rod 16", "minecraft:ender_chest 8", "minecraft:anvil 4"]

GOOD = ["minecraft:totem_of_undying", "minecraft:end_crystal 64", "minecraft:enchanted_golden_apple 16",
        "minecraft:netherite_ingot 8", "minecraft:respawn_anchor 16", "minecraft:diamond_block 16",
        gear("elytra", "God Elytra"), pot("splash_potion", "strong_turtle_master", "Turtle Master Splash"),
        pot("splash_potion", "strong_strength", "Strength II Splash"), "minecraft:shulker_box 4",
        "minecraft:experience_bottle 64", "minecraft:ender_pearl 16"]

RARE = [gear("netherite_helmet", "God Helmet"), gear("netherite_chestplate", "God Chestplate"),
        gear("netherite_leggings", "God Leggings"), gear("netherite_boots", "God Boots"),
        gear("netherite_sword", "God Sword"), gear("netherite_pickaxe", "God Pickaxe"),
        gear("mace", "God Mace", wb=True), "minecraft:enchanted_golden_apple 64", "minecraft:netherite_block 8",
        "minecraft:beacon 4", "minecraft:totem_of_undying", "minecraft:end_crystal 64"]


def chest(name, price, color, desc, tiers, guarantee=None):
    b = {"name": name, "price": price, "color": color, "description": desc, "rolls": 27, "tiers": tiers}
    if guarantee:
        b["guarantee"] = guarantee
    return b


def main():
    p = 'catalog/shop.json'
    shop = json.load(open(p))
    old = {b['name']: b for b in shop['lootboxes']}
    boxes = [
        chest("Mystery Chest", 2, "#55FFFF",
              "a whole chest of 27 random stacks. mostly junk, some pvp stuff, and once in a blue moon a full kit.",
              [{"name": "junk", "weight": 7000, "give": JUNK, "worth": 0},
               {"name": "useful", "weight": 2400, "give": USEFUL, "worth": 0.1},
               {"name": "good", "weight": 500, "give": GOOD, "worth": 0.25},
               {"name": "rare", "weight": 92, "give": RARE, "worth": 0.8},
               {"name": "jackpot", "weight": 8, "from": 3, "to": 30, "announce": True}],
              guarantee="good"),
        chest("Supply Chest", 15, "#55FF55",
              "no junk. 27 stacks of stuff you actually use, at least one god piece, sometimes a kit.",
              [{"name": "useful", "weight": 6000, "give": USEFUL, "worth": 0.3},
               {"name": "good", "weight": 3100, "give": GOOD, "worth": 0.3},
               {"name": "rare", "weight": 840, "give": RARE, "worth": 1},
               {"name": "jackpot", "weight": 60, "from": 10, "to": 45, "announce": True}],
              guarantee="rare"),
        chest("Contraband Chest", 79, "#FF55FF",
              "pvp loot with at least one full kit, and a small shot at something straight up illegal.",
              [{"name": "good", "weight": 6690, "give": GOOD, "worth": 0.4},
               {"name": "rare", "weight": 3000, "give": RARE, "worth": 1},
               {"name": "jackpot", "weight": 300, "from": 20, "to": 80},
               {"name": "contraband", "weight": 10, "idx": OP, "announce": True}],
              guarantee="jackpot"),
        chest("Forbidden Chest", 125, "#FFAA00",
              "god gear and kits. about 1 in 5 has something illegal, 1 in 40 has tesla-tier op shit, and somewhere in here is a 99-stack.",
              [{"name": "rare", "weight": 975499, "give": RARE, "worth": 1},
               {"name": "jackpot", "weight": 20000, "from": 25, "to": 150},
               {"name": "contraband", "weight": 4000, "idx": OP, "announce": True},
               {"name": "forbidden", "weight": 500, "idx": OPOP, "announce": True},
               {"name": "mythic", "weight": 1, "idx": MYTH, "announce": True}],
              guarantee="jackpot"),
    ]
    # keep idx of boxes that keep their name; retired boxes keep their idx reserved via "retired"
    retired = shop.get("retired_idx", [])
    for b in boxes:
        if b["name"] in old and "idx" in old[b["name"]]:
            b["idx"] = old[b["name"]]["idx"]
    keep = {b["name"] for b in boxes}
    for name, b in old.items():
        if name not in keep:
            retired += [b["idx"]] + [z["idx"] for z in b.get("sizes", []) if "idx" in z]
    shop["lootboxes"] = boxes
    shop["retired_idx"] = sorted(set(retired))
    json.dump(shop, open(p, 'w'), ensure_ascii=False, indent=2)
    open(p, 'a').write('\n')
    print("lootboxes:", [b["name"] for b in boxes], "retired idx:", shop["retired_idx"])


if __name__ == '__main__':
    main()
