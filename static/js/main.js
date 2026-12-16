import { $, $$, manualArticle, h, uiIcon, api, bus, prefs, toast, progressToast, guard, withLoading, dialog, confirmDialog, debounce, bindCommit, download, b64ToBytes, authorsShort, fmtDate, TOKEN, setMarkdown, spinner } from './util.js';
import { Reader } from './reader.js';
import { CitationGraph } from './graph.js';
import { PeopleDirectory, institution, matchLabel } from './people.js';
import { venues } from './venues.js';
import { AIPanel } from './ai.js';
import { vocab, reloadVocab, wordSaveCard, lookupCard, vocabCard, renderWordsPane, renderVocabView } from './vocab.js';

const state = {
  ai: null, colors: [], view: 'all', collection: null, tag: null, author: null, query: '',
  items: [], selected: new Set(), current: null, sort: prefs.get('sort', ['added', -1]),
  tabs: [], active: 'library', reader: null, collections: [], selection: null,
};
const TYPES = { article: '論文誌', conference: '会議論文', preprint: 'プレプリント', book: '書籍', thesis: '学位論文', report: '報告書' };
let ai, drawVocab, graph, paperGraph, people;
const publicationDetails = new Map();
// 「なめらかな動き」 defaults to on unless the OS asks for reduced motion.
const smoothDefault = () => !matchMedia('(prefers-reduced-motion: reduce)').matches;
// NEW は「この日以降に追加して、まだリーダーで開いていない」もの。開いた時刻（opened）が既読の印
const NEW_SINCE = Date.parse('2026-10-29T00:00:00+09:00') / 1000;
const isNew = it => !it.opened && it.added >= NEW_SINCE;

function updateAIStatus(provider) {
  const enabled = provider === 'local' ? state.ai?.enabled : state.ai?.[`${provider}_enabled`];
  const name = provider === 'codex' ? 'Codex' : provider === 'claude' ? 'Claude Code' : provider === 'cursor' ? 'Cursor Agent' : (state.ai?.model || 'ローカル');
  $('#aiStatus').textContent = `AI ${name}${enabled ? '' : '（利用不可）'}`;
  $('#aiStatus').classList.toggle('on', !!enabled);
}
bus.on('ai-provider-change', updateAIStatus);

function applyTheme(value) {
  if (value === 'light' || value === 'dark') document.documentElement.dataset.theme = value;
  else delete document.documentElement.dataset.theme;
}
applyTheme(prefs.get('theme', 'system'));

// ---------------------------------------------------------------- boot
async function boot() {
  if (!TOKEN) { document.body.replaceChildren(h('div.empty', h('b', '起動時に表示される #付きURLから開いてください。'))); return; }
  const s = await withLoading('Folioを起動中…', () => api('state'));
  Object.assign(state, { ai: s.ai, colors: s.colors });
  $('#dataDir').textContent = s.data;
  updateAIStatus(prefs.get('ai-provider', 'local'));
  ai = new AIPanel($('.pane[data-p=ai]'), state);
  drawVocab = renderVocabView($('#vocabView'), state);
  graph = new CitationGraph($('#graphView'));
  paperGraph = new CitationGraph($('.pane[data-p=paper-graph]'));
  people = new PeopleDirectory($('#peopleView'));
  $('#panel').style.width = prefs.get('panel', 400) + 'px';
  $('#side').style.width = prefs.get('side-width', 300) + 'px';
  document.body.classList.toggle('noside', prefs.get('noside', false));
  document.body.classList.toggle('nopanel', prefs.get('nopanel', false));
  document.body.classList.toggle('split', prefs.get('split', false));
  document.body.classList.toggle('invert', prefs.get('invert', false));
  document.body.classList.toggle('smooth', prefs.get('smooth', smoothDefault()));
  await Promise.all([refreshSide(), reloadVocab()]);
  await loadItems();
  updateCounts(s.counts);
  bindChrome();
  history.scrollRestoration = 'manual';
  history.replaceState(navState(), '');
  if (state.active === 'library') { showTab('library', false); syncSplit(); }
}

// ---------------------------------------------------------------- history (browser / mouse back button)
// Each screen change (view, collection, reader tab, citation-map focus) is a history entry, so the back and forward
// buttons move between them. Only history.state changes; the URL (and its #token) stays as it is.
let restoring = false;
function navState() {
  return { tab: state.active, view: state.view, collection: state.collection, tag: state.tag, author: state.author, authorName: state.authorName || '',
    graph: state.view === 'graph' ? { selected: graph.selected, local: graph.local } : null };
}
function nav(push = true) {
  if (restoring || !history.state) return;  // not before boot has recorded the first entry
  const s = navState();
  const { readerPosition, ...previous } = history.state;
  if (JSON.stringify(s) === JSON.stringify(previous)) return;
  push ? history.pushState(s, '') : history.replaceState(s, '');
}
function rememberReaderPosition(reader = state.reader) {
  if (reader && !restoring && history.state?.tab === reader.id) {
    history.replaceState({ ...history.state, readerPosition: reader.position() }, '');
  }
}
bus.on('reader-jump', (reader, dest) => {
  if (reader !== state.reader || restoring) return;
  rememberReaderPosition(reader);
  const before = reader.position();
  reader.goTo(dest.page, dest.top);
  const after = reader.position();
  if (before.left !== after.left || before.top !== after.top) {
    history.pushState({ ...navState(), readerPosition: after }, '');
  }
});
bus.on('graph-nav', push => nav(push));
bus.on('graph-select', id => {
  if (!document.body.classList.contains('split-on')) return;
  state.selected = new Set([id]); drawTable(); setCurrent(id);
  $(`#items tbody tr[data-id="${id}"]`)?.scrollIntoView({ block: 'nearest' });
});
bus.on('author-filter', a => selectView('all', { author: a.norm, authorName: a.name }));
window.addEventListener('popstate', async e => {
  const s = e.state; if (!s) return;
  restoring = true;
  try {
    hideCard();
    state.reader?.hideReferencePreview();
    if (['view', 'collection', 'tag', 'author'].some(k => s[k] !== state[k])) selectView(s.view, s);
    if (s.tab === 'library' || state.tabs.some(t => t.id === s.tab)) showTab(s.tab);
    else if (!await openItem(s.tab)) showTab('library');  // a closed reader tab is reopened
    if (s.readerPosition && state.reader?.id === s.tab) state.reader.restorePosition(s.readerPosition);
    if (s.graph) await graph.restore(s.graph);
  } finally { restoring = false; }
});

function updateCounts(c) {
  if (!c) return api('state').then(s => updateCounts(s.counts));
  $('#countAll').textContent = c.items || ''; $('#countTrash').textContent = c.trash || '';
  $('#countVocab').textContent = c.due ? `${c.due}/${c.vocab}` : (c.vocab || '');
}

// ---------------------------------------------------------------- sidebar
// 「親 / 子 / 孫」のフルパス。parent_id が循環していても止まる
function collectionPath(c, byId) {
  const parts = [c.name], seen = new Set([c.id]); let p = byId.get(c.parent_id);
  while (p && !seen.has(p.id) && p.id !== state.fieldRoot) { parts.unshift(p.name); seen.add(p.id); p = byId.get(p.parent_id); }
  return parts.join(' / ');
}

async function refreshSide() {
  api('wanted').then(rows => { $('#countWanted').textContent = rows.filter(r => !r.item_id).length || ''; }).catch(() => {});
  const [cols, tags] = await Promise.all([api('collections'), api('tags')]);
  state.collections = cols;
  // 最上位が「分野から探す」1つだけなら、その子を直接並べる（見出しの「分野」がその代わり）
  const roots = cols.filter(c => c.parent_id == null);
  state.fieldRoot = roots.length === 1 ? roots[0].id : null;
  // 既定は全階層を閉じる。選択中の棚までの祖先だけは開く
  const byId = new Map(cols.map(c => [c.id, c])), openPath = new Set();
  for (let c = byId.get(byId.get(state.collection)?.parent_id); c && !openPath.has(c.id); c = byId.get(c.parent_id)) openPath.add(c.id);
  const tree = (parent, depth = 0) => cols.filter(c => (c.parent_id ?? null) === parent).sort((a, b) => (a.name === 'その他') - (b.name === 'その他')).map(c => {
    const li = h('li', { dataset: { c: c.id }, class: [state.collection === c.id && 'active', depth === 0 && 'root'].filter(Boolean).join(' ') || null,
      title: collectionPath(c, byId) }, h('span.name', c.name), h('span.count', c.count || ''));
    li.addEventListener('click', e => { e.stopPropagation(); selectView('all', { collection: state.collection === c.id ? null : c.id, tag: state.tag }); });
    li.addEventListener('contextmenu', e => { e.preventDefault(); collectionMenu(c); });
    const kids = tree(c.id, depth + 1);
    if (!kids.length) { li.prepend(h('span.collection-toggle')); return li; }  // 開閉ボタンぶんの空きで兄弟と字下げをそろえる
    const collapsed = prefs.get('collapsed-collections', {});
    const sub = h('ul.nav.sub', { hidden: !openPath.has(c.id) && (collapsed[c.id] ?? true) }, kids);
    let expanded = !sub.hidden, animation;
    const toggle = h('button.collection-toggle' + (expanded ? '.expanded' : ''), { type: 'button', 'aria-label': c.name + ' の子分野を開閉', title: '子分野を開閉', 'aria-expanded': String(expanded), on: { click: e => {
      e.stopPropagation();
      const from = sub.hidden ? 0 : sub.getBoundingClientRect().height;
      animation?.cancel();
      expanded = !expanded;
      sub.hidden = false;
      const to = expanded ? sub.scrollHeight : 0;
      const saved = prefs.get('collapsed-collections', {}); saved[c.id] = !expanded; prefs.set('collapsed-collections', saved);
      toggle.classList.toggle('expanded', expanded); toggle.setAttribute('aria-expanded', String(expanded));
      if (!document.body.classList.contains('smooth') || matchMedia('(prefers-reduced-motion: reduce)').matches) {
        sub.hidden = !expanded;
        return;
      }
      animation = sub.animate([{ height: `${from}px`, overflow: 'hidden' }, { height: `${to}px`, overflow: 'hidden' }], { duration: 200, easing: 'ease-in-out' });
      animation.onfinish = () => { sub.hidden = !expanded; animation = null; };
    } } });
    li.prepend(toggle);
    return [li, sub];
  });
  $('#collections').replaceChildren(...tree(state.fieldRoot).flat());
  $('#tagCloud').replaceChildren(...tags.map(t => h('span.chip' + (state.tag === t.tag ? '.on' : ''), { on: { click: () => selectView('all', { collection: state.collection, tag: state.tag === t.tag ? null : t.tag }) } }, t.tag, h('small', t.count))));
  await drawAuthors();
}

async function drawAuthors() {
  const f = $('#authorFilter').value.toLowerCase();
  const list = (state.authorList ||= await api('authors')).filter(a => !f || a.name.toLowerCase().includes(f)).slice(0, f ? 100 : 25);
  $('#authors').replaceChildren(...list.map(a => h('li' + (state.author === a.norm ? '.active' : ''), { on: { click: () => selectView('all', { author: a.norm, authorName: a.name }) } }, h('span.name', a.name), h('span.count', a.count))));
}

async function collectionMenu(c) {
  const v = await dialog(`コレクション「${c.name}」`, { fields: [{ name: 'name', label: '名前（空にすると削除）', value: c.name }], ok: '保存' });
  if (v === null) return;
  if (!v.name.trim()) {
    if (await confirmDialog('コレクションを削除', '中のアイテムは削除されません（サブコレクションも削除）。', '削除'))
      await guard(() => api(`collections/${c.id}/delete`, {}));
    if (state.collection === c.id) state.collection = null;
  } else await guard(() => api(`collections/${c.id}`, { name: v.name }));
  refreshSide(); loadItems();
}

function selectView(view, { collection = null, tag = null, author = null, authorName = '', wordId = null, term = '' } = {}) {
  Object.assign(state, { view, collection, tag, author, authorName, query: '' });
  $('#q').value = '';
  $$('#views li').forEach(li => li.classList.toggle('active', li.dataset.view === view && !collection && !tag && !author));
  showTab('library');
  if (view === 'graph') { graph.load(); }
  else if (view === 'venues') { renderVenues(); }
  else if (view === 'people') { people.load(); }
  else if (view === 'wanted') { renderWanted(); }
  else if (view === 'vocab') { $('#libraryView').hidden = true; $('#vocabView').hidden = false; drawVocab(wordId, term); }
  else { $('#vocabView').hidden = true; loadItems(); syncSplit(); }
  refreshSide(); nav();
}

// 一覧と引用マップを横に並べる。マップは一覧の分野に合わせて絞り込む
async function syncSplit() {
  if (!document.body.classList.contains('split-on')) return;
  await graph.load(); graph.filter(state.collection);
  if (state.current) graph.highlight(state.current.id);
}

// 取得待ち: imozuru が ~/research/<話題>/wanted.jsonl に積んだ、自動では取れない論文（IEEE・ACM など）。
// 出版社のページは利用者のブラウザで開き、保存した PDF を行に落とす。行の DOI・URL を書誌に使う
async function renderWanted() {
  const host = $('#wantedView');
  const rows = await guard(() => api('wanted'));
  if (!rows || state.view !== 'wanted') return;
  const pending = rows.filter(r => !r.item_id), done = rows.filter(r => r.item_id);
  $('#countWanted').textContent = pending.length || '';
  const summaryMode = () => !!state.ai?.enabled && prefs.get('wanted-summary', false);
  const take = (r, files) => {
    const f = [...files].find(f => f.type === 'application/pdf' || /\.pdf$/i.test(f.name));
    if (!f) return toast('PDFファイルを選んでください', 'error');
    const summary = summaryMode();
    const run = async () => {
      const q = new URLSearchParams({ name: f.name, lookup: prefs.get('lookup', true) ? '1' : '0', url: r.url });
      if (r.doi) q.set('doi', r.doi);
      if (summary) { q.set('summary', '1'); q.set('consent', '1'); }
      const progress = progressToast(`${summary ? '要約中' : '取り込み中'}: ${r.title || f.name}`);
      const res = await guard(() => api('import?' + q, f));
      if (!res) { progress.finish('取り込みに失敗しました', 'error'); return; }
      progress.finish(res.created ? '追加しました' + (res.message ? '：' + res.message : '') : '既にライブラリにあります', res.created ? 'ok' : 'info', () => openSavedItem(res.id));
      state.authorList = null; updateCounts(); renderWanted();
    };
    if (summary) withConsent(run); else run();
  };
  const row = r => {
    const file = h('input', { type: 'file', accept: 'application/pdf', hidden: true, on: { change: e => { take(r, e.target.files); e.target.value = ''; } } });
    const el = h('li.wanted-row',
      h('div.wanted-main', h('strong', r.title || r.doi || r.url), h('div.muted.small', [r.doi, r.why].filter(Boolean).join(' · '))),
      h('div.wanted-actions', r.item_id
        ? h('button.btn.small', { on: { click: () => openItem(r.item_id) } }, '開く')
        : [h('a.btn.small', { href: r.url, target: '_blank', rel: 'noopener noreferrer' }, '出版社のページ'),
           h('button.btn.small', { on: { click: () => file.click() } }, 'PDFを選ぶ'), file]));
    if (!r.item_id) {
      el.addEventListener('dragover', e => { if (![...e.dataTransfer.types].includes('Files')) return; e.preventDefault(); e.stopPropagation(); el.classList.add('on'); });
      el.addEventListener('dragleave', e => { if (!el.contains(e.relatedTarget)) el.classList.remove('on'); });
      el.addEventListener('drop', e => { e.preventDefault(); e.stopPropagation(); el.classList.remove('on'); take(r, [...e.dataTransfer.files]); });
    }
    return el;
  };
  const topics = [...new Set(pending.map(r => r.topic))];
  const copy = () => navigator.clipboard.writeText(pending.map(r => r.url).join('\n')).then(() => toast(`${pending.length}件のURLをコピーしました`, 'ok'), () => toast('コピーできませんでした', 'error'));
  host.replaceChildren(
    h('div.toolbar', h('h2', '取得待ち'), pending.length ? h('button.btn.small', { on: { click: copy } }, 'URLをすべてコピー') : null),
    h('div.wanted-body', h('p', 'imozuru の調べもので見つかった、自動では取れない論文（IEEE・ACM など）です。「出版社のページ」をブラウザで開いて PDF を保存し、その行に落とすか「PDFを選ぶ」で取り込みます。書誌はこの行の DOI から取るので、PDF に DOI が無くてもそろいます。'),
    state.ai?.enabled ? h('label.check', h('input', { type: 'checkbox', checked: summaryMode(), on: { change: e => prefs.set('wanted-summary', e.target.checked) } }), '要約だけ残す（PDFは保存しない）') : null,
    pending.length ? null : h('p.muted', '取得待ちはありません。'),
    ...topics.flatMap(t => [h('h3', t), h('ul.wanted-list', pending.filter(r => r.topic === t).map(row))]),
    done.length ? h('details', h('summary', `取り込み済み ${done.length}件`), h('ul.wanted-list', done.map(row))) : null));
}

