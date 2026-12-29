// Save from a link: the sheet checks the link, offers "Save anyway" for a duplicate, and reports the saved folder.
const http=require("http"),path=require("path"),fs=require("fs"),assert=require("assert"),chromium=require("@sparticuz/chromium"),pp=require("puppeteer-core");
const root=path.join(__dirname,"../../");
const saves=[];
const srv=http.createServer((q,r)=>{
  const u=q.url.split("?")[0];
  const s={"/":["miniapp_page.html","text/html"],"/app.css":["miniapp_style.css","text/css"]}[u];
  if(s){r.setHeader("content-type",s[1]);return r.end(fs.readFileSync(root+s[0]))}
  if(u==="/app.js"){r.setHeader("content-type","text/javascript");return r.end(require("./appjs.cjs")(root))}
  const json=(c,d)=>{r.statusCode=c;r.setHeader("content-type","application/json");r.end(JSON.stringify(d))};
  if(u==="/api/save-link"){let body="";q.on("data",d=>body+=d);q.on("end",()=>{
    const {url,force}=JSON.parse(body);saves.push({url,force:force===true});
    if(force===true)return json(200,{message:"Saved page.pdf to Root/Documents.",folder:"Root/Documents",file:{name:"page.pdf"}});
    json(409,{error:"Already stored as page.pdf in Root/Documents."})});return}
  json(200,{me:{},max_upload:50000000,files:[],folders:[],pins:[],opened:[],total:0,count:0,size:0,groups:[],path:"Root"})});
const wait=ms=>new Promise(r=>setTimeout(r,ms));
const clickButton=(p,text)=>p.evaluate(t=>[...document.querySelectorAll("button")].find(b=>b.textContent.trim()===t).click(),text);
srv.listen(0,async()=>{const b=await pp.launch({args:chromium.args,executablePath:await chromium.executablePath(),headless:true});
try{const p=await b.newPage();const errs=[];p.on("pageerror",e=>errs.push(e.message));
await p.setRequestInterception(true);p.on("request",r=>r.url().includes("telegram.org")?r.respond({contentType:"text/javascript",body:"window.Telegram={WebApp:{initData:'x',initDataUnsafe:{user:{id:42}},ready(){},expand(){},setHeaderColor(){},setBackgroundColor(){},HapticFeedback:{impactOccurred(){},notificationOccurred(){}},onEvent(){},offEvent(){},MainButton:{hide(){},show(){},setText(){},onClick(){},offClick(){}},BackButton:{hide(){},show(){},onClick(){},offClick(){}}}};"}):r.continue());
await p.goto(`http://localhost:${srv.address().port}/`);await wait(400);

await p.evaluate(()=>document.querySelector('#tabs button[data-tab="files"]').click());await wait(600);
await p.click("#tools-btn");await wait(300);
await clickButton(p,"Save from a link");await wait(300);

// A link that is not http or https is refused before the server is asked.
await p.type('#sheet input[type="url"]',"ftp://example.com/page.pdf");
await clickButton(p,"Save link");await wait(200);
assert.ok((await p.$eval("#sheet",e=>e.textContent)).includes("Send a plain http or https link."));
assert.deepStrictEqual(saves,[]);

// A duplicate asks before saving again.
await p.click('#sheet input[type="url"]',{clickCount:3});
await p.type('#sheet input[type="url"]',"https://example.com/page.pdf");
await clickButton(p,"Save link");await wait(400);
assert.ok((await p.$eval("#sheet",e=>e.textContent)).includes("Save it again anyway?"));
await clickButton(p,"Save anyway");await wait(400);
assert.deepStrictEqual(saves,[{url:"https://example.com/page.pdf",force:false},{url:"https://example.com/page.pdf",force:true}]);
assert.ok((await p.evaluate(()=>document.body.textContent)).includes("Saved page.pdf to Root/Documents."),"the saved folder is reported");

assert.deepStrictEqual(errs,[]);console.log("savelink ok")}
catch(e){console.error(e.message);process.exitCode=1}finally{await b.close();srv.close()}});
