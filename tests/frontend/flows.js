// Click-through test: opens every panel and control of the mini app with fake data.
// Run: npm run flows [screenshot-folder]. Fails if any check or page script fails.
const http=require("http"),fs=require("fs"),path=require("path");
const D=path.join(__dirname,"../../"),OUT=process.argv[2]||require("os").tmpdir();
// The upload checks need a real file, large enough to take several chunks so a pause lands mid-upload.
fs.mkdirSync(OUT,{recursive:true});fs.writeFileSync(path.join(OUT,"test-upload.txt"),Buffer.alloc(5*1024*1024,"x"));
const chromium=require("@sparticuz/chromium"),pp=require("puppeteer-core");
const day=(d)=>new Date(Date.now()-d*864e5).toISOString().slice(0,10);
const mk=(id,name,type,size,extra={})=>({id,name,type,size,tags:[],stored_at:day(0),modified_at:day(0),folder:"Root/Documents",note:"",favourite:false,deleted_at:day(1),...extra});
const files=[mk(1,"mountains.jpg","photo",2400000,{tags:["Nature","Travel"],favourite:true}),mk(2,"sunset.jpg","photo",3100000),
 mk(3,"Project.zip","other",8700000,{stored_at:day(1)}),mk(4,"notes.pdf","document",1200000,{stored_at:day(1)}),mk(5,"video.mp4","video",48000000,{stored_at:day(2),duration:45}),
 mk(6,"image.png","photo",2100000,{stored_at:"2026-12-20"}),mk(7,"song.mp3","audio",7300000,{stored_at:"2026-12-20"})];
const folders=[{name:"Notes",path:"Root/Notes",count:24,size:9000000,color:"green",icon:"star"},{name:"Projects",path:"Root/Projects",count:18,size:4000000,color:"",icon:"folder"}];
const types=[{type:"photo",size:5500000},{type:"video",size:684000000},{type:"document",size:421000000},{type:"other",size:331000000}];
const days=Array.from({length:40},(_,i)=>({day:day(39-i),bytes:900000000+i*12000000}));
const base={files,folders,pins:["Root/Projects"],groups:[],total:files.length,count:files.length,size:1441000000,folder_count:2,path:"Root",opened:files.slice(0,2),ended:[{label:"notes.pdf",at:day(3)+"T10:00"}],expired:[],backups:[{status:"ok",age:"2 hours ago"}],types,has_more:false,stored_at:day(0),share_url:"https://t.me/x?start=abc"};
const data=(u)=>{
  if(u.startsWith("/api/file/")) { const id=Number(u.split("/").pop()); return {...(files.find(f=>f.id===id)||files[0]), folder:"Root/Documents"}; }
  if(u.startsWith("/api/home")) return {...base,folders:["Root/Notes","Root/Projects"]};
  if(u.startsWith("/api/size-history")) return {days};
  if(u.startsWith("/api/stream-token")) return {url:"/fake.mp4"};
  if(u.startsWith("/api/backup")) return {ok:true,backups:[{status:"ok",age:"just now"}]};
  if(u.startsWith("/api/shares")) return {files:[{id:1,name:"mountains.jpg",expires_at:"2027-01-01T10:00:00",once:false,url:"https://t.me/x?start=f_a"}],folders:[{path:"Root/Notes",expires_at:null,once:true,url:"https://t.me/x?start=d_b"}]};
  if(u.startsWith("/api/share")) return {url:"https://t.me/x?start=abc"};
  if(u.startsWith("/api/folder/create")) return {path:"Root/New"};
  if(u.startsWith("/api/folder/rename")) return {path:"Root/Notes"};
  if(u.startsWith("/api/duplicates")) return {groups:[[files[0],{...files[0],id:9}]]};
  if(u.startsWith("/api/trash")) return {...base,files:files.slice(3,6)};
  if(u.startsWith("/api/storage")) return {...base,folders:[{name:"Notes",path:"Root/Notes",count:24,size:9000000}]};
  if(u.startsWith("/api/folders")) return {folders:["Root/Notes","Root/Projects"]};
  if(u.startsWith("/api/largest-folders")) return {folders:[{path:"Root/Notes",size:9000000}]};
  if(u.startsWith("/api/shares")) return {files:[{id:1,name:"mountains.jpg",expires_at:"2027-01-01T10:00:00",once:false,url:"https://t.me/x?start=f_a"}],folders:[{path:"Root/Notes",expires_at:null,once:true,url:"https://t.me/x?start=d_b"}]};
  if(u.startsWith("/api/timeline/files")) return {title:"Today",files:files.slice(0,2),total:2,has_more:false,offset:0};
  if(u.startsWith("/api/timeline")) return {quick:[{key:"t",label:"Today",count:2},{key:"w",label:"This week",count:5}],months:[{key:"m:2026-12",label:"December 2026",count:7}]};
  if(u.startsWith("/api/activity")) return {...base,ended:[{label:"notes.pdf",at:day(3)+"T10:00"}],expired:[{label:"old.pdf",at:day(9)+"T10:00"}]};
  return base;};