async function renderVenues() {
  const host = $('#venuesView');
  const input = h('input', { type: 'search', placeholder: '学会名・略称・研究テーマで検索', 'aria-label': '学会を検索' });
  const cards = h('div.venue-cards');
  const results = h('div.venue-library-results');
  const source = (url, label = '出典') => h('a', { href: url, target: '_blank', rel: 'noopener noreferrer' }, label);
  const paragraph = (label, value, url) => h('p', h('strong', label + ' '), value, ' ', source(url));
  const showPapers = term => { selectView('all'); state.query = term; $('#q').value = term; loadItems(); };
  const externalSearch = term => source('https://www.google.com/search?q=' + encodeURIComponent(term + ' conference call for papers best paper'), 'Webで学会を探す');
  host.replaceChildren(h('div.toolbar', h('h2', '学会を探す')), h('p', '会議の研究分野、開催履歴、投稿締切、受賞論文を調べます。'), input,
    h('p.muted.small', '掲載情報は2026年10月29日時点の調査記録です。自動更新ではありません。締切・時刻・対象トラックは変更されるため、投稿前に必ず出典を確認してください。'),
    cards, h('h3', 'ライブラリにある掲載先'), h('p.muted.small', '書誌に登録された名前をそのまま表示しています。会議と論文誌が混在します。'), results);
  const items = await api('items?view=all&limit=2000');
  function draw() {
    const term = input.value.trim(), q = term.toLowerCase();
    const matches = venues.filter(v => [v.id, v.name, v.description, ...v.aliases, ...v.topics].join(' ').toLowerCase().includes(q));
    cards.replaceChildren(...matches.map(v => {
      const editions = v.editions.map(([year, place, dates, url]) => h('li', h('b', year), ` ${place}${dates ? ' · ' + dates : ''} `, source(url)));
      const deadlines = v.deadlines.map(([name, value, url]) => h('li', h('b', name + '：'), value, ' ', source(url, '公式情報')));
      const awards = v.awards.length ? v.awards.map(([name, title, url]) => h('li', h('b', name + '：'), title, ' ', source(url, '受賞情報'))) : [h('li.muted', '受賞論文は未登録です。')];
      return h('article.venue-card', { dataset: { venue: v.id } },
        h('div.venue-card-heading', h('div', h('h3', v.id), h('p.muted', v.name)), h('button.btn', { on: { click: () => showPapers(v.id) } }, '所蔵論文を検索')),
        h('p', v.description), paragraph('主なテーマ：', v.topics.join(' / '), v.topicSource),
        h('div.venue-columns', h('section', h('h4', '📍 開催地・会期'), h('ul', editions)),
          h('section', h('h4', '📅 投稿締切'), h('ul', deadlines)),
          h('section', h('h4', '🏆 受賞・注目論文'), h('ul', awards))),
        h('p.muted.small', source('https://portal.core.edu.au/conf-ranks/?search=' + encodeURIComponent(v.id), 'ICOREの評価を確認'), ' · 評価の対象・年・分野を公式サイトで確認'));
    }), ...(!matches.length ? [h('p.muted', '詳細情報はまだ登録されていません。 ', term ? externalSearch(term) : null)] : []));
    const groups = new Map();
    for (const item of items) { const v = (item.venue || '').trim(); if (v && v.toLowerCase().includes(q)) groups.set(v, (groups.get(v) || 0) + 1); }
    const entries = [...groups].sort((a, b) => b[1] - a[1]);
    results.replaceChildren(h('p.muted', `掲載先 ${entries.length}件`), ...entries.slice(0, 150).map(([name, count]) => h('p', h('button.graph-link', { on: { click: () => showPapers(name) } }, name), ` · ${count}件 `, source('https://portal.core.edu.au/conf-ranks/?search=' + encodeURIComponent(name), 'ICOREで確認'))));
  }
  input.addEventListener('input', draw); draw();
}

// ---------------------------------------------------------------- library table
let itemListRequest;
async function loadItems() {
  const p = new URLSearchParams({ view: state.view });
  if (state.collection) p.set('collection', state.collection);
  if (state.tag) p.set('tag', state.tag);
  if (state.author) p.set('author', state.author);
  if (state.query) p.set('q', state.query);
  const request = withLoading(state.query ? 'ライブラリを検索中…' : 'ライブラリを読み込み中…', () => api('items?' + p));
  itemListRequest = request;
  const items = await guard(() => request);
  if (!items || request !== itemListRequest) return;
  state.items = items;
  const visibleIds = new Set(state.items.map(item => item.id));
  state.selected = new Set([...state.selected].filter(id => visibleIds.has(id)));
  const title = state.collection || state.tag ? [state.collection ? (state.collections.find(c => c.id === state.collection)?.name || '') : '', state.tag ? '# ' + state.tag : ''].filter(Boolean).join(' · ') :
    state.author ? '著者: ' + state.authorName : { all: 'すべて', recent: '最近開いた', unfiled: '未分類', trash: 'ゴミ箱' }[state.view];
  $('#viewTitle').textContent = title;
  $('#viewCount').textContent = `${state.items.length}件`;
  drawTable();
  drawFulltext(request);
}

const COLUMN_LABELS = { title: 'タイトル', authors: '著者', year: '年', venue: '掲載', cited_by: '被引用数', added: '追加日', file: 'PDF' };
const COLUMN_KEYS = Object.keys(COLUMN_LABELS);
function columnOrder() {
  const saved = prefs.get('item-column-order', []);
  const valid = Array.isArray(saved) ? [...new Set(saved.filter(k => COLUMN_KEYS.includes(k)))] : [];
  return [...valid, ...COLUMN_KEYS.filter(k => !valid.includes(k))];
}
function applyColumns() {
  const hidden = prefs.get('item-hidden-columns', []) || [];
  const hiddenSet = new Set(Array.isArray(hidden) ? hidden.filter(k => k !== 'title') : []);
  for (const row of $$('#items tr')) {
    const cells = new Map([...row.children].map(cell => [cell.dataset.column || cell.dataset.sort, cell]));
    for (const key of columnOrder()) { const cell = cells.get(key); if (cell) { cell.hidden = hiddenSet.has(key); row.append(cell); } }
  }
}

function drawTable() {
  const [key, dir] = state.sort;
  const val = it => key === 'authors' ? (it.authors[0] || '').split(/\s+/).pop().toLowerCase() : key === 'added' ? it.added : key === 'cited_by' ? (it.cited_by ?? -1) : String(it[key] || '').toLowerCase();
  const rows = [...state.items].sort((a, b) => (val(a) > val(b) ? 1 : val(a) < val(b) ? -1 : 0) * dir);
  if (state.view === 'recent') rows.sort((a, b) => (b.opened || 0) - (a.opened || 0));
  $$('#items th').forEach(th => th.dataset.dir = th.dataset.sort === key ? (dir > 0 ? '▲' : '▼') : '');
  $('#items tbody').replaceChildren(...rows.map((it, i) => {
    const tr = h('tr', { dataset: { id: it.id }, class: state.selected.has(it.id) ? 'sel' : null },
      h('td.title', h('span.finished-badge', { hidden: !it.finished }, '✓ 読了'),
        isNew(it) ? h('span.new-badge', { hidden: !!it.finished }, 'NEW') : null,
        it.title || '(無題)', it.tags.length ? h('span.tags', it.tags.slice(0, 3).map(t => h('span.chip.tiny', t))) : null),
      h('td', { title: it.authors.join(', ') }, authorsShort(it.authors)), h('td', it.year), h('td.venue', { title: it.venue || '掲載先は未登録' }, it.venue || '—'),
      h('td.muted', { title: it.cited_at ? `${it.extra?.cited_by_src || ''} ${fmtDate(it.cited_at)}` : '' }, it.cited_by ?? '—'),
      h('td.muted', fmtDate(it.added)), h('td', it.has_file ? h('span.pdf-status', { title: 'PDFあり', 'aria-label': 'PDFあり' }, uiIcon('file')) : h('span.pdf-status.missing', { title: 'PDFなし', 'aria-label': 'PDFなし' }, '—')));
    [...tr.children].forEach((cell, index) => cell.dataset.column = COLUMN_KEYS[index]);
    tr.addEventListener('click', e => selectRow(it, e, rows));
    tr.addEventListener('dblclick', () => openItem(it.id));
    tr.addEventListener('contextmenu', e => { e.preventDefault(); showItemMenu(e, it); });
    return tr;
  }));
  applyColumns(); updateBulkSelection();
  $('#dropHint').hidden = state.items.length > 0 || state.view !== 'all' || !!(state.collection || state.tag || state.author || state.query);
}

function updateBulkSelection() {
  const count = state.selected.size;
  $('#selectionCount').textContent = `${count}件選択`;
  $('#clearSelection').disabled = count === 0;
  $('#bulkTrash').disabled = count === 0;
  $('#bulkTrash').textContent = state.view === 'trash' ? '選択した論文を復元' : '選択した論文をゴミ箱へ';
  $('#selectAllItems').disabled = state.items.length === 0;
}

let itemMenu;
function closeItemMenu() { itemMenu?.remove(); itemMenu = null; }
function showItemMenu(event, item) {
  closeItemMenu();
  if (!state.selected.has(item.id)) {
    state.selected = new Set([item.id]); state.lastClicked = item.id;
    $$('#items tbody tr').forEach(tr => tr.classList.toggle('sel', +tr.dataset.id === item.id));
    setCurrent(item.id); updateBulkSelection();
  }
  const ids = [...state.selected], multi = ids.length > 1, deleted = state.view === 'trash';
  const action = (label, fn, danger = false) => h('button.item-menu-action' + (danger ? '.danger' : ''), {
    type: 'button', role: 'menuitem', on: { click: () => { closeItemMenu(); fn(); } }
  }, label);
  itemMenu = h('div.item-context-menu', { role: 'menu', 'aria-label': '論文の操作' },
    !multi && !deleted ? action(item.has_file ? 'PDFを開く' : '情報を開く', () => openItem(item.id)) : null,
    !multi ? action('タイトルをコピー', () => guard(async () => { await navigator.clipboard.writeText(item.title || ''); }, 'タイトルをコピーしました')) : null,
    !deleted ? action(multi ? `${ids.length}件のBibTeXを書き出す` : 'BibTeXを書き出す', () => guard(async () => download(await api('bibtex?ids=' + ids.join(',')), 'library.bib', 'text/plain'))) : null,
    action(deleted ? (multi ? `${ids.length}件を復元` : 'ゴミ箱から復元') : (multi ? `${ids.length}件をゴミ箱へ移動` : 'ゴミ箱へ移動'), () => trash(ids, !deleted), !deleted));
  document.body.append(itemMenu);
  const box = itemMenu.getBoundingClientRect();
  itemMenu.style.left = Math.max(4, Math.min(event.clientX, window.innerWidth - box.width - 4)) + 'px';
  itemMenu.style.top = Math.max(4, Math.min(event.clientY, window.innerHeight - box.height - 4)) + 'px';
  itemMenu.querySelector('button')?.focus({ preventScroll: true });
}
document.addEventListener('pointerdown', e => { if (itemMenu && !itemMenu.contains(e.target)) closeItemMenu(); });
document.addEventListener('keydown', e => { if (e.key === 'Escape' && itemMenu) { closeItemMenu(); e.preventDefault(); } });
window.addEventListener('blur', closeItemMenu);

function selectRow(it, e, rows) {
  if (e.metaKey || e.ctrlKey) state.selected.has(it.id) ? state.selected.delete(it.id) : state.selected.add(it.id);
  else if (e.shiftKey && state.lastClicked != null) {
    const a = rows.findIndex(r => r.id === state.lastClicked), b = rows.findIndex(r => r.id === it.id);
    rows.slice(Math.min(a, b), Math.max(a, b) + 1).forEach(r => state.selected.add(r.id));
  } else state.selected = new Set([it.id]);
  state.lastClicked = it.id; updateBulkSelection();
  $$('#items tbody tr').forEach(tr => tr.classList.toggle('sel', state.selected.has(+tr.dataset.id)));
  setCurrent(it.id);
  if (document.body.classList.contains('split-on')) graph.highlight(it.id);
}

async function drawFulltext(listRequest) {
  const box = $('#fulltext');
  if (!state.query || state.query.length < 2 || state.view === 'trash') { box.hidden = true; return; }
  const query = state.query;
  const hits = await withLoading('全文を検索中…', () => api('search?q=' + encodeURIComponent(query))).catch(() => []);
  if (itemListRequest !== listRequest || state.query !== query || state.view === 'trash') return;
  const titles = new Map(); for (const it of state.items) titles.set(it.id, it.title);
  box.hidden = !hits.length;
  $('ul', box).replaceChildren(...hits.map(r => h('li', { on: { click: () => openItem(r.item_id, r.page, state.query) } },
    h('b', (titles.get(r.item_id) || `#${r.item_id}`).slice(0, 80)), h('span.muted', ` p.${r.page + 1} `),
    h('span.snip', ...r.snip.split(/⟦|⟧/).map((s, i) => i % 2 ? h('mark', s) : s)))));
  // items that only match in full text
  const missing = [...new Set(hits.map(r => r.item_id))].filter(id => !titles.has(id));
  if (missing.length) for (const li of $$('li', box)) { const b = $('b', li); if (b.textContent.startsWith('#')) api('items/' + b.textContent.slice(1)).then(it => b.textContent = it.title).catch(() => {}); }
}

// ---------------------------------------------------------------- current item + panel
async function setCurrent(id, item) {
  if (id == null) { state.current = null; drawPanel(); return; }
  state.current = item || await api('items/' + id);
  drawPanel();
}

function drawPanel() {
  const it = state.current;
  drawInfo(it);
  drawRelated(it);
  drawRefs(it);
  drawAnnots(it);
  drawNotes(it);
  renderWordsPane($('.pane[data-p=words]'), state, it);
  drawTools(it);
  ai.setItem(it);
  if (prefs.get('pane', 'info') === 'paper-graph') showPaperGraph(it);
}

async function showPaperGraph(item) {
  if (!item) return;
  paperGraph.search.value = '';
  paperGraph.collection.value = '';
  await paperGraph.restore({ selected: item.id, local: true });
  if (state.current?.id !== item.id && state.current) return showPaperGraph(state.current);
}

