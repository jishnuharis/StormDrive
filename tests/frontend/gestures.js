// Folder long-press, swipe to Trash and search suggestions.
const http=require("http"),fs=require("fs"),path=require("path"),assert=require("assert"),chromium=require("@sparticuz/chromium"),pp=require("puppeteer-core");
const root=path.join(__dirname,"../../"),f={id:1,name:"a.txt",type:"document",size:1,tags:[],stored_at:"2026-01-01"};
const srv=http.createServer((q,r)=>{const u=new URL(q.url,"http://x");const s={"/":["miniapp_page.html","text/html"],"/app.js":["miniapp_app.js","text/javascript"],"/app.css":["miniapp_style.css","text/css"]}[u.pathname];
if(s){r.setHeader("content-type",s[1]);return r.end(s[0]==="miniapp_app.js"?require("./appjs.cjs")(root):fs.readFileSync(root+s[0]))}
r.setHeader("content-type","application/json");r.end(JSON.stringify({files:[f],folders:u.pathname==="/api/folders"?["Root","Root/College"]:[{name:"College",path:"Root/College",count:0,size:0}],pins:[],opened:[],total:1}))});
const wait=ms=>new Promise(r=>setTimeout(r,ms));
srv.listen(0,async()=>{const b=await pp.launch({args:chromium.args,executablePath:await chromium.executablePath(),headless:true});
try{const p=await b.newPage();await p.setRequestInterception(true);p.on("request",r=>r.url().includes("telegram.org")?r.respond({contentType:"text/javascript",body:'window.Telegram={WebApp:{initData:"x",initDataUnsafe:{},ready(){},expand(){},showConfirm(t,cb){window.asked=t;cb(false)}}}'}):r.continue());
await p.goto(`http://localhost:${srv.address().port}/`);await p.click("[data-tab=files]");await wait(400);
await p.$eval("#folders .folder",e=>e.dispatchEvent(new PointerEvent("pointerdown")));await wait(800);
assert.strictEqual(await p.$eval("#folder-bar",e=>e.hidden),false,"no folder selection");await p.$eval("#folder-cancel",e=>e.click());
await p.evaluate(()=>{document.documentElement.dataset.view="list";const c=document.querySelector("#files .file"),ev=(t,x)=>c.dispatchEvent(new PointerEvent(t,{pointerType:"touch",clientX:x,clientY:10,bubbles:true}));ev("pointerdown",300);ev("pointermove",150);ev("pointerup",150)});
await wait(200);assert(!(await p.evaluate(()=>window.asked)),"a left swipe must not ask about Trash");
await p.type("#q","col");await wait(300);assert((await p.$eval(".suggest",e=>e.textContent)).includes("College"),"no suggestion");console.log("gestures ok")}
catch(e){console.error(e.message);process.exitCode=1}finally{await b.close();srv.close()}});
