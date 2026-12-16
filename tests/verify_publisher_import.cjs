// Browser-only manual PDF check: requests are mocked; no library writes or publisher/AI traffic.
const fs = require('fs'), assert = require('assert');
const { chromium } = require(process.env.PDF_PLAYWRIGHT_MODULE || 'playwright');
(async () => {
  const url = process.env.FOLIO_TEST_URL || fs.readFileSync(`/run/user/${process.getuid()}/folio/url`, 'utf8').trim();
  const browser = await chromium.launch({ executablePath: '/usr/bin/google-chrome', headless: true });
  try {
    const context = await browser.newContext(); const uploads = [], identifiers = [];
    await context.route('**/*', async route => {
      const req = route.request(), u = new URL(req.url());
      if (u.origin !== new URL(url).origin) return route.abort();
      if (req.method() !== 'GET') {
        if (u.pathname === '/api/import/identifier') {
          identifiers.push(req.postDataJSON());
          return route.fulfill({ status: 400, json: { error: '出版社のアクセス制限（合成テスト）' } });
        }
        if (u.pathname === '/api/import') {
          uploads.push(Object.fromEntries(u.searchParams));
          return route.fulfill({ json: { created: false, id: null } });
        }
        return route.abort();
      }
      return route.continue();
    });
    const page = await context.newPage(), errors = [];
    page.on('pageerror', e => errors.push(e.message));
    await page.goto(url, { waitUntil: 'networkidle' });
    await page.evaluate(() => localStorage.setItem('wb-ai-consent', 'true'));
    for (const [input, source, doi, summary] of [
      ['https://dl.acm.org/doi/10.1145/1234.5678?tracking=remove', 'https://dl.acm.org/doi/10.1145/1234.5678', '10.1145/1234.5678', false],
      ['10.1109/example', 'https://doi.org/10.1109/example', '10.1109/example', true],
      ['https://ieeexplore.ieee.org/document/123?tracking=remove', 'https://ieeexplore.ieee.org/document/123', undefined, false],
      ['https://doi.org/10.1145/demo', 'https://doi.org/10.1145/demo', '10.1145/demo', true],
    ]) {
      await page.locator(summary ? '#addSummary' : '#addId').click();
      await page.locator('#dlg input').fill(input);
      await page.locator('#dlg input').press('Meta+Enter');
      await page.getByRole('heading', { name: summary ? 'PDFを渡して要約を続ける' : 'PDFを渡して追加を続ける' }).waitFor();
      assert.equal(await page.getByRole('link', { name: '出版社のページを開く ↗' }).getAttribute('href'), source);
      const request = page.waitForRequest(r => new URL(r.url()).pathname === '/api/import');
      if (summary) {
        await page.locator('#dlg .empty').evaluate(el => {
          const data = new DataTransfer(); data.items.add(new File(['%PDF-1.4 synthetic'], 'synthetic.pdf', { type: 'application/pdf' }));
          el.dispatchEvent(new DragEvent('drop', { dataTransfer: data, bubbles: true, cancelable: true }));
        });
      } else {
        await page.locator('#dlg input[type=file]').setInputFiles({ name: 'synthetic.pdf', mimeType: 'application/pdf', buffer: Buffer.from('%PDF-1.4 synthetic') });
      }
      await request; await page.locator('.import-result').last().waitFor();
      const uploaded = uploads.at(-1);
      assert.equal(uploaded.url, source); assert.equal(uploaded.doi, doi);
      assert.equal(uploaded.summary === '1', summary);
      assert.equal(identifiers.length, 0);
      if (summary) assert.equal(uploaded.consent, '1');
    }
    assert.equal(uploads.length, 4); assert.equal(identifiers.length, 0); assert.deepEqual(errors, []);
    console.log('PASS: IEEE and ACM links and DOIs go directly to manual file selection or drop, no identifier request');
  } finally { await browser.close(); }
})().catch(e => { console.error(e.stack); process.exitCode = 1; });
