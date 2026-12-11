'use strict';
// Black Market storefront. No backend, no deps: reads catalog.json (made by tools/build_catalog.py),
// builds a cart, and spits out the /bm command(s) to paste in game. The plugin re-prices everything
// from its own catalog, so nothing here is trusted. This is just a menu + command generator.
//
// images come from tools/mcrender.py: icons/<id>.png, thumbs/<idx>.png (contents grid),
// shots/<idx>.png (the opened shulker). anything missing falls back to a drawn icon.

const $ = (s) => document.querySelector(s);
const LS_KEY = 'bm-cart-v1';

let CAT = null;          // whole catalog.json
let R = null;            // rules
const BY = new Map();    // idx -> item (exclusives too, they're just not listed)
const state = { cat: 'all', q: '', sort: 'rec', cart: new Map(), mode: 'random' };
// category order on the site; anything not listed goes after
const ORDER = ['loot', '4', '5', '6', '7', '3', 'sets'];
const rank = (pg) => (ORDER.indexOf(pg) + 1) || 99;
const img = (dir, name) => `${dir}/${name}.png?v=${CAT.v}`;

// ------------------------------------------------------------------ money (integer centitokens)
const money = (ct) => '$' + (ct * (R.token_money / 100)).toLocaleString('en-US');

/** same math, same operation order as Rules.deliveryFeeCt() in the plugin. change both or neither */
function deliveryFee(b) {
  if (!b) return 0;
  const cx = (b.x1 + b.x2) / 2, cz = (b.z1 + b.z2) / 2;
  const dist = Math.sqrt(cx * cx + cz * cz);
  const far = dist > R.far_threshold ? Math.ceil((dist - R.far_threshold) / 1000 * R.far_fee_per_1000_ct) : 0;
  return R.region_fee_ct + far;
}

// ------------------------------------------------------------------ text
const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const pretty = (id) => id.replace(/^minecraft:/, '').split('_').map((w) => w[0].toUpperCase() + w.slice(1)).join(' ');
const plain = (segs) => segs.map((s) => s[0]).join('');

/** [[text, color|null, flags]] -> spans. flags: b i u s k */
function segsHTML(segs) {
  return segs.map(([t, c, f]) => {
    const cls = [...(f || '')].map((x) => 'mc-' + x).join(' ');
    const st = c ? ` style="color:${esc(c)}"` : '';
    return `<span${cls ? ` class="${cls}"` : ''}${st}>${esc(t)}</span>`;
  }).join('');
}
const nameOf = (it) => plain(it.n).trim() || pretty(it.id);
const nameHTML = (it) => (plain(it.n).trim() ? segsHTML(it.n) : esc(it._name));
const contents = (it) => `${it.shulkers} shulkers${it.count > it.shulkers ? ' + loose gear' : ''}`;
const slotsOf = (i) => (BY.get(i)?.s || 1);

// ------------------------------------------------------------------ icons
// real renders from the client jar when they exist, a drawn stand-in when they don't
const DYE = {
  white: '#e9ecec', orange: '#f07613', magenta: '#bd44b3', light_blue: '#3aafd9', yellow: '#f8c627',
  lime: '#70b919', pink: '#ed8dac', gray: '#3e4447', light_gray: '#8e8e86', cyan: '#158991',
  purple: '#792aac', blue: '#35399d', brown: '#724728', green: '#546d1b', red: '#a12722', black: '#141519',
};
const DYE_RE = new RegExp(`^(${Object.keys(DYE).sort((a, b) => b.length - a.length).join('|')})_`);

function cssIcon(id) {
  const dye = (id.match(DYE_RE) || [])[1];
  let kind = 'gen', c = '#6d6d78', label = '';
  if (id === 'lootbox') { kind = 'loot'; c = '#55ffff'; label = '?'; }
  else if (id.endsWith('shulker_box')) { kind = 'shulker'; c = dye ? DYE[dye] : '#8b5f8b'; }
  else if (/chest$|^barrel$/.test(id)) { kind = 'chest'; c = '#a0712f'; }
  else { if (dye) c = DYE[dye]; label = id.split('_').filter(Boolean).slice(-2).map((w) => w[0]).join(''); }
  return `<span class="ico k-${kind}" style="--c:${c}">${esc(label)}</span>`;
}
window.bmIcon = cssIcon;

function iconHTML(id, big) {
  if (id === 'lootbox') return `<span class="ico${big ? ' big' : ''} k-loot" style="--c:#55ffff">?</span>`;
  return `<img class="ico${big ? ' big' : ''}" src="${img('icons', esc(id))}" alt="" loading="lazy"
    onerror="this.outerHTML=window.bmIcon('${esc(id)}')">`;
}

