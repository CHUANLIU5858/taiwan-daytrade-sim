// 台股當沖模擬公開頁 · 交易終端版（Muse 操作、真行情假下單）
// 公開唯讀頁面 + token 保護的引擎推送 API。資料全部來自模擬引擎快照，不連券商、不下單。
// 版面比照券商看盤下單終端：報價列、自選股、五檔、分時圖、下單面板（模擬展示）、
// 庫存損益、委託/成交回報、訊號區、一週戰績。頁面每 5 秒局部更新，不整頁重載。

const WEEK_DAYS = ["20261221", "20261222", "20261223", "20261224"];

function json(obj, status) {
  return new Response(JSON.stringify(obj), {
    status: status || 200,
    headers: { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" },
  });
}

async function handlePush(request, env) {
  const token = request.headers.get("x-push-token") || "";
  if (!env.PUSH_TOKEN || token !== env.PUSH_TOKEN) return json({ ok: false, error: "unauthorized" }, 401);
  let body;
  try { body = await request.json(); } catch (e) { return json({ ok: false, error: "bad json" }, 400); }
  if (!body || typeof body !== "object" || !body.snapshot) return json({ ok: false, error: "missing snapshot" }, 400);
  const snap = body.snapshot;
  snap.received_at = new Date().toISOString();
  await env.SIM.put("latest", JSON.stringify(snap));
  if (Array.isArray(body.log)) {
    await env.SIM.put("log", JSON.stringify(body.log.slice(-120)));
  }
  if (body.settlements && typeof body.settlements === "object") {
    for (const [d, s] of Object.entries(body.settlements)) {
      if (/^\d{8}$/.test(d)) await env.SIM.put("settlement:" + d, JSON.stringify(s));
    }
  }
  if (body.weekly) await env.SIM.put("weekly", JSON.stringify(body.weekly));
  return json({ ok: true, received_at: snap.received_at });
}

async function handleState(env) {
  const latest = await env.SIM.get("latest");
  const log = await env.SIM.get("log");
  const weekly = await env.SIM.get("weekly");
  const settlements = {};
  const listed = await env.SIM.list({ prefix: "settlement:" });
  for (const k of listed.keys) {
    const d = k.name.slice("settlement:".length);
    if (d < "20261228") continue;
    const s = await env.SIM.get(k.name);
    if (s) settlements[d] = JSON.parse(s);
  }
  return json({
    snapshot: latest ? JSON.parse(latest) : null,
    log: log ? JSON.parse(log) : [],
    settlements,
    weekly: weekly ? JSON.parse(weekly) : null,
    week_days: Object.keys(settlements).sort(),
    server_time: new Date().toISOString(),
  });
}

// UI-only view of reported snapshot fields. Existing engines own all decisions and writes.
const COMMAND_STYLE = `
.command{max-width:1420px;margin:12px auto;padding:16px;border:1px solid #304366;border-radius:16px;background:radial-gradient(ellipse at 48% 45%,#172c49,#101a29 45%,#10151f 82%);color:#e3edff}
.command-summary{display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;min-height:42px;cursor:pointer;font-size:16px}.command-summary::after{content:"＋ 展開";color:#a9bad2;font-size:13px}.command[open]>.command-summary::after{content:"− 收合"}.command-summary:focus-visible{outline:2px solid #80b9ff;outline-offset:3px}.command-wrap{margin:0 10px}.command header{display:flex;flex-wrap:wrap;align-items:baseline;justify-content:space-between;gap:6px}.command h2{font-size:17px;margin:0;color:#f0f5ff}.command p{margin:0}
.cmd-state,.cmd-note{color:#a9bad2;font-size:12px}.cmd-state{overflow-wrap:anywhere}
.cmd-map{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));grid-template-rows:repeat(3,minmax(72px,auto));gap:4px 12px;align-items:center;justify-items:center;max-width:1040px;margin:12px auto;position:relative;isolation:isolate}
.cmd-map:before{content:"";position:absolute;inset:0;z-index:-1;pointer-events:none;background:center/100% 100% no-repeat url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 900 300' preserveAspectRatio='none'%3E%3Cellipse cx='450' cy='150' rx='300' ry='120' fill='none' stroke='%23354862' stroke-width='1.3' stroke-dasharray='4 7'/%3E%3Cellipse cx='450' cy='150' rx='216' ry='83' fill='none' stroke='%23253651' stroke-width='1.3'/%3E%3Cpath d='M450 150L240 46M450 150L660 46M450 150L150 150M450 150L750 150M450 150L240 254M450 150L660 254' stroke='%23465e85' stroke-width='1.3' fill='none'/%3E%3C/svg%3E")}
.cmd-node{position:relative;min-width:0;width:100%;max-width:236px;border:1px solid #344761;border-left:3px solid #80aafd;border-radius:28px;background:#111d30;padding:7px 12px 8px;text-align:center;overflow-wrap:anywhere}
.cmd-node strong,.cmd-node summary{display:block;font-size:12px;color:inherit;margin:0 0 2px;font-weight:700}.cmd-node span{font-size:13px;color:#edf3ff}
.cmd-node:not(.core) strong:before,.cmd-node summary:before{content:"";width:6px;height:6px;border-radius:50%;display:inline-block;background:currentColor;margin-right:6px;vertical-align:2px}
.cmd-node summary{cursor:pointer}.cmd-node summary span{display:block;margin-top:3px;font-weight:400}.cmd-node summary:after{content:" ＋"}.cmd-node[open] summary:after{content:" −"}.cmd-node summary:focus-visible{outline:2px solid #a7c2ff;outline-offset:3px;border-radius:5px}.cmd-node p.cmd-note{margin:5px 0 0;max-height:5.5em;overflow:auto}
.cmd-node.core{grid-area:2/2;align-self:center;display:flex;flex-direction:column;justify-content:center;aspect-ratio:1;width:132px;padding:11px;border:1px solid #92aafa!important;border-radius:50%;background:radial-gradient(circle,#243e65,#18243e);box-shadow:0 0 0 7px #496db542,0 0 0 15px #567bc722,0 0 38px #5d85e439;z-index:1}
.cmd-node.core strong{font-size:15px;letter-spacing:.02em}.cmd-node.core span{font-size:11px;line-height:1.25;display:-webkit-box;-webkit-box-orient:vertical;overflow:hidden;-webkit-line-clamp:2}
.cmd-node:nth-child(1){grid-area:1/1;transform:translateX(14%)}
.cmd-node:nth-child(2){grid-area:1/3;transform:translateX(-14%)}
.cmd-node:nth-child(3){grid-area:2/1}
.cmd-node:nth-child(5){grid-area:2/3}
.cmd-node:nth-child(6){grid-area:3/1;transform:translateX(14%)}
.cmd-node:nth-child(7){grid-area:3/3;transform:translateX(-14%)}
.cmd-decision{max-width:1040px;margin:2px auto 8px;color:#c8d8f6;border-top:1px solid #263650;padding-top:6px;overflow-wrap:anywhere}
.cmd-decision summary{cursor:pointer;font-size:12px}.cmd-decision p{padding:4px 0;color:#edf3ff}
@media(max-width:640px){.command{padding:12px}.cmd-map{grid-template-columns:repeat(2,minmax(0,1fr));grid-template-rows:auto;gap:8px;margin:11px 0}.cmd-map:before{display:none}.cmd-node:nth-child(n){grid-area:auto;transform:none;padding:7px 6px;max-width:none}.cmd-node.core{grid-column:1/-1;grid-row:1;aspect-ratio:auto;width:100%;border-radius:26px}.cmd-node.core strong{font-size:13px}}

`;
const COMMAND_PANEL = `
<div class="command-wrap"><details class="command" aria-label="AI 交易指揮中心"><summary class="command-summary"><strong>AI 交易指揮中心</strong><span class="cmd-state" id="cmdState">尚未取得快照</span></summary>
<div class="cmd-map" id="cmdMap"></div>
<details class="cmd-decision"><summary>決策快照詳情</summary><p id="cmdDecision"></p></details>
<p class="cmd-note">依引擎快照顯示各功能，並非正在工作的 AI 代理。僅供紙上模擬，不連真實交易帳戶。</p>
</details></div>`;
const COMMAND_SCRIPT = `
function snapshotStatus(ts,limit){var n=typeof ts==="number"?ts:Date.parse(ts);var age=Date.now()-n;return Number.isFinite(n)&&Number.isFinite(age)&&age>=0?{stamp:new Intl.DateTimeFormat("sv-SE",{timeZone:"Asia/Taipei",year:"numeric",month:"2-digit",day:"2-digit",hour:"2-digit",minute:"2-digit",second:"2-digit",hourCycle:"h23"}).format(new Date(n))+" 台北時間",fresh:age<=limit,age:Math.floor(age/60000)+" 分鐘前"}:{stamp:"時間未取得",fresh:false,age:"未取得"};}
function commandCenter(mode,s,picked,readFailed){
  var stock=mode==="stock",host=$("cmdMap"),status=$("cmdState");
  var age=stock?(s?Date.now()-Date.parse(s.received_at):NaN):(s&&Number.isFinite(s.updated_at)?Date.now()-s.updated_at:NaN);
  var fresh=Number.isFinite(age)&&age>=0&&age<=(stock?300000:10*60000);
  var unavailable="未取得", has=function(x){return typeof x==="string"&&x.trim().length>0},
      num=function(x){return Number.isFinite(x)}, arr=function(x){return Array.isArray(x)?x:[]};
  var info=snapshotStatus(s?(stock?s.received_at:s.updated_at):null,stock?300000:600000);
  status.textContent=!s?(readFailed?"讀取失敗 · 未取得快照":"尚未取得快照"):(readFailed?"讀取失敗 · 保留上次快照":(stock&&s.settled?"快照已結算 · ":"")+(info.fresh?"近期快照":"最後快照 · 資料未更新"))+" · "+info.stamp+" · "+info.age;
  var rows=s?(stock?s.scan_board:s.quotes):null;
  var quotes=stock?arr(rows).filter(function(r){return r&&has(r.symbol)&&num(r.price)}).length:
    Object.values(rows||{}).filter(function(q){return q&&num(q.last)}).length;
  var scan=quotes?"已收到 "+quotes+" 檔報價":unavailable;
  var risk=unavailable, decision=unavailable, fills=unavailable, pos=unavailable, account=unavailable,fillDetail="無可驗證的成交原因。";
  if(s&&stock){
    var ga=s.groupA,gb=s.groupB,d=s.decisions||{};
    if(picked&&typeof picked.gate_ok==="boolean")risk=(picked.symbol||"選定標的")+" · 成本閘門"+(picked.gate_ok?"通過":"未通過");
    if(has(d.A)||has(d.B)||has(ga&&ga.last_decision)||has(gb&&gb.last_decision))
      decision=(d.A||ga&&ga.last_decision||unavailable);
    function groupRows(g){return g&&(Array.isArray(g.orders)?g.orders:Array.isArray(g.trades)?g.trades:null)}
    var a=groupRows(ga),b=groupRows(gb);
    if(a||b){
      var good=function(t){return t&&num(t.fill_price)&&has(t.time)};
      var listA=arr(a).filter(good),listB=arr(b).filter(good);
      fills=(a?listA.length+" 筆":unavailable);
      var latestStock=listA.filter(function(t){return stockStamp(t.time)}).sort(function(x,y){
        return stockStamp(y.time).full.localeCompare(stockStamp(x.time).full);
      })[0];
      if(latestStock)fillDetail=(latestStock.symbol||unavailable)+" · "+(has(latestStock.reason)?latestStock.reason:"未記錄成交原因");
    }
    var holding=[ga,gb].filter(function(g){return g&&g.position_symbol&&g.position_shares>0});
    if(holding.length)pos=holding.map(function(g){return g.position_symbol+" · "+g.position_shares+" 股"}).join("／");
    else if(ga&&ga.position_shares===0)pos="無持倉";
    if(ga&&num(ga.equity))account="權益 NT$"+fmt(ga.equity,0)+(s.account_summary&&num(s.account_summary.return_pct)?" · 報酬率 "+s.account_summary.return_pct+"%":"");
  }else if(s){
    if(s.errors&&Object.keys(s.errors).length)risk=Object.keys(s.errors).length+" 項資料異常";
    else if(num(s.daily_entries))risk="今日已有 "+s.daily_entries+" 筆進場紀錄";
    if(has(s.status))decision=s.status;
    if(Array.isArray(s.trades)){
      var validTrades=s.trades.filter(function(t){return t&&num(t.price)&&num(t.time)&&(t.kind==="open"||t.kind==="close")});
      fills=validTrades.length+" 筆成交紀錄";
      var latestCrypto=validTrades.sort(function(a,b){return b.time-a.time})[0];
      if(latestCrypto)fillDetail=(latestCrypto.symbol||unavailable)+" · "+(has(latestCrypto.reason)?latestCrypto.reason:"未記錄成交原因");
    }
    if(s.position&&has(s.position.symbol)&&(s.position.side===1||s.position.side===-1))
      pos=s.position.symbol.replace("-USDT-SWAP","")+" · "+(s.position.side===1?"多單":"空單");
    else if(s.position===null)pos="無持倉";
    if(num(s.equity_usdt))account="權益 "+fmt(s.equity_usdt,2)+" USDT"+(num(s.return_pct)?" · 報酬率 "+s.return_pct.toFixed(2)+"%":"");
  }
  var data=[["報價掃描",scan,"#80b9ff"],["風險檢查",risk,"#e8bf74"],["模擬帳本",account,"#7be0cb"],
    ["決策快照",decision,"#bfadff","core"],["成交回報",fills,"#75d8f2",null,fillDetail],["持倉追蹤",pos,"#f3a7ae"],["實單執行","未接入","#aabacf"]];
  $("cmdDecision").textContent=decision;
  var signature=JSON.stringify(data);
  if(host.commandSignature===signature)return;
  host.commandSignature=signature;var openFill=host.querySelector("details")?.open;host.replaceChildren();
  data.forEach(function(row){
    var node=document.createElement(row[4]?"details":"div"),label=document.createElement(row[4]?"summary":"strong"),value=document.createElement("span");
    node.className="cmd-node"+(row[3]?" "+row[3]:"");node.style.color=row[2];node.style.borderLeftColor=row[2];
    label.textContent=row[0];value.textContent=row[1];node.append(label);if(row[4])label.append(value);else node.append(value);
    if(row[4]){node.open=!!openFill;var detail=document.createElement("p");detail.className="cmd-note";detail.textContent="最近成交："+row[4];node.append(detail);}
    host.append(node);
  });
}
`;

const PAGE = `<!DOCTYPE html>
<html lang="zh-Hant"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>台股當沖模擬終端 · 研究模擬</title>
<style>
:root{--bg:#0b0e13;--panel:#12161e;--panel2:#171c26;--line:#232a36;--ink:#d7dee8;--muted:#7d8aa0;--up:#f6465d;--down:#2ebd85;--amber:#f0b90b;--blue:#4da3ff}
*{box-sizing:border-box}html,body{margin:0;background:var(--bg);color:var(--ink);font-family:-apple-system,"PingFang TC","Microsoft JhengHei",sans-serif;font-variant-numeric:tabular-nums}
.topbar{display:flex;flex-wrap:wrap;align-items:center;gap:8px;padding:10px 12px;border-bottom:3px solid var(--blue);background:var(--panel)}
.topbar h1{font-size:22px;margin:0;color:var(--blue);letter-spacing:.5px}
.accttag{display:inline-block;background:var(--blue);color:#fff;border-radius:999px;padding:4px 12px;font-size:13px;font-weight:800}
.tabs{display:flex;gap:8px;width:100%}
.tabs a{flex:1;display:flex;align-items:center;justify-content:center;min-height:48px;border-radius:10px;border:2px solid var(--line);color:var(--muted);text-decoration:none;font-size:16px;font-weight:800;padding:10px}
.tabs a.on{background:var(--blue);border-color:var(--blue);color:#fff}
.tabs a:not(.on):active{background:var(--panel2)}.badge{display:inline-block;border-radius:999px;padding:3px 10px;font-size:12px;font-weight:700}
.live{background:#123324;color:#3ddc97}.stale{background:#33290f;color:var(--amber)}.off{background:#33151b;color:var(--up)}
.small{font-size:12px;color:var(--muted);line-height:1.7}
.quote{display:flex;flex-wrap:wrap;gap:14px;align-items:baseline;padding:10px 12px;background:var(--panel);border-bottom:1px solid var(--line)}
.qsym{font-size:20px;font-weight:800}.qprice{font-size:26px;font-weight:800}
.qitem{font-size:12px;color:var(--muted)}.qitem b{display:block;font-size:14px;color:var(--ink);font-weight:700}
.up{color:var(--up)}.down{color:var(--down)}.flat{color:var(--muted)}
.flash-up{animation:fu .8s}.flash-down{animation:fd .8s}
@keyframes fu{0%{background:rgba(246,70,93,.35)}100%{background:transparent}}
@keyframes fd{0%{background:rgba(46,189,133,.35)}100%{background:transparent}}
.layout{display:grid;grid-template-columns:300px 1fr 320px;gap:10px;padding:10px;max-width:1440px;margin:0 auto}
.col{display:flex;flex-direction:column;gap:10px;min-width:0}
.panel{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:10px}
.panel h2{font-size:13px;margin:0 0 8px;color:var(--amber);letter-spacing:.5px}
table{width:100%;border-collapse:collapse;font-size:12px}
th,td{padding:5px 4px;border-bottom:1px solid var(--line);text-align:right;white-space:nowrap}
th:first-child,td:first-child{text-align:left}th{color:var(--muted);font-weight:600;font-size:11px}
tr.sel td{background:#1c2534}tr.click{cursor:pointer}
.scroll{overflow-x:auto}
.position-scroll{max-width:100%}.position-scroll:focus-visible{outline:2px solid var(--blue);outline-offset:2px}
.book td{border-bottom:1px solid #1a2029}
.vbar{display:inline-block;height:9px;vertical-align:middle;border-radius:2px}
.midrow td{background:var(--panel2);font-weight:700}
canvas{width:100%;display:block}
.btnrow{display:flex;gap:8px}
.tgl{flex:1;padding:10px;border-radius:8px;border:1px solid var(--line);background:var(--panel2);color:var(--ink);font-size:15px;font-weight:800;cursor:pointer}
.tgl.buy.on{background:var(--up);border-color:var(--up);color:#fff}
.tgl.sell.on{background:var(--down);border-color:var(--down);color:#fff}
.tgl.mini{padding:6px;font-size:12px;font-weight:700}
.tgl.mini.on{background:#2a3648;border-color:var(--blue);color:#fff}
.frow{display:flex;align-items:center;gap:8px;margin:8px 0;font-size:13px}
.frow label{width:64px;color:var(--muted);font-size:12px}
.frow input[type=number]{flex:1;background:var(--panel2);border:1px solid var(--line);border-radius:8px;color:var(--ink);padding:9px;font-size:15px;min-width:0}
.orderbtn{width:100%;padding:13px;border:0;border-radius:9px;font-size:16px;font-weight:800;cursor:pointer;background:var(--up);color:#fff}
.orderbtn.sell{background:var(--down)}
.decision{background:var(--panel2);border:1px solid var(--line);border-radius:8px;padding:8px;font-size:12px;line-height:1.8;margin-top:8px}
.bar-row{display:flex;align-items:center;gap:8px;font-size:12px;margin:4px 0}
.bar-row .name{width:48px;color:var(--muted)}.bar{flex:1;height:7px;background:#1c2534;border-radius:99px;overflow:hidden}
.bar i{display:block;height:100%;background:var(--blue)}.bar-row .num{width:30px;text-align:right}
.cond{font-size:12px;line-height:1.9}.ok{color:#3ddc97;font-weight:700}.no{color:#5b6a80}
.ledger-first{max-width:1420px;margin:10px auto;width:calc(100% - 20px)}.funds{display:grid;grid-template-columns:1fr;gap:10px}.funds .fcard{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:8px}.funds .fcard h3,.funds .fcard canvas,.funds .fcard>.small{grid-column:1/-1}.funds .frow2{flex-direction:column;gap:4px;border:1px solid var(--line);padding:10px}.funds .frow2:nth-child(7){order:-1}.funds .fcard h3{order:-2}.funds .frow2 b{font-size:16px}.funds .fcard canvas{height:44px}@media(max-width:640px){.funds .fcard{grid-template-columns:repeat(2,minmax(0,1fr))}.funds .frow2:nth-child(7){grid-column:1/-1}.layout .col-c{grid-column:auto}.layout{padding:8px}.tgl.mini,.fill-jump{min-height:44px}.quote{gap:8px}}
.fcard{background:var(--panel2);border:1px solid var(--line);border-radius:9px;padding:10px}
.fcard h3{margin:0 0 6px;font-size:13px}
.frow2{display:flex;justify-content:space-between;font-size:12px;padding:3px 0;border-bottom:1px dashed #1f2733}
.equitybig{font-size:22px;font-weight:800}
.newest td{background:#2a2113}
.ocard{border:1px solid var(--line);border-left:5px solid var(--blue);border-radius:10px;padding:10px;margin-bottom:8px;background:var(--panel2)}
.ocard.newest{border-color:var(--amber);border-left-color:var(--amber);background:#2a2113}
.ocard .ohead{display:flex;flex-wrap:wrap;gap:8px;align-items:baseline}
.ocard .osym{font-size:18px;font-weight:800}
.ocard .oside{font-size:15px;font-weight:800}
.ocard .otime{font-size:12px;color:var(--muted)}
.ocard .ogrid{display:grid;grid-template-columns:1fr 1fr;gap:4px 12px;margin-top:6px;font-size:13px}
.ocard .ogrid span{color:var(--muted);font-size:12px}
.ocard .ogrid b{font-size:15px}
.fill-jump{margin-top:8px;border:1px solid #777250;border-radius:6px;background:transparent;color:#ffe38c;padding:6px 9px;cursor:pointer;font:inherit;font-size:13px}.fill-jump:hover,.fill-jump:focus-visible{border-color:#ffe38c;background:#ffe38c1a}#stockFillNote,#cryptoFillNote{margin:8px 0 0;color:#ffe38c;overflow-wrap:anywhere}#stockFillNote:empty,#cryptoFillNote:empty{display:none}
.ocard .oreason{margin-top:6px;font-size:12px;color:var(--muted);line-height:1.6}
.emptybox{border:1px dashed var(--line);border-radius:10px;padding:16px;text-align:center;font-size:15px;font-weight:700;line-height:1.8}
.emptybox .small{font-weight:400}
.tag{display:inline-block;background:var(--amber);color:#111;border-radius:4px;padding:1px 6px;font-size:11px;font-weight:800}
.log{font-size:12px;line-height:1.9;word-break:break-all}
.warn{background:#241c0d;border:1px solid #4a3a14;border-radius:10px;padding:12px;font-size:12px;line-height:1.8;color:#e8d9b0}
details{font-size:12px;line-height:1.8;color:var(--muted)}
summary{cursor:pointer;color:var(--ink);font-size:13px;font-weight:700}
#toast{display:none;background:#2a3648;border:1px solid var(--blue);border-radius:8px;padding:8px;font-size:12px;margin-top:8px;line-height:1.6}
.bottom{max-width:1440px;margin:0 auto;padding:0 10px 30px;display:flex;flex-direction:column;gap:10px}
@media(max-width:1000px){.layout{grid-template-columns:1fr 1fr}.col-c{grid-column:1/-1;order:-1}}
@media(max-width:640px){.layout{grid-template-columns:1fr}.funds{grid-template-columns:1fr}.qprice{font-size:22px}}
${COMMAND_STYLE}
</style></head><body>
<div class="topbar"><nav class="tabs"><a class="on" href="/" aria-current="page">📈 台股頁</a><a href="/crypto">🪙 合約頁</a></nav><h1>台股當沖模擬</h1><span class="accttag">台股帳戶 · NT$1,000,000 帳本</span><span id="badge" class="badge off">載入中</span><span class="small" id="updated"></span><span class="small">真行情假下單 · 不連券商 · 一個月測試 2026/12/28 09:00–2027/01/28 09:00 · 整張當沖（禁止零股）· 本頁數字只屬於台股帳戶，合約帳戶在合約頁</span></div>
<div class="quote" id="quotestrip"></div>
<div class="panel ledger-first"><h2>台股帳戶資金水位 · 本金還剩多少</h2><div class="funds" id="funds"><div class="emptybox">等待帳戶快照</div></div></div>
<div class="layout">
  <div class="col">
    <div class="panel"><h2>自選股報價（點選切換主標的）</h2><div class="scroll"><table><thead><tr><th>代號</th><th>名稱</th><th>成交</th><th>漲跌幅</th><th>買進</th><th>賣出</th><th>總量(張)</th><th>評分</th><th>淨邊際</th></tr></thead><tbody id="watch"></tbody></table></div><div class="small">依淨邊際排名：預期波動空間減損益兩平漲幅；未達兩平 1.2 倍不進場（成本閘門）。一張金額超過 NT$400,000 的標的不進場。</div></div>
    <div class="panel"><h2>五檔報價</h2><table class="book"><thead><tr><th>檔位</th><th>價格</th><th>量(張)</th><th style="width:38%"></th></tr></thead><tbody id="book"></tbody></table><div class="small" id="inout"></div></div>
    <div class="panel"><h2>訊號區（主標的）</h2><div id="factors"></div><div class="cond" id="conds" style="margin-top:6px"></div><div class="small" id="edgeinfo" style="margin-top:6px"></div></div>
  </div>
  <div class="col col-c">
    <div class="panel"><h2 id="ktitle" tabindex="-1">K 線圖</h2>
      <div class="btnrow" style="margin-bottom:8px"><button class="tgl mini on" id="kDay">日 K</button><button class="tgl mini" id="kMin">今日分 K（5 分鐘）</button></div>
      <canvas id="chart" height="300"></canvas><div class="small" id="chartnote"></div><p class="small" id="stockFillNote" role="status"></p></div>
    <details class="panel"><summary style="font-size:16px;color:var(--blue)">Muse 決策摘要（快照）</summary><div id="analysis" style="font-size:14px;line-height:1.9">載入中…</div></details>
    <div class="panel"><h2>台股帳戶目前持倉 / 損益</h2><div id="positions"></div></div>
    <div class="panel" style="border:2px solid var(--blue)"><h2 style="font-size:16px;color:var(--blue)">🧾 台股帳戶下單紀錄（下了什麼單）</h2><div id="orders"></div></div>
  </div>
  <div class="col">
    <div class="panel"><h2>下單面板（模擬）</h2>
      <div class="btnrow"><button class="tgl buy on" id="btnBuy">買進</button><button class="tgl sell" id="btnSell">賣出</button></div>
      <div class="frow"><label>標的</label><b id="ordSym">—</b><span class="small" id="ordDir"></span></div>
      <div class="frow"><label>價格別</label><button class="tgl mini on" id="btnLimit">限價</button><button class="tgl mini" id="btnMarket">市價</button></div>
      <div class="frow"><label>委託價</label><input type="number" id="ordPrice" step="0.01"></div>
      <div class="frow"><label>股數（整張）</label><input type="number" id="ordShares" step="1000" min="1000"></div>
      <div class="frow"><label>當沖註記</label><span><input type="checkbox" checked disabled> 當沖（模擬）</span><span class="small" id="ordKind"></span></div>
      <div class="frow2"><span>預估手續費</span><b id="estFee">—</b></div>
      <div class="frow2"><span>預估證交稅</span><b id="estTax">—</b></div>
      <div class="frow2"><span>損益兩平價（估）</span><b id="estBE">—</b></div>
      <button class="orderbtn" id="btnOrder">模擬下單（展示 · 不連券商）</button>
      <div id="toast"></div>
      <div class="decision" id="decision"></div>
    </div>
  </div>
</div>
<div class="bottom">
  ${COMMAND_PANEL}
  <div class="panel"><h2>台股帳戶每日結算（一個月測試）</h2><div class="scroll"><table><thead><tr><th>日期</th><th>當日損益</th><th>累計報酬率</th><th>交易筆數</th><th>勝率</th><th>成本</th><th>狀態</th></tr></thead><tbody id="week"></tbody></table></div><div class="small" id="weekly"></div></div>
  <div class="panel"><h2>操作日誌（最近）</h2><div class="log" id="log">—</div></div>
  <div class="panel"><details><summary>參數、成本與策略說明</summary>
  本金 NT$1,000,000，單一帳戶；測試期間 2026/12/28 09:00 至 2027/01/28 09:00（台北時間）一個月，舊 NT$1,000 成績作廢不計。掃描 22 檔流動性佳、可當沖的大型股與 ETF；整張 1,000 股為單位、禁止零股（零股不可當沖）；一張金額超過 NT$400,000 不進場，單筆名目上限約本金 40%（整張數計算）、同時最多 1 個部位、每日最多 3 次。手續費 0.1425%×6 折（元大電子單牌告假設，買賣各收、單筆最低 NT$20）；證交稅個股當沖 0.15%、ETF 0.1% 賣出收。來回成本約 0.27%~0.32%，損益兩平約 0.32%；預期波動未達兩平 1.2 倍不進場。停損 -0.6%、停利 +1.2%、每日停機虧 NT$15,000／賺 NT$20,000；13:00 後不開新倉、13:20 強制平倉。<br>
  多因子評分：EMA、盤中 VWAP、RSI、MACD、量比、OBI 加權。進場訊號：超跌/超漲四條件成立，或評分 ≥65 且站上 VWAP 做多、≤35 且跌破 VWAP 做空；依淨邊際排名取最高且通過成本閘門者。下單面板為模擬展示：實際模擬下單由 Muse 引擎依策略執行，面板按鈕不送單、不連券商。
  </details></div>
  <div class="warn"><b>警語：</b>本頁為研究模擬紀錄，不構成投資建議；當沖風險高，可能損失全部本金，請自行評估承擔。模擬假設：行情為證交所 MIS（約 5 秒延遲）；做空為現股當沖先賣後買模擬，真實操作需現股當沖資格（開戶滿 3 個月、近一年成交達 10 筆等），模擬假設資格具備；整張 1,000 股為單位、禁止零股；手續費 6 折為牌告假設、實際費率依帳戶而定；VWAP 自引擎啟動/版本切換時間起算、非全日；成交以當下最佳買/賣價模擬；查不到的資料標示未取得、不捏造。模擬結果不代表真實交易績效。</div>
  <div class="small" id="foot">資料來源：證交所 MIS 即時行情與 STOCK_DAY 日K。頁面每 5 秒局部更新（不整頁重載）；數字全部來自模擬引擎快照，引擎每分鐘推送一次。</div>
</div>
<script>
${COMMAND_SCRIPT}
var SEL=null, prevP={}, ordSide="buy", ordType="limit", ordTouched=false, lastOrdersKey="", KMODE="day";
function $(id){return document.getElementById(id)}
function fmt(n,d){if(n===null||n===undefined||isNaN(n))return "—";return Number(n).toFixed(d===undefined?2:d)}
function esc(s){return String(s===null||s===undefined?"":s).replace(/&/g,"&amp;").replace(/</g,"&lt;")}
function cls(n){return n>0?"up":(n<0?"down":"flat")}
function sgn(n,d){if(n===null||n===undefined||isNaN(n))return "—";return (n>0?"+":"")+fmt(n,d)}
function feeOf(amt){return Math.max(20,Math.round(amt*0.001425*0.6))}
function rowOf(s,sym){var b=s.scan_board||[];for(var i=0;i<b.length;i++)if(b[i].symbol===sym)return b[i];return b[0]||{}}
function flash(el,sym,val){if(el&&prevP[sym]!==undefined&&val!==null&&val!==undefined&&val!==prevP[sym]){el.classList.remove("flash-up","flash-down");void el.offsetWidth;el.classList.add(val>prevP[sym]?"flash-up":"flash-down")}}
function drawChart(r){
  var cv=$("chart"),ctx=cv.getContext("2d");var W=cv.clientWidth||600,H=240;var dpr=window.devicePixelRatio||1;
  cv.width=W*dpr;cv.height=H*dpr;ctx.scale(dpr,dpr);ctx.clearRect(0,0,W,H);
  var ser=(r.series||[]).filter(function(p){return p.price!==null&&p.price!==undefined});
  $("chartnote").textContent=ser.length<2?("分時資料累積中（目前 "+ser.length+" 個分鐘點，引擎每分鐘新增一點；VWAP 自引擎啟動/版本切換起算）"):("分時 "+ser[0].t+"–"+ser[ser.length-1].t+" · 白線價格 · 黃線均價(VWAP) · 灰虛線昨收 · 下方量柱（張，缺量資料的分鐘不畫）");
  if(ser.length<2)return;
  var vals=ser.map(function(p){return p.price});if(r.prev_close)vals.push(r.prev_close);
  var mn=Math.min.apply(null,vals),mx=Math.max.apply(null,vals);if(mx===mn){mx+=0.01;mn-=0.01}
  var pad=(mx-mn)*0.12;mx+=pad;mn-=pad;
  var ph=H*0.74,vh=H*0.18,vy=H*0.80;
  function X(i){return 8+(W-56)*i/(ser.length-1)}function Y(v){return 8+(ph-16)*(1-(v-mn)/(mx-mn))}
  ctx.strokeStyle="#232a36";ctx.beginPath();ctx.moveTo(8,8);ctx.lineTo(8,ph);ctx.lineTo(W-48,ph);ctx.stroke();
  ctx.fillStyle="#7d8aa0";ctx.font="10px sans-serif";ctx.fillText(fmt(mx,2),W-44,14);ctx.fillText(fmt(mn,2),W-44,ph);
  if(r.prev_close){ctx.strokeStyle="#5b6a80";ctx.setLineDash([4,4]);ctx.beginPath();ctx.moveTo(8,Y(r.prev_close));ctx.lineTo(W-48,Y(r.prev_close));ctx.stroke();ctx.setLineDash([])}
  ctx.strokeStyle="#f0b90b";ctx.lineWidth=1.2;ctx.beginPath();var started=false;
  ser.forEach(function(p,i){if(p.vwap===null||p.vwap===undefined)return;if(!started){ctx.moveTo(X(i),Y(p.vwap));started=true}else ctx.lineTo(X(i),Y(p.vwap))});ctx.stroke();
  ctx.strokeStyle="#e8eef7";ctx.lineWidth=1.6;ctx.beginPath();ser.forEach(function(p,i){i?ctx.lineTo(X(i),Y(p.price)):ctx.moveTo(X(i),Y(p.price))});ctx.stroke();
  var vmax=0;ser.forEach(function(p){if(p.vol_lots&&p.vol_lots>vmax)vmax=p.vol_lots});
  if(vmax>0){ctx.fillStyle="#3a4a63";var bw=Math.max(1,(W-56)/ser.length*0.7);ser.forEach(function(p,i){if(!p.vol_lots)return;var h=vh*p.vol_lots/vmax;ctx.fillRect(X(i)-bw/2,vy+vh-h,bw,h)})}
  ctx.fillStyle="#7d8aa0";ctx.fillText(ser[0].t,8,H-2);var lt=ser[ser.length-1].t;ctx.fillText(lt,W-48-ctx.measureText(lt).width,H-2);
}
var stockSelection=null;
var stockClock=new Intl.DateTimeFormat("sv-SE",{timeZone:"Asia/Taipei",year:"numeric",month:"2-digit",day:"2-digit",hour:"2-digit",minute:"2-digit",second:"2-digit",hourCycle:"h23"});
function stockDate(s){
  var v=String(s||"").replace(/-/g,"");
  if(!/^[0-9]{8}$/.test(v))return "";
  var iso=v.slice(0,4)+"-"+v.slice(4,6)+"-"+v.slice(6,8), t=Date.parse(iso+"T00:00:00Z");
  return Number.isFinite(t)&&new Date(t).toISOString().slice(0,10)===iso?v:"";
}
function stockStamp(s){
  var m=/^([0-9]{4}-[0-9]{2}-[0-9]{2})[T ]([0-9]{2}:[0-9]{2})(:[0-9]{2})?([.][0-9]+)?(Z|[+-][0-9]{2}:?[0-9]{2})?$/.exec(String(s||""));
  if(!m||!stockDate(m[1])||!stockMinute(m[2],true)||m[3]&&+m[3].slice(1)>59)return null;
  var ms=Date.parse(m[1]+"T"+m[2]+(m[3]||":00")+(m[4]||"")+(m[5]||"+08:00"));
  if(!Number.isFinite(ms))return null;
  var full=stockClock.format(ms);
  return {day:full.slice(0,10).replace(/-/g,""), minute:full.slice(11,16), full:full};
}
function stockMinute(s,keepMinute){
  var m=/^([0-9]{2}):([0-9]{2})$/.exec(String(s||""));
  if(!m||+m[1]>23||+m[2]>59)return "";
  return keepMinute?s:m[1]+":"+String(Math.floor(+m[2]/5)*5).padStart(2,"0");
}
function stockTradeKey(t){return JSON.stringify([t.symbol,t.time,t.side,t.fill_price,t.shares,t.reason||null]);}
function stockCandleIndex(candles,t,mode){
  var ts=stockStamp(t.time);if(!ts)return -1;
  var bucket=stockMinute(ts.minute);
  return candles.findIndex(function(c){return c.day===ts.day&&(mode==="day"||c.t===bucket)});
}
function describeStockSelection(row,candles){
  var t=stockSelection;if(!t)return "";
  var i=t.symbol===row.symbol?stockCandleIndex(candles,t,KMODE):-1, ts=stockStamp(t.time);
  var head=t.symbol+" · "+(ts?ts.full+" 台北時間":"成交時間未取得")+" · "+(t.reason||t.status||"未記錄成交原因");
  return head+" ｜ "+(i>=0?("對應 "+candles[i].t+" K 線"):(t.symbol!==row.symbol?"此標的未出現在目前快照，K 線未標記":"目前圖表沒有對應 K 線，成交未標記"));
}
function readStockFill(t,d){
  stockSelection=t;SEL=t.symbol;ordTouched=false;
  var s=d.snapshot, row=(s.scan_board||[]).find(function(r){return r.symbol===t.symbol});
  var stamp=stockStamp(t.time);
  KMODE=row&&stamp&&stamp.day===stockDate(s.date)&&(row.series||[]).some(function(p){
    return p.price!==null&&p.price!==undefined&&stockMinute(p.t)===stockMinute(stamp.minute);
  })?"min":"day";
  $("kDay").className="tgl mini"+(KMODE==="day"?" on":"");
  $("kMin").className="tgl mini"+(KMODE==="min"?" on":"");
  render(d);var title=$("ktitle");title.focus({preventScroll:true});title.scrollIntoView({block:"start"});
}
function stockCandles(r,day,mode){
  if(mode==="day"){
    var candles=(r.daily||[]).filter(function(c){return c.close&&stockDate(c.date)}).map(function(c){
      var d=stockDate(c.date);return {day:d,t:d.slice(4,6)+"/"+d.slice(6,8),o:c.open,h:c.high,l:c.low,c:c.close,v:(c.vol_shares||0)/1000};
    });
    if(r.price&&day&&!candles.some(function(c){return c.day===day})){
      var label=day.slice(4,6)+"/"+day.slice(6,8);
      candles.push({day:day,t:label+"*",o:r.open||r.price,h:r.high||r.price,l:r.low||r.price,c:r.price,v:r.cum_vol_lots||0});
    }
    return candles.sort(function(a,b){return a.day.localeCompare(b.day)});
  }
  if(!day)return [];
  var buckets={};
  (r.series||[]).forEach(function(p){
    var key=stockMinute(p.t);if(!key||p.price===null||p.price===undefined)return;
    var b=buckets[key];if(!b)b=buckets[key]={day:day,t:key,o:p.price,h:p.price,l:p.price,c:p.price,v:0};
    b.h=Math.max(b.h,p.price);b.l=Math.min(b.l,p.price);b.c=p.price;b.v+=p.vol_lots||0;
  });
  return Object.keys(buckets).sort().map(function(k){return buckets[k]});
}
function drawK(r,orders,snapshotDay){
  var cv=$("chart"),ctx=cv.getContext("2d");var W=cv.clientWidth||600,H=300;var dpr=window.devicePixelRatio||1;
  cv.width=W*dpr;cv.height=H*dpr;ctx.scale(dpr,dpr);ctx.clearRect(0,0,W,H);
  var candles=stockCandles(r,stockDate(snapshotDay),KMODE);
  var label=KMODE==="day"?"日 K（近 "+candles.length+" 個交易日，* 為快照當日盤中）":"快照當日 5 分鐘 K（引擎取樣，非交易所逐筆 K）";
  var fills=(orders||[]).filter(function(t){return t.symbol===r.symbol});
  var unmatched=fills.filter(function(t){return stockCandleIndex(candles,t,KMODE)<0}).length;
  $("ktitle").textContent="K 線圖 · "+(r.symbol||"")+" "+(r.name||"")+"（漲紅跌綠）";
  $("chartnote").textContent=(candles.length?label+" · ▲買進 ▼賣出（模擬成交）":"K 線資料未取得")
    +(unmatched?" · "+unmatched+" 筆沒有對應 K 線，未標記":"");
  $("stockFillNote").textContent=describeStockSelection(r,candles);
  if(!candles.length)return;
  var mn=Math.min.apply(null,candles.map(function(c){return c.l})),mx=Math.max.apply(null,candles.map(function(c){return c.h}));
  if(mx===mn){mx+=0.01;mn-=0.01}var pad=(mx-mn)*0.1;mx+=pad;mn-=pad;
  var ph=H*0.76,vh=H*0.16,vy=H*0.82,plotW=W-56;
  function X(i){return 8+plotW*(i+0.5)/candles.length}function Y(v){return 8+(ph-16)*(1-(v-mn)/(mx-mn))}
  ctx.strokeStyle="#232a36";ctx.beginPath();ctx.moveTo(8,8);ctx.lineTo(8,ph);ctx.lineTo(W-48,ph);ctx.stroke();
  ctx.fillStyle="#7d8aa0";ctx.font="11px sans-serif";ctx.fillText(fmt(mx,2),W-44,16);ctx.fillText(fmt(mn,2),W-44,ph);
  var bw=Math.max(2,plotW/candles.length*0.65),vmax=Math.max.apply(null,candles.map(function(c){return c.v||0}).concat([1]));
  candles.forEach(function(c,i){var up=c.c>=c.o,col=up?"#f6465d":"#2ebd85";ctx.strokeStyle=col;ctx.fillStyle=col;
    ctx.beginPath();ctx.moveTo(X(i),Y(c.h));ctx.lineTo(X(i),Y(c.l));ctx.stroke();
    var y1=Y(Math.max(c.o,c.c)),y2=Y(Math.min(c.o,c.c));ctx.fillRect(X(i)-bw/2,y1,bw,Math.max(1,y2-y1));
    if(c.v){var h=vh*c.v/vmax;ctx.globalAlpha=0.55;ctx.fillRect(X(i)-bw/2,vy+vh-h,bw,h);ctx.globalAlpha=1}});
  fills.forEach(function(t){
    var idx=stockCandleIndex(candles,t,KMODE);if(idx<0)return;
    if(stockSelection&&stockTradeKey(stockSelection)===stockTradeKey(t)){
      ctx.fillStyle="#f0b90b33";ctx.fillRect(X(idx)-bw/2-3,8,bw+6,ph-8);
    }
    var buy=t.side==="buy";ctx.fillStyle=buy?"#f6465d":"#2ebd85";ctx.font="bold 14px sans-serif";
    ctx.fillText(buy?"▲":"▼",X(idx)-7,buy?Y(candles[idx].l)+16:Y(candles[idx].h)-6);});
  ctx.fillStyle="#7d8aa0";ctx.font="11px sans-serif";ctx.fillText(candles[0].t,8,H-2);
  var lt=candles[candles.length-1].t;ctx.fillText(lt,W-48-ctx.measureText(lt).width,H-2);
}
function spark(cv,curve,capital){
  if(!cv)return;var ctx=cv.getContext("2d");var W=cv.clientWidth||200,H=44;var dpr=window.devicePixelRatio||1;
  cv.width=W*dpr;cv.height=H*dpr;ctx.scale(dpr,dpr);ctx.clearRect(0,0,W,H);
  if(!curve||curve.length<2){ctx.fillStyle="#7d8aa0";ctx.font="10px sans-serif";ctx.fillText("權益走勢累積中",4,16);return}
  var vs=curve.map(function(e){return e.equity});var mn=Math.min.apply(null,vs.concat([capital])),mx=Math.max.apply(null,vs.concat([capital]));if(mx===mn){mx+=1;mn-=1}
  function X(i){return 2+(W-4)*i/(vs.length-1)}function Y(v){return 3+(H-6)*(1-(v-mn)/(mx-mn))}
  ctx.strokeStyle="#5b6a80";ctx.setLineDash([3,3]);ctx.beginPath();ctx.moveTo(2,Y(capital));ctx.lineTo(W-2,Y(capital));ctx.stroke();ctx.setLineDash([]);
  var last=vs[vs.length-1];ctx.strokeStyle=last>=capital?"#f6465d":"#2ebd85";ctx.lineWidth=1.5;ctx.beginPath();
  vs.forEach(function(v,i){i?ctx.lineTo(X(i),Y(v)):ctx.moveTo(X(i),Y(v))});ctx.stroke();
}
function fundCard(title,g,capital){
  if(!g)return "<div class='fcard'><h3>"+title+"</h3>—</div>";
  var eq=Number.isFinite(g.equity)?g.equity:null;
  var h="<div class='fcard'><h3>"+title+"</h3>";
  h+="<div class='frow2'><span>初始本金</span><b>NT$"+fmt(capital,0)+"</b></div>";
  h+="<div class='frow2'><span>可用現金</span><b>NT$"+fmt(g.cash_available,0)+"</b></div>";
  h+="<div class='frow2'><span>持倉市值</span><b>NT$"+fmt(g.position_value,0)+"</b></div>";
  h+="<div class='frow2'><span>已實現損益</span><b class='"+cls(g.realized_pnl)+"'>"+sgn(g.realized_pnl,0)+"</b></div>";
  h+="<div class='frow2'><span>未實現損益</span><b class='"+cls(g.unrealized)+"'>"+sgn(g.unrealized,0)+"</b></div>";
  h+="<div class='frow2'><span>總權益（本金還剩）</span><span class='equitybig "+cls(eq===null?null:eq-capital)+"'>"+(eq===null?"未取得":"NT$"+fmt(eq,0))+"</span></div>";
  h+="<div class='frow2'><span>累計報酬率</span><b class='"+cls(eq===null?null:eq-capital)+"'>"+(eq===null||!Number.isFinite(capital)||capital<=0?"未取得":sgn((eq/capital-1)*100,2)+"%")+"</b></div>";
  h+="<canvas class='eqspark' height='44'></canvas><div class='small'>灰虛線＝初始本金 NT$1,000,000</div></div>";
  return h;
}
function posHtml(title,g){
  if(!g)return "";
  var h="<div style='margin-bottom:8px'><b>"+title+"</b> <span class='small'>進場 "+(g.entries_today||0)+"/3 · "+(g.halted?("快照記錄已停機："+esc(g.halted)):"最後快照")+"</span>";
  if(g.position_shares){
    h+="<div class='scroll position-scroll' role='region' aria-label='持倉明細，可左右捲動' tabindex='0'><table><thead><tr><th>標的</th><th>方向</th><th>股數</th><th>均價(含費)</th><th>現價</th><th>未實現損益</th><th>報酬率</th><th>兩平價(估)</th></tr></thead><tbody><tr><td>"+esc(g.position_symbol)+"</td><td>"+(g.position_side==="short"?"做空（先賣後買）":"做多（先買後賣）")+"</td><td>"+g.position_shares+"</td><td>"+fmt(g.position_avg_cost,3)+"</td><td>"+fmt(g.current_price,2)+"</td><td class='"+cls(g.unrealized)+"'>"+sgn(g.unrealized,0)+"</td><td class='"+cls(g.return_pct)+"'>"+sgn(g.return_pct,2)+"%</td><td>"+fmt(g.breakeven_price,2)+"</td></tr></tbody></table></div>";
  }else h+="<div class='small'>目前空手</div>";
  h+="<div class='small'>已實現損益 <b class='"+cls(g.realized_pnl)+"'>NT$"+sgn(g.realized_pnl,0)+"</b> · 可用現金 NT$"+fmt(g.cash_available,0)+" · 總權益 NT$"+fmt(g.equity,0)+"</div></div>";
  return h;
}
function render(d){
  var s=d.snapshot,badge=$("badge");
  if(!s){commandCenter("stock",null);badge.className="badge off";badge.textContent="尚無引擎資料";$("updated").textContent="引擎尚未推送快照";return}
  var info=snapshotStatus(s.received_at,300000);
  badge.className="badge "+(info.fresh?"live":"stale");badge.textContent=s.settled?"快照所屬日已結算":info.fresh?"已收到近期快照":"快照未更新";
  $("updated").textContent="最後收到 "+info.stamp+"（"+info.age+"）· 行情取樣有延遲 · 引擎 "+esc(s.version||"")+" · 非即時運行證明";
  var board=s.scan_board||[];
  if(!SEL||!board.some(function(r){return r.symbol===SEL})){SEL=(s.groupA&&s.groupA.position_symbol)||(board[0]&&board[0].symbol)||s.symbol}
  var r=rowOf(s,SEL);
  commandCenter("stock",s,r);
  // 報價列
  var chg=r.change,cp=r.change_pct;
  $("quotestrip").innerHTML="<span class='qsym'>"+esc(r.symbol)+" "+esc(r.name||"")+"</span>"+
   "<span class='qprice "+cls(chg)+"' id='qprice'>"+fmt(r.price,2)+"</span>"+
   "<span class='"+cls(chg)+"'>"+sgn(chg,2)+" ("+sgn(cp,2)+"%)</span>"+
   "<span class='qitem'>開盤<b>"+fmt(r.open,2)+"</b></span><span class='qitem'>最高<b class='up'>"+fmt(r.high,2)+"</b></span>"+
   "<span class='qitem'>最低<b class='down'>"+fmt(r.low,2)+"</b></span><span class='qitem'>昨收<b>"+fmt(r.prev_close,2)+"</b></span>"+
   "<span class='qitem'>總量(張)<b>"+fmt(r.cum_vol_lots,0)+"</b></span><span class='qitem'>均價VWAP<b>"+fmt(r.vwap,3)+"</b></span>"+
   "<span class='qitem'>時間<b>"+esc((r.quote_time||"").slice(9))+"</b></span>";
  flash($("qprice"),r.symbol,r.price);
  // 自選股
  var wh="";
  board.forEach(function(x){
    wh+="<tr class='click"+(x.symbol===SEL?" sel":"")+"' data-sym='"+esc(x.symbol)+"'><td><b>"+esc(x.symbol)+"</b></td><td style='text-align:left'>"+esc(x.name||"")+"</td><td class='"+cls(x.change)+"' data-p='"+esc(x.symbol)+"'>"+fmt(x.price,2)+"</td><td class='"+cls(x.change_pct)+"'>"+sgn(x.change_pct,2)+"%</td><td>"+fmt(x.bid1,2)+"</td><td>"+fmt(x.ask1,2)+"</td><td>"+fmt(x.cum_vol_lots,0)+"</td><td>"+fmt(x.score,1)+"</td><td class='"+cls(x.net_edge_pct)+"'>"+sgn(x.net_edge_pct,2)+"%</td></tr>";
  });
  $("watch").innerHTML=wh||"<tr><td colspan='9'>未取得</td></tr>";
  Array.prototype.forEach.call(document.querySelectorAll("#watch tr.click"),function(tr){
    tr.onclick=function(){SEL=tr.getAttribute("data-sym");ordTouched=false;render(d)};
    var cell=tr.querySelector("[data-p]");if(cell)flash(cell,cell.getAttribute("data-p"),parseFloat(cell.textContent));
  });
  board.forEach(function(x){if(x.price!==null&&x.price!==undefined)prevP[x.symbol]=x.price});
  // 五檔
  var asks=(r.asks||[]).slice(0,5),avols=(r.ask_vols||[]),bids=(r.bids||[]).slice(0,5),bvols=(r.bid_vols||[]);
  var vmax=1;avols.concat(bvols).forEach(function(v){if(v>vmax)vmax=v});
  var bh="";
  for(var i=asks.length-1;i>=0;i--){bh+="<tr><td>賣"+(i+1)+"</td><td class='down'>"+fmt(asks[i],2)+"</td><td>"+fmt(avols[i],0)+"</td><td><span class='vbar' style='background:#2ebd85;width:"+Math.round((avols[i]||0)/vmax*100)+"%'></span></td></tr>"}
  bh+="<tr class='midrow'><td>成交</td><td class='"+cls(chg)+"'>"+fmt(r.price,2)+"</td><td colspan='2'>"+sgn(cp,2)+"%</td></tr>";
  for(var j=0;j<bids.length;j++){bh+="<tr><td>買"+(j+1)+"</td><td class='up'>"+fmt(bids[j],2)+"</td><td>"+fmt(bvols[j],0)+"</td><td><span class='vbar' style='background:#f6465d;width:"+Math.round((bvols[j]||0)/vmax*100)+"%'></span></td></tr>"}
  $("book").innerHTML=bh;
  var io="內外盤（估計）：";
  if(r.price!==null&&r.ask1!==null&&r.bid1!==null){io+=r.price>=r.ask1?"外盤（成交在賣價，買方積極）":(r.price<=r.bid1?"內盤（成交在買價，賣方積極）":"成交在買賣中間價")}
  else io+="未取得";
  io+=" · 買賣價差 "+(r.ask1!==null&&r.bid1!==null?fmt(r.ask1-r.bid1,2):"—")+" · OBI "+fmt(r.obi,3);
  $("inout").textContent=io;
  // K 線圖（進出場標記）
  var _ga=s.groupA||{},_gb=s.groupB||{},_orders=[];
  (_ga.orders||_ga.trades||[]).forEach(function(t){_orders.push(t)});
  (_gb.orders||_gb.trades||[]).forEach(function(t){_orders.push(t)});
  drawK(r,_orders,s.date);
  // 怎麼分析（白話）
  var leader=board[0]||{},dec0=s.decisions||{};
  function condCount(c){return Object.keys(c||{}).filter(function(k){return c[k]}).length}
  var f0=leader.factors||{},topF=Object.keys(f0).sort(function(a,b){return (f0[b]||0)-(f0[a]||0)}).slice(0,2)
    .map(function(k){return {ema:"EMA趨勢",vwap:"VWAP位置",rsi:"RSI",macd:"MACD",volratio:"量比",obi:"買賣盤力道OBI"}[k]+" "+fmt(f0[k],0)}).join("、");
  var gateTxt=leader.gate_ok?"已通過成本閘門":"還沒過成本閘門：預期波動 "+fmt(leader.expected_move_pct,2)+"% ＜ 兩平 "+fmt(leader.breakeven_pct,2)+"% 的 1.2 倍（約 "+fmt((leader.breakeven_pct||0)*1.2,2)+"%），所以不下單";
  $("analysis").innerHTML=
    "策略設定每分鐘掃描 <b>"+board.length+" 檔大型股與 ETF</b>（"+board.map(function(x){return esc(x.symbol)}).join("、")+"），用評分和淨邊際排名。<br>"
    +"目前榜首是 <b>"+esc(leader.symbol||"—")+" "+esc(leader.name||"")+"</b>：評分 <b>"+fmt(leader.score,1)+"</b>（≥65 偏多、≤35 偏空），淨邊際 <b class='"+cls(leader.net_edge_pct)+"'>"+sgn(leader.net_edge_pct,2)+"%</b>，最強因子："+esc(topF||"—")+"。<br>"
    +"四條件（做多）達成 <b>"+condCount(leader.conds_long)+"/4</b>、（做空）<b>"+condCount(leader.conds_short)+"/4</b>；或評分 ≥65 且站上 VWAP 做多、≤35 且跌破 VWAP 做空。整張進場、單筆名目上限約本金 40%。<br>"
    +"成本檢查："+gateTxt+"。<br>"
    +"<b>帳戶狀態：</b>"+esc(dec0.A||_ga.last_decision||"—");
  // 訊號區
  var f=r.factors||{},names={ema:"EMA",vwap:"VWAP",rsi:"RSI",macd:"MACD",volratio:"量比",obi:"OBI"},fh="";
  for(var k in names){var v=f[k];fh+="<div class='bar-row'><span class='name'>"+names[k]+"</span><span class='bar'><i style='width:"+Math.max(0,Math.min(100,v||0))+"%'></i></span><span class='num'>"+fmt(v,0)+"</span></div>"}
  $("factors").innerHTML=fh+"<div class='small'>綜合評分 <b>"+fmt(r.score,1)+"</b>（≥65 偏多、≤35 偏空）· RSI "+fmt(r.rsi,1)+" · 量比 "+fmt(r.vol_ratio,2)+"</div>";
  function cond(ok,label){return "<span class='"+(ok?"ok":"no")+"'>"+(ok?"✓":"✗")+"</span> "+label+"<br>"}
  var c=r.conds_long||{},cs=r.conds_short||{};
  $("conds").innerHTML="<b>超跌反彈（做多四條件）</b><br>"+cond(c.rsi_le35,"RSI14 ≤ 35")+cond(c.near_bb_lower,"價在布林下軌 +1% 內")+cond(c.obi_ge010_stronger,"OBI ≥ 0.10 且轉強")+cond(c.vwap_cross_up,"穿越 VWAP 收復")+"<b>超漲反轉（做空四條件）</b><br>"+cond(cs.rsi_ge65,"RSI14 ≥ 65")+cond(cs.near_bb_upper,"價近布林上軌")+cond(cs.obi_le_m010_weaker,"OBI ≤ -0.10 且轉弱")+cond(cs.vwap_cross_down,"跌破 VWAP");
  $("edgeinfo").innerHTML="預期波動 "+fmt(r.expected_move_pct,2)+"% · 損益兩平 "+fmt(r.breakeven_pct,2)+"% · 淨邊際 <b class='"+cls(r.net_edge_pct)+"'>"+sgn(r.net_edge_pct,2)+"%</b> · 成本閘門 "+(r.gate_ok?"<span class='ok'>通過</span>":"<span class='no'>未過</span>")+" · 可進場 "+fmt(r.lots,0)+" 張（"+fmt(r.affordable_shares,0)+" 股）· 一張 NT$"+fmt(r.lot_value,0);
  // 資金水位
  var cap=Number.isFinite(s.capital)?s.capital:null,ga=s.groupA||{},gb=s.groupB||{};
  $("funds").innerHTML=fundCard("台股單一帳戶（NT$1,000,000 整張當沖）",ga,cap);
  var sparks=document.querySelectorAll(".eqspark");
  if(Number.isFinite(cap))spark(sparks[0],ga.equity_curve,cap);
  // 庫存
  $("positions").innerHTML=posHtml("台股帳戶",ga);
  // 下單面板
  $("ordSym").textContent=(r.symbol||"—")+" "+(r.name||"");
  var isLong=ordSide==="buy";
  $("ordDir").textContent=isLong?"先買後賣（做多）":"先賣後買（做空）";
  $("ordKind").textContent=isLong?"買進開倉":"賣出開倉（現股當沖模擬）";
  if(!ordTouched){
    $("ordPrice").value=ordType==="market"?"":fmt(isLong?r.ask1:r.bid1,2);
    $("ordShares").value=r.affordable_shares||"";
  }
  updEst(r);
  var dec=s.decisions||{};
  $("decision").innerHTML="<b>Muse 操作狀態</b>（"+esc((dec.at||"").slice(11,19))+"）<br>"+esc(dec.A||ga.last_decision||"—");
  // 下單紀錄
  var orders=[];
  (ga.orders||ga.trades||[]).forEach(function(t){orders.push(Object.assign({_g:"台股"},t))});
  orders.sort(function(a,b){return a.time<b.time?1:-1});
  var key=orders.length+"|"+(orders[0]?orders[0].time:"");
  var oh="";
  orders.forEach(function(t,i){
    var isExit=t.pnl!==undefined;
    var sideTxt=t.side==="buy"?"買進":"賣出";
    var dirTxt=t.direction==="short"?"做空（先賣後買）":"做多（先買後賣）";
    var actTxt=isExit?"出場":"進場";
    var amt=(t.fill_price||0)*(t.shares||0);
    oh+="<div class='ocard"+(i===0?" newest":"")+"'><div class='ohead'><span class='osym'>"+esc(t.symbol||"")+"</span>"
      +"<span class='oside "+(t.side==="buy"?"up":"down")+"'>"+sideTxt+" · "+actTxt+"</span>"
      +"<span class='tag'>"+t._g+"帳戶</span>"+(i===0?"<span class='tag'>最新下單</span>":"")
      +"<span class='otime'>"+esc((t.time||"").slice(5,19).replace("T"," "))+"</span></div>"
      +"<div class='ogrid'>"
      +"<div><span>方向</span><br><b>"+dirTxt+"</b></div>"
      +"<div><span>股數</span><br><b>"+fmt(t.shares,0)+" 股</b></div>"
      +"<div><span>成交價</span><br><b>NT$"+fmt(t.fill_price,2)+"</b></div>"
      +"<div><span>成交金額</span><br><b>NT$"+fmt(amt,0)+"</b></div>"
      +"<div><span>手續費＋稅</span><br><b>NT$"+fmt((t.fee||0)+(t.tax||0),0)+"</b></div>"
      +"<div><span>"+(isExit?"已實現損益":"狀態")+"</span><br><b class='"+cls(t.pnl)+"'>"+(isExit?("NT$"+sgn(t.pnl,0)):"進場紀錄")+"</b></div>"
      +"</div><div class='oreason'>原因："+esc(t.reason||t.status||"未記錄成交原因")+" · 訊號價 NT$"+fmt(t.signal_price,2)+" · 滑價 "+fmt(t.slippage,3)+"</div>"
      +"<button type='button' class='tgl mini fill-jump' data-fill='"+i+"'>查看成交 K 線</button></div>";
  });
  var scanState=s.settled?"快照所屬日已結算":(ga.halted?"快照記錄已停機":"最後快照：等待訊號（非運行證明）");
  $("orders").innerHTML=oh||"<div class='emptybox'>尚未下單<br><span class='small'>台股帳戶目前狀態："+scanState+"<br>有下單時，每一筆會出現在這裡（最新置頂）</span></div>";
  document.querySelectorAll("#orders .fill-jump").forEach(function(btn){
    btn.onclick=function(){readStockFill(orders[Number(btn.dataset.fill)],d)};
  });
  if(key!==lastOrdersKey){lastOrdersKey=key;var nr=document.querySelector("#orders .ocard.newest");if(nr){nr.classList.remove("flash-up");void nr.offsetWidth;nr.classList.add("flash-up")}}
  // 日誌與週表
  var log=(d.log||[]).slice(-12).reverse(),lh="";
  log.forEach(function(x){lh+=esc((x.run_time||"").slice(11,19))+" · 價 "+fmt(x.price,2)+" · 評分 "+fmt(x.score,1)+" · 持倉 "+(x.position||0)+" · "+esc(x.note||"")+"<br>"});
  $("log").innerHTML=lh||"—";
  var wh="";
  (d.week_days||[]).forEach(function(day){
    var st=d.settlements[day];var label=day.slice(4,6)+"/"+day.slice(6,8);
    if(st){wh+="<tr><td>"+label+"</td><td class='"+cls(st.daily_pnl)+"'>"+sgn(st.daily_pnl,0)+"</td><td class='"+cls(st.return_pct)+"'>"+sgn(st.return_pct,2)+"%</td><td>"+st.trade_count+"</td><td>"+(st.win_rate===null||st.win_rate===undefined?"—":fmt(st.win_rate*100,0)+"%")+"</td><td>"+fmt(st.cost_total,0)+"</td><td>已結算</td></tr>"}
    else if(s.date===day){wh+="<tr><td>"+label+"</td><td class='"+cls(ga.realized_pnl)+"'>"+sgn(ga.realized_pnl,0)+"</td><td class='"+cls((s.account_summary||{}).return_pct)+"'>"+sgn((s.account_summary||{}).return_pct,2)+"%</td><td>"+orders.length+"</td><td>—</td><td>—</td><td>進行中</td></tr>"}
    else{wh+="<tr><td>"+label+"</td><td>—</td><td>—</td><td>—</td><td>—</td><td>—</td><td>待跑</td></tr>"}
  });
  $("week").innerHTML=wh;
  if(s.account_summary){var w=s.account_summary;$("weekly").innerHTML="累計：權益 NT$"+fmt(w.equity,0)+"、報酬率 "+sgn(w.return_pct,2)+"%、總手續費 NT$"+fmt(w.total_fees,0)+"、總證交稅 NT$"+fmt(w.total_tax,0)+"。測試期間 "+esc(w.period||"")+"。"}
}
function updEst(r){
  var px=parseFloat($("ordPrice").value),sh=parseFloat($("ordShares").value);
  if(ordType==="market")px=ordSide==="buy"?r.ask1:r.bid1;
  if(!px||!sh){$("estFee").textContent="—";$("estTax").textContent="—";$("estBE").textContent="—";return}
  var amt=px*sh,f=feeOf(amt),tx=ordSide==="sell"?Math.round(amt*0.001):0;
  $("estFee").textContent="NT$"+fmt(f,0);$("estTax").textContent="NT$"+fmt(tx,0);
  var be;
  if(ordSide==="buy"){var cost=amt+f;be=(cost+feeOf(cost))/(sh*(1-0.001))}
  else{var net=amt-f-tx;be=(net-feeOf(net))/sh}
  $("estBE").textContent=fmt(be,2);
}
function setSide(side){ordSide=side;$("btnBuy").className="tgl buy"+(side==="buy"?" on":"");$("btnSell").className="tgl sell"+(side==="sell"?" on":"");$("btnOrder").className="orderbtn"+(side==="sell"?" sell":"");ordTouched=false;load()}
function setType(t){ordType=t;$("btnLimit").className="tgl mini"+(t==="limit"?" on":"");$("btnMarket").className="tgl mini"+(t==="market"?" on":"");ordTouched=false;load()}
$("kDay").onclick=function(){KMODE="day";$("kDay").className="tgl mini on";$("kMin").className="tgl mini";load()};
$("kMin").onclick=function(){KMODE="min";$("kMin").className="tgl mini on";$("kDay").className="tgl mini";load()};
$("btnBuy").onclick=function(){setSide("buy")};$("btnSell").onclick=function(){setSide("sell")};
$("btnLimit").onclick=function(){setType("limit")};$("btnMarket").onclick=function(){setType("market")};
$("ordPrice").oninput=function(){ordTouched=true;load0()};$("ordShares").oninput=function(){ordTouched=true;load0()};
$("btnOrder").onclick=function(){var t=$("toast");t.style.display="block";t.textContent="這是模擬展示按鈕，不會送單、不連券商。實際模擬下單由 Muse 引擎依策略每分鐘執行，結果即時出現在下方「Muse 下單紀錄」與資金水位。";};
var lastData=null;
function load0(){if(lastData)render(lastData)}
commandCenter("stock",null);
function load(){fetch("/api/state").then(function(r){return r.json()}).then(function(d){lastData=d;render(d)}).catch(function(e){commandCenter("stock",lastData&&lastData.snapshot,lastData&&lastData.snapshot?rowOf(lastData.snapshot,SEL):null,true);$("badge").className="badge stale";$("badge").textContent="讀取失敗，保留最後快照；5 秒後重試";$("updated").textContent="最後收到 "+snapshotStatus(lastData&&lastData.snapshot&&lastData.snapshot.received_at,300000).stamp+"（非即時）"})}
load();setInterval(load,5000);
</script></body></html>`;

// ===== 加密合約模擬頁（幣安風格，Dog 定案 dog/crypto-paper-v0.1 規則整合）=====
// 獨立 3,000 USDT 紙上帳戶，KV key crypto:latest 與台股帳本隔離。
// 只顯示引擎快照：真行情（OKX 公開報價取樣）假成交，不連交易所、不下真單。

async function handleCryptoPush(request, env) {
  const token = request.headers.get("x-push-token") || "";
  if (!env.PUSH_TOKEN || token !== env.PUSH_TOKEN) return json({ ok: false, error: "unauthorized" }, 401);
  let data;
  try { data = await request.json(); } catch (e) { return json({ ok: false, error: "bad json" }, 400); }
  if (!data || typeof data !== "object" || !Number.isFinite(data.updated_at)
      || !Number.isFinite(data.initial_twd) || data.initial_twd < 1
      || data.initial_twd > 10000000 || !Array.isArray(data.trades)
      || typeof data.status !== "string") {
    return json({ ok: false, error: "bad snapshot" }, 400);
  }
  const old = await env.SIM.get("crypto:latest");
  if (old && JSON.parse(old).updated_at >= data.updated_at) {
    return json({ ok: false, error: "stale snapshot" }, 409);
  }
  const num = (x) => (typeof x === "number" && Number.isFinite(x) ? x : null);
  const sym = (x) => (typeof x === "string" && /^[A-Z0-9]+-USDT-SWAP$/.test(x) ? x : null);
  const quotes = {};
  for (const [k, q] of Object.entries(data.quotes || {})) {
    if (sym(k) && q && typeof q === "object") {
      quotes[k] = { ts: num(q.ts), bid: num(q.bid), ask: num(q.ask), last: num(q.last) };
    }
  }
  const signals = {};
  for (const [k, s] of Object.entries(data.signals || {})) {
    if (sym(k) && s && typeof s === "object") {
      signals[k] = { side: s.side === 1 ? 1 : s.side === -1 ? -1 : 0,
                     strength: num(s.strength), candle_ts: num(s.candle_ts),
                     ema8: num(s.ema8), ema20: num(s.ema20),
                     ema_gap_pct: num(s.ema_gap_pct),
                     change_15m_pct: num(s.change_15m_pct),
                     last_close: num(s.last_close) };
    }
  }
  const candles = {};
  for (const [k, rows] of Object.entries(data.candles || {})) {
    if (sym(k) && Array.isArray(rows)) {
      candles[k] = rows.slice(-40)
        .filter((c) => Array.isArray(c) && c.length === 6
          && c.every((x) => typeof x === "number" && Number.isFinite(x)))
        .map((c) => c.slice());
    }
  }
  const clean = {
    version: typeof data.version === "string" ? data.version.slice(0, 60) : null,
    initial_twd: data.initial_twd,
    initial_usdt: num(data.initial_usdt),
    initial_fx: num(data.initial_fx),
    started_at: num(data.started_at),
    updated_at: data.updated_at,
    status: data.status.slice(0, 200),
    cash_usdt: num(data.cash_usdt),
    equity_usdt: num(data.equity_usdt),
    equity_twd: num(data.equity_twd),
    fx_twd_per_usdt: num(data.fx_twd_per_usdt),
    daily_entries: num(data.daily_entries),
    return_pct: num(data.return_pct),
    total_fees_usdt: num(data.total_fees_usdt),
    funding_total_usdt: num(data.funding_total_usdt),
    period_start_ms: num(data.period_start_ms),
    period_end_ms: num(data.period_end_ms),
    summary: (data.summary && typeof data.summary === "object") ? {
      return_pct: num(data.summary.return_pct),
      max_drawdown_pct: num(data.summary.max_drawdown_pct),
      closed_trades: num(data.summary.closed_trades),
      win_rate: num(data.summary.win_rate),
      total_fees_usdt: num(data.summary.total_fees_usdt),
      funding_total_usdt: num(data.summary.funding_total_usdt),
      period: typeof data.summary.period === "string" ? data.summary.period.slice(0, 80) : null,
    } : null,
    max_sampled_drawdown_usdt: num(data.max_sampled_drawdown_usdt),
    missing_valuations: num(data.missing_valuations),
    position: data.position ? {
      symbol: sym(data.position.symbol),
      side: data.position.side === 1 ? 1 : -1,
      entry: num(data.position.entry),
      contracts: num(data.position.contracts),
      qty: num(data.position.qty),
      opened_at: num(data.position.opened_at),
      funding_at: num(data.position.funding_at),
      funding_rate: num(data.position.funding_rate),
      funding_unpriced: !!data.position.funding_unpriced,
    } : null,
    trades: data.trades.slice(-80).map((t) => ({
      kind: t.kind === "open" ? "open" : t.kind === "funding" ? "funding" : "close",
      symbol: sym(t.symbol), side: t.side === 1 ? 1 : -1,
      contracts: num(t.contracts), time: num(t.time), price: num(t.price),
      fee: num(t.fee), net: num(t.net),
      reason: typeof t.reason === "string" ? t.reason.slice(0, 80) : null, funding_rate: num(t.funding_rate),
    })),
    quotes, signals, candles,
    errors: (data.errors && typeof data.errors === "object")
      ? Object.fromEntries(Object.entries(data.errors).slice(0, 12)
          .map(([k, v]) => [String(k).slice(0, 40), String(v).slice(0, 120)]))
      : {},
    model: typeof data.model === "string" ? data.model.slice(0, 300) : null,
  };
  await env.SIM.put("crypto:latest", JSON.stringify(clean));
  return json({ ok: true, updated_at: clean.updated_at });
}

async function handleCryptoState(env) {
  const raw = await env.SIM.get("crypto:latest");
  return json({ snapshot: raw ? JSON.parse(raw) : null,
                server_time: new Date().toISOString() });
}

const CRYPTO_PAGE = `<!DOCTYPE html>
<html lang="zh-Hant"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>USDT 永續合約模擬 · 研究模擬</title>
<style>
:root{color-scheme:dark;--bg:#0b0e11;--card:#161a1e;--card2:#1e2329;--line:#2b3139;--text:#eaecef;--muted:#848e9c;--yellow:#f0b90b;--long:#0ecb81;--short:#f6465d}
*{box-sizing:border-box}html,body{margin:0;background:var(--bg);color:var(--text);font-family:-apple-system,"PingFang TC","Microsoft JhengHei",sans-serif;font-variant-numeric:tabular-nums}
main{max-width:1280px;margin:0 auto;padding:14px}
nav{display:flex;flex-wrap:wrap;gap:10px;align-items:center;margin-bottom:12px;border-bottom:3px solid var(--yellow);padding-bottom:12px}
nav h1{font-size:22px;margin:0;color:var(--yellow)}
.pill{background:var(--yellow);color:#111;padding:4px 12px;border-radius:999px;font-size:13px;font-weight:800}
.tabs{display:flex;gap:8px;width:100%}
.tabs a{flex:1;display:flex;align-items:center;justify-content:center;min-height:48px;border-radius:10px;border:2px solid var(--line);color:var(--muted);text-decoration:none;font-size:16px;font-weight:800;padding:10px}
.tabs a.on{background:var(--yellow);border-color:var(--yellow);color:#111}
.ocard{border:1px solid var(--line);border-left:5px solid var(--yellow);border-radius:10px;padding:10px;margin-bottom:8px;background:var(--card2)}
.ocard.newest{border-color:var(--yellow);background:#2a2113}
.ocard .ohead{display:flex;flex-wrap:wrap;gap:8px;align-items:baseline}
.ocard .osym{font-size:18px;font-weight:800}
.ocard .oside{font-size:15px;font-weight:800}
.ocard .otime{font-size:12px;color:var(--muted)}
.ocard .ogrid{display:grid;grid-template-columns:1fr 1fr;gap:4px 12px;margin-top:6px;font-size:13px}
.ocard .ogrid span{color:var(--muted);font-size:12px}
.ocard .ogrid b{font-size:15px}
.fill-jump{margin-top:8px;border:1px solid #777250;border-radius:6px;background:transparent;color:#ffe38c;padding:6px 9px;cursor:pointer;font:inherit;font-size:13px}.fill-jump:hover,.fill-jump:focus-visible{border-color:#ffe38c;background:#ffe38c1a}#stockFillNote,#cryptoFillNote{margin:8px 0 0;color:#ffe38c;overflow-wrap:anywhere}#stockFillNote:empty,#cryptoFillNote:empty{display:none}
.ocard .oreason{margin-top:6px;font-size:12px;color:var(--muted);line-height:1.6}
.tag{display:inline-block;background:var(--yellow);color:#111;border-radius:4px;padding:1px 6px;font-size:11px;font-weight:800}
.emptybox{border:1px dashed var(--line);border-radius:10px;padding:16px;text-align:center;font-size:15px;font-weight:700;line-height:1.8}
.symbtns{display:flex;flex-wrap:wrap;gap:6px;margin-bottom:8px}
.symbtns button{min-height:44px;padding:8px 14px;border-radius:8px;border:1px solid var(--line);background:var(--card2);color:var(--muted);font-size:14px;font-weight:800;cursor:pointer}
.symbtns button.on{background:var(--yellow);color:#111;border-color:var(--yellow)}
canvas{width:100%;display:block}
.stamp{font-size:12px;color:var(--muted);margin-bottom:12px;line-height:1.7}
.cards{display:grid;grid-template-columns:repeat(4,1fr);gap:10px;margin-bottom:10px}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:14px;min-width:0}
.label{font-size:12px;color:var(--muted)}
.val{font-size:23px;font-weight:800;margin-top:6px}
.sub{font-size:12px;color:var(--muted);margin-top:4px;line-height:1.7}
.grid{display:grid;grid-template-columns:1.4fr 1fr;gap:10px}
h2{font-size:14px;margin:0 0 10px;color:var(--yellow)}
table{width:100%;border-collapse:collapse;font-size:13px}
th,td{padding:7px 6px;border-bottom:1px solid var(--line);text-align:right;white-space:nowrap}
th:first-child,td:first-child{text-align:left}
th{color:var(--muted);font-weight:600;font-size:11px}
.scroll{overflow-x:auto}
.long{color:var(--long);font-weight:700}.short{color:var(--short);font-weight:700}.flat{color:var(--muted)}
.empty{padding:22px 8px;color:var(--muted);text-align:center;font-size:13px;line-height:1.8}
.warn{background:#241c0d;border:1px solid #4a3a14;border-radius:12px;padding:12px;font-size:12px;line-height:1.8;color:#e8d9b0;margin-top:10px}
form{display:flex;flex-wrap:wrap;gap:10px;align-items:end}
form label{font-size:12px;color:var(--muted);display:flex;flex-direction:column;gap:5px}
form input{background:var(--card2);border:1px solid var(--line);border-radius:8px;color:var(--text);padding:9px;font-size:15px;width:150px}
form button{background:var(--yellow);color:#111;border:0;border-radius:8px;padding:10px 18px;font-size:14px;font-weight:800;cursor:pointer}
@media(max-width:760px){.cards{grid-template-columns:1fr 1fr}.grid{grid-template-columns:1fr}.val{font-size:19px}}
${COMMAND_STYLE}
</style></head><body><main>
<nav><div class="tabs"><a href="/">📈 台股頁</a><a class="on" href="/crypto" aria-current="page">🪙 合約頁</a></div>
<h1>加密合約模擬</h1><span class="pill">合約帳戶 · 3,000 USDT 帳本</span><span class="sub">USDT 永續 · 僅模擬不下真單 · 本頁數字只屬於合約帳戶，台股帳戶在台股頁</span></nav>
<div class="stamp" id="stamp">等待引擎資料…</div>
<div class="cards">
  <section class="card"><div class="label">合約帳戶初始本金</div><div class="val" id="capital">3,000 USDT</div><div class="sub" id="capitalSub"></div></section>
  <section class="card"><div class="label">合約帳戶權益（本金還剩）</div><div class="val" id="equity">—</div><div class="sub" id="equitySub"></div></section>
  <section class="card"><div class="label">合約帳戶淨損益（含費用）</div><div class="val" id="pnl">—</div><div class="sub" id="pnlSub"></div></section>
  <section class="card"><div class="label">引擎狀態</div><div class="val" id="state" style="font-size:16px;line-height:1.5">尚未連接</div><div class="sub" id="stateSub"></div></section>
</div>
<section class="card"><h2 id="ktitle" tabindex="-1" style="font-size:16px">K 線圖（5 分鐘 K）</h2>
  <div class="symbtns" id="symbtns"></div>
  <canvas id="kchart" height="300"></canvas>
  <div class="sub" id="knote">等待 OKX 5 分鐘 K · 報價 USDT</div><p class="sub" id="cryptoFillNote" role="status"></p>
</section>
<details class="card" style="margin-top:10px"><summary style="font-size:16px;color:var(--yellow)">Muse 決策摘要（快照）</summary><div id="analysis" style="font-size:14px;line-height:1.9">載入中…</div></details>
<div class="grid" style="margin-top:10px">
  <section class="card"><h2>監控合約 · 最後快照報價與訊號</h2>
    <div class="scroll"><table><thead><tr><th>合約</th><th>最新價 USDT</th><th>買一</th><th>賣一</th><th>趨勢訊號</th><th>強度</th></tr></thead>
    <tbody id="quotes"></tbody></table></div>
    <div class="sub">訊號：5 分 K EMA8/20 趨勢與 15 分鐘漲跌雙雙超過 ±0.2% 才進場；1 倍曝險上限、單筆名目上限現金 50%。報價為 OKX 公開行情取樣，非交易所撮合。</div>
  </section>
  <section class="card"><h2>合約帳戶目前持倉 / 多空</h2><div id="position" class="empty">尚未取得引擎資料</div>
    <div class="sub">停損 -1.2% · 停利 +2.4% · 最長持有 2 小時 · 資金費率跨結算實際計收/計付 · 單日虧損 -6% 停機 · 每日最多進場 3 次。停損不保證成交（非強平模型）。</div>
  </section>
</div>
<section class="card" style="margin-top:10px;border:2px solid var(--yellow)"><h2 style="font-size:16px">🧾 合約帳戶下單紀錄（下了什麼單）</h2>
  <div id="rows"></div>
  <div class="sub" id="rowsNote">帳本以 USDT 計價，頁首同時顯示約當台幣。手續費每邊 0.05% 計入，資金費率結算逐筆列出。最新一筆置頂。</div>
</section>
${COMMAND_PANEL}
<section class="card" style="margin-top:10px"><h2>下一輪虛擬本金（設定草稿）</h2>
  <form id="capitalForm">
    <label>台股 NT$<input type="number" id="stockCap" value="1000000" min="1" max="10000000" step="1" required></label>
    <label>加密合約 USDT<input type="number" id="cryptoCap" value="3000" min="1" max="10000000" step="1" required></label>
    <button type="submit">準備設定</button>
  </form>
  <div class="sub" id="capitalDraft">公開頁只能準備草稿，不會重設運行中帳戶、不會套用新本金。套用須劉泉本人授權，授權控制台尚未開通。</div>
</section>
<div class="warn" id="model">僅供研究模擬，不構成投資建議。沒有交易所帳戶、沒有真實委託。行情延遲、滑價、費率、資金費率與取樣時點都可能使結果偏離真實交易；資金費率跨結算實際計收/計付；費率未取得時暫停估值，不造假損益。</div>
<script>
${COMMAND_SCRIPT}
var $=function(id){return document.getElementById(id)};
function fmt(x,d){return Number.isFinite(x)?x.toLocaleString("zh-TW",{minimumFractionDigits:d,maximumFractionDigits:d}):"未取得"}
function px(x){if(!Number.isFinite(x))return "未取得";return x>=100?fmt(x,1):x>=1?fmt(x,3):fmt(x,5)}
function when(ts){return Number.isFinite(ts)?new Date(ts).toLocaleString("zh-TW",{hour12:false,timeZone:"Asia/Taipei"}):"未取得"}
var SYMS=["BTC-USDT-SWAP","ETH-USDT-SWAP","SOL-USDT-SWAP","XRP-USDT-SWAP","DOGE-USDT-SWAP"];
var KSEL=null,lastSnap=null;
function esc(s){return String(s===null||s===undefined?"":s).replace(/&/g,"&amp;").replace(/</g,"&lt;")}
var cryptoSelection=null;
var cryptoClock=new Intl.DateTimeFormat("sv-SE",{timeZone:"Asia/Taipei",year:"numeric",month:"2-digit",day:"2-digit",hour:"2-digit",minute:"2-digit",second:"2-digit",hourCycle:"h23"});
function cryptoCandleIndex(candles,t){
  var time=t.time;if(!Number.isFinite(time))return -1;
  return candles.findIndex(function(c){return Number.isFinite(c.ts)&&time>=c.ts&&time<c.ts+300000});
}
function cryptoTradeKey(t){return JSON.stringify([t.symbol,t.time,t.kind,t.side,t.price,t.contracts,t.reason||null]);}
function cryptoLifecycle(trades,p){
  var state=new Map(), open=new Map();
  trades.map(function(t,i){return {t:t,i:i}}).filter(function(e){return Number.isFinite(e.t.time)&&e.t.symbol&&(e.t.side===1||e.t.side===-1)})
    .sort(function(a,b){return a.t.time-b.t.time||a.i-b.i}).forEach(function(e){
      var t=e.t,key=t.symbol+"|"+t.side;
      if(t.kind==="open"){
        var queue=open.get(key)||[];queue.push(t);open.set(key,queue);
      }else if(t.kind==="close"){
        var queue=open.get(key)||[];
        if(queue.length===1){state.set(queue[0],"已平倉");open.delete(key);}
        else if(queue.length>1){open.delete(key);}
      }
    });
  if(p&&Number.isFinite(p.opened_at)){
    var matches=trades.filter(function(t){
      return t.kind==="open"&&t.symbol===p.symbol&&t.side===p.side&&t.time===p.opened_at&&!state.has(t);
    });
    if(matches.length===1)state.set(matches[0],"持有中（見上方持倉）");
  }
  return state;
}
function describeCryptoSelection(sym,candles){
  var t=cryptoSelection;if(!t)return "";
  var i=t.symbol===sym?cryptoCandleIndex(candles,t):-1;
  var ts=Number.isFinite(t.time)?cryptoClock.format(t.time)+" 台北時間":"成交時間未取得";
  return t.symbol.replace("-USDT-SWAP","")+" · "+ts+" · "+(t.reason||"未記錄成交原因")+" ｜ "+
    (i>=0?("對應 "+cryptoClock.format(candles[i].ts).slice(11,16)+" 的 5 分 K"):"目前圖表沒有對應 K 線，成交未標記");
}
function readCryptoFill(t,s){
  cryptoSelection=t;KSEL=t.symbol;render(s);
  var title=$("ktitle");title.focus({preventScroll:true});title.scrollIntoView({block:"start"});
}
function drawCryptoK(s){
  var sym=KSEL||(s.position&&s.position.symbol)||"BTC-USDT-SWAP";KSEL=sym;
  var btns=$("symbtns");btns.replaceChildren();
  SYMS.forEach(function(x){var b=document.createElement("button");b.textContent=x.replace("-USDT-SWAP","");
    b.className=x===sym?"on":"";b.onclick=function(){KSEL=x;if(lastSnap)render(lastSnap)};btns.append(b)});
  $("ktitle").textContent="K 線圖 · "+sym.replace("-USDT-SWAP","")+" USDT 永續（5 分鐘 K，漲綠跌紅）";
  var cv=$("kchart"),ctx=cv.getContext("2d");var W=cv.clientWidth||600,H=300;var dpr=window.devicePixelRatio||1;
  cv.width=W*dpr;cv.height=H*dpr;ctx.scale(dpr,dpr);ctx.clearRect(0,0,W,H);
  var candles=((s.candles||{})[sym]||[]).map(function(c){return{ts:c[0],o:c[1],h:c[2],l:c[3],c:c[4],v:c[5]}});
  candles.sort(function(a,b){return a.ts-b.ts});
  var fills=(s.trades||[]).filter(function(t){return t.symbol===sym});
  var unmatched=fills.filter(function(t){return cryptoCandleIndex(candles,t)<0}).length;
  $("knote").textContent=(candles.length?"OKX 5 分鐘 K（近 "+candles.length+" 根）· 報價 USDT · ▲買入 ▼賣出（模擬成交）":"K 線資料未取得")
    +(unmatched?" · "+unmatched+" 筆沒有對應 K 線，未標記":"");
  $("cryptoFillNote").textContent=describeCryptoSelection(sym,candles);
  if(!candles.length)return;
  var mn=Math.min.apply(null,candles.map(function(c){return c.l})),mx=Math.max.apply(null,candles.map(function(c){return c.h}));
  if(mx===mn){mx*=1.001;mn*=0.999}var pad=(mx-mn)*0.1;mx+=pad;mn-=pad;
  var ph=H*0.76,vh=H*0.16,vy=H*0.82,plotW=W-76;
  function X(i){return 8+plotW*(i+0.5)/candles.length}function Y(v){return 8+(ph-16)*(1-(v-mn)/(mx-mn))}
  ctx.strokeStyle="#2b3139";ctx.beginPath();ctx.moveTo(8,8);ctx.lineTo(8,ph);ctx.lineTo(W-68,ph);ctx.stroke();
  ctx.fillStyle="#848e9c";ctx.font="11px sans-serif";ctx.fillText(px(mx),W-64,16);ctx.fillText(px(mn),W-64,ph);
  var bw=Math.max(2,plotW/candles.length*0.65),vmax=Math.max.apply(null,candles.map(function(c){return c.v||0}).concat([1]));
  candles.forEach(function(c,i){var up=c.c>=c.o,col=up?"#0ecb81":"#f6465d";ctx.strokeStyle=col;ctx.fillStyle=col;
    ctx.beginPath();ctx.moveTo(X(i),Y(c.h));ctx.lineTo(X(i),Y(c.l));ctx.stroke();
    var y1=Y(Math.max(c.o,c.c)),y2=Y(Math.min(c.o,c.c));ctx.fillRect(X(i)-bw/2,y1,bw,Math.max(1,y2-y1));
    if(c.v){var h=vh*c.v/vmax;ctx.globalAlpha=0.55;ctx.fillRect(X(i)-bw/2,vy+vh-h,bw,h);ctx.globalAlpha=1}});
  fills.forEach(function(t){
    var idx=cryptoCandleIndex(candles,t);if(idx<0)return;
    if(cryptoSelection&&cryptoTradeKey(cryptoSelection)===cryptoTradeKey(t)){
      ctx.fillStyle="#f0b90b33";ctx.fillRect(X(idx)-bw/2-3,8,bw+6,ph-8);
    }
    var buy=(t.kind==="open"&&t.side===1)||(t.kind==="close"&&t.side===-1);
    ctx.fillStyle=buy?"#0ecb81":"#f6465d";ctx.font="bold 14px sans-serif";
    ctx.fillText(buy?"▲":"▼",X(idx)-7,buy?Y(candles[idx].l)+16:Y(candles[idx].h)-6);});
  ctx.fillStyle="#848e9c";ctx.font="11px sans-serif";
  ctx.fillText(when(candles[0].ts).slice(5,16),8,H-2);
  var lt=when(candles[candles.length-1].ts).slice(11,16);ctx.fillText(lt,W-68-ctx.measureText(lt).width,H-2);
}
function render(s){
  commandCenter("crypto",s);
  if(!s){$("state").textContent="尚未取得快照";$("stamp").textContent="引擎尚未推送快照";return}
  var info=snapshotStatus(s.updated_at,600000);
  $("stamp").textContent=(info.fresh?"近期快照 · ":"資料未更新（最後快照） · ")+info.stamp+"（"+info.age+"） · 非即時運行證明"
    +" · 一個月測試 "+when(s.period_start_ms||s.started_at)+" 至 "+when(s.period_end_ms)+" · USDT/TWD "+(Number.isFinite(s.fx_twd_per_usdt)?fmt(s.fx_twd_per_usdt,3):"未取得");
  $("capital").textContent=fmt(s.initial_usdt,0)+" USDT";
  $("capitalSub").textContent="≈ NT$"+fmt(s.initial_twd,0)+"（起始匯率 "+(Number.isFinite(s.initial_fx)?fmt(s.initial_fx,3):"未取得")+"）";
  $("equity").textContent=Number.isFinite(s.equity_usdt)?fmt(s.equity_usdt,2)+" USDT":"未取得";
  $("equitySub").textContent=Number.isFinite(s.equity_twd)?"≈ NT$"+fmt(s.equity_twd,0):"資金費率跨期未定價或報價未取得，暫停估值";
  var pnl=Number.isFinite(s.equity_usdt)&&Number.isFinite(s.initial_usdt)?s.equity_usdt-s.initial_usdt:null;
  $("pnl").textContent=pnl===null?"未取得":(pnl>=0?"+":"")+fmt(pnl,2)+" USDT"+(Number.isFinite(s.return_pct)?"（"+(s.return_pct>=0?"+":"")+fmt(s.return_pct,2)+"%）":"");
  $("pnl").className="val "+(pnl===null?"flat":pnl>=0?"long":"short");
  var booked=Number.isFinite(s.cash_usdt)&&Number.isFinite(s.initial_usdt)?s.cash_usdt-s.initial_usdt:null;
  var marked=Number.isFinite(s.equity_usdt)&&Number.isFinite(s.cash_usdt)?s.equity_usdt-s.cash_usdt:null;
  $("pnlSub").textContent="已入帳淨額（含已扣費/資金費） "+fmt(booked,2)+" USDT · 未入帳估值差（含估計平倉費） "+fmt(marked,2)+" USDT · 報酬率 "+(Number.isFinite(s.return_pct)?fmt(s.return_pct,2)+"%":"未取得")
    +" · 最大取樣回撤 "+(Number.isFinite(s.max_sampled_drawdown_usdt)?fmt(s.max_sampled_drawdown_usdt,2)+" USDT":"未取得")
    +" · 總手續費 "+(Number.isFinite(s.total_fees_usdt)?fmt(s.total_fees_usdt,2)+" USDT":"—")
    +" · 資金費合計 "+(Number.isFinite(s.funding_total_usdt)?fmt(s.funding_total_usdt,2)+" USDT":"—")
    +" · 今日進場 "+(Number.isFinite(s.daily_entries)?s.daily_entries:"—")+" / 3";
  $("state").textContent="最後快照："+(s.status||"未取得");
  var errs=Object.keys(s.errors||{});
  $("stateSub").textContent=errs.length?("快照資料異常："+errs.join("、")):(s.errors?"快照未記錄資料異常":"資料完整性未取得");
  lastSnap=s;drawCryptoK(s);
  // 怎麼分析（白話）
  var sigs=s.signals||{},ranked=SYMS.filter(function(x){return sigs[x]}).sort(function(a,b){return (sigs[b].strength||0)-(sigs[a].strength||0)});
  var lead=ranked[0],lg=lead?sigs[lead]:null;
  var stance=s.position?(s.position.side===1?"目前持有多單":"目前持有空單"):(lg&&lg.side===1?"看多（有做多訊號）":lg&&lg.side===-1?"看空（有做空訊號）":"觀望（沒有訊號同時達標）");
  function sigLine(x){var g=sigs[x];if(!g)return esc(x.replace("-USDT-SWAP",""))+" 未取得";
    return "<b>"+esc(x.replace("-USDT-SWAP",""))+"</b> "+(g.side===1?"<span class='long'>做多訊號</span>":g.side===-1?"<span class='short'>做空訊號</span>":"無訊號")
      +"（EMA8/20 差距 "+(Number.isFinite(g.ema_gap_pct)?fmt(g.ema_gap_pct,2)+"%":"未取得")
      +"、15 分鐘漲跌 "+(Number.isFinite(g.change_15m_pct)?fmt(g.change_15m_pct,2)+"%":"未取得")+"，兩個都要超過 ±0.2% 才算訊號）"}
  $("analysis").innerHTML=
    "策略每 5 分鐘檢查 <b>5 個合約</b>（BTC、ETH、SOL、XRP、DOGE）的趨勢：短線 EMA8 在長線 EMA20 上方且 15 分鐘漲超過 0.2% 才做多，反過來才做空，沒同時達標就觀望不下單。<br>"
    +"目前判斷：<b>"+stance+"</b>。訊號最強的是 "+(lead?sigLine(lead):"未取得")+"。<br>"
    +ranked.map(sigLine).join("<br>")+"<br>"
    +"開倉規則：1 倍曝險上限、單筆名目上限權益 50%、手續費每邊 0.05% 計入；出場規則：停損 -1.2%、停利 +2.4%、最多持有 2 小時、資金費率跨結算實際計收/計付、單日虧 -6% 停機、每日最多進場 3 次（今日已進場 "+(Number.isFinite(s.daily_entries)?s.daily_entries:"—")+" 次）。<br>"
    +"<b>引擎狀態：</b>"+esc(s.status||"未取得");
  var qb=$("quotes");qb.replaceChildren();
  SYMS.forEach(function(sym){
    var q=(s.quotes||{})[sym],g=(s.signals||{})[sym];
    var tr=document.createElement("tr");
    var side=g?(g.side===1?"做多訊號":g.side===-1?"做空訊號":"無訊號"):"未取得";
    var cells=[sym.replace("-USDT-SWAP",""),q?px(q.last):"未取得",q?px(q.bid):"未取得",q?px(q.ask):"未取得",side,
               g&&Number.isFinite(g.strength)?(g.strength*100).toFixed(2)+"%":"未取得"];
    cells.forEach(function(v,i){var td=document.createElement("td");td.textContent=v;
      if(i===4&&g)td.className=g.side===1?"long":g.side===-1?"short":"flat";tr.append(td)});
    qb.append(tr);
  });
  var p=s.position,box=$("position");
  if(p){
    box.className="";
    box.innerHTML="";
    var q0=(s.quotes||{})[p.symbol],unr=q0&&Number.isFinite(q0.last)?p.side*p.qty*(q0.last-p.entry):null;
    var lines=[p.symbol.replace("-USDT-SWAP","")+" · "+(p.side===1?"多單（看漲）":"空單（看跌）")+" · "+fmt(p.contracts,2)+" 張（數量 "+fmt(p.qty,4)+"）",
      "開倉價 "+px(p.entry)+" USDT · 現價 "+(q0?px(q0.last):"未取得")+" USDT · 開倉時間 "+when(p.opened_at),
      "未實現損益 "+(unr===null?"未取得":(unr>=0?"+":"")+fmt(unr,4)+" USDT"),
      "資金費率結算 "+when(p.funding_at)+"（費率 "+(Number.isFinite(p.funding_rate)?(p.funding_rate*100).toFixed(4)+"%":"未取得")+"）",
      p.funding_unpriced?"資金費率跨期未定價：暫停估值":""];
    lines.filter(Boolean).forEach(function(t){var d=document.createElement("div");
      d.textContent=t;d.className=p.side===1?"long":"short";d.style.lineHeight="1.9";box.append(d)});
  }else{
    box.className="empty";box.textContent="目前無持倉";
  }
  var rb=$("rows");rb.replaceChildren();
  var trades=(s.trades||[]).slice(-80).reverse(), lifecycle=cryptoLifecycle(s.trades||[],p);
  if(!trades.length){
    rb.innerHTML="<div class='emptybox'>尚未下單<br><span class='sub'>合約帳戶目前狀態："+esc(s.status||"等待訊號")+"<br>有下單時，每一筆會出現在這裡（最新置頂）</span></div>";
  }
  trades.forEach(function(t,i){
    var open=t.kind==="open",long=t.side===1;
    var act=t.kind==="funding"?"資金費率結算":open?(long?"開多單":"開空單"):(long?"平多單":"平空單");
    var d=document.createElement("div");d.className="ocard"+(i===0?" newest":"");
    d.innerHTML="<div class='ohead'><span class='osym'>"+esc((t.symbol||"未取得").replace("-USDT-SWAP",""))+"</span>"
      +"<span class='oside "+(long?"long":"short")+"'>"+act+"</span>"
      +(i===0?"<span class='tag'>最新下單</span>":"")
      +"<span class='otime'>"+esc(when(t.time))+"</span></div>"
      +"<div class='ogrid'>"
      +"<div><span>方向</span><br><b>"+(long?"做多（看漲）":"做空（看跌）")+"</b></div>"
      +"<div><span>張數</span><br><b>"+fmt(t.contracts,2)+" 張</b></div>"
      +"<div><span>成交價</span><br><b>"+px(t.price)+" USDT</b></div>"
      +"<div><span>手續費</span><br><b>"+fmt(t.fee,5)+" USDT</b></div>"
      +"<div><span>"+(open?"狀態":t.kind==="funding"?"資金費":"已實現損益")+"</span><br><b class='"+(Number.isFinite(t.net)?(t.net>=0?"long":"short"):"")+"'>"
      +(open?(lifecycle.get(t)||"開倉紀錄 · 未確認是否平倉"):(Number.isFinite(t.net)?((t.net>=0?"+":"")+fmt(t.net,4)+" USDT"):"未取得"))+"</b></div>"
      +"</div><div class='oreason'>原因："+esc(t.reason||"未記錄成交原因")+"</div>";
    if(t.symbol){
      var jump=document.createElement("button");jump.type="button";jump.className="fill-jump";jump.textContent="查看成交 K 線";jump.onclick=function(){readCryptoFill(t,s)};d.append(jump);
    }
    rb.append(d);
  });
  if(s.model)$("model").textContent="成交模型："+s.model+"。僅供研究模擬，不構成投資建議。";
}
commandCenter("crypto",null);
function refresh(){fetch("/api/crypto-state",{cache:"no-store"}).then(function(r){return r.json()})
  .then(function(d){render(d.snapshot)})
  .catch(function(e){commandCenter("crypto",lastSnap,null,true);$("stamp").textContent="讀取失敗，保留最後紀錄 "+snapshotStatus(lastSnap&&lastSnap.updated_at,600000).stamp+"，30 秒後重試"})}
$("capitalForm").addEventListener("submit",function(e){e.preventDefault();
  $("capitalDraft").textContent="草稿已準備：下一輪台股 NT$"+$("stockCap").value
    +" / 加密合約 NT$"+$("cryptoCap").value+"。尚未套用、未重設任何帳戶；套用須劉泉本人授權。";});
refresh();setInterval(refresh,30000);
</script></main></body></html>`;

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (url.pathname === "/crypto" && request.method === "GET") {
      return new Response(CRYPTO_PAGE, { headers: { "content-type": "text/html; charset=utf-8", "cache-control": "no-store" } });
    }
    if (url.pathname === "/api/crypto-state" && request.method === "GET") return handleCryptoState(env);
    if (url.pathname === "/api/crypto-push" && request.method === "POST") return handleCryptoPush(request, env);
    if (url.pathname === "/api/push" && request.method === "POST") return handlePush(request, env);
    if (url.pathname === "/api/state") return handleState(env);
    if (url.pathname === "/health") return json({ ok: true, service: "taiwan-daytrade-sim" });
    if (url.pathname === "/" || url.pathname === "/index.html") {
      return new Response(PAGE, { headers: { "content-type": "text/html; charset=utf-8", "cache-control": "no-store" } });
    }
    return json({ ok: false, error: "not found" }, 404);
  },
};
