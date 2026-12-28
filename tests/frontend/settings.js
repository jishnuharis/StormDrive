// Settings: changing a setting updates the page in place, so the scroll position never moves.
const http=require("http"),fs=require("fs"),path=require("path"),assert=require("assert"),chromium=require("@sparticuz/chromium"),pp=require("puppeteer-core");
const root=path.join(__dirname,"../../");
const srv=http.createServer((q,r)=>{const u=q.url.split("?")[0];const s={"/":["miniapp_page.html","text/html"],"/app.js":["miniapp_app.js","text/javascript"],"/app.css":["miniapp_style.css","text/css"]}[u];
if(s){r.setHeader("content-type",s[1]);return r.end(s[0]==="miniapp_app.js"?require("./appjs.cjs")(root):fs.readFileSync(root+s[0]))}
r.setHeader("content-type","application/json");r.end(JSON.stringify({files:[],folders:[],pins:[],opened:[],ended:[],expired:[],total:0}))});
const wait=ms=>new Promise(r=>setTimeout(r,ms));
srv.listen(0,async()=>{const b=await pp.launch({args:chromium.args,executablePath:await chromium.executablePath(),headless:true});
try{const p=await b.newPage();await p.setViewport({width:390,height:844});const errs=[];p.on("pageerror",e=>errs.push(e.message));
await p.setRequestInterception(true);p.on("request",r=>r.url().includes("telegram.org")?r.respond({contentType:"text/javascript",body:'window.Telegram={WebApp:{initData:"x",initDataUnsafe:{},ready(){},expand(){}}}'}):r.continue());
await p.goto(`http://localhost:${srv.address().port}/`);await p.click("[data-tab=more]");await wait(400);
const ev=(fn,...a)=>p.evaluate(fn,...a);
const clickText=(sel,text)=>ev((sel,text)=>{const el=[...document.querySelectorAll(sel)].find(e=>e.textContent.trim()===text);if(!el)throw new Error("no "+text);el.click();},sel,text);
const scrollY=()=>ev(()=>window.scrollY);
const docH=await ev(()=>document.documentElement.scrollHeight);
assert(docH>844*1.5,"settings page is long enough to scroll");
await ev(()=>window.scrollTo(0,400));await wait(200);
const y0=await scrollY();
assert(y0>300,"page scrolled");
// Every kind of setting, pressed several times in a row: the page must not move at all.
const steps=[
  ["Theme","Light",()=>ev(()=>document.documentElement.dataset.theme)],
  ["Theme","Dark",()=>ev(()=>document.documentElement.dataset.theme)],
  ["Text size","Large",()=>ev(()=>document.documentElement.dataset.text)],
  ["Text size","Medium",()=>ev(()=>document.documentElement.dataset.text)],
  ["High contrast",null,()=>ev(()=>document.documentElement.dataset.contrast)],
  ["High contrast",null,()=>ev(()=>document.documentElement.dataset.contrast)],
  ["Show file sizes",null,()=>ev(()=>document.documentElement.dataset.sizes)],
];
for(const [label,value,read] of steps){
  const before=await read();
  if(value) await clickText("#view .segment button",value);
  else await ev((label)=>{const row=[...document.querySelectorAll("#view .setting")].find(r=>r.textContent.includes(label));row.click();},label);
  await wait(350);
  assert.strictEqual(await scrollY(),y0,`page stayed still after "${value||label}"`);
  assert.notStrictEqual(await read(),before,`"${value||label}" changed the setting`);
}
// The control keeps its state in place: the pressed one is marked, the others are not.
assert.strictEqual(await ev(()=>[...document.querySelectorAll("#view .segment")][0].querySelector(".on")?.textContent.trim()),"Dark","theme segment marks the current choice");
// Accent swatch: marks the chosen swatch in place.
await ev(()=>document.querySelector('#view .swatch').click());await wait(300);
assert.strictEqual(await scrollY(),y0,"page stayed still after the accent");
assert(await ev(()=>!!document.querySelector('#view .swatch[aria-pressed="true"]')),"a swatch is marked");
// Press feedback: buttons animate their transform, and the pressed one shrinks.
const tp=await ev(()=>getComputedStyle(document.querySelector("#view .segment button")).transitionProperty);
assert(/transform/.test(tp),"buttons animate on press");
assert.deepStrictEqual(errs,[],"no page errors");
console.log("settings ok");
}finally{await b.close();srv.close();}});
