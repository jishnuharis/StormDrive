const http=require("http"),fs=require("fs"),d=require("path").join(__dirname,"../../")+"/",chromium=require("@sparticuz/chromium"),pp=require("puppeteer-core");
const f={id:1,name:"a-very-long-file-name-without-spaces-to-test-wrapping.pdf",type:"document",size:5,tags:[],stored_at:"2026-01-01",folder:"Root",note:""};
const folders=["Documents","Inbox","Music","Videos"].map(n=>({name:n,path:"Root/"+n,count:92}));
const data={files:[f],folders,pins:[],groups:[],total:1,count:1,size:5,folder_count:4,path:"Root",opened:[],ended:[],backups:[]};
const srv=http.createServer((q,r)=>{const u=q.url.split("?")[0];const m={"/":["miniapp_page.html","text/html"],"/app.js":["miniapp_app.js","text/javascript"],"/style.css":["miniapp_style.css","text/css"],"/app.css":["miniapp_style.css","text/css"]}[u];
if(m){r.setHeader("content-type",m[1]);return r.end(m[0]==="miniapp_app.js"?require("./appjs.cjs")(d):fs.readFileSync(d+m[0]))}r.setHeader("content-type","application/json");if(u==="/api/home")return r.end(JSON.stringify({...data,pins:["Root/Music"],folders:["Root/Videos"]}));if(u==="/api/storage")return r.end(JSON.stringify({...data,types:[{type:"video",size:5}]}));r.end(JSON.stringify(u.startsWith("/api/file/")?f:data))}).listen(8765);
(async()=>{const b=await pp.launch({args:chromium.args,executablePath:await chromium.executablePath(),headless:true});const p=await b.newPage();const errs=[];p.on("pageerror",e=>errs.push(e.message));
await p.setRequestInterception(true);p.on("request",r=>r.url().includes("telegram.org")?r.respond({contentType:"text/javascript",body:'window.Telegram={WebApp:{initData:"x",initDataUnsafe:{},ready(){},expand(){}}}'}):r.continue());
for(const w of [320,390,768]){await p.setViewport({width:w,height:700});await p.goto("http://localhost:8765/");await new Promise(r=>setTimeout(r,500));
for(const t of ["home","files","recent","saved","more"]){await p.click(`[data-tab=${t}]`);await new Promise(r=>setTimeout(r,250));{const o=await p.evaluate(()=>document.documentElement.scrollWidth-innerWidth);console.log(w,t,"overflow",o);if(o>0)process.exitCode=1}}}
console.log("errors",errs);if(errs.length)process.exitCode=1;await b.close();srv.close()})();
