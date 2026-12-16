// Pasting a screenshot into the AI question box: thumbnail, sent with the question, only its count saved.
// PDF_PLAYWRIGHT_MODULE=/path/to/playwright node tests/verify_paste_image.cjs
// AI replies and conversation saves are synthetic; no library writes or external traffic.
const fs = require('fs'), assert = require('assert');
const { chromium } = require(process.env.PDF_PLAYWRIGHT_MODULE || 'playwright');
(async () => {
 const url = fs.readFileSync(`/run/user/${process.getuid()}/folio/url`, 'utf8').trim(), origin = new URL(url).origin;
 const browser = await chromium.launch({ executablePath: process.env.PDF_CHROME || '/usr/bin/google-chrome', headless: true });
 try {
  const context = await browser.newContext({ viewport: { width: 1400, height: 900 } });
  await context.addInitScript(() => { localStorage.setItem('wb-ai-consent', 'true'); localStorage.setItem('wb-ai-provider', '"local"'); });
  const chats = [], saves = [];
  await context.route('**/*', route => {
   const req = route.request(), u = new URL(req.url());
   if (u.origin !== origin) return route.abort();
   if (req.method() === 'GET') return route.continue();
   if (u.pathname === '/api/ai/chat') { chats.push(req.postDataJSON()); return route.fulfill({ contentType: 'application/x-ndjson', body: '{"text":"図の説明です"}\n{"done":true}\n' }); }
   if (u.pathname.startsWith('/api/conversations')) { saves.push(req.postDataJSON()); return route.fulfill({ contentType: 'application/json', body: '{"id":999999}' }); }
   return route.abort();
  });
  const page = await context.newPage(), errors = []; page.on('pageerror', e => errors.push(e.message));
  await page.goto(url);
  await page.evaluate(async () => (await import('/js/util.js')).bus.emit('show-pane', 'ai'));
  const input = page.locator('.pane[data-p=ai] textarea.ask');
  await input.waitFor();
  const paste = (width, height, color) => input.evaluate(async (el, [width, height, color]) => {
   const canvas = Object.assign(document.createElement('canvas'), { width, height }), ctx = canvas.getContext('2d');
   ctx.fillStyle = '#fff'; ctx.fillRect(0, 0, width, height); ctx.fillStyle = color; ctx.fillRect(width / 30, height / 10, height * .8, height * .8);
   const blob = await new Promise(r => canvas.toBlob(r, 'image/png')), data = new DataTransfer();
   data.items.add(new File([blob], 'screenshot.png', { type: 'image/png' }));
   el.dispatchEvent(new ClipboardEvent('paste', { clipboardData: data, bubbles: true, cancelable: true }));
  }, [width, height, color]);
  await paste(3000, 1000, '#c00');  // scaled down to 2000 px on the long side before sending
  await page.locator('.pane[data-p=ai] .chip.img img').waitFor();
  await input.fill('この図は何？');
  await input.press('Enter');
  await page.locator('.pane[data-p=ai] .msg.assistant .md', { hasText: '図の説明です' }).waitFor();
  const last = chats[0].messages.at(-1);
  assert.equal(last.content, 'この図は何？'); assert.equal(last.images.length, 1); assert.match(last.images[0], /^data:image\/png;base64,/);
  const size = await page.evaluate(src => new Promise(r => { const i = new Image(); i.onload = () => r([i.width, i.height]); i.src = src; }), last.images[0]);
  assert.deepEqual(size, [2000, 667]);
  assert.equal(await page.locator('.pane[data-p=ai] .msg.user .msg-images img').count(), 1);
  assert.equal(await page.locator('.pane[data-p=ai] .chip.img').count(), 0, 'composer is cleared after sending');
  const saved = saves.at(-1).messages.find(m => m.role === 'user');
  assert.equal(saved.image_count, 1); assert.ok(!('images' in saved), 'image data is not saved');
  // Cursor Agent cannot take images: refused before anything is sent
  await page.selectOption('.pane[data-p=ai] select[aria-label="AI接続先"]', 'cursor');
  await paste(800, 600, '#06c');
  await page.locator('.pane[data-p=ai] .chip.img').waitFor();
  await input.fill('これは？'); await input.press('Enter');
  await page.locator('.toast', { hasText: 'Cursor Agent には画像を送れません' }).waitFor();
  assert.equal(chats.length, 1); assert.equal(await page.locator('.pane[data-p=ai] .chip.img').count(), 1, 'image kept for another provider');
  if (process.env.FOLIO_SHOT) await page.screenshot({ path: process.env.FOLIO_SHOT });  // optional, for a look
  assert.deepEqual(errors, []);
  console.log('PASS: paste → thumbnail → sent as PNG (scaled to 2000 px), shown in the question, only image_count saved, Cursor refused');
 } finally { await browser.close(); }
})().catch(e => { console.error(e); process.exitCode = 1; });