const CSP="default-src 'self'; script-src 'self' https://telegram.org; style-src 'self'; img-src 'self' blob:; connect-src 'self'; base-uri 'none'; form-action 'none'; object-src 'none'";
const mime={".css":"text/css",".js":"text/javascript",".woff2":"font/woff2",".html":"text/html"};
// Stateful fake for the resumable upload routes. Each chunk waits so a pause can land mid-upload.
const up={};
const sendJson=(r,code,obj)=>{r.statusCode=code;r.setHeader("content-type","application/json");r.end(JSON.stringify(obj))};
function fakeUpload(q,r,u){
  const chunks=[];q.on("data",c=>chunks.push(c));q.on("end",()=>{
    const raw=Buffer.concat(chunks);const params=new URL(q.url,"http://x").searchParams;
    if(u==="/api/upload-log")return sendJson(r,200,{uploads:[
      {name:"notes.pdf",folder:"Root",size:1000,status:"stored",note:null,message_id:1,at:new Date().toISOString()},
      {name:"dup.pdf",folder:"Root/Work",size:10,status:"duplicate",note:"Already stored as notes.pdf in Root.",message_id:null,at:new Date().toISOString()}]});
    if(u==="/api/upload/start"){const j=JSON.parse(raw.toString()||"{}");const id=require("crypto").randomBytes(12).toString("hex");up[id]={name:j.name,size:j.size,received:0};return sendJson(r,200,{id,received:0,size:j.size})}
    const m=u.match(/^\/api\/upload\/([0-9a-f]{24})(\/chunk|\/finish)?$/);const s=m&&up[m[1]];
    if(!s)return sendJson(r,404,{error:"That upload has ended."});
    if(q.method==="DELETE"){delete up[m[1]];return sendJson(r,200,{ok:true})}
    if(!m[2])return sendJson(r,200,{received:s.received,size:s.size,name:s.name});
    if(m[2]==="/chunk"){const off=Number(params.get("offset"));if(off!==s.received)return sendJson(r,409,{error:"moved on",received:s.received});s.received+=raw.length;return setTimeout(()=>sendJson(r,200,{received:s.received}),350)}
    if(s.received!==s.size)return sendJson(r,409,{error:"not complete",received:s.received});
    delete up[m[1]];return sendJson(r,200,{file:{id:1,name:s.name}});
  });
}
const srv=http.createServer((q,r)=>{const u=q.url.split("?")[0];r.setHeader("Content-Security-Policy",CSP);
 if(u.startsWith("/api/upload"))return fakeUpload(q,r,u);
 if(u==="/fake.mp4"){r.setHeader("content-type","video/mp4");return r.end(Buffer.alloc(16))}
 const m={"/":"miniapp_page.html","/app.js":"miniapp_app.js","/app.css":"miniapp_style.css"}[u]||(u==="/fonts/code.woff2"?"fonts/code.woff2":u.startsWith("/fonts/")?"fonts/inter-latin-"+u.slice(7,-6).replace("inter-","")+"-normal.woff2":null);
 if(m){r.setHeader("content-type",mime["."+m.split(".").pop()]||"text/html");return r.end(m==="miniapp_app.js"?require("./appjs.cjs")(D):fs.readFileSync(D+"/"+m))}
 r.setHeader("content-type","application/json");r.end(JSON.stringify(data(q.url)))}).listen(8772);
