// Real Chrome, synthetic writes only; existing library is read-only.
const fs=require('fs'),os=require('os'),path=require('path'),assert=require('assert');
const {chromium}=require(process.env.PDF_PLAYWRIGHT_MODULE || 'playwright');
(async()=>{
 const url=fs.readFileSync(path.join(process.env.XDG_RUNTIME_DIR||`/run/user/${os.userInfo().uid}`,'folio/url'),'utf8').trim();
 const browser=await chromium.launch({executablePath:'/usr/bin/google-chrome',headless:true});
 try {
 const context=await browser.newContext();const page=await context.newPage();let posted,events=[];const errors=[];
 page.on('pageerror',e=>errors.push(e.message));
 await context.route('**/*',async r=>{
  const u=new URL(r.request().url());if(u.origin!==new URL(url).origin)return r.abort();
  if(u.pathname==='/api/reading'){
   if(r.request().method()==='POST'){posted=r.request().postDataJSON();events=[{...posted,id:1,recorded_at:new Date().toISOString()}];return r.fulfill({json:events[0]});}
   return r.fulfill({json:{events,notice:'閲覧・ハイライトは読了を意味しません。'}});
  }
  if(r.request().method()!=='GET') return r.fulfill({json:{}});
  return r.continue();
 });
 await page.goto(url);await page.locator('#items tbody tr').first().waitFor();
 await page.locator('#items tbody tr').first().click();
 await page.locator('[data-pane="info"], [data-p="info"]').first().count();
 const tab=page.getByRole('button',{name:'情報',exact:true});
 if(await tab.count())await tab.click();
 const summary=page.getByText('読書履歴・予定',{exact:true});await summary.waitFor();await summary.click();
 await page.getByRole('button',{name:'読了を記録',exact:true}).click();
 await page.locator('#dlgBody input').first().fill('2026-10-29');
 await page.getByRole('button',{name:'記録',exact:true}).click();
 await page.waitForFunction(()=>document.body.textContent.includes('読了（本人申告）'));
 assert.equal(posted.precision,'date');assert.equal(posted.occurred_at,'2026-10-29');assert.equal(posted.kind,'finished');assert.deepEqual(errors,[]);
 console.log('PASS reading UI: explicit date, record payload, history, no page errors; writes mocked');
 }finally{await browser.close();}
})().catch(e=>{console.error(e.message);process.exit(1);});
