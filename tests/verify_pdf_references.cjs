// Chrome integration with a synthetic reader item. All API requests are intercepted.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const { execFileSync } = require('node:child_process');
const path = require('node:path');
const { chromium } = require(process.env.PDF_PLAYWRIGHT_MODULE || 'playwright');

const fixture = JSON.parse(execFileSync(process.env.PDF_PYTHON || './.venv/bin/python', ['-c', `
import base64, io, json
from reportlab.pdfgen import canvas
from worker import analyze, main as dispatch

out = io.BytesIO()
c = canvas.Canvas(out, pagesize=(600, 800))
c.drawString(175, 540, 'See Fig.1.')
c.linkRect('', 'figure', (197, 537, 227, 553), relative=0, thickness=0)
c.drawString(175, 490, 'See Table II.')
c.drawString(175, 440, 'Prior work [7].')
c.drawString(175, 390, 'See Fig.2b for the second circuit.')
c.showPage()
c.bookmarkPage('figure', fit='Fit')
c.setFillColorRGB(.9, .94, .98)
c.rect(330, 185, 230, 140, fill=1, stroke=0)
c.setFillColorRGB(.1, .25, .47)
for x, label in [(345, 'Input'), (420, 'Encoder'), (495, 'Output')]:
    c.roundRect(x, 237, 55, 30, 5, fill=0, stroke=1)
    c.drawCentredString(x + 27, 247, label)
c.line(400, 252, 420, 252)
c.line(475, 252, 495, 252)
c.drawString(330, 164, 'Fig.1: Circuit block diagram')
c.showPage()
c.drawString(175, 500, 'TABLE II. Measured results')
c.drawString(320, 210, 'Fig. 2. Second circuit')
c.showPage()
c.drawString(175, 500, '[7] Printed reference entry')
c.save()
data = out.getvalue()
pdf = base64.b64encode(data).decode()
info = analyze(data)
layers = [dispatch(dict(op='textlayer', pdf=pdf, page=n)) for n in range(4)]
images = [dispatch(dict(op='render', pdf=pdf, page=n, scale=2))['image'] for n in range(4)]
print(json.dumps(dict(info=info, layers=layers, images=images)))
`], { cwd: path.join(__dirname, '..'), encoding: 'utf8' }));
const item = {
  id: 999999, title: 'Reference preview fixture', has_file: true, authors: [], tags: [],
  geometry: fixture.info.pages,
};

