import vm from "node:vm";
import assert from "node:assert/strict";
import fs from "node:fs";
const source = fs.readFileSync(new URL("../worker.js",import.meta.url),"utf8");
const {default:worker}=await import("data:text/javascript;base64,"+Buffer.from(source).toString("base64"));
async function open(path) {
  const response=await worker.fetch(new Request("https://ui.test"+path),{});
  assert.equal(response.status,200);
  const html=await response.text();
  const code=html.match(/<script>([\s\S]*?)<\/script>/)[1];
  const calls=[], fetches=[], elements=new Map(); let buttons=[];
  const ctx=new Proxy({}, {get(o,k){return o[k]??(k==="measureText"?s=>({width:String(s).length*6}):(...a)=>calls.push([k,...a]));}});
  function el(){return {children:[],style:{},dataset:{},clientWidth:600,value:"",classList:{remove(){},add(){}},
    addEventListener(){},focus(){this.focused=true},scrollIntoView(){this.scrolled=true},getContext(){return ctx},
    replaceChildren(){this.children=[];this.innerHTML="";},querySelector(){return null},append(x){this.children.push(x);}};}
  function $(id){if(!elements.has(id))elements.set(id,el());return elements.get(id);}
  const doc={getElementById:$,createElement:el,querySelector(){return null},querySelectorAll(s){
    if(s!=="#orders .fill-jump")return [];
    return buttons=[...(($("orders").innerHTML||"").matchAll(/data-fill='([0-9]+)'/g))].map((m)=>({dataset:{fill:m[1]}}));
  }};
  const sandbox=vm.createContext({document:doc,window:{devicePixelRatio:1},setInterval(){},
    fetch:(path,options)=>{fetches.push([path,options?.method??"GET"]);return new Promise(()=>{});}});
  vm.runInContext(code,sandbox);
  return {$,calls,sandbox,fetches,buttons:()=>buttons,marks:()=>calls.filter(c=>c[0]==="fillText"&&/[▲▼]/.test(c[1]))};
}
const ms=(x)=>Date.parse("2026-12-22T"+x+":00+08:00");
const BTC="BTC-USDT-SWAP",ETH="ETH-USDT-SWAP";
const tr=(symbol,kind,side,time,reason)=>({symbol,kind,side,time:ms(time),price:100,fee:0.05,net:kind==="close"?1:null,contracts:1,reason});
const openBtc=tr(BTC,"open",1,"03:04","進場理由");
const closeBtc=tr(BTC,"close",1,"03:05","平倉理由");
const old=tr(BTC,"open",-1,"02:59","超出視窗"),gap=tr(BTC,"close",-1,"03:11","缺桶"),right=tr(BTC,"open",1,"03:20","右端界外");
const current=tr(ETH,"open",1,"03:06","ETH 目前持有");
const unknown={...tr(ETH,"open",1,"01:00",null)};
const interval=t=>[ms(t),101,104,99,102,7];
const c=await open("/crypto");
const cSnap={initial_twd:1000,initial_usdt:30,equity_twd:1001,equity_usdt:31,updated_at:ms("03:29"),
  trades:[unknown,old,openBtc,closeBtc,current,gap,right],position:{symbol:ETH,side:1,opened_at:current.time,entry:100,contracts:1,qty:1},
  candles:{[BTC]:[interval("03:15"),interval("03:00"),interval("03:05")],[ETH]:[interval("03:05")]}};
c.sandbox.render(cSnap);c.$("symbtns").children[0].onclick();
const marks=c.marks().slice(-2);
assert.equal(marks[0][1],"▲");assert.equal(marks[1][1],"▼");
assert.ok(marks[1][2]>marks[0][2],"03:04 belongs to 03:00, 03:05 begins new candle");
assert.match(c.$("knote").textContent,/3 筆沒有對應/);
const cCards=c.$("rows").children;
assert.match(cCards.find(x=>x.innerHTML.includes("進場理由")).innerHTML,/已平倉/);
assert.match(cCards.find(x=>x.innerHTML.includes("ETH 目前持有")).innerHTML,/持有中/);
assert.match(cCards.find(x=>x.innerHTML.includes("未記錄成交原因")).innerHTML,/未確認是否平倉/);
assert.match(cCards[0].innerHTML,/USDT/);assert.equal(c.$("capital").textContent,"NT$1,000");
cCards.find(x=>x.innerHTML.includes("ETH 目前持有")).children[0].onclick();
assert.match(c.$("ktitle").textContent,/ETH USDT/);assert.match(c.$("cryptoFillNote").textContent,/ETH 目前持有.*03:05/);
assert.equal(c.$("ktitle").focused,true);
c.sandbox.readCryptoFill(gap,cSnap);assert.match(c.$("cryptoFillNote").textContent,/缺桶.*沒有對應/);
assert.deepEqual(c.fetches,[["/api/crypto-state","GET"]]);

