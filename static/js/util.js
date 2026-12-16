// Shared helpers: DOM builder, API client, event bus, toasts, dialogs, safe Markdown.
export const $ = (s, root = document) => root.querySelector(s);
export const $$ = (s, root = document) => [...root.querySelectorAll(s)];

const token = location.hash.slice(1);
if (token) { sessionStorage.setItem('wb-token', token); history.replaceState(null, '', location.pathname); }
export const TOKEN = token || sessionStorage.getItem('wb-token') || '';

// h('div.cls#id', {attrs, on:{click}}, ...children)
export function h(spec, attrs = {}, ...kids) {
  const [, tag = 'div', rest = ''] = spec.match(/^([a-z0-9]*)(.*)$/i);
  const el = document.createElement(tag || 'div');
  for (const m of rest.matchAll(/([.#])([\w-]+)/g)) m[1] === '.' ? el.classList.add(m[2]) : (el.id = m[2]);
  if (attrs && (typeof attrs !== 'object' || attrs instanceof Node || Array.isArray(attrs))) { kids.unshift(attrs); attrs = {}; }
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k === 'on') for (const [e, f] of Object.entries(v)) el.addEventListener(e, f);
    else if (k === 'style' && typeof v === 'object') Object.assign(el.style, v);
    else if (k === 'dataset') Object.assign(el.dataset, v);
    else if (k in el && k !== 'list' && typeof v !== 'string') el[k] = v;
    else el.setAttribute(k, v === true ? '' : v);
  }
  for (const k of kids.flat(Infinity)) if (k != null && k !== false) el.append(k instanceof Node ? k : String(k));
  return el;
}

// Publisher PDFs are added only from files selected by the user.
export function manualArticle(identifier) {
  const value = (identifier || '').trim();
  const doi = value.match(/^(?:doi:\s*|https?:\/\/(?:dx\.)?doi\.org\/)?(10\.(?:1145|1109)\/\S+)$/i)?.[1];
  if (doi) return 'https://doi.org/' + doi;
  try {
    const u = new URL(value);
    if (!['http:', 'https:'].includes(u.protocol) || u.username || u.password) return '';
    if (!/(^|\.)(ieeexplore\.ieee\.org|dl\.acm\.org)\.?$/i.test(u.hostname)) return '';
    for (const key of [...u.searchParams.keys()]) if (!['arnumber', 'tp'].includes(key)) u.searchParams.delete(key);
    u.hash = '';
    return u.href;
  } catch { return ''; }
}

export async function api(path, body, opts = {}) {
  const init = { method: body === undefined ? 'GET' : 'POST', headers: { 'X-Session-Token': TOKEN }, signal: opts.signal };
  if (body instanceof Blob || body instanceof ArrayBuffer) { init.body = body; init.headers['Content-Type'] = 'application/pdf'; }
  else if (body !== undefined) { init.body = JSON.stringify(body); init.headers['Content-Type'] = 'application/json'; }
  const r = await fetch('/api/' + path, init);
  if (opts.raw) { if (!r.ok) throw Error((await r.json().catch(() => ({}))).error || r.statusText); return r; }
  const kind = r.headers.get('Content-Type') || '';
  const v = kind.includes('json') ? await r.json() : await r.text();
  if (!r.ok) throw Error((v && v.error) || '処理に失敗しました');
  return v;
}

export async function blobURL(path) {
  const r = await api(path, undefined, { raw: true });
  return URL.createObjectURL(await r.blob());
}

export function download(data, name, type = 'application/octet-stream') {
  const blob = data instanceof Blob ? data : new Blob([data], { type });
  const a = h('a', { href: URL.createObjectURL(blob), download: name });
  document.body.append(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 30000);
}

export const b64ToBytes = b => Uint8Array.from(atob(b), c => c.charCodeAt(0));

const ICON_PATHS = {"library": "<path d=\"M4 5v14M8 5v14M12 5v14M16 5l4 13\"/>", "graph": "<circle cx=\"6\" cy=\"7\" r=\"2.5\"/><circle cx=\"18\" cy=\"5\" r=\"2.5\"/><circle cx=\"17\" cy=\"18\" r=\"2.5\"/><path d=\"M8.5 6.6l7-1.2M7.5 9l7.8 7.2M18 7.5l-.8 8\"/>", "user": "<circle cx=\"12\" cy=\"8\" r=\"3.5\"/><path d=\"M5 20v-1a7 7 0 0 1 14 0v1\"/>", "file": "<path d=\"M6 3h8l4 4v14H6zM14 3v5h4M9 12h6M9 16h6\"/>", "history": "<path d=\"M3 12a9 9 0 1 0 3-6.7L3 8M3 3v5h5M12 7v5l3 2\"/>", "plus": "<path d=\"M12 5v14M5 12h14\"/>", "up": "<path d=\"M12 19V5M6 11l6-6 6 6\"/>", "down": "<path d=\"M12 5v14M6 13l6 6 6-6\"/>", "minus": "<path d=\"M5 12h14\"/>"};
ICON_PATHS.copy = '<rect x="8" y="8" width="11" height="12" rx="2"/><path d="M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v9a2 2 0 0 0 2 2h2"/>';
ICON_PATHS.edit = '<path d="M4 20l4-.8L19 8.2a2.1 2.1 0 0 0-3-3L5 16.2 4 20zM14.5 6.7l2.8 2.8"/>';
export const spinner = () => h('span.spinner', { 'aria-hidden': 'true' });

export const loadingLabel = message => h('span.loading-label', spinner(), message);

// Delay visibility so fast operations do not flash. Show the most recent pending operation.
const visibleOperations = new Map();
function renderActivity() {
  const host = $('#activity');
  const message = [...visibleOperations.values()].at(-1) || '';
  if (host.textContent !== message) host.replaceChildren(...(message ? [loadingLabel(message)] : []));
}

export async function withLoading(message, run) {
  const operation = Symbol();
  const timer = setTimeout(() => {
    visibleOperations.set(operation, message);
    renderActivity();
  }, 160);
  try { return await run(); }
  finally {
    clearTimeout(timer);
    if (visibleOperations.delete(operation)) renderActivity();
  }
}

export function uiIcon(name) {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  for (const [k, v] of Object.entries({ class: 'ui-icon', viewBox: '0 0 24 24', fill: 'none', stroke: 'currentColor', 'stroke-width': '1.8', 'stroke-linecap': 'round', 'stroke-linejoin': 'round', 'aria-hidden': 'true', focusable: 'false' })) svg.setAttribute(k, v);
  for (const match of (ICON_PATHS[name] || '').matchAll(/<(path|circle|rect)\s+([^>]+)\/>/g)) {
    const node = document.createElementNS('http://www.w3.org/2000/svg', match[1]);
    for (const attr of match[2].matchAll(/([\w-]+)="([^"]*)"/g)) node.setAttribute(attr[1], attr[2]);
    svg.append(node);
  }
  return svg;
}

// Tiny event bus + shared state
const handlers = {};
export const bus = {
  on(e, f) { (handlers[e] ||= []).push(f); },
  emit(e, ...a) { for (const f of handlers[e] || []) f(...a); },
};

export const prefs = {
  get(k, d) { try { const v = localStorage.getItem('wb-' + k); return v == null ? d : JSON.parse(v); } catch { return d; } },
  set(k, v) { try { localStorage.setItem('wb-' + k, JSON.stringify(v)); } catch { /* storage unavailable */ } },
};

function toastNode(msg, kind, open) {
  if (!open) return h('div.toast.' + kind, msg);
  const button = h('button.toast.' + kind, { type: 'button', title: '保存先を開く', on: {
    click: () => { button.remove(); guard(open); },
  } }, msg, h('span.toast-arrow', { 'aria-hidden': 'true' }, '→'));
  return button;
}

function expireToast(node, ms) {
  if (ms > 0) setTimeout(() => {
    if (node.matches(':hover, :focus-visible')) return expireToast(node, 1000);
    node.classList.add('out'); setTimeout(() => node.remove(), 300);
  }, ms);
}

export function toast(msg, kind = 'info', ms = 4200, open = null) {
  const t = toastNode(msg, kind, open);
  $('#toasts').append(t);
  expireToast(t, ms);
  return t;
}

// A pending operation has no expiry; only its terminal state starts a timer.
export function progressToast(message) {
  const node = toast(message, 'info', 0);
  node.classList.add('import-progress'); node.setAttribute('role', 'status');
  let done = false;
  return {
    update(text) { if (!done) node.textContent = text; },
    finish(text, kind = 'ok', open = null) {
      if (done) return; done = true;
      const result = toastNode(text, kind, open);
      result.classList.add('import-result');
      node.replaceWith(result);
      expireToast(result, kind === 'error' ? 9000 : 5000);
    },
  };
}

export async function guard(fn, okMsg) {
  try { const v = await fn(); if (okMsg) toast(okMsg, 'ok'); return v; }
  catch (e) { if (e.name !== 'AbortError') toast(e.message, 'error', 7000); }
}

// Modal dialog: fields [{name,label,value,type,placeholder}], resolves to values or null
export function dialog(title, { fields = [], text = '', ok = 'OK', danger = false } = {}) {
  const dlg = $('#dlg'), body = $('#dlgBody');
  body.replaceChildren();
  return new Promise(resolve => {
    const inputs = {};
    const close = v => { dlg.close(); resolve(v); };
    body.append(h('h3', title));
    if (text) body.append(h('p.muted', text));
    for (const f of fields) {
      const input = f.type === 'textarea' ? h('textarea', { rows: 4, placeholder: f.placeholder || '' }) : h('input', { type: f.type || 'text', placeholder: f.placeholder || '' });
      input.value = f.value || '';
      inputs[f.name] = input;
      body.append(h('label.field', h('span', f.label), input));
    }
    const submit = () => close(Object.fromEntries(Object.entries(inputs).map(([k, v]) => [k, v.value])));
    for (const input of Object.values(inputs)) bindCommit(input, submit);
    body.append(h('div.row.end', h('button.btn', { type: 'button', on: { click: () => close(null) } }, 'キャンセル'),
      h('button.btn' + (danger ? '.danger' : '.primary'), { type: 'button', on: { click: submit } }, ok)));
    body.onkeydown = e => { if (!e.isComposing && e.keyCode !== 229 && !e.repeat && e.key === 'Enter' && e.target.tagName === 'INPUT') { e.preventDefault(); submit(); } };
    dlg.oncancel = e => { e.preventDefault(); close(null); };
    dlg.showModal();
    (Object.values(inputs)[0] || body.querySelector('.primary,.danger'))?.focus();
  });
}

export const confirmDialog = (title, text, ok = '実行') => dialog(title, { text, ok, danger: true }).then(v => v !== null);

// Editor-style commit shortcuts stay local to the active editor.
export function bindCommit(input, action, { save = true } = {}) {
  input.addEventListener('keydown', e => {
    if (e.isComposing || e.keyCode === 229 || e.repeat || e.altKey || e.shiftKey || !(e.metaKey || e.ctrlKey)) return;
    if (e.key !== 'Enter' && !(save && e.key.toLowerCase() === 's')) return;
    e.preventDefault(); e.stopPropagation(); action();
  });
  input.setAttribute('aria-keyshortcuts', 'Meta+Enter Control+Enter' + (save ? ' Meta+S Control+S' : ''));
}

export function debounce(fn, ms = 300) {
  let t, args;
  const run = () => { clearTimeout(t); t = null; return fn(...args); };
  const wrapped = (...a) => { args = a; clearTimeout(t); t = setTimeout(run, ms); };
  wrapped.flush = () => t ? run() : undefined;
  return wrapped;
}

export const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

export function authorsShort(a) {
  if (!a || !a.length) return '';
  const last = n => (n.includes(',') ? n.split(',')[0] : n.split(/\s+/).pop());
  return a.length === 1 ? last(a[0]) : a.length === 2 ? `${last(a[0])} & ${last(a[1])}` : `${last(a[0])} et al.`;
}

export const fmtDate = t => t ? new Date(t * 1000).toLocaleDateString('ja-JP', { year: 'numeric', month: '2-digit', day: '2-digit' }) : '';

// The only HTML sink in the app; CSP 'require-trusted-types-for' blocks every other innerHTML use.
const mdPolicy = window.trustedTypes ? trustedTypes.createPolicy('md', { createHTML: s => s }) : { createHTML: s => s };
export const setMarkdown = (el, src) => { el.innerHTML = mdPolicy.createHTML(markdown(src)); };

// Safe Markdown: escape first, then add a fixed set of tags. (p.N) and [S1] become jump links.
export function markdown(src) {
  const blocks = [];
  let s = esc(src).replace(/```(\w*)\n?([\s\S]*?)```/g, (_, l, code) => { blocks.push(`<pre><code>${code.replace(/\n$/, '')}</code></pre>`); return `\u0000${blocks.length - 1}\u0000`; });
  // Protect math before Markdown interprets underscores, backslashes and line breaks.
  // Fenced code and inline code are protected first; untrusted TeX cannot enable HTML/URLs.
  const math = [], codes = [], lineRefs = [];
  s = s.replace(/`([^`\n]+)`/g, (_, code) => { codes.push(`<code>${code}</code>`); return `\u0002${codes.length - 1}\u0002`; });
  const unesc = text => text.replace(/&(?:amp|lt|gt|quot|#39);/g, x => ({'&amp;':'&','&lt;':'<','&gt;':'>','&quot;':'"','&#39;':"'"}[x]));
  const saveMath = (src, display) => {
    let rendered;
    try { rendered = window.katex.renderToString(unesc(src), { output: 'mathml', displayMode: display, throwOnError: false, trust: false, maxExpand: 200, maxSize: 50 }); }
    catch { rendered = `<code>${src}</code>`; }
    math.push(rendered); return `\u0001${math.length - 1}\u0001`;
  };
  s = s.replace(/\$\$([\s\S]+?)\$\$|\\\[([\s\S]+?)\\\]/g, (_, a, b) => saveMath(a ?? b, true));
  s = s.replace(/\\\(([^\n]+?)\\\)|(?<!\\)\$(?!\s)([^$\n]+?)(?<!\s)\$/g, (_, a, b) => saveMath(a ?? b, false));
  const inline = t => t
    .replace(/`([^`\n]+)`/g, '<code>$1</code>')
    .replace(/\*\*([^*\n]+)\*\*/g, '<b>$1</b>')
    .replace(/(^|[^*])\*([^*\n]+)\*/g, '$1<i>$2</i>')
    // Model output may be steered by text inside PDFs: always show the real destination, never hidden link text.
    .replace(/\[([^\]\n]+)\]\((https?:\/\/[^\s)]+)\)/g, '$1 (<a href="$2" target="_blank" rel="noopener noreferrer">$2</a>)')
    .replace(/\[p\.(\d+):L(\d+)(?:[-–]L?(\d+))?\]/gi, (m, p, a, b) => { lineRefs.push(`<a class="line-ref" data-page="${+p - 1}" data-line="${+a}" data-end="${+(b || a)}">${m}</a>`); return `\u0003${lineRefs.length - 1}\u0003`; })
    .replace(/\(p\.\s?(\d+)(?:[-–]\d+)?\)|\bp\.\s?(\d+)\b/g, (m, a, b) => `<a class="pref" data-page="${(a || b) - 1}">${m}</a>`)
    .replace(/\[S(\d+)\]/g, '<a class="sref" data-s="$1">[S$1]</a>');
  const out = []; let list = null;
  const lines = s.split('\n');
  const cells = line => line.trim().replace(/^\|/, '').replace(/\|$/, '').split(/(?<!\\)\|/).map(x => x.trim().replace(/\\\|/g, '|'));
  const nextNonempty = start => { while (start < lines.length && !lines[start].trim()) start++; return start; };
  for (let index = 0; index < lines.length; index++) {
    const line = lines[index];
    const separator = nextNonempty(index + 1);
    const header = cells(line), rules = cells(lines[separator] || '');
    if (line.includes('|') && header.length > 1 && rules.length === header.length && rules.every(x => /^:?-{3,}:?$/.test(x))) {
      if (list) { out.push(`</${list.tag}>`); list = null; }
      const align = rules.map(x => x.startsWith(':') && x.endsWith(':') ? 'center' : x.endsWith(':') ? 'right' : 'left');
      const row = (values, tag) => '<tr>' + header.map((_, i) => `<${tag} class="align-${align[i]}">${inline(values[i] || '')}</${tag}>`).join('') + '</tr>';
      out.push('<div class="md-table"><table><thead>' + row(header, 'th') + '</thead><tbody>');
      index = separator;
      while (true) {
        const next = nextNonempty(index + 1);
        if (next >= lines.length || !lines[next].includes('|') || cells(lines[next]).length < 2) break;
        out.push(row(cells(lines[next]), 'td')); index = next;
      }
      out.push('</tbody></table></div>'); continue;
    }
    const m = line.match(/^\s*([-*]|\d+\.)\s+(.*)$/);
    if (m) {
      const tag = /\d/.test(m[1]) ? 'ol' : 'ul';
      if (!list || list.tag !== tag) { if (list) out.push(`</${list.tag}>`); list = { tag }; out.push(`<${tag}>`); }
      out.push(`<li>${inline(m[2])}</li>`); continue;
    }
    if (list) { out.push(`</${list.tag}>`); list = null; }
    const hd = line.match(/^(#{1,4})\s+(.*)$/);
    if (hd) out.push(`<h${hd[1].length + 2}>${inline(hd[2])}</h${hd[1].length + 2}>`);
    else if (/^\u0000\d+\u0000$/.test(line.trim())) out.push(line.trim());
    else if (line.trim()) out.push(`<p>${inline(line)}</p>`);
  }
  if (list) out.push(`</${list.tag}>`);
  return out.join('').replace(/\u0003(\d+)\u0003/g, (_, i) => lineRefs[i]).replace(/\u0001(\d+)\u0001/g, (_, i) => math[i]).replace(/\u0002(\d+)\u0002/g, (_, i) => codes[i]).replace(/\u0000(\d+)\u0000/g, (_, i) => blocks[i]);
}