const slotHTML = (id, count, ench) =>
  `<span class="slot${ench ? ' glint' : ''}">${iconHTML(id)}${count > 1 ? `<span class="cnt">${count}</span>` : ''}</span>`;

/** the card / tile picture: contents grid if it's a container, else the item big */
function pictureHTML(it, cls = 'pic') {
  if (it.parts && it.pic) return `<div class="${cls}"><img src="${img('thumbs', it.pic)}" alt="" loading="lazy"></div>`;
  if (it.parts) return pictureHTML(BY.get(it.parts[0][0]), cls);
  if (it.lb) return `<div class="${cls} lootpic" style="--lc:${esc(it.n[0][1] || '#55ffff')}">${iconHTML('chest', true)}
    <span class="lootn">${it.r || 1} random stack${(it.r || 1) > 1 ? 's' : ''}</span></div>`;
  if (it.in) return `<div class="${cls}"><img src="${img('thumbs', it.i)}" alt="" loading="lazy"
    onerror="this.parentNode.classList.add('noimg');this.remove()"><span class="pic-ico">${iconHTML(it.id)}</span></div>`;
  return `<div class="${cls} single">${iconHTML(it.id, true)}</div>`;
}

// ------------------------------------------------------------------ boot
async function boot() {
  try {
    const res = await fetch('catalog.json', { cache: 'no-cache' });
    if (!res.ok) throw new Error(res.status + ' ' + res.statusText);
    CAT = await res.json();
  } catch (e) {
    $('#view').innerHTML = `<p class="status">couldn't load catalog.json (${esc(e.message)}). if you opened the file directly, serve the folder instead: python3 -m http.server</p>`;
    return;
  }
  R = CAT.rules;
  await loadBundles();
  CAT.items.forEach((it, n) => {
    BY.set(it.i, it);
    it._n = n;  // catalog order = "recommended"
    it._name = nameOf(it);
    it._search = [
      '#' + it.i, it._name, it.id, it.d || '', ...(it.e || []),
      ...(it.in || []).flatMap((r) => [r.id, r.n || '', ...(r.e || [])]),
      ...(it.lb ? ['lootbox', ...it.lb.flatMap((t) => [t.t, ...t.x.map((x) => x.n)])] : []),
    ].join(' ').toLowerCase().replace(/_/g, ' ');
  });
  restore();
  $('#random-desc').textContent = `free, somewhere within ${R.random_radius.toLocaleString('en-US')} of 0,0`;
  $('#region-desc').textContent = `+${money(R.region_fee_ct)}, more past ${R.far_threshold.toLocaleString('en-US')} out`;
  if ($('#foot-money')) $('#foot-money').textContent = money(100);
  $('#foot-ver').textContent = `catalog ${CAT.v}`;
  wire();
  route();
  renderCart();
}

// dubs + echest setups: site-only bundles (negative ids). adding one puts its shulkers in the cart
async function loadBundles() {
  let list = [];
  try { list = await (await fetch('bundles.json', { cache: 'no-cache' })).json(); } catch { return; }
  const real = new Map(CAT.items.map((it) => [it.i, it]));
  const sets = list.filter((b) => b.parts.every(([i]) => real.has(i))).map((b, n) => ({
    i: -(n + 1), pg: 'sets', id: real.get(b.parts[0][0]).id, n: [[b.name, '#ffb02e']], d: b.desc, parts: b.parts,
    p: b.parts.reduce((a, [i, q]) => a + real.get(i).p * q, 0), count: b.parts.reduce((a, [, q]) => a + q, 0),
    pic: b.parts.reduce((a, [, q]) => a + q, 0) <= 27 ? 'b' + (n + 1) : null,
    shulkers: b.parts.reduce((a, [i, q]) => a + (real.get(i).loose ? 0 : q), 0),
  }));
  if (!sets.length) return;
  CAT.items.push(...sets);
  CAT.pages.push({ id: 'sets', name: 'Dubs & Echests' });
}

// ------------------------------------------------------------------ catalog helpers
const listed = () => CAT.items.filter((it) => !it.x && !it.loose);

function categories() {
  const counts = new Map();
  for (const it of listed()) counts.set(it.pg, (counts.get(it.pg) || 0) + 1);
  return CAT.pages.filter((p) => counts.get(p.id)).map((p) => ({ ...p, n: counts.get(p.id) }))
    .sort((a, b) => rank(a.id) - rank(b.id));
}

