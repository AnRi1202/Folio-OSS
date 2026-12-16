// PDF reader: lazily rendered page images + selectable text layer in PDF user space.
// Layer coordinates are PDF points relative to the page box (x0, y1 top-left), unrotated;
// CSS transform applies zoom and /Rotate so selections map back to user space exactly.
import { $, h, uiIcon, api, bus, prefs, toast, loadingLabel, withLoading, guard } from './util.js';

const measure = document.createElement('canvas').getContext('2d');
const CITE = /\[(\d{1,4}(?:\s*[,–-]\s*\d{1,4})*)\]/g;
const FIGURE_TABLE = /\b(fig(?:ure)?s?\.?|tables?)\s*([sS]?\d+(?:\.\d+)*[a-z]?|[IVXLCDM]+)\b(?:\s*\([a-z]\))?/gi;
const referenceLabel = (kind, label, text) => ({ kind: /^fig/i.test(kind) ? 'figure' : 'table', label, text });
const overlaps = (r, b) => r[0] < b[2] && r[2] > b[0] && r[1] < b[3] && r[3] > b[1];
// Memo mark: a 9pt box just past the end of the last line, like a superscript (user space, y up).
const memoPin = a => {
  if (!a.comment?.trim() || !a.rects.length) return null;
  const [, , x1, y1] = a.rects[a.rects.length - 1];
  return [x1 + .5, y1 - 2, x1 + 9.5, y1 + 7];
};

export class Reader {
  constructor(item, host) {
    this.item = item; this.id = item.id;
    this.geo = item.geometry.map(g => {
      const [x0, y0, x1, y1] = g.box, W = x1 - x0, H = y1 - y0, rot = ((g.rot % 360) + 360) % 360;
      return { x0, y0, x1, y1, W, H, rot, dw: rot % 180 ? H : W, dh: rot % 180 ? W : H };
    });
    this.zoom = prefs.get('zoom', 'fit');
    this.imageRequests = new AbortController();
    this.pages = []; this.text = []; this.annots = []; this.refs = null; this.vocabRe = null;
    this.el = h('div.reader', { tabIndex: -1 });
    this.bar = h('div.toolbar.rbar',
      h('button.icon', { title: '前のページ', on: { click: () => this.go(this.current - 1) } }, uiIcon('up')),
      this.pageInput = h('input.pageno', { value: '1', on: { change: () => this.go(+this.pageInput.value - 1) } }),
      h('span.muted', '/ ' + this.geo.length),
      h('button.icon', { title: '次のページ', on: { click: () => this.go(this.current + 1) } }, uiIcon('down')),
      h('span.sep'),
      h('button.icon', { title: '縮小', on: { click: () => this.setZoom(this.scale() / 1.2, this.viewCenter()) } }, uiIcon('minus')),
      this.zoomLabel = h('button.btn.ghost', { title: '幅に合わせる', on: { click: () => this.setZoom('fit') } }, '幅'),
      h('button.icon', { title: '拡大', on: { click: () => this.setZoom(this.scale() * 1.2, this.viewCenter()) } }, uiIcon('plus')),
      h('button.btn.small', { title: 'この論文を引用マップで表示', on: { click: () => bus.emit('reader-graph') } }, '引用マップ'),
      h('button.btn.small', { on: { click: () => this.toggleOutline() } }, '章立て'),
      this.finishSlot = h('span.finish-slot'),  // 「読み終えた」 (main.js)
      h('span.spacer'),
      this.findInput = h('input.find', { type: 'search', placeholder: '文書内を検索 (⌘F)', on: { change: () => this.find(this.findInput.value), keydown: e => { if (e.key === 'Enter' && !e.isComposing && e.keyCode !== 229 && this.findInput.value === this.lastFind) { e.preventDefault(); this.findNext(e.shiftKey); } } } }),
      this.findInfo = h('span.muted.findinfo'));
    this.scroller = h('div.pages');
    this.outline = h('aside.reader-outline', { hidden: true, 'aria-label': '章立て' });
    this.referenceLinks = new WeakMap();
    this.captionDestinations = new Map();
    this.referencePreview = h('div.pdf-reference-preview', { hidden: true, role: 'region', 'aria-label': 'PDFの参照先プレビュー' });
    this.el.append(this.bar, h('div.reader-body', this.outline, this.scroller), this.referencePreview);
    host.append(this.el);
    this.current = 0;
    this.build();
    this.io = new IntersectionObserver(es => { for (const e of es) if (e.isIntersecting) this.load(+e.target.dataset.n); }, { root: this.scroller, rootMargin: '300px 0px' });
    this.pages.forEach(p => this.io.observe(p.el));
    this.scroller.addEventListener('scroll', () => { this.hideReferencePreview(); this.track(); }, { passive: true });
    this.scroller.addEventListener('pointerover', e => this.hoverReference(e));
    this.scroller.addEventListener('pointerleave', () => this.scheduleReferenceClose());
    this.scroller.addEventListener('pointerdown', () => this.hideReferencePreview());
    this.referencePreview.addEventListener('pointerenter', () => clearTimeout(this.referenceCloseTimer));
    this.referencePreview.addEventListener('pointerleave', () => this.scheduleReferenceClose());
    this.referencePreview.addEventListener('keydown', e => {
      if (e.key === 'Escape') this.hideReferencePreview();
    });
    this.scroller.addEventListener('wheel', e => {
      if ((!e.ctrlKey && !e.metaKey) || !e.deltaY) return;
      e.preventDefault();
      const factor = Math.exp(-Math.max(-120, Math.min(120, e.deltaY)) * 0.002);
      this.setZoom(this.scale() * factor, { x: e.clientX, y: e.clientY });
    }, { passive: false });
    this.ro = new ResizeObserver(() => { if (this.zoom === 'fit') this.layout(); });
    this.ro.observe(this.scroller);
    this.scroller.addEventListener('mouseup', e => setTimeout(() => this.selectionChanged(e), 0));
    this.scroller.addEventListener('click', e => this.click(e));
    this.reloadAnnotations();
  }

