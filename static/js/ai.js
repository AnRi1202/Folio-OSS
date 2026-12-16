// Cursor-style AI side panel: selection chips (⌘L), whole-paper context, library-wide search, streaming.
import { h, manualArticle, uiIcon, api, bus, prefs, toast, setMarkdown, download, TOKEN, spinner, bindCommit } from './util.js';

const QUICK = [
  ['要約', 'この論文の要点を、目的・手法・結果・限界に分けて要約してください。'],
  ['新規性', 'この論文の新規性と先行研究との違いを説明してください。'],
  ['手法', '提案手法の仕組みを順を追って説明してください。'],
  ['実験条件', '実験・測定条件（プロセス、電源電圧、周波数、データセット等）と主要な数値結果を表にしてください。'],
  ['限界', 'この研究の限界や未解決の課題、追試で注意すべき点を挙げてください。'],
];

function historyTime(value) {
  if (!Number.isFinite(value) || value <= 0) return '日時不明';
  const seconds = Math.max(0, Math.floor(Date.now() / 1000 - value));
  if (seconds < 60) return 'たった今';
  if (seconds < 3600) return `${Math.floor(seconds / 60)}分前`;
  if (seconds < 86400) return `${Math.floor(seconds / 3600)}時間前`;
  if (seconds < 604800) return `${Math.floor(seconds / 86400)}日前`;
  return new Date(value * 1000).toLocaleDateString('ja-JP');
}

// A pasted screenshot as a data URL: at most 2000 px on the long side, PNG (JPEG when the PNG would be over 3 MB).
async function pastedImage(file) {
  const bitmap = await createImageBitmap(file);
  const scale = Math.min(1, 2000 / Math.max(bitmap.width, bitmap.height));
  const canvas = h('canvas', { width: Math.round(bitmap.width * scale), height: Math.round(bitmap.height * scale) });
  const ctx = canvas.getContext('2d');
  ctx.fillStyle = '#fff'; ctx.fillRect(0, 0, canvas.width, canvas.height);  // JPEG has no transparency
  ctx.drawImage(bitmap, 0, 0, canvas.width, canvas.height); bitmap.close();
  const encode = (type, quality) => new Promise(resolve => canvas.toBlob(resolve, type, quality));
  let blob = await encode('image/png');
  if (!blob || blob.size > 3e6) blob = await encode('image/jpeg', 0.9);
  if (!blob) throw Error('画像を変換できませんでした');
  return new Promise((resolve, reject) => { const reader = new FileReader(); reader.onload = () => resolve(reader.result); reader.onerror = () => reject(reader.error); reader.readAsDataURL(blob); });
}

// A conversation is independent of the open paper; every message records the paper it referred to (item_id, null = none).
const blankConversation = () => ({ id: null, messages: [], titles: {} });
const toConversation = data => ({ id: data.id, messages: data.messages, titles: Object.fromEntries(data.items.map(i => [i.id, i.title])) });
const isBlank = conv => conv.id == null && !conv.messages.length;

export class AIPanel {
  constructor(root, state) {
    this.root = root; this.state = state; this.tabScroll = new WeakMap();
    this.item = null; this.conv = blankConversation(); this.tabs = [this.conv]; this.chatRevision = 0; this.chips = []; this.controller = null; this.jobs = new Map(); this.sources = []; this.stick = true;
    this.render(); this.renderLog();
    this.loading = this.restore();
  }

  get enabled() { return this.provider?.value === 'local' ? this.state.ai?.enabled : this.state.ai?.[`${this.provider?.value}_enabled`]; }

  get messages() { return this.conv.messages; }

  // Earlier versions kept the paper-less chat only in this browser: move it to the server once, then reopen the last conversation.
  async restore() {
    const legacy = prefs.get('ai-library-chat', []);
    if (!prefs.get('ai-library-chat-migrated', false) && Array.isArray(legacy) && legacy.some(m => m.role === 'user')) {
      try { await api('conversations', { messages: legacy.map(m => ({ ...m, item_id: null })), modified: prefs.get('ai-library-chat-modified', null) }); prefs.set('ai-library-chat-migrated', true); }
      catch { toast('以前のライブラリ全体の会話を移行できませんでした', 'error'); }
    }
    // reopen the previous session's tabs, then its active one
    const last = prefs.get('ai-conversation', null), saved = prefs.get('ai-tabs', null);
    const ids = Array.isArray(saved) ? saved : last != null ? [last] : [];
    if (!ids.length || !isBlank(this.conv)) return;
    const revision = this.chatRevision;
    const convs = (await Promise.all(ids.map(id => api(`conversations/${id}`).then(toConversation, () => null)))).filter(Boolean);
    if (revision !== this.chatRevision || !isBlank(this.conv) || this.tabs.length > 1) return;
    if (!convs.length) { prefs.set('ai-conversation', null); prefs.set('ai-tabs', []); return; }
    this.tabs = convs;
    this.openConversation(convs.find(c => c.id === last) || convs[0]);
  }

  // Switching papers keeps the conversation open; only the reference for the next question changes.
  setItem(item) {
    if (this.item?.id !== item?.id) { this.chips = []; this.renderChips(); }
    this.item = item;
    this.docToggle.disabled = !item?.has_file;
    for (const btn of this.quickBtns) btn.disabled = !item?.has_file;
    this.title.textContent = `参照: ${this.contextTitle(item?.id ?? null)}`;
    this.renderRef();
  }