function bindWebSearch() {
  const pane = $('.pane[data-p=web]'), form = $('#webSearch'), input = $('#webQuery');
  const status = $('#webStatus'), results = $('#webResults');
  let pending;
  function clear() {
    pending?.abort();
    pending = null;
    status.replaceChildren();
    results.replaceChildren();
    pane.scrollTop = 0;
  }
  input.oninput = clear;
  form.onsubmit = async event => {
    event.preventDefault();
    clear();
    const query = input.value.trim().replace(/\s+/g, ' ');
    if (!query || query.length > 240) {
      status.textContent = '検索語は1〜240文字で入力してください。';
      input.focus();
      return;
    }
    const request = pending = new AbortController();
    status.replaceChildren(spinner(), '検索中…');
    const external = h('a', { href: 'https://duckduckgo.com/?q=' + encodeURIComponent(query), target: '_blank', rel: 'noopener noreferrer' }, 'DuckDuckGoで開く ↗');
    try {
      const rows = await api('web-search', { query }, { signal: request.signal });
      if (request !== pending) return;
      for (const row of rows) {
        let url;
        try { url = new URL(row.url); } catch { continue; }
        if (!['https:', 'http:'].includes(url.protocol) || url.username || url.password) continue;
        results.append(h('li', h('div.muted.small', url.host),
          h('a', { href: url.href, target: '_blank', rel: 'noopener noreferrer' }, row.title || url.href, ' ↗'),
          row.snippet && h('p', row.snippet)));
      }
      const count = results.childElementCount;
      status.replaceChildren(count ? count + '件を表示' : '該当する結果がありません。', external);
    } catch (error) {
      if (request === pending) status.replaceChildren(error.message, external);
    } finally {
      if (request === pending) pending = null;
    }
  };
  $('#searchWeb').onclick = () => openWebSearch($('#q').value);
}

function openWebSearch(text) {
  hidePopup();
  document.body.classList.remove('nopanel');
  prefs.set('nopanel', false);
  showPane('web');
  const input = $('#webQuery');
  input.focus();
  const query = text.trim().replace(/\s+/g, ' ');
  if (!query) { input.select(); return; }
  input.value = query;
  $('#webSearch').requestSubmit();
}

const PANE_LABELS = { ai: 'AI', web: 'Web検索', 'paper-graph': '引用マップ', info: '情報', related: '関連', refs: '参考文献', annots: '注釈', notes: 'ノート', words: '単語', tools: 'ツール' };
const PANE_DEFAULT = Object.keys(PANE_LABELS);
function applyPaneSettings() {
  const tabs = $('.ptabs'), saved = prefs.get('pane-order', []) || [];
  const order = [...new Set((Array.isArray(saved) ? saved : []).filter(k => PANE_LABELS[k])), ...PANE_DEFAULT.filter(k => !saved.includes(k))];
  const hidden = new Set(prefs.get('pane-hidden', []) || []);
  for (const key of order) { const tab = tabs.querySelector(`button[data-p="${key}"]`); if (tab) { tab.hidden = hidden.has(key); tabs.append(tab); } }
  if (hidden.has(prefs.get('pane', 'info'))) showPane(order.find(k => !hidden.has(k)) || 'info');
}
function bindPaneReorder() {
  for (const tab of $$('.ptabs button')) {
    tab.draggable = true;
    tab.addEventListener('dragstart', e => { e.dataTransfer.setData('application/x-folio-pane', tab.dataset.p); e.dataTransfer.effectAllowed = 'move'; });
    tab.addEventListener('dragover', e => { if (e.dataTransfer.types.includes('application/x-folio-pane')) e.preventDefault(); });
    tab.addEventListener('drop', e => {
      const from = e.dataTransfer.getData('application/x-folio-pane'), to = tab.dataset.p;
      if (!PANE_LABELS[from] || from === to) return;
      e.preventDefault(); const order = [...$$('.ptabs button').map(x => x.dataset.p)].filter(k => k !== from);
      order.splice(order.indexOf(to), 0, from); prefs.set('pane-order', order); applyPaneSettings();
    });
  }
}
async function confirmTrash(count) {
  if (prefs.get('skip-trash-confirm', false)) return true;
  const dlg = $('#dlg'), body = $('#dlgBody'), skip = h('input', { type: 'checkbox' });
  return new Promise(resolve => {
    const finish = ok => { if (ok && skip.checked) prefs.set('skip-trash-confirm', true); dlg.close(); resolve(ok); };
    body.onkeydown = null; dlg.oncancel = e => { e.preventDefault(); finish(false); };
    body.replaceChildren(h('h3', 'ゴミ箱へ移動しますか？'), h('p', `${count}件をゴミ箱へ移動します。後から復元できます。`),
      h('label.column-choice', skip, '今後は確認しない'), h('div.row.end',
        h('button.btn', { type: 'button', on: { click: () => finish(false) } }, 'キャンセル'),
        h('button.btn.danger', { type: 'button', on: { click: () => finish(true) } }, 'ゴミ箱へ移動')));
    dlg.showModal();
  });
}

function showPane(p) {
  if (p !== 'ai') ai?.cancelVoice();
  $('#panel').style.width = prefs.get(p === 'ai' ? 'ai-panel-width' : 'panel', p === 'ai' ? 620 : 400) + 'px';
  state.reader?.layout();
  $$('.ptabs button').forEach(b => b.classList.toggle('active', b.dataset.p === p));
  $$('.pane').forEach(x => x.classList.toggle('active', x.dataset.p === p));
  prefs.set('pane', p);
  if (p === 'paper-graph') showPaperGraph(state.current);
}

const field = (label, input) => h('label.field', h('span', label), input);

// 「読み終えた」: one click records the person's own finished event (source folio-ui); opening or highlighting never does.
// Copies in the info pane and the reader toolbar repaint together. A failed press keeps its request_id and time for the retry.
const finishWidgets = new Set();
const tokyoNow = () => new Date(Date.now() + 9 * 3600e3).toISOString().replace('Z', '+09:00');  // Asia/Tokyo has no DST
function paintFinish(id, status) {
  const item = state.items.find(it => it.id === id);
  if (item) item.finished = status.finished;
  const row = $(`#items tbody tr[data-id="${id}"]`);
  if (row) {
    $('.finished-badge', row).hidden = !status.finished;
    const fresh = $('.new-badge', row);
    if (fresh) fresh.hidden = status.finished;
  }
  for (const w of finishWidgets) if (!w.el.isConnected) finishWidgets.delete(w); else if (w.id === id) { w.paint(status); w.after?.(); }
}
const refreshFinish = id => api(`reading/status?item=${id}`).then(s => paintFinish(id, s)).catch(() => {});
function finishButton(it, { after, compact } = {}) {
  for (const w of finishWidgets) if (!w.el.isConnected) finishWidgets.delete(w);
  const mark = h('button.btn.small', { type: 'button', title: '読み終えたことを記録します（本人の操作）。開く・ハイライトだけでは読了になりません。' }, '✓ 読み終えた');
  const done = h('span.pill.on'), undo = h('button.btn.tiny.ghost', { type: 'button', title: '読了を取り消す（記録は消さず、取消を履歴に追記します）', 'aria-label': '読了を取り消す' }, compact ? '取消' : '読了を取り消す');
  const el = h('span.finishbox', { hidden: true }, mark, done, undo), retry = {};
  const paint = s => {
    el.hidden = false; mark.hidden = s.finished; done.hidden = undo.hidden = !s.finished;
    if (!s.finished) return;
    const e = s.event;
    done.textContent = `読了済み（${s.local_date}）`;
    done.title = (e.precision === 'date' ? `${e.occurred_at}（日付のみ）` : new Date(e.occurred_at).toLocaleString('ja-JP', { timeZone: 'Asia/Tokyo' }) + '（日本時間）') + ` / ${e.source}`;
  };
  const press = finish => guard(async () => {
    if (el.classList.contains('busy')) return;
    if (!finish && !await confirmDialog('読了を取り消しますか？', `${done.textContent}の記録は消さず、取消を読書履歴に追記します。`, '読了を取り消す')) return;
    const key = finish ? 'finish' : 'unfinish';
    const body = retry[key] ||= { item_id: it.id, occurred_at: tokyoNow(), request_id: `folio-ui-${crypto.randomUUID()}` };
    el.classList.add('busy'); mark.disabled = undo.disabled = true;
    try {
      const s = await api('reading/' + key, body);
      delete retry[key]; paintFinish(it.id, s);
      toast(s.created ? (finish ? `読了を記録しました（${s.local_date}）` : '読了を取り消しました') : (s.finished ? `すでに読了済みです（${s.local_date}）` : '読了の記録はありません'), s.created ? 'ok' : 'info');
    } finally { el.classList.remove('busy'); mark.disabled = undo.disabled = false; }
  });
  mark.addEventListener('click', () => press(true)); undo.addEventListener('click', () => press(false));
  finishWidgets.add({ id: it.id, el, paint, after });
  api(`reading/status?item=${it.id}`).then(paint).catch(() => {});  // stays hidden if the server lacks the endpoint
  return el;
}

