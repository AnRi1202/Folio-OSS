// Trancy-style vocabulary: save words with their sentence, AI meaning in context, spaced review.
import { h, api, bus, prefs, toast, guard, download, confirmDialog, fmtDate } from './util.js';

export const vocab = { list: [] };

export async function reloadVocab() {
  vocab.list = await api('vocab').catch(() => []);
  bus.emit('vocab-changed', vocab.list);
  return vocab.list;
}

function highlight(context, term) {
  const i = context.toLowerCase().indexOf(term.toLowerCase());
  if (i < 0) return context;
  return [context.slice(0, i), h('b', context.slice(i, i + term.length)), context.slice(i + term.length)];
}

// 単語帳から外す（確認つき）。語の下線は vocab-changed で消える。
export async function removeWord(v) {
  if (!await confirmDialog('保存を解除', `「${v.term}」を単語帳から外します。`, '解除')) return false;
  await guard(() => api(`vocab/${v.id}/delete`, {}).then(reloadVocab));
  toast(`「${v.term}」の保存を解除しました`, 'ok');
  bus.emit('close-card');
  return true;
}

const canAI = state => state.ai?.enabled && prefs.get('ai-consent', false);

export async function saveWord(state, { term, context, item_id, page, meaning = '', detail = '', color }) {
  const r = await api('vocab', { term, context, item_id, page, meaning, detail, color });
  if (!meaning && canAI(state)) api(`vocab/${r.id}/explain`, { consent: true }).then(reloadVocab).catch(e => toast('意味の取得に失敗: ' + e.message, 'error'));
  await reloadVocab();
  toast(r.created ? `「${term}」を単語帳に保存しました` : `「${term}」は保存済みです（文脈を更新）`, 'ok', 6000, () => bus.emit('open-word', r.id, term));
  return r.id;
}

function wordSaveControls(state, sel, item, term, getDefinition) {
  const colors = state.colors.slice(0, 5);
  const existing = vocab.list.find(v => v.term.toLowerCase() === term.toLowerCase());
  let color = existing?.color || colors[0];
  const swatches = colors.map(c => h('button.swatch', { type: 'button', title: c,
    style: { backgroundColor: c }, 'aria-label': '単語の色 ' + c, 'aria-pressed': String(c === color),
    on: { click: () => {
      color = c;
      swatches.forEach((button, i) => button.setAttribute('aria-pressed', String(colors[i] === c)));
    } },
  }));
  const save = h('button.btn.primary.small', { type: 'button', on: { click: async () => {
    save.disabled = true;
    try {
      const id = await guard(() => saveWord(state, { term, context: sel.context, item_id: item?.id,
        page: sel.page, color, ...getDefinition?.() }));
      if (id && save.isConnected) bus.emit('close-card');
    } finally { save.disabled = false; }
  } } }, '単語帳に保存');
  return h('div.row', h('span.small', 'マーカー'), h('div.colors', swatches), save);
}

export function wordSaveCard(state, sel, item) {
  const term = sel.text.slice(0, 300);
  return h('div.wordcard', h('div.term', term), wordSaveControls(state, sel, item, term));
}

// Floating lookup card (not yet saved) — meaning first, save on demand.
export function lookupCard(state, sel, item) {
  const term = sel.text.slice(0, 120);
  const meaning = h('div.meaning', canAI(state) ? '意味を調べています…' : 'AI未設定のため意味は手入力してください。');
  const detail = h('div.detail.muted');
  const found = vocab.list.find(v => v.term.toLowerCase() === term.toLowerCase());
  let result = found ? { meaning: found.meaning, detail: found.detail } : null;
  if (found) { meaning.textContent = found.meaning || '（意味未登録）'; detail.textContent = found.detail; }
  else if (canAI(state)) api('define', { term, context: sel.context, item_id: item?.id, consent: true }).then(r => { result = r; meaning.textContent = r.meaning; detail.textContent = r.detail; }).catch(e => { meaning.textContent = '取得失敗: ' + e.message; });
  return h('div.wordcard',
    h('div.term', term),
    meaning, detail,
    h('blockquote', highlight(sel.context, term)),
    h('div.row', found ? [h('span.muted', '保存済み'), h('button.btn.ghost.small', { on: { click: () => removeWord(found) } }, '保存を解除')] : wordSaveControls(state, sel, item, term, () => result)));
}

export function vocabCard(state, v) {
  return h('div.wordcard',
    h('div.term', v.term),
    h('div.meaning', v.meaning || '（意味未登録）'),
    v.detail ? h('div.detail.muted', v.detail) : null,
    v.context ? h('blockquote', highlight(v.context, v.term)) : null,
    h('div.row', v.item_id ? h('button.btn.ghost.small', { on: { click: () => bus.emit('open', v.item_id, v.page ?? 0) } }, `出典 p.${(v.page ?? 0) + 1}`) : null,
      h('button.btn.ghost.small', { on: { click: () => { bus.emit('close-card'); bus.emit('open-word', v.id, v.term); } } }, '単語帳を開く'),
      h('button.btn.ghost.small', { on: { click: () => removeWord(v) } }, '保存を解除')));
}