  contextTitle(id, snapshot = '') {
    if (id == null) return 'ライブラリ全体';
    return (id === this.item?.id && this.item.title) || this.conv.titles[id] || snapshot || `#${id}`;
  }

  // Tell the user when the next question will refer to a different paper than the previous one.
  renderRef() {
    const last = this.messages.findLast(m => m.role === 'user'), now = this.item?.id ?? null;
    const changed = !!last && (last.item_id ?? null) !== now;
    this.refNote.hidden = !changed;
    if (!changed) return;
    const back = last.item_id ?? null;
    this.refNote.replaceChildren(`参照する論文が変わりました。次の質問は「${this.contextTitle(now)}」を参照します（直前の質問は「${this.contextTitle(back, last.item_title)}」）。`,
      back == null ? '' : h('button.btn.tiny', { type: 'button', on: { click: () => bus.emit('open', back) } }, '直前の論文に戻る'));
  }

  // A conversation not yet in a tab opens in a new tab next to the current one (or in place of an empty one).
  openConversation(conv) {
    if (this.log.clientHeight) this.tabScroll.set(this.conv, { top: this.log.scrollTop, stick: this.stick });
    if (!this.tabs.includes(conv)) {
      const i = this.tabs.indexOf(this.conv);
      if (i >= 0 && isBlank(this.conv) && !this.jobs.has(this.conv)) this.tabs[i] = conv; else this.tabs.splice(i + 1, 0, conv);
    }
    this.cancelVoice();
    this.conv = conv; this.historyIndex = null;
    const job = this.jobs.get(conv);
    this.controller = job?.controller || null; this.sendBtn.textContent = job ? '停止' : '送信';
    prefs.set('ai-conversation', conv.id);
    this.saveTabs(); this.renderTabs(); this.renderLog();
    const position = this.tabScroll.get(conv);
    if (position) {
      this.stick = position.stick;
      this.log.scrollTop = position.stick ? this.log.scrollHeight : position.top;
      this.logWrap.classList.toggle('unstuck', !this.stick);
    }
  }

  // Closing a tab keeps the conversation in the history; a reply in progress keeps generating and is saved.
  closeTab(conv) {
    const i = this.tabs.indexOf(conv); if (i < 0) return;
    this.tabs.splice(i, 1);
    if (!this.tabs.length) this.tabs.push(blankConversation());
    if (conv !== this.conv) { this.saveTabs(); this.renderTabs(); return; }
    ++this.chatRevision; this.chips = []; this.renderChips();
    this.openConversation(this.tabs[Math.min(i, this.tabs.length - 1)]);
  }

  saveTabs() { prefs.set('ai-tabs', this.tabs.map(c => c.id).filter(id => id != null)); }

  renderTabs() {
    this.tabBar.replaceChildren(...this.tabs.map(conv => {
      const q = conv.messages.find(m => m.role === 'user')?.content || '';
      return h('div.ai-tab', { 'aria-current': conv === this.conv ? 'true' : null, title: q || '新しい会話' },
        h('button.ai-tab-open', { type: 'button', on: { click: () => { if (conv !== this.conv) { ++this.chatRevision; this.chips = []; this.renderChips(); this.openConversation(conv); } } } },
          this.jobs.has(conv) ? spinner() : null, h('span.ai-tab-label', q ? q.slice(0, 24) : '新しい会話')),
        h('button.x', { type: 'button', title: 'タブを閉じる（会話は履歴に残ります）', 'aria-label': 'タブを閉じる', on: { click: () => this.closeTab(conv) } }, '×'));
    }), h('button.btn.ghost.small.ai-tab-add', { type: 'button', title: '新しいタブ', 'aria-label': '新しいタブ', on: { click: () => this.newConversation() } }, uiIcon('plus')));
  }

  loadConversation(id) {
    const open = this.tabs.find(c => c.id === id) || [...this.jobs.keys()].find(c => c.id === id);
    if (open) { this.openConversation(open); return Promise.resolve(); }
    const revision = ++this.chatRevision;
    return this.loading = api(`conversations/${id}`).then(data => {
      if (revision === this.chatRevision) this.openConversation(toConversation(data));
    }).catch(() => toast('会話を読み込めませんでした', 'error'));
  }