function drawInfo(it) {
  const root = $('.pane[data-p=info]'); root.replaceChildren();
  if (!it) { root.append(h('p.muted', 'アイテムを選択するとここに書誌情報が表示されます。')); return; }
  const history = h('details', h('summary', '読書履歴・予定'));
  const events = h('div'); history.append(events);
  root.append(h('div.finishrow', finishButton(it, { after: () => { if (history.open) guard(refreshReading); } })), history);
  const refreshReading = async () => {
    const data = await api(`reading?item=${it.id}`);
    if (state.current?.id !== it.id) return;
    events.replaceChildren(h('p.muted.small', data.notice));
    const names = { opened: '開いた', highlighted: 'ハイライト', planned: '読む予定', started: '読み始めた', finished: '読了（本人申告）', question: '疑問', cancelled: '予定取消', finish_retracted: '読了取消（本人申告）' };
    for (const e of data.events) {
      const when = e.precision === 'date' ? `${e.occurred_at}（日付のみ・${e.timezone}）` : new Date(e.occurred_at).toLocaleString('ja-JP', { timeZone: 'Asia/Tokyo' }) + '（日本時間）';
      events.append(h('p.small', `${when}：${names[e.kind] || e.kind} / ${e.source}`, e.reason ? ` — ${e.reason}` : '', e.due_date ? ` / 期限 ${e.due_date}` : '', e.original ? ` / 発言「${e.original}」` : ''));
    }
  };
  history.addEventListener('toggle', () => { if (history.open) guard(refreshReading); });
  for (const [kind, label] of [['planned', '読む予定を記録'], ['finished', '読了を記録']]) {
    events.before(h('button.btn.small', { on: { click: () => guard(async () => {
      const today = new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Tokyo' }).format(new Date());
      const v = await dialog(label, { fields: [{ name: 'date', label: '日付（日本時間・YYYY-MM-DD）', value: today }, { name: 'reason', label: '理由・メモ（任意）' }], ok: '記録' });
      if (!v) return;
      await api('reading', { item_id: it.id, kind, occurred_at: v.date, precision: 'date', timezone: 'Asia/Tokyo', source: 'folio-ui', original: label, reason: v.reason || '' });
      history.open = true; await refreshReading(); toast('記録しました', 'ok');
      if (kind === 'finished') refreshFinish(it.id);
    }) } }, label));
  }
  const save = fields => guard(async () => {
    const updated = await api('items/' + it.id, fields);
    Object.assign(it, updated);
    const row = state.items.find(x => x.id === it.id); if (row) Object.assign(row, updated);
    drawTable(); if ('tags' in fields || 'collections' in fields || 'authors' in fields) { state.authorList = null; refreshSide(); }
    for (const t of state.tabs) if (t.id === it.id) t.button.firstChild.textContent = shortTitle(it.title);
  });
  const input = (k, opts = {}) => { const el = h(opts.area ? 'textarea' : 'input', { rows: opts.rows || 2, on: { change: () => save({ [k]: el.value }) } }); el.value = it[k] || ''; bindCommit(el, () => el.dispatchEvent(new Event('change'))); return el; };
  const typeSel = h('select', { on: { change: () => save({ type: typeSel.value }) } }, Object.entries(TYPES).map(([k, v]) => h('option', { value: k, selected: it.type === k }, v)));
  const authors = h('textarea', { rows: Math.min(6, Math.max(2, it.authors.length)), placeholder: '1行に1人', on: { change: () => save({ authors: authors.value.split('\n').map(s => s.trim()).filter(Boolean) }) } });
  authors.value = it.authors.join('\n');
  bindCommit(authors, () => authors.dispatchEvent(new Event('change')));
  const tags = h('input', { placeholder: 'カンマ区切り', on: { change: () => save({ tags: tags.value.split(/[,、]/).map(s => s.trim()).filter(Boolean) }) } });
  tags.value = it.tags.join(', ');
  bindCommit(tags, () => tags.dispatchEvent(new Event('change')));
  // 所属する棚をフルパスで上に出し、全棚のチェック一覧は折りたたむ
  const names = new Map(state.collections.map(c => [c.id, c]));
  const fullPath = c => collectionPath(c, names);
  const filed = h('ul.filed');
  const drawFiled = () => filed.replaceChildren(...(() => {
    const list = (it.collections || []).map(id => names.get(id)).filter(Boolean).map(c => [c, fullPath(c)]).sort((a, b) => a[1].localeCompare(b[1], 'ja'));
    return list.length ? list.map(([c, p]) => h('li', h('a', { href: '#', title: 'この棚を開く', on: { click: e => { e.preventDefault(); selectView('all', { collection: c.id }); } } }, p)))
      : [h('li.muted', '未分類')];
  })());
  drawFiled();
  const choices = state.collections.filter(c => c.id !== state.fieldRoot);
  const cols = h('div', filed, h('details.coledit', h('summary', `分野を編集（${choices.length}）`),
    h('div.cols', choices.sort((a, b) => fullPath(a).localeCompare(fullPath(b), 'ja')).map(c => h('label.check', h('input', { type: 'checkbox', checked: (it.collections || []).includes(c.id), on: { change: e => {
      const set = new Set(it.collections || []); e.target.checked ? set.add(c.id) : set.delete(c.id); it.collections = [...set]; drawFiled(); save({ collections: it.collections });
    } } }), fullPath(c))))));
  // Every author links to their papers; authors who are not yet in the directory also get a Scholar lookup and
  // a prefilled add form (registered is null until the directory match arrives, so the plain chips show first).
  const authorLinks = h('div.authorlinks');
  const paintAuthors = registered => {
    const chips = it.authors.map(a => {
      const title = h('a.chip', { title: 'この著者の論文', on: { click: () => api('authors').then(list => { const n = list.find(x => x.name === a || x.name.toLowerCase() === a.toLowerCase()); selectView('all', { author: n ? n.norm : null, authorName: a }); }) } }, a);
      if (registered?.has(a)) return h('span.authoritem', title);
      const scholar = h('a.chip.tiny', { href: 'https://scholar.google.com/scholar?q=' + encodeURIComponent(a), target: '_blank', rel: 'noopener noreferrer', title: 'Google Scholar でこの著者を検索（外部サイト）' }, 'Scholar ↗');
      const add = h('button.chip.tiny', { type: 'button', title: 'この著者を教授・研究室に追加', on: { click: () => guard(async () => {
        const uni = (it.extra?.publication?.authors || []).find(x => x.name === a)?.institutions?.[0] || '';
        const saved = await people.edit(null, { name: a, university: uni });
        if (saved) { toast('教授・研究室に追加しました', 'ok', 5000, () => { selectView('people'); return people.open(saved.id); }); api(`items/${it.id}/people`).then(list => { if (state.current?.id === it.id) paintTeachers(list); }); }
      }) } }, '＋教授に追加');
      return h('span.authoritem', title, scholar, add);
    });
    const note = registered && chips.length && it.authors.some(a => !registered.has(a))
      ? h('span.muted.small', '未登録の著者は Scholar で確認するか、＋ で教授・研究室に追加できます。') : null;
    authorLinks.replaceChildren(...chips, note);
  };
  paintAuthors(null);
  const details = h('div.publication-details');
  const drawPublication = data => {
    details.replaceChildren();
    if (!data?.found) { details.append(h('p.muted.small', 'タイトルが一致する情報は見つかりませんでした。')); return; }
    const label = data.published ? '掲載先の候補' : '登録情報（出版版は未確認）';
    details.append(h('div.publication-summary', h('strong', label), h('p', data.venue || '掲載先は未登録', data.year ? ` · ${data.year}` : ''),
      h('p', '被引用数: ', data.citations == null ? '未取得' : String(data.citations), '（OpenAlex）'),
      data.source_url ? h('a.ext', { href: data.source_url, target: '_blank', rel: 'noopener noreferrer' }, 'OpenAlex の出典 ↗') : null));
    const known = data.authors.filter(a => a.institutions.length || a.affiliations.length);
    details.append(h('h4', '著者の所属'), known.length ? h('ul.publication-authors', known.map(a => h('li', h('strong', a.name), h('span', (a.affiliations.length ? a.affiliations : a.institutions).join(' / '))))) : h('p.muted.small', '所属情報は見つかりませんでした。'));
    details.append(h('p.muted.small', '所属は論文時点の登録情報です。研究室・PI は出典から確認してください。'));
    details.append(h('button.btn.small', { on: { click: async e => {
      const btn = e.currentTarget; btn.disabled = true; btn.replaceChildren(spinner(), '保存中…');
      try {
        const updated = await api(`items/${it.id}/apply-publication`, {});
        Object.assign(it, updated); const row = state.items.find(x => x.id === it.id); if (row) Object.assign(row, updated);
        drawTable(); if (state.current?.id === it.id) drawInfo(it); toast('一覧に保存しました', 'ok', 5000, () => { selectView('all'); state.selected = new Set([it.id]); drawTable(); flashRow(it.id); return setCurrent(it.id); });
      } catch (err) { toast('保存できませんでした: ' + err.message, 'error'); }
      finally { btn.disabled = false; btn.textContent = '掲載先と被引用数を一覧に保存'; }
    } } }, '掲載先と被引用数を一覧に保存'));
  };
  const savedPub = it.extra?.publication;
  if (publicationDetails.has(it.id)) drawPublication(publicationDetails.get(it.id));
  else if (savedPub?.status === 'matched' || savedPub?.authors?.length) {
    drawPublication({
      found: savedPub.status === 'matched' || savedPub.found,
      published: !!savedPub.published, venue: savedPub.venue || it.venue, year: savedPub.year || it.year,
      citations: savedPub.citations ?? it.cited_by, source_url: savedPub.source_url || '',
      authors: (savedPub.authors || []).map(a => ({ name: a.name || '', institutions: a.institutions || [], affiliations: a.affiliations || [] })),
    });
  } else if (savedPub?.status && savedPub.status !== 'matched') {
    details.append(h('p.muted.small', savedPub.status === 'ambiguous' ? 'タイトルが複数の候補に一致したため未採用です。' : savedPub.status === 'api_error' ? '取得時に通信エラーがありました。' : 'タイトルが一致する情報は見つかりませんでした。'));
  }
  const head = h('div.infohead',
    h('div.row',
      it.has_file ? h('button.btn.primary', { on: { click: () => openItem(it.id) } }, '開く') : h('label.btn.primary', 'PDFを添付', h('input', { type: 'file', accept: 'application/pdf', hidden: true, on: { change: e => attach(it, e.target.files[0]) } })),
      !it.has_file && !manualArticle(it.url) && !manualArticle(it.doi) ? h('button.btn', { title: 'arXiv ID・URL・DOI（OpenAlexのオープンアクセス情報）からPDF取得を試みます', on: { click: () => downloadPdf(it) } }, 'PDFを取得') : null,
      h('button.btn', { title: 'タイトルを OpenAlex に送って出版先・被引用数・著者の所属を確認', on: { click: async e => {
        const btn = e.currentTarget; btn.disabled = true; btn.replaceChildren(spinner(), '確認中…');
        try { const data = await api(`items/${it.id}/publication-details`, {}); publicationDetails.set(it.id, data); if (state.current?.id === it.id) drawPublication(data); }
        catch (err) { if (state.current?.id === it.id) details.replaceChildren(h('p.muted.small', '取得できませんでした: ' + err.message)); }
        finally { btn.disabled = false; btn.textContent = '出版・所属を確認'; }
      } } }, '出版・所属を確認'),
      h('button.btn', { title: 'タイトルをCrossrefとOpenAlexで照合', on: { click: () => searchVenue(it) } }, '掲載先を探す'),
      state.ai?.enabled && it.has_file ? h('button.btn', { title: '1ページ目からAIで抽出', on: { click: () => withConsent(() => guard(async () => { Object.assign(it, await withLoading('AIで書誌を抽出中…', () => api(`items/${it.id}/ai-metadata`, { consent: true }))); setCurrent(it.id, it); loadItems(); }, 'AIで書誌を更新しました')) } }, 'AIで抽出') : null,
      h('button.btn', { on: { click: () => guard(async () => { await navigator.clipboard.writeText(await api('bibtex?ids=' + it.id)); }, 'BibTeXをコピーしました') } }, 'BibTeX'),
      h('button.btn', { title: 'DOIをCrossref/OpenAlexに送信して被引用数を更新', on: { click: () => guard(async () => { const updated = await withLoading('被引用数を取得中…', () => api(`items/${it.id}/citations`, {})); Object.assign(it, updated); const row = state.items.find(x => x.id === it.id); if (row) Object.assign(row, updated); drawTable(); drawInfo(it); }, '被引用数を更新しました') } }, '被引用数を取得'),
      it.cited_by != null ? h('span.muted.small', { style: 'align-self:center' }, ` 引用 ${it.cited_by}（${it.extra?.cited_by_src || '?'} ${it.cited_at ? fmtDate(it.cited_at) : ''}）`) : null));
  // professors registered in 著者・教授・研究室 who may be authors of this paper (same matching as the directory)
  const teachers = h('div.info-people');
  const paintTeachers = list => {
    paintAuthors(new Set(list.flatMap(p => p.authors || [])));
    if (!list.length) return teachers.replaceChildren();
    teachers.replaceChildren(h('span.info-people-label', '教授・研究室'), ...list.map(p => h('button.btn.small.info-person', {
      title: `${p.name}${p.university ? '（' + institution(p.university) + '）' : ''}の情報を開く · ${matchLabel[p.match]}`,
      on: { click: () => { selectView('people'); people.open(p.id); } } },
      p.name, p.university ? h('span.muted', ` · ${institution(p.university)}`) : null, p.match === 'initials' ? h('span.muted', '（要確認）') : null)));
  };
  api(`items/${it.id}/people`).then(list => { if (state.current?.id === it.id) paintTeachers(list); }).catch(() => {});
  root.append(...[head, teachers, details,
    field('タイトル', input('title', { area: true, rows: 3 })),
    state.collections.length ? h('div.field', h('span', '分野'), cols) : null,
    h('div.authorsbox', field('著者', authors), authorLinks),
    h('div.grid2', field('年', input('year')), field('種類', typeSel)),
    field('掲載誌・会議', input('venue')),
    h('div.grid2', field('DOI', input('doi')), field('arXiv', input('arxiv'))),
    field('URL', input('url')),
    /^https?:\/\//.test(it.extra?.pdf_source?.url || '') ? h('p.muted.small', 'PDF取得元: ', h('a', { href: it.extra.pdf_source.url, target: '_blank', rel: 'noopener noreferrer' }, '出典を開く ↗')) : null,
    field('概要', input('abstract', { area: true, rows: 5 })),
    field('タグ', tags),
    h('p.muted.small', `追加 ${fmtDate(it.added)}・${it.pages || 0}ページ・key ${it.key}`),
    h('div.row', it.deleted
      ? [h('button.btn', { on: { click: () => trash([it.id], false) } }, '復元'), h('button.btn.danger', { on: { click: () => purge(it) } }, '完全に削除')]
      : h('button.btn.ghost', { on: { click: () => trash([it.id], true) } }, 'ゴミ箱へ移動'))].filter(Boolean));
  if (it.doi) head.append(h('a.ext', { href: 'https://doi.org/' + it.doi, target: '_blank', rel: 'noopener noreferrer' }, 'doi.org で開く ↗'));
}

async function searchVenue(it) {
  const result = await guard(() => withLoading('掲載先を検索中…', () => api(`items/${it.id}/venue-search`, {})));
  if (!result) return;
  const root = $('.pane[data-p=info]');
  const box = h('div.venue-results', h('h3', '掲載先候補'), h('p.muted.small', 'タイトルが一致した候補です。出典と論文を確認してから採用してください。'));
  for (const c of result.candidates) box.append(h('p', h('b', c.venue), `（${c.source}） `,
    c.url ? h('a', { href: c.url, target: '_blank', rel: 'noopener noreferrer' }, '出典') : null, ' ',
    h('button.btn.tiny', { on: { click: () => guard(async () => { const updated = await api(`items/${it.id}`, { venue: c.venue }); Object.assign(it, updated); await setCurrent(it.id, it); await loadItems(); }, '掲載先を保存しました') } }, '採用')));
  if (!result.candidates.length) box.append(h('p', '一致する掲載先は見つかりませんでした。タイトルや出版状況を確認してください。'));
  if (result.errors.length) box.append(h('p.muted.small', result.errors.join('・')));
  root.prepend(box);
}

function citedBy(it) {
  const box = h('section', h('h4', 'ライブラリ内でこの論文を引用'));
  api(`items/${it.id}/citedby`).then(list => {
    box.firstChild.textContent = `ライブラリ内でこの論文を引用 (${list.length})`;
    box.append(list.length ? h('ul.links', list.map(x => h('li', h('a', { on: { click: () => openOrSelect(x.id) } }, x.title), h('span.muted', ` ${x.year || ''}`))))
      : h('p.muted.small', 'ライブラリ内に、この論文を引用している論文はありません（参考文献を照合した推定）。'));
  }).catch(() => {});
  return box;
}

// Later works citing this paper (OpenAlex). The server keeps the result: it is looked up once (when the paper is added,
// or the first time this tab opens) and shown from the saved copy afterwards. 取り直す looks it up again.
function citingWorks(it) {
  const results = h('div'), status = h('div');
  const refetch = h('button.btn.ghost.tiny', { on: { click: () => find() } }, '取り直す');
  const show = data => {
    if (state.current?.id !== it.id) return;
    const when = data.fetched ? `${new Date(data.fetched * 1000).toLocaleDateString()} に取得` : '';
    if (data.status !== 'matched') {
      status.replaceChildren(h('p.muted.small', when, when ? ' ' : '', refetch));
      results.replaceChildren(h('p.muted', data.status === 'api_error' ? 'OpenAlex に接続できませんでした。時間をおいて「取り直す」を押してください。'
        : (data.error ? data.error + ' ' : '') + '元論文を自動で特定できませんでした。下の「元論文を指定して検索」で選んでください。'));
      return;
    }
    status.replaceChildren(
      h('div.cite-total', h('b', data.total != null ? Number(data.total).toLocaleString() : '不明'), h('span', '件の論文がこの論文を引用（OpenAlex）')),
      h('p.muted.small', `照合: ${data.matched.title} · ${when} · 被引用数の多い最大10件を表示。引用関係・件数はOpenAlexの収録範囲に限られます。 `, refetch));
    results.replaceChildren(data.items.length ? h('ul.links', data.items.map(x => h('li',
      h('a', { href: x.source_url, target: '_blank', rel: 'noopener noreferrer' }, `${x.title} ↗`),
      h('div.small.muted', `${x.year || '年不明'} · 被引用 ${x.citations ?? '不明'}${x.venue ? ' · ' + x.venue : ''}`),
      x.doi ? h('a.ext.small', { href: 'https://doi.org/' + encodeURI(x.doi), target: '_blank', rel: 'noopener noreferrer' }, 'DOI ↗') : null))) : h('p.muted', '引用した論文は見つかりませんでした。'));
  };
  const find = async (workId = '') => {
    refetch.disabled = true; results.replaceChildren(h('p.muted', 'OpenAlex を検索中…'));
    try { show(await api(`items/${it.id}/citing-works`, { work_id: workId })); }
    catch (e) { if (state.current?.id === it.id) results.replaceChildren(h('p.muted', e.message || '取得できませんでした。')); }
    finally { refetch.disabled = false; }
  };
  const searchInput = h('input', { type: 'search', value: it.title || '', placeholder: '論文のタイトル・キーワード・DOI' });
  const candidates = h('div');
  const searchBtn = h('button.btn.small', { on: { click: async () => {
    searchBtn.disabled = true; candidates.replaceChildren(h('p.muted', '候補を検索中…'));
    try {
      const list = await api(`items/${it.id}/citing-candidates`, { query: searchInput.value });
      if (state.current?.id !== it.id) return;
      candidates.replaceChildren(h('p.muted.small', '元論文と一致する候補を選んでください。'), list.length ? h('ul.links', list.map(x => h('li',
        h('button.btn.small', { on: { click: () => find(x.source_url.split('/').pop()) } }, 'この論文を選ぶ'), ' ',
        h('a', { href: x.source_url, target: '_blank', rel: 'noopener noreferrer' }, x.title + ' ↗'),
        h('div.small.muted', `${x.year || '年不明'} · ${(x.authors || []).slice(0, 3).map(a => a.name).join(', ')}${x.doi ? ' · ' + x.doi : ''}`)))) : h('p.muted', '候補は見つかりませんでした。'));
    } catch (e) { candidates.replaceChildren(h('p.muted', e.message || '候補を取得できませんでした。')); }
    finally { searchBtn.disabled = false; }
  } } }, '元論文の候補を検索');
  results.append(h('p.muted', '読み込み中…'));
  api(`items/${it.id}/citing-works`).then(data => data.status === 'none' && !it.deleted ? find() : show(data)).catch(() => find());
  return h('section', h('h4', 'この論文を引用した後続論文（OpenAlex）'), status, results,
    h('details', h('summary', '元論文を指定して検索'), h('p.muted.small', 'タイトルや DOI で検索し、著者・年を確認して選択してください。博士論文と会議論文など、似た題名の別文献がある場合もあります。'), searchInput, searchBtn, candidates),
    h('p.muted.small', '初回だけ DOI またはタイトルを OpenAlex に送信し、結果を保存します（画面から追加した論文は追加時に取得）。'));
}

function drawRelated(it) {
  const root = $('.pane[data-p=related]'); root.replaceChildren();
  if (!it) return root.append(h('p.muted', 'アイテムを選択してください。'));
  const related = h('section', h('h4', 'ライブラリ内の関連論文（関連度の高い順）'), h('p.muted', '読み込み中…'));
  root.append(citedBy(it), citingWorks(it), related);
  api(`items/${it.id}/related`).then(data => {
    if (state.current?.id !== it.id) return;
    related.replaceChildren(h('h4', 'ライブラリ内の関連論文（関連度の高い順）'));
    if (!data.items.length) related.append(h('p.muted', '関連する所蔵が見つかりません。本文のある論文や、タグ・引用で繋がる論文で表示されます。'));
    else related.append(h('p.hint', 'テーマ語の一致・タグ・引用関係・共通著者から推定した関連順です。'),
      h('ul.links', data.items.map(x => h('li',
        h('a', { on: { click: () => openOrSelect(x.id) } }, x.title),
        h('span.muted', ` ${x.year || ''}・関連度 ${x.score}`),
        h('div.small.muted', [(x.reasons || []).join(' / '), x.shared_terms?.length ? 'テーマ: ' + x.shared_terms.join(', ') : null].filter(Boolean).join('　'))))));
    if (data.topics?.length) related.append(h('h4', 'この論文のテーマ語（本文から自動抽出・関連度の計算に使用）'),
      h('div.row.wrap', data.topics.map(([t, w]) => h('span.chip', { title: `重み ${w}` }, t))));
  }).catch(() => { if (state.current?.id === it.id) related.replaceChildren(h('h4', 'ライブラリ内の関連論文（関連度の高い順）'), h('p.muted', '関連を取得できませんでした。')); });
}