const SORTS = {
  rec: (a, b) => rank(a.pg) - rank(b.pg) || a._n - b._n,
  'price-asc': (a, b) => a.p - b.p || a._n - b._n,
  'price-desc': (a, b) => b.p - a.p || a._n - b._n,
  'name-asc': (a, b) => a._name.localeCompare(b._name) || a._n - b._n,
  'name-desc': (a, b) => b._name.localeCompare(a._name) || a._n - b._n,
};

function filtered() {
  const words = state.q.trim().toLowerCase().split(/\s+/).filter(Boolean);
  return listed()
    .filter((it) => (state.cat === 'all' || it.pg === state.cat) && words.every((w) => it._search.includes(w)))
    .sort(SORTS[state.sort] || SORTS.rec);
}

// ------------------------------------------------------------------ views
function route() {
  const h = location.hash.replace(/^#\/?/, '');
  const [view, arg] = h.split('/');
  document.querySelectorAll('[data-nav]').forEach((a) => a.classList.toggle('on',
    (a.dataset.nav === 'loot' && view === 'c' && arg === 'loot') ||
    (a.dataset.nav === 'shop' && view === 'c' && arg !== 'loot') || (a.dataset.nav === 'how' && view === 'how')));
  if (view === 'c') {
    state.cat = decodeURIComponent(arg || 'all');
    if (state.cat !== 'all' && !categories().some((c) => c.id === state.cat)) state.cat = 'all';
    renderCategory();
  } else if (view === 'how') {
    renderHow();
  } else {
    renderHome();
    if (view === 'i') openDetail(+arg);
  }
  window.scrollTo(0, 0);
}

function renderHome() {
  const cats = categories();
  const tile = (c) => {
    const first = listed().filter((it) => it.pg === c.id).sort(SORTS.rec)[0];
    return `<a class="tile" href="#/c/${encodeURIComponent(c.id)}">
      ${first ? pictureHTML(first, 'tile-pic') : ''}
      <span class="tile-name">${esc(c.name)}</span><span class="tile-n">${c.n} item${c.n > 1 ? 's' : ''}</span></a>`;
  };
  $('#view').innerHTML = `
    <section class="hero">
      <h1>Kits, loot and contraband.<span>Dropped in a stash near you.</span></h1>
      <p>pick what you want, paste one command in game, and the server hides it in a mineshaft or dungeon and dms you the coords. first one there keeps it.</p>
      <div class="hero-cta"><a class="btn" href="#/c/all">browse the shop</a><a class="btn ghost" href="#/c/loot">open a lootbox</a></div>
    </section>
    <section class="sec">
      <h2>Categories</h2>
      <div class="tiles">${cats.map(tile).join('')}</div>
    </section>
    ${howHTML()}`;
}

function howHTML() {
  return `<section class="sec how">
      <h2>How to order</h2>
      <ol class="steps3">
        <li><b>Pick your stuff</b><span>add kits and lootboxes to the cart. up to ${R.max_slots} slots per order, bigger carts get split for you.</span></li>
        <li><b>Choose delivery</b><span>random is free: somewhere within ${R.random_radius.toLocaleString('en-US')} of 0,0. or pick a region for ${money(R.region_fee_ct)} (+ more past ${R.far_threshold.toLocaleString('en-US')}).</span></li>
        <li><b>Paste the command</b><span>copy it from the cart, paste it in chat, check the price it quotes and type <code>/${esc(R.command)} ok</code>. you get the coords in a dm.</span></li>
      </ol>
    </section>
    <section class="sec faq">
      <h2>FAQ</h2>
      <details><summary>Where does my stuff end up?</summary><p>in an untouched mineshaft chest minecart or a dungeon chest in the overworld. if there's not enough room, extra chests get placed right next to it.</p></details>
      <details><summary>Can someone else take it?</summary><p>yes. it's a real chest in the world, the first one there keeps it. go fast, or pay for a region far away.</p></details>
      <details><summary>When do I pay?</summary><p>only when a hiding spot with enough room is found. if the search fails you're not charged.</p></details>
      <details><summary>How do lootboxes work?</summary><p>a lootbox is a whole chest of random stacks, rolled on the server when your order ships. the odds for every tier are on its page. you see what you got in the dm, and big pulls get announced to the server.</p></details>
      <details><summary>What if the site is outdated?</summary><p>the server prices your order from its own catalog, never from the command. if something changed it tells you before you pay.</p></details>
    </section>`;
}

function renderHow() {
  $('#view').innerHTML = `<div class="crumbs"><a href="#/">home</a> / how it works</div>${howHTML()}`;
}

function renderCategory() {
  const cats = categories();
  const cur = state.cat === 'all' ? { name: 'All items' } : cats.find((c) => c.id === state.cat);
  $('#view').innerHTML = `
    <div class="crumbs"><a href="#/">home</a> / ${esc(cur.name)}</div>
    <div class="cat-head"><h1>${esc(cur.name)}</h1><span id="cat-n" class="dim"></span></div>
    <div class="pills">${[{ id: 'all', name: 'All' }, ...cats].map((c) =>
      `<a class="pill${c.id === state.cat ? ' on' : ''}" href="#/c/${encodeURIComponent(c.id)}">${esc(c.name)}</a>`).join('')}</div>
    <div class="toolbar">
      <input id="fq" type="search" placeholder="filter" value="${esc(state.q)}" aria-label="Filter">
      <select id="sort" aria-label="Sort">
        <option value="rec">Recommended</option>
        <option value="price-asc">Price: low to high</option>
        <option value="price-desc">Price: high to low</option>
        <option value="name-asc">Name: A to Z</option>
        <option value="name-desc">Name: Z to A</option>
      </select>
    </div>
    <div id="grid" class="grid"></div>`;
  $('#sort').value = state.sort;
  renderGrid();
}

function renderGrid() {
  const g = $('#grid');
  if (!g) return;
  const list = filtered();
  $('#cat-n').textContent = `${list.length} item${list.length === 1 ? '' : 's'}${state.q ? ` matching "${state.q}"` : ''}`;
  g.innerHTML = list.length ? list.map((it) => {
    const q = state.cart.get(it.i) || 0;
    const sub = it.parts ? `<b>${contents(it)}</b> · ${it.count > 27 ? 'double chest' : 'ender chest'}` : it.lb ? `lootbox${it.g != null ? ` · ${esc(it.lb[it.g].t)}+ guaranteed` : ''}`
      : it.in ? `${it.in.length} stack${it.in.length > 1 ? 's' : ''} inside` : pretty(it.id);
    return `<article class="card${q ? ' in-cart' : ''}${it.lb ? ' loot' : ''}" data-i="${it.i}" tabindex="0">
      ${pictureHTML(it)}
      <div class="card-body">
        <div class="name">${nameHTML(it)}</div>
        <div class="meta">${sub}</div>
        <div class="buy"><span class="price">${money(it.p)}</span>
          <span>${q ? `<span class="qbadge">×${q}</span> ` : ''}<button class="add" data-add="${it.i}" aria-label="Add ${esc(it._name)}">+</button></span></div>
      </div>
    </article>`;
  }).join('') : '<p class="status">nothing matches that.</p>';
}

// ------------------------------------------------------------------ detail
function openDetail(i) {
  const it = BY.get(i);
  if (!it) return;
  const d = $('#detail');
  const from = d.open && d.dataset.i && +d.dataset.i !== i ? +d.dataset.i : null;
  d.dataset.i = i;
  const buy = it.x
    ? `<div class="d-buy excl"><b>lootbox exclusive</b><span class="hint">can't be bought on its own. only from: ${esc(it.x.join(', '))}</span></div>`
    : `<div class="d-buy"><span class="price big">${money(it.p)}</span><span class="stepper"><button data-dq="-1" aria-label="less">−</button><input id="dq" value="1" inputmode="numeric" aria-label="Quantity"><button data-dq="1" aria-label="more">+</button></span>
      <button class="btn" data-dadd="${it.i}">add to cart</button></div>`;
  let html = `<div class="d-head">
    ${from != null ? `<button class="icon-btn" data-open="${from}" aria-label="Back">‹</button>` : ''}
    <div class="d-title"><h3>${nameHTML(it)}</h3>
    <div class="meta">${it.i < 0 ? '' : `#${it.i} · `}${it.parts ? contents(it) : it.lb ? `lootbox · ${it.s || 1} slots` : `${pretty(it.id)} · 1 slot`}</div></div>
    <button class="icon-btn" data-close aria-label="Close">&times;</button></div><div class="d-body">`;
  if (it.in) {
    html += `<div class="shot"><img src="${img('shots', it.i)}" alt="what's inside ${esc(it._name)}"
      onerror="this.parentNode.innerHTML=window.bmGrid(${it.i})"></div>`;
  }
  if (it.pic) html += `<div class="shot"><img src="${img('shots', it.pic)}" alt="what the ender chest looks like"></div>`;
  html += buy;
  if (it.parts) {
    html += `<div><p class="lb-desc">${esc(it.d)}</p><h4>What you get</h4><ul class="prizes">${it.parts.map(([i, q]) =>
      `<li data-open="${i}">${slotHTML(BY.get(i).id, q)}<span class="pn">${esc(BY.get(i)._name)}</span><span class="pv">${money(BY.get(i).p * q)}</span></li>`).join('')}</ul></div>`;
  }
  if (it.lb) html += lootHTML(it);
  if (it.e) html += `<div><h4>Enchantments</h4><div class="ench">${it.e.map((e) => `<span>${esc(e)}</span>`).join('')}</div></div>`;
  if (it.in) {
    const groups = new Map();
    for (const r of it.in) {
      const key = [r.id, r.n || '', (r.e || []).join(', ')].join('|');
      const g = groups.get(key) || { ...r, total: 0 };
      g.total += r.c;
      groups.set(key, g);
    }
    html += `<div><h4>Inside</h4><ul class="inv-list">${[...groups.values()].map((g) =>
      `<li>${slotHTML(g.id, 1, g.e)}<span><b>${esc(g.n || pretty(g.id))}</b> ×${g.total}${g.e ? `<em>${esc(g.e.join(', '))}</em>` : ''}${g.k ? `<em>holds ${g.k} stacks</em>` : ''}</span></li>`).join('')}</ul></div>`;
  }
  if (it.l) {
    const more = it.lc ? `\n<span class="more">… ${it.lc} more line${it.lc > 1 ? 's' : ''} in game</span>` : '';
    html += `<div><h4>Lore</h4><pre class="lore">${it.l.map(segsHTML).join('\n')}${more}</pre></div>`;
  }
  d.innerHTML = html + '</div>';
  if (!d.open) d.showModal();
  d.scrollTop = 0;
}

/** fallback when shots/<i>.png isn't rendered: draw the grid with icons */
window.bmGrid = (i) => {
  const it = BY.get(i);
  const max = Math.max(27, ...it.in.map((r) => r.s + 1));
  const cells = Array.from({ length: Math.ceil(max / 9) * 9 }, () => '<span class="slot"></span>');
  for (const r of it.in) cells[r.s] = slotHTML(r.id, r.c, r.e);
  return `<div class="inv">${cells.join('')}</div>`;
};

// ------------------------------------------------------------------ lootboxes
function oddsText(p) {
  if (p >= 0.1) return `${Math.round(p * 100)}%`;
  if (p >= 0.01) return `${(p * 100).toFixed(1).replace(/\.0$/, '')}%`;
  return `1 in ${Math.round(1 / p).toLocaleString('en-US')}`;
}

const RARITY = { junk: 'r-junk', useful: 'r-common', common: 'r-common', good: 'r-rare', rare: 'r-epic',
  epic: 'r-epic', legendary: 'r-legend', jackpot: 'r-jack', contraband: 'r-contra', forbidden: 'r-forbid', mythic: 'r-myth' };

function lootHTML(it) {
  const rolls = it.r || 1;
  const tiers = it.lb.slice().reverse().map((t) => {
    const p = t.w / it.tw;
    // the guarantee reroll adds to the odds of every tier at or above it
    const gw = it.g != null ? it.lb.slice(it.g).reduce((a, x) => a + x.w, 0) / it.tw : 0;
    const extra = it.g != null && it.lb.indexOf(t) >= it.g ? Math.pow(1 - gw, rolls) * (p / gw) : 0;
    const perChest = Math.min(1, 1 - Math.pow(1 - p, rolls) + extra);
    const rows = t.x.map((x) => {
      const target = x.i != null && BY.has(x.i);
      const worth = target ? `${money(BY.get(x.i).p)}` : '';
      return `<li${target ? ` data-open="${x.i}"` : ''}>${slotHTML(x.id, x.c, x.e)}<span class="pn">${esc(x.n)}</span><span class="pv">${worth}</span></li>`;
    }).join('');
    return `<details class="tier ${RARITY[t.t] || 'r-common'}"${p < 0.02 ? ' open' : ''}>
      <summary><span class="tn">${esc(t.t)}</span><span class="to">${oddsText(p)} a stack</span>
        <span class="tc">${rolls > 1 ? `${oddsText(perChest)} a chest · ` : ''}${t.x.length} prize${t.x.length > 1 ? 's' : ''}${t.a ? ' · announced' : ''}</span></summary>
      <ul class="prizes">${rows}</ul></details>`;
  }).join('');
  return `<div>${it.d ? `<p class="lb-desc">${esc(it.d)}</p>` : ''}
    <p class="hint">rolled on the server when your order ships: ${rolls > 1 ? `a chest of ${rolls} stacks, each one` : 'one prize that'}
    picks a tier by the odds below, then a random prize from that tier.${it.g != null ? ` at least one stack is <b>${esc(it.lb[it.g].t)}</b> or better.` : ''}
    you see what you got in the dm. average value ≈ ${money(it.ev || 0)}.</p>
    <h4>Odds</h4>${tiers}</div>`;
}

// ------------------------------------------------------------------ cart
function slotsUsed() {
  let n = 0;
  for (const [i, q] of state.cart) n += q * slotsOf(i);
  return n;
}

function setQty(i, q) {
  q = Math.max(0, Math.min(999, Math.floor(q) || 0));
  if (q === 0) state.cart.delete(i);
  else state.cart.set(i, q);
  save();
  renderCart();
  renderGrid();
}

const add = (i, n = 1) => {
  for (const [id, q] of BY.get(i).parts || [[i, 1]]) setQty(id, (state.cart.get(id) || 0) + q * n);
  toast(`added ${n > 1 ? n + '× ' : ''}${BY.get(i)._name}`);
};

function readRegion() {
  const ids = ['x1', 'x2', 'z1', 'z2'];
  const raw = ids.map((k) => $('#' + k).value.trim());
  const nums = raw.map((v) => (/^-?\d{1,8}$/.test(v) ? parseInt(v, 10) : NaN));
  ids.forEach((k, n) => $('#' + k).classList.toggle('bad', raw[n] !== '' && (Number.isNaN(nums[n]) || Math.abs(nums[n]) > 29999984)));
  if (raw.every((v) => v === '')) return { err: 'enter the corners of the area you want it in' };
  if (nums.some(Number.isNaN)) return { err: 'whole numbers only (block coords)' };
  if (nums.some((n) => Math.abs(n) > 29999984)) return { err: 'that is past the world border' };
  const box = {
    x1: Math.min(nums[0], nums[1]), x2: Math.max(nums[0], nums[1]),
    z1: Math.min(nums[2], nums[3]), z2: Math.max(nums[2], nums[3]),
  };
  const min = R.region_min_side;
  if (box.x2 - box.x1 < min || box.z2 - box.z1 < min) return { box, err: `make it at least ${min} × ${min} blocks` };
  return { box };
}

/** pack the cart into commands: each <= max_slots slots and <= max_command_len chars.
 *  a lootbox chest is 27 slots, everything else 1. lines can split across commands */
function buildCommands(lines, box) {
  const head = `/${R.command} `;
  const tail = box ? ` r ${box.x1} ${box.x2} ${box.z1} ${box.z2}` : '';
  const out = [];
  let cur = [], slots = 0;
  const flush = () => { if (cur.length) out.push({ text: head + cur.join(',') + tail, slots }); cur = []; slots = 0; };
  for (const [i, q] of lines) {
    const w = slotsOf(i);
    let left = q;
    while (left > 0) {
      const room = Math.floor((R.max_slots - slots) / w);
      if (room <= 0) { flush(); continue; }
      const take = Math.min(left, room);
      const tok = take > 1 ? `${i}:${take}` : String(i);
      if (cur.length && (head + [...cur, tok].join(',') + tail).length > R.max_command_len) { flush(); continue; }
      cur.push(tok); slots += take * w; left -= take;
    }
  }
  flush();
  return out;
}

function renderCart() {
  const lines = [...state.cart.entries()];
  const used = slotsUsed();
  $('#cart-lines').innerHTML = lines.length ? lines.map(([i, q]) => {
    const it = BY.get(i);
    const pic = it.in ? `<img class="mini" src="${img('thumbs', i)}" alt="" onerror="this.outerHTML=window.bmIcon('${esc(it.id)}')">`
      : iconHTML(it.lb ? 'chest' : it.id);
    return `<div class="line">${pic}
      <div style="min-width:0"><div class="nm">${esc(it._name)}</div><div class="sub">#${i} · ${money(it.p * q)}${slotsOf(i) > 1 ? ` · ${slotsOf(i) * q} slots` : ''}</div></div>
      <span class="stepper"><button data-q="${i}" data-d="-1" aria-label="less">−</button><input data-qi="${i}" value="${q}" inputmode="numeric" aria-label="Quantity"><button data-q="${i}" data-d="1" aria-label="more">+</button></span>
    </div>`;
  }).join('') : '<p class="empty">empty. go find something that looks illegal.</p>';

  const perOrder = R.max_slots;
  $('#slots-fill').style.width = Math.min(100, (used / perOrder) * 100) + '%';
  $('#slots-text').textContent = `${used}/${perOrder} slots`;
  $('.slots').classList.toggle('over', used > perOrder);

  const region = state.mode === 'region';
  $('#region').hidden = !region;
  const rr = region ? readRegion() : {};
  const box = region && !rr.err ? rr.box : null;
  $('#region-msg').textContent = region ? (rr.err || `fee ${money(deliveryFee(box))} per order`) : '';
  $('#region-msg').classList.toggle('bad', !!(region && rr.err));
  if (region) drawMap(rr.box || null);

  let items = 0;
  for (const [i, q] of lines) items += BY.get(i).p * q;
  const cmds = lines.length && !(region && rr.err) ? buildCommands(lines, box) : [];
  const fee = deliveryFee(box) * Math.max(1, cmds.length);
  $('#t-items').textContent = `${money(items)}`;
  $('#t-fee').textContent = region ? (rr.err ? '—' : `${money(fee)}`) : 'free';
  $('#t-total').innerHTML = lines.length ? `${money(items + fee)}` : '$0';
  const tooSmall = lines.length && items + fee < R.min_order_ct;

  let ch = '';
  if (!lines.length) ch = '';
  else if (region && rr.err) ch = `<p class="hint bad">fix the region to get your command</p>`;
  else if (tooSmall) ch = `<p class="hint bad">minimum order is ${money(R.min_order_ct)}</p>`;
  else {
    if (cmds.length > 1) {
      ch += `<p class="hint">over ${R.max_slots} slots, so that's <b>${cmds.length} orders</b>. paste + confirm each one${box ? ', region fee applies to each' : ''}.</p>`;
    }
    ch += cmds.map((c, n) => `<div class="cmd"><div class="cmd-top"><span>${cmds.length > 1 ? `order ${n + 1}/${cmds.length} · ` : ''}${c.slots} slot${c.slots > 1 ? 's' : ''} · ${c.text.length} chars</span>
      <button class="copy" data-copy="${n}">copy</button></div><code>${esc(c.text)}</code></div>`).join('');
    ch += `<ol class="steps"><li>paste it in chat</li><li>check the price it quotes, then <code>/${esc(R.command)} ok</code></li>
      <li>you get the coords. first one there keeps it</li></ol>`;
  }
  $('#cmds').innerHTML = ch;
  $('#cmds')._cmds = cmds;
  const count = lines.reduce((a, [, q]) => a + q, 0);
  $('#cart-count').hidden = !count;
  $('#cart-count').textContent = count;
  $('#cart-sum').textContent = `${money(items + fee)}`;
}

