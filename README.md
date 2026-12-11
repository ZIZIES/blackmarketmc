# blackmarketmc

2b2t.shop-style black market for the Paper server. The static site builds a cart and spits out a
command. The plugin re-prices that cart from **its own** catalog (never from the command), takes
Vault money, hides the loot in a mineshaft or dungeon, and DMs the buyer the coords. Whoever gets
there first keeps it.

```
hotbars/*.nbt ──┐
                ├─ tools/build_catalog.py ─┬─> site/catalog.json    (names, lore, contents, prices)
catalog/shop.json ┘                         └─> plugin/catalog.json  (idx -> price + exact item bytes)
```

## Layout

| path | what |
|---|---|
| `hotbars/` | Librarian hotbar pages (input). Uncompressed NBT, 1.20.5+ component format, DataVersion 4903 |
| `catalog/shop.json` | **the file you edit**: prices, page names, titles, hidden flags, fee rules |
| `tools/build_catalog.py` | hotbars + shop.json → both catalogs. Python 3 stdlib only |
| `site/` | static storefront, no build step, no deps |
| `plugin/` | Paper 26.3 plugin, built with plain `javac` against the server's own jars |

## Workflow

```sh
# 1. set prices etc. in catalog/shop.json (tokens, 2 decimals max)
# 2. rebuild both catalogs
python3 tools/build_catalog.py

# 3. plugin: build + copy jar and catalog.json into ~/zion/mc-server/plugins
./plugin/build.sh --deploy        # then restart, or /bm reload if only the catalog changed

# 4. site: push it. on Vercel: Root Directory = site, Framework = Other, no build command
cd site && python3 -m http.server  # local preview at http://localhost:8000
```

`build.sh` needs a real JDK (`sudo xbps-install -S openjdk25`, the `-jre` package has no javac),
or point it at one: `JAVAC=/path/to/javac ./plugin/build.sh`.

**Indexes are permanent.** Each item is keyed by a hash of its canonical NBT, new items get the next
free idx, and an idx is never reused. A command copied from an old version of the site can never buy
a different item than it was made for. Unknown/hidden idx = rejected.

## What's for sale (`catalog/shop.json`)

- **prices** are hand-judged by how OP the kit is: plain material/decor kits 0.01-0.07, totem
  dubs ~0.10-0.12, good PvP/god-armor kits ~0.39-0.49, full netherite/beacon dubs 1.25-2.99.
  `default_price` (1.00) is only for brand new items, so a new hotbar item sticks out until priced.
- **`filters`**: `only_shulkers` sells shulker boxes only, `no_illegal` blocks anything that can't
  exist in survival AND matters: admin blocks (command blocks, barriers, spawners, bedrock...), spawn
  eggs, attribute modifiers, enchants over the vanilla max, potion amplifier > 4, unstackables stacked
  (63 swords in a slot), stacks over 64. Overstacked-but-harmless stuff (64 signs) is fine. Blocked
  items keep their idx and get `"blocked": "illegal: mending 255"` so you can see why. Put
  `"sale": true` on an item to override the filters.
- **`hidden: true`** pulls one item by hand (all the Tesla stuff is hidden this way).

### Lootboxes

`lootboxes` in shop.json. Each unit bought rolls one prize on the server (SecureRandom) when the
order ships: a tier by weight, then a prize from that tier, all equally likely. The DM shows what
you got, orders.log records it, and `announce: true` tiers get broadcast server-wide (no coords).

```json
{"name": "Mystery Box", "price": 0.01, "color": "#55FFFF", "description": "...",
 "tiers": [
   {"name": "junk",    "weight": 8000, "fill": ["brown minecraft:dirt"], "give": ["minecraft:stick 64"]},
   {"name": "common",  "weight": 1500, "from": 0.01, "to": 0.02},
   {"name": "jackpot", "weight": 5,    "from": 1.00, "announce": true, "idx": [3]}
 ]}
```

| prize source | |
|---|---|
| `from` / `to` | every for-sale item in that price range (tokens). new items join by themselves |
| `idx: [..]` | specific items. hidden/blocked ones are allowed here = lootbox exclusives |
| `fill: ["<color> <item> [count]"]` | a shulker of 27 stacks (`plain` = undyed shulker) |
| `give: ["<item>[components] [count]"]` | `/give` syntax |

Lootboxes get an idx in the same space as items (permanent too) and their own tab on the site with
the full odds and prize list. The builder prints each box's expected payout so you can tune weights.

## In game