async function drawRefs(it) {
  const root = $('.pane[data-p=refs]'); root.replaceChildren();
  if (!it) return root.append(h('p.muted', 'アイテムを選択してください。'));
  root.append(h('p.muted', '読み込み中…'));
  const refs = await api(`items/${it.id}/refs`).catch(() => []);
  if (state.current?.id !== it.id) return;
  root.replaceChildren();
  const filter = h('input.small', { type: 'search', placeholder: '参考文献を絞り込み', on: { input: () => draw() } });
  const onlyLib = h('input', { type: 'checkbox', on: { change: () => draw() } });
  const inLib = refs.filter(r => r.matches.length).length;
  root.append(h('div.row', filter, h('label.check', onlyLib, `ライブラリ内のみ (${inLib})`)),
    h('p.hint', `${refs.length}件。ライブラリアイコンは保存済み文献、人物アイコンは保存済み論文の著者です。`));
  const list = h('ol.refs'); root.append(list);
  if (!refs.length) root.append(h('p.muted', '参考文献を検出できませんでした。'), it.has_file ? h('button.btn.small', { on: { click: () => guard(async () => { await api(`items/${it.id}/reparse-refs`, {}); drawRefs(it); }) } }, '再解析') : '');
  const draw = () => {
    const f = filter.value.toLowerCase();
    list.replaceChildren(...refs.filter(r => (!f || r.raw.toLowerCase().includes(f)) && (!onlyLib.checked || r.matches.length)).map(r => refEntry(r, it)));
  };
  draw();
}

function refEntry(r, it) {
  return h('li', { class: r.matches.length ? 'inlib' : null },
    h('span.label', r.label ? `[${r.label}]` : '•'),
    h('div',
      h('div.raw', r.raw),
      r.matches.map(m => libraryEntry(m, manualArticle(r.doi) || manualArticle(m.doi) || manualArticle(m.url) ? null : e => fetchReferencePdf(r, it, e.currentTarget, m.id))),
      h('div.row.wrap',
        r.authors.map(a => h('a.chip.person', { title: `ライブラリに${a.count}本`, on: { click: () => selectView('all', { author: a.norm, authorName: a.name }) } }, uiIcon('user'), a.name)),
        r.doi ? h('a.chip', { href: 'https://doi.org/' + r.doi, target: '_blank', rel: 'noopener noreferrer' }, 'DOI ↗') : null,
        !r.matches.length && !manualArticle(r.doi) ? h('button.btn.ghost.tiny', { on: { click: e => fetchReferencePdf(r, it, e.currentTarget) } }, 'PDFを取得') : null,
        !r.matches.length && !r.doi ? h('a.chip', { href: 'https://scholar.google.com/scholar?q=' + encodeURIComponent(r.raw.slice(0, 250)), target: '_blank', rel: 'noopener noreferrer' }, 'Scholar ↗') : null)));
}

// A cited paper that is in the library: open its PDF at once, or without a PDF show its summary (note) or abstract here.
function libraryEntry(m, fetchPdf = null) {
  const title = h('span.lib-title', m.title);
  if (m.has_file) return h('div.lib-entry', h('button.btn.small.primary', { title: 'ライブラリのPDFを開く', on: { click: () => openOrSelect(m.id) } }, uiIcon('library'), 'PDFを開く'), title);
  const body = h('div.lib-summary', { hidden: true });
  const show = async () => {
    if (!body.childNodes.length) {
      const item = await api('items/' + m.id).catch(e => { toast(e.message, 'error'); return null; });
      if (!item) return;
      const text = (item.note || '').trim() || (item.abstract || '').trim();
      body.append(h('div.muted.small', item.note?.trim() ? '要約・ノート' : item.abstract?.trim() ? '概要' : ''), h('p', text || '要約・概要は保存されていません。'),
        h('button.btn.ghost.tiny', { on: { click: () => openOrSelect(m.id) } }, '情報を開く'));
    }
    body.hidden = !body.hidden;
  };
  return h('div.lib-entry', h('button.btn.small', { title: 'ライブラリに保存した要約・概要を見る', on: { click: show } }, uiIcon('library'), '要約を見る'), title,
    fetchPdf ? h('button.btn.ghost.tiny', { on: { click: fetchPdf } }, 'PDFを取得') : null, body);
}

async function fetchReferencePdf(ref, source, button, existingId = null) {
  let identifier;
  if (!existingId) {
    const arxiv = ref.raw.match(/(?:arxiv:\s*|arxiv\.org\/(?:abs|pdf)\/)(\d{4}\.\d{4,5}(?:v\d+)?)/i);
    identifier = ref.doi || arxiv?.[1] || '';
    if (!identifier) {
      const v = await dialog('参考文献のPDFを取得', { text: '参考文献からDOIやarXiv IDを検出できませんでした。識別子またはPDFのURLを入力してください。', fields: [{ name: 'id', label: 'DOI・arXiv ID・PDFのURL' }], ok: '取得' });
      identifier = v?.id?.trim();
      if (!identifier) return;
    }
    const article = manualArticle(identifier);
    if (article) return addSavedPdf(article, false);
  }
  button.disabled = true;
  try {
    const id = await withLoading('参考文献のPDFを取得中…', async () => {
      const id = existingId || (await api('import/identifier', { id: identifier })).id;
      const item = await api(`items/${id}`);
      if (!item.has_file) await api(`items/${id}/download-pdf`, {});
      return id;
    });
    toast('PDFを取得しました', 'ok', 5000, () => openSavedItem(id));
    await Promise.all([loadItems(), refreshSide()]); updateCounts();
    if (state.current?.id === source.id) drawRefs(source);
    for (const tab of state.tabs) if (tab.id === source.id && tab.reader) tab.reader.refs = null;
    openOrSelect(id);
  } catch (e) {
    toast('PDFを取得できませんでした: ' + e.message + '（書誌情報はライブラリに残る場合があります）', 'error');
    await loadItems();
    if (state.current?.id === source.id) drawRefs(source);
  } finally { button.disabled = false; }
}

function drawAnnots(it) {
  const root = $('.pane[data-p=annots]'); root.replaceChildren();
  const reader = state.tabs.find(t => t.id === it?.id)?.reader;
  if (!it || !reader) { root.append(h('p.muted', it ? 'PDFを開くと注釈が表示されます。' : 'アイテムを選択してください。')); return; }
  root.append(h('div.row', h('p.hint', '文章を選択して色を選ぶとハイライト、「メモ」でメモ付きのハイライト。PDFビューア互換の注釈付きPDFとして書き出せます。'),
    h('button.btn.small', { on: { click: () => guard(async () => { const v = await withLoading('注釈付きPDFを作成中…', () => api(`items/${it.id}/export-annotated`, {})); download(b64ToBytes(v.pdf), (it.title || 'document').slice(0, 60) + '-annotated.pdf', 'application/pdf'); }) } }, '注釈付きPDF')));
  if (!reader.annots.length) root.append(h('p.muted', 'まだ注釈はありません。'));
  for (const a of reader.annots) {
    const comment = h('textarea', { rows: 2, placeholder: 'メモ', on: { change: () => guard(() => api(`annotations/${a.id}`, { comment: comment.value }).then(() => { a.comment = comment.value; reader.paintMarks(a.page); })) } });
    comment.value = a.comment || '';
    bindCommit(comment, () => comment.dispatchEvent(new Event('change')));
    root.append(h('div.annot', { style: { borderLeftColor: a.color } },
      h('div.row', h('a', { on: { click: () => { reader.go(a.page); setTimeout(() => reader.flash(a.page, a.rects[0]), 100); } } }, `p.${a.page + 1}`), h('span.spacer'),
        h('button.btn.ghost.tiny', { title: 'AIに質問', on: { click: () => { ai.addSelection({ text: a.text, page: a.page }); showPane('ai'); } } }, 'AI'),
        h('button.btn.ghost.tiny', { on: { click: () => guard(async () => { await api(`annotations/${a.id}/delete`, {}); reader.reloadAnnotations(); }) } }, '削除')),
      h('blockquote', a.text), comment));
  }
}

function drawNotes(it) {
  const root = $('.pane[data-p=notes]'); root.replaceChildren();
  if (!it) return root.append(h('p.muted', 'アイテムを選択してください。'));
  const area = h('textarea.note', { placeholder: 'この論文についてのメモ（自動保存）' });
  area.value = it.note || '';
  const status = h('span.muted.small');
  const save = debounce(() => {
    const note = area.value;
    return api('items/' + it.id, { note }).then(() => { it.note = note; status.textContent = area.value === note ? '保存しました' : '…'; }).catch(e => status.textContent = e.message);
  }, 600);
  area.addEventListener('input', () => { status.textContent = '…'; save(); });
  bindCommit(area, () => { save(); save.flush(); });
  area.setAttribute('aria-label', '論文のメモ');
  area.title = '自動保存 · ⌘/Ctrl+Enter または ⌘/Ctrl+S で即時保存';
  root.append(area, status);
}

function drawTools(it) {
  const root = $('.pane[data-p=tools]'); root.replaceChildren();
  if (!it?.has_file) return root.append(h('p.muted', 'PDFのあるアイテムで使えます。'));
  const out = h('textarea.output', { readonly: true, placeholder: '抽出した本文・OCR結果' });
  const pages = h('input', { placeholder: '例: 3,1-2' });
  const labels = { rotate: 'PDFを回転中…', select: 'ページを抽出中…', flatten: '画像PDFを作成中…', text: '本文を抽出中…', ocr: 'OCRで文字を認識中…' };
  const run = (body, suffix) => guard(() => withLoading(labels[body.op], async () => {
    const reader = state.tabs.find(t => t.id === it.id)?.reader;
    const v = await api(`items/${it.id}/tool`, { page: reader?.current ?? 0, ...body });
    if (v.pdf) download(b64ToBytes(v.pdf), (it.title || 'document').slice(0, 60) + suffix + '.pdf', 'application/pdf');
    if (v.text != null) out.value = v.text;
  }));
  const parse = () => {
    const list = [], total = it.pages;
    for (const part of pages.value.split(',')) {
      const m = part.trim().match(/^(\d+)(?:-(\d+))?$/); if (!m) throw Error('例: 3,1-2 の形式で指定してください。');
      const a = +m[1], b = m[2] ? +m[2] : a; if (a < 1 || b < a || b > total) throw Error('ページ範囲が不正です。');
      for (let n = a; n <= b; n++) list.push(n - 1);
    }
    return list;
  };
  root.append(
    h('p.hint', '結果は別ファイルとしてダウンロードされ、ライブラリの原本は変更しません。'),
    h('button.btn', { on: { click: () => guard(() => withLoading('原本PDFをダウンロード中…', async () => download(await (await api(`items/${it.id}/file`, undefined, { raw: true })).blob(), (it.title || 'document').slice(0, 60) + '.pdf'))) } }, '原本PDFをダウンロード'),
    h('button.btn', { on: { click: () => run({ op: 'rotate' }, '-rotated') } }, '現在のページを90°回転して書き出し'),
    field('ページ抽出・並べ替え', pages), h('button.btn', { on: { click: () => { try { run({ op: 'select', pages: parse() }, '-pages'); } catch (e) { toast(e.message, 'error'); } } } }, '指定順に抽出'),
    h('button.btn', { on: { click: () => run({ op: 'flatten' }, '-image') } }, '画像PDFとして書き出す'),
    h('div.row', h('button.btn', { on: { click: () => run({ op: 'text' }) } }, '本文を抽出'), h('button.btn', { on: { click: () => run({ op: 'ocr' }) } }, '現在のページをOCR')),
    out);
}

// ---------------------------------------------------------------- actions
async function attach(it, file) {
  if (!file) return;
  await guard(() => withLoading('PDFを添付中…', async () => {
    const updated = await api(`items/${it.id}/attach`, await file.arrayBuffer());
    await setCurrent(it.id, updated);
    loadItems();
    toast('PDFを添付しました', 'ok', 5000, () => openSavedItem(it.id));
  }));
}

async function downloadPdf(it) {
  const progress = progressToast('PDFを取得しています…');
  try {
    const updated = await api(`items/${it.id}/download-pdf`, {});
    progress.finish('PDFを取得しました', 'ok', () => openSavedItem(it.id));
    Object.assign(it, updated); await setCurrent(it.id, it); loadItems();
  } catch (error) { progress.finish('PDFの取得に失敗しました: ' + error.message, 'error'); }
}

async function trash(ids, del) {
  if (del && !await confirmTrash(ids.length)) return;
  for (const id of ids) await guard(() => api('items/' + id, { deleted: del }));
  toast(del ? `${ids.length}件をゴミ箱へ移動` : '復元しました', 'ok');
  if (del) for (const id of ids) closeTab(id);
  state.selected.clear(); setCurrent(null); loadItems(); updateCounts(); state.authorList = null; refreshSide();
}

async function purge(it) {
  if (!await confirmDialog('完全に削除', `「${it.title}」とPDF・注釈を削除します。元に戻せません。`, '削除')) return;
  await guard(() => api(`items/${it.id}/purge`, {}), '削除しました');
  setCurrent(null); loadItems(); updateCounts();
}

// summary: PDF is analyzed and summarized by the local AI, only bibliographic data + the summary note are kept.
async function importFiles(files, summary = false, sourceUrl = '') {
  const pdfs = [...files].filter(f => f.type === 'application/pdf' || /\.pdf$/i.test(f.name));
  if (!pdfs.length) return toast('PDFファイルを選んでください', 'error');
  const verb = summary ? '要約中' : '取り込み中';
  const progress = progressToast(`${verb} 0/${pdfs.length}`);
  const saved = new Map();
  let added = 0, duplicates = 0, failed = 0, last = null;
  for (const [i, f] of pdfs.entries()) {
    progress.update(`${verb} ${i + 1}/${pdfs.length}: ${f.name}`);
    const q = new URLSearchParams({ name: f.name, lookup: prefs.get('lookup', true) ? '1' : '0' });
    if (sourceUrl) {
      q.set('url', sourceUrl);
      const doi = decodeURIComponent(new URL(sourceUrl).pathname).match(/10\.\d{4,9}\/[^\s]+/i)?.[0];
      if (doi) q.set('doi', doi);
    }
    if (state.collection) q.set('collections', state.collection);
    if (summary) { q.set('summary', '1'); q.set('consent', '1'); }
    const r = await guard(() => api('import?' + q, f));
    if (r) { if (r.created) added++; else duplicates++; if (r.message) toast(r.message, 'info'); last = r.id; saved.set(r.id, f.name); }
    else failed++;
  }
  progress.finish(`${summary ? '要約して追加' : '追加'} ${added}件${duplicates ? `・登録済み ${duplicates}件` : ''}${failed ? `・失敗 ${failed}件` : ''}`, failed ? 'error' : 'ok', saved.size ? () => openImportResults(saved) : null);
  state.authorList = null;
  await Promise.all([loadItems(), refreshSide()]); updateCounts();
  if (last) { state.selected = new Set([last]); drawTable(); setCurrent(last); flashRow(last); }
}

async function openSavedItem(id) {
  const tab = await openOrSelect(id);
  if (tab || state.current?.id !== id) return;
  selectView('all');
  await itemListRequest;
  state.selected = new Set([id]); drawTable(); flashRow(id);
  document.body.classList.remove('nopanel'); showPane('info');
}