(async () => {
  const url = fs.readFileSync(`/run/user/${process.getuid()}/folio/url`, 'utf8').trim();
  const origin = new URL(url).origin;
  const browser = await chromium.launch({ executablePath: process.env.PDF_CHROME || '/usr/bin/google-chrome' });
  try {
    const page = await browser.newPage({ viewport: { width: 1400, height: 950 } });
    page.setDefaultTimeout(8000);
    const errors = [];
    page.on('pageerror', error => { errors.push(error.message); console.error(error.message); });
    await page.route('**/*', route => {
      const request = route.request(), u = new URL(request.url()), path = u.pathname;
      if (u.origin !== origin) return route.abort();
      if (!path.startsWith('/api/')) return route.continue();
      if (path === '/api/state') return route.fulfill({ json: { counts: {}, ai: {}, colors: [] } });
      if (path === '/api/items') return route.fulfill({ json: [item] });
      if (path === `/api/items/${item.id}`) return route.fulfill({ json: item });
      const n = +path.split('/').at(-1);
      if (path.startsWith(`/api/items/${item.id}/page/`)) return route.fulfill({ body: Buffer.from(fixture.images[n], 'base64'), contentType: 'image/png' });
      if (path.startsWith(`/api/items/${item.id}/text/`)) return route.fulfill({ json: fixture.layers[n] });
      if (path.endsWith('/printed-refs')) return route.fulfill({ json: [{ label: '7', text: 'Printed reference entry', page: 3, top: 514 }] });
      if (path === '/api/find') {
        const term = u.searchParams.get('q').toLowerCase();
        return route.fulfill({ json: fixture.info.texts.flatMap((t, page) => t.toLowerCase().includes(term) ? [{ page }] : []) });
      }
      return route.fulfill({ json: [] });
    });
    await page.goto(url);
    await page.locator('#items tbody tr').dblclick();
    const scroller = page.locator('.reader .pages');
    const readPosition = () => scroller.evaluate(el => ({ top: el.scrollTop, left: el.scrollLeft }));
    const figure = page.getByRole('link', { name: 'PDF内の参照先 p.2' });
    const table = page.getByRole('link', { name: 'Table II', exact: true });
    const tooltip = page.locator('.pdf-reference-preview');
    await figure.hover();
    await tooltip.locator('img').waitFor();
    assert.match(await tooltip.innerText(), /p\.2/);
    await tooltip.getByText('Fig.1: Circuit block diagram', { exact: true }).waitFor();
    const image = tooltip.locator('img'), viewport = tooltip.locator('.pdf-reference-image');
    assert((await tooltip.boundingBox()).width > 650);
    const initial = await viewport.evaluate(el => ({ left: el.scrollLeft, top: el.scrollTop }));
    assert(initial.left > 0 && initial.top > 0);
    const originalWidth = (await image.boundingBox()).width;
    if (process.env.PDF_REFERENCE_SCREENSHOT) await page.screenshot({ path: process.env.PDF_REFERENCE_SCREENSHOT });
    await viewport.hover();
    await page.waitForTimeout(400);
    assert(await tooltip.isVisible());
    await page.mouse.wheel(0, -160);
    await page.waitForFunction(width => document.querySelector('.pdf-reference-image img')?.offsetWidth > width, originalWidth);
    const largerWidth = (await image.boundingBox()).width;
    const viewBox = await viewport.boundingBox();
    const scrollBeforeDrag = await viewport.evaluate(el => el.scrollTop);
    await page.mouse.move(viewBox.x + viewBox.width / 2, viewBox.y + viewBox.height / 2);
    await page.mouse.down();
    await page.mouse.move(viewBox.x + viewBox.width / 2, viewBox.y + viewBox.height / 2 + 55, { steps: 5 });
    await page.mouse.up();
    assert((await viewport.evaluate(el => el.scrollTop)) < scrollBeforeDrag);
    await tooltip.getByTitle('プレビューを縮小').click();
    assert((await image.boundingBox()).width < largerWidth);
    await tooltip.getByTitle('ページ全体を表示').click();
    assert((await image.boundingBox()).width < originalWidth);
    await page.mouse.move(5, 5);
    await tooltip.waitFor({ state: 'hidden' });
    await table.hover();
    await tooltip.getByText('TABLE II. Measured results').waitFor();
    await page.mouse.move(5, 5);
    await tooltip.waitFor({ state: 'hidden' });
    await page.locator('.page[data-n="0"] .cite').hover();
    await tooltip.getByText('Printed reference entry').waitFor();
    await page.mouse.move(5, 5);
    await tooltip.waitFor({ state: 'hidden' });
    await page.getByRole('link', { name: 'Fig.2b', exact: true }).hover();
    await tooltip.getByText('Fig. 2. Second circuit', { exact: true }).waitFor();
    await page.mouse.move(5, 5);
    await tooltip.waitFor({ state: 'hidden' });
    assert.equal(await page.evaluate(() => history.state.readerPosition), undefined);

    // Exercise both axes with a zoomed reader and an actual Chrome back/forward navigation.
    const zoom = page.locator('.reader').getByTitle('拡大', { exact: true });
    for (let i = 0; i < 3; i++) await zoom.click();
    await scroller.evaluate(el => el.scrollTo({ top: 65, left: 55 }));
    const start = await readPosition();
    assert(start.top > 0 && start.left > 0);
    await figure.click();
    await page.waitForFunction(() => document.querySelector('.reader .pageno').value === '2');
    const destination = await readPosition();
    assert(destination.top > start.top);
    assert(await page.locator('#card').isHidden());
    const cdp = await page.context().newCDPSession(page);
    await cdp.send('Input.dispatchMouseEvent', { type: 'mousePressed', x: 400, y: 400, button: 'back', buttons: 8, clickCount: 1 });
    await cdp.send('Input.dispatchMouseEvent', { type: 'mouseReleased', x: 400, y: 400, button: 'back', clickCount: 1 });
    await page.waitForFunction(({ top, left }) => {
      const el = document.querySelector('.reader .pages');
      return el.scrollTop === top && el.scrollLeft === left;
    }, start);
    await page.goForward();
    await page.waitForFunction(top => document.querySelector('.reader .pages').scrollTop === top, destination.top);
    assert.deepEqual(await readPosition(), destination);

    await page.goBack();
    await table.click();
    await page.waitForFunction(() => document.querySelector('.reader .pageno').value === '3');
    assert((await readPosition()).top > destination.top);
    assert(await page.locator('#card').isHidden());
    await page.goBack();
    await page.waitForFunction(top => document.querySelector('.reader .pages').scrollTop === top, start.top);
    await page.locator('.page[data-n="0"] .cite').click();
    await page.locator('#card .citecard').waitFor();
    assert.equal((await readPosition()).top, start.top);
    assert.deepEqual(errors, []);
    console.log('Chrome PDF references: figure and table direct jumps, citation cards, hover zoom and pan, back and forward');
  } finally { await browser.close(); }
})().catch(error => { console.error(error.message); process.exitCode = 1; });
