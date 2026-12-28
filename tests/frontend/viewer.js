// Image viewer: arrow keys and swipe. Player: speed control.
const http=require("http"),fs=require("fs"),path=require("path"),assert=require("assert"),chromium=require("@sparticuz/chromium"),pp=require("puppeteer-core");
const root=path.join(__dirname,"../../");
const files=[["photo",1],["photo",2],["audio",3]].map(([type,id])=>({id,type,name:"f"+id,size:1,tags:[],stored_at:"2026-01-01",folder:"Root",note:""}));
const png=Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAMgAAADICAIAAAAiOjnJAAABfElEQVR4nO3SQQkAMAzAwPo33Yk4KINTkFfm7UDmdwBvGYsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixiLGIsYixgF2Gf0BjzRz1MAAAAASUVORK5CYII=","base64");
const srv=http.createServer((q,r)=>{const u=q.url.split("?")[0];const s={"/":["miniapp_page.html","text/html"],"/app.js":["miniapp_app.js","text/javascript"],"/app.css":["miniapp_style.css","text/css"]}[u];
if(s){r.setHeader("content-type",s[1]);return r.end(s[0]==="miniapp_app.js"?require("./appjs.cjs")(root):fs.readFileSync(root+s[0]))}
if(u.startsWith("/api/preview")){r.setHeader("content-type","image/png");return r.end(png)}
if(u.startsWith("/stream/"))return r.end("x");
r.setHeader("content-type","application/json");const m=u.match(/^\/api\/file\/(\d+)/);
r.end(JSON.stringify(m?files[m[1]-1]:u==="/api/stream-token"?{url:"/stream/3"}:{files,folders:[],pins:[],opened:[],total:3}))});
const wait=ms=>new Promise(r=>setTimeout(r,ms));
srv.listen(0,async()=>{const b=await pp.launch({args:chromium.args,executablePath:await chromium.executablePath(),headless:true});
try{const p=await b.newPage();const errs=[];p.on("pageerror",e=>errs.push(e.message));await p.setRequestInterception(true);p.on("request",r=>r.url().includes("telegram.org")?r.respond({contentType:"text/javascript",body:'window.Telegram={WebApp:{initData:"x",initDataUnsafe:{},ready(){},expand(){}}}'}):r.continue());
await p.goto(`http://localhost:${srv.address().port}/`);await p.click("[data-tab=files]");await wait(400);
const press=async t=>{await p.evaluate(t=>[...document.querySelectorAll("#sheet button")].find(b=>b.textContent===t).click(),t);await wait(300)};
const has=t=>p.$$eval("#screen button",(a,t)=>a.some(b=>(b.textContent===t||b.getAttribute("aria-label")?.startsWith(t+":"))&&!b.disabled),t);
await p.click('#files .file[data-id="1"]');await wait(300);await press("Preview");assert(!(await has("Next"))&&!(await has("Previous")),"no photo buttons");
await p.keyboard.press("ArrowRight");await wait(300);assert(await p.$eval(".media-list h4",e=>/2 of 3/.test(e.textContent)),"arrow key");
const box=await(await p.$("#screen .stage img")).boundingBox(),x=box.x+box.width/2,y=box.y+box.height/2;
await p.mouse.move(x-50,y);await p.mouse.down();await p.mouse.move(x+50,y,{steps:4});await p.mouse.up();await wait(300);assert(await p.$eval(".media-list h4",e=>/1 of 3/.test(e.textContent)),"swipe");
await p.click("#screen-back");await p.$eval('#files .file[data-id="3"]',e=>e.scrollIntoView({block:"center"}));await p.click('#files .file[data-id="3"]');await wait(300);await press("Play");
await p.select('#sheet select[aria-label="Playback speed"]',"1.5");assert.strictEqual(await p.$eval("#sheet audio",a=>a.playbackRate),1.5);
assert.deepStrictEqual(errs,[]);console.log("viewer ok")}
catch(e){console.error(e.message);process.exitCode=1}finally{await b.close();srv.close()}});