  destroy() {
    this.hideReferencePreview();
    this.io.disconnect();
    this.ro.disconnect();
    this.imageRequests.abort();
    for (const p of this.pages) if (p.url) URL.revokeObjectURL(p.url);
    this.el.remove();
  }

  async toggleOutline() {
    this.outline.hidden = !this.outline.hidden;
    if (this.outline.hidden || this.outlineLoaded) return;
    this.outline.replaceChildren(h('p.muted', { role: 'status' }, loadingLabel('章立てを読み込み中…')));
    try {
      const result = await api(`items/${this.id}/outline`);
      this.outlineLoaded = true;
      this.outline.replaceChildren(h('h4', '章立て'),
        h('p.muted.small', result.source === 'pdf' ? 'PDFに埋め込まれた目次' : '本文からの推定です。見出しの欠落や誤検出があります。'),
        result.entries.length ? h('ul.outline-list', result.entries.map(entry => h('li',
          h('button.outline-link', { style: { paddingLeft: (8 + Math.min(entry.level, 4) * 14) + 'px' }, on: { click: async () => {
            this.go(entry.page);
            await this.load(entry.page);
            const key = entry.title.toLowerCase().replace(/\s+/g, ' ').trim();
            const run = this.pages[entry.page]?.text?.runs?.find(r => r.t?.toLowerCase().replace(/\s+/g, ' ').includes(key));
            if (run?.b) this.goTo(entry.page, run.b[3]);
          } } }, entry.title, h('span.muted', `  ${entry.page + 1}`))))) : h('p.muted', '見出しを検出できませんでした。'));
    } catch (e) { this.outline.replaceChildren(h('p.muted', e.message || '取得できませんでした。')); }
  }

  build() {
    for (let n = 0; n < this.geo.length; n++) {
      const g = this.geo[n];
      const img = h('img', { alt: '', draggable: 'false' });
      const layer = h('div.layer', { style: { width: g.W + 'px', height: g.H + 'px' } });
      const marks = h('div.marks', { style: { width: g.W + 'px', height: g.H + 'px' } });
      const pending = h('div.page-status', { role: 'status' }, loadingLabel(`${n + 1}ページを読み込み中…`));
      const retry = h('button.btn.small.page-status', { hidden: true, on: { click: () => this.loadImage(n) } }, '表示できませんでした。再試行');
      const el = h('div.page', { dataset: { n } }, img, marks, layer, h('div.pnum', String(n + 1)), pending, retry);
      this.pages.push({ el, img, layer, marks, pending, retry, scale: 0, loaded: false, text: null });
      this.scroller.append(el);
    }
    this.layout();
  }

  scale() {
    if (this.zoom !== 'fit') return this.zoom;
    const w = this.scroller.clientWidth - 48;
    const widest = Math.max(...this.geo.map(g => g.dw));
    return Math.max(.3, Math.min(4, w / widest));
  }

  // anchor: a client point that stays over the same spot of the page (the cursor for Ctrl/⌘ + wheel, the view centre for the buttons).
  setZoom(z, anchor) {
    const keep = this.current, frac = this.fraction(), pin = anchor && this.pointAt(anchor);
    this.zoom = z === 'fit' ? 'fit' : Math.max(.3, Math.min(5, z));
    prefs.set('zoom', this.zoom);
    this.layout();
    if (!pin) return this.go(keep, frac);
    const r = pin.el.getBoundingClientRect();
    this.scroller.scrollLeft += r.left + pin.fx * r.width - anchor.x;
    this.scroller.scrollTop += r.top + pin.fy * r.height - anchor.y;
  }

  viewCenter() { const r = this.scroller.getBoundingClientRect(); return { x: r.left + r.width / 2, y: r.top + r.height / 2 }; }

  // The page under the point (or the current one, e.g. in the gap between pages) and the point's fraction of it.
  pointAt({ x, y }) {
    const el = document.elementFromPoint(x, y)?.closest('.page') || this.pages[this.current]?.el;
    if (!el || !this.el.contains(el)) return null;
    const r = el.getBoundingClientRect();
    return { el, fx: (x - r.left) / r.width, fy: (y - r.top) / r.height };
  }

  layout() {
    const k = this.scale();
    this.zoomLabel.textContent = this.zoom === 'fit' ? '幅' : Math.round(k * 100) + '%';
    this.pages.forEach((p, n) => {
      const g = this.geo[n];
      p.el.style.width = g.dw * k + 'px'; p.el.style.height = g.dh * k + 'px';
      const t = { 0: '', 90: `translate(${g.H * k}px,0) rotate(90deg)`, 180: `translate(${g.W * k}px,${g.H * k}px) rotate(180deg)`, 270: `translate(0,${g.W * k}px) rotate(270deg)` }[g.rot];
      p.layer.style.transform = p.marks.style.transform = `${t} scale(${k})`;
      if (p.loaded && this.wantScale(n) > p.scale * 1.15) this.loadImage(n);
    });
  }

