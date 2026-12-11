#!/usr/bin/env python3
"""render what each echest setup looks like opened (ender chest screen): site/shots/b<n>.png + thumbs/b<n>.png.
run after build_catalog.py + bundles.py. needs the client jar like mcrender.py"""
import json
import os
import sys

sys.path.insert(0, 'tools')
from mcrender import Renderer  # noqa: E402

JAR = os.path.expanduser('~/.local/share/horizon-launcher/minecraft/versions/26.3/26.3.jar')
cat = {i['i']: i for i in json.load(open('site/catalog.json'))['items']}
r = Renderer(JAR)
for n, b in enumerate(json.load(open('site/bundles.json')), 1):
    if sum(q for _, q in b['parts']) > 27:
        continue  # dubs don't fit this screen
    slots = []
    for i, q in b['parts']:
        it = cat[i]
        for _ in range(q):
            slots.append({"s": len(slots), "id": it['id'], "c": 1 if it.get('loose') else it.get('c', 1),
                          "e": bool(it.get('e'))})
    # loose stacks show their real stack size
    k = 0
    for i, q in b['parts']:
        for _ in range(q):
            if cat[i].get('loose'):
                slots[k]['c'] = cat[i]['c']
            k += 1
    r.shulker_gui(slots, title="Ender Chest", scale=2).save('site/shots/b%d.png' % n)
    r.slot_grid(slots, scale=2).save('site/thumbs/b%d.png' % n)
    print('b%d' % n, b['name'], len(slots), 'slots')
