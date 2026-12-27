// Share links list and the duplicate cleaner's quick selection.
const http=require("http"),fs=require("fs"),path=require("path"),assert=require("assert"),chromium=require("@sparticuz/chromium"),pp=require("puppeteer-core");
const root=path.join(__dirname,"../../");
const copy=(id,stored_at)=>({id,name:"x",folder:"Root",size:5,type:"document",tags:[],stored_at});
const srv=http.createServer((q,r)=>{const u=q.url.split("?")[0];const s={"/":["miniapp_page.html","text/html"],"/app.js":["miniapp_app.js","text/javascript"],"/app.css":["miniapp_style.css","text/css"]}[u];
if(s){r.setHeader("content-type",s[1]);return r.end(s[0]==="miniapp_app.js"?require("./appjs.cjs")(root):fs.readFileSync(root+s[0]))}
r.setHeader("content-type","application/json");r.end(JSON.stringify(u==="/api/duplicates"?{groups:[[copy(1,"2026-01-01"),copy(2,"2026-02-01")]]}:u==="/api/shares"?{files:[{id:1,name:"x",url:"https://t.me/b?start=f_1",once:true}],folders:[]}:{files:[],folders:[],pins:[],opened:[],ended:[],expired:[],backups:[],total:0,count:0,size:0,folder_count:0,types:[]}))});
srv.listen(0,async()=>{const b=await pp.launch({args:chromium.args,executablePath:await chromium.executablePath(),headless:true});
try{const p=await b.newPage();const errs=[];p.on("pageerror",e=>errs.push(e.message));await p.setRequestInterception(true);p.on("request",r=>r.url().includes("telegram.org")?r.respond({contentType:"text/javascript",body:'window.Telegram={WebApp:{initData:"x",initDataUnsafe:{},ready(){},expand(){}}}'}):r.continue());
await p.goto(`http://localhost:${srv.address().port}/`);await p.click("[data-tab=more]");
const press=async t=>{await p.waitForFunction(t=>[...document.querySelectorAll("button")].some(b=>b.textContent.includes(t)),{timeout:4000},t);await p.evaluate(t=>[...document.querySelectorAll("button")].find(b=>b.textContent.includes(t)).click(),t)};
await press("Duplicate");await press("Keep newest");
assert.deepStrictEqual(await p.$$eval("#screen input[type=checkbox]",a=>a.map(x=>x.checked)),[true,false]);
await p.click("#screen-back");await press("Shared links");await p.waitForSelector(".share-row",{timeout:4000});assert.deepStrictEqual(errs,[]);console.log("manage ok")}
catch(e){console.error(e.message);process.exitCode=1}finally{await b.close();srv.close()}});