  wantScale(n) { return this.geo[n].dw * this.scale() * (window.devicePixelRatio || 1) / this.geo[n].dw; }

  async load(n) {
    const p = this.pages[n];
    if (!p) return;
    if (!p.url && p.retry.hidden) this.loadImage(n);
    if (p.loading) return p.loading;
    if (p.loaded) return;
    p.loaded = true;
    p.loading = (async () => {
      try { p.text = await api(`items/${this.id}/text/${n}`); this.renderText(n); }
      catch (e) { p.loaded = false; p.layer.append(h('div.err', e.message)); }
      finally { p.loading = null; }
    })();
    return p.loading;
  }

  loadImage(n, minScale = 0) {
    const p = this.pages[n];
    p.minImageScale = Math.max(p.minImageScale || 0, minScale);
    if (p.imageLoading) return p.imageLoading;
    p.imageLoading = this.fetchPageImage(n).finally(() => { p.imageLoading = null; });
    return p.imageLoading;
  }

  async fetchPageImage(n) {
    const p = this.pages[n], s = Math.max(this.wantScale(n), p.minImageScale);
    const bucket = [1, 1.5, 2, 3, 4].find(b => b >= s) || 4;
    const signal = this.imageRequests.signal;
    if (signal.aborted || bucket <= p.scale) return;
    p.retry.hidden = true;
    p.pending.hidden = !!p.url;
    p.el.classList.remove('failed');
    let url;
    try {
      const r = await api(`items/${this.id}/page/${n}?scale=${bucket}`, undefined, { raw: true, signal });
      url = URL.createObjectURL(await r.blob());
      const image = new Image();
      image.src = url;
      await image.decode();
      if (signal.aborted) return;
      if (p.url) URL.revokeObjectURL(p.url);
      p.img.src = p.url = url;
      p.scale = bucket;
    } catch {
      if (!signal.aborted && !p.url) {
        p.el.classList.add('failed');
        p.retry.hidden = false;
      }
    } finally {
      if (url && p.url !== url) URL.revokeObjectURL(url);
      p.pending.hidden = true;
    }
    // Zoom may have changed while the first image was rendering.
    if (url && p.url === url) await this.fetchPageImage(n);
  }

  // ---------- text layer
  renderText(n) {
    const p = this.pages[n], g = this.geo[n], frag = document.createDocumentFragment();
    const links = p.text.links || [], linkedCaptions = new Map();
    p.layer.replaceChildren();
    p.text.runs.forEach((run, i) => {
      const [x0, y0, x1, y1] = run.b, height = y1 - y0, width = x1 - x0;
      if (height <= 0 || width <= 0) return;
      const span = h('span', { dataset: { i } });
      span.style.left = (x0 - g.x0) + 'px'; span.style.top = (g.y1 - y1) + 'px';
      span.style.fontSize = height + 'px';
      measure.font = `${height}px sans-serif`;
      const natural = measure.measureText(run.t.trimEnd()).width || 1;
      span.style.transform = `scaleX(${width / natural})`;
      this.fillRun(span, run.t, !Array.isArray(run.c));
      if (Array.isArray(run.chars) && run.chars.length === Array.from(run.t).length) this.alignCharacters(span, run);
      frag.append(span);
      for (const cite of run.c || []) {
        const [a, b, c, d] = cite.b;
        frag.append(h('div.cite.cite-hit', { dataset: { labels: cite.labels }, title: `引用 [${cite.labels}]`, style: {
          left: (a - g.x0) + 'px', top: (g.y1 - d) + 'px', width: (c - a) + 'px', height: (d - b) + 'px' } }));
      }
      for (const match of run.t.matchAll(FIGURE_TABLE)) {
        const [, kind, label] = match;
        const first = Array.from(run.t.slice(0, match.index)).length;
        const boxes = run.chars?.slice(first, first + match[0].length).filter(Boolean) || [];
        const left = boxes.length ? Math.min(...boxes.map(b => b[0])) : x0 + width * match.index / run.t.length;
        const right = boxes.length ? Math.max(...boxes.map(b => b[2])) : left + width * match[0].length / run.t.length;
        const caption = referenceLabel(kind, label, match[0]);
        const linked = links.filter(link => overlaps(link.r, [left, y0, right, y1]));
        for (const link of linked) linkedCaptions.set(link, caption);
        if (linked.length) continue;
        if (!run.t.slice(0, match.index).trim() && /^\s*(?:[.:|]|$)/.test(run.t.slice(match[0].length))) continue;
        const a = h('a.link.caption-reference', { style: {
          left: (left - g.x0) + 'px', top: (g.y1 - y1) + 'px', width: (right - left) + 'px', height: height + 'px',
        } });
        this.bindReferenceLink(a, null, '', caption);
        frag.append(a);
      }
    });
    for (const link of links) {
      const [x0, y0, x1, y1] = link.r;
      const a = h('a.link', { style: { left: (x0 - g.x0) + 'px', top: (g.y1 - y1) + 'px', width: (x1 - x0) + 'px', height: (y1 - y0) + 'px' }, title: link.uri });
      if (link.uri) { a.href = link.uri; a.target = '_blank'; a.rel = 'noopener noreferrer'; }
      else if (this.geo[link.dest?.page]) {
        // PDF link annotations sit above the citation hit areas. Resolve a citation
        // from its source coordinates before falling back to an internal-page preview.
        const labels = p.text.runs.flatMap(r => r.c || []).filter(c => {
          const [a, b, c1, d] = c.b;
          return Math.min(c1, x1) > Math.max(a, x0) && Math.min(d, y1) > Math.max(b, y0);
        }).map(c => c.labels);
        this.bindReferenceLink(a, link.dest, labels.join(','), linkedCaptions.get(link));
      } else continue;
      frag.append(a);
    }
    p.layer.append(frag);
    this.paintMarks(n);
    if (this.findTerm) this.markFind(n);
  }