  render() {
    this.title = h('div.ai-title.muted');
    this.provider = h('select', { 'aria-label': 'AI接続先', on: { change: () => { prefs.set('ai-provider', this.provider.value); this.updateNote(); bus.emit('ai-provider-change', this.provider.value); } } },
      h('option', { value: 'local' }, 'ローカル'), h('option', { value: 'codex' }, 'OpenAI（Codex）'), h('option', { value: 'claude' }, 'Anthropic（Claude Code）'), h('option', { value: 'cursor' }, 'Cursor Agent'));
    this.provider.value = prefs.get('ai-provider', 'local');
    this.webToggle = h('input', { type: 'checkbox', checked: prefs.get('ai-auto-web', true), on: { change: () => {
      prefs.set('ai-auto-web', this.webToggle.checked); this.updateNote();
    } } });
    this.docToggle = h('input', { type: 'checkbox', checked: prefs.get('ai-doc', true), on: { change: () => prefs.set('ai-doc', this.docToggle.checked) } });
    // Switching this mid-conversation makes the gateway read the paper again once (its prompt cache depends on it).
    this.thinkToggle = h('input', { type: 'checkbox', checked: prefs.get('ai-thinking', true), on: { change: () => prefs.set('ai-thinking', this.thinkToggle.checked) } });
    this.libToggle = h('input', { type: 'checkbox', on: { change: () => this.input.placeholder = this.libToggle.checked ? 'ライブラリ全体から探して答えます…' : '質問（Enterで送信 / Shift+Enterで改行 / スクショは貼り付け）' } });
    this.images = []; this.chipBox = h('div.chips.ctx');
    this.log = h('div.log', { on: {
      scroll: () => { this.stick = this.atBottom(); this.logWrap.classList.toggle('unstuck', !this.stick); },
      // scroll イベントは遅延するため、ホイール上方向は同期で追従解除（生成中の rAF との競合防止）
      wheel: e => { if (e.deltaY < 0) { this.stick = false; this.logWrap.classList.add('unstuck'); } },
      touchmove: () => { if (!this.atBottom()) { this.stick = false; this.logWrap.classList.add('unstuck'); } },
    } });
    this.logWrap = h('div.log-wrap', this.log, h('button.btn.ghost.small.jump-latest', { title: '生成中の最新位置へ戻る', on: { click: () => this.toBottom() } }, uiIcon('down'), '最新'));
    this.input = h('textarea.ask', { rows: 3, placeholder: '質問（Enterで送信 / Shift+Enterで改行 / スクショは貼り付け）', on: { keydown: e => this.inputKeydown(e), input: () => { this.historyIndex = null; }, paste: e => this.paste(e) } });
    this.voiceButton = h('button.btn.small', { type: 'button', 'aria-pressed': 'false',
      title: '日本語で音声入力',
      on: { click: () => this.toggleVoice() } }, '音声入力');
    this.voiceStatus = h('p.hint.voice-status', { role: 'status', hidden: true });
    document.addEventListener('visibilitychange', () => { if (document.hidden) this.cancelVoice(); });
    this.sendBtn = h('button.btn.primary', { on: { click: () => this.controller ? this.stop() : this.send() } }, '送信');
    this.quickBtns = [...QUICK.map(([label, q]) => h('button.btn.ghost.small', { on: { click: () => this.send(q) } }, label)),
      h('button.btn.ghost.small', { title: '新しいタブで 1 ページずつ日本語に訳します（停止で中断）', on: { click: () => this.translateAll() } }, '全文翻訳')];
    this.tabBar = h('div.ai-tabs', { role: 'group', 'aria-label': '会話タブ' });
    const quick = h('div.quick', this.quickBtns);
    const options = h('details.ai-options', h('summary', '文脈とクイック操作'), h('div.toggles', h('label', this.docToggle, '論文全体を文脈に含める'), h('label', this.libToggle, 'ライブラリ全体から検索'),
      h('label', { title: 'ローカルAIのみ。オフにすると回答が早く始まります' }, this.thinkToggle, 'じっくり考える（オフで速い）')), quick);
    this.root.append(
      h('div.ai-head', h('div.ai-heading', h('strong', 'AI チャット'), this.title), h('button.btn.ai-head-button', { title: '過去の会話を開く', 'aria-label': '会話履歴を開く', on: { click: () => this.showHistory() } }, uiIcon('history'), '履歴'), h('button.btn.ai-head-button.ai-new-chat', { title: '新しい会話を始める（今の会話は履歴に残ります）', 'aria-label': '新しい会話を始める', on: { click: () => this.newConversation() } }, uiIcon('plus'), '新規')),
      this.tabBar,
      this.logWrap,
      this.refNote = h('p.ai-ref-note', { role: 'status', hidden: true }),
      options,
      h('div.composer', this.chipBox, this.input,
        h('div.composer-bar', h('label.provider-label', h('span', '接続先'), this.provider),
          h('label.quick-web', { title: 'AIが必要に応じて検索語を DuckDuckGo に送ります' }, this.webToggle, 'Web検索（自動）'), this.voiceButton, this.sendBtn),
        this.voiceStatus),
      this.note = h('p.hint.ai-note'));
    this.updateNote(); this.renderTabs();
  }

  resetVoice() {
    this.voice = null;
    this.voiceStarted = false;
    this.voiceButton.textContent = '音声入力';
    this.voiceButton.setAttribute('aria-pressed', 'false');
  }

  cancelVoice() {
    if (!this.voice) return;
    const recognition = this.voice;
    const started = this.voiceStarted;
    this.resetVoice();
    if (started) recognition.abort();
  }

  setVoiceStatus(message = '') {
    this.voiceStatus.textContent = message;
    this.voiceStatus.hidden = !message;
  }