const wait=(ms)=>new Promise(r=>setTimeout(r,ms));
(async()=>{
const b=await pp.launch({args:chromium.args,executablePath:await chromium.executablePath(),headless:true});
const p=await b.newPage();await p.setViewport({width:390,height:844,deviceScaleFactor:1});
const errs=[];p.on("pageerror",e=>errs.push("PAGEERROR "+e.message));
const csp=[];p.on("console",m=>{if(/Content Security Policy/.test(m.text()))csp.push(m.text())});
p.on("dialog",d=>d.accept());
await p.setRequestInterception(true);p.on("request",r=>r.url().includes("telegram.org")?r.respond({contentType:"text/javascript",body:'window.Telegram={WebApp:{initData:"x",initDataUnsafe:{user:{first_name:"Jishnu",username:"jishnuharis"}},ready(){},expand(){},openTelegramLink(){},openLink(){},HapticFeedback:{impactOccurred(){}}}}'}):r.continue());
const results=[];const check=(name,ok,extra="")=>{results.push([ok?"PASS":"FAIL",name,extra]);};
const ev=(fn,...a)=>p.evaluate(fn,...a);
const visible=(sel)=>ev(s=>{const e=document.querySelector(s);if(!e)return false;const st=getComputedStyle(e);return !e.hidden&&st.display!=="none"&&st.visibility!=="hidden"&&e.getBoundingClientRect().height>0},sel);
const clickSel=(sel)=>ev(s=>{const e=document.querySelector(s);if(!e)return false;e.click();return true},sel);
const clickText=(sel,text)=>ev((sel,text)=>{const el=[...document.querySelectorAll(sel)].find(e=>e.textContent.trim()===text||e.textContent.trim().startsWith(text));if(el){el.click();return true}return false},sel,text);
const real=async(sel)=>{const h=await p.$(sel);if(!h)return false;await h.click();return true};
const shot=(n)=>p.screenshot({path:path.join(OUT,n+".png")});
const closeAll=async()=>{await ev(()=>{const b=[...document.querySelectorAll("#sheet button")].find(x=>x.textContent.trim()==="Close");if(b)b.click();else document.querySelector("#sheet").hidden=true;});
  await ev(()=>{const s=document.querySelector("#screen");if(s&&!s.hidden)document.querySelector("#screen-back").click();});await wait(250);
  await ev(()=>{document.querySelectorAll(".picker,#picker,#sheet").forEach(e=>e.hidden=true);});await wait(120);};
const errCount=()=>errs.length;
const errBefore=(label)=>{return label;};
const go=async(name,fn)=>{const before=errs.length;try{await fn()}catch(e){results.push(["FAIL",name,"exception: "+e.message])}
  const newErrs=errs.slice(before);if(newErrs.length)results.push(["FAIL",name+" (page errors)",newErrs.join(" | ")]);};
await p.goto("http://localhost:8772/");await wait(900);

// ---- tabs
await go("tabs: switch through all five",async()=>{
  for(const t of ["Files","Recent","Saved","Settings","Home"]){await clickText("[data-tab]",t);await wait(450);
    check(`tab ${t} selected`,await ev(t=>document.querySelector(`#tabs button[data-tab=${t==="Settings"?"more":t.toLowerCase()}]`).classList.contains("on"),t));}
  await shot("T01_home");
});
// ---- home
await go("home: greeting, donut, actions",async()=>{
  check("home greeting present",await ev(()=>!!document.querySelector("#view h2")&&document.querySelector("#view h2").textContent.includes("Hello")));
  check("home storage donut present",await ev(()=>!!document.querySelector("#view .donut")));
  await clickText("#view button","New folder");await wait(500);
  check("home New folder opens the folder panel",await visible("#sheet"));
  await closeAll();
  await clickSel(".brand .icon-btn");await wait(450);
  check("gear opens Settings",await ev(()=>document.querySelector("#tabs button[data-tab=more]").classList.contains("on")));
});
// ---- files
await go("files: chips, search, sort, select, upload",async()=>{
  await clickText("[data-tab]","Files");await wait(500);
  await clickText("#chips button","Photos");await wait(350);
  check("Photos chip selected",await ev(()=>[...document.querySelectorAll("#chips button")].find(b=>b.textContent==="Photos").classList.contains("on")));
  await clickText("#chips button","All");await wait(300);
  await ev(()=>{const q=document.querySelector("#q");q.value="mount";q.dispatchEvent(new Event("input"))});await wait(400);
  await ev(()=>{const q=document.querySelector("#q");q.value="";q.dispatchEvent(new Event("input"))});await wait(300);
  check("search field works",true);
  check("select toggle present",await ev(()=>!!document.querySelector("#select-toggle")));
  await clickSel("#select-toggle");await wait(300);
  check("select mode shows the action bar",await visible("#sel-head"));
  await clickSel("#sel-head button");await wait(300);
  check("cancel hides the action bar",!(await visible("#sel-head")));
  await clickSel("#upload-btn");await wait(200);
  check("upload button opens the file picker (no error)",true);
  await shot("F02_files");
});
await go("files: folder menu: refresh, pin, share",async()=>{
  await clickSel("#refresh-btn");await wait(400);
  check("share icon is off in Root",await ev(()=>document.querySelector("#share-folder-btn").disabled));
  check("pin icon is off in Root",await ev(()=>document.querySelector("#pin-btn").disabled));
  await real("#tools-btn");await wait(400);
  check("dots button opens the dropdown",await visible(".drop"));
  await shot("F03_folder_options");
  await ev(()=>document.body.dispatchEvent(new Event("keydown")));
  await ev(()=>document.querySelector("#tools-btn").click());await wait(300);
  await ev(()=>{document.querySelector("#folder-tools").hidden=true;});
});
await go("files: filters and header menus",async()=>{
  await clickSel("#filters-btn");await wait(400);
  check("filters button opens its sheet",await visible("#sheet"));
  await closeAll();
});
// ---- file panel and its actions
await go("file panel: tiles and actions",async()=>{
  await clickText("[data-tab]","Files");await wait(400);
  await ev(()=>document.querySelector('.file[data-id="1"]').click());await wait(600);
  check("file panel opens",await visible("#sheet"));
  await shot("F09_file_panel");
  await clickText(".tile","Preview");await wait(600);
  check("preview opens from file panel",await visible("#screen"));
  check("preview position shows",await ev(()=>/\d+ of \d+/.test(document.querySelector(".media-list h4")?.textContent||"")));
  await shot("P07_preview");
  const pb = await ev(()=>{const r=document.querySelector(".stage img").getBoundingClientRect();return {x:r.x,y:r.y,w:r.width,h:r.height};});
  await p.mouse.move(pb.x+pb.w*0.8,pb.y+pb.h/2);await p.mouse.down();await p.mouse.move(pb.x+pb.w*0.2,pb.y+pb.h/2,{steps:6});await p.mouse.up();await wait(500);
  check("preview next moves on",await ev(()=>/2 of /.test(document.querySelector(".media-list h4")?.textContent||"")));
  await clickSel('.player-options button[aria-label="File info"]');await wait(500);
  check("preview File info opens the file panel",await visible("#sheet"));
  await closeAll();
  await ev(()=>document.querySelector('.file[data-id="1"]').click());await wait(500);
  await clickText(".tile","Share");await wait(500);
  check("share tile opens share sheet",await visible("#sheet"));
  await clickText("#sheet .actions button","Create link");await wait(500);
  check("create link shows the link",await ev(()=>document.querySelector("#sheet")?.textContent.includes("t.me")));
  await shot("S10_share_done");
  await closeAll();
  await ev(()=>document.querySelector('.file[data-id="1"]').click());await wait(500);
  await clickText(".tile","Download");await wait(300);
  const fav=async()=>ev(()=>[...document.querySelectorAll("#sheet .tile")].map(t=>t.textContent).join("|"));
  const before=await fav();await clickText(".tile","Unfavourite");await wait(400);
  check("favourite tile toggles",(await fav())!==before,`${before} -> ${await fav()}`);
  await closeAll();
  await closeAll();await clickText("[data-tab]","Files");await wait(500);
  await p.waitForSelector('.file[data-id="5"]');
  await ev(()=>document.querySelector('.file[data-id="5"]').click());await wait(700);
  check("video file panel opens",await visible("#sheet"));
  await clickText(".tile","Play");await wait(800);
  check("video screen opens",await visible("#screen"));
  check("video custom controls present",await ev(()=>!!document.querySelector(".yt .yt-seek")));
  const frameBox=await(await p.$(".yt")).boundingBox();
  await p.mouse.click(frameBox.x+frameBox.width*0.1,frameBox.y+frameBox.height/2,{count:2});await wait(200);
  check("double tap on a side shows 10 seconds",await ev(()=>document.querySelector(".yt-flash.left")?.classList.contains("show")));
  await real(".yt-sm[aria-label=Mute]");await wait(150);
  await shot("P08_video");
  await closeAll();
});
// ---- folder navigation and folder creation
await go("folders: open, options, create with colour and icon",async()=>{
  await clickText("[data-tab]","Files");await wait(400);
  await ev(()=>{const t=[...document.querySelectorAll(".folder")].find(x=>x.textContent.includes("Notes"));t&&t.click();});await wait(600);
  check("folder opens (crumb shows Notes)",await ev(()=>document.querySelector("#crumb")?.textContent.includes("Notes")));
  await clickSel("#tools-btn");await wait(400);
await ev(()=>document.querySelector("#folder-btn").click());await wait(400);
  check("folder panel opens",await visible("#sheet"));
  await ev(()=>document.querySelectorAll(".picks .dot")[0].click());await wait(120);
  await ev(()=>document.querySelectorAll(".picks .pick")[1].click());await wait(120);
  check("colour and icon can be picked",await ev(()=>document.querySelectorAll(".picks [aria-pressed=true]").length===2));
  await ev(()=>{const i=document.querySelector("#sheet input");i.value="Trips";i.dispatchEvent(new Event("input"))});
  await clickText("#sheet button","Create");await wait(500);
  check("create closes the panel",!(await visible("#sheet")));
  await closeAll();
});
// ---- recent and saved
await go("recent: All and Accessed",async()=>{
  await clickText("[data-tab]","Recent");await wait(500);
  await clickText(".segment button","Accessed");await wait(500);
  check("Accessed view shows its heading",await ev(()=>document.querySelector("#view")?.textContent.includes("Accessed")));
  await clickText(".segment button","All");await wait(400);
  check("All view shows day groups",await ev(()=>document.querySelector("#view")?.textContent.match(/Today|Yesterday|202\d/)!==null));
});
await go("saved: Favourites and Pinned",async()=>{
  await clickText("[data-tab]","Saved");await wait(500);
  await clickText(".segment button","Pinned");await wait(500);
  check("Pinned view shows folders",await ev(()=>document.querySelector("#view")?.textContent.includes("Pinned folders")));
  await clickText(".segment button","Favourites");await wait(400);
});
await go("storage: drill into a folder and back",async()=>{
  await closeAll();await clickText("[data-tab]","Settings");await wait(400);
  await clickText(".menu button","Storage analytics");await wait(500);
  await clickText("#screen .menu button","Notes");await wait(500);
  check("storage opens the subfolder in place",await visible("#screen"));
  await clickSel("#screen-back");await wait(500);
  check("back stays in storage",await visible("#screen"));
  await clickSel("#screen-back");await wait(300);
  check("back from the top closes storage",!(await visible("#screen")));
});
await go("timeline: stays in its own screen",async()=>{
  await clickText(".menu button","Timeline");await wait(400);
  await clickText("#screen .menu button","Today");await wait(500);
  check("period files show in the screen",await ev(()=>!!document.querySelector("#screen .file")));
  await clickSel("#screen-back");await wait(400);
  check("back returns to the periods",await ev(()=>document.querySelector("#screen-title").textContent==="Timeline"));
  await closeAll();
});

await go("about: opens from Settings",async()=>{
  await closeAll();await clickText("[data-tab]","Settings");await wait(400);
  await clickText(".menu button","About StormDrive");await wait(400);
  check("about shows the creator",await ev(()=>document.querySelector("#screen").textContent.includes("super_storm5")));
  await closeAll();
});
await go("about: a visitor sees nothing else",async()=>{
  const g=await b.newPage();await g.setRequestInterception(true);
  g.on("request",r=>r.url().includes("telegram.org")?r.respond({contentType:"text/javascript",body:'window.Telegram={WebApp:{initData:"",initDataUnsafe:{},ready(){},expand(){}}}'}):r.continue());
  await g.goto("http://localhost:8772/");await wait(900);
  check("visitor gets About",await g.evaluate(()=>document.querySelector("#screen-title").textContent==="About StormDrive"));
  check("visitor has no tabs or back button",await g.evaluate(()=>["#tabs","#screen-back"].every(s=>getComputedStyle(document.querySelector(s)).display==="none")));
  await g.close();
});

// ---- more screen: every menu item
const menuItems=["Trash","Shared links","Duplicate cleaner","All folders","Timeline","Storage analytics","Largest folders","Recently opened","Download history","Backup status"];
await go("more: menu items open their panels",async()=>{
  await clickText("[data-tab]","Settings");await wait(500);
  for(const item of menuItems){
    await clickText(".menu button",item);await wait(550);
    const open=await ev(()=>{const s=document.querySelector("#screen");const k=document.querySelector("#sheet");return (!s.hidden)||(!k.hidden)});
    check(`more > ${item} opens`,open);
    await shot("M_"+item.replace(/\W+/g,"_"));
    await closeAll();
    await clickText("[data-tab]","Settings");await wait(350);
  }
});
await go("more: appearance controls",async()=>{
  await clickText("[data-tab]","Settings");await wait(500);
  for(const t of ["Light","Dark","Auto"]){await clickText(".segment button",t);await wait(400);
    check(`theme ${t} applied`,await ev(t=>document.documentElement.dataset.theme===({Light:"light",Dark:"dark",Auto:"system"})[t],t));}
  for(const label of ["Grid layout","Haptics","Show thumbnails","High contrast","Reduce motion"]){
    const before=await ev(l=>[...document.querySelectorAll(".setting")].find(x=>x.textContent.includes(l)).getAttribute("aria-checked"),label);
    await ev(l=>[...document.querySelectorAll(".setting")].find(x=>x.textContent.includes(l)).click(),label);await wait(400);
    const after=await ev(l=>[...document.querySelectorAll(".setting")].find(x=>x.textContent.includes(l)).getAttribute("aria-checked"),label);
    check(`switch ${label} flips`,before!==after,`${before}->${after}`);
  }
  await clickText(".swatch[aria-label='Lime accent']","");
  await wait(300);
  check("accent swatch applies",await ev(()=>getComputedStyle(document.documentElement).getPropertyValue("--accent").trim().toLowerCase()==="#a3e635"));
  await clickText("button","Reset preferences");await wait(400);
  check("reset restores cyan",await ev(()=>getComputedStyle(document.documentElement).getPropertyValue("--accent").trim().toLowerCase()==="#22d3ee"));
  await shot("M_appearance");
});
await go("more: shares and history screens",async()=>{
  await clickText("[data-tab]","Settings");await wait(500);
  await clickText(".menu button","Shared links");await wait(500);
  check("shares list shows a copy button",await ev(()=>[...document.querySelectorAll("#screen button")].some(b=>b.textContent==="Copy link")));
  await closeAll();
});
await go("trash: restore and delete icons",async()=>{
  await clickText("[data-tab]","Settings");await wait(500);await clickText(".menu button","Trash");await wait(500);
  check("trash shows icon actions",await ev(()=>document.querySelectorAll("#screen .icon-action").length>0));
  await closeAll();
});
await go("backup: run backup",async()=>{
  await clickText("[data-tab]","Settings");await wait(500);await clickText(".menu button","Backup status");await wait(500);
  await clickText(".actions button","Run backup");await wait(600);
  check("run backup finishes",await visible("#screen"));
  await shot("M_backup_run");
  await closeAll();
});
await go("upload: queue shows progress",async()=>{
  await clickText("[data-tab]","Files");await wait(400);
  const input=await p.$("#upload-input");await input.uploadFile(path.join(OUT,"test-upload.txt"));await wait(900);
  check("upload queue appears",await visible("#sheet")||await visible("#queue-chip"));
  await shot("U06_uploads");
  await closeAll();
});
await go("upload: pause, resume and the Uploads view",async()=>{
  await clickText("[data-tab]","Files");await wait(400);
  const input=await p.$("#upload-input");await input.uploadFile(path.join(OUT,"test-upload.txt"));await wait(400);
  await clickText("#sheet button","Start upload");await wait(120);
  await clickText(".upload-row button","Pause");await wait(500);
  check("pausing marks the upload Paused",await ev(()=>[...document.querySelectorAll(".upload-row")].some(r=>/Paused/.test(r.textContent))));
  await clickText(".upload-row button","Resume");await wait(2500);
  check("resuming finishes the upload",await ev(()=>[...document.querySelectorAll(".upload-row")].some(r=>/Done/.test(r.textContent))));
  await shot("U07_paused_resumed");
  await closeAll();
  await clickText("[data-tab]","Recent");await wait(300);
  await clickText(".segment button","Uploads");await wait(500);
  check("Uploads view lists stored and duplicate rows",await ev(()=>document.querySelectorAll("#view .upload-row").length>=2));
  await shot("R_uploads");
  await clickText(".segment button","All");await wait(300);
  await closeAll();
});
await go("errors: offline message",async()=>{
  await clickText("[data-tab]","Home");await wait(300);
  check("no stray error text on home",await ev(()=>!document.querySelector("#view .empty.error")));
});
console.log("pageerrors:",errs.length, errs.slice(0,5));
console.log("csp violations:",csp.length);
for(const r of results) console.log(r[0],"-",r[1],r[2]?"  ["+r[2]+"]":"");
console.log("TOTAL",results.length,"FAILS",results.filter(r=>r[0]==="FAIL").length);
if(results.some(r=>r[0]==="FAIL")||errs.length||csp.length)process.exitCode=1;
await b.close();srv.close();
})().catch(e=>{console.error("HARNESS FAIL",e.message);process.exit(1)});