  // Wrap citation markers and saved vocabulary inside a run.
  fillRun(span, text, findCites = true) {
    const parts = [];
    const add = (re, kind) => { if (!re) return; re.lastIndex = 0; for (const m of text.matchAll(re)) parts.push({ s: m.index, e: m.index + m[0].length, kind, m }); };
    if (findCites) add(CITE, 'cite'); add(this.vocabRe, 'vocab');
    if (!parts.length) { span.textContent = text; return; }
    parts.sort((a, b) => a.s - b.s);
    let at = 0;
    for (const part of parts) {
      if (part.s < at) continue;
      span.append(text.slice(at, part.s));
      const t = text.slice(part.s, part.e);
      if (part.kind === 'cite') span.append(h('span.cite', { dataset: { labels: part.m[1] } }, t));
      else { const v = this.vocabMap.get(t.toLowerCase()); span.append(h('mark.vw', { title: v ? v.meaning : '', dataset: { v: v ? v.id : '' }, style: v?.color ? { backgroundColor: v.color + '66', borderBottomColor: v.color } : null }, t)); }
      at = part.e;
    }
    span.append(text.slice(at));
  }

  // Keep characters in the normal inline flow so drag and double-click selection work.
  // Adjust each glyph's advance to the next PDF glyph instead of scaling a whole line.
  alignCharacters(span, run) {
    const chars = Array.from(run.t), boxes = run.chars;
    if (boxes.some((b, i) => b && i && boxes[i - 1] && b[0] < boxes[i - 1][0] - 1)) return;
    const walker = document.createTreeWalker(span, NodeFilter.SHOW_TEXT), nodes = [];
    while (walker.nextNode()) nodes.push(walker.currentNode);
    span.style.transform = ''; let index = 0, previous = null;
    for (const node of nodes) {
      const fragment = document.createDocumentFragment();
      for (const char of Array.from(node.data)) {
        const at = index++, box = boxes[at];
        let next = at + 1;
        while (next < boxes.length && !boxes[next]) next++;
        let advance = box ? ((next < boxes.length ? boxes[next][0] : box[2]) - box[0]) : 0;
        if (!box && previous && next < boxes.length) advance = Math.max(0, boxes[next][0] - previous[2]);
        if (box && at + 1 < boxes.length && !boxes[at + 1]) advance = box[2] - box[0];
        const glyph = h('span.pdf-advance', char);
        glyph.style.width = `${Math.max(0, advance)}px`;
        fragment.append(glyph);
        if (box) previous = box;
      }
      node.replaceWith(fragment);
    }
  }

  setVocab(list) {
    const words = list.map(v => v.term).filter(t => t && !/[\r\n]/.test(t)).sort((a, b) => b.length - a.length);
    this.vocabMap = new Map(list.map(v => [v.term.toLowerCase(), v]));
    this.vocabRe = words.length ? new RegExp(`(?<![\\p{L}])(?:${words.map(w => w.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|')})(?![\\p{L}])`, 'giu') : null;
    this.pages.forEach((p, n) => { if (p.text) this.renderText(n); });
  }

  // ---------- annotations
  async reloadAnnotations() {
    this.annots = await api(`items/${this.id}/annotations`).catch(() => []);
    this.pages.forEach((_, n) => this.paintMarks(n));
    bus.emit('annotations', this);
  }

  paintMarks(n) {
    const p = this.pages[n], g = this.geo[n];
    const marks = [];
    for (const a of this.annots.filter(a => a.page === n)) {
      for (const [x0, y0, x1, y1] of a.rects)
        marks.push(h('div.hl', { dataset: { a: a.id }, style: { left: (x0 - g.x0) + 'px', top: (g.y1 - y1) + 'px', width: (x1 - x0) + 'px', height: (y1 - y0) + 'px', background: a.color } }));
      const pin = memoPin(a);
      if (pin) marks.push(h('div.memo-pin', { title: a.comment, style: { left: (pin[0] - g.x0) + 'px', top: (g.y1 - pin[3]) + 'px', color: a.color } }));
    }
    p.marks.replaceChildren(...marks);
  }

  flash(n, rect) {
    const g = this.geo[n], p = this.pages[n];
    const [x0, y0, x1, y1] = rect;
    const f = h('div.flash', { style: { left: (x0 - g.x0 - 3) + 'px', top: (g.y1 - y1 - 3) + 'px', width: (x1 - x0 + 6) + 'px', height: (y1 - y0 + 6) + 'px' } });
    p.marks.append(f); setTimeout(() => f.remove(), 1800);
  }

  // ---------- navigation
  position() {
    return { top: this.scroller.scrollTop, left: this.scroller.scrollLeft };
  }

  restorePosition({ top, left }) {
    this.layout();
    this.scroller.scrollTo({ top, left, behavior: 'instant' });
    this.track();
  }

  fraction() {
    const p = this.pages[this.current];
    return p ? (this.scroller.scrollTop - p.el.offsetTop) / p.el.offsetHeight : 0;
  }

  go(n, frac = 0) {
    n = Math.max(0, Math.min(this.geo.length - 1, n | 0));
    const p = this.pages[n];
    this.scroller.scrollTop = p.el.offsetTop - 12 + frac * p.el.offsetHeight;
    this.current = n; this.pageInput.value = n + 1;
  }