  async toggleVoice() {
    if (this.voice) {
      if (this.voiceStarted) this.voice.stop();
      else this.cancelVoice();
      return;
    }
    this.setVoiceStatus();
    const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!Recognition || !window.isSecureContext) {
      this.setVoiceStatus('この環境では音声入力を利用できません。対応ブラウザで localhost または HTTPS から開いてください。');
      return;
    }
    let recognition;
    try {
      recognition = new Recognition();
      this.voice = recognition;
      recognition.lang = 'ja-JP';
      recognition.continuous = true;
      this.voiceButton.textContent = '音声入力を停止';
      this.voiceButton.setAttribute('aria-pressed', 'true');
      if ('processLocally' in recognition && typeof Recognition.available === 'function') {
        const options = { langs: [recognition.lang], processLocally: true };
        const status = await Recognition.available(options).catch(() => 'unavailable');
        if (this.voice !== recognition) return;
        recognition.processLocally = status === 'available';
        if (['downloadable', 'downloading'].includes(status) && typeof Recognition.install === 'function') {
          this.voiceButton.textContent = '日本語データを準備中…（取消）';
          let timer;
          const deadline = new Promise(resolve => { timer = setTimeout(() => resolve(false), 15000); });
          recognition.processLocally = await Promise.race([Recognition.install(options), deadline])
            .catch(() => false).finally(() => clearTimeout(timer));
        }
      }
      if (this.voice !== recognition) return;
      if (!recognition.processLocally && !prefs.get('voice-consent', false)) {
        if (!window.confirm('文字起こしのために音声がブラウザ提供元のサービスへ送られる場合があります。音声入力を使いますか？')) {
          this.resetVoice();
          return;
        }
        prefs.set('voice-consent', true);
      }
      recognition.onresult = event => {
        if (this.voice !== recognition) return;
        for (let i = event.resultIndex; i < event.results.length; ++i) {
          const result = event.results[i];
          if (result.isFinal) this.input.setRangeText(result[0].transcript, this.input.selectionStart, this.input.selectionEnd, 'end');
        }
        this.input.dispatchEvent(new Event('input', { bubbles: true }));
      };
      recognition.onend = () => { if (this.voice === recognition) this.resetVoice(); };
      recognition.onerror = event => {
        if (this.voice !== recognition) return;
        this.resetVoice();
        const errors = { 'not-allowed': 'ブラウザと端末の設定で Folio を開いているブラウザのマイク使用を許可してください。',
          'audio-capture': 'Folio を開いている端末でマイクを使えません。ブラウザの入力デバイスを確認してください。',
          'no-speech': '音声を検出できませんでした。',
          network: 'ブラウザの音声認識サービスに接続できませんでした。再試行するか、質問欄で端末の音声入力を使ってください。',
          'service-not-allowed': 'ブラウザで音声認識サービスを使えません。質問欄で端末の音声入力を使えます。',
          'language-not-supported': 'このブラウザの音声認識は日本語に対応していません。' };
        if (event.error === 'aborted') return;
        this.setVoiceStatus(errors[event.error] || '音声入力を開始または継続できませんでした。');
      };
      this.voiceStarted = true;
      recognition.start();
      this.voiceButton.textContent = '音声入力を停止';
      this.input.focus();
    } catch {
      if (recognition && this.voice !== recognition) return;
      this.resetVoice();
      this.setVoiceStatus('音声入力を開始できませんでした。');
    }
  }

  // The model suggests identifiers; Folio itself resolves and imports them through the existing PDF fetch path.
  async importRequestedPdfs(question, answer) {
    if (!/(pdf|論文|paper)/i.test(question) || !/(取得|追加|登録|ダウンロード|保存|入手|集め|落と|download|import|add|fetch)/i.test(question)) return '';
    const text = question + '\n' + answer, candidates = [];
    const add = value => { value = value.replace(/[.,;，。)\]}>]+$/, ''); if (value && !candidates.includes(value) && candidates.length < 8) candidates.push(value); };
    for (const match of text.matchAll(/https?:\/\/arxiv\.org\/(?:abs|pdf)\/\d{4}\.\d{4,5}(?:v\d+)?(?:\.pdf)?/gi)) add(match[0]);
    for (const match of text.matchAll(/\b10\.\d{4,9}\/[-._;()/:A-Z0-9]+/gi)) add(match[0]);
    for (const match of text.matchAll(/(?:arxiv\s*:\s*)(\d{4}\.\d{4,5}(?:v\d+)?)/gi)) add(match[1]);
    for (const match of text.matchAll(/https?:\/\/[^\s<>"']+?\.pdf(?:\?[^\s<>"']*)?/gi)) if (!/arxiv\.org/i.test(match[0])) add(match[0]);
    if (!candidates.length) return 'PDFを取得するための DOI・arXiv ID・PDF URL を確認できませんでした。識別子を指定してください。';
    const results = [];
    for (const identifier of candidates) {
      if (manualArticle(identifier)) {
        results.push('IEEE・ACM の論文は保存した PDF を手動で追加してください。');
        continue;
      }
      try {
        const imported = await api('import/identifier', { id: identifier });
        let item = await api(`items/${imported.id}`);
        if (!item.has_file) item = await api(`items/${imported.id}/download-pdf`, {});
        results.push(`✓ ${item.title || identifier}：PDFをライブラリに追加済み`);
      } catch { results.push(`✕ ${identifier}：PDFを取得できませんでした（書誌情報のみ残る場合があります）`); }
    }
    bus.emit('library-changed');
    return results.join('\n');
  }

  inputKeydown(e) {
    if (e.isComposing || e.keyCode === 229 || e.repeat) return;
    if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); this.send(); return; }
    if (e.altKey || e.ctrlKey || e.metaKey || e.shiftKey) return;
    const input = this.input, collapsed = input.selectionStart === input.selectionEnd;
    if (!collapsed) return;
    const questions = this.messages.filter(m => m.role === 'user' && m.content).map(m => m.content);
    if (e.key === 'ArrowUp' && input.selectionStart === 0 && questions.length) {
      if (this.historyIndex == null) { this.historyDraft = input.value; this.historyIndex = questions.length; }
      if (this.historyIndex > 0) this.historyIndex--;
      input.value = questions[this.historyIndex]; input.setSelectionRange(0, 0); e.preventDefault();
    } else if (e.key === 'ArrowDown' && this.historyIndex != null && input.selectionStart === input.value.length) {
      this.historyIndex++;
      if (this.historyIndex >= questions.length) { input.value = this.historyDraft || ''; this.historyIndex = null; }
      else input.value = questions[this.historyIndex];
      input.setSelectionRange(input.value.length, input.value.length); e.preventDefault();
    }
  }

  updateNote() {
    const ai = this.state.ai || {};
    this.note.textContent = this.provider.value === 'cursor' ? (ai.cursor_enabled ? '接続先: Cursor Agent。利用前に Cursor 側で追加利用を無効にしてください。回答を順次表示します。' : 'Cursor Agent のログインが必要です。') : this.provider.value === 'claude' ? (ai.claude_enabled ? '接続先: Anthropic（Claude Code）。回答を順次表示します。' : 'Claude Code が見つかりません。') : this.provider.value === 'codex' ? (ai.codex_enabled ? '接続先: OpenAI（Codex / ChatGPTログイン）。回答は完成後に表示します。' : 'Codex のログインが必要です。') : (ai.enabled ? `接続先: ${ai.model} @ ${ai.host}。選択して ⌘L / Ctrl+L で文脈に追加。` : 'ローカルAIは未設定です。');
    if (this.webToggle.checked) this.note.append(' 必要に応じて検索語を DuckDuckGo に送ります。');
  }

  addSelection(sel) {
    if (!sel) return;
    this.chips.push({ text: sel.text.slice(0, 6000), page: sel.page });
    this.renderChips(); this.input.focus();
  }

  // Images pasted into the question box go with the next question; text in the same clipboard still pastes as text.
  async paste(e) {
    const files = [...(e.clipboardData?.files || [])].filter(f => f.type.startsWith('image/'));
    if (!files.length) return;
    if (!e.clipboardData.types.includes('text/plain')) e.preventDefault();
    for (const file of files) {
      if (this.images.length >= 4) { toast('画像は1つの質問に4枚までです', 'error'); break; }
      try { this.images.push(await pastedImage(file)); } catch { toast('画像を読み込めませんでした', 'error'); }
    }
    this.renderChips();
  }

  renderChips() {
    this.chipBox.replaceChildren(...this.images.map((src, i) => h('span.chip.img', { title: '貼り付けた画像（次の質問と一緒に送ります）' }, h('img', { src, alt: '貼り付けた画像' }),
      h('button.x', { type: 'button', 'aria-label': '画像を外す', on: { click: () => { this.images.splice(i, 1); this.renderChips(); } } }, '×'))),
    ...this.chips.map((c, i) => h('span.chip.sel', { title: c.text },
      `p.${c.page + 1} “${c.text.slice(0, 42)}${c.text.length > 42 ? '…' : ''}”`,
      h('button.x', { on: { click: () => { this.chips.splice(i, 1); this.renderChips(); } } }, '×'))));
  }

  renderLog({ keep = false } = {}) {  // keep: stay where the reader is scrolled (a page of 全文翻訳 starting must not pull them down)
    const top = this.log.scrollTop, stick = this.stick;
    const nodes = []; let ref;
    for (const m of this.messages) {
      if (m.role === 'user' && (m.item_id ?? null) !== ref) { ref = m.item_id ?? null; nodes.push(this.refDivider(m)); }
      nodes.push(this.bubble(m));
    }
    this.log.replaceChildren(...nodes);
    if (!this.messages.length) this.log.append(h('div.empty.ai-welcome', h('div.ai-welcome-icon', '✦'), h('b', '論文について質問しましょう'), h('p', '本文を選択して ⌘L / Ctrl+L で文脈に追加できます。')));
    this.renderRef();
    if (keep && !stick) { this.log.scrollTop = top; this.stick = false; this.logWrap.classList.add('unstuck'); }
    else this.toBottom();
  }

  refDivider(m) {
    const id = m.item_id ?? null, label = `参照: ${this.contextTitle(id, m.item_title)}`;
    return id == null ? h('div.ai-ref', label) : h('button.ai-ref', { type: 'button', title: 'この論文を開く', on: { click: () => bus.emit('open', id) } }, label);
  }

  atBottom() { return this.log.scrollHeight - this.log.scrollTop - this.log.clientHeight < 40; }

  toBottom() { this.stick = true; this.log.scrollTop = this.log.scrollHeight; this.logWrap.classList.remove('unstuck'); }

  bubble(m) {
    const el = h('div.msg.' + m.role);
    el.append(h('div.msg-heading', h('div.msg-label', m.role === 'user' ? 'あなた' : 'AI'),
      m.role === 'user' ? h('button.btn.ghost.ai-edit-button', { type: 'button', title: '編集して再生成', 'aria-label': '編集して再生成', on: { click: () => this.editQuestion(el, m) } }, uiIcon('edit')) : null));
    if (m.role === 'user') {
      if (m.chips?.length) el.append(h('div.chips', m.chips.map(c => h('span.chip.sel', `p.${c.page + 1} “${c.text.slice(0, 36)}…”`))));
      if (m.images?.length) el.append(h('div.msg-images', m.images.map(src => h('img', { src, alt: '貼り付けた画像' }))));
      else if (m.image_count) el.append(h('div.chips', h('span.chip.sel', `画像 ${m.image_count} 枚（保存しないため表示できません）`)));
      el.append(h('div', m.display || m.content));
    } else {
      if (m.reasoning) el.append(h('details.think', h('summary', '思考過程'), h('pre', m.reasoning)));
      const body = h('div.md'); setMarkdown(body, m.content || '');
      el.append(body);
      if (m.working) { const label = m.content ? '生成中' : m.status || '考えています'; el.append(h('div.ai-working', { role: 'status', 'aria-label': label }, spinner(), label, h('span.ai-working-dots', { 'aria-hidden': 'true' }, '...'))); }
      if (m.content && !m.working) el.append(h('button.btn.ghost.small.ai-copy', { type: 'button', title: '回答をコピー', 'aria-label': '回答をコピー', on: { click: async () => { try { await navigator.clipboard.writeText(m.content); toast('回答をコピーしました', 'ok'); } catch { toast('コピーできませんでした', 'error'); } } } }, uiIcon('copy')));
      if (m.sources?.length) el.append(h('ol.sources', m.sources.map((s, i) => h('li', h('a.sref', { dataset: { s: i + 1 } }, `[S${i + 1}] ${s.title} p.${s.page + 1}`), ' ',
        h('button.btn.ghost.tiny', { type: 'button', title: '保存済みPDFをダウンロード', on: { click: async e => {
          e.stopPropagation(); const button = e.currentTarget; button.disabled = true;
          try { const response = await api(`items/${s.item_id}/file`, undefined, { raw: true }); download(await response.blob(), (s.title || 'paper').slice(0, 60) + '.pdf', 'application/pdf'); }
          catch { toast('保存済みPDFをダウンロードできませんでした', 'error'); } finally { button.disabled = false; }
        } } }, 'PDFをダウンロード')))));
      el.addEventListener('click', e => this.jump(e, m));
    }
    return el;
  }

  editQuestion(el, message) {
    if (el.querySelector('.ai-edit-question')) return;
    const editor = h('textarea.ai-edit-question', { rows: 4, 'aria-label': '質問を編集' }); editor.value = message.content;
    bindCommit(editor, () => this.regenerateFrom(message, editor.value), { save: false });
    editor.addEventListener('keydown', e => { if (e.key === 'Escape' && !e.isComposing && e.keyCode !== 229) { e.preventDefault(); e.stopPropagation(); editor.remove(); controls.remove(); } });
    const controls = h('div.ai-edit-controls', h('p.muted.small', 'この質問より前を文脈に再生成します。この質問以降の会話は置き換わります。'),
      h('button.btn.primary.small', { type: 'button', title: '⌘/Ctrl+Enter', on: { click: () => this.regenerateFrom(message, editor.value) } }, '以降を書き換えて再生成'),
      h('button.btn.ghost.small', { type: 'button', on: { click: () => { editor.remove(); controls.remove(); } } }, 'キャンセル'));
    el.append(editor, controls); editor.focus();
  }

  async regenerateFrom(message, text) {
    const question = text.trim(), conv = this.conv, index = conv.messages.indexOf(message);
    if (!question || index < 0 || this.controller) return;
    if (!this.enabled) return toast('選択したAIは利用できません', 'error');
    const provider = this.provider.value;
    if (!prefs.get(provider === 'local' ? 'ai-consent' : `ai-consent-${provider}`, false)) {
      bus.emit('need-consent', () => { if (this.conv === conv) this.regenerateFrom(message, text); }, provider); return;
    }
    let item = null;
    if (message.item_id != null) {
      try { item = await api(`items/${message.item_id}`); }
      catch { return toast('元の参照論文を読み込めません。', 'error'); }
    }
    if (this.conv !== conv || this.controller || conv.messages.indexOf(message) !== index) return;
    conv.messages = conv.messages.slice(0, index);
    this.chips = Array.isArray(message.chips) ? message.chips.map(c => ({ ...c })) : [];
    if (message.images?.length) this.images = [...message.images];
    this.renderChips();
    await this.send(question, { itemOverride: item });
  }

  jump(e, m) {
    // page and line references point into the paper this answer referred to, not the one open now
    const id = 'item_id' in m ? m.item_id : this.item?.id;
    const line = e.target.closest('a.line-ref');
    if (line && id != null) { bus.emit('open-line', id, +line.dataset.page, +line.dataset.line, +line.dataset.end); return; }
    const p = e.target.closest('a.pref'), s = e.target.closest('a.sref');
    if (p && id != null) bus.emit('open', id, +p.dataset.page);
    if (s && m.sources?.[s.dataset.s - 1]) { const src = m.sources[s.dataset.s - 1]; bus.emit('open', src.item_id, src.page); }
  }

  async showHistory() {
    try {
      const rows = await api('conversations');
      const working = new Set([...this.jobs.keys()].map(c => c.id));
      const item = this.item, about = row => row.items.some(i => i.id === item?.id);
      let scope = item && rows.some(about) ? 'item' : 'all';
      const panel = h('section.history-view', { 'aria-label': '会話履歴' });
      const list = h('div.history-results');
      const search = h('input.history-search', { type: 'search', placeholder: '履歴を検索', 'aria-label': '履歴を検索' });
      const scopes = item ? [['item', 'この論文'], ['all', 'すべて']].map(([key, label]) => h('button.btn.ghost.small', { type: 'button', dataset: { scope: key }, on: { click: () => { scope = key; draw(); } } }, label)) : [];
      const draw = () => {
        for (const btn of scopes) btn.setAttribute('aria-pressed', String(btn.dataset.scope === scope));
        const term = search.value.trim().toLocaleLowerCase();
        const matches = rows.filter(r => (scope === 'all' || about(r)) && (!term || [r.title, ...r.questions, ...r.items.map(i => i.title)].some(x => (x || '').toLocaleLowerCase().includes(term))));
        list.replaceChildren(...matches.map(row => this.historyRow(row, working.has(row.id), panel, () => { rows.splice(rows.indexOf(row), 1); draw(); })));
        if (!matches.length) list.append(h('p.history-empty', term ? '一致する履歴はありません。' : scope === 'item' ? 'この論文を参照した会話はありません。' : '保存された会話はありません。'));
      };
      search.addEventListener('input', draw);
      panel.append(h('div.history-head', h('button.btn.ghost.small', { on: { click: () => panel.remove() } }, '← 戻る'), h('strong', '会話履歴')),
        scopes.length ? h('div.history-scope', { role: 'group', 'aria-label': '表示する会話' }, scopes) : null, search, list,
        h('p.history-hint', '会話は論文から独立して保存され、論文を切り替えても続きます。質問ごとに参照した論文も記録されます。「新規」を押しても今の会話は残ります。'));
      this.root.querySelector('.history-view')?.remove();
      this.root.append(panel); draw(); search.focus();
    } catch { toast('会話履歴を読み込めませんでした', 'error'); }
  }

  historyRow(row, working, panel, removed) {
    const context = row.items.length ? row.items.map(i => i.title || 'タイトルなし').join(' / ') : 'ライブラリ全体';
    const open = h('button.history-entry', { type: 'button', 'aria-current': this.conv.id === row.id ? 'true' : null, on: { click: () => { panel.remove(); this.loadConversation(row.id); } } },
      h('span.history-entry-title', row.title || row.questions[0] || '会話'),
      h('span.history-entry-context', context),
      h('span.history-entry-meta', { title: row.modified ? new Date(row.modified * 1000).toLocaleString('ja-JP') : '更新日時は保存されていません' }, working ? spinner() : null, `${working ? '生成中 · ' : ''}${historyTime(row.modified)} · ${row.questions.length} 件の質問`));
    // two-step delete instead of a browser dialog
    const del = h('button.btn.ghost.small.history-delete', { type: 'button', title: 'この会話を削除', on: {
      blur: () => { del.classList.remove('confirm'); del.textContent = '削除'; },
      click: async () => {
        if (working) { toast('生成中の会話は削除できません'); return; }
        if (!del.classList.contains('confirm')) { del.classList.add('confirm'); del.textContent = '削除する'; return; }
        try {
          await api(`conversations/${row.id}/delete`, {});
          const open = this.tabs.find(c => c.id === row.id); if (open) this.closeTab(open);
          removed(); toast('会話を削除しました', 'ok');
        } catch { toast('会話を削除できませんでした', 'error'); }
      } } }, '削除');
    return h('div.history-row', open, del);
  }

  saveConversation(conv, messages = conv.messages) {
    // images stay in this tab only; the server keeps how many there were
    const saved = messages.map(({ role, content, chips, sources, item_id, item_title, images, image_count }) => ({ role, content, chips, sources, item_id, item_title, image_count: images?.length || image_count }));
    // queued per conversation so the first save (which creates it and assigns the id) finishes before later ones
    conv.saving = (conv.saving || Promise.resolve()).then(async () => {
      if (conv.id != null) { await api(`conversations/${conv.id}`, { messages: saved }); return; }
      conv.id = (await api('conversations', { messages: saved })).id;
      if (this.conv === conv) prefs.set('ai-conversation', conv.id);
      if (this.tabs.includes(conv)) this.saveTabs();
    }).catch(() => toast('会話を保存できませんでした', 'error'));
  }

  // Opens a new tab; the current conversation stays in its tab (and keeps generating if a reply is in progress).
  newConversation({ force = false } = {}) {
    if (force) this.input.value = '';
    if (!force && isBlank(this.conv) && !this.jobs.has(this.conv)) { this.input.focus(); return this.conv; }
    ++this.chatRevision; this.chips = []; this.renderChips();
    this.openConversation(blankConversation());
    return this.conv;
  }

  // One reply cannot hold a whole paper (output token limit), so each page is its own question with only that page as context.
  async translateAll() {
    const item = this.item;
    if (!item?.has_file || !item.pages) return toast('PDFのある論文を開いてください', 'error');
    if (!this.enabled) return toast('選択したAIは利用できません', 'error');
    const provider = this.provider.value;
    if (!prefs.get(provider === 'local' ? 'ai-consent' : `ai-consent-${provider}`, false)) { bus.emit('need-consent', () => this.translateAll(), provider); return; }
    if (this.loading) await this.loading;
    const conv = this.newConversation();
    bus.emit('show-pane', 'ai');
    for (let n = 0; n < item.pages && this.tabs.includes(conv); n++) {  // closing the tab stops after the current page
      const q = `全文翻訳 p.${n + 1}/${item.pages}: このページの本文を省略せずに日本語へ訳してください。PDFから取り出した文字なので、段落の途中の改行はつないで文章にしてください。図やグラフの中の文字（軸の目盛り・凡例・ラベル・ばらばらの数値や記号）は訳さず、図ごとに「（図中の文字は省略）」と1行だけ書いてください。図表のキャプションも訳し、表は Markdown の表にしてください。見出し番号・数式・記号・図表番号・引用番号は元の形のまま残し、訳以外の説明や要約は付けないでください。`;
      if (!await this.send(q, { conv, itemOverride: item, page: n, standalone: true })) break;
    }
  }

  stop() { this.controller?.abort(); this.controller = null; this.sendBtn.textContent = '送信'; }

  // standalone: only this question with the given page as context (no history, chips or library search). Resolves true when the reply completed.
  async send(text, { includeDoc, itemOverride, conv: target, page, standalone = false } = {}) {
    if (this.jobs.has(target || this.conv)) return;
    if (this.loading) await this.loading;
    const conv = target || this.conv;
    if (this.jobs.has(conv)) return;
    const images = standalone ? [] : this.images;
    const q = (text ?? this.input.value).trim() || (images.length ? 'この画像について説明してください。' : '');
    if (!q) return;
    if (!this.enabled) return toast('選択したAIは利用できません', 'error');
    const provider = this.provider.value;
    if (images.length && provider === 'cursor') return toast('Cursor Agent には画像を送れません。接続先を変えてください', 'error');
    if (!prefs.get(provider === 'local' ? 'ai-consent' : `ai-consent-${provider}`, false)) {
      bus.emit('need-consent', null, provider); return;
    }
    if (!standalone) bus.emit('show-pane', 'ai');
    if (text == null) { this.cancelVoice(); this.input.value = ''; }
    this.historyIndex = null;
    const chips = standalone ? [] : this.chips; if (!standalone) { this.chips = []; this.images = []; this.renderChips(); }
    const item = itemOverride === undefined ? this.item : itemOverride, ref = { item_id: item?.id ?? null, item_title: item?.title || '' };
    const user = { role: 'user', content: q, chips, ...(images.length ? { images } : {}), ...ref };
    const reply = { role: 'assistant', content: '', reasoning: '', working: true, ...ref };
    ++this.chatRevision;
    conv.messages.push(user, reply);
    this.saveConversation(conv, conv.messages.slice(0, -1));
    if (this.conv === conv) this.renderLog({ keep: standalone });
    const controller = new AbortController();
    this.jobs.set(conv, { controller }); this.renderTabs();
    if (this.conv === conv) { this.controller = controller; this.sendBtn.textContent = '停止'; }
    const library = !standalone && (this.libToggle.checked || !item);
    const wantsPdf = /(pdf|論文|paper)/i.test(q) && /(取得|追加|登録|ダウンロード|保存|入手|集め|落と|download|import|add|fetch)/i.test(q);
    const body = {
      item_id: item?.id, consent: true, library, provider, thinking: !standalone && this.thinkToggle.checked, agent: !standalone, web_search: !standalone && this.webToggle.checked,
      include_doc: standalone ? false : includeDoc ?? (this.docToggle.checked && !!item?.has_file),
      page: page ?? (this.state.reader?.id != null && this.state.reader.id === item?.id ? this.state.reader.current : null),
      selections: chips, messages: (standalone ? [user] : conv.messages.slice(0, -1)).map((m, i, all) => ({ role: m.role, content: m.content + (m.image_count && !m.images?.length ? `\n（この質問に付けた画像 ${m.image_count} 枚は保存していないため、今回は送っていません）` : '') + (wantsPdf && i === all.length - 1 ? '\n\nFolioが取得処理を行います。対象論文の正確なDOI・arXiv ID・PDF URLを分かる範囲で示し、取得できたと断定しないでください。' : ''), ...(m.images?.length ? { images: m.images } : {}) })),
    };
    let pending = false, failed = false;
    try {
      const r = await fetch('/api/ai/chat', { method: 'POST', signal: controller.signal, headers: { 'Content-Type': 'application/json', 'X-Session-Token': TOKEN }, body: JSON.stringify(body) });
      if (!r.ok) throw Error((await r.json().catch(() => ({}))).error || r.statusText);
      const reader = r.body.getReader(), dec = new TextDecoder();
      let buf = '';
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        buf += dec.decode(value, { stream: true });
        let i;
        while ((i = buf.indexOf('\n')) >= 0) {
          const line = buf.slice(0, i); buf = buf.slice(i + 1);
          if (!line.trim()) continue;
          const ev = JSON.parse(line);
          if (ev.text) reply.content += ev.text;
          if (ev.reasoning) reply.reasoning += ev.reasoning;
          if (ev.sources) reply.sources = ev.sources;
          if (ev.status) reply.status = ev.status;
          if (ev.error) throw Error(ev.error);
        }
        if (!pending) { pending = true; requestAnimationFrame(() => { if (this.conv !== conv) { pending = false; return; } const cur = this.log.lastElementChild; if (cur) { cur.replaceWith(this.bubble(reply)); } pending = false; }); }
      }
    } catch (e) {
      if (e.name !== 'AbortError') { failed = true; reply.content += (reply.content ? '\n\n' : '') + '⚠ ' + e.message; }
    } finally {
      if (!controller.signal.aborted && reply.content && !reply.content.startsWith('⚠ ')) {
        try {
          const imported = await this.importRequestedPdfs(q, reply.content);
          if (imported) reply.content += '\n\n**PDF取得結果**\n\n' + imported.split('\n').map(x => '- ' + x).join('\n');
        } catch { reply.content += '\n\nPDF取得処理に失敗しました。'; }
      }
      reply.working = false;
      this.jobs.delete(conv);
      this.saveConversation(conv);
      this.renderTabs();
      if (this.conv === conv) {
        this.controller = null; this.sendBtn.textContent = '送信';
        const cur = this.log.lastElementChild; if (cur) cur.replaceWith(this.bubble(reply));
      }
    }
    return !controller.signal.aborted && !failed && !!reply.content;
  }
}
