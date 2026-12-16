// Read-only live directory check plus synthetic browser fixtures for editable profiles and XSS.
'use strict';
const fs=require('fs'),path=require('path'),os=require('os'),assert=require('assert');
const {chromium}=require(process.env.PDF_PLAYWRIGHT_MODULE||'playwright');
const state=path.join(os.homedir(),'.local/state/folio/people-verification');
const url=fs.readFileSync(`/run/user/${os.userInfo().uid}/folio/url`,'utf8').trim();
(async()=>{
 fs.mkdirSync(state,{recursive:true,mode:0o700});const browser=await chromium.launch({executablePath:'/usr/bin/google-chrome',headless:true});
 try{
  const context=await browser.newContext({viewport:{width:1600,height:1000}}),page=await context.newPage(),errors=[];
  page.on('pageerror',e=>errors.push(e.message));
  await context.route('**/*',r=>new URL(r.request().url()).origin===new URL(url).origin?r.continue():r.abort());
  await page.goto(url);await page.locator('#items tbody tr').first().waitFor();
  await page.locator('[data-view=people]').click();await page.locator('.person-card').first().waitFor();
  const count=await page.locator('.person-card').count();assert(count>0);
  assert((await page.locator('.person-card').first().boundingBox()).height>200,'cards must retain their content height');
  await page.getByLabel('志望度で絞り込み').selectOption('高');assert(await page.locator('.person-card').count()>0);
  await page.getByLabel('志望度で絞り込み').selectOption('');
  await page.getByLabel('教授・研究室の検索').fill('not-a-professor-682737');await page.locator('.people-grid .empty').waitFor();
  await page.getByLabel('教授・研究室の検索').fill('');await page.locator('.person-card').first().waitFor();
  const portrait=page.locator('.person-card:has(.portrait-thumbnail)').first();
  if(await portrait.count()){
   await portrait.scrollIntoViewIfNeeded();await portrait.locator('.person-card-main').click();
   await page.locator('.person-detail .person-portrait').waitFor();
   await page.waitForFunction(()=>document.querySelector('.person-detail .person-portrait')?.naturalWidth>0);
  }else await page.locator('.person-card-main').first().click();
  await page.locator('.person-detail').waitFor({state:'visible'});
  await page.screenshot({path:path.join(state,'people.png')});
  const malicious='<img src=x onerror="window.peopleXss=1"> Synthetic Professor';
  let fixture={id:900001,name:malicious,university:'Synthetic University',lab:'Synthetic Lab',homepage:'javascript:alert(1)',personal_url:'https://example.edu/faculty',field:'CGRA',keywords:['Synthetic'],priority:'高',summary:malicious,representative:'Synthetic paper',notes:'local note',aliases:[],source_url:'',source_rows:[{row:2,cells:{Professor:malicious}}],images:[],image_roles:[],papers:[],paper_count:0,confirmed_count:0};
  await page.route('**/api/people',route=>route.fulfill({contentType:'application/json',body:JSON.stringify([fixture])}));
  await page.route('**/api/people/900001',async route=>{
   if(route.request().method()==='POST'){fixture={...fixture,...route.request().postDataJSON()};for(const k of ['keywords','aliases'])if(typeof fixture[k]==='string')fixture[k]=fixture[k].split(';').map(s=>s.trim()).filter(Boolean);}
   await route.fulfill({contentType:'application/json',body:JSON.stringify(fixture)});
  });
  await page.locator('.people-controls button',{hasText:'更新'}).click();
  await page.locator('.person-card[data-person="900001"] .person-card-main').click();
  await page.waitForFunction(()=>document.querySelector('.person-detail h2')?.textContent.includes('Synthetic Professor'));
  assert.equal(await page.locator('.person-detail img').count(),0);
  assert.equal(await page.locator('#peopleView a[href^="javascript:"]').count(),0);
  assert.equal(await page.evaluate(()=>window.peopleXss),undefined);
  await page.locator('.person-detail button',{hasText:'編集',exact:true}).click();
  await page.getByLabel('研究内容',{exact:true}).fill('Edited synthetic research');
  await page.locator('#dlg button',{hasText:'保存',exact:true}).click();
  await page.locator('#dlg').waitFor({state:'hidden'});
  assert.deepEqual(errors,[]);
  fs.writeFileSync(path.join(state,'result.json'),JSON.stringify({passed:true,profiles:count,page_errors:errors}));
  console.log('People Chrome PASS: real directory / filters / profile / local images / synthetic editing and XSS');
 }finally{await browser.close();for(const f of fs.readdirSync(state))fs.chmodSync(path.join(state,f),0o600);}
})().catch(e=>{console.error(e.stack);process.exitCode=1});