function openImportResults(saved) {
  if (saved.size === 1) return openSavedItem(saved.keys().next().value);
  const dlg = $('#dlg'), body = $('#dlgBody');
  body.onkeydown = null; dlg.oncancel = null;
  body.replaceChildren(h('h3', '取り込んだ項目'),
    ...Array.from(saved, ([id, name]) => h('button.btn', { type: 'button', on: {
      click: () => { dlg.close(); guard(() => openSavedItem(id)); },
    } }, name)),
    h('div.row.end', h('button.btn', { on: { click: () => dlg.close() } }, '閉じる')));
  dlg.showModal();
}

// Highlight the row of a just-added (or already registered) item and bring it into view.
function flashRow(id) {
  const tr = $(`#items tbody tr[data-id="${id}"]`);
  if (!tr) return;
  tr.scrollIntoView({ block: 'nearest', behavior: document.body.classList.contains('smooth') ? 'smooth' : 'auto' });
  tr.classList.remove('flash'); void tr.offsetWidth; tr.classList.add('flash');
  setTimeout(() => tr.classList.remove('flash'), 2200);
}

async function addIdentifier(preset = '', summary = false) {
  const v = preset ? { id: preset } : summary
    ? await dialog('URL から要約だけ追加', { fields: [{ name: 'id', label: '論文ページ・PDFのURL・arXiv ID・DOI', placeholder: 'https://ieeexplore.ieee.org/document/… / https://dl.acm.org/doi/…' }], text: `PDFを一時的に取得し、本文を AI（${state.ai?.model || 'ローカル AI'}）で要約して、書誌と要約（ノート）だけを保存します。PDFは保存しません。1〜2分かかることがあります。IEEE・ACM は利用許諾を確認したうえで保存済みの PDF を選択してください。`, ok: '要約して追加' })
    : await dialog('DOI / arXiv / URL から追加', { fields: [{ name: 'id', label: 'DOI・arXiv ID・論文ページ・PDFのURL', placeholder: 'https://ieeexplore.ieee.org/document/… / https://dl.acm.org/doi/…' }], text: 'IEEE・ACM の URL・DOI は手動での PDF 追加に進みます。ほかは Crossref / arXiv / 指定 URL から取得します。', ok: '追加' });
  if (!v?.id?.trim()) return;
  const body = { id: v.id.trim(), collections: state.collection ? [state.collection] : [] };
  const article = manualArticle(body.id);
  if (article) return addSavedPdf(article, summary);
  const progress = progressToast(summary ? 'PDFを取得して要約しています…' : 'PDFを取得して追加しています…');
  let r;
  try { r = await api('import/identifier', summary ? { ...body, summary_only: true, consent: true } : body); }
  catch (err) {
    progress.finish('取得に失敗しました: ' + err.message, 'error');
    return;
  }
  if (!r) { progress.finish('取得結果を確認できませんでした', 'error'); return; }
  progress.finish(r.created ? (summary ? '要約して追加しました' : '追加しました') + (r.message ? '：' + r.message : '') : '既にライブラリにあります', r.created ? 'ok' : 'info', () => openSavedItem(r.id));
  state.authorList = null; await Promise.all([loadItems(), refreshSide()]); updateCounts();
  state.selected = new Set([r.id]); drawTable(); setCurrent(r.id); flashRow(r.id);
  if (preset && state.current) drawRefs(state.current);
}

function addSavedPdf(url, summary) {
  const dlg = $('#dlg'), body = $('#dlgBody');
  body.onkeydown = null; dlg.oncancel = null;
  const accept = files => {
    const pdf = [...files].find(f => f.type === 'application/pdf' || /\.pdf$/i.test(f.name));
    if (!pdf) return toast('PDFファイルを選んでください', 'error');
    dlg.close();
    const run = () => importFiles([pdf], summary, url);
    if (summary) withConsent(run); else run();
  };
  const file = h('input', { type: 'file', accept: 'application/pdf,.pdf', hidden: true, on: { change: () => accept(file.files) } });
  const drop = h('div.empty', { tabindex: 0, on: {
    dragover: e => { e.preventDefault(); e.stopPropagation(); },
    drop: e => { e.preventDefault(); e.stopPropagation(); accept(e.dataTransfer.files); },
  } }, '保存したPDFをここにドロップ', file,
  h('button.btn.primary', { type: 'button', on: { click: () => file.click() } }, '保存したPDFを選ぶ'));
  body.replaceChildren(h('h3', summary ? 'PDFを渡して要約を続ける' : 'PDFを渡して追加を続ける'),
    h('p.muted', summary
      ? 'AI での要約が許可されている資料に限り、手元の PDF を選んでください。'
      : '出版社のページを開き、利用条件に従って保存した PDF を選んでください。入力した URL は引き継がれます。'),
    h('a.btn', { href: url, target: '_blank', rel: 'noopener noreferrer' }, '出版社のページを開く ↗'), drop,
    h('div.row.end', h('button.btn', { on: { click: () => dlg.close() } }, '閉じる')));
  dlg.showModal(); drop.querySelector('button').focus();
}

function withConsent(fn) {
  if (prefs.get('ai-consent', false)) return fn();
  bus.emit('need-consent', fn);
}

// ---------------------------------------------------------------- tabs / reader
const shortTitle = t => (t || '(無題)').length > 28 ? t.slice(0, 27) + '…' : (t || '(無題)');

async function openItem(id, page = null, find = null, { selectWithoutPdf = false } = {}) {
  let tab = state.tabs.find(t => t.id === id);
  const item = tab?.item || await guard(() => withLoading('論文情報を読み込み中…', () => api('items/' + id)));
  if (!item) return;
  if (!item.has_file) {
    if (selectWithoutPdf) showTab('library');
    else toast('PDFがありません。情報タブから添付できます。', 'info');
    state.selected = new Set([id]);
    drawTable();
    return setCurrent(id, item);
  }
  tab = state.tabs.find(t => t.id === id);
  if (!tab) {
    const host = h('div.readerhost');
    $('#readerView').append(host);
    const button = h('button.tab', { dataset: { tab: id }, title: item.title }, shortTitle(item.title), h('span.x', { title: '閉じる', on: { click: e => { e.stopPropagation(); closeTab(id); } } }, '×'));
    button.addEventListener('click', () => showTab(id));
    button.addEventListener('auxclick', e => { if (e.button === 1) closeTab(id); });
    $('#tabs').append(button);
    tab = { id, item, host, button, reader: null };
    state.tabs.push(tab);
    showTab(id);
    tab.reader = new Reader(item, host);
    tab.reader.finishSlot.append(finishButton(item, { compact: true }));
    if (state.active === id) state.reader = tab.reader;
    tab.reader.setVocab(vocab.list);
    api('items/' + id, { opened: true }).then(r => {
      const row = state.items.find(x => x.id === id);
      if (row && !row.opened) { row.opened = r.opened || Date.now() / 1000; drawTable(); }
    }).catch(() => {});
  } else showTab(id);
  if (page != null) setTimeout(() => tab.reader.go(page), 60);
  if (find) { tab.reader.findInput.value = find; setTimeout(() => tab.reader.find(find), 120); }
  return tab;
}

function showTab(id, push = true) {
  if (id !== state.active) {
    rememberReaderPosition();
    state.reader?.hideReferencePreview();
  }
  state.active = id;
  $$('#tabs .tab').forEach(b => b.classList.toggle('active', String(b.dataset.tab) === String(id)));
  const lib = id === 'library';
  $('#readerView').hidden = lib;
  $('#libraryView').hidden = !lib || ['vocab', 'graph', 'people', 'venues', 'wanted'].includes(state.view);
  $('#vocabView').hidden = !lib || state.view !== 'vocab';
  const split = lib && document.body.classList.contains('split') && !['vocab', 'graph', 'people', 'venues', 'wanted'].includes(state.view);
  $('#graphView').hidden = !lib || (state.view !== 'graph' && !split);
  document.body.classList.toggle('split-on', split);
  $('#splitGraph').replaceChildren(uiIcon('graph'), document.body.classList.contains('split') ? '並べるのをやめる' : '引用マップを並べる');
  $('#peopleView').hidden = !lib || state.view !== 'people';
  $('#venuesView').hidden = !lib || state.view !== 'venues';
  $('#wantedView').hidden = !lib || state.view !== 'wanted';
  document.body.classList.toggle('graph-mode', lib && state.view === 'graph');
  document.body.classList.toggle('people-mode', lib && state.view === 'people');
  for (const t of state.tabs) t.host.hidden = t.id !== id;
  document.body.classList.toggle('reading', !lib);
  const tab = state.tabs.find(t => t.id === id);
  state.reader = tab?.reader || null;
  if (tab) { setCurrent(id, tab.item); setTimeout(() => tab.reader?.layout(), 0); }
  hidePopup(); nav(push);
}

function closeTab(id) {
  const i = state.tabs.findIndex(t => t.id === id); if (i < 0) return;
  const [tab] = state.tabs.splice(i, 1);
  tab.reader?.destroy(); tab.host.remove(); tab.button.remove();
  if (state.active === id) showTab(state.tabs[i - 1]?.id ?? state.tabs[0]?.id ?? 'library', false);  // closing is not a step to go back over
}

function openOrSelect(id) {
  hideCard();
  return openItem(id, null, null, { selectWithoutPdf: true });
}

// ---------------------------------------------------------------- selection popup & cards
function hidePopup() { $('#popup').hidden = true; }
let quickQuestionController = null;
function hideCard() { $('#card').hidden = true; }
function hideQuickCard() { quickQuestionController?.abort(); quickQuestionController = null; $('#quick-card').hidden = true; }
bus.on('close-card', hideCard);

function place(el, anchor) {
  const r = anchor.getBoundingClientRect ? anchor.getBoundingClientRect() : anchor;
  el.hidden = false;
  const w = el.offsetWidth, hgt = el.offsetHeight;
  let left = Math.min(window.innerWidth - w - 10, Math.max(10, r.left + (r.width || 0) / 2 - w / 2));
  let top = r.bottom + 8; if (top + hgt > window.innerHeight - 10) top = Math.max(10, r.top - hgt - 8);
  el.style.left = left + 'px'; el.style.top = top + 'px';
}

function showCard(content, anchor) { const c = $('#card'); c.replaceChildren(h('button.x.close', { on: { click: hideCard } }, '×'), content); place(c, anchor); }

function keepCardVisible(card) {
  if (card.hidden) return;
  const rect = card.getBoundingClientRect(), margin = 8;
  card.style.left = Math.max(margin, Math.min(rect.left, window.innerWidth - rect.width - margin)) + 'px';
  card.style.top = Math.max(margin, Math.min(rect.top, window.innerHeight - rect.height - margin)) + 'px';
}

function cardDragHandle(card) {
  const handle = h('div.card-drag-handle', { title: 'ドラッグして移動', 'aria-label': 'ドラッグして質問カードを移動' }, '⠿  選択部分について質問');
  handle.addEventListener('pointerdown', e => {
    if (e.button !== 0) return;
    e.preventDefault(); handle.setPointerCapture(e.pointerId);
    const rect = card.getBoundingClientRect(), startX = e.clientX, startY = e.clientY;
    const move = event => {
      card.style.left = (rect.left + event.clientX - startX) + 'px';
      card.style.top = (rect.top + event.clientY - startY) + 'px';
      keepCardVisible(card);
    };
    const finish = () => { handle.removeEventListener('pointermove', move); handle.removeEventListener('pointerup', finish); handle.removeEventListener('pointercancel', finish); };
    handle.addEventListener('pointermove', move); handle.addEventListener('pointerup', finish); handle.addEventListener('pointercancel', finish);
  });
  return handle;
}

bus.on('selection', (reader, sel) => {
  state.selection = sel ? { ...sel, reader } : null;
  if (!sel) return hidePopup();
  const p = $('#popup');
  const it = state.tabs.find(t => t.reader === reader)?.item;
  const isWord = sel.text.length <= 60 && !/[.。!?]\s/.test(sel.text);
  p.replaceChildren(...[
    h('div.colors', state.colors.slice(0, 5).map(c => h('button.swatch', { style: { background: c }, title: 'ハイライト', on: { mousedown: e => e.preventDefault(), click: () => highlight(reader, sel, c) } }))),
    h('span.sep'),
    h('button', { title: 'メモを書いて保存すると線も引きます', on: { mousedown: e => e.preventDefault(), click: () => memoCard(reader, sel) } }, 'メモ'),
    isWord && h('button', { on: { mousedown: e => e.preventDefault(), click: () => { hidePopup(); showCard(lookupCard(state, sel, it), sel.anchor); } } }, '意味'),
    h('button', { on: { mousedown: e => e.preventDefault(), click: () => { hidePopup(); showCard(wordSaveCard(state, sel, it), sel.anchor); } } }, '単語保存'),
    h('button', { on: { mousedown: e => e.preventDefault(), click: () => askAI(sel, 'この部分を自然な日本語に翻訳してください。', false) } }, '翻訳'),
    h('button', { title: '選択した語句をDuckDuckGoで検索し、右パネルに表示', on: { mousedown: e => e.preventDefault(), click: () => openWebSearch(sel.text) } }, 'Web検索'),
    h('button', { title: '現在の会話に選択文を追加（⌘L / Ctrl+L）', on: { mousedown: e => e.preventDefault(), click: () => { ai.addSelection(sel); showPane('ai'); hidePopup(); } } }, 'AIに追加'),
    h('button', { title: '新しい会話を開いて選択文を追加', on: { mousedown: e => e.preventDefault(), click: () => { ai.newConversation({ force: true }); ai.addSelection(sel); showPane('ai'); hidePopup(); } } }, '新規AIへ'),
    h('button', { on: { mousedown: e => e.preventDefault(), click: () => quickQuestion(reader, sel) } }, 'その場で質問'),
    h('button', { on: { mousedown: e => e.preventDefault(), click: () => { navigator.clipboard.writeText(sel.text); hidePopup(); toast('コピーしました', 'ok', 1500); } } }, 'コピー')].filter(Boolean));
  place(p, sel.anchor);
});

// Marker + memo for one selection. Saving a memo draws the marker with it in one step; a color alone draws just the marker.
// Later changes edit the same annotation.
function memoEditor(reader, sel, { onSave } = {}) {
  let id = null, color = state.colors[0];
  const memo = h('textarea.memo-input', { rows: 2, placeholder: 'メモ（保存すると線も引きます）', 'aria-label': 'メモ' });
  const status = h('span.muted.small', { role: 'status' });
  const swatches = state.colors.slice(0, 5).map(c => h('button.swatch', { type: 'button', style: { background: c }, title: 'マーカー', 'aria-label': 'マーカーの色', 'aria-pressed': 'false', on: { mousedown: e => e.preventDefault(), click: () => save({ color: c }) } }));
  const save = change => guard(async () => {
    if (id && !reader.annots.some(a => a.id === id)) id = null;  // deleted elsewhere meanwhile
    if (change.color) color = change.color;
    if (id) await api(`annotations/${id}`, change);
    else id = (await api(`items/${reader.id}/annotations`, { page: sel.page, rects: sel.rects, text: sel.text, color, comment: memo.value })).id;
    swatches.forEach((s, i) => s.setAttribute('aria-pressed', String(state.colors[i] === color)));
    status.textContent = memo.value.trim() ? 'マーカーとメモを保存しました' : 'マーカーを引きました';
    await reader.reloadAnnotations();
    onSave?.(change);
  });
  const saveMemo = () => { if (!id && !memo.value.trim()) return memo.focus(); return save({ comment: memo.value }); };
  bindCommit(memo, saveMemo);
  const el = h('div.memo-editor',
    h('div.row', h('span.small', 'マーカー'), h('div.colors', swatches), h('span.spacer'), status), memo,
    h('div.row', h('button.btn.small', { on: { click: saveMemo } }, 'メモを保存'), h('span.muted.small', '⌘/Ctrl+Enter')));
  return { el, memo, saveMemo };
}

