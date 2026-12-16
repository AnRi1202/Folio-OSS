// Read-only browser check of the conference directory.
'use strict';
const fs=require('fs'),os=require('os'),assert=require('assert');
const {chromium}=require(process.env.PDF_PLAYWRIGHT_MODULE||'playwright');
const url=fs.readFileSync(`/run/user/${os.userInfo().uid}/folio/url`,'utf8').trim();
(async()=>{
 const browser=await chromium.launch({executablePath:'/usr/bin/google-chrome',headless:true});
 try{
  const context=await browser.newContext({viewport:{width:1500,height:900}}),page=await context.newPage(),errors=[];
  page.on('pageerror',e=>errors.push(e.message));
  await context.route('**/*',r=>new URL(r.request().url()).origin===new URL(url).origin?r.continue():r.abort());
  await page.goto(url);await page.locator('#items tbody tr').first().waitFor();
  await page.locator('[data-view=venues]').click();
  await page.locator('.venue-card[data-venue="ISCAS"]').waitFor();
  assert.equal(await page.locator('.venue-card').count(),8);
  const search=page.getByLabel('学会を検索');await search.fill('ICCAD');
  assert.equal(await page.locator('.venue-card').count(),1);
  assert((await page.locator('.venue-card').innerText()).includes('2024 Best Paper'));
  assert((await page.locator('.venue-card a[href^="https://2024.iccad.com/"]').count())>0);
  await search.fill('not-a-conference-482937');assert.equal(await page.locator('.venue-card').count(),0);
  assert((await page.locator('#venuesView').innerText()).includes('詳細情報はまだ登録されていません'));
  await search.fill('ISCAS');await page.locator('.venue-card button').click();
  await page.waitForFunction(()=>document.querySelector('#q').value==='ISCAS' && !document.querySelector('#libraryView').hidden);
  assert.deepEqual(errors,[]);console.log('Conference directory Chrome PASS');
 }finally{await browser.close()}
})().catch(e=>{console.error(e.stack);process.exitCode=1});
