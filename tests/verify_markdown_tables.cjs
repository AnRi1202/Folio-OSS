// Uses authenticated UI assets; no library writes or external traffic.
const fs = require('fs'), assert = require('assert');
const { chromium } = require(process.env.PDF_PLAYWRIGHT_MODULE || 'playwright');
(async () => {
 const url = fs.readFileSync(`/run/user/${process.getuid()}/folio/url`, 'utf8').trim();
 const browser = await chromium.launch({ executablePath: '/usr/bin/google-chrome', headless: true });
 try {
  const context = await browser.newContext();
  await context.route('**/*', route => new URL(route.request().url()).origin === new URL(url).origin && route.request().method() === 'GET' ? route.continue() : route.abort());
  const page = await context.newPage(), errors = []; page.on('pageerror', e => errors.push(e.message));
  await page.goto(url);
  const result = await page.evaluate(async () => {
   const { setMarkdown, markdown } = await import('/js/util.js');
   const el = document.createElement('div'); el.className = 'md'; el.style.width = '320px'; document.body.append(el);
   setMarkdown(el, '| 観点 | 本論文のCCA＋フレームワーク | 一般的なCGRA | 固定機能ASIC |\n\n|---|:---:|---:|---|\n\n| 計算器 | **演算器**を配列状に接続 | 粗粒度の演算器 | 固定する |\n\n| 再構成 | 部分グラフごと | 複数の処理 | 変更しない |\n\n| CPUとの関係 | 密結合 | 設計次第 | 設計次第 |\n\n| 処理の割当て | コンパイラ | 事前配置 | 設計時 |\n\n後続の文章');
   const wrapper = el.querySelector('.md-table');
   const result = { tables: el.querySelectorAll('table').length, rows: el.querySelectorAll('tbody tr').length, headers: el.querySelectorAll('th').length, bold: el.querySelector('td b')?.textContent, tail: el.lastElementChild.textContent, scroll: wrapper.scrollWidth > wrapper.clientWidth, width: wrapper.clientWidth };
   const secure = document.createElement('div'); setMarkdown(secure, '| A | B |\n|---|---|\n| <img src=x onerror=alert(1)> | `a|b` |');
   result.safe = !secure.querySelector('img') && secure.querySelector('code')?.textContent === 'a|b';
   result.prose = !markdown('a | b\nordinary prose').includes('<table>');
   result.fenced = !markdown('```\n| A | B |\n|---|---|\n```').includes('<table>');
   return result;
  });
  assert.equal(result.tables, 1); assert.equal(result.rows, 4); assert.equal(result.headers, 4); assert.equal(result.bold, '演算器'); assert.equal(result.tail, '後続の文章'); assert.ok(result.scroll); assert.ok(result.width <= 320); assert.ok(result.safe); assert.ok(result.prose); assert.ok(result.fenced); assert.deepEqual(errors, []);
  console.log('PASS: spaced Markdown table, inline formatting, panel overflow, escaping, code and prose');
 } finally { await browser.close(); }
})().catch(e => { console.error(e); process.exitCode = 1; });
