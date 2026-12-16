// Real Chrome, read-only library access. All writes and AI calls are intercepted.
const fs = require('fs'), assert = require('assert');
const { chromium } = require(process.env.PDF_PLAYWRIGHT_MODULE || 'playwright');
(async () => {
  const url = fs.readFileSync(`/run/user/${process.getuid()}/folio/url`, 'utf8').trim();
  const browser = await chromium.launch({ executablePath: '/usr/bin/google-chrome', headless: true });
  try {
    const context = await browser.newContext();
    const writes = [];
    await context.route('**/*', async route => {
      const req = route.request(), u = new URL(req.url());
      if (u.origin !== new URL(url).origin) return route.abort();
      if (req.method() !== 'GET') {
        const body = req.postDataJSON(); writes.push({ path: u.pathname, body });
        if (/^\/api\/annotations\//.test(u.pathname)) return route.fulfill({ json: { id: 999 } });
        if (/^\/api\/items\/\d+$/.test(u.pathname)) return route.fulfill({ json: body });
        return route.abort(); // Never send test data to the real library or an AI provider.
      }
      return route.continue();
    });
    const page = await context.newPage(), errors = [];
    page.on('pageerror', e => errors.push(e.message));
    await page.goto(url);
    await page.waitForFunction(() => document.querySelectorAll('#items tbody tr').length > 0);
    // Existing annotation popup: plain Enter is a newline, IME/repeats do not save.
    const showMemo = () => page.evaluate(async () => {
      const { bus } = await import('/js/util.js');
      bus.emit('annotation-card', { reloadAnnotations() {} }, { id: 999, comment: '', text: 'Synthetic memo', color: '#ffd400' }, { clientX: 100, clientY: 100 });
    });
    await showMemo();
    const memo = page.locator('#card textarea');
    await memo.fill('Synthetic'); await memo.press('Enter');
    assert((await memo.inputValue()).includes('\n'));
    await memo.evaluate(el => {
      el.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', metaKey: true, isComposing: true, bubbles: true }));
      el.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', ctrlKey: true, keyCode: 229, bubbles: true }));
      el.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', metaKey: true, repeat: true, bubbles: true }));
    });
    assert.equal(writes.length, 0);
    await memo.press('Meta+Enter'); await page.waitForFunction(() => document.querySelector('#card').hidden);
    assert.equal(writes.length, 1); assert(writes[0].body.comment.startsWith('Synthetic'));
    await showMemo(); await memo.fill('Ctrl save'); await memo.press('Control+s');
    await page.waitForFunction(() => document.querySelector('#card').hidden);
    assert.equal(writes.length, 2);
    // Shared multi-line dialogs, including professor profile editors.
    await page.evaluate(async () => {
      const { dialog } = await import('/js/util.js');
      dialog('Synthetic editor', { fields: [{ name: 'memo', label: 'Memo', type: 'textarea' }], ok: '保存' }).then(v => window.dialogValue = v);
    });
    await page.locator('#dlg textarea').fill('Dialog memo'); await page.locator('#dlg textarea').press('Meta+Enter');
    assert.deepEqual(await page.evaluate(() => window.dialogValue), { memo: 'Dialog memo' });
    // Question edit has a different action: regenerate, with Escape to cancel.
    await page.evaluate(async () => {
      const { AIPanel } = await import('/js/ai.js');
      const panel = Object.create(AIPanel.prototype);
      panel.regenerateFrom = (_, text) => window.regenerated = text;
      const host = document.createElement('div'); host.id = 'shortcut-ai'; document.body.append(host);
      panel.editQuestion(host, { content: 'Original' });
    });
    const edit = page.locator('#shortcut-ai textarea'); await edit.fill('Edited'); await edit.press('Meta+Enter');
    assert.equal(await page.evaluate(() => window.regenerated), 'Edited');
    await edit.press('Escape'); assert.equal(await edit.count(), 0);
    const behavior = await page.evaluate(async () => {
      const { AIPanel } = await import('/js/ai.js');
      const { Reader } = await import('/js/reader.js');
      let sent = 0;
      const panel = Object.create(AIPanel.prototype); panel.send = () => sent++;
      panel.inputKeydown(new KeyboardEvent('keydown', { key: 'Enter', metaKey: true }));
      panel.inputKeydown(new KeyboardEvent('keydown', { key: 'Enter', ctrlKey: true }));
      panel.inputKeydown(new KeyboardEvent('keydown', { key: 'Enter', shiftKey: true }));
      panel.inputKeydown(new KeyboardEvent('keydown', { key: 'Enter', metaKey: true, isComposing: true }));
      const visits = [], reader = Object.create(Reader.prototype);
      Object.assign(reader, { hits: [{ page: 0 }, { page: 1 }, { page: 2 }], hitAt: 0, go(n) { visits.push(n); }, load() { return Promise.resolve(); }, markFind() {} });
      reader.findNext(true); reader.findNext(); reader.findNext();
      return { sent, visits };
    });
    assert.deepEqual(behavior, { sent: 2, visits: [2, 0, 1] });
    // Open a held PDF without changing it. Exercise real note and global reader controls.
    await page.evaluate(async () => {
      const { api, bus } = await import('/js/util.js');
      const rows = await api('items'); const target = rows.find(i => i.has_file);
      bus.emit('open', target.id);
    });
    await page.locator('.reader .page img').first().waitFor({ timeout: 60000 });
    await page.locator('.ptabs button[data-p=notes]').click();
    const note = page.locator('textarea.note'); await note.fill('Synthetic note shortcut'); await note.press('Meta+Enter');
    await page.locator('.pane[data-p=notes]').getByText('保存しました', { exact: true }).waitFor();
    const n = writes.length;
    await page.waitForTimeout(750); assert.equal(writes.length, n, 'flush cancels pending auto-save');
    assert.equal(writes.at(-1).body.note, 'Synthetic note shortcut');
    await note.fill('Synthetic Ctrl save'); await note.press('Control+s');
    await page.locator('.pane[data-p=notes]').getByText('保存しました', { exact: true }).waitFor();
    await page.evaluate(async () => {
      const { Reader } = await import('/js/reader.js');
      window.findDirections = []; window.zoomValues = [];
      Reader.prototype.findNext = backwards => window.findDirections.push(!!backwards);
      Reader.prototype.setZoom = zoom => window.zoomValues.push(zoom);
      document.activeElement.blur();
    });
    await page.keyboard.press('Meta+g'); await page.keyboard.press('Meta+Shift+g');
    await page.keyboard.press('Control+g'); await page.keyboard.press('Control+Shift+g');
    assert.deepEqual(await page.evaluate(() => window.findDirections), [false, true, false, true]);
    await page.keyboard.press('Meta+='); await page.keyboard.press('Control+-'); await page.keyboard.press('Meta+0');
    const zooms = await page.evaluate(() => window.zoomValues); assert.equal(zooms.length, 3); assert.equal(zooms[2], 'fit');
    await note.focus(); await page.keyboard.press('Meta+='); assert.equal(await page.evaluate(() => window.zoomValues.length), 3);
    assert.deepEqual(errors, []);
    console.log('PASS: memo/note/dialog save, IME/repeat guards, edit regenerate/cancel, find next/previous and PDF zoom shortcuts');
  } finally { await browser.close(); }
})().catch(e => { console.error(e.stack); process.exitCode = 1; });
