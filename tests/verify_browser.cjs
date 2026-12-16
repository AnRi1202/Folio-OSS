// Explicit real-Chrome smoke test of the library UI. Synthetic input only; no credentials printed.
// Needs tests/verify_live.py run first (writes synthetic.pdf). The test item is purged at the end.
// PDF_PLAYWRIGHT_MODULE=/path/to/playwright node tests/verify_browser.cjs [--ai]
'use strict';
const fs=require('fs'),os=require('os'),path=require('path'),assert=require('assert');
const {chromium}=require(process.env.PDF_PLAYWRIGHT_MODULE||'playwright');
const state=path.join(process.env.XDG_STATE_HOME||path.join(os.homedir(),'.local/state'),'folio/verification');
const runtime=process.env.XDG_RUNTIME_DIR||`/run/user/${os.userInfo().uid}`;
const url=fs.readFileSync(path.join(runtime,'folio/url'),'utf8').trim();
const token=url.split('#')[1];
let browser,item;
(async()=>{
 browser=await chromium.launch({executablePath:process.env.PDF_CHROME||'/usr/bin/google-chrome',headless:true});
 const context=await browser.newContext({viewport:{width:1440,height:1000}});
 // Browser requests stay on the application origin, including during AI tests.
 await context.route('**/*',route=>new URL(route.request().url()).origin===new URL(url).origin?route.continue():route.abort());
 const page=await context.newPage(),errors=[];
 page.on('pageerror',e=>errors.push(e.message));
 await page.goto(url);
 assert.equal(new URL(page.url()).hash,'');
 await page.evaluate(()=>localStorage.setItem('wb-lookup','false'));
 // 初期化（アイテム一覧の初回ロード）完了前に取り込むと change ハンドラ未登録で無視されるため待つ
 await page.waitForFunction(()=>document.querySelectorAll('#items tbody tr').length>0,null,{timeout:60000});
 await page.locator('#importFiles').setInputFiles(path.join(state,'synthetic.pdf'));
 await page.locator('#items tbody tr.sel').waitFor({timeout:60000});
 item=+(await page.locator('#items tbody tr.sel').getAttribute('data-id'));
 await page.locator('#items tbody tr.sel').dblclick();
 const span=page.locator('.page[data-n="0"] .layer > span',{hasText:'Alpha'});
 await span.waitFor({timeout:60000});
 await page.waitForFunction(()=>document.querySelector('.page[data-n="0"] img').naturalWidth>0,{},{timeout:60000});
 const zoomBefore=await page.locator('.page[data-n="0"]').evaluate(e=>e.getBoundingClientRect().width);
 await page.locator('.pages').evaluate(e=>e.dispatchEvent(new WheelEvent('wheel',{deltaY:-100,ctrlKey:true,bubbles:true,cancelable:true})));
 const zoomAfter=await page.locator('.page[data-n="0"]').evaluate(e=>e.getBoundingClientRect().width);
 assert(zoomAfter>zoomBefore,'Ctrl + スクロールで PDF を拡大');
 // Ctrl + wheel zooms around the cursor: the text under it stays put.
 const zb=await span.boundingBox(), zx=zb.x+zb.width*.7, zy=zb.y+zb.height/2;
 await page.locator('.pages').evaluate((e,[x,y])=>e.dispatchEvent(new WheelEvent('wheel',{deltaY:-120,ctrlKey:true,clientX:x,clientY:y,bubbles:true,cancelable:true})),[zx,zy]);
 const za=await span.boundingBox();
 assert(za.width>zb.width*1.1,'カーソル位置で拡大');
 assert(Math.abs(za.x+za.width*.7-zx)<3&&Math.abs(za.y+za.height/2-zy)<3,'拡大してもカーソルの下の文字は動かない');
 await page.locator('.rbar button[title="幅に合わせる"]').click();
 // Character advances track the source PDF coordinates, including proportional fonts.
 const geometryCheck=await span.evaluate(async el=>{
   const id=+document.querySelector('#items tbody tr.sel').dataset.id;
   const {api}=await import('/js/util.js'); const data=await api(`items/${id}/text/0`);
   const run=data.runs[+el.dataset.i], glyphs=[...el.querySelectorAll('.pdf-advance')], rect=el.getBoundingClientRect();
   if (!glyphs.length || !run.chars) return null;
   const scale=rect.width/(run.b[2]-run.b[0]);
   return glyphs.flatMap((g,i)=>run.chars[i] ? [Math.abs((g.getBoundingClientRect().left-rect.left)/scale-(run.chars[i][0]-run.b[0]))] : []);
 });
 assert(geometryCheck && Math.max(...geometryCheck)<1.5, 'character positions must follow PDF glyph boxes');
 // drag-select text -> highlight
 const b=await span.boundingBox();
 await page.mouse.move(b.x+1,b.y+b.height/2);await page.mouse.down();await page.mouse.move(b.x+b.width*.9,b.y+b.height/2,{steps:6});await page.mouse.up();
 assert(!(await page.locator('#popup').innerText()).includes('null'),'選択ポップアップに null が出ない');
 await page.locator('#popup .swatch').first().click();
 await page.locator('.marks .hl').first().waitFor();
 const hl=await page.locator('.marks .hl').first().boundingBox();
 assert(Math.abs(hl.y-b.y)<b.height&&Math.abs(hl.x-b.x)<6,'highlight must overlay the selected text');
 // save a word with its context
 await page.mouse.dblclick(b.x+4,b.y+b.height/2);
 await page.locator('#popup button',{hasText:'単語保存'}).click();
 await page.locator('mark.vw').first().waitFor();
 // Synthetic AI reply: clicking a line reference highlights the corresponding PDF text.
 await page.route('**/api/ai/chat', route => route.fulfill({status:200, contentType:'application/x-ndjson', body:'{"text":"根拠 [p.1:L1]"}\n{"done":true}\n'}));
 await page.evaluate(() => { localStorage.setItem('wb-ai-consent','true'); });
 // Selection popup asks in place, sending only the selected passage.
 let quickBody;
 await page.unroute('**/api/ai/chat');
 await page.route('**/api/ai/chat', route => { quickBody=route.request().postDataJSON(); return route.fulfill({status:200, contentType:'application/x-ndjson', body:'{"text":"選択箇所の回答"}\n{"done":true}\n'}); });
 await page.locator('.ptabs button[data-p=ai]').click();
 await page.locator('.pane[data-p=ai] select[aria-label="AI接続先"]').selectOption('local');
 const bb=await span.boundingBox();
 await page.mouse.move(bb.x+1,bb.y+bb.height/2); await page.mouse.down(); await page.mouse.move(bb.x+bb.width*.9,bb.y+bb.height/2,{steps:6}); await page.mouse.up();
 await page.locator('#popup button',{hasText:'その場で質問'}).click();
 const drag=page.locator('.card-drag-handle'); const before=await page.locator('#quick-card').boundingBox(); const hb=await drag.boundingBox();
 await page.mouse.move(hb.x+40,hb.y+hb.height/2); await page.mouse.down(); await page.mouse.move(hb.x+140,hb.y+hb.height/2+70,{steps:5}); await page.mouse.up();
 const after=await page.locator('#quick-card').boundingBox();
 assert(Math.abs(after.x-before.x)>20 || Math.abs(after.y-before.y)>20, '質問カードをドラッグで移動できる');
 assert(after.x>=0 && after.y>=0 && after.x+after.width<=1440 && after.y+after.height<=1000, '質問カードは画面内に収まる');
 assert(await page.locator('#quick-card button',{hasText:'回答をメモに追加'}).isHidden(),'回答が届くまで「回答をメモに追加」は出さない');
 await page.locator('.quick-question-input').fill('これは何ですか');
 await page.locator('.quick-question button',{hasText:'質問する'}).click();
 await page.locator('.quick-answer',{hasText:'選択箇所の回答'}).waitFor({timeout:10000});
 assert.equal(quickBody.include_doc,false); assert.equal(quickBody.library,false); assert.equal(quickBody.thinking,false); assert.equal(quickBody.web,false); assert(quickBody.selections[0].text.includes('Alpha'));
 // Marker and memo in the question card: a color draws the marker, the answer can be kept as its memo.
 await page.locator('#quick-card .memo-editor .swatch').nth(1).click();
 await page.locator('#quick-card .memo-editor [role=status]',{hasText:'マーカーを引きました'}).waitFor({timeout:10000});
 await page.locator('#quick-card button',{hasText:'回答をメモに追加'}).click();
 await page.locator('#quick-card .memo-editor [role=status]',{hasText:'マーカーとメモを保存しました'}).waitFor({timeout:10000});
 await page.locator('.marks .memo-pin').first().waitFor({timeout:10000});
 const annotsAfterCard=await page.evaluate(async id=>{const {api}=await import('/js/util.js'); return api(`items/${id}/annotations`);},item);
 assert(annotsAfterCard.some(a=>a.comment.includes('選択箇所の回答')&&a.color!==annotsAfterCard[0].color),'質問カードのマーカーとメモが 1 つの注釈になる');
 // Web search: only this question goes to Claude Code with web search on (needs Claude Code on this machine).
 const webBox=page.locator('#quick-card .quick-web input');
 if(await webBox.isEnabled()){
  await page.evaluate(()=>localStorage.setItem('wb-ai-consent-claude','true'));
  await webBox.check();
  await page.locator('.quick-question-input').fill('Webで調べて');
  const webReq=page.waitForRequest(r=>r.url().endsWith('/api/ai/chat'));
  await page.locator('.quick-question button',{hasText:'質問する'}).click();
  const webBody=(await webReq).postDataJSON(); assert.equal(webBody.provider,'claude'); assert.equal(webBody.web,true);
  await page.waitForFunction(()=>!document.querySelector('.quick-question .btn.primary').disabled);
  await webBox.uncheck();
 } else console.log('Browser: Claude Code が無いので Web 検索の確認はスキップ');
 await page.locator('.page[data-n="0"]').click({position:{x:10,y:10}});
 assert(await page.locator('#quick-card').isVisible(), 'PDFを押しても質問カードは閉じない');
 await page.keyboard.press('Escape');
 assert(await page.locator('#quick-card').isVisible(), 'Escapeでも質問カードは閉じない');
 await page.locator('#quick-card .close').click();
 assert(!(await page.locator('#quick-card').isVisible()), '閉じるボタンで質問カードを閉じる');
 // 「メモ」: writing a memo and saving draws the marker together with it; the memo mark opens the memo.
 const pinsBefore=await page.locator('.marks .memo-pin').count();
 const mb=await span.boundingBox();  // clicking the page above may have scrolled it
 await page.mouse.move(mb.x+1,mb.y+mb.height/2); await page.mouse.down(); await page.mouse.move(mb.x+mb.width*.6,mb.y+mb.height/2,{steps:6}); await page.mouse.up();
 await page.locator('#popup button',{hasText:'メモ'}).click();
 await page.locator('#card .memo-input').fill('検証メモ');
 await page.locator('#card .memo-input').press('Control+Enter');
 await page.waitForFunction(n=>document.querySelectorAll('.marks .memo-pin').length>n,pinsBefore,{timeout:10000});
 assert(await page.locator('#card').isHidden(),'メモを保存するとカードを閉じる');
 const pin=await page.locator('.marks .memo-pin').last().boundingBox();
 await page.mouse.click(pin.x+pin.width/2,pin.y+pin.height/2);
 await page.locator('#card .annotcard textarea').waitFor({timeout:5000});
 assert.equal(await page.locator('#card .annotcard textarea').inputValue(),'検証メモ','メモのマークを押すとそのメモを開く');
 await page.keyboard.press('Escape');
 await page.unroute('**/api/ai/chat');
 await page.route('**/api/ai/chat', route => route.fulfill({status:200, contentType:'application/x-ndjson', body:'{"text":"根拠 [p.1:L1]"}\n{"done":true}\n'}));
 await page.locator('.ptabs button[data-p=ai]').click();
 await page.locator('.pane[data-p=ai] select[aria-label="AI接続先"]').selectOption('local');
 await page.locator('textarea.ask').fill('根拠を示して');
 await page.locator('.pane[data-p=ai] .composer-bar button').click();
 const lineRef=page.locator('.msg.assistant a.line-ref').last(); await lineRef.waitFor({timeout:10000});
 await lineRef.click();
 const flash=page.locator('.page[data-n="0"] .marks .flash').last(); await flash.waitFor({timeout:10000});
 const fb=await flash.boundingBox(), target=await span.boundingBox(); assert(Math.abs(fb.y-target.y)<target.height+8, 'AI line reference must highlight the requested text');
 // Edit an earlier question: later messages are removed from the same conversation and request context.
 await page.waitForFunction(()=>document.querySelector('.composer-bar button').textContent==='送信');
 await page.locator('textarea.ask').fill('後の質問'); await page.locator('.pane[data-p=ai] .composer-bar button').click();
 // the button reads 送信 until the send starts, so wait for the question to show up first
 await page.locator('.msg.user',{hasText:'後の質問'}).waitFor();
 await page.waitForFunction(()=>document.querySelector('.composer-bar button').textContent==='送信'&&!document.querySelector('.pane[data-p=ai] .ai-working'));
 let regenBody;
 await page.unroute('**/api/ai/chat');
 await page.route('**/api/ai/chat', route=>{regenBody=route.request().postDataJSON(); return route.fulfill({status:200,contentType:'application/x-ndjson',body:'{"text":"新しい回答"}\n{"done":true}\n'});});
 const original=page.locator('.msg.user').filter({hasText:'根拠を示して'}).last();
 await original.getByRole('button',{name:'編集して再生成'}).click();
 await original.locator('.ai-edit-question').fill('書き換えた質問');
 await original.getByRole('button',{name:'以降を書き換えて再生成'}).click();
 await page.locator('.msg.assistant',{hasText:'新しい回答'}).waitFor({timeout:10000});
 assert.equal(regenBody.messages.at(-1).content,'書き換えた質問');
 assert(!regenBody.messages.some(m=>m.content.includes('後の質問')),'後の会話を文脈から除く');
 assert.equal(await page.locator('.msg.user',{hasText:'後の質問'}).count(),0);
 await page.unroute('**/api/ai/chat');
 // Chat tabs: "+" opens an empty conversation, closing it returns to the previous one.
 const tabCount=await page.locator('.ai-tab').count();
 await page.locator('.ai-tab-add').click();
 assert.equal(await page.locator('.ai-tab').count(),tabCount+1);
 assert.equal(await page.locator('.pane[data-p=ai] .msg').count(),0,'新しいタブは空の会話');
 await page.locator('.ai-tab[aria-current=true] .x').click();
 assert.equal(await page.locator('.ai-tab').count(),tabCount);
 assert(await page.locator('.msg.assistant',{hasText:'新しい回答'}).count()>0,'タブを閉じると元の会話に戻る');
 // 全文翻訳: a new tab, one request per page with only that page as context; a spinner shows while generating.
 const translateBodies=[];
 await page.route('**/api/ai/chat', async route=>{translateBodies.push(route.request().postDataJSON()); await new Promise(r=>setTimeout(r,400)); return route.fulfill({status:200,contentType:'application/x-ndjson',body:'{"text":"訳文"}\n{"done":true}\n'});});
 await page.locator('.ai-options summary').click();
 await page.locator('.ai-options button',{hasText:'全文翻訳'}).click();
 await page.locator('.ai-tab[aria-current=true] .spinner').waitFor({timeout:5000});
 await page.locator('.msg.assistant .ai-working .spinner').waitFor({timeout:5000});
 const pageCount=await page.locator('.page').count();
 await page.waitForFunction(n=>document.querySelectorAll('.pane[data-p=ai] .msg.assistant').length===n&&document.querySelector('.composer-bar button').textContent==='送信',pageCount,{timeout:30000});
 assert.equal(translateBodies.length,pageCount);
 assert(translateBodies.every((body,i)=>body.page===i&&body.messages.length===1&&body.include_doc===false&&body.library===false&&body.thinking===false&&!body.selections.length),'ページごとに単独で翻訳を依頼する');
 assert.equal(await page.locator('.ai-tab').count(),tabCount+1,'全文翻訳は新しいタブで');
 assert.equal(await page.locator('.ai-tab .spinner').count(),0,'終わったら回転表示を消す');
 await page.unroute('**/api/ai/chat');
 if(process.argv.includes('--ai')){
  await page.evaluate(()=>localStorage.setItem('wb-ai-consent','true'));
  await page.locator('.ptabs button[data-p=ai]').click();
  await page.locator('textarea.ask').fill('本文のAlphaに続く数字だけ答えてください。');
  await page.locator('.composer .btn').click();
  await page.waitForFunction(()=>document.querySelector('.composer .btn').textContent==='送信'&&document.querySelector('.msg.assistant .md')?.textContent,{},{timeout:150000});
  assert((await page.locator('.msg.assistant .md').last().innerText()).includes('123'));
  console.log('Browser AI: 合成PDFへの実回答（ストリーミング）を確認');
  // 生成中に上スクロールできること: 自動追従が止まり「↓ 最新」で復帰できる
  await page.locator('textarea.ask').fill('この論文の内容を400字以上で詳しく説明してください。');
  await page.locator('.composer .btn').click();
  const overflowed=await page.waitForFunction(()=>{const l=document.querySelector('.log');return l&&l.scrollHeight>l.clientHeight+80;},null,{timeout:30000}).then(()=>true).catch(()=>false);
  if(overflowed){
    await page.evaluate(()=>{const l=document.querySelector('.log');l.dispatchEvent(new WheelEvent('wheel',{deltaY:-120,bubbles:true}));l.scrollTop=0;});
    await page.waitForTimeout(700);
    const st=await page.evaluate(()=>{const l=document.querySelector('.log');return {top:l.scrollTop,max:l.scrollHeight-l.clientHeight,btn:getComputedStyle(document.querySelector('.jump-latest')).display};});
    assert(st.top<st.max-40&&st.btn==='block','生成中に上へスクロールできない（自動追従が止まらない）');
    await page.locator('.jump-latest').click();
    const gap=await page.evaluate(()=>{const l=document.querySelector('.log');return l.scrollHeight-l.scrollTop-l.clientHeight;});
    assert(gap<40,'「↓ 最新」押下で最下部に戻らない');
    console.log('Browser AI: 生成中のスクロール解放と「↓ 最新」復帰を確認');
  } else console.log('Browser AI: 回答が短く、スクロール確認はスキップ');
  await page.waitForFunction(()=>document.querySelector('.composer .btn').textContent==='送信',null,{timeout:150000});
  // 被引用数: DOIを設定 → 取得ボタン → 表示（Crossref への DOI 送信は --ai 時のみ）
  const call=(p,b)=>fetch(new URL(url).origin+'/api/'+p,{method:'POST',headers:{'Content-Type':'application/json','X-Session-Token':token},body:JSON.stringify(b)});
  await (await call(`items/${item}`,{doi:'10.1038/nature14539'})).json();
  await page.locator('.ptabs button[data-p=info]').click();
  await page.locator('.pane[data-p=info] button',{hasText:'被引用数を取得'}).click();
  await page.waitForFunction(()=>[...document.querySelectorAll('.pane[data-p=info] .muted.small')].some(s=>/引用 \d+/.test(s.textContent)),null,{timeout:60000});
  console.log('Browser: 被引用数の取得と表示を確認');
 }
 await page.screenshot({path:path.join(state,'browser.png')});
 assert.deepEqual(errors,[]);
 console.log('Chrome: 取込・リーダー描画・テキスト選択・ハイライト位置・単語保存と下線 PASS');
})().catch(e=>{console.error('Browser verification failed:',e.message);process.exitCode=1;}).finally(async()=>{
 if(item){
  const call=(p,b)=>fetch(new URL(url).origin+'/api/'+p,{method:'POST',headers:{'Content-Type':'application/json','X-Session-Token':token},body:JSON.stringify(b)});
  const words=await (await fetch(new URL(url).origin+'/api/vocab?item='+item,{headers:{'X-Session-Token':token}})).json();
  for(const w of words) await call(`vocab/${w.id}/delete`,{});
  // conversations outlive a purged paper, so remove the ones this run created first
  const convs=await (await fetch(new URL(url).origin+'/api/conversations?item='+item,{headers:{'X-Session-Token':token}})).json();
  for(const c of convs) await call(`conversations/${c.id}/delete`,{});
  await call(`items/${item}`,{deleted:true});await call(`items/${item}/purge`,{});
 }
 if(browser)await browser.close();
 for(const file of fs.readdirSync(state)) fs.chmodSync(path.join(state,file),0o600);
});
