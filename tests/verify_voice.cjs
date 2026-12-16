// Exercise the chat composer without recording audio or writing to the library.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const { chromium } = require(process.env.PDF_PLAYWRIGHT_MODULE || 'playwright');

(async () => {
  const url = fs.readFileSync(`/run/user/${process.getuid()}/folio/url`, 'utf8').trim();
  const browser = await chromium.launch({ executablePath: process.env.PDF_CHROME || '/usr/bin/google-chrome' });
  try {
    const page = await browser.newPage({ viewport: { width: 1400, height: 900 } });
    await page.route('**/*', route => {
      const req = route.request();
      return req.method() === 'GET' && new URL(req.url()).origin === new URL(url).origin
        ? route.continue() : route.abort();
    });
    await page.addInitScript(() => {
      window.SpeechRecognition = class {
        processLocally = false;
        static async available({ langs, processLocally }) {
          if (langs[0] !== 'ja-JP' || !processLocally) throw Error('unexpected language options');
          return window.testVoiceAvailability || 'unavailable';
        }
        static async install() {
          window.testVoiceInstall = true;
          return true;
        }
        start() { window.testVoice = this; }
        stop() { this.onend(); }
        abort() { this.onend(); }
      };
    });
    page.once('dialog', dialog => dialog.accept());
    const response = await page.goto(url);
    assert.match(response.headers()['permissions-policy'], /microphone=\(self\)/);
    await page.waitForFunction(() => typeof document.querySelector('.ptabs button[data-p=ai]')?.onclick === 'function');
    await page.locator('.ptabs button[data-p=ai]').click();
    const input = page.locator('textarea.ask');
    const voice = page.getByRole('button', { name: '音声入力', exact: true });
    await input.fill('先頭末尾');
    await input.evaluate(el => el.setSelectionRange(2, 2));
    await voice.click();
    await page.evaluate(() => window.testVoice.onresult({ resultIndex: 0, results: [
      Object.assign([{ transcript: '質問' }], { isFinal: true })
    ] }));
    assert.equal(await input.inputValue(), '先頭質問末尾');
    await page.getByRole('button', { name: '音声入力を停止' }).click();
    assert.equal(await voice.getAttribute('aria-pressed'), 'false');
    await voice.click();
    await page.evaluate(() => window.testVoice.onerror({ error: 'not-allowed' }));
    assert.equal(await voice.getAttribute('aria-pressed'), 'false');
    await voice.click();
    await page.evaluate(() => window.testVoice.onerror({ error: 'network' }));
    await page.getByText(/音声認識サービスに接続できませんでした/).waitFor();
    await page.evaluate(() => { window.testVoiceAvailability = 'downloadable'; });
    await voice.click();
    await page.waitForFunction(() => window.testVoiceInstall && window.testVoice.processLocally);
    await page.getByRole('button', { name: '音声入力を停止' }).click();
    assert.equal(await voice.getAttribute('aria-pressed'), 'false');
    console.log('Chrome voice composer checks passed');
  } finally { await browser.close(); }
})().catch(error => { console.error(error.message); process.exitCode = 1; });
