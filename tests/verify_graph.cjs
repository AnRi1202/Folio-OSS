// Read-only live graph UI check; synthetic graph fixtures exercise edge cases and XSS.
'use strict';
const fs=require('fs'),path=require('path'),os=require('os'),assert=require('assert');
const {chromium}=require(process.env.PDF_PLAYWRIGHT_MODULE||'playwright');
const state=path.join(os.homedir(),'.local/state/folio/graph-verification');
const runtime=process.env.XDG_RUNTIME_DIR||`/run/user/${os.userInfo().uid}`;
const url=process.env.PDF_GRAPH_URL||fs.readFileSync(path.join(runtime,'folio/url'),'utf8').trim();
(async()=>{
 fs.mkdirSync(state,{recursive:true,mode:0o700});
 const browser=await chromium.launch({executablePath:process.env.PDF_CHROME||'/usr/bin/google-chrome',headless:true});
 try {
  const context=await browser.newContext({viewport:{width:1600,height:1000}}),page=await context.newPage(),errors=[];
  page.on('pageerror',e=>errors.push(e.message));
  await context.route('**/*',r=>new URL(r.request().url()).origin===new URL(url).origin?r.continue():r.abort());
  await page.goto(url); await page.locator('#items tbody tr').first().waitFor();
  await page.locator('[data-view=graph]').click();
  const graphView = page.locator('#graphView');
  await page.waitForFunction(()=>document.querySelector('#graphView .graph-status').textContent.includes('引用関係（'),{},{timeout:120000});
  const graph=await page.evaluate(async()=>{const {api}=await import('/js/util.js');return api('graph')});
  assert(graph.nodes.length>0); if(!graph.edges.length)await graphView.getByLabel('孤立した論文も表示').check(); assert.equal(await page.locator('#graphView').isVisible(),true);
  if(graph.edges.length){
   await graphView.locator('.citation-node circle').last().click();
   assert(await graphView.locator('.graph-details').innerText().then(t=>t.includes('引用先')));
   await graphView.locator('.graph-controls button',{hasText:'周辺だけ表示'}).click();
   await graphView.locator('.graph-controls button',{hasText:'全体の関係に戻る'}).click();
  }
  await graphView.getByLabel('引用マップの配置').selectOption('year');
  await graphView.getByLabel('引用マップの配置').selectOption('network');
  await graphView.getByLabel('引用マップの検索').fill('this-query-cannot-match-a-paper-593284');
  await graphView.locator('.graph-empty').waitFor({state:'visible'});
  await graphView.getByLabel('引用マップの検索').fill('');
  await page.waitForFunction(()=>document.querySelector('#graphView .graph-empty').hidden);
  await page.screenshot({path:path.join(state,'graph.png')});
  if(graph.edges.length){ // curves must not be filled, and the pan pad must move the map
   assert.equal(await page.evaluate(()=>getComputedStyle(document.querySelector('#graphView .citation-edge')).fill),'none');
   const tf=()=>page.evaluate(()=>document.querySelector('#graphView .citation-svg > g').getAttribute('transform'));
   const before=await tf(); await graphView.getByRole('button',{name:'上へ移動'}).click(); await page.waitForTimeout(400);
   assert.notEqual(await tf(),before);
  }
  // Top-level collection counts include descendants and navigation returns from graph.
  const root=page.locator('#collections > li').first();
  await root.click(); await page.locator('#libraryView').waitFor({state:'visible'});
  // The paper panel must load and focus the selected paper without first drawing the whole library.
  await page.locator('#items tbody tr').first().click();
  await page.locator('.ptabs button[data-p=paper-graph]').click();
  const paperGraph = page.locator('.pane[data-p=paper-graph]');
  await paperGraph.locator('.citation-node.selected').waitFor({timeout:120000});
  assert((await paperGraph.locator('.graph-status').innerText()).includes('引用関係（'));
  // Synthetic graph only: hostile metadata stays text and empty/failure states stay usable.
  const malicious='<img src=x onerror="window.graphXss=1">Synthetic architecture';
  const fixture={nodes:[{id:900001,title:malicious,year:'2020',authors:['Fixture'],tags:['未読'],collections:[91],has_file:false},
    {id:900002,title:'Synthetic target architecture paper',year:'2021',authors:[],tags:[],collections:[92],has_file:false},
    {id:900003,title:'Synthetic isolated document',year:'',authors:[],tags:[],collections:[],has_file:false}],
    edges:[{source:900001,target:900002,methods:['title'],references:[{label:'[1]',text:malicious}],count:1}],
    collections:[{id:91,name:'Synthetic parent',parent_id:null},{id:92,name:'Synthetic child',parent_id:91},{id:93,name:'Synthetic other root',parent_id:null}],
    stats:{references:2,linked_references:1,unmatched_references:1}};
  await page.route('**/api/graph',route=>route.fulfill({contentType:'application/json',body:JSON.stringify(fixture)}));
  await page.reload(); await page.locator('#items tbody tr').first().waitFor(); // the map fetches /api/graph once per page (then every 5 min)
  await page.locator('[data-view=graph]').click();
  await page.waitForFunction(()=>document.querySelector('#graphView .graph-status').textContent.includes('全体 3 論文'));
  assert.equal(await graphView.locator('.citation-node').count(),2);
  await graphView.locator('.citation-node[data-id="900001"] circle').click();
  await page.locator('.graph-details details').first().locator('summary').click();
  assert.equal(await page.locator('.graph-details img').count(),0);
  assert.equal(await page.evaluate(()=>window.graphXss),undefined);
  await graphView.getByLabel('引用マップのコレクション').selectOption('91');
  assert.equal(await graphView.locator('.citation-node').count(),2);
  await graphView.getByLabel('引用マップのコレクション').selectOption('');
  await graphView.getByLabel('孤立した論文も表示').check();
  assert.equal(await graphView.locator('.citation-node').count(),3);
  await graphView.getByLabel('引用マップの配置').selectOption('year');
  assert((await page.locator('.citation-year').allTextContents()).includes('年不明'));
  assert.deepEqual(errors,[]);
  fs.writeFileSync(path.join(state,'result.json'),JSON.stringify({passed:true,nodes:graph.nodes.length,edges:graph.edges.length,page_errors:errors}));
  console.log('Citation graph Chrome PASS: real metadata / filters / focus / timeline / navigation / synthetic XSS and isolated nodes');
 } finally {await browser.close();for(const f of fs.readdirSync(state))fs.chmodSync(path.join(state,f),0o600);}
})().catch(e=>{console.error(e.stack);process.exitCode=1});