  async goLines(n, first, last = first) {
    const p = this.pages[n];
    if (!p || first < 1 || last < first || last - first > 30) return toast('参照された行が見つかりません。', 'error');
    this.go(n);
    await this.load(n);
    const runs = p.text?.runs || [];
    if (last > runs.length) return toast('参照された行が見つかりません。', 'error');
    const rects = runs.slice(first - 1, last).map(r => r.b).filter(Boolean);
    if (!rects.length) return;
    this.center(n, rects);
    for (const rect of rects) this.flash(n, rect);
  }

  // Scroll so the block of user-space rects sits in the middle of the view (its top near the top when it is taller).
  center(n, rects) {
    const g = this.geo[n], p = this.pages[n];
    if (g.rot) return this.goTo(n, rects[0][3]);
    const top = Math.max(...rects.map(r => r[3])), bottom = Math.min(...rects.map(r => r[1]));
    const left = Math.min(...rects.map(r => r[0])), right = Math.max(...rects.map(r => r[2]));
    const page = p.el.getBoundingClientRect(), view = this.scroller.getBoundingClientRect(), H = this.scroller.clientHeight;
    const y0 = page.top + (g.y1 - top) / g.H * page.height, y1 = page.top + (g.y1 - bottom) / g.H * page.height;
    const x = page.left + ((left + right) / 2 - g.x0) / g.W * page.width;
    this.scroller.scrollTop += (y1 - y0 > H * .8 ? y0 - 40 : (y0 + y1) / 2 - H / 2) - view.top;
    this.scroller.scrollLeft += x - view.left - this.scroller.clientWidth / 2;
    this.current = n; this.pageInput.value = n + 1;
  }

  // Scroll so that user-space y (top of target) is near the top of the view.
  goTo(n, top) {
    const g = this.geo[n];
    if (top == null || g.rot) return this.go(n);
    this.go(n, Math.max(0, (g.y1 - top) / g.H - .02));
  }

  track() {
    const y = this.scroller.scrollTop + this.scroller.clientHeight / 3;
    let n = this.current;
    while (n > 0 && this.pages[n].el.offsetTop > y) n--;
    while (n < this.pages.length - 1 && this.pages[n + 1].el.offsetTop <= y) n++;
    if (n !== this.current) { this.current = n; this.pageInput.value = n + 1; bus.emit('page', this, n); }
  }

  // ---------- selection
  toUser(n, cx, cy) {
    const g = this.geo[n], r = this.pages[n].el.getBoundingClientRect();
    const u = Math.max(0, Math.min(1, (cx - r.left) / r.width)), v = Math.max(0, Math.min(1, (cy - r.top) / r.height));
    switch (g.rot) {
      case 90: return [g.x0 + v * g.W, g.y0 + u * g.H];
      case 180: return [g.x1 - u * g.W, g.y0 + v * g.H];
      case 270: return [g.x1 - v * g.W, g.y1 - u * g.H];
      default: return [g.x0 + u * g.W, g.y1 - v * g.H];
    }
  }

  selection() {
    const sel = getSelection();
    if (!sel.rangeCount || sel.isCollapsed) return null;
    const range = sel.getRangeAt(0);
    const startPage = (range.startContainer.nodeType === 1 ? range.startContainer : range.startContainer.parentElement)?.closest('.page');
    if (!startPage || !this.el.contains(startPage)) return null;
    const n = +startPage.dataset.n, box = startPage.getBoundingClientRect();
    const text = sel.toString().replace(/\s+/g, ' ').trim();
    if (!text) return null;
    const raw = [...range.getClientRects()].filter(r => r.width > .5 && r.height > .5 && r.bottom > box.top && r.top < box.bottom && r.right > box.left && r.left < box.right);
    // merge pieces that share a line
    const lines = [];
    for (const r of raw.sort((a, b) => a.top - b.top || a.left - b.left)) {
      const l = lines.find(l => Math.abs(l.top - r.top) < r.height * .5 && Math.abs(l.bottom - r.bottom) < r.height * .5 && r.left <= l.right + 4);
      if (l) { l.left = Math.min(l.left, r.left); l.right = Math.max(l.right, r.right); l.top = Math.min(l.top, r.top); l.bottom = Math.max(l.bottom, r.bottom); }
      else lines.push({ left: r.left, right: r.right, top: r.top, bottom: r.bottom });
    }
    const rects = lines.map(l => {
      const a = this.toUser(n, l.left, l.top), b = this.toUser(n, l.right, l.bottom);
      return [Math.min(a[0], b[0]), Math.min(a[1], b[1]), Math.max(a[0], b[0]), Math.max(a[1], b[1])].map(v => Math.round(v * 100) / 100);
    });
    const last = raw[raw.length - 1] || range.getBoundingClientRect();
    return { page: n, text, rects, context: this.context(range, text), anchor: last };
  }

  // Sentence around the selection, from neighbouring runs.
  context(range, text) {
    const span = (range.startContainer.nodeType === 1 ? range.startContainer : range.startContainer.parentElement)?.closest('.layer > span');
    const page = span?.closest('.page'); if (!span || !page) return text;
    const runs = this.pages[+page.dataset.n].text.runs, i = +span.dataset.i;
    const near = runs.slice(Math.max(0, i - 3), i + 4).map(r => r.t).join('').replace(/\s+/g, ' ');
    const sentences = near.split(/(?<=[.!?。．])\s+/);
    const hit = sentences.find(s => s.toLowerCase().includes(text.toLowerCase().slice(0, 40)));
    return (hit || near).slice(0, 600).trim();
  }

