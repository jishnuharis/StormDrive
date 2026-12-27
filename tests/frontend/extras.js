// Audio Next, accent colour, and the wide-screen side navigation.
const http=require("http"),fs=require("fs"),path=require("path"),assert=require("assert"),chromium=require("@sparticuz/chromium"),pp=require("puppeteer-core");
const root=path.join(__dirname,"../../"),asked=[];
const files=[1,2].map(id=>({id,type:"audio",name:`song${id}.mp3`,size:1,tags:[],stored_at:"2026-01-01",folder:"Root",note:""}));
const srv=http.createServer((q,r)=>{const u=q.url.split("?")[0];const s={"/":["miniapp_page.html","text/html"],"/app.js":["miniapp_app.js","text/javascript"],"/app.css":["miniapp_style.css","text/css"]}[u];
if(s){r.setHeader("content-type",s[1]);return r.end(s[0]==="miniapp_app.js"?require("./appjs.cjs")(root):fs.readFileSync(root+s[0]))}if(u.startsWith("/stream/"))return r.end("x");
r.setHeader("content-type","application/json");const m=u.match(/^\/api\/file\/(\d)/);
if(u==="/api/stream-token"){let body="";q.on("data",d=>body+=d);return q.on("end",()=>{asked.push(JSON.parse(body).id);r.end('{"url":"/stream/1"}')})}
r.end(JSON.stringify(m?files[m[1]-1]:{files,folders:[],pins:[],opened:[],total:2,count:2,size:2,folder_count:0,types:[]}))});
const wait=ms=>new Promise(r=>setTimeout(r,ms));
srv.listen(0,async()=>{const b=await pp.launch({args:chromium.args,executablePath:await chromium.executablePath(),headless:true});
try{const p=await b.newPage();await p.setViewport({width:1100,height:700});const errs=[];p.on("pageerror",e=>errs.push(e.message));await p.setRequestInterception(true);p.on("request",r=>r.url().includes("telegram.org")?r.respond({contentType:"text/javascript",body:'window.Telegram={WebApp:{initData:"x",initDataUnsafe:{},ready(){},expand(){}}}'}):r.continue());
await p.goto(`http://localhost:${srv.address().port}/`);
const press=async t=>{await wait(300);await p.evaluate(t=>{const x=[...document.querySelectorAll("button")].find(b=>b.textContent===t);if(!x)throw new Error("no button "+t+": "+document.querySelector("#sheet-box").textContent);x.click()},t);await wait(300)};
await p.click("[data-tab=files]");await wait(400);await p.click('#files .file[data-id="1"]');await press("Play");await press("Next");
assert.deepStrictEqual([...new Set(asked)],[1,2]);
await p.evaluate(()=>[...document.querySelectorAll("#sheet button")].find(b=>b.textContent==="Close").click());await wait(200);await p.click("[data-tab=more]");await wait(300);
await p.evaluate(()=>document.querySelector('button[aria-label="Violet accent"]').click());await wait(300);
assert.strictEqual((await p.$eval("html",e=>e.style.getPropertyValue("--accent"))).trim().toLowerCase(),"#8b5cf6","violet accent applied");
assert.strictEqual(await p.$eval('button[aria-label="Violet accent"]',e=>e.getAttribute("aria-pressed")),"true","violet swatch pressed");
const nav=await(await p.$("#tabs")).boundingBox();assert(nav.width<120&&nav.height>600,"side nav");
await p.screenshot({path:"/tmp/wide.png"});assert.deepStrictEqual(errs,[]);console.log("extras ok")}
catch(e){console.error(e.message);process.exitCode=1}finally{await b.close();srv.close()}});