function drawMap(box) {
  const free = R.random_radius, far = R.far_threshold;
  let S = Math.max(free, far) * 1.15;
  if (box) S = Math.max(S, ...[box.x1, box.x2, box.z1, box.z2].map(Math.abs)) * 1.1;
  const f = S * 0.055;
  let svg = `<rect x="${-free}" y="${-free}" width="${2 * free}" height="${2 * free}" fill="#7cff4f12" stroke="#7cff4f66" stroke-width="${S / 200}"/>
    <circle r="${far}" fill="none" stroke="#ffb02e88" stroke-dasharray="${S / 60}" stroke-width="${S / 250}"/>
    <line x1="${-S}" x2="${S}" y1="0" y2="0" stroke="#ffffff18" stroke-width="${S / 300}"/>
    <line y1="${-S}" y2="${S}" x1="0" x2="0" stroke="#ffffff18" stroke-width="${S / 300}"/>
    <text x="${-free + f * 0.4}" y="${-free + f * 1.2}" font-size="${f}" fill="#7cff4f99" font-family="monospace">free zone</text>
    <text x="${far * 0.71 + f * 0.3}" y="${-far * 0.71}" font-size="${f}" fill="#ffb02e99" font-family="monospace">${far / 1000}k+</text>`;
  if (box) {
    const w = Math.max(box.x2 - box.x1, S / 120), h = Math.max(box.z2 - box.z1, S / 120);
    svg += `<rect x="${box.x1}" y="${box.z1}" width="${w}" height="${h}" fill="#ffb02e55" stroke="#ffb02e" stroke-width="${S / 150}"/>`;
  }
  svg += `<text x="${f * 0.3}" y="${-f * 0.3}" font-size="${f * 0.8}" fill="#ffffff55" font-family="monospace">0,0</text>`;
  const m = $('#map');
  m.setAttribute('viewBox', `${-S} ${-S} ${2 * S} ${2 * S}`);
  m.innerHTML = svg;
}