  selectionChanged(e) {
    const s = this.selection();
    if (s) bus.emit('selection', this, s, e);
    else bus.emit('selection', this, null, e);
  }

  click(e) {
    if (!getSelection().isCollapsed) return;
    const cite = e.target.closest('.cite');
    if (cite) return this.openReference(cite, cite.dataset.labels);
    const word = e.target.closest('mark.vw');
    if (word && word.dataset.v) return bus.emit('vocab-card', +word.dataset.v, word);
    const pageEl = e.target.closest('.page'); if (!pageEl) return;
    const n = +pageEl.dataset.n, [x, y] = this.toUser(n, e.clientX, e.clientY);
    const a = this.annots.find(a => a.page === n && [...a.rects, memoPin(a)].some(r => r && x >= r[0] && x <= r[2] && y >= r[1] && y <= r[3]));
    if (a) bus.emit('annotation-card', this, a, e);
  }

  // ---------- link / citation previews
  bindReferenceLink(anchor, dest, labels = '', caption = null) {
    this.referenceLinks.set(anchor, { dest, labels, caption });
    anchor.href = location.pathname + location.search;
    anchor.setAttribute('aria-label', labels ? `引用 [${labels}]` : dest ? `PDF内の参照先 p.${dest.page + 1}` : caption.text);
    anchor.addEventListener('click', async e => {
      e.preventDefault(); e.stopPropagation();
      if (!getSelection().isCollapsed) return;
      if (!caption || labels) return this.openReference(anchor, labels, dest);
      this.hideReferencePreview();
      const target = await guard(() => this.figureTableTarget(caption, dest));
      if (!anchor.isConnected || !anchor.getClientRects().length) return;
      if (target) this.jumpToReference(target);
      else if (target === null) toast('対応する図表のキャプションが見つかりませんでした。');
    });
  }

  async figureTableTarget(caption, dest) {
    if (!dest) return this.findCaption(caption);
    return await this.findCaption(caption, dest.page).catch(() => null) || dest;
  }

  jumpToReference({ page, top, kind }) {
    const offset = kind === 'figure' ? this.scroller.clientHeight / this.scale() * .7 : 0;
    this.hideReferencePreview();
    bus.emit('close-card');
    bus.emit('reader-jump', this, { page, top: top == null ? null : Math.min(this.geo[page].y1, top + offset) });
  }

  findCaption({ kind, label }, preferredPage) {
    const key = `${kind} ${label.toLowerCase()} ${preferredPage ?? ''}`;
    if (this.captionDestinations.has(key)) return this.captionDestinations.get(key);
    const request = this.lookupCaption(kind, label, preferredPage).catch(error => {
      this.captionDestinations.delete(key);
      throw error;
    });
    this.captionDestinations.set(key, request);
    return request;
  }

  async lookupCaption(kind, label, preferredPage) {
    const forms = kind === 'figure' ? ['Fig.', 'Figure', 'Fig'] : ['Table'];
    const number = label.replace(/(\d)[a-z]$/i, '$1');
    const prefix = forms.map(form => form.replace('.', '\\.')).join('|');
    const pattern = new RegExp(`^\\s*(?:${prefix})\\s*${number.replaceAll('.', '\\.')}\\b(?!\\.\\d)\\s*(.*)$`, 'i');
    const terms = forms.flatMap(form => form.endsWith('.') ? [form + ' ' + number, form + number] : [form + ' ' + number]);
    const pages = preferredPage != null ? [preferredPage] : [...new Set((await Promise.all(terms.map(term =>
      api(`find?item=${this.id}&q=${encodeURIComponent(term)}`)))).flat().map(hit => hit.page))];
    const explicit = [], inferred = [];
    for (const page of pages.slice(0, 20)) {
      if (!this.pages[page]) continue;
      const layer = this.pages[page].text || await api(`items/${this.id}/text/${page}`);
      for (const run of layer.runs) {
        const match = run.t.match(pattern);
        if (!match) continue;
        const [, tail] = match;
        const target = { page, top: run.b[3], caption: run.t.trim(), captionBox: run.b, kind };
        if (!tail || /^[.:|–—]/.test(tail)) explicit.push(target);
        else if (/^[A-Z]/.test(tail) && !/^(?:shows?|illustrates?|presents?|depicts?|compares?|summarizes?|is|we|see)\b/i.test(tail)) inferred.push(target);
      }
    }
    const found = explicit.length ? explicit : inferred;
    return found.length === 1 ? found[0] : null;
  }

  openReference(anchor, labels, dest = null) {
    this.hideReferencePreview();
    if (labels) return this.citePreview(labels, anchor, dest);
    return guard(() => this.linkPreview(dest, anchor));
  }

  hideReferencePreview() {
    clearTimeout(this.referenceTimer);
    clearTimeout(this.referenceCloseTimer);
    this.referenceAnchor = null;
    this.referenceRequest = null;
    this.referencePreview.hidden = true;
    this.referencePreview.replaceChildren();
  }

  scheduleReferenceClose() {
    clearTimeout(this.referenceCloseTimer);
    this.referenceCloseTimer = setTimeout(() => this.hideReferencePreview(), 320);
  }