function memoCard(reader, sel) {
  hidePopup();
  const editor = memoEditor(reader, sel, { onSave: change => { if ('comment' in change) { hideCard(); getSelection().removeAllRanges(); toast('マーカーとメモを保存しました', 'ok', 5000, async () => { const tab = await openItem(reader.id, sel.page); if (tab?.reader && sel.rects.length) tab.reader.flash(sel.page, sel.rects[0]); }); } } });
  showCard(h('div.annotcard', h('blockquote', sel.text.length > 220 ? sel.text.slice(0, 220) + '…' : sel.text), editor.el), sel.anchor);
  editor.memo.focus();
}

function quickQuestion(reader, sel) {
  hidePopup(); hideCard();
  let card = $('#quick-card');
  if (card && !card.hidden) { card.querySelector('textarea')?.focus(); return; }
  if (!card) { card = h('div#quick-card', { hidden: true }); document.body.append(card); }
  const input = h('textarea.quick-question-input', { rows: 2, placeholder: '選択した文章について質問…', 'aria-label': '質問' });
  const answer = h('div.quick-answer', { role: 'status', 'aria-live': 'polite' });
  const busyLabel = h('span'), busy = h('div.ai-working', { hidden: true }, spinner(), busyLabel, h('span.ai-working-dots', { 'aria-hidden': 'true' }, '...'));
  // Web search: this question alone goes to Claude Code with its WebSearch tool, whatever the AI panel uses.
  const claudeOk = !!state.ai?.claude_enabled;
  const web = h('input', { type: 'checkbox', checked: claudeOk && prefs.get('quick-web', false), disabled: !claudeOk, on: { change: () => { prefs.set('quick-web', web.checked); showStatus(); } } });
  const status = h('p.muted.small');
  const showStatus = () => { status.textContent = `p.${sel.page + 1} の選択範囲 · 接続先: ${web.checked ? 'Anthropic（Claude Code）＋ Web検索' : ai.provider.options[ai.provider.selectedIndex]?.text || ''}`; };
  showStatus();
  const send = h('button.btn.primary.small', { on: { click: () => submit() } }, '質問する');
  const editor = memoEditor(reader, sel);
  let last = null;
  const toMemo = h('button.btn.ghost.small', { hidden: true, on: { click: () => {
    const prev = editor.memo.value.trim();
    editor.memo.value = (prev ? prev + '\n\n' : '') + `Q: ${last.q}\nA: ${last.content}`;
    editor.saveMemo();
  } } }, '回答をメモに追加');
  const submit = async () => {
    const q = input.value.trim(); if (!q || quickQuestionController) return;
    if (!web.checked && !ai.enabled) { answer.textContent = '選択したAIは利用できません。'; return; }
    const provider = web.checked ? 'claude' : ai.provider.value;
    if (!prefs.get(provider === 'local' ? 'ai-consent' : `ai-consent-${provider}`, false)) {
      bus.emit('need-consent', () => { if (!card.hidden) submit(); }, provider); return;
    }
    const controller = new AbortController(); quickQuestionController = controller;
    send.disabled = true; toMemo.hidden = true; answer.replaceChildren(); busyLabel.textContent = web.checked ? 'Web を検索して回答を待っています' : '回答を待っています'; busy.hidden = false; let content = '', buffer = '';
    try {
      const r = await fetch('/api/ai/chat', { method: 'POST', signal: controller.signal,
        headers: { 'Content-Type': 'application/json', 'X-Session-Token': TOKEN },
        body: JSON.stringify({ item_id: reader.id, consent: true, provider, include_doc: false, library: false, thinking: false, web: web.checked,
          selections: [{ text: sel.text.slice(0, 6000), page: sel.page }], messages: [{ role: 'user', content: q }] }) });
      if (!r.ok) throw Error((await r.json().catch(() => ({}))).error || r.statusText);
      const stream = r.body.getReader(), decoder = new TextDecoder();
      for (;;) {
        const { value, done } = await stream.read();
        buffer += decoder.decode(value || new Uint8Array(), { stream: !done });
        let i; while ((i = buffer.indexOf('\n')) >= 0) {
          const line = buffer.slice(0, i); buffer = buffer.slice(i + 1); if (!line.trim()) continue;
          const ev = JSON.parse(line); if (ev.error) throw Error(ev.error);
          if (ev.text) { content += ev.text; setMarkdown(answer, content); busyLabel.textContent = '生成中'; }
        }
        if (done) break;
      }
      if (!content) answer.textContent = '回答がありませんでした。';
      else { last = { q, content }; toMemo.hidden = false; }
    } catch (e) { if (e.name !== 'AbortError') answer.textContent = '取得できませんでした: ' + e.message; }
    finally { if (quickQuestionController === controller) quickQuestionController = null; send.disabled = false; busy.hidden = true; }
  };
  input.addEventListener('keydown', e => { if (e.key === 'Enter' && !e.shiftKey && !e.isComposing && e.keyCode !== 229 && !e.repeat) { e.preventDefault(); submit(); } });
  card.replaceChildren(h('button.x.close', { 'aria-label': '質問カードを閉じる', on: { click: hideQuickCard } }, '×'), h('div.quick-question', cardDragHandle(card), status,
    h('blockquote', sel.text.length > 220 ? sel.text.slice(0, 220) + '…' : sel.text), editor.el, input,
    h('div.row', send, h('span.muted.small', 'Enter で送信'), h('span.spacer'),
      h('label.quick-web', { title: claudeOk ? 'この質問だけ選択範囲と質問を Anthropic に送り、Claude Code が Web 検索して出典付きで答えます' : 'Claude Code が見つからないため使えません' }, web, 'Web検索（Claude Code で回答）')),
    answer, busy, toMemo));
  place(card, sel.anchor);
  const observer = new ResizeObserver(() => { if (card.hidden || !card.querySelector('.quick-question')) observer.disconnect(); else keepCardVisible(card); });
  observer.observe(card);
  input.focus();
}

function askAI(sel, prompt, includeDoc) {
  hidePopup(); showPane('ai');
  ai.addSelection(sel);
  ai.send(prompt, { includeDoc });
}

async function highlight(reader, sel, color) {
  hidePopup();
  await guard(() => api(`items/${reader.id}/annotations`, { page: sel.page, rects: sel.rects, text: sel.text, color }));
  getSelection().removeAllRanges();
  await reader.reloadAnnotations();
}

bus.on('annotations', reader => { if (state.current?.id === reader.id) drawAnnots(state.current); });
bus.on('page', () => {});

bus.on('annotation-card', (reader, a, e) => {
  const comment = h('textarea', { rows: 3, placeholder: 'メモ' }); comment.value = a.comment || '';
  const save = () => guard(async () => { await api(`annotations/${a.id}`, { comment: comment.value }); a.comment = comment.value; reader.reloadAnnotations(); hideCard(); });
  bindCommit(comment, save);
  showCard(h('div.annotcard',
    h('blockquote', { style: { borderLeftColor: a.color } }, a.text),
    comment,
    h('div.row', state.colors.slice(0, 5).map(c => h('button.swatch', { style: { background: c }, on: { click: () => guard(async () => { await api(`annotations/${a.id}`, { color: c }); reader.reloadAnnotations(); hideCard(); }) } })),
      h('span.spacer'),
      h('button.btn.small', { title: '⌘/Ctrl+Enter · ⌘/Ctrl+S', on: { click: save } }, '保存'),
      h('button.btn.ghost.small', { on: { click: () => guard(async () => { await api(`annotations/${a.id}/delete`, {}); reader.reloadAnnotations(); hideCard(); }) } }, '削除'))),
    { left: e.clientX, right: e.clientX, top: e.clientY, bottom: e.clientY, width: 0 });
});

bus.on('link-card', async (reader, d, anchor) => {
  const matches = h('div');
  showCard(h('div.linkcard',
    h('div.muted.small', `リンク先 p.${d.page + 1}`),
    h('p.snip', d.snippet || '(テキストなし)'),
    matches,
    h('div.row', h('button.btn.small', { on: { click: () => { hideCard(); bus.emit('reader-jump', reader, d); } } }, `このPDF内の参照先へ移動（p.${d.page + 1}）`))), anchor);
  const found = await api('match', { text: d.snippet, exclude: reader.id }).catch(() => []);
  matches.replaceChildren(...found.map(it => libraryEntry(it)));
});

// The stored refs can come from Crossref in another order than the PDF numbering: when the entry printed in the
// PDF's reference list differs (or nothing is stored), show the printed text above them.
bus.on('cite-card', (reader, refs, anchor, labels, dest, printed) => {
  const jumpButton = to => h('button.btn.small', { on: { click: () => { hideCard(); bus.emit('reader-jump', reader, to); } } }, `このPDF内の参考文献欄へ移動（p.${to.page + 1}）`);
  const missing = h('p.muted', '対応する参考文献が見つかりません（参考文献タブを確認）。');
  const top = h('div'), stored = h('div', refs.length ? h('ol.refs', refs.map(r => refEntry(r, reader.item))) : missing), jump = h('div', dest ? jumpButton(dest) : null);
  showCard(h('div.citecard', h('div.muted.small', `引用 [${labels}]`), top, stored, jump), anchor);
  printed.then(found => {
    const shown = found.filter(p => !p.same);
    if (shown.length) {
      top.replaceChildren(h('div.muted.small', 'PDF の参考文献欄の記載'), h('ol.refs', shown.map(p => h('li', h('span.label', `[${p.label}]`), h('div.raw', p.text)))));
      if (refs.some(r => shown.some(p => p.label === r.label))) stored.prepend(h('div.muted.small', '参考文献タブの登録内容（PDF の記載と一致しません）'));
      else missing.remove();
    }
    if (!dest && found.length) jump.replaceChildren(jumpButton(found[0]));
  });
});

bus.on('open-word', (wordId, term) => { hideCard(); selectView('vocab', { wordId, term }); });
bus.on('vocab-card', (id, anchor) => { const v = vocab.list.find(x => x.id === id); if (v) showCard(vocabCard(state, v), anchor); });

bus.on('vocab-changed', list => {
  for (const t of state.tabs) t.reader?.setVocab(list);
  renderWordsPane($('.pane[data-p=words]'), state, state.current);
  updateCounts();
});

bus.on('library-changed', () => { state.authorList = null; loadItems(); refreshSide(); updateCounts(); });
bus.on('open', (id, page) => { hideCard(); openItem(id, page); });
bus.on('open-line', async (id, page, first, last) => {
  const tab = await openItem(id);
  if (tab?.reader) await tab.reader.goLines(page, first, last);
});
bus.on('show-pane', showPane);
bus.on('reader-graph', () => showPane('paper-graph'));
bus.on('view', v => selectView(v));
bus.on('need-consent', async (fn, provider = 'local') => {
  const destination = provider === 'cursor' ? 'Cursor Agent（Cursor および選択モデルの提供元）' : provider === 'claude' ? 'Anthropic（Claude Code）' : provider === 'codex' ? 'OpenAI（Codex / ChatGPTログイン）' : `${state.ai?.model} (${state.ai?.host})`;
  const ok = await confirmDialog('AIへの本文送信を許可しますか？', `選択した文章・論文本文を ${destination} に送信します。設定からいつでも取り消せます。`, '許可する');
  if (!ok) return;
  prefs.set(provider === 'local' ? 'ai-consent' : `ai-consent-${provider}`, true);
  if (typeof fn === 'function') fn();
});

// ---------------------------------------------------------------- help
function showHelp() {
  const body = $('#dlgBody'), dlg = $('#dlg');
  const section = (title, lines) => h('section.help-section', h('h3', title), h('ul', lines.map(line => h('li', line))));
  body.onkeydown = null; dlg.oncancel = null;
  body.replaceChildren(h('div.help-dialog',
    h('div.settings-heading', h('h2', 'Folio の使い方'), h('p', '論文を集めて、読んで、調べるための基本操作です。')),
    section('論文を探す・追加する', [
      '「PDFを追加」または「DOI / arXiv / URL」から追加できます。',
      '左の分野とタグは組み合わせて絞り込めます。選択中の項目をもう一度押すと、その条件を解除します。',
      '一覧の行をクリックすると情報を表示し、ダブルクリックすると PDF を開きます。']),
    section('一覧を整える', [
      '列見出しをドラッグして順番を変更できます。見出しの右端をドラッグすると幅を変更できます。',
      '⚙ 設定の「一覧の表示列」で不要な列を非表示にできます。PDF 列はファイルの有無を示します。']),
    section('論文を読む・調べる', [
      '情報パネルの「出版・所属を確認」は、OpenAlex にタイトルを送信して掲載先の候補・被引用数・著者の所属を調べます。',
      'PDF のツールバーにある「引用マップ」で、論文を開いたまま引用関係を確認できます。未所蔵や未照合の引用は表示されません。',
      'PDF 内の文章を選択し、⌘L / Ctrl+L を押すと AI チャットの文脈に追加できます。']),
    section('AI と設定', [
      'AI パネルの入力欄下で接続先を選びます。本文や会話は選んだ接続先に送信されます。',
      'AI の「履歴」から保存済みの会話を探せます。「新規」は現在の会話を消去します。',
      '⚙ 設定から画面テーマや PDF の反転表示を切り替えられます。']),
    section('キーボード操作', [
      'メモ・ノート・書誌の編集は ⌘/Ctrl+Enter または ⌘/Ctrl+S で保存できます。入力ダイアログも同じ操作で確定できます。',
      'AI の質問は Enter または ⌘/Ctrl+Enter で送信、Shift+Enter で改行。質問の編集は ⌘/Ctrl+Enter で再生成、Esc でキャンセルします。',
      'PDF 内を ⌘/Ctrl+F で検索し、⌘/Ctrl+G で次、Shift+⌘/Ctrl+G で前の結果へ移動できます。',
      'PDF 表示中（入力欄の外）は ⌘/Ctrl+＋・− で拡大縮小、⌘/Ctrl+0 で幅に合わせます。']),
    h('div.row.end', h('button.btn.primary', { type: 'button', on: { click: () => dlg.close() } }, '閉じる'))));
  dlg.showModal();
}

