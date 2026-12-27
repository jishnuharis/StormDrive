// The page script, joined from its parts the same way the server does it.
const fs=require("fs"),path=require("path");
module.exports=(root)=>{const d=path.join(root,"miniapp_js");return fs.readdirSync(d).filter((f)=>f.endsWith(".js")).sort().map((f)=>fs.readFileSync(path.join(d,f),"utf8")).join("");};