  hoverReference(e) {
    if (e.pointerType === 'touch') return;
    const anchor = e.target.closest('.link,.cite');
    if (anchor && anchor === this.referenceAnchor) {
      clearTimeout(this.referenceCloseTimer);
      return;
    }
    const reference = anchor && (this.referenceLinks.get(anchor) || (anchor.dataset.labels && { labels: anchor.dataset.labels }));
    if (e.buttons || !reference) {
      this.scheduleReferenceClose();
      return;
    }
    this.hideReferencePreview();
    this.referenceAnchor = anchor;
    const request = this.referenceRequest = {};
    this.referenceTimer = setTimeout(async () => {
      const content = await this.referenceContent(reference).catch(() => null);
      if (!content || request !== this.referenceRequest || !anchor.isConnected) return;
      const box = anchor.getBoundingClientRect(), preview = this.referencePreview;
      preview.classList.toggle('image-preview', !!content.place);
      preview.replaceChildren(content.node);
      preview.hidden = false;
      this.placeReferencePreview(box);
      content.place?.();
    }, 180);
  }

  placeReferencePreview(box) {
    const preview = this.referencePreview, margin = 8, gap = 4;
    const below = innerHeight - box.bottom - gap - margin;
    const above = box.top - gap - margin;
    const right = innerWidth - box.right - gap - margin;
    const leftSpace = box.left - gap - margin;
    preview.style.maxHeight = '';
    preview.style.maxWidth = '';
    let left, top;
    if (preview.classList.contains('image-preview') &&
      (Math.max(right, leftSpace) >= 640 || (Math.max(right, leftSpace) >= 500 && Math.max(above, below) < 440))) {
      const onRight = right >= leftSpace;
      preview.style.maxWidth = `${onRight ? right : leftSpace}px`;
      left = onRight ? box.right + gap : box.left - gap - preview.offsetWidth;
      top = Math.max(margin, Math.min(box.top - 70, innerHeight - margin - preview.offsetHeight));
    } else {
      const onBottom = below >= above;
      preview.style.maxHeight = `${Math.max(140, onBottom ? below : above)}px`;
      left = Math.max(margin, Math.min(box.left, innerWidth - preview.offsetWidth - margin));
      top = onBottom ? box.bottom + gap : box.top - gap - preview.offsetHeight;
      top = Math.max(margin, Math.min(top, innerHeight - preview.offsetHeight - margin));
    }
    preview.style.left = left + 'px';
    preview.style.top = top + 'px';
  }

  async referenceContent({ dest, labels, caption }) {
    if (labels) {
      const wanted = this.citationLabels(labels);
      const printed = await this.printedRefs(wanted, dest);
      const refs = printed.length === wanted.length ? [] : await this.storedRefs();
      const entries = wanted.map(label => printed.find(p => p.label === label)?.text ||
        refs.find(r => r.label === label)?.raw);
      if (entries.some(Boolean)) return { node: h('div', h('div.small.muted', `引用 [${labels}]`),
        entries.filter(Boolean).map(entry => h('p', entry))) };
    }
    if (caption) dest = await this.figureTableTarget(caption, dest).catch(() => null);
    if (!dest) return caption ? { node: h('p', `${caption.text} のキャプションを特定できませんでした。`) } : null;
    const n = dest.page, page = this.pages[n];
    if (!page.url) await this.loadImage(n, 2);
    if (!page.url) return null;
    return this.imageReferencePreview(dest, caption);
  }

  imageReferencePreview(dest, reference) {
    const n = dest.page, g = this.geo[n], page = this.pages[n];
    const image = h('img', { src: page.url, alt: dest.caption || `PDFの ${n + 1} ページ`, draggable: false });
    const viewport = h('div.pdf-reference-image', { tabIndex: 0, 'aria-label': 'プレビュー画像。ホイールで拡大・縮小、ドラッグで移動' }, image);
    const factor = 1.25;
    let scale, fit;
    const show = (value, { x = viewport.clientWidth / 2, y = viewport.clientHeight / 2 } = {}) => {
      const before = scale || value;
      scale = Math.max(fit, Math.min(fit * 6, value));
      const left = (viewport.scrollLeft + x) * scale / before - x;
      const top = (viewport.scrollTop + y) * scale / before - y;
      image.style.width = Math.round(g.dw * scale) + 'px';
      image.style.height = Math.round(g.dh * scale) + 'px';
      viewport.scrollTo({ left, top, behavior: 'instant' });
      const wanted = Math.min(4, scale * devicePixelRatio);
      if (wanted > page.scale) {
        this.loadImage(n, wanted).then(() => { if (image.isConnected && page.url) image.src = page.url; });
      }
    };
    viewport.addEventListener('wheel', e => {
      e.preventDefault();
      if (!e.deltaY) return;
      const box = viewport.getBoundingClientRect();
      show(scale * (e.deltaY < 0 ? factor : 1 / factor), { x: e.clientX - box.left, y: e.clientY - box.top });
    }, { passive: false });
    let drag;
    viewport.addEventListener('pointerdown', e => {
      if (e.button !== 0) return;
      viewport.setPointerCapture(e.pointerId);
      drag = { x: e.clientX + viewport.scrollLeft, y: e.clientY + viewport.scrollTop };
    });
    viewport.addEventListener('pointermove', e => {
      if (drag) viewport.scrollTo({ left: drag.x - e.clientX, top: drag.y - e.clientY, behavior: 'instant' });
    });
    viewport.addEventListener('lostpointercapture', () => { drag = null; });
    const btn = (text, title, click) => h('button.btn.small', { type: 'button', title, on: { click } }, text);
    const node = h('div.pdf-reference-content',
      h('div.pdf-reference-toolbar',
        h('strong', `${reference?.text || 'リンク先'} · p.${n + 1}`), h('span.spacer'),
        btn('−', 'プレビューを縮小', () => show(scale / factor)),
        btn('＋', 'プレビューを拡大', () => show(scale * factor)),
        btn('全体', 'ページ全体を表示', () => show(fit)),
        btn('移動', '参照先に移動', () => this.jumpToReference(dest))),
      viewport, dest.caption && h('p.pdf-reference-caption', dest.caption));
    return { node, place: () => {
      fit = Math.min(viewport.clientWidth / g.dw, viewport.clientHeight / g.dh);
      const caption = dest.captionBox;
      const x = caption ? (caption[0] + caption[2] - 2 * g.x0) / (2 * g.W) : .5;
      const y = dest.top == null ? 0 : (g.y1 - dest.top) / g.H;
      const column = caption && !g.rot && x > .5 && caption[0] > g.x0 + g.W * .48 ? .75 :
        caption && !g.rot && x < .5 && caption[2] < g.x0 + g.W * .52 ? .25 : .5;
      const width = viewport.clientWidth / (g.dw * (column === .5 ? 1 : .62));
      show(width);
      const ratio = dest.kind === 'figure' ? .82 : dest.kind === 'table' ? .18 : .55;
      const vertical = g.rot === 180 ? 1 - y : g.rot % 180 ? x : y;
      const horizontal = g.rot === 90 ? 1 - y : g.rot === 270 ? y : column;
      viewport.scrollTo({ left: horizontal * g.dw * scale - viewport.clientWidth / 2,
        top: vertical * g.dh * scale - viewport.clientHeight * ratio, behavior: 'instant' });
    } };
  }

