// Real Chrome, library read-only. The reading endpoints (status/finish/unfinish/history), every other write and
// page rendering (which would fill the library cache) are answered here; the server-side rules are in test_reading.py.
const fs = require('fs'), assert = require('assert');
const { chromium } = require(process.env.PDF_PLAYWRIGHT_MODULE || 'playwright');
const PNG = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8/x8AAwMCAO+ip1sAAAAASUVORK5CYII=', 'base64');
const tokyoDate = iso => new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Tokyo' }).format(new Date(iso));
(async () => {
  const url = fs.readFileSync(`/run/user/${process.getuid()}/folio/url`, 'utf8').trim();
  const browser = await chromium.launch({ executablePath: '/usr/bin/google-chrome', headless: true });
  try {
    const context = await browser.newContext({ timezoneId: 'America/New_York' });  // the browser's own zone must not leak into the record
    const posts = [], events = [], errors = [];
    let recordedId, targetId;
    let status = { finished: false, event: null, local_date: null }, legacy = true, failNext = false, release;
    await context.route('**/*', async route => {
      const req = route.request(), u = new URL(req.url());
      if (u.origin !== new URL(url).origin) return route.abort();
      if (u.pathname === '/api/items' && req.method() === 'GET') {
        const response = await route.fetch();
        const items = await response.json();
        targetId ??= items.find(i => i.has_file).id;
        recordedId ??= items.find(i => i.id !== targetId).id;
        for (const item of items) item.finished = item.id === recordedId || (item.id === targetId && status.finished);
        return route.fulfill({ response, json: items });
      }
      if (u.pathname === '/api/reading/status') return legacy ? route.fulfill({ status: 404, json: { error: 'Not found' } }) : route.fulfill({ json: { item_id: +u.searchParams.get('item'), ...status } });
      if (u.pathname === '/api/reading' && req.method() === 'GET') return route.fulfill({ json: { events, notice: '閲覧・ハイライトは読了を意味しません。' } });
      if (/^\/api\/items\/\d+\/page\//.test(u.pathname)) return route.fulfill({ body: PNG, contentType: 'image/png' });
      if (/^\/api\/items\/\d+\/text\//.test(u.pathname)) return route.fulfill({ json: { runs: [], links: [] } });
      if (req.method() === 'GET') return route.continue();
      const body = req.postDataJSON(); posts.push({ path: u.pathname, body });
      const m = u.pathname.match(/^\/api\/reading\/(finish|unfinish)$/);
      if (m) {
        if (failNext) { failNext = false; return route.fulfill({ status: 400, json: { error: '合成エラー' } }); }
        if (release) await new Promise(r => release = r);
        const finish = m[1] === 'finish', created = status.finished !== finish;
        if (created) {
          const e = { id: events.length + 1, item_id: body.item_id, kind: finish ? 'finished' : 'finish_retracted', occurred_at: body.occurred_at, precision: 'instant', timezone: 'Asia/Tokyo', source: 'folio-ui', original: finish ? '読み終えたボタン' : '読了を取り消すボタン', request_id: body.request_id };
          events.unshift(e); status = finish ? { finished: true, event: e, local_date: tokyoDate(e.occurred_at) } : { finished: false, event: null, local_date: null };
        }
        return route.fulfill({ json: { item_id: body.item_id, ...status, created } });
      }
      if (/^\/api\/items\/\d+$/.test(u.pathname)) return route.fulfill({ json: body });
      return route.abort();  // never send test data to the real library
    });
    const page = await context.newPage();
    page.on('pageerror', e => errors.push(e.message));
    await page.goto(url);
    await page.waitForFunction(() => document.querySelectorAll('#items tbody tr').length > 0);
    const recordedBadge = page.locator(`#items tr[data-id="${recordedId}"] .finished-badge`);
    const targetBadge = page.locator(`#items tr[data-id="${targetId}"] .finished-badge`);
    await recordedBadge.waitFor({ state: 'visible' });
    assert.equal(await recordedBadge.textContent(), '✓ 読了');
    assert.equal(await targetBadge.isHidden(), true);
    // A server without the endpoint (not restarted yet) shows no button rather than a broken one.
    await page.locator('#items tbody tr').first().click();
    await page.locator('.pane[data-p=info] .finishrow').waitFor({ state: 'attached' });
    await page.waitForTimeout(300);
    assert.equal(await page.locator('.pane[data-p=info] .finishbox').isHidden(), true);
    legacy = false;
    await page.evaluate(async () => {
      const { api, bus } = await import('/js/util.js');
      bus.emit('open', (await api('items')).find(i => i.has_file).id);
    });
    await page.locator('.ptabs button[data-p=info]').click();
    const bar = page.locator('.rbar .finishbox'), info = page.locator('.pane[data-p=info] .finishbox');
    const mark = bar.getByRole('button', { name: '✓ 読み終えた' });
    await mark.waitFor(); await info.getByRole('button', { name: '✓ 読み終えた' }).waitFor();
    await page.locator('.pane[data-p=info] summary', { hasText: '読書履歴・予定' }).click();
    // A failed press keeps its request_id and time; the retry reuses them.
    failNext = true; await mark.click();
    await page.getByText('合成エラー').waitFor();
    // Double click while the first request is in flight sends one request.
    release = () => {}; const before = Date.now();
    await mark.evaluate(b => { b.click(); b.click(); });
    await page.waitForTimeout(200); const pending = release; release = null; pending();
    await bar.getByText(/^読了済み（\d{4}-\d\d-\d\d）$/).waitFor();
    assert.equal(await targetBadge.evaluate(badge => badge.hidden), false);
    const finishes = posts.filter(p => p.path === '/api/reading/finish');
    assert.equal(finishes.length, 2, 'failed attempt + one retry, not two');
    assert.deepEqual(finishes[1].body, finishes[0].body);
    const sent = finishes[1].body;
    assert.deepEqual(Object.keys(sent).sort(), ['item_id', 'occurred_at', 'request_id']);
    assert.match(sent.occurred_at, /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}\+09:00$/);
    assert(Math.abs(Date.parse(sent.occurred_at) - before) < 5000, 'occurred_at is the press time');
    assert.match(sent.request_id, /^folio-ui-[0-9a-f-]{36}$/);
    const label = `読了済み（${tokyoDate(sent.occurred_at)}）`;
    assert.equal(await bar.locator('.pill').textContent(), label);
    await info.getByText(label, { exact: true }).waitFor();
    assert.equal(await info.getByRole('button', { name: '✓ 読み終えた' }).isHidden(), true);
    await page.locator('.pane[data-p=info] details').getByText(/読了（本人申告） \/ folio-ui/).waitFor();
    // Undo asks first; cancelling sends nothing.
    await bar.getByRole('button', { name: '読了を取り消す' }).click();
    await page.locator('#dlg').getByRole('button', { name: 'キャンセル' }).click();
    assert.equal(posts.filter(p => p.path === '/api/reading/unfinish').length, 0);
    await info.getByRole('button', { name: '読了を取り消す' }).click();
    await page.locator('#dlg button.danger').click();
    await mark.waitFor(); await info.getByRole('button', { name: '✓ 読み終えた' }).waitFor();
    const undo = posts.filter(p => p.path === '/api/reading/unfinish');
    assert.equal(undo.length, 1); assert.notEqual(undo[0].body.request_id, sent.request_id);
    await page.locator('.pane[data-p=info] details').getByText(/読了取消（本人申告） \/ folio-ui/).waitFor();
    await page.getByRole('tab', { name: 'ライブラリ' }).click();
    assert.equal(await targetBadge.evaluate(badge => badge.hidden), true);
    await recordedBadge.waitFor({ state: 'visible' });
    assert.deepEqual(posts.filter(p => p.path.startsWith('/api/reading') && !/\/(finish|unfinish)$/.test(p.path)), []);
    assert.deepEqual(errors, []);
    console.log('PASS finish button: hidden without endpoint, reader+info buttons, one request per press, retry reuses request_id, +09:00 press time, undo confirm, live library badges; writes mocked');
  } finally { await browser.close(); }
})().catch(e => { console.error(e.stack); process.exitCode = 1; });
