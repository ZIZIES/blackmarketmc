#!/usr/bin/env python3
"""price every shulker from what's inside it. shop.json price 1 = $1,000.
run after build_catalog.py, then run build_catalog.py again."""
import json

# dollars per single item. anything not listed is a plain block/material
PLAIN = 0.4   # a shulker of sand = $700
VALUE = {
    "elytra": 1850, "totem_of_undying": 900, "enchanted_golden_apple": 150, "golden_apple": 12, "golden_carrot": 2,
    "end_crystal": 20, "experience_bottle": 8, "ender_pearl": 25, "firework_rocket": 5, "netherite_block": 900,
    "netherite_ingot": 250, "beacon": 700, "diamond_block": 40, "diamond": 5, "shulker_box": 300, "ender_chest": 15,
    "obsidian": 4, "crying_obsidian": 5, "respawn_anchor": 40, "wither_skeleton_skull": 60, "enchanted_book": 600,
    "mace": 15000, "trident": 4000, "bow": 1500, "crossbow": 1500, "potion": 300, "splash_potion": 300,
    "lingering_potion": 300, "anvil": 20, "tnt": 3, "shulker_shell": 400, "nether_star": 800, "dragon_head": 3000,
}
GEAR = ("_helmet", "_chestplate", "_leggings", "_boots", "_sword", "_pickaxe", "_axe", "_shovel", "_hoe")


def unit(r):
    sid, ench = r["id"], bool(r.get("e"))
    if sid.endswith(GEAR):
        if sid.startswith("netherite_"):
            return 5000 if ench else 1500
        if sid.startswith("diamond_"):
            return 1500 if ench else 300
        return 50
    if sid.endswith("_smithing_template"):
        return 400
    if sid.endswith("shulker_box"):
        return 300
    return VALUE.get(sid, PLAIN)


def main():
    cat = {i["i"]: i for i in json.load(open('site/catalog.json'))["items"]}
    shop = json.load(open('catalog/shop.json'))
    scaled = shop.get("_dollar_prices")
    for e in shop["items"]:
        it = cat.get(e["idx"])
        if not it or it.get("x"):  # lootbox exclusives / not sold: just x100 once
            if not scaled:
                e["price"] = round(e["price"] * 100, 2)
            continue
        value = sum(unit(r) * r["c"] for r in it.get("in", []))
        e["price"] = max(700, int(round(value / 100.0)) * 100) / 1000
    shop["_dollar_prices"] = True
    shop["rules"].update({"min_order": 0.1, "region_fee": 5, "far_fee_per_1000": 0.5})
    json.dump(shop, open('catalog/shop.json', 'w'), ensure_ascii=False, indent=2)
    open('catalog/shop.json', 'a').write('\n')


if __name__ == '__main__':
    main()
