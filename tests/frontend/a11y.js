// Accessibility states, keyboard use, paged Trash and large uploads.
const http=require("http"),fs=require("fs"),path=require("path"),assert=require("assert"),chromium=require("@sparticuz/chromium"),pp=require("puppeteer-core");
const root=path.join(__dirname,"../../");
const files=[["photo",1],["photo",2],["audio",3]].map(([type,id])=>({id,type,name:"f"+id,size:1,tags:[],stored_at:"2026-01-01",folder:"Root",note:""}));
const png=Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAMgAAADICAIAAAAiOjnJAAABfElEQVR4nO3SQQkAMAzAwPo33Yk4KINTkFfm7UDmdwBvGYsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixgF2Gf0BjzRz1MAAAAASUVORK5CYII=","base64");
let finishes=0;
const gone=(from,n)=>Array.from({length:n},(_,i)=>({id:from+i,name:"t"+(from+i),folder:"Root",size:1,deleted_at:"2026-12-28T10:00:00+05:30"}));
const srv=http.createServer((q,r)=>{const u=q.url.split("?")[0];
if(u==="/api/me"){r.setHeader("content-type","application/json");return r.end('{"owner":true,"max_upload":2097152000}')}
if(u==="/api/trash"){r.setHeader("content-type","application/json");const at=+new URLSearchParams(q.url.split("?")[1]).get("offset");return r.end(JSON.stringify({files:gone(at+1,at?1:2),total:3,has_more:!at}))}
if(u.startsWith("/api/upload")){r.setHeader("content-type","application/json");
if(u.endsWith("/finish")){r.statusCode=++finishes<2?202:200;return r.end("{}")}
return r.end(JSON.stringify(u.endsWith("/start")?{id:"a"}:{received:u.endsWith("/chunk")?3:0,folders:["Root"]}))}const s={"/":["miniapp_page.html","text/html"],"/app.js":["miniapp_app.js","text/javascript"],"/app.css":["miniapp_style.css","text/css"]}[u];
if(s){r.setHeader("content-type",s[1]);return r.end(s[0]==="miniapp_app.js"?require("./appjs.cjs")(root):fs.readFileSync(root+s[0]))}
if(u.startsWith("/api/preview")){r.setHeader("content-type","image/png");return r.end(png)}
if(u.startsWith("/stream/"))return r.end("x");
r.setHeader("content-type","application/json");const m=u.match(/^\/api\/file\/(\d+)/);
r.end(JSON.stringify(m?files[m[1]-1]:u==="/api/stream-token"?{url:"/stream/3"}:{files,folders:[],pins:[],opened:[],total:3}))});
const wait=ms=>new Promise(r=>setTimeout(r,ms));
srv.listen(0,async()=>{const b=await pp.launch({args:chromium.args,executablePath:await chromium.executablePath(),headless:true});
try{const p=await b.newPage();const errs=[];p.on("pageerror",e=>errs.push(e.message));await p.setRequestInterception(true);p.on("request",r=>r.url().includes("telegram.org")?r.respond({contentType:"text/javascript",body:'window.Telegram={WebApp:{initData:"x",initDataUnsafe:{},ready(){},expand(){}}}'}):r.continue());
await p.goto(`http://localhost:${srv.address().port}/`);await wait(300);
const attr=(s,a)=>p.$eval(s,(e,a)=>e.getAttribute(a),a);
await p.click("[data-tab=files]");await wait(400);
assert.strictEqual(await attr("#tabs [data-tab=files]","aria-current"),"page");
assert.strictEqual(await attr("#tabs [data-tab=home]","aria-current"),null);
await p.click('#chips [data-filter="photo"]');await wait(300);
assert.strictEqual(await attr('#chips [data-filter="photo"]',"aria-pressed"),"true");
assert.strictEqual(await attr('#chips [data-filter="all"]',"aria-pressed"),"false");
await p.$eval("#select-toggle",e=>e.click());await p.click('#files .file[data-id="1"]');await wait(200);
assert.strictEqual(await attr('#files .file[data-id="1"]',"aria-pressed"),"true");
assert.strictEqual(await attr('#files .file[data-id="2"]',"aria-pressed"),"false");
await p.$eval("#select-toggle",e=>e.click());await wait(200);
assert.strictEqual(await attr('#files .file[data-id="1"]',"aria-pressed"),null);
await p.click('#files .file[data-id="1"]');await wait(400);
for(let i=0;i<30;i++){await p.keyboard.press("Tab");assert(await p.evaluate(()=>document.getElementById("sheet").contains(document.activeElement)),"focus left the sheet")}
assert(await p.$('#sheet input[aria-label="File name"]')&&await p.$('#sheet textarea[aria-label="Note"]'));
await p.evaluate(()=>[...document.querySelectorAll("#sheet button")].find(b=>b.textContent==="Preview").click());await wait(400);
await p.focus("#screen .stage img");await p.keyboard.press("Enter");
assert.strictEqual(await attr("#screen .stage img","aria-pressed"),"true");
await p.keyboard.press("ArrowRight");await wait(200);
assert((await p.$eval("#screen .stage img",e=>e.style.transform)).includes("translate(-40px"),"arrow key pans a zoomed photo");
await p.click("#screen-back");await wait(200);
const press=async(sel,t)=>{await p.evaluate((sel,t)=>[...document.querySelectorAll(sel)].find(b=>b.textContent.trim().startsWith(t)).click(),sel,t);await wait(400)};
while(!(await p.$eval("#screen",e=>e.hidden))){await p.click("#screen-back");await wait(200)}
await p.click("[data-tab=more]");await wait(500);await press("#view button","Trash");
assert.strictEqual((await p.$$("#screen .listrow")).length,2);await press("#screen button","Load more");
assert.strictEqual((await p.$$("#screen .listrow")).length,3,"second page of Trash");
await p.click("#screen-back");await p.click("[data-tab=files]");await wait(400);
const input=await p.$("#upload-input"),fs2=require("os").tmpdir()+"/a11y.bin";fs.writeFileSync(fs2,"abc");
await input.uploadFile(fs2);await wait(500);await press("#sheet button","Start upload");await wait(5500);
assert.strictEqual(finishes,2,"polls while the server is still sending");
assert.deepStrictEqual(errs,[]);console.log("a11y ok")}
catch(e){console.error(e.message);process.exitCode=1}finally{await b.close();srv.close()}});
