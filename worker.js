// 台股當沖模擬公開頁（Muse 操作、真行情假下單）
// 公開唯讀頁面 + token 保護的引擎推送 API。資料全部來自模擬引擎快照，不連券商、不下單。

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
  for (const d of WEEK_DAYS) {
    const s = await env.SIM.get("settlement:" + d);
    if (s) settlements[d] = JSON.parse(s);
  }
  return json({
    snapshot: latest ? JSON.parse(latest) : null,
    log: log ? JSON.parse(log) : [],
    settlements,
    weekly: weekly ? JSON.parse(weekly) : null,
    week_days: WEEK_DAYS,
    server_time: new Date().toISOString(),
  });
}

const PAGE = `<!DOCTYPE html>
<html lang="zh-Hant"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>台股當沖模擬 · Muse 操作中</title>
<style>
:root{--green:#16A37A;--deep:#087F5B;--bg:#F7F8FA;--card:#fff;--ink:#14201b;--muted:#6b7a72;--line:#e4eae6;--red:#d64545;--amber:#c98a12}
*{box-sizing:border-box}body{margin:0;font-family:-apple-system,"PingFang TC","Microsoft JhengHei",sans-serif;background:var(--bg);color:var(--ink)}
.wrap{max-width:760px;margin:0 auto;padding:16px 14px 40px}
h1{font-size:20px;margin:4px 0 2px}.sub{color:var(--muted);font-size:13px;line-height:1.6}
.card{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:14px;margin-top:12px}
.card h2{font-size:15px;margin:0 0 8px}.small{font-size:12px;color:var(--muted);line-height:1.7}
.badge{display:inline-block;border-radius:999px;padding:3px 10px;font-size:12px;font-weight:600}
.live{background:#e6f6f0;color:var(--deep)}.stale{background:#fdf3e0;color:var(--amber)}.off{background:#f3e7e7;color:var(--red)}
.grid{display:grid;grid-template-columns:repeat(3,1fr);gap:8px}
.stat{background:#fbfcfb;border:1px solid var(--line);border-radius:10px;padding:10px;text-align:center}
.stat .k{font-size:11px;color:var(--muted)}.stat .v{font-size:20px;font-weight:700;margin-top:2px}
.pos{color:var(--deep)}.neg{color:var(--red)}
.bar-row{display:flex;align-items:center;gap:8px;font-size:12px;margin:5px 0}
.bar-row .name{width:52px;color:var(--muted)}.bar{flex:1;height:8px;background:#edf2ef;border-radius:99px;overflow:hidden}
.bar i{display:block;height:100%;background:var(--green)}.bar-row .num{width:34px;text-align:right;font-variant-numeric:tabular-nums}
table{width:100%;border-collapse:collapse;font-size:12px;font-variant-numeric:tabular-nums}
th,td{padding:6px 4px;border-bottom:1px solid var(--line);text-align:right;white-space:nowrap}
th:first-child,td:first-child{text-align:left}th{color:var(--muted);font-weight:600}
.scroll{overflow-x:auto}
.log{font-size:12px;line-height:1.9;font-variant-numeric:tabular-nums;word-break:break-all}
.cond{font-size:13px;line-height:2}.ok{color:var(--deep);font-weight:700}.no{color:#9db3a8}
.warn{background:#fff8ec;border:1px solid #f0dfb8;border-radius:14px;padding:14px;margin-top:12px;font-size:12px;line-height:1.8}
.two{display:grid;grid-template-columns:1fr 1fr;gap:8px}
@media(max-width:560px){.grid{grid-template-columns:repeat(2,1fr)}.two{grid-template-columns:1fr}}
</style></head><body><div class="wrap">
<h1>台股當沖模擬 · Muse 操作中</h1>
<div class="sub">真行情、假下單模擬，由 Muse 每分鐘掃描 7 檔 ETF、依淨邊際選股並操作（做多與做空雙向）；本金 NT$1,000，2026-12-21 至 12-24 連續四個交易日（12-25 行憲紀念日休市）。不連券商、不下單。</div>
<div style="margin-top:10px"><span id="badge" class="badge off">載入中</span> <span id="updated" class="small"></span></div>

<div class="card"><h2>掃描榜（依淨邊際排名）</h2><div class="scroll"><table><thead><tr><th>排名</th><th>標的</th><th>現價</th><th>評分</th><th>RSI</th><th>OBI</th><th>預期波動</th><th>兩平漲幅</th><th>淨邊際</th><th>訊號</th><th>成本閘門</th></tr></thead><tbody id="scan"><tr><td colspan="11">—</td></tr></tbody></table></div><div class="small">淨邊際＝預期波動空間（ATR/布林寬度/當日振幅估計）減損益兩平漲幅；預期波動未達兩平漲幅 1.5 倍不進場（成本感知閘門）。同時持倉上限 1 檔、集中火力。</div></div>

<div class="card"><h2>榜首即時狀態</h2><div class="grid">
<div class="stat"><div class="k" id="symname">榜首現價</div><div class="v" id="price">—</div><div class="k" id="vwap">VWAP —</div></div>
<div class="stat"><div class="k">訊號評分</div><div class="v" id="score">—</div><div class="k">≥70 做多 / ≤30 做空</div></div>
<div class="stat"><div class="k">行情時間</div><div class="v" id="qtime" style="font-size:15px">—</div><div class="k">證交所 MIS 約5秒延遲</div></div>
</div>
<div id="factors" style="margin-top:10px"></div></div>

<div class="two">
<div class="card"><h2>超跌反彈四條件（A組做多）</h2><div class="cond" id="conds">—</div></div>
<div class="card"><h2>超漲反轉四條件（A組做空）</h2><div class="cond" id="condsS">—</div></div>
</div>

<div class="two">
<div class="card"><h2>A組（主組：四條件多空雙向）</h2><div id="groupA" class="small">—</div></div>
<div class="card"><h2>B組（對照：評分門檻多空雙向）</h2><div id="groupB" class="small">—</div></div>
</div>

<div class="card"><h2>風控狀態</h2><div class="small" id="risk">停利 +5.0%／價格停損 -1.5% 與每日損益停機（虧 NT$60・賺 NT$100）雙軌／13:00 後不開新倉／13:20 強制平倉／每日最多 3 次／預期波動未達兩平 1.5 倍不進場</div></div>

<div class="card"><h2>操作日誌（最近）</h2><div class="log" id="log">—</div></div>

<div class="card"><h2>逐筆交易紀錄</h2><div class="scroll"><table><thead><tr><th>時間</th><th>組</th><th>標的</th><th>多/空</th><th>買/賣</th><th>股數</th><th>訊號價</th><th>成交價</th><th>滑價</th><th>費用</th><th>損益</th></tr></thead><tbody id="trades"><tr><td colspan="11">尚無交易</td></tr></tbody></table></div></div>

<div class="card"><h2>一週戰績</h2><div class="scroll"><table><thead><tr><th>日期</th><th>A組損益</th><th>B組損益</th><th>交易筆數</th><th>勝率</th><th>成本</th><th>狀態</th></tr></thead><tbody id="week"></tbody></table></div><div class="small" id="weekly"></div></div>

<div class="card"><h2>參數與損益兩平</h2><div class="small">
本金 NT$1,000；監控 7 檔 ETF（00406A、00878、00919、0056、00713、00679B、0050）；部位以預留成本後可負擔股數為準（分二筆進場）；手續費 0.1425%×1.0、最低 20 元（二筆進場各收最低 20 元）；ETF 證交稅 0.1%、零股不減半（做空賣出同課稅）。<br>
每趟來回成本約 NT$61（占本金 6.1%），損益兩平需漲跌約 <b>+4.3%~6.6%</b>（視標的與股數，見掃描榜）；預期波動空間未達兩平漲幅 1.5 倍不進場。停利 +5.0% 以含費成本計價；價格停損 -1.5% 與每日損益停機雙軌。多標的提高找到大波動的機會，但本金 1,000 的成本門檻不變。
</div></div>

<div class="card"><h2>策略說明</h2><div class="small">
多因子評分：EMA、盤中 VWAP、RSI、MACD、量比、OBI 加權（≥70 偏多、≤30 偏空）。每分鐘掃描全部標的，依淨邊際（預期波動空間減損益兩平漲幅）排名，訊號成立且通過成本閘門者取淨邊際最高者進場，同時持倉上限 1 檔。<br>
A組（四條件雙向）：做多需 RSI14≤35、價在布林下軌 +1% 內、OBI≥0.10 且轉強、穿越 VWAP 收復；做空需 RSI14≥65、價近布林上軌、OBI≤-0.10 且轉弱、跌破 VWAP，四條件齊備才進場。B組對照：評分 ≥70 做多、≤30 做空。兩組各自掃描選股、同成本同風控、獨立記帳。
</div></div>

<div class="warn"><b>警語：</b>本頁為研究模擬紀錄，不構成投資建議；當沖風險高，可能損失全部本金，請自行評估承擔。模擬假設：行情為證交所 MIS（約 5 秒延遲）；做空為現股當沖先賣後買模擬，真實操作需現股當沖資格（開戶滿 3 個月、近一年成交達 10 筆等），模擬假設資格具備；部位以可負擔股數等值部位模擬（小額無法建 1,000 股整股，此為與原規格的必要偏離）；VWAP 自引擎啟動/版本切換時間起算、非全日；成交以當下最佳買/賣價模擬；查不到的資料標示未取得、不捏造。模擬結果不代表真實交易績效。</div>
<div class="small" style="margin-top:10px" id="foot">資料來源：證交所 MIS 即時行情與 STOCK_DAY 日K。頁面每 30 秒自動更新；數字全部來自模擬引擎快照。</div>
</div>
<script>
function fmt(n,d){if(n===null||n===undefined||isNaN(n))return "—";return Number(n).toFixed(d===undefined?2:d)}
function pnlCls(n){return n>0?"pos":(n<0?"neg":"")}
function esc(s){return String(s===null||s===undefined?"":s).replace(/&/g,"&amp;").replace(/</g,"&lt;")}
function groupHtml(g){
  if(!g)return "—";
  var pnl=(g.realized_pnl||0)+(g.unrealized||0);
  var h="持倉："+(g.position_shares?((g.position_symbol||"")+" "+(g.position_side==="short"?"做空":"做多")+" "+g.position_shares+" 股"):"0 股");
  if(g.position_avg_cost)h+="（均成本 "+fmt(g.position_avg_cost,3)+"）";
  h+="<br>進場："+(g.entries_today||0)+" / 3 次";
  h+="<br>已實現損益：<b class='"+pnlCls(g.realized_pnl)+"'>NT$"+fmt(g.realized_pnl,0)+"</b>";
  if(g.position_shares)h+="<br>未實現：<b class='"+pnlCls(g.unrealized)+"'>NT$"+fmt(g.unrealized,0)+"</b>（含未實現 NT$"+fmt(pnl,0)+"）";
  h+="<br>狀態："+(g.halted?("已停機 — "+esc(g.halted)):"運行中");
  return h;
}
function render(d){
  var s=d.snapshot;
  var badge=document.getElementById("badge"), upd=document.getElementById("updated");
  if(!s){badge.className="badge off";badge.textContent="尚無引擎資料";upd.textContent="引擎尚未推送快照";return}
  var age=(Date.now()-new Date(s.received_at).getTime())/1000;
  if(s.settled){badge.className="badge stale";badge.textContent="今日已結算"}
  else if(age<=300){badge.className="badge live";badge.textContent="● Muse 操作中"}
  else{badge.className="badge stale";badge.textContent="暫無新資料（引擎未更新）"}
  upd.textContent="最後更新："+esc(s.pushed_at||s.received_at)+"（"+Math.round(age)+" 秒前）· 引擎版本 "+esc(s.version||"");
  document.getElementById("price").textContent=fmt(s.price,2);
  document.getElementById("vwap").textContent="VWAP "+fmt(s.vwap,3);
  document.getElementById("score").textContent=fmt(s.score,1);
  document.getElementById("qtime").textContent=esc(s.quote_time||"—");
  var f=s.factors||{}, names={ema:"EMA",vwap:"VWAP",rsi:"RSI",macd:"MACD",volratio:"量比",obi:"OBI"}, fh="";
  for(var k in names){var v=f[k];fh+="<div class='bar-row'><span class='name'>"+names[k]+"</span><span class='bar'><i style='width:"+Math.max(0,Math.min(100,v||0))+"%'></i></span><span class='num'>"+fmt(v,0)+"</span></div>"}
  document.getElementById("factors").innerHTML=fh;
  var c=s.conditions||{};
  function cond(ok,label){return "<span class='"+(ok?"ok":"no")+"'>"+(ok?"✓":"✗")+"</span> "+label+"<br>"}
  document.getElementById("conds").innerHTML=
    cond(c.rsi_le35,"RSI14 ≤ 35（目前 "+fmt(s.rsi,1)+"）")+
    cond(c.near_bb_lower,"價在布林下軌 +1% 內")+
    cond(c.obi_ge010_stronger,"OBI ≥ 0.10 且轉強（目前 "+fmt(s.obi,3)+"）")+
    cond(c.vwap_cross_up,"價格穿越 VWAP 收復");
  var cs=s.conditions_short||{};
  document.getElementById("condsS").innerHTML=
    cond(cs.rsi_ge65,"RSI14 ≥ 65（目前 "+fmt(s.rsi,1)+"）")+
    cond(cs.near_bb_upper,"價近布林上軌")+
    cond(cs.obi_le_m010_weaker,"OBI ≤ -0.10 且轉弱（目前 "+fmt(s.obi,3)+"）")+
    cond(cs.vwap_cross_down,"價格跌破 VWAP");
  var sh2="";
  (s.scan_board||[]).forEach(function(r,i){
    var sig=r.long_signal?"做多四條件":(r.short_signal?"做空四條件":(r.score>=70?"評分偏多":(r.score<=30?"評分偏空":"—")));
    sh2+="<tr><td>"+(i+1)+"</td><td style='text-align:left'>"+esc(r.symbol)+" "+esc(r.name||"")+"</td><td>"+fmt(r.price,2)+"</td><td>"+fmt(r.score,1)+"</td><td>"+fmt(r.rsi,1)+"</td><td>"+fmt(r.obi,2)+"</td><td>"+fmt(r.expected_move_pct,2)+"%</td><td>"+fmt(r.breakeven_pct,2)+"%</td><td class='"+pnlCls(r.net_edge_pct)+"'>"+fmt(r.net_edge_pct,2)+"%</td><td>"+sig+"</td><td>"+(r.gate_ok?"<span class='ok'>通過</span>":"<span class='no'>未過</span>")+"</td></tr>";
  });
  document.getElementById("scan").innerHTML=sh2||"<tr><td colspan='11'>—</td></tr>";
  document.getElementById("symname").textContent=(s.symbol||"榜首")+" 現價";
  document.getElementById("groupA").innerHTML=groupHtml(s.groupA);
  document.getElementById("groupB").innerHTML=groupHtml(s.groupB);
  var log=(d.log||[]).slice(-15).reverse(), lh="";
  log.forEach(function(r){lh+=esc((r.run_time||"").slice(11,19))+" · 價 "+fmt(r.price,2)+" · 評分 "+fmt(r.score,1)+" · 持倉 "+(r.position||0)+" · "+esc(r.note||"")+"<br>"});
  document.getElementById("log").innerHTML=lh||"—";
  var trades=[];
  ((s.groupA||{}).trades||[]).forEach(function(t){t._g="A";trades.push(t)});
  ((s.groupB||{}).trades||[]).forEach(function(t){t._g="B";trades.push(t)});
  trades.sort(function(a,b){return a.time<b.time?-1:1});
  var th="";
  trades.forEach(function(t){th+="<tr><td>"+esc((t.time||"").slice(5,19).replace("T"," "))+"</td><td>"+t._g+"</td><td>"+esc(t.symbol||"00406A")+"</td><td>"+(t.direction==="short"?"空":"多")+"</td><td>"+(t.side==="buy"?"買":"賣")+"</td><td>"+t.shares+"</td><td>"+fmt(t.signal_price,2)+"</td><td>"+fmt(t.fill_price,2)+"</td><td>"+fmt(t.slippage,3)+"</td><td>"+fmt((t.fee||0)+(t.tax||0),0)+"</td><td class='"+pnlCls(t.pnl)+"'>"+(t.pnl===undefined?"—":fmt(t.pnl,0))+"</td></tr>"});
  document.getElementById("trades").innerHTML=th||"<tr><td colspan='11'>尚無交易</td></tr>";
  var wh="";
  (d.week_days||[]).forEach(function(day){
    var st=d.settlements[day];
    var label=day.slice(4,6)+"/"+day.slice(6,8);
    if(st){wh+="<tr><td>"+label+"</td><td class='"+pnlCls(st.daily_pnl)+"'>"+fmt(st.daily_pnl,0)+"</td><td class='"+pnlCls((st.shadow70||{}).daily_pnl)+"'>"+fmt((st.shadow70||{}).daily_pnl,0)+"</td><td>"+st.trade_count+"</td><td>"+(st.win_rate===null||st.win_rate===undefined?"—":fmt(st.win_rate*100,0)+"%")+"</td><td>"+fmt(st.cost_total,0)+"</td><td>已結算</td></tr>"}
    else if(s.date===day){var a=s.groupA||{},b=s.groupB||{};wh+="<tr><td>"+label+"</td><td class='"+pnlCls(a.realized_pnl)+"'>"+fmt(a.realized_pnl,0)+"</td><td class='"+pnlCls(b.realized_pnl)+"'>"+fmt(b.realized_pnl,0)+"</td><td>"+(((a.trades||[]).length)+((b.trades||[]).length))+"</td><td>—</td><td>—</td><td>進行中</td></tr>"}
    else{wh+="<tr><td>"+label+"</td><td>—</td><td>—</td><td>—</td><td>—</td><td>—</td><td>待跑</td></tr>"}
  });
  wh+="<tr><td>12/25</td><td colspan='6' style='text-align:left'>行憲紀念日休市</td></tr>";
  document.getElementById("week").innerHTML=wh;
  if(d.weekly){var w=d.weekly;document.getElementById("weekly").innerHTML="一週彙總：A組總損益 NT$"+fmt(w.total_pnl,0)+"、B組總損益 NT$"+fmt((w.shadow70||{}).total_pnl,0)+"、總成本 NT$"+fmt(w.cost_total,0)+"（占本金 "+fmt((w.cost_ratio_of_capital||0)*100,1)+"%）。"}
}
function load(){fetch("/api/state").then(function(r){return r.json()}).then(render).catch(function(e){document.getElementById("badge").textContent="讀取失敗，稍後重試"})}
load();setInterval(load,30000);
</script></body></html>`;

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (url.pathname === "/api/push" && request.method === "POST") return handlePush(request, env);
    if (url.pathname === "/api/state") return handleState(env);
    if (url.pathname === "/health") return json({ ok: true, service: "taiwan-daytrade-sim" });
    if (url.pathname === "/" || url.pathname === "/index.html") {
      return new Response(PAGE, { headers: { "content-type": "text/html; charset=utf-8", "cache-control": "no-store" } });
    }
    return json({ ok: false, error: "not found" }, 404);
  },
};
