// Read-only browser check for math rendering and untrusted TeX.
'use strict';
const assert = require('assert'), fs = require('fs'), os = require('os'), path = require('path');
const { chromium } = require(process.env.PDF_PLAYWRIGHT_MODULE || 'playwright');
const runtime = process.env.XDG_RUNTIME_DIR || `/run/user/${os.userInfo().uid}`;
const url = fs.readFileSync(path.join(runtime, 'folio/url'), 'utf8').trim();
(async () => {
  const browser = await chromium.launch({ executablePath: process.env.PDF_CHROME || '/usr/bin/google-chrome', headless: true });
  try {
    const context = await browser.newContext(), page = await context.newPage(), errors = [];
    page.on('pageerror', e => errors.push(e.message));
    await context.route('**/*', r => new URL(r.request().url()).origin === new URL(url).origin ? r.continue() : r.abort());
    await page.goto(url);
    const result = await page.evaluate(async () => {
      const { setMarkdown } = await import('/js/util.js');
      const root = document.createElement('div'); document.body.append(root);
      setMarkdown(root, 'inline $x_i^2$ and \\(\\frac{a}{b}\\)\n\n$$\\sum_{i=1}^n x_i$$\n\n`$code$`\n\n$\\href{javascript:alert(1)}{bad}$');
      return { count: root.querySelectorAll('math').length, fraction: !!root.querySelector('mfrac'), superscript: !!root.querySelector('msubsup'),
        code: root.querySelector('code')?.textContent, unsafe: root.querySelectorAll('a[href^="javascript:"], script').length };
    });
    assert.deepStrictEqual(result, { count: 4, fraction: true, superscript: true, code: '$code$', unsafe: 0 });
    assert.deepStrictEqual(errors, []);
    console.log('MathML: inline / display / code / unsafe TeX PASS');
  } finally { await browser.close(); }
})().catch(e => { console.error(e); process.exitCode = 1; });