function openCart(on) {
  $('#cart').classList.toggle('open', on);
  $('#cart').setAttribute('aria-hidden', String(!on));
  $('#scrim').hidden = !on;
}

// ------------------------------------------------------------------ persistence
function save() {
  const region = Object.fromEntries(['x1', 'x2', 'z1', 'z2'].map((k) => [k, $('#' + k).value]));
  localStorage.setItem(LS_KEY, JSON.stringify({ lines: [...state.cart], mode: state.mode, region }));
}

function restore() {
  let s;
  try { s = JSON.parse(localStorage.getItem(LS_KEY) || 'null'); } catch { s = null; }
  if (!s) return;
  let dropped = 0;
  for (const [i, q] of s.lines || []) {
    if (BY.has(i) && !BY.get(i).x) state.cart.set(i, q);
    else dropped++;
  }
  state.mode = s.mode === 'region' ? 'region' : 'random';
  document.querySelector(`input[name="dl"][value="${state.mode}"]`).checked = true;
  for (const k of ['x1', 'x2', 'z1', 'z2']) $('#' + k).value = (s.region || {})[k] || '';
  if (dropped) setTimeout(() => toast(`${dropped} item${dropped > 1 ? 's' : ''} in your cart aren't sold anymore, removed`), 300);
}

// ------------------------------------------------------------------ misc
let toastT = 0;
function toast(msg) {
  const t = $('#toast');
  t.textContent = msg;
  t.classList.add('on');
  clearTimeout(toastT);
  toastT = setTimeout(() => t.classList.remove('on'), 1400);
}