// ---------------------------------------------------------------- settings
async function settings() {
  const body = $('#dlgBody'), dlg = $('#dlg');
  const row = (key, title, description, def) => h('label.settings-row',
    h('span', h('strong', title), h('span.settings-description', description)),
    h('input', { type: 'checkbox', checked: prefs.get(key, def), on: { change: e => {
      prefs.set(key, e.target.checked);
      if (key === 'invert' || key === 'smooth') document.body.classList.toggle(key, e.target.checked);
    } } }));
  const s = await api('state');
  const theme = h('select', { 'aria-label': '画面テーマ', on: { change: e => {
    prefs.set('theme', e.target.value); applyTheme(e.target.value);
  } } }, h('option', { value: 'system' }, 'システムに合わせる'), h('option', { value: 'light' }, 'ライト'), h('option', { value: 'dark' }, 'ダーク'));
  theme.value = prefs.get('theme', 'system');
  const section = (title, ...content) => h('section.settings-section', h('h3', title), ...content);
  body.onkeydown = null; dlg.oncancel = null;
  body.replaceChildren(h('div.settings-dialog',
    h('div.settings-heading', h('h2', '設定'), h('p', '変更はすぐに保存されます。')),
    section('表示', h('label.settings-row', h('span', h('strong', '画面テーマ'), h('span.settings-description', 'Folio の表示色を選びます。')), theme),
      row('invert', 'PDF を反転表示', '論文ページの表示を暗くします。', false),
      row('smooth', 'なめらかな動き', '画面切り替えやマップの移動をアニメーション表示します。', smoothDefault())),
    section('一覧の表示列', h('p.settings-description', '列見出しをドラッグすると順番を変えられます。タイトルは常に表示します。'),
      h('div.column-settings', COLUMN_KEYS.filter(key => key !== 'title').map(key => h('label.column-choice',
        h('input', { type: 'checkbox', checked: !(prefs.get('item-hidden-columns', []) || []).includes(key), on: { change: e => {
          const hidden = new Set(prefs.get('item-hidden-columns', []) || []);
          e.target.checked ? hidden.delete(key) : hidden.add(key);
          prefs.set('item-hidden-columns', [...hidden]); applyColumns();
        } } }), COLUMN_LABELS[key])))),
    section('右サイドバーのタブ', h('p.settings-description', '表示するタブを選べます。タブ見出しをドラッグすると順番を変更できます。'),
      h('div.column-settings', PANE_DEFAULT.map(key => h('label.column-choice',
        h('input', { type: 'checkbox', checked: !(prefs.get('pane-hidden', []) || []).includes(key), on: { change: e => {
          const hidden = new Set(prefs.get('pane-hidden', []) || []);
          if (!e.target.checked && hidden.size >= PANE_DEFAULT.length - 1) { e.target.checked = true; toast('タブを1つ以上表示してください'); return; }
          e.target.checked ? hidden.delete(key) : hidden.add(key);
          prefs.set('pane-hidden', [...hidden]); applyPaneSettings();
        } } }), PANE_LABELS[key])))),
    section('確認', row('skip-trash-confirm', 'ゴミ箱への移動を確認しない', 'オフにすると移動前に確認します。', false)),
    section('表示設定を初期状態に戻す', h('p.settings-description', '一覧の列と右サイドバーのタブの表示・順番・列幅を初期状態に戻します。'),
      h('button.btn', { type: 'button', on: { click: async () => {
        dlg.close();
        if (await confirmDialog('表示設定を初期状態に戻しますか？', '一覧の列と右サイドバーのタブの表示・順番・列幅を初期状態に戻します。', '初期状態に戻す')) {
          for (const key of ['item-column-order', 'item-hidden-columns', 'colwidths', 'pane-order', 'pane-hidden']) prefs.set(key, null);
          $$('#items th').forEach(t => t.style.width = ''); $('#items').style.width = '';
          applyColumns(); applyPaneSettings(); toast('表示設定を初期状態に戻しました', 'ok');
        }
        settings();
      } } }, '表示設定を初期状態に戻す')),
    section('AI への送信',
      row('ai-consent', 'ローカル AI', s.ai.enabled ? `${s.ai.model} @ ${s.ai.host} に本文を送信` : '接続先が設定されていません', false),
      row('ai-consent-codex', 'OpenAI（Codex）', 'OpenAI に本文を送信', false),
      row('ai-consent-claude', 'Anthropic（Claude Code）', 'Anthropic に本文を送信', false),
      row('ai-consent-cursor', 'Cursor Agent', 'Cursor と選択モデルの提供元に本文を送信', false)),
    section('ライブラリ', row('lookup', '書誌情報を自動取得', '取り込み時に DOI・arXiv ID を Crossref または arXiv に送信します。どちらも無い PDF は題名を OpenAlex に送って探します。', true),
      h('div.settings-library', h('span', '保存先'), h('code', s.data), h('span', `${s.counts.items} 件の論文 · ${s.counts.vocab} 語`))),
    h('div.row.end', h('button.btn.primary', { type: 'button', on: { click: () => dlg.close() } }, '閉じる'))));
  dlg.showModal();
}

// ---------------------------------------------------------------- chrome bindings
function bindColumnResize() {
  // ヘッダーの右端をドラッグして列幅を横にずらす。二重クリックで全列リセット。幅は保存する。
  const table = $('#items');
  const ths = $$('#items th');
  for (const th of ths) {
    const key = th.dataset.sort || th.dataset.column; th.dataset.column = key; th.draggable = true;
    th.title = (th.title ? th.title + ' · ' : '') + '見出しをドラッグして列を移動';
    th.addEventListener('dragstart', e => { e.dataTransfer.setData('application/x-folio-column', key); e.dataTransfer.effectAllowed = 'move'; th.classList.add('column-dragging'); });
    th.addEventListener('dragend', () => th.classList.remove('column-dragging'));
    th.addEventListener('dragover', e => { if (e.dataTransfer.types.includes('application/x-folio-column')) { e.preventDefault(); e.dataTransfer.dropEffect = 'move'; } });
    th.addEventListener('drop', e => { const from = e.dataTransfer.getData('application/x-folio-column'); if (!COLUMN_KEYS.includes(from) || from === key) return; e.preventDefault(); e.stopPropagation(); const order = columnOrder().filter(k => k !== from); order.splice(order.indexOf(key), 0, from); prefs.set('item-column-order', order); applyColumns(); });
  }
  applyColumns();
  const keyOf = th => th.dataset.sort || 'file';
  const currentWidths = () => Object.fromEntries(ths.map(t => [keyOf(t), Math.round(t.getBoundingClientRect().width)]));
  const apply = w => {
    const sum = ths.reduce((total, t) => total + (w[keyOf(t)] || 0), 0);
    for (const t of ths) { const v = w[keyOf(t)]; if (v && sum) t.style.width = (100 * v / sum) + '%'; }
    table.style.width = '100%';
  };
  const saved = prefs.get('colwidths', null);
  if (saved) apply(Object.assign(currentWidths(), saved));
  for (const th of ths) {
    if (!th.dataset.sort) continue; // 📄列は固定幅
    const grip = h('span.colgrip', { title: 'ドラッグで列幅を変更（ダブルクリックでリセット）' });
    th.append(grip);
    grip.addEventListener('click', e => e.stopPropagation());
    grip.addEventListener('dblclick', e => {
      e.stopPropagation();
      prefs.set('colwidths', null);
      for (const t of ths) t.style.width = '';
      table.style.width = '';
    });
    grip.addEventListener('pointerdown', e => {
      e.preventDefault(); e.stopPropagation();
      grip.setPointerCapture(e.pointerId);
      const widths = Object.assign(currentWidths(), prefs.get('colwidths', null) || {});
      apply(widths);
      const total = Object.values(widths).reduce((a, b) => a + b, 0);
      const startX = e.clientX, startW = widths[keyOf(th)];
      const move = ev => {
        const w = Math.max(50, startW + ev.clientX - startX);
        apply({ ...widths, [keyOf(th)]: w });
      };
      const up = () => {
        grip.removeEventListener('pointermove', move);
        widths[keyOf(th)] = Math.round(th.getBoundingClientRect().width);
        prefs.set('colwidths', widths);
      };
      grip.addEventListener('pointermove', move);
      grip.addEventListener('pointerup', up, { once: true });
    });
  }
}

function bindChrome() {
  $('#importFiles').addEventListener('change', e => { importFiles(e.target.files); e.target.value = ''; });
  $('#addId').onclick = () => addIdentifier();
  $('#addSummary').onclick = () => withConsent(() => addIdentifier('', true));
  $('#settings').onclick = settings;
  $('#help').onclick = showHelp;
  $('#toggleSide').onclick = () => { document.body.classList.toggle('noside'); prefs.set('noside', document.body.classList.contains('noside')); state.reader?.layout(); };
  $('#splitGraph').onclick = () => { document.body.classList.toggle('split'); prefs.set('split', document.body.classList.contains('split')); showTab('library'); syncSplit(); };
  $('#togglePanel').onclick = () => { if (document.body.classList.toggle('nopanel')) ai.cancelVoice(); prefs.set('nopanel', document.body.classList.contains('nopanel')); state.reader?.layout(); };
  $$('#views li').forEach(li => li.onclick = () => selectView(li.dataset.view));
  $('[data-tab=library]').onclick = () => showTab('library');
  $$('#items th[data-sort]').forEach(th => th.onclick = () => { const k = th.dataset.sort; state.sort = [k, state.sort[0] === k ? -state.sort[1] : (k === 'added' ? -1 : 1)]; prefs.set('sort', state.sort); drawTable(); });
  bindColumnResize();
  $$('.ptabs button').forEach(b => b.onclick = () => {
    showPane(b.dataset.p);
    if (b.dataset.p === 'web') $('#webQuery').focus();
  });
  bindWebSearch();
  bindPaneReorder(); applyPaneSettings();
  showPane(prefs.get('pane', 'info'));
  $('#q').addEventListener('input', debounce(() => { const query = $('#q').value.trim(); if (['vocab', 'graph', 'people', 'venues', 'wanted'].includes(state.view)) selectView('all'); state.query = query; $('#q').value = query; if (state.active !== 'library') showTab('library'); loadItems(); }, 250));
  $('#authorFilter').addEventListener('input', debounce(drawAuthors, 150));
  $('#selectAllItems').onclick = () => {
    state.selected = new Set(state.items.map(item => item.id));
    $$('#items tbody tr').forEach(tr => tr.classList.toggle('sel', state.selected.has(+tr.dataset.id)));
    updateBulkSelection();
  };
  $('#clearSelection').onclick = () => { state.selected.clear(); $$('#items tbody tr.sel').forEach(tr => tr.classList.remove('sel')); updateBulkSelection(); };
  $('#bulkTrash').onclick = () => { if (state.selected.size) trash([...state.selected], state.view !== 'trash'); };
  $('#exportBib').onclick = () => guard(async () => {
    const ids = state.selected.size ? [...state.selected] : state.items.map(i => i.id);
    download(await api('bibtex?ids=' + ids.join(',')), 'library.bib', 'text/plain');
  });

  // Resize the left sidebar while preserving room for the center and right pane.
  const sideResize = $('#side-resizer');
  const resizeSide = width => {
    const panel = $('#panel').getBoundingClientRect().width;
    const max = Math.max(180, Math.min(600, window.innerWidth * .38, window.innerWidth - panel - 245));
    $('#side').style.width = Math.max(180, Math.min(max, width)) + 'px';
  };
  sideResize.addEventListener('pointerdown', e => {
    if (e.button !== 0) return;
    e.preventDefault(); document.body.classList.add('resizing-side'); sideResize.setPointerCapture(e.pointerId);
    const move = ev => resizeSide(ev.clientX - $('#body').getBoundingClientRect().left);
    const done = () => { sideResize.removeEventListener('pointermove', move); document.body.classList.remove('resizing-side'); prefs.set('side-width', parseFloat($('#side').style.width)); };
    sideResize.addEventListener('pointermove', move);
    sideResize.addEventListener('pointerup', done, { once: true });
    sideResize.addEventListener('pointercancel', done, { once: true });
  });
  sideResize.addEventListener('keydown', e => {
    if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
    e.preventDefault(); resizeSide($('#side').getBoundingClientRect().width + (e.key === 'ArrowRight' ? 20 : -20));
    prefs.set('side-width', parseFloat($('#side').style.width));
  });

  // resizable panel
  const rz = $('#resizer');
  rz.addEventListener('pointerdown', e => {
    rz.setPointerCapture(e.pointerId);
    const move = ev => {
      const side = getComputedStyle($('#side')).position === 'fixed' ? 0 : $('#side').getBoundingClientRect().width;
      const narrow = window.innerWidth <= 900;
      const min = narrow ? 180 : 280;
      const max = Math.max(min, Math.min(900, window.innerWidth * (narrow ? .6 : .7), window.innerWidth - side - (narrow ? 160 : 245)));
      const w = Math.max(min, Math.min(max, window.innerWidth - ev.clientX));
      $('#panel').style.width = w + 'px';
    };
    const up = () => { rz.removeEventListener('pointermove', move); prefs.set(prefs.get('pane', 'info') === 'ai' ? 'ai-panel-width' : 'panel', parseInt($('#panel').style.width)); state.reader?.layout(); };
    rz.addEventListener('pointermove', move); rz.addEventListener('pointerup', up, { once: true });
  });

  // drag & drop import
  let depth = 0;
  // The right box (only when the local AI is configured) keeps just the summary; the pointer's side decides.
  const keepBox = $('#dropzone .drop-keep'), summaryBox = $('#dropzone .drop-summary');
  const toSummary = e => !$('#dropzone').hidden && !summaryBox.hidden && e.clientX >= summaryBox.getBoundingClientRect().left - 12;
  // 取得待ちの画面では行に落とすので、全体の受け口は出さない
  window.addEventListener('dragenter', e => { if ([...e.dataTransfer.types].includes('Files') && $('#wantedView').hidden) { depth++; summaryBox.hidden = !state.ai?.enabled; $('#dropzone').hidden = false; } });
  window.addEventListener('dragleave', () => { if (--depth <= 0) { depth = 0; $('#dropzone').hidden = true; } });
  window.addEventListener('dragover', e => {
    if (![...e.dataTransfer.types].includes('Files')) return;
    e.preventDefault(); const s = toSummary(e); keepBox.classList.toggle('on', !s); summaryBox.classList.toggle('on', s);
  });
  window.addEventListener('drop', e => {
    if (!e.dataTransfer.files.length) return;
    e.preventDefault();
    if (!$('#wantedView').hidden) return toast('取り込む論文の行の上に落としてください', 'info');
    const files = [...e.dataTransfer.files], summary = toSummary(e);
    depth = 0; $('#dropzone').hidden = true;
    if (summary) withConsent(() => importFiles(files, true)); else importFiles(files);
  });

  document.addEventListener('mousedown', e => {
    if (!e.target.closest('#popup')) hidePopup();
    if (!$('#dlg').open && !e.target.closest('#card') && !e.target.closest('.cite,.link,mark.vw')) hideCard();
  });
  document.addEventListener('keydown', e => {
    if (e.defaultPrevented || e.isComposing || e.keyCode === 229) return;
    const mod = e.metaKey || e.ctrlKey, typing = /INPUT|TEXTAREA|SELECT/.test(document.activeElement?.tagName) || document.activeElement?.isContentEditable;
    if (!$('#dlg').open && mod && e.key.toLowerCase() === 's' && state.current && !typing) {
      e.preventDefault();
      const note = $('.pane[data-p=notes] textarea.note');
      note?.dispatchEvent(new KeyboardEvent('keydown', { key: 's', metaKey: e.metaKey, ctrlKey: e.ctrlKey, bubbles: true }));
    } else if (!$('#dlg').open && mod && e.key.toLowerCase() === 'g' && state.reader && (!typing || document.activeElement === state.reader.findInput)) {
      e.preventDefault(); state.reader.findNext(e.shiftKey);
    } else if (!$('#dlg').open && mod && !e.altKey && !typing && state.reader && ['+', '=', '-', '0'].includes(e.key)) {
      e.preventDefault();
      const reader = state.reader;
      reader.setZoom(e.key === '0' ? 'fit' : reader.scale() * (e.key === '-' ? 1 / 1.2 : 1.2));
    } else if (mod && e.key.toLowerCase() === 'l') {
      e.preventDefault();
      const sel = state.reader?.selection();
      if (sel) ai.addSelection(sel);
      showPane('ai'); ai.input.focus(); hidePopup();
    } else if (mod && e.key.toLowerCase() === 'f' && state.reader) { e.preventDefault(); state.reader.findInput.focus(); state.reader.findInput.select(); }
    else if (mod && e.key.toLowerCase() === 'w' && state.reader) { e.preventDefault(); closeTab(state.active); }
    else if (e.key === 'Escape') { hidePopup(); hideCard(); state.reader?.hideReferencePreview(); }
    else if (!typing && state.active === 'library' && (e.key === 'Delete' || e.key === 'Backspace') && state.selected.size && state.view !== 'trash') trash([...state.selected], true);
    else if (!typing && state.active === 'library' && e.key === 'Enter' && state.selected.size === 1) openItem([...state.selected][0]);
  });
}

boot().catch(e => toast(e.message, 'error', 10000));
