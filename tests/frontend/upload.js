// Upload queue: cancel a waiting file, survive closing the panel, keep a duplicate.
const http=require("http"),fs=require("fs"),os=require("os"),path=require("path"),assert=require("assert"),chromium=require("@sparticuz/chromium"),pp=require("puppeteer-core");
const root=path.join(__dirname,"../../"),sent=[];
const srv=http.createServer((q,r)=>{const u=q.url.split("?")[0];const s={"/":["miniapp_page.html","text/html"],"/app.js":["miniapp_app.js","text/javascript"],"/app.css":["miniapp_style.css","text/css"]}[u];
if(s){r.setHeader("content-type",s[1]);return r.end(fs.readFileSync(root+s[0]))}
const json=(c,d)=>{r.statusCode=c;r.setHeader("content-type","application/json");r.end(JSON.stringify(d))};
if(u==="/api/upload"){let body="";q.on("data",d=>body+=d);q.on("end",()=>{const name=body.match(/filename="([^"]+)"/)[1],force=q.url.includes("force=1");sent.push(name+(force?"!":""));
setTimeout(()=>name==="c.txt"&&!force?json(409,{error:"Already stored"}):json(200,{}),600)});return}
json(200,{files:[],folders:[],pins:[],opened:[],total:0})});
const wait=ms=>new Promise(r=>setTimeout(r,ms));
srv.listen(0,async()=>{const b=await pp.launch({args:chromium.args,executablePath:await chromium.executablePath(),headless:true});
try{const p=await b.newPage();const errs=[];p.on("pageerror",e=>errs.push(e.message));await p.setRequestInterception(true);p.on("request",r=>r.url().includes("telegram.org")?r.respond({contentType:"text/javascript",body:'window.Telegram={WebApp:{initData:"x",initDataUnsafe:{},ready(){},expand(){}}}'}):r.continue());
await p.goto(`http://localhost:${srv.address().port}/`);await wait(300);
const dir=fs.mkdtempSync(path.join(os.tmpdir(),"up-")),names=["a.txt","b.txt","c.txt"].map(n=>{const f=path.join(dir,n);fs.writeFileSync(f,n);return f});
await(await p.$("#upload-input")).uploadFile(...names);await wait(300);
const press=(t,row)=>p.evaluate((t,row)=>{const scope=row?[...document.querySelectorAll(".upload-row")].find(e=>e.textContent.includes(row)):document.querySelector("#sheet");[...scope.querySelectorAll("button")].find(b=>b.textContent===t).click()},t,row);
await press("Start upload");await press("Cancel","b.txt");await p.click("#screen-back");await wait(1800);
assert.deepStrictEqual(sent,["a.txt","c.txt"]);
await p.click("#queue-chip");await press("Keep both","c.txt");await wait(900);
assert.deepStrictEqual(sent,["a.txt","c.txt","c.txt!"]);
assert.strictEqual(await p.$eval("#queue-chip",e=>e.textContent),"Uploads 2/3");assert.deepStrictEqual(errs,[]);console.log("upload ok")}
catch(e){console.error(e.message);process.exitCode=1}finally{await b.close();srv.close()}});