const stock=await open("/");
const day="20261222";
const st=(time,reason)=>({symbol:"0050",time,reason,side:"buy",fill_price:60,shares:1});
const match=st("2026-12-22T09:04:59+08:00","對應進場原文");
const missing=st("2026-12-22T09:11:00+08:00","這根不存在");
const past=st("2026-12-21T01:04:00Z","昨日成交");
const noday=st("2026-12-20T09:04:00+08:00","日 K 資料缺口");
const d={snapshot:{date:day,groupA:{orders:[match,missing,past,noday],position_shares:100,position_symbol:"0050"},groupB:{},
  scan_board:[{symbol:"0050",price:60,daily:[{date:"20261221",open:58,high:61,low:57,close:60}],
    series:[{t:"09:00",price:59},{t:"09:04",price:60},{t:"09:05",price:60}]}]},week_days:[]};
stock.sandbox.render(d);
assert.match(stock.$("positions").innerHTML,/class='scroll position-scroll'[^>]*tabindex='0'><table>[\s\S]*<\/table><\/div>/);
assert.match(stock.$("chartnote").textContent,/1 筆沒有對應/);
assert.equal(stock.marks().length,3,"historical day marker lands on correct day, missing day skipped");
assert.ok(stock.marks()[0][2]>stock.marks()[2][2],"yesterday on earlier daily candle");
stock.calls.length=0;
stock.sandbox.KMODE="min";stock.sandbox.render(d);
assert.equal(stock.marks().length,1);
assert.match(stock.$("chartnote").textContent,/3 筆沒有對應/);
assert.equal(stock.buttons().length,4);
stock.buttons()[1].onclick();assert.match(stock.$("stockFillNote").textContent,/對應進場原文.*09:00 K 線/);
stock.buttons()[3].onclick();assert.match(stock.$("stockFillNote").textContent,/日 K 資料缺口.*沒有對應/);
assert.deepEqual(stock.fetches,[["/api/state","GET"]]);
assert.notEqual(typeof match._g,"string","render does not mutate raw history");
console.log("PASS: mock Worker HTML routes, browser script parsing and render, stock/crypto markers, history lifecycle, record reason and chart selection, no write requests.");
const assertCommand=(ctx,name)=>ctx.$("cmdMap").children.find(n=>n.children[0].textContent===name);
for(const pathname of ["/","/crypto"]){
  const page=await open(pathname);
  assert.match(page.$("cmdState").textContent,/尚未取得/);
  assert.equal(assertCommand(page,"實單執行").children[1].textContent,"未接入");
}
c.sandbox.render(cSnap);
assert.match(c.$("cmdState").textContent,/最後快照/);
assert.equal(assertCommand(c,"成交回報").children[0].children[0].textContent,"7 筆成交紀錄");
assert.match(assertCommand(c,"持倉追蹤").children[1].textContent,/ETH · 多單/);
c.sandbox.commandCenter("crypto",{updated_at:Date.now()-11*60000,trades:[],position:null});
assert.match(c.$("cmdState").textContent,/資料未更新/);
assert.equal(assertCommand(c,"成交回報").children[0].children[0].textContent,"0 筆成交紀錄");
c.sandbox.commandCenter("crypto",{updated_at:Date.now(),trades:[],position:null},null,true);
assert.match(c.$("cmdState").textContent,/讀取失敗 · 保留上次快照/);
const k=await open("/");
const ts=new Date().toISOString();
k.sandbox.commandCenter("stock",{received_at:ts,settled:true,scan_board:[{symbol:"0050",price:60}],
  decisions:{A:"已回報 & <測試>",B:"觀察"},groupA:{orders:[{symbol:"0050",time:ts,fill_price:60,reason:"<僅作文字>"}, {symbol:"0050",time:"2026-01-02 09:00:00",fill_price:59,reason:"較早"}]},groupB:{orders:[]}},
  {symbol:"0050",gate_ok:false});
assert.match(k.$("cmdState").textContent,/已結算 · 近期快照/);
assert.equal(assertCommand(k,"成交回報").children[0].children[0].textContent,"A 2 筆 · B 0 筆");
assert.match(assertCommand(k,"成交回報").children[1].textContent,/<僅作文字>/);
assert.match(assertCommand(k,"決策快照").children[1].textContent,/已回報 & <測試>/);
assert.match(assertCommand(k,"風險檢查").children[1].textContent,/成本閘門未通過/);
assert.equal(k.$("cmdDecision").textContent,"A：已回報 & <測試>／B：觀察");
assert.match(assertCommand(k,"決策快照").className,/core/);
const standalone=await (await worker.fetch(new Request("https://ui.test/"),{})).text();
assert.match(standalone,/決策快照詳情/);
assert.match(standalone,/cmd-map:before/);
assert.match(standalone,/cmd-node\.core\{grid-area:2\/2/);
