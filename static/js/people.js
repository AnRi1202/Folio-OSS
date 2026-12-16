// Visual professor/lab directory. Remote sites are accessed only by explicit actions.
import { h, api, blobURL, bus, guard, dialog, toast, prefs } from './util.js';
import { locate, mapsLink, REGIONS, bestRegion, drawMap } from './unimap.js';
function link(url, text) {
  try { if (!['http:', 'https:'].includes(new URL(url).protocol)) return null; }
  catch { return null; }
  return h('a.btn', { href: url, target: '_blank', rel: 'noopener noreferrer' }, text);
}
export const institution = value => String(value || '').replace(/\s*\([^)]*\)/g, '').replaceAll('_', ' ').trim();
export const matchLabel = { confirmed: '確認済み', full_name: '著者名一致（候補）', initials: '姓・頭文字一致（要確認）' };
export class PeopleDirectory {
  constructor(host) {
    this.host = host; this.rows = []; this.selected = null; this.urls = new Map(); this.request = 0; this.mapRequest = 0;
    this.search = h('input', { type: 'search', placeholder: '教授名・大学・研究テーマで検索', 'aria-label': '教授・研究室の検索' });
    this.university = h('select', { 'aria-label': '大学で絞り込み' });
    this.field = h('select', { 'aria-label': '研究分野で絞り込み' });
    this.priority = h('select', { 'aria-label': '志望度で絞り込み' }, h('option', { value: '' }, 'すべての志望度'), ...['高', '中', '低', '-'].map(v => h('option', { value: v }, v)));
    this.authors = h('div.people-author-results');
    this.mapToggle = h('button.btn', { type: 'button', title: '登録した大学の場所を地図で表示', 'aria-pressed': String(prefs.get('people-map', false)), on: { click: () => {
      const on = !prefs.get('people-map', false); prefs.set('people-map', on); this.mapToggle.setAttribute('aria-pressed', String(on)); this.render();
    } } }, '地図');
    this.status = h('p.people-status', { role: 'status' }); this.grid = h('div.people-grid'); this.detail = h('aside.person-detail', { hidden: true });
    this.host.replaceChildren(h('div.people-heading', h('div', h('h2', '著者・教授・研究室'), h('p.muted', '名前で教授・研究室とライブラリの著者を探す')),
      h('div.row', h('button.btn', { on: { click: () => this.importSheet() } }, 'シート・CSVから取り込む'), h('button.btn.primary', { on: { click: () => this.edit() } }, '教授を追加'))),
      h('div.people-controls', this.search, this.university, this.field, this.priority, this.mapToggle, h('button.btn', { on: { click: () => this.load() } }, '更新')),
      this.authors, this.status, h('div.people-workspace', this.grid, this.detail));
    let timer; this.search.oninput = () => { clearTimeout(timer); timer = setTimeout(() => this.render(), 160); };
    for (const control of [this.university, this.field, this.priority]) control.onchange = () => this.render();
    this.observer = new IntersectionObserver(entries => {
      for (const e of entries) if (e.isIntersecting) { this.observer.unobserve(e.target); this.loadImage(e.target); }
    }, { rootMargin: '200px' });
  }
  async load() {
    if (this.loading) return this.loading;
    this.status.textContent = '読み込み中…';
    this.loading = guard(async () => {
      [this.rows, this.authorRows] = await Promise.all([api('people'), api('authors')]);
      const options = (el, values, title) => { const previous = el.value; el.replaceChildren(h('option', { value: '' }, title), ...values.map(v => h('option', { value: v }, v))); el.value = previous; };
      options(this.university, [...new Set(this.rows.map(p => institution(p.university)).filter(Boolean))].sort(), 'すべての大学');
      options(this.field, [...new Set(this.rows.map(p => p.field).filter(Boolean))].sort(), 'すべての研究分野');
      this.render();
    }).finally(() => { if (this.status.textContent === '読み込み中…') this.status.textContent = '読み込めませんでした。「更新」で再試行してください。'; this.loading = null; });
    return this.loading;
  }
  photo(p, role, className) {
    if (!(p.image_roles || p.images?.map(i => i.role) || []).includes(role)) return null;
    const img = h('img.' + className, { alt: role === 'portrait' ? `${p.name}の顔写真` : `${p.name}の公式ページ画像`, dataset: { person: p.id, role } });
    this.observer.observe(img); return img;
  }
  async loadImage(img) {
    const key = `${img.dataset.person}/${img.dataset.role}`;
    try {
      if (!this.urls.has(key)) this.urls.set(key, blobURL(`people/${img.dataset.person}/image/${img.dataset.role}`));
      const url = await this.urls.get(key); if (img.isConnected) img.src = url;
    } catch { img.hidden = true; this.urls.delete(key); }
  }
  clearImages(pid) {
    for (const [key, value] of this.urls) if (key.startsWith(pid + '/')) { value.then(url => URL.revokeObjectURL(url)).catch(() => {}); this.urls.delete(key); }
  }
  render() {
    this.observer.disconnect(); const query = this.search.value.trim().toLowerCase();
    // the map shows every university matching the other filters, so picking one never hides the rest
    const base = this.rows.filter(p => (!this.field.value || p.field === this.field.value) &&
      (!this.priority.value || p.priority === this.priority.value) && (!query || [p.name, p.university, p.lab, ...(p.research_terms || [])].join(' ').toLowerCase().includes(query)));
    const rows = base.filter(p => !this.university.value || institution(p.university) === this.university.value);
    const authorHits = query ? (this.authorRows || []).filter(a => a.name.toLowerCase().includes(query)).slice(0, 20) : [];
    this.authors.replaceChildren(...(query ? [h('h3', '所蔵論文の著者'), ...(authorHits.length ? authorHits.map(a => h('button.btn', { on: { click: () => bus.emit('author-filter', a) } }, `${a.name}（${a.count}件）`)) : [h('p.muted', '一致する著者はいません。')])] : []));
    this.status.textContent = `${rows.length} / ${this.rows.length} 人・研究室 · 写真は保存済みの画像を表示 · 論文数は著者照合の候補を含みます`;
    this.grid.replaceChildren(...rows.map(p => {
      const initials = p.name.split(/\s+/).map(s => s[0]).slice(0, 2).join('');
      const card = h('article.person-card' + (this.selected === p.id ? '.selected' : ''), { dataset: { person: p.id } },
        h('div.person-cover', this.photo(p, 'lab', 'lab-thumbnail')),
        h('button.person-card-main', { on: { click: () => this.open(p.id) }, 'aria-label': `${p.name}の詳細` },
          h('div.person-avatar', h('span', initials), this.photo(p, 'portrait', 'portrait-thumbnail')),
          h('h3', p.name), h('p.person-university', institution(p.university) || '大学未登録'),
          h('div.chips', p.priority && p.priority !== '-' ? h('span.chip', `志望度 ${p.priority}`) : null),
          h('p.person-topics', (p.research_terms || []).slice(0, 4).join(' / ') || '研究テーマ未取得'),
          h('p.muted', `論文 ${p.confirmed_count}件確認済み · ${p.paper_count - p.confirmed_count}件候補`)),
        h('div.person-card-links', link(p.homepage, '研究室HP'), link(p.personal_url, '個人ページ')));
      return card;
    }));
    if (!rows.length) this.grid.append(h('div.empty', this.rows.length ? '条件に合う教授・研究室がありません。' : '「シート・CSVから取り込む」または「教授を追加」で登録してください。'));
    if (prefs.get('people-map', false)) this.grid.prepend(this.mapPanel(base));
    // Re-observe existing detail images after the cards have reset the observer.
    for (const img of this.detail.querySelectorAll('img[data-person]')) this.observer.observe(img);
  }
  mapPanel(rows) {
    const counts = new Map();
    for (const p of rows) { const name = institution(p.university); if (name) counts.set(name, (counts.get(name) || 0) + 1); }
    const groups = [...counts].map(([name, count]) => ({ name, count, place: locate(name) }));
    const placed = groups.filter(g => g.place), missing = groups.filter(g => !g.place).sort((a, b) => a.name.localeCompare(b.name));
    const region = this.mapRegion || bestRegion(placed.map(g => g.place)), current = this.university.value;
    const select = name => { this.university.value = this.university.value === name ? '' : name; this.render(); };
    const stage = h('div.umap-stage', h('p.muted', '地図を読み込み中…')), generation = ++this.mapRequest;
    drawMap(placed, region, current, select).then(el => { if (generation === this.mapRequest) stage.replaceChildren(el); })
      .catch(() => stage.replaceChildren(h('p.muted', '地図を表示できませんでした。')));
    return h('section.umap', { 'aria-label': '大学の地図' },
      h('div.umap-bar',
        h('div.umap-regions', { role: 'group', 'aria-label': '地域' }, REGIONS.map(([id, label]) => h('button.btn.small', { type: 'button', 'aria-pressed': String(id === region), on: { click: () => { this.mapRegion = id; this.render(); } } }, label))),
        current ? h('div.umap-selected', h('strong', current), h('span.muted', `${counts.get(current) || 0}人`), link(mapsLink(current), 'Google マップ ↗'), h('button.btn.small', { type: 'button', on: { click: () => select(current) } }, '絞り込みを解除'))
          : h('span.muted.small', '点を押すとその大学の教授だけを表示します。検索・分野・志望度の絞り込みが地図にも反映されます。')),
      stage,
      missing.length ? h('p.umap-missing.muted.small', '地図に位置がない大学:', ...missing.map(g => h('a', { href: mapsLink(g.name), target: '_blank', rel: 'noopener noreferrer', title: 'Google マップで探す' }, `${g.name}（${g.count}）↗`))) : null);
  }
  async open(pid) {
    const generation = ++this.request; this.selected = pid;
    await guard(async () => {
      const person = await api('people/' + pid);
      if (generation !== this.request) return;
      this.current = person; this.drawDetail(person); this.render();
    });
  }
  drawDetail(p) {
    this.detail.hidden = false;
    const close = () => { ++this.request; this.selected = null; this.current = null; this.detail.hidden = true; this.render(); };
    const researchSearch = (terms, label) => link('https://www.google.com/search?q=' + encodeURIComponent([p.name, p.university, terms].filter(Boolean).join(' ')), label);
    const section = (title, value) => value ? h('section', h('h3', title), h('p', value)) : null;
    const paper = r => h('div.person-paper', h('button.graph-link', { on: { click: () => bus.emit('open', r.id) } }, r.title),
      h('span.muted', `${r.year || '年不明'} · ${matchLabel[r.match]}`),
      h('button.btn', { on: { click: () => guard(async () => { await api(`people/${p.id}/link`, { item_id: r.id, linked: r.match !== 'confirmed' }); await this.load(); await this.open(p.id); }) } }, r.match === 'confirmed' ? '関連付けを解除' : '関連を確認して登録'));
    const content = [h('div.row', h('h2', p.name), h('span.spacer'), h('button.icon', { title: '詳細を閉じる', on: { click: close } }, '×')),
      h('p.muted', [p.university, p.lab].filter(Boolean).join(' · ')),
      h('div.person-detail-images', this.photo(p, 'portrait', 'person-portrait'), this.photo(p, 'lab', 'person-lab-image')),
      h('div.row.wrap', link(p.homepage, '研究室ホームページ'), link(p.personal_url, '個人ページ'), p.university ? link(mapsLink(institution(p.university)), '大学の場所（Google マップ）') : null, h('button.btn', { on: { click: () => this.edit(p) } }, '編集')),
      h('section', h('h3', '研究情報を調べる'), h('p.muted.small', '登録情報はシートの記録です。所属や研究内容は公式ページで確認してください。'), h('div.row.wrap', researchSearch('research publications lab', '研究内容・論文を検索'), researchSearch('awards research', '受賞・業績を検索'))),
      h('section', h('h3', '研究テーマ（ページから自動抽出）'), h('p.muted.small', '登録URLの文章と用語の一致による候補です。公式ページで確認してください。'), h('div.chips', ...(p.research?.[0]?.terms || []).map(t => h('span.chip', t))), p.research?.[0] ? h('p', link(p.research[0].source_url, '抽出元'), ` 取得日: ${new Date(p.research[0].updated * 1000).toLocaleDateString('ja-JP')}`) : h('p.muted', 'まだ取得されていません。'), h('button.btn', { on: { click: () => guard(async () => { await api(`people/${p.id}/fetch-research`, {}); await this.load(); await this.open(p.id); }, '研究テーマを更新しました') } }, '研究テーマを取得・更新')),
      h('section', h('h3', `関連する所蔵論文（候補含む） ${p.papers.length}件`), h('p.muted.small', '著者名による照合は候補です。同姓・イニシャルの曖昧さがあるため、本人の研究か確認して登録してください。'),
        h('button.btn', { on: { click: () => this.addPaper(p) } }, '所蔵論文を検索して関連付ける'),
        ...p.papers.map(paper)),
      h('details.person-sources', h('summary', '画像の出典'),
        ...p.images.map(i => h('div', link(i.source_url, i.role === 'portrait' ? '顔写真の出典' : 'ページ画像の出典'), link(i.page_url, '掲載ページ'))))];
    this.detail.replaceChildren(...content.filter(Boolean));
  }
  async addPaper(p) {
    const input = await dialog('所蔵論文を検索', { fields: [{ name: 'q', label: 'タイトル・著者・DOI' }], ok: '検索' });
    if (!input?.q) return;
    await guard(async () => {
      const hits = await api('items?q=' + encodeURIComponent(input.q));
      const box = h('section', h('h3', '関連付ける論文を選ぶ'), ...hits.slice(0, 30).map(r => h('button.graph-link', { on: { click: () => guard(async () => { await api(`people/${p.id}/link`, { item_id: r.id }); await this.load(); await this.open(p.id); }) } }, r.title)));
      if (!hits.length) box.append(h('p.muted', '一致する所蔵論文がありません。'));
      this.detail.prepend(box);
    });
  }
  async edit(p = null, prefill = null) {
    // prefill fills a new profile from an author of the open paper; an existing identity is reused by the server
    const fields = [['name', '教授名'], ['university', '大学・機関'], ['lab', '研究室名'], ['homepage', '研究室URL'], ['personal_url', '個人ページURL'],
      ['field', '主分類'], ['priority', '志望度'], ['aliases', '著者名の別表記（セミコロン区切り）'],
      ['summary', '研究内容'], ['representative', '代表研究']].map(([name, label]) => ({ name, label,
        value: Array.isArray(p?.[name]) ? p[name].join('; ') : p?.[name] || prefill?.[name] || '', type: ['summary', 'representative', 'notes'].includes(name) ? 'textarea' : 'text' }));
    const values = await dialog(p ? 'プロフィールを編集' : '教授・研究室を追加', { fields, ok: '保存' });
    if (!values) return null;
    return guard(async () => { const saved = await api('people' + (p ? '/' + p.id : ''), values); await this.load(); await this.open(saved.id); return saved; });
  }
  async importSheet() {
    const values = await dialog('シート・CSVから取り込む', { fields: [{ name: 'sheet_url', label: 'Google Sheetsの共有URL（公開CSVを取得）' },
      { name: 'csv', label: 'またはCSV本文を貼り付け', type: 'textarea' }], text: 'Professor、Lab URL、個人web等の列を読み込みます。既存の非空欄は保持し、元の行も保存します。', ok: '取り込む' });
    if (!values || (!values.sheet_url && !values.csv)) return;
    await guard(async () => { const result = await api('people/import', values); await this.load(); toast(`${result.created}件追加・${result.merged}行統合・${result.errors.length}行エラー`); });
  }
}