async function copy(text) {
  try {
    await navigator.clipboard.writeText(text);
  } catch {
    const ta = Object.assign(document.createElement('textarea'), { value: text });
    document.body.append(ta);
    ta.select();
    document.execCommand('copy');
    ta.remove();
  }
  toast('copied, paste it in chat');
}

function wire() {
  window.addEventListener('hashchange', route);
  $('#search-form').addEventListener('submit', (e) => {
    e.preventDefault();
    state.q = $('#q').value;
    if (location.hash !== '#/c/all') location.hash = '#/c/all';
    else renderCategory();
  });

  let qT = 0;
  const view = $('#view');
  view.addEventListener('input', (e) => {
    if (e.target.id !== 'fq') return;
    clearTimeout(qT);
    qT = setTimeout(() => { state.q = e.target.value; $('#q').value = state.q; renderGrid(); }, 120);
  });
  view.addEventListener('change', (e) => { if (e.target.id === 'sort') { state.sort = e.target.value; renderGrid(); } });
  view.addEventListener('click', (e) => {
    const a = e.target.closest('[data-add]');
    if (a) { add(+a.dataset.add); return; }
    const c = e.target.closest('.card');
    if (c) openDetail(+c.dataset.i);
  });
  view.addEventListener('keydown', (e) => {
    const c = e.target.closest('.card');
    if (c && (e.key === 'Enter' || e.key === ' ') && e.target === c) { e.preventDefault(); openDetail(+c.dataset.i); }
  });

  const d = $('#detail');
  d.addEventListener('click', (e) => {
    if (e.target === d || e.target.closest('[data-close]')) { d.close(); return; }
    const op = e.target.closest('[data-open]');
    if (op) { openDetail(+op.dataset.open); return; }
    const dq = e.target.closest('[data-dq]');
    if (dq) { const inp = $('#dq'); inp.value = Math.max(1, (parseInt(inp.value, 10) || 1) + +dq.dataset.dq); return; }
    const da = e.target.closest('[data-dadd]');
    if (da) { add(+da.dataset.dadd, Math.max(1, parseInt($('#dq').value, 10) || 1)); d.close(); }
  });
  d.addEventListener('close', () => { delete d.dataset.i; });

  $('#cart-btn').addEventListener('click', () => openCart(true));
  $('#cart-close').addEventListener('click', () => openCart(false));
  $('#scrim').addEventListener('click', () => openCart(false));
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && $('#cart').classList.contains('open')) openCart(false); });
  $('#cart').addEventListener('click', (e) => {
    const b = e.target.closest('[data-q]');
    if (b) { const i = +b.dataset.q; setQty(i, (state.cart.get(i) || 0) + +b.dataset.d); return; }
    const c = e.target.closest('[data-copy]');
    if (c) copy($('#cmds')._cmds[+c.dataset.copy].text);
  });
  $('#cart').addEventListener('change', (e) => {
    if (e.target.dataset.qi) setQty(+e.target.dataset.qi, parseInt(e.target.value, 10));
    if (e.target.name === 'dl') { state.mode = e.target.value; save(); renderCart(); }
  });
  for (const k of ['x1', 'x2', 'z1', 'z2']) $('#' + k).addEventListener('input', () => { save(); renderCart(); });
  $('#clear').addEventListener('click', () => {
    if (state.cart.size && confirm('clear the cart?')) { state.cart.clear(); save(); renderCart(); renderGrid(); }
  });
}

boot();