  async linkPreview(dest, anchor) {
    const n = dest.page, g = this.geo[n];
    await this.load(n);
    const t = this.pages[n].text || (this.pages[n].text = await api(`items/${this.id}/text/${n}`));
    const top = dest.top ?? g.y1;
    // keep content order (reading order); start at the first run at/below the destination
    const start = t.runs.findIndex(r => r.b[3] <= top + 4);
    const runs = start < 0 ? [] : t.runs.slice(start).filter(r => r.b[3] <= top + 4);
    const snippet = dest.caption || runs.map(r => r.t).join(' ').replace(/\s+/g, ' ').slice(0, 420);
    bus.emit('link-card', this, { page: n, top: dest.top, snippet }, anchor);
  }

  async citePreview(labels, anchor, dest = null) {
    const wanted = this.citationLabels(labels);
    const refs = (await this.storedRefs()).filter(r => wanted.includes(r.label));
    bus.emit('cite-card', this, refs, anchor, labels, dest, this.printedRefs(wanted, dest));
  }

  storedRefs() {
    return this.refs ??= api(`items/${this.id}/refs`).catch(() => { this.refs = null; return []; });
  }

  citationLabels(labels) {
    const wanted = new Set();
    for (const part of labels.split(',')) {
      const [a, b] = part.split(/[–-]/).map(x => +x.trim());
      for (let i = a; i <= (b || a) && i - a < 30; i++) wanted.add(String(i));
    }
    return [...wanted];
  }

  // Entries as printed in the PDF's reference list, looked up once per label (the card shows the stored refs first).
  printedRefs(labels, dest) {
    this.printed ??= new Map();
    const missing = labels.filter(l => !this.printed.has(l));
    if (missing.length) {
      const found = api(`items/${this.id}/printed-refs?labels=${missing.join(',')}${dest ? `&page=${dest.page}` : ''}`).catch(() => []);
      for (const l of missing) this.printed.set(l, found.then(list => list.find(p => p.label === l) || null));
    }
    return Promise.all(labels.map(l => this.printed.get(l))).then(list => list.filter(Boolean));
  }

  // ---------- find in document
  async find(term) {
    this.lastFind = term; this.findTerm = term.trim().toLowerCase();
    this.pages.forEach((p, n) => p.layer.querySelectorAll('.found').forEach(x => x.classList.remove('found')));
    if (this.findTerm.length < 2) { this.findInfo.textContent = ''; this.hits = []; return; }
    const query = this.findTerm;
    this.hits = [];
    this.findInfo.replaceChildren();
    const request = withLoading('PDF内を検索中…', () => api(`find?item=${this.id}&q=${encodeURIComponent(query)}`));
    this.findRequest = request;
    const hits = await guard(() => request);
    if (!hits || this.findRequest !== request || this.findTerm !== query || !this.el.isConnected) return;
    this.hits = hits;
    this.findInfo.textContent = this.hits.length ? `${this.hits.reduce((s, h) => s + h.count, 0)}件 / ${this.hits.length}ページ` : '0件';
    this.hitAt = -1; this.findNext();
    this.pages.forEach((p, n) => { if (p.text) this.markFind(n); });
  }

  findNext(backwards = false) {
    if (!this.hits?.length) return;
    this.hitAt = (this.hitAt + (backwards ? -1 : 1) + this.hits.length) % this.hits.length;
    const n = this.hits[this.hitAt].page;
    this.go(n);
    this.load(n).then(() => this.markFind(n, true));
  }

  markFind(n, scrollTo) {
    if (!this.findTerm) return;
    const spans = [...this.pages[n].layer.querySelectorAll(':scope > span')].filter(s => s.textContent.toLowerCase().includes(this.findTerm));
    spans.forEach(s => s.classList.add('found'));
    if (scrollTo && spans[0]) spans[0].scrollIntoView({ block: 'center' });
  }
}