| command | |
|---|---|
| `/bm 12:2,4,31:5` | quote: item 12 ×2, 4, 31 ×5. random drop within 10k of 0,0, free |
| `/bm 12:2 r 5000 10000 -3000 2000` | drop inside x 5000..10000, z -3000..2000 (region fee) |
| `/bm ok` / `/bm cancel` | pay + deliver / drop the quote (60s timeout) |
| `/bm test <cart> [r ...]` | admin: real search + real chests, no money, verifies the items read back identical, rolls lootboxes (no broadcast). works from console |
| `/bm reload` | admin: config.yml + catalog.json |

`12x2` and `12*2` also work, spaces after commas are fine. Every order is appended to
`plugins/BlackMarket/orders.log` as one JSON line (buyer, cart, price, coords, lootbox rolls).

## How a delivery works

1. quote: parse, look up every idx in the plugin catalog, price it, check region size/world border
2. `/bm ok`: cooldown, one order in flight per player, `has()` balance check
3. search (main thread): try sources in random order. structures via `locateNearestStructure` from
   the region center with a capped radius, results outside the box rejected. dungeons by scanning a
   chunk square for a spawner with a chest next to it. up to 4 search centers (center, then random
   points in the box)
4. load/generate the chunks with `getChunkAtAsync`, hold plugin tickets, wait for entity data
   (chest minecarts are entities)
5. in one main-thread task: collect containers that are still unlooted (vanilla loot table not
   rolled yet) or empty, **withdraw the money**, clear their loot table, fill them. Not enough room →
   extra chests in air next to them. Nobody is charged before this step, and if filling throws, the
   money is refunded.
6. DM coords (mailbox if the buyer logged off), log the order, release tickets

## Things that differ from the original spec, and why

- **`/bm`, not `/shop`**: EconomyShopGUI on the server already registers `/shop`. Also 2 chars shorter
  for Bedrock. To take `/shop` back, turn off ESGUI's command (`commands.shop: false` in its config),
  add `shop` to the aliases in `plugin.yml`, and set `rules.command` in shop.json.
- **confirm step** (`/bm ok`): the player sees the server's real price before paying. Protects
  against typos and a stale site. `confirm: false` in config.yml turns it off.
- **dungeons aren't structures.** They're the `monster_room` placed feature, so
  `locateNearestStructure` can't see them. The `dungeon` source scans chunks for spawner + chest instead.
- **54 slots doesn't fit one chest.** Chests and chest minecarts are 27. Orders fill several
  containers in the same spot and/or place extra chests. Stacks are never merged: 1 unit = 1 slot.
- **99-stacks.** The Tesla v4.1.1 items are saved as 99 shulker boxes in one slot. Containers clamp
  that to 1 on insert. `oversized-stacks: keep` (default) adds a `max_stack_size` component so the 99
  survives. `clamp` sells them at the normal max like vanilla would.
- **stash spacing.** Two orders to the same region would otherwise land in the same mineshaft, 10
  blocks apart. `stash-spacing: 96` keeps stashes apart and survives restarts via orders.log.
- **pay on delivery.** Money moves only once a spot with enough room is found, not when you type ok.
- **MC version:** hotbars are DataVersion 4903, the server is 26.3 (5023). Items ship as the raw
  hotbar bytes + their DataVersion, and Paper's `ItemStack.deserializeBytes` datafixes them up on load.
  All of them load with no errors.

## Rules (`catalog/shop.json` → `rules`)

| key | default | |
|---|---|---|
| `command` | `bm` | what the site prints, must match plugin.yml |
| `token_money` | 1000 | Vault money per token (multiple of 100) |
| `min_order` | 0.01 | tokens |
| `max_slots` | 54 | per order, the site splits bigger carts |
| `max_command_len` | 256 | Java chat limit |
| `random_radius` | 10000 | free random drops land in ±this box |
| `region_fee` | 0.25 | tokens per region order **(placeholder)** |
| `far_threshold` | 20000 | blocks from 0,0 to the region center |
| `far_fee_per_1000` | 0.05 | extra tokens per 1000 blocks past the threshold **(placeholder)** |
| `region_min_side` | 64 | blocks |

The fee formula exists twice, `Rules.deliveryFeeCt()` (Java) and `deliveryFee()` (site/app.js),
written as the same operations in the same order. Change both or neither. They were checked identical over
2000 random regions.

## Still to do

- real fee numbers (the two placeholders above)
- `site-url` in config.yml once the site is deployed
- optional: real item icons. Drop PNGs in `site/icons/<id>.png` and set `ICON_URL` in app.js.
  Without them the site draws CSS icons (shulker colors, chests, books, eggs...)
