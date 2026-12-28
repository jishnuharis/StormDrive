// Video player: controls timing, centring, full screen, and going back to a video after File info.
const http=require("http"),fs=require("fs"),path=require("path"),assert=require("assert"),chromium=require("@sparticuz/chromium"),pp=require("puppeteer-core");
const root=path.join(__dirname,"../../");
const clip=Buffer.from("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","base64");
const files=[2,3].map((id)=>({id,type:"video",name:"clip"+id+".mp4",size:1,tags:[],stored_at:"2026-01-01",folder:"Root",note:"",duration:13}));
const srv=http.createServer((q,r)=>{const u=q.url.split("?")[0];const s={"/":["miniapp_page.html","text/html"],"/app.js":["miniapp_app.js","text/javascript"],"/app.css":["miniapp_style.css","text/css"]}[u];
if(s){r.setHeader("content-type",s[1]);return r.end(s[0]==="miniapp_app.js"?require("./appjs.cjs")(root):fs.readFileSync(root+s[0]))}
if(u.startsWith("/stream/")){r.setHeader("content-type","video/mp4");r.setHeader("accept-ranges","bytes");return r.end(clip)}
r.setHeader("content-type","application/json");const m=u.match(/^\/api\/file\/(\d+)/);
r.end(JSON.stringify(m?files.find((f)=>f.id===Number(m[1])):u==="/api/stream-token"?{url:"/stream/2"}:{files,folders:[],pins:[],opened:[],total:2}))});
const wait=ms=>new Promise(r=>setTimeout(r,ms));
srv.listen(0,async()=>{const b=await pp.launch({args:chromium.args,executablePath:await chromium.executablePath(),headless:true});
try{const p=await b.newPage();await p.setViewport({width:390,height:844});const errs=[];p.on("pageerror",e=>errs.push(e.message));
await p.setRequestInterception(true);p.on("request",r=>r.url().includes("telegram.org")?r.respond({contentType:"text/javascript",body:'window.Telegram={WebApp:{initData:"x",initDataUnsafe:{},ready(){},expand(){}}}'}):r.continue());
await p.goto(`http://localhost:${srv.address().port}/`);await p.click("[data-tab=files]");await wait(400);
const ev=(fn,...a)=>p.evaluate(fn,...a);
const idle=()=>ev(()=>document.querySelector(".yt").classList.contains("idle"));
const openVideo=async()=>{await ev(()=>document.querySelector('.file[data-id="2"]').click());await wait(400);
  await ev(()=>[...document.querySelectorAll("#sheet .tile")].find(t=>t.textContent.includes("Play")).click());await wait(500);};
await openVideo();
assert.strictEqual(await idle(),false,"controls show when the player opens");
await wait(5600);assert.strictEqual(await idle(),true,"controls go after five seconds");
const box=await(await p.$(".yt")).boundingBox();
await p.mouse.click(box.x+box.width*0.5,box.y+box.height*0.15);await wait(300);
assert.strictEqual(await idle(),false,"a tap on the empty picture shows the controls");
await p.mouse.click(box.x+box.width*0.5,box.y+box.height*0.15);await wait(300);
assert.strictEqual(await idle(),true,"a second tap on the empty picture hides them");
await ev(()=>{const c=document.querySelector(".yt-center");c.style.visibility="visible";});
const centred=await ev(()=>{const f=document.querySelector(".yt").getBoundingClientRect();const c=document.querySelector(".yt-center").getBoundingClientRect();return Math.abs((f.top+f.height/2)-(c.top+c.height/2))<2});
assert(centred,"play, previous and next sit in the centre of the frame");
// File info opens over the player; closing it must leave the player able to play.
await ev(()=>[...document.querySelectorAll(".player-options button")].find(b=>b.getAttribute("aria-label")==="File info").click());await wait(400);
assert.strictEqual(await ev(()=>!document.querySelector("#sheet").hidden),true,"File info opens");
await ev(()=>[...document.querySelectorAll("#sheet button")].find(b=>b.textContent==="Close").click());await wait(300);
await ev(()=>document.querySelector(".yt-play").click());await wait(900);
assert.strictEqual(await ev(()=>{const v=document.querySelector("#screen video");return !!v&&!!v.getAttribute("src")&&!v.paused&&v.currentTime>0}),true,"after File info, play still works");
// Full screen covers the viewport.
await ev(()=>document.querySelector('.yt-sm[aria-label="Full screen"]').click());await wait(300);
assert.strictEqual(await ev(()=>{const f=document.querySelector(".yt").getBoundingClientRect();return document.querySelector(".yt").classList.contains("fill")&&Math.round(f.width)===innerWidth&&Math.round(f.height)===innerHeight}),true,"full screen fills the screen");
await ev(()=>document.querySelector('.yt-sm[aria-label="Exit full screen"]').click());await wait(200);
// Next moves on at once: the old picture is stopped right away.
await ev(()=>document.querySelector("#screen .nav-next").click());
assert.strictEqual(await ev(()=>document.querySelector("#screen-title").textContent),"clip3.mp4",
  "Next opens the next file");
assert.deepStrictEqual(errs,[]);console.log("player ok")}
catch(e){console.error("player test:",e.message);process.exitCode=1}finally{await b.close();srv.close()}});
