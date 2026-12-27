// Stale search responses, selection + Escape, and Ctrl+A.
const http=require("http"),fs=require("fs"),path=require("path"),assert=require("assert"),chromium=require("@sparticuz/chromium"),pp=require("puppeteer-core");
const root=path.join(__dirname,"../../");
const file=(id,name)=>({id,name,type:"document",size:1,tags:[],stored_at:"2026-01-01",folder:"Root"});
const srv=http.createServer((q,r)=>{const u=new URL(q.url,"http://x");const s={"/":["miniapp_page.html","text/html"],"/app.js":["miniapp_app.js","text/javascript"],"/app.css":["miniapp_style.css","text/css"]}[u.pathname];
if(s){r.setHeader("content-type",s[1]);return r.end(s[0]==="miniapp_app.js"?require("./appjs.cjs")(root):fs.readFileSync(root+s[0]))}
const term=u.searchParams.get("q");const files=term?[file(2,term)]:[file(1,"a"),file(3,"b")];
setTimeout(()=>{r.setHeader("content-type","application/json");r.end(JSON.stringify({files,folders:[],pins:[],opened:[],total:files.length}))},term==="slow"?900:0)});
const wait=ms=>new Promise(r=>setTimeout(r,ms));
srv.listen(0,async()=>{const b=await pp.launch({args:chromium.args,executablePath:await chromium.executablePath(),headless:true});
try{const p=await b.newPage();await p.setRequestInterception(true);p.on("request",r=>r.url().includes("telegram.org")?r.respond({contentType:"text/javascript",body:'window.Telegram={WebApp:{initData:"x",initDataUnsafe:{},ready(){},expand(){}}}'}):r.continue());
await p.goto(`http://localhost:${srv.address().port}/`);await p.click("[data-tab=files]");await wait(300);
await p.type("#q","slow");await wait(450);await p.$eval("#q",e=>{e.value="fast";e.dispatchEvent(new Event("input"))});await wait(1300);
const text=await p.$eval("#files",e=>e.textContent);assert(text.includes("fast")&&!text.includes("slow"),"stale result shown");
await p.$eval("#q",e=>{e.value="";e.dispatchEvent(new Event("input"));e.blur()});await wait(600);
await p.click("#select-toggle");await p.keyboard.down("Control");await p.keyboard.press("a");await p.keyboard.up("Control");
assert.strictEqual(await p.$eval("#picked",e=>e.textContent),"2 selected");
await p.keyboard.press("Escape");assert.strictEqual(await p.$eval("#bar",e=>e.hidden),true);console.log("behaviour ok")}
catch(e){console.error(e.message);process.exitCode=1}finally{await b.close();srv.close()}});
