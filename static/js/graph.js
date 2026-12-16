// Local citation graph. No CDN, remote queries, or writes to the library.
import { h, api, bus, guard } from './util.js';
const NS = 'http://www.w3.org/2000/svg';
function svg(name, attrs = {}, text = null) {
  const el = document.createElementNS(NS, name);
  for (const [key, value] of Object.entries(attrs)) el.setAttribute(key, value);
  if (text != null) el.textContent = text;
  return el;
}
// One copy of /api/graph (about 3 s to build) for both maps, the left view and the paper panel. It is replaced only
// when a fetch returns something different, so a map can tell a real change by comparing its data with shared.data.
const shared = { data: null, json: '', at: 0, pending: null };
function fetchGraph() {
  return shared.pending ||= api('graph').then(data => {
    const json = JSON.stringify(data);
    if (json !== shared.json) Object.assign(shared, { data, json });
    shared.at = Date.now();
  }).finally(() => { shared.pending = null; });
}
// Year color ramp: older -> newer. Unknown years render gray.
const OLD = [215, 55, 58], NEW = [12, 62, 52];
export class CitationGraph {
  constructor(host) {
    this.host = host; this.data = null; this.selected = null; this.local = false;
    this.search = h('input', { type: 'search', placeholder: 'タイトル・著者・タグで絞り込み', 'aria-label': '引用マップの検索' });
    this.collection = h('select', { 'aria-label': '引用マップのコレクション' });
    this.layout = h('select', { 'aria-label': '引用マップの配置' }, h('option', { value: 'year' }, '年代順（左が古い）'), h('option', { value: 'network' }, 'ネットワーク'));
    this.isolated = h('input', { type: 'checkbox' });
    this.focus = h('button.btn', { disabled: true, on: { click: () => { this.local = !this.local; this.render(); bus.emit('graph-nav', true); } } }, '周辺だけ表示');
    this.status = h('p.graph-status', { role: 'status', 'aria-live': 'polite' });
    this.details = h('aside.graph-details', { 'aria-label': '選択した論文と引用関係' });
    this.canvas = svg('svg', { class: 'citation-svg', 'aria-label': '引用関係。矢印は引用する論文から引用先へ。矢印キーで移動、＋−で拡大・縮小', role: 'group', tabindex: 0 });
    this.empty = h('div.graph-empty', { hidden: true });
    this.legend = h('div.graph-legend',
      h('span', h('b', '大きさ'), ' = ライブラリ内で引用された数'),
      h('span', h('i.grad'), ' ', h('span', { dataset: { old: 1 } }, '古い'), ' → ', h('span', { dataset: { new: 1 } }, '新しい')),
      h('span', h('b', '→'), ' 引用する論文から引用先へ'));
    // Pan/zoom pad: ↑ shows what is above (like scrolling), each press moves a fifth of the view.
    const pad = (label, title, onClick) => h('button', { type: 'button', title, 'aria-label': title, on: { click: onClick } }, label);
    this.pad = h('div.graph-pad', { role: 'group', 'aria-label': 'マップの移動と拡大' },
      pad('＋', '拡大', () => this.zoomBy(1.25)), pad('↑', '上へ移動', () => this.nudge(0, 1)), pad('−', '縮小', () => this.zoomBy(1 / 1.25)),
      pad('←', '左へ移動', () => this.nudge(1, 0)), pad('⤢', '全体を表示', () => this.fit(true)), pad('→', '右へ移動', () => this.nudge(-1, 0)),
      pad('↓', '下へ移動', () => this.nudge(0, -1)));
    this.stage = h('div.graph-stage', this.canvas, this.empty, this.legend, this.pad);
    this.host.replaceChildren(h('div.graph-heading', h('h2', '引用マップ'), h('span.muted', '左が古い論文。矢印は「この論文が、向こうの論文を引用している」意味')),
      h('div.graph-controls', this.search, this.collection, this.layout,
        h('label', this.isolated, ' 孤立した論文も表示'), this.focus),
      this.status, h('div.graph-workspace', this.stage, this.details),
      h('p.graph-note', 'ライブラリ内の参考文献をDOI・arXiv ID・タイトルから照合した推定です。未解析・未所蔵・照合できない引用は線になりません。線のない論文も「孤立した論文も表示」で確認できます。'));
    let timer;
    this.search.oninput = () => { clearTimeout(timer); timer = setTimeout(() => this.render(), 180); };
    for (const el of [this.collection, this.layout, this.isolated]) el.onchange = () => this.render();
    this.zoom = 1; this.tx = 0; this.ty = 0;
    this.canvas.addEventListener('wheel', e => {
      e.preventDefault(); const box = this.canvas.getBoundingClientRect();
      this.zoomBy(e.deltaY < 0 ? 1.15 : 1 / 1.15, e.clientX - box.left, e.clientY - box.top, false);
    }, { passive: false });
    const keys = { ArrowUp: () => this.nudge(0, 1), ArrowDown: () => this.nudge(0, -1), ArrowLeft: () => this.nudge(1, 0), ArrowRight: () => this.nudge(-1, 0),
      '+': () => this.zoomBy(1.25), '=': () => this.zoomBy(1.25), '-': () => this.zoomBy(1 / 1.25), '0': () => this.fit(true) };
    this.canvas.addEventListener('keydown', e => { if (keys[e.key] && !e.altKey && !e.ctrlKey && !e.metaKey) { e.preventDefault(); keys[e.key](); } });
    this.canvas.addEventListener('pointerdown', e => {
      if (e.button !== 0 || e.target.closest('.citation-node')) return;
      cancelAnimationFrame(this.anim); this.goal = null;
      this.pan = { x: e.clientX, y: e.clientY, tx: this.tx, ty: this.ty };
      this.canvas.setPointerCapture(e.pointerId);
    });
    this.canvas.addEventListener('pointermove', e => {
      if (!this.pan) return;
      this.tx = this.pan.tx + e.clientX - this.pan.x; this.ty = this.pan.ty + e.clientY - this.pan.y; this.transform();
    });
    this.canvas.addEventListener('pointerup', e => {
      // A click on the background (not a drag) drops the focus on a paper, like Esc.
      if (this.pan && Math.hypot(e.clientX - this.pan.x, e.clientY - this.pan.y) < 4) this.clear();
      this.pan = null;
    });
    this.canvas.addEventListener('pointercancel', () => { this.pan = null; });
    document.addEventListener('keydown', e => {
      if (e.key === 'Escape' && !this.host.hidden && !document.querySelector('dialog[open]') && !/INPUT|TEXTAREA|SELECT/.test(e.target.tagName)) this.clear();
    });
    this.observer = new ResizeObserver(() => { if (this.host.getBoundingClientRect().width) this.fit(); });
    this.observer.observe(this.stage);
  }
  // Showing a map uses the shared copy at once. A copy over five minutes old is fetched again in the background
  // (research imports arrive every five minutes) and this map is redrawn only if something changed.
  async load(render = true) {
    if (!shared.data) {
      this.status.textContent = '引用関係を照合しています…';
      await guard(fetchGraph);
      if (!shared.data) { this.status.textContent = '読み込めませんでした。マップを開き直すと再試行します。'; return; }
    } else if (Date.now() - shared.at > 5 * 60e3) {
      fetchGraph().then(() => { if (this.data !== shared.data) this.adopt(true); }, () => {});
    }
    if (!this.adopt(render) && render) this.fit();
  }
  adopt(render) {
    if (this.data === shared.data) return false;
    this.data = shared.data;
    const names = new Map(this.data.collections.map(c => [c.id, c]));
    const roots = this.data.collections.filter(c => c.parent_id == null), root = roots.length === 1 ? roots[0].id : null;  // 「分野から探す」1つなら省く
    const full = c => { const parts = [c.name], seen = new Set([c.id]); let p = names.get(c.parent_id);
      while (p && !seen.has(p.id) && p.id !== root) { parts.unshift(p.name); seen.add(p.id); p = names.get(p.parent_id); } return parts.join(' / '); };
    const previous = this.collection.value;
    this.collection.replaceChildren(h('option', { value: '' }, root ? 'すべての分野' : 'すべてのコレクション'), ...this.data.collections.filter(c => c.id !== root).map(c => h('option', { value: c.id }, full(c))));
    this.collection.value = previous;
    if (!this.data.nodes.some(n => n.id === this.selected)) { this.selected = null; this.local = false; }
    if (render) this.render();
    return true;
  }
  // Selection changes are history entries (main.js 'graph-nav'): following a link pushes, clicking a dot or clearing replaces.
  go(id) { this.selected = id; this.render(); bus.emit('graph-nav', true); }
  // 一覧と並べたとき: 一覧の分野に合わせて絞り込み、一覧で選んだ論文を強調する（再描画しない）
  filter(collection) { const v = collection ? String(collection) : ''; if (this.collection.value !== v) { this.collection.value = v; this.render(); } }
  highlight(id) { if (this.selected !== id) this.selectors?.get(id)?.(true); }
  clear() {
    if (this.selected == null && !this.local) return;
    this.selected = null; this.local = false; this.render(); bus.emit('graph-nav', false);
  }
  async restore({ selected = null, local = false } = {}) {
    await this.load(false);
    this.selected = this.data?.nodes.some(n => n.id === selected) ? selected : null;
    this.local = local && this.selected != null; this.render();
  }
  render() {
    if (!this.data) return;
    const query = this.search.value.trim().toLowerCase();
    const collection = this.collection.value;
    const descendants = new Set(collection ? [+collection] : []);
    if (collection) { let size; do { size = descendants.size; for (const c of this.data.collections) if (descendants.has(c.parent_id)) descendants.add(c.id); } while (size !== descendants.size); }
    let nodes = this.data.nodes.filter(n => (!collection || n.collections.some(c => descendants.has(c))) &&
      (!query || [n.title, n.year, ...n.authors, ...n.tags].join(' ').toLowerCase().includes(query)));
    let ids = new Set(nodes.map(n => n.id));
    let edges = this.data.edges.filter(e => ids.has(e.source) && ids.has(e.target));
    if (this.local && this.selected != null) {
      const neighbors = new Set([this.selected]);
      for (const e of edges) if (e.source === this.selected || e.target === this.selected) { neighbors.add(e.source); neighbors.add(e.target); }
      nodes = nodes.filter(n => neighbors.has(n.id)); ids = new Set(nodes.map(n => n.id));
      edges = edges.filter(e => ids.has(e.source) && ids.has(e.target));
    }
    const connected = new Set(edges.flatMap(e => [e.source, e.target]));
    if (!this.isolated.checked) nodes = nodes.filter(n => connected.has(n.id) || n.id === this.selected);
    this.nodes = nodes; this.edges = edges;
    this.focus.disabled = this.selected == null;
    this.focus.textContent = this.local ? '全体の関係に戻る' : '周辺だけ表示';
    this.status.textContent = `${nodes.length} 論文 · ${edges.length} 引用関係（全体 ${this.data.nodes.length} 論文 / ${this.data.edges.length} 関係） · 未照合の参考文献 ${this.data.stats.unmatched_references} 件`;
    this.empty.hidden = nodes.length > 0;
    this.empty.textContent = query || collection ? '条件に合う引用関係がありません。条件を変えるか、孤立した論文を表示してください。' : '引用関係がまだ見つかっていません。孤立した論文を表示するか、論文の参考文献を確認してください。';
    this.draw(); this.detail();
  }
  degrees() {
    const deg = new Map(this.nodes.map(n => [n.id, { in: 0, out: 0 }]));
    for (const e of this.edges) {
      if (deg.has(e.target)) deg.get(e.target).in++;
      if (deg.has(e.source)) deg.get(e.source).out++;
    }
    return deg;
  }
  yearRange() {
    const years = this.nodes.map(n => (/^\d{4}$/.test(n.year) ? +n.year : null)).filter(Boolean);
    return years.length ? [Math.min(...years), Math.max(...years)] : [2000, 2026];
  }
  colorFor(year) {
    if (!/^\d{4}$/.test(String(year))) return 'hsl(220 8% 62%)';
    const [lo, hi] = this.yearRange(), t = hi > lo ? (Math.max(lo, Math.min(hi, +year)) - lo) / (hi - lo) : .5;
    const lerp = (a, b) => Math.round(a + (b - a) * t);
    return `hsl(${lerp(OLD[0], NEW[0])} ${lerp(OLD[1], NEW[1])}% ${lerp(OLD[2], NEW[2])}%)`;
  }
  positions(deg) {
    const nodes = this.nodes;
    if (this.layout.value !== 'year') {
      const pts = nodes.map((n, i) => ({ ...n, x: 500 + 340 * Math.cos(i * 2.39996) * Math.sqrt((i + 1) / nodes.length), y: 350 + 260 * Math.sin(i * 2.39996) * Math.sqrt((i + 1) / nodes.length) }));
      const byId = new Map(pts.map(n => [n.id, n]));
      for (let step = 0; step < 85; step++) {
        const dx = new Float64Array(pts.length), dy = new Float64Array(pts.length);
        for (let i = 0; i < pts.length; i++) for (let j = i + 1; j < pts.length; j++) {
          const x = pts[i].x - pts[j].x, y = pts[i].y - pts[j].y, d = Math.max(40, x * x + y * y), f = 600 / d;
          dx[i] += x * f; dy[i] += y * f; dx[j] -= x * f; dy[j] -= y * f;
        }
        for (const e of this.edges) {
          const a = byId.get(e.source), b = byId.get(e.target);
          const x = (b.x - a.x) * .015, y = (b.y - a.y) * .015;
          a.x += x; a.y += y; b.x -= x; b.y -= y;
        }
        pts.forEach((n, i) => { n.x += Math.max(-12, Math.min(12, dx[i])) + (500 - n.x) * .002; n.y += Math.max(-12, Math.min(12, dy[i])) + (350 - n.y) * .002; });
      }
      this.years = [];
      return pts;
    }
    // Timeline: one block per year that has papers, left to right. Blocks are equally spaced (not proportional to
    // the year gap) so a lone 1966 paper does not squeeze the rest to one side. Most-cited papers come first,
    // filled column by column; the row count is the one that lets the whole map fit the stage largest.
    const cellW = 24, rowH = 28, gap = 30;
    const byYear = new Map();
    for (const n of nodes) {
      const y = /^\d{4}$/.test(String(n.year)) ? +n.year : null;
      if (!byYear.has(y)) byYear.set(y, []);
      byYear.get(y).push(n);
    }
    for (const list of byYear.values()) list.sort((a, b) => (deg.get(b.id)?.in || 0) - (deg.get(a.id)?.in || 0) || String(a.title).localeCompare(String(b.title)));
    const years = [...byYear.keys()].filter(y => y != null).sort((a, b) => a - b);
    if (byYear.has(null)) years.push(null);
    const W = this.stage.clientWidth || 900, H = this.stage.clientHeight || 600;
    let rows = 1, best = -1;
    for (let r = 1; r <= Math.max(1, ...[...byYear.values()].map(l => l.length)); r++) {
      const width = years.reduce((sum, y) => sum + Math.ceil(byYear.get(y).length / r) * cellW + gap, 0) + 200;
      const z = Math.min(W / width, H / (r * rowH + 100));
      if (z > best) { best = z; rows = r; }
    }
    const pts = []; this.years = []; this.rows = rows * rowH;
    let x = 0;
    for (const y of years) {
      const list = byYear.get(y), cols = Math.ceil(list.length / rows);
      list.forEach((n, i) => pts.push({ ...n, x: x + Math.floor(i / rows) * cellW, y: (i % rows) * rowH }));
      this.years.push({ label: y == null ? '年不明' : String(y), x: x + (cols - 1) * cellW / 2, start: x - gap / 2 });
      x += cols * cellW + gap;
    }
    return pts;
  }
  draw() {
    this.canvas.replaceChildren();
    const defs = svg('defs'), marker = svg('marker', { id: 'citation-arrow', viewBox: '0 0 10 10', refX: 9, refY: 5, markerWidth: 7, markerHeight: 7, orient: 'auto-start-reverse' });
    marker.append(svg('path', { d: 'M 0 0 L 10 5 L 0 10 z', fill: 'context-stroke' })); defs.append(marker); this.canvas.append(defs);
    this.world = svg('g'); this.canvas.append(this.world);
    const deg = this.degrees(), positioned = this.positions(deg), byId = new Map(positioned.map(n => [n.id, n])); this.positioned = positioned;
    const neighbors = new Set();
    if (this.selected != null) {
      neighbors.add(this.selected);
      for (const e of this.edges) if (e.source === this.selected || e.target === this.selected) { neighbors.add(e.source); neighbors.add(e.target); }
    }
    const timeline = this.layout.value === 'year';
    // Text keeps a fixed on-screen size (see relabel); widths are measured once in screen pixels.
    const font = getComputedStyle(this.canvas).fontFamily, ctx = (this.ctx ||= document.createElement('canvas').getContext('2d'));
    const width = (text, weight = 400) => { ctx.font = `${weight} 12px ${font}`; return ctx.measureText(text).width + 4; };
    this.yearLabels = this.years.map((year, i) => {
      if (timeline && i) this.world.append(svg('line', { x1: year.start, y1: -40, x2: year.start, y2: this.rows, class: 'citation-grid' }));
      const el = svg('text', { x: year.x, y: -22, class: 'citation-year', 'text-anchor': 'middle' }, year.label);
      this.world.append(el);
      return { el, x: year.x, w: width(year.label, 600) };
    });
    this.labels = []; this.selectors = new Map(); this.arcs = [];
    this.canvas.style.setProperty('--edge-alpha', this.edges.length > 400 ? .35 : this.edges.length > 80 ? .5 : .7); // fewer lines, darker
    // Every line bows to the left of its direction, more the longer it is, so a citation that skips a paper on the
    // same row or column (C → A with B between) arcs past B instead of running through it, and A ⇄ B are two arcs.
    // Citations mostly point back in time (right to left), so on the timeline they bow below the row.
    for (const e of this.edges) {
      const a = byId.get(e.source), b = byId.get(e.target);
      if (!a || !b) continue;
      const x = b.x - a.x, y = b.y - a.y, distance = Math.max(1, Math.hypot(x, y)), ux = x / distance, uy = y / distance;
      const bow = timeline ? 6 * Math.sqrt(distance) : .25 * distance, along = timeline ? .15 * distance : distance / 3;
      const c1x = a.x + ux * along + uy * bow, c1y = a.y + uy * along - ux * bow;
      const c2x = b.x - ux * along + uy * bow, c2y = b.y - uy * along - ux * bow;
      const radius = 6 + Math.min(10, 2.4 * Math.sqrt(deg.get(b.id)?.in || 0));
      const k = (radius + 3) / Math.max(1, Math.hypot(c2x - b.x, c2y - b.y)), ex = b.x + (c2x - b.x) * k, ey = b.y + (c2y - b.y) * k;
      this.arcs.push({ x: (a.x + b.x) / 2 + uy * bow * .75, y: (a.y + b.y) / 2 - ux * bow * .75 }); // the curve's farthest point, for fit
      const dim = this.selected != null && e.source !== this.selected && e.target !== this.selected;
      const cls = 'citation-edge' + (e.source === this.selected || e.target === this.selected ? ' related' : '') + (dim ? ' dim' : '');
      const line = svg('path', { d: `M ${a.x} ${a.y} C ${c1x} ${c1y}, ${c2x} ${c2y}, ${ex} ${ey}`, 'data-source': e.source, 'data-target': e.target, class: cls, 'marker-end': 'url(#citation-arrow)' });
      line.append(svg('title', {}, `${a.title} → ${b.title}`)); this.world.append(line);
    }
    // Labels live in their own layer above every dot, so later dots never cover them.
    const labelLayer = svg('g');
    for (const n of positioned) {
      const inDeg = deg.get(n.id)?.in || 0;
      const g = svg('g', { class: 'citation-node' + (n.id === this.selected ? ' selected' : '') + (this.selected != null && !neighbors.has(n.id) ? ' dim' : ''), transform: `translate(${n.x},${n.y})`, tabindex: 0, role: 'button', 'aria-label': `${n.title} ${n.year || ''}、引用${inDeg}件`, 'data-id': n.id });
      const radius = 6 + Math.min(10, 2.4 * Math.sqrt(inDeg));
      const circle = svg('circle', { r: radius });
      const fill = this.colorFor(n.year); circle.style.fill = fill; g.__fill = fill;
      g.append(circle, svg('title', {}, `${n.title}\n${n.authors.join(', ')}\n${n.year || '年不明'} · ライブラリ内で ${inDeg} 件から引用`));
      const label = n.title.length > 36 ? n.title.slice(0, 36) + '…' : n.title;
      const text = svg('text', { x: n.x + radius + 3, y: n.y, class: 'citation-label' }, label);
      labelLayer.append(text);
      for (const [on, off] of [['pointerenter', 'pointerleave'], ['focus', 'blur']]) {
        g.addEventListener(on, () => text.classList.add('hover')); g.addEventListener(off, () => text.classList.remove('hover'));
      }
      this.labels.push({ el: text, id: n.id, x: n.x, y: n.y, r: radius, in: inDeg, w: width(label) });
      const select = (fromList = false) => {
        this.selected = n.id; this.focus.disabled = false;
        for (const el of this.canvas.querySelectorAll('.citation-node')) {
          const on = +el.dataset.id === n.id, near = on || this.edges.some(e => (e.source === n.id && e.target === +el.dataset.id) || (e.target === n.id && e.source === +el.dataset.id));
          el.classList.toggle('selected', on); el.classList.toggle('dim', !near);
          const c = el.querySelector('circle'); if (c) c.style.fill = on ? 'var(--accent)' : el.__fill;
        }
        for (const el of this.canvas.querySelectorAll('.citation-edge')) {
          const on = +el.dataset.source === n.id || +el.dataset.target === n.id;
          el.classList.toggle('related', on); el.classList.toggle('dim', !on);
        }
        this.relabel(); this.detail(); bus.emit('graph-nav', false);
        if (!fromList) bus.emit('graph-select', n.id);
      };
      this.selectors.set(n.id, select);
      g.addEventListener('click', () => select()); g.addEventListener('dblclick', () => bus.emit('open', n.id));
      g.addEventListener('keydown', e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); select(); } });
      this.world.append(g);
    }
    this.world.append(labelLayer);
    this.fit();
  }
  fit(animate = false) {
    if (!this.world || !this.positioned?.length || !this.stage.clientWidth) return;
    const points = [...this.positioned, ...this.arcs], xs = points.map(n => n.x), ys = points.map(n => n.y);
    const minX = Math.min(...xs) - 70, minY = Math.min(...ys, this.years.length ? -40 : Infinity) - 35;
    const width = Math.max(180, Math.max(...xs) - minX + 200), height = Math.max(160, Math.max(...ys) - minY + 60);
    const zoom = Math.min(1.5, (this.stage.clientWidth - 24) / width, (this.stage.clientHeight - 24) / height);
    this.setView((this.stage.clientWidth - width * zoom) / 2 - minX * zoom, (this.stage.clientHeight - height * zoom) / 2 - minY * zoom, zoom, animate);
  }
  nudge(dx, dy) {
    const g = this.goal || this;
    this.setView(g.tx + dx * this.stage.clientWidth * .2, g.ty + dy * this.stage.clientHeight * .2, g.zoom);
  }
  zoomBy(factor, x = this.stage.clientWidth / 2, y = this.stage.clientHeight / 2, animate = true) {
    const g = this.goal || this, zoom = Math.max(.15, Math.min(5, g.zoom * factor));
    this.setView(x - (x - g.tx) * zoom / g.zoom, y - (y - g.ty) * zoom / g.zoom, zoom, animate);
  }
  // Buttons, keys and 全体を表示 glide there when 「なめらかな動き」 is on; drag, wheel and redraws stay immediate.
  setView(tx, ty, zoom, animate = true) {
    cancelAnimationFrame(this.anim); this.goal = null;
    if (!animate || !document.body.classList.contains('smooth')) { Object.assign(this, { tx, ty, zoom }); this.transform(); return; }
    const from = { tx: this.tx, ty: this.ty, zoom: this.zoom }, start = performance.now();
    this.goal = { tx, ty, zoom };
    const step = now => {
      const t = Math.min(1, (now - start) / 240), e = 1 - (1 - t) ** 3;
      this.tx = from.tx + (tx - from.tx) * e; this.ty = from.ty + (ty - from.ty) * e; this.zoom = from.zoom + (zoom - from.zoom) * e;
      this.transform();
      if (t < 1) this.anim = requestAnimationFrame(step); else this.goal = null;
    };
    this.anim = requestAnimationFrame(step);
  }
  transform() {
    this.world?.setAttribute('transform', `translate(${this.tx},${this.ty}) scale(${this.zoom})`);
    this.canvas.style.setProperty('--z', this.zoom); // CSS divides font sizes by this, so text stays the same size on screen
    this.relabel();
  }
  // Show as many labels as fit on screen without overlapping: the selected paper and its neighbours first
  // (only those while something is selected), then the most cited. Zooming in reveals more; hover shows any.
  relabel() {
    if (!this.labels) return;
    const z = this.zoom, W = this.stage.clientWidth, H = this.stage.clientHeight, placed = [];
    const near = new Set(this.selected == null ? [] : [this.selected]);
    for (const e of this.edges) if (e.source === this.selected || e.target === this.selected) { near.add(e.source); near.add(e.target); }
    const rank = l => l.id === this.selected ? 3e9 : near.has(l.id) ? 2e9 + l.in : l.in;
    for (const l of [...this.labels].sort((a, b) => rank(b) - rank(a))) {
      const x = (l.x + l.r + 3) * z + this.tx, y = l.y * z + this.ty, box = [x - 2, y - 9, x + l.w, y + 9];
      const show = (this.selected == null || near.has(l.id)) && box[2] > 0 && box[0] < W && box[3] > 0 && box[1] < H &&
        !placed.some(p => box[0] < p[2] && p[0] < box[2] && box[1] < p[3] && p[1] < box[3]);
      if (show) placed.push(box);
      l.el.classList.toggle('prominent', show);
    }
    let right = -Infinity;
    for (const y of this.yearLabels) {
      const x = y.x * z + this.tx, show = x - y.w / 2 > right + 8;
      if (show) right = x + y.w / 2;
      y.el.classList.toggle('thinned', !show);
    }
  }
  detail() {
    const n = this.data.nodes.find(n => n.id === this.selected);
    if (!n) {
      const deg = new Map(); for (const e of this.data.edges) deg.set(e.target, (deg.get(e.target) || 0) + 1);
      const top = this.data.nodes.filter(x => deg.get(x.id)).sort((a, b) => deg.get(b.id) - deg.get(a.id)).slice(0, 10);
      this.details.replaceChildren(h('h3', '引用のつながりを辿る'),
        h('p', '点を選ぶと、引用先・この論文を引用する論文が表示されます。点の大きさは引用された数、色は年（青いほど古い）です。'),
        h('p.muted', '点をダブルクリックしてPDFを開く。背景のドラッグ・右下のボタン・矢印キーで移動、ホイールか＋−で拡大・縮小。文字は重ならない分だけ表示し、拡大すると増えます。点に重ねると題名が出ます。'),
        top.length ? h('div.graph-links', h('h3', 'ライブラリ内でよく引用される論文 TOP ' + top.length),
          ...top.map(x => h('div.graph-reference', h('button.graph-link', { on: { click: () => this.go(x.id) } }, x.title),
            h('span.muted', `${x.year || '年不明'} · ${deg.get(x.id)} 件から引用`)))) : null);
      return;
    }
    const names = new Map(this.data.nodes.map(n => [n.id, n]));
    const outgoing = this.data.edges.filter(e => e.source === n.id), incoming = this.data.edges.filter(e => e.target === n.id);
    const group = (title, edges, other) => h('div.graph-links', h('h3', `${title} ${edges.length}件`), ...edges.map(e => {
      const target = names.get(e[other]);
      return h('div.graph-reference', h('button.graph-link', { on: { click: () => this.go(target.id) } }, target.title),
        h('span.muted', `${target.year || '年不明'} · ${e.methods.map(m => ({ doi: 'DOI一致', arxiv: 'arXiv ID一致', title: 'タイトル一致（推定）' }[m])).join(' / ')}`),
        h('details', h('summary', '照合した参考文献'), ...e.references.map(r => h('p', `${r.label || ''} ${r.text}`))));
    }));
    this.details.replaceChildren(h('h3', n.title), h('p.muted', [n.year, n.authors.join(', ')].filter(Boolean).join(' · ')),
      h('div.row', h('button.btn.primary', { on: { click: () => bus.emit('open', n.id) } }, n.has_file ? 'PDFを開く' : '情報を開く'),
        h('button.btn', { title: '背景のクリックでも解除できます', on: { click: () => this.clear() } }, '選択を解除（Esc）')),
      h('div.chips', ...n.tags.map(t => h('span.chip', t))), group('引用先', outgoing, 'target'), group('この論文を引用', incoming, 'source'));
  }
}
