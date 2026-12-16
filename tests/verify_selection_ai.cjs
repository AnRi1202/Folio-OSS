// Real selection popup and AI conversation controls; all writes/AI blocked.
const fs=require('fs'),assert=require('assert');
const {chromium}=require(process.env.PDF_PLAYWRIGHT_MODULE || 'playwright');
(async()=>{
const url=fs.readFileSync(`/run/user/${process.getuid()}/folio/url`,'utf8').trim();
const b=await chromium.launch({executablePath:'/usr/bin/google-chrome',headless:true});
try{
 const c=await b.newContext(), errors=[], writes=[];
 await c.route('**/*',r=>{
 const req=r.request(),u=new URL(req.url());
 if(u.origin!==new URL(url).origin)return r.abort();
 if(req.method()!=='GET'){writes.push(u.pathname);return r.fulfill({json:{}});}
 if(u.pathname==='/api/conversations')return r.fulfill({json:[]});
 return r.continue();
 });
 const p=await c.newPage();p.on('pageerror',e=>errors.push(e.message));
 await p.goto(url);await p.locator('#items tbody tr').first().waitFor();
 const select=text=>p.evaluate(async text=>{const {bus}=await import('/js/util.js');bus.emit('selection',{}, {text,page:0,rects:[[0,0,10,10]],context:text,anchor:{clientX:300,clientY:300,left:300,top:300,right:400,bottom:320}});},text);
 const requests=[];
 await p.route('**/api/web-search',r=>{
   const body=r.request().postDataJSON();requests.push(body);
   if(body.query==='offline')return r.fulfill({status:502,json:{error:'Offline'}});
   if(body.query==='empty')return r.fulfill({json:[]});
   return r.fulfill({json:[{url:'https://example.org/',title:'<b>Title</b>',snippet:'<img src=x>'},
     {url:'javascript:void(0)',title:'invalid'}]});
 });
 await p.locator('.ptabs [data-p=web]').click();
 const query=p.locator('#webQuery');
 await query.fill('  Synthetic   web search  ');
 assert.equal(requests.length,0);
 await query.press('Enter');
 await p.locator('#webResults li').first().waitFor();
 assert.deepEqual(requests,[{query:'Synthetic web search'}]);
 assert.equal(await p.locator('#webResults li').count(),1);
 assert.equal(await p.locator('#webResults img, #webResults b').count(),0);
 assert.equal(await p.locator('#webResults a').getAttribute('target'),'_blank');
 assert.match(await p.locator('#webResults a').getAttribute('rel'),/noreferrer/);
 await query.fill('empty');await p.locator('#webSearch button').click();
 await p.locator('#webStatus').filter({hasText:'該当する結果がありません'}).waitFor();
 await query.fill('offline');await query.press('Enter');
 await p.locator('#webStatus').filter({hasText:'Offline'}).waitFor();
 assert.equal(await p.locator('#webResults li').count(),0);
 await p.locator('#q').fill('synthetic');
 await p.locator('#searchWeb').click();
 await p.locator('#webResults li').first().waitFor();
 assert.deepEqual(requests.at(-1),{query:'synthetic'});
 await p.locator('#togglePanel').click();
 await select('Selected term');
 await p.locator('#popup').getByRole('button',{name:'Web検索',exact:true}).click();
 await p.locator('#webResults li').first().waitFor();
 assert.deepEqual(requests.at(-1),{query:'Selected term'});
 assert.equal(await query.inputValue(),'Selected term');
 assert.equal(await p.locator('#popup').isVisible(),false);
 await p.locator('#q').fill('');
 console.log('PASS direct Web search: input, empty, failure, safe links, top bar, selection, collapsed panel');
 await select('First synthetic selection.');
 assert.equal(await p.locator('#popup').getByRole('button',{name:'説明',exact:true}).count(),0);
 await p.locator('#popup').getByRole('button',{name:'AIに追加',exact:true}).click();
 await p.locator('.chip.sel').filter({hasText:'First synthetic'}).waitFor();
 await p.locator('textarea.ask').fill('Previous draft');
 await select('Second synthetic selection.');
 await p.locator('#popup').getByRole('button',{name:'新規AIへ',exact:true}).click();
 assert.equal(await p.locator('.chip.sel').count(),1);
 assert((await p.locator('.chip.sel').innerText()).includes('Second synthetic'));
 assert.equal(await p.locator('textarea.ask').inputValue(),'');
 assert.equal(await p.locator('#popup').isVisible(),false);
 assert.deepEqual(errors,[]);assert(!writes.includes('/api/ai/chat'));
 console.log('PASS selection popup: explain removed, current/new AI selection, clean new draft, no automatic AI calls or page errors');
}finally{await b.close();}
})().catch(e=>{console.error(e);process.exit(1);});