// Small per-paper list for the side panel
export function renderWordsPane(root, state, item) {
  root.replaceChildren();
  if (!item) { root.append(h('p.muted', 'アイテムを選択してください。')); return; }
  const mine = vocab.list.filter(v => v.item_id === item.id);
  root.append(h('p.hint', 'PDF上の語句を選択 →「保存」で単語帳へ。保存した語は全ての論文で下線表示されます。'));
  if (!mine.length) root.append(h('p.muted', 'この論文から保存した単語はまだありません。'));
  for (const v of mine) root.append(h('div.wordrow', { on: { click: () => bus.emit('open', item.id, v.page ?? 0) } }, h('b', v.term), h('span', v.meaning || '…'), h('small.muted', `p.${(v.page ?? 0) + 1}`),
      h('button.btn.ghost.small', { title: '単語帳から外す', on: { click: e => { e.stopPropagation(); removeWord(v); } } }, '解除')));
}

// Full-page vocabulary view with review mode
export function renderVocabView(root, state) {
  let query = '', mode = 'list';
  let drawVersion = 0;
  const draw = async (targetId = null, term = '') => {
    const version = ++drawVersion;
    if (targetId) {
      mode = 'list';
      query = vocab.list.some(v => v.id === targetId) ? '' : term;
    }
    const list = query ? await api('vocab?q=' + encodeURIComponent(query)) : vocab.list;
    if (version !== drawVersion || mode !== 'list') return;
    root.replaceChildren();
    const due = vocab.list.filter(v => v.due <= Date.now() / 1000);
    root.append(h('div.toolbar', h('h2', '単語帳'), h('span.muted', `${vocab.list.length}語`),
      h('span.spacer'),
      h('input.small', { type: 'search', placeholder: '単語・意味・文脈を検索', value: query, on: { change: e => { query = e.target.value; draw(); } } }),
      h('button.btn.primary', { disabled: !due.length, on: { click: () => { mode = 'review'; review(due); } } }, `復習する (${due.length})`),
      h('button.btn', { on: { click: () => guard(async () => download(await api('vocab/export'), 'vocabulary.tsv', 'text/tab-separated-values')) } }, 'TSV書き出し (Anki)')));
    if (!list.length) { root.append(h('div.empty', h('b', '単語帳は空です'), h('p', 'PDFを読みながら語句を選択し「保存」を押すと、文脈ごと保存されます。'))); return; }
    const grid = h('div.vocabgrid');
    for (const v of list) grid.append(vocabEntry(v, draw));
    root.append(grid);
    if (targetId) {
      const entry = grid.querySelector('[data-word-id="' + targetId + '"]');
      if (entry) { entry.focus({ preventScroll: true }); entry.scrollIntoView({ block: 'center' }); }
    }
  };
  const vocabEntry = (v, redraw) => {
    const meaning = h('div.meaning', { contentEditable: 'true', title: 'クリックして編集', on: { blur: e => { if (e.target.textContent !== v.meaning) guard(() => api(`vocab/${v.id}`, { meaning: e.target.textContent }).then(reloadVocab)); } } }, v.meaning || '');
    meaning.dataset.placeholder = '意味を入力';
    return h('div.vcard', { tabIndex: -1, dataset: { wordId: v.id }, style: v.color ? { borderLeft: '4px solid ' + v.color } : null },
      h('div.row', h('span.term', v.term), h('span.spacer'), h('small.muted', `Lv.${v.level}`)),
      meaning,
      v.detail ? h('div.detail.muted', v.detail) : null,
      v.context ? h('blockquote', highlight(v.context, v.term)) : null,
      h('div.row.small',
        v.item_id ? h('a.src', { on: { click: () => bus.emit('open', v.item_id, v.page ?? 0) } }, `${(v.source || '').slice(0, 40)} p.${(v.page ?? 0) + 1}`) : h('span.muted', '出典なし'),
        h('span.spacer'), h('small.muted', fmtDate(v.created)),
        canAI(state) ? h('button.btn.ghost.small', { on: { click: () => guard(() => api(`vocab/${v.id}/explain`, { consent: true }).then(reloadVocab).then(() => redraw())) } }, 'AIで意味') : null,
        h('button.btn.ghost.small', { on: { click: async () => { if (await removeWord(v)) redraw(); } } }, '保存を解除')));
  };
  const review = queue => {
    if (!queue.length) { mode = 'list'; toast('今日の復習は完了です', 'ok'); return draw(); }
    const v = queue[0];
    root.replaceChildren();
    const answer = h('div.answer', { hidden: true }, h('div.meaning', v.meaning || '（意味未登録）'), v.detail ? h('div.detail.muted', v.detail) : null);
    const grade = g => guard(async () => { await api(`vocab/${v.id}/review`, { grade: g }); await reloadVocab(); review(g === 'again' ? [...queue.slice(1), v] : queue.slice(1)); });
    const buttons = h('div.row.center', { hidden: true },
      h('button.btn', { on: { click: () => grade('again') } }, 'もう一度'), h('button.btn', { on: { click: () => grade('hard') } }, '難しい'), h('button.btn.primary', { on: { click: () => grade('good') } }, '覚えた'));
    const show = h('button.btn.primary', { on: { click: () => { answer.hidden = false; buttons.hidden = false; show.hidden = true; } } }, '答えを見る');
    root.append(h('div.toolbar', h('h2', '復習'), h('span.muted', `残り ${queue.length}`), h('span.spacer'), h('button.btn', { on: { click: () => { mode = 'list'; draw(); } } }, '終了')),
      h('div.review', h('div.term.big', v.term), v.context ? h('blockquote', highlight(v.context, v.term)) : null, answer, show, buttons));
  };
  bus.on('vocab-changed', () => { if (mode === 'list' && root.isConnected && !root.hidden) draw(); });
  return draw;
}
