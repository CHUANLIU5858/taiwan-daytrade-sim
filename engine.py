#!/usr/bin/env python3
"""台股當沖真行情假下單模擬引擎 V2.0（NT$1,000,000 整張當沖、一個月測試）

2026-12-28 劉泉下令重來：舊 NT$1,000 A/B 雙組成績作廢（零股不可當沖），
新測試 2026-12-28 09:00 至 2027-01-28 09:00（台北時間），單一帳戶
NT$1,000,000、整張 1000 股為單位禁止零股、手續費與證交稅全數計入，
最後看報酬率。

- 行情：證交所 MIS 即時行情（約5秒延遲，多標的一次查詢）；日K：證交所 STOCK_DAY（上櫃標的用櫃買中心）。
- 純模擬假下單，不連任何券商下單介面。
- 每分鐘由排程喚醒跑一輪：掃描監控清單、算指標與多因子評分、依淨邊際排名選股、
  檢查雙組（A條件組/B評分組）多空進出場、持久化狀態、推送公開頁。
- 用法：engine.py run | engine.py settle | engine.py status
"""
import json, math, os, sys, time, urllib.request
from datetime import datetime, timedelta, timezone

TZ = timezone(timedelta(hours=8))
BASE = os.path.dirname(os.path.abspath(__file__))
SIM_DIR = os.path.join(os.path.dirname(BASE), "hidden_files", "sim")
os.makedirs(SIM_DIR, exist_ok=True)

CFG = {
    "version": "V2.0-1m-month",
    "symbols": ["2317", "2454", "2308", "2382", "2881", "2882", "2891", "2603",
                "2615", "2002", "1301", "2409", "3481", "2303", "2357", "3034",
                "2379", "0050", "00878", "00919", "0056", "00713"],
    "otc_symbols": [],
    "capital": 1000000,
    "period_start": "2026-12-28T09:00:00+08:00",
    "period_end": "2027-01-28T09:00:00+08:00",
    "lot_shares": 1000,
    "max_lot_value": 400000,
    "max_notional_ratio": 0.40,
    "fee_rate": 0.001425,
    "fee_discount": 0.6,
    "min_fee": 20,
    "tax_etf": 0.001,
    "tax_stock": 0.0015,
    "order_count": 1,
    "order_interval_ms": 100,
    "max_entries": 3,
    "max_positions": 1,
    "stop_loss_price": -0.006,
    "take_profit": 0.012,
    "edge_gate_mult": 1.2,
    "no_entry_after": "13:00",
    "force_close": "13:20",
    "daily_loss_stop": -15000,
    "daily_profit_stop": 20000,
    "weights": {"ema": 20, "vwap": 20, "rsi": 15, "macd": 15, "volratio": 15, "obi": 15},
    "assumptions": "真行情（證交所MIS，約5秒延遲）假下單模擬；測試期間2026-12-28 09:00至2027-01-28 09:00（台北時間）一個月，舊NT$1,000 A/B成績作廢不計；單一帳戶本金NT$1,000,000；整張1000股為單位、禁止零股（零股不可當沖）；掃描22檔流動性佳可當沖大型股與ETF，一張金額>NT$400,000者不進場，單筆名目上限約本金40%以整張數計算、同時最多1個部位、每日最多3次；手續費0.1425%×6折（元大電子單牌告假設，買賣各收、單筆最低NT$20）；證交稅個股當沖0.15%、ETF 0.1%賣出收；來回成本約0.27%~0.32%，損益兩平約0.32%，成本閘門預期波動須達兩平1.2倍（約0.38%，大型股盤中振幅可達、閘門可實際通過）；停損-0.6%（約兩平成本1.9倍）、停利+1.2%（約3.8倍，淨停利約+0.88%對淨停損約-0.92%）、每日停機虧NT$15,000（本金1.5%）/賺NT$20,000（2%）；13:00後不新進場、13:20強制平倉；做空為現股當沖先賣後買模擬，真實操作需現股當沖資格，模擬假設資格具備；VWAP自當日引擎啟動起算；成交以當下最佳買/賣價模擬，滑價=訊號價與成交價差（正值不利）如實記錄。假下單不連券商，模擬結果不代表能獲利。",
    "change_log": "V2.0-1m-month（2026-12-28）：劉泉下令全部重來——舊NT$1,000 A/B雙組與合約NT$1,000七天成績作廢封存；台股改單一帳戶NT$1,000,000整張當沖（禁止零股）、掃描22檔、手續費6折與當沖稅率全計、成本閘門1.2倍、停損-0.6%/停利+1.2%/每日停機-15,000/+20,000；測試一個月至2027-01-28 09:00，最終結算報酬率/最大回撤/勝率/總費用。",
}
ETF_PREFIX = ("00",)
# 公開頁推送節流（2026-12-23）：Cloudflare KV 免費額度每日寫入約 1,000 次，
# 台股每 20 秒推 + 合約每 5 分鐘推會在晚間耗盡、公開頁凍結。
# run3 前兩輪延後推送（檢查照跑、Space 快照照存），有進出場事件立即推，
# 第三輪必推，公開頁約每分鐘更新一次。
_DEFER_PUSH = False

def now_tw():
    return datetime.now(TZ)

def today_str():
    return now_tw().strftime("%Y%m%d")

def state_path():
    return os.path.join(SIM_DIR, f"state-{today_str()}.json")

def new_group(rule):
    return {"rule": rule, "position": None, "entries_today": 0, "realized_pnl": 0.0,
            "daily_realized_pnl": 0.0,
            "trades": [], "equity_curve": [], "halted": None}

ACCOUNT_PATH = os.path.join(SIM_DIR, "account-tw-v2.json")

def load_account():
    if os.path.exists(ACCOUNT_PATH):
        with open(ACCOUNT_PATH, encoding="utf-8") as f:
            return json.load(f)
    return {"initial": CFG["capital"], "realized_total": 0.0, "trades": [],
            "peak_equity": CFG["capital"], "max_drawdown": 0.0,
            "period": "2026-12-28 09:00 至 2027-01-28 09:00（台北時間）",
            "started_at": now_tw().isoformat()}

def save_account(acc):
    with open(ACCOUNT_PATH, "w", encoding="utf-8") as f:
        json.dump(acc, f, ensure_ascii=False, indent=1)

def new_sym_state():
    return {"vwap_pv": 0.0, "vwap_vol": 0.0, "last_cum_vol_lots": None, "vwap_since": None,
            "obi_history": [], "prev_above_vwap": None, "last_price": None, "last_scan": None,
            "series": []}

def load_state():
    p = state_path()
    st = None
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            st = json.load(f)
    if st is None:
        acc = load_account()
        ga = new_group("台股單一帳戶：評分+VWAP/四條件雙向、整張當沖")
        ga["realized_pnl"] = acc["realized_total"]
        ga["trades"] = list(acc["trades"])
        st = {"date": today_str(), "version": CFG["version"], "started_at": now_tw().isoformat(),
              "symbols_state": {}, "scan_board": [], "groups": {
                  "A": ga,
                  "B": new_group("B組已停用（V2.0 單一帳戶）")},
              "settled": False, "notes": [], "push_failures": 0}
    if st.get("version") != CFG["version"]:
        # 版本切換日：舊 state 已封存，當日以新帳本重建（不沿用舊成績）
        acc = load_account()
        ga = new_group("台股單一帳戶：評分+VWAP/四條件雙向、整張當沖")
        ga["realized_pnl"] = acc["realized_total"]; ga["trades"] = list(acc["trades"])
        st = {"date": today_str(), "version": CFG["version"], "started_at": now_tw().isoformat(),
              "symbols_state": {}, "scan_board": [], "groups": {
                  "A": ga, "B": new_group("B組已停用（V2.0 單一帳戶）")},
              "settled": False, "notes": ["V2.0 重來：舊成績作廢封存"], "push_failures": 0}
    for g in st["groups"].values():
        g.setdefault("daily_realized_pnl", 0.0)
    return st

def migrate_state(st):
    """V1.2→V1.3 狀態遷移：保留今日 A/B 損益與 B 組停機，不重置。"""
    if st.get("version") == CFG["version"] and "groups" in st:
        return st
    old_a_trades = st.get("trades", [])
    old_b = st.get("shadow70", {})
    groups = {
        "A": new_group("A組（主組）：超跌/超漲四條件多空雙向"),
        "B": new_group("B組（對照組）：評分≥70做多、≤30做空"),
    }
    groups["A"].update({"entries_today": st.get("entries_today", 0),
                        "realized_pnl": st.get("realized_pnl", 0.0),
                        "trades": old_a_trades, "equity_curve": st.get("equity_curve", []),
                        "halted": st.get("halted")})
    if st.get("position_shares"):
        groups["A"]["position"] = {"symbol": st.get("symbol", "00406A"), "side": "long",
                                   "shares": st["position_shares"], "avg_cost": st.get("position_avg_cost"),
                                   "entry_fill": st.get("position_avg_cost"), "entry_time": st.get("entry_time")}
    groups["B"].update({"entries_today": old_b.get("entries_today", 0),
                        "realized_pnl": old_b.get("realized_pnl", 0.0),
                        "trades": old_b.get("trades", []), "equity_curve": old_b.get("equity_curve", []),
                        "halted": old_b.get("halted")})
    if old_b.get("position_shares"):
        groups["B"]["position"] = {"symbol": st.get("symbol", "00406A"), "side": "long",
                                   "shares": old_b["position_shares"], "avg_cost": old_b.get("position_avg_cost"),
                                   "entry_fill": old_b.get("position_avg_cost"), "entry_time": old_b.get("entry_time")}
    sym_state = {}
    s406 = new_sym_state()
    s406.update({"vwap_pv": st.get("vwap_pv", 0.0), "vwap_vol": st.get("vwap_vol", 0.0),
                 "last_cum_vol_lots": st.get("last_cum_vol_lots"), "vwap_since": st.get("vwap_since"),
                 "obi_history": st.get("obi_history", []), "prev_above_vwap": st.get("prev_above_vwap"),
                 "last_price": st.get("last_price")})
    sym_state["00406A"] = s406
    st["groups"] = groups
    st["symbols_state"] = sym_state
    st["scan_board"] = []
    st["v13_since"] = now_tw().isoformat()
    st["notes"] = st.get("notes", []) + [
        f"{now_tw().isoformat()} V1.3 版本切換：多標的掃描雙向版上線；今日B組已停機損益{groups['B']['realized_pnl']}維持不重置，A組自切換時間起依新邏輯掃描；VWAP新標的自切換時間起算。"]
    st["version"] = CFG["version"]
    return st

def save_state(st):
    st["last_run"] = now_tw().isoformat()
    try:
        ga = st["groups"]["A"]
        acc = load_account()
        acc["realized_total"] = ga["realized_pnl"]
        acc["trades"] = ga["trades"]
        equity = CFG["capital"] + ga["realized_pnl"]
        acc["peak_equity"] = max(acc.get("peak_equity", CFG["capital"]), equity)
        acc["max_drawdown"] = min(acc.get("max_drawdown", 0.0), equity - acc["peak_equity"])
        acc["updated_at"] = now_tw().isoformat()
        save_account(acc)
    except Exception:
        pass
    mirror_legacy(st)
    with open(state_path(), "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=1)

def mirror_legacy(st):
    """把 A 組與主標的狀態鏡射到舊欄位，供既有排程/Space 推送相容。"""
    a = st["groups"]["A"]; b = st["groups"]["B"]
    board = st.get("scan_board") or []
    primary = None
    if a["position"]:
        primary = next((r for r in board if r["symbol"] == a["position"]["symbol"]), None)
    if primary is None and board:
        primary = board[0]
    if primary:
        st["symbol"] = primary["symbol"]; st["last_price"] = primary.get("price")
        st["last_score"] = primary.get("score"); st["last_factors"] = primary.get("factors")
        st["last_conds"] = primary.get("conds_long"); st["last_rsi"] = primary.get("rsi")
        st["last_obi"] = primary.get("obi"); st["last_vwap"] = primary.get("vwap")
        st["last_quote_time"] = primary.get("quote_time")
    st["position_shares"] = a["position"]["shares"] if a["position"] else 0
    st["position_avg_cost"] = a["position"]["avg_cost"] if a["position"] else None
    st["position_symbol"] = a["position"]["symbol"] if a["position"] else None
    st["position_side"] = a["position"]["side"] if a["position"] else None
    st["entries_today"] = a["entries_today"]; st["realized_pnl"] = a["realized_pnl"]
    st["trades"] = a["trades"]; st["equity_curve"] = a["equity_curve"]; st["halted"] = a["halted"]
    st["shadow70"] = {"position_shares": b["position"]["shares"] if b["position"] else 0,
                      "position_avg_cost": b["position"]["avg_cost"] if b["position"] else None,
                      "position_symbol": b["position"]["symbol"] if b["position"] else None,
                      "position_side": b["position"]["side"] if b["position"] else None,
                      "entries_today": b["entries_today"], "realized_pnl": b["realized_pnl"],
                      "trades": b["trades"], "equity_curve": b["equity_curve"], "halted": b["halted"]}

def http_json(url, referer="https://mis.twse.com.tw/stock/index.jsp"):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Referer": referer})
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read().decode("utf-8", "ignore"))

def _num(x):
    try: return float(x)
    except Exception: return None

def _levels(s):
    return [_num(v) for v in (s or "").split("_") if v not in ("", "-")]

def fetch_quotes(symbols):
    ex = "|".join(("otc_" if s in CFG["otc_symbols"] else "tse_") + s + ".tw" for s in symbols)
    url = f"https://mis.twse.com.tw/stock/api/getStockInfo.jsp?ex_ch={ex}&json=1&delay=0"
    last_err = None
    for attempt in range(3):
        try:
            data = http_json(url); break
        except Exception as e:
            last_err = e; time.sleep(2)
    else:
        raise last_err
    out = {}
    for m in data.get("msgArray") or []:
        code = m.get("c")
        if not code:
            continue
        bids, asks = _levels(m.get("b")), _levels(m.get("a"))
        price = _num(m.get("z"))
        if price is None and bids and asks:
            price = (bids[0] + asks[0]) / 2
        out[code] = {"date": m.get("d"), "time": m.get("t"), "price": price,
                     "open": _num(m.get("o")), "high": _num(m.get("h")), "low": _num(m.get("l")),
                     "prev_close": _num(m.get("y")), "cum_vol_lots": _num(m.get("v")),
                     "bids": bids, "asks": asks, "bid_vols": _levels(m.get("g")), "ask_vols": _levels(m.get("f")),
                     "name": m.get("n")}
    return out

def fetch_daily(symbol):
    cache = os.path.join(SIM_DIR, f"daily-{symbol}.json")
    if os.path.exists(cache):
        with open(cache, encoding="utf-8") as f:
            c = json.load(f)
        if c.get("fetched") == today_str() and c.get("rows"):
            return c["rows"]
    rows = []
    d = now_tw().replace(day=1)
    for _ in range(4):
        try:
            if symbol in CFG["otc_symbols"]:
                ds = d.strftime("%Y/%m/%d")
                data = http_json(f"https://www.tpex.org.tw/www/zh-tw/afterTrading/tradingStock?code={symbol}&date={ds}&response=json",
                                 referer="https://www.tpex.org.tw/")
                tables = data.get("tables") or []
                raw = tables[0].get("data", []) if tables else []
                for r in raw:
                    roc = r[0].split("/")
                    date = f"{int(roc[0])+1911:04d}{int(roc[1]):02d}{int(roc[2]):02d}"
                    rows.append({"date": date, "vol_shares": float(r[1].replace(",", "")),
                                 "open": float(r[3].replace(",", "")), "high": float(r[4].replace(",", "")),
                                 "low": float(r[5].replace(",", "")), "close": float(r[6].replace(",", ""))})
            else:
                ds = d.strftime("%Y%m%d")
                data = http_json(f"https://www.twse.com.tw/exchangeReport/STOCK_DAY?response=json&date={ds}&stockNo={symbol}")
                for r in data.get("data", []):
                    roc = r[0].split("/")
                    date = f"{int(roc[0])+1911:04d}{int(roc[1]):02d}{int(roc[2]):02d}"
                    rows.append({"date": date, "vol_shares": float(r[1].replace(",", "")),
                                 "open": float(r[3].replace(",", "")), "high": float(r[4].replace(",", "")),
                                 "low": float(r[5].replace(",", "")), "close": float(r[6].replace(",", ""))})
        except Exception:
            pass
        d = (d - timedelta(days=1)).replace(day=1)
    rows = sorted({r["date"]: r for r in rows}.values(), key=lambda r: r["date"])
    with open(cache, "w", encoding="utf-8") as f:
        json.dump({"fetched": today_str(), "rows": rows}, f, ensure_ascii=False)
    return rows

def ema_series(vals, n):
    k = 2 / (n + 1); out = [vals[0]]
    for v in vals[1:]:
        out.append(v * k + out[-1] * (1 - k))
    return out

def rsi14(closes):
    if len(closes) < 15: return None
    gains, losses = [], []
    for i in range(1, len(closes)):
        d = closes[i] - closes[i-1]
        gains.append(max(d, 0)); losses.append(max(-d, 0))
    ag = sum(gains[:14]) / 14; al = sum(losses[:14]) / 14
    for i in range(14, len(gains)):
        ag = (ag * 13 + gains[i]) / 14; al = (al * 13 + losses[i]) / 14
    if al == 0: return 100.0
    return 100 - 100 / (1 + ag / al)

def atr14(daily):
    rows = [r for r in daily if r["date"] < today_str()]
    if len(rows) < 15: return None
    trs = []
    for i in range(1, len(rows)):
        h, l, pc = rows[i]["high"], rows[i]["low"], rows[i-1]["close"]
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    atr = sum(trs[:14]) / 14
    for tr in trs[14:]:
        atr = (atr * 13 + tr) / 14
    return atr

def indicators(daily, price):
    closes = [r["close"] for r in daily if r["date"] < today_str()] + [price]
    if len(closes) < 26: return None
    mid = sum(closes[-20:]) / 20
    sd = math.sqrt(sum((c - mid) ** 2 for c in closes[-20:]) / 20)
    e12 = ema_series(closes, 12); e26 = ema_series(closes, 26)
    macd_line = [a - b for a, b in zip(e12, e26)]
    sig = ema_series(macd_line, 9)
    hist = macd_line[-1] - sig[-1]; hist_prev = macd_line[-2] - sig[-2]
    return {"bb_mid": mid, "bb_upper": mid + 2 * sd, "bb_lower": mid - 2 * sd,
            "bb_width_pct": (4 * sd / mid) if mid else None,
            "rsi": rsi14(closes), "ema12": e12[-1], "ema26": e26[-1],
            "macd_hist": hist, "macd_hist_prev": hist_prev, "atr": atr14(daily),
            "avg_daily_vol": sum(r["vol_shares"] for r in daily[-20:]) / min(20, len(daily))}

def score_factors(price, vwap, ind, vol_ratio, obi):
    f = {}
    if price > ind["ema12"] > ind["ema26"]: f["ema"] = 100
    elif price > ind["ema12"]: f["ema"] = 70
    elif price < ind["ema26"]: f["ema"] = 20
    else: f["ema"] = 45
    if vwap:
        if price > vwap * 1.003: f["vwap"] = 90
        elif price > vwap: f["vwap"] = 75
        elif price < vwap * 0.997: f["vwap"] = 15
        else: f["vwap"] = 30
    else: f["vwap"] = 50
    r = ind["rsi"]
    if r is None: f["rsi"] = 50
    elif 35 <= r <= 55: f["rsi"] = 80
    elif 30 <= r < 35: f["rsi"] = 75
    elif r < 30: f["rsi"] = 65
    elif r <= 70: f["rsi"] = 60
    else: f["rsi"] = 25
    if ind["macd_hist"] > 0 and ind["macd_hist"] > ind["macd_hist_prev"]: f["macd"] = 85
    elif ind["macd_hist"] > 0: f["macd"] = 65
    elif ind["macd_hist"] > ind["macd_hist_prev"]: f["macd"] = 45
    else: f["macd"] = 20
    if vol_ratio is None: f["volratio"] = 50
    elif vol_ratio >= 1.5: f["volratio"] = 85
    elif vol_ratio >= 1.0: f["volratio"] = 65
    elif vol_ratio >= 0.7: f["volratio"] = 45
    else: f["volratio"] = 25
    f["obi"] = max(0, min(100, (obi + 1) / 2 * 100)) if obi is not None else 50
    total = sum(f[k] * CFG["weights"][k] for k in f) / sum(CFG["weights"].values())
    return round(total, 1), f

def fee(amount):
    return max(CFG["min_fee"], round(amount * CFG["fee_rate"] * CFG["fee_discount"]))

def tax_rate(symbol):
    return CFG["tax_etf"] if symbol.startswith(ETF_PREFIX) else CFG["tax_stock"]

def affordable_lots(equity, fill):
    """整張數：單筆名目上限約權益40%，且一張金額須<=NT$400,000。"""
    if fill <= 0 or fill * CFG["lot_shares"] > CFG["max_lot_value"]:
        return 0
    budget = min(equity * CFG["max_notional_ratio"], CFG["max_lot_value"])
    lots = int(budget // (fill * CFG["lot_shares"]))
    # 現金須同時負擔名目+手續費
    while lots > 0 and lots * fill * CFG["lot_shares"] * (1 + CFG["fee_rate"] * CFG["fee_discount"]) > equity:
        lots -= 1
    return max(lots, 0)

def affordable_shares(cash, fill):
    return affordable_lots(cash, fill) * CFG["lot_shares"]

def breakeven_pct(symbol, price, shares):
    """一趟來回（一筆進場＋一筆出場，整張）損益兩平所需漲跌幅。"""
    if not price or shares < CFG["lot_shares"]:
        return None
    entry_fees = fee(price * shares)
    exit_fee = fee(price * shares)
    tax = round(price * shares * tax_rate(symbol))
    return (entry_fees + exit_fee + tax) / (price * shares)

def expected_move_pct(ind, price, q, t):
    """預期波動空間：ATR 依剩餘時間縮放、布林寬度、當日已實現振幅，取大者。"""
    mins_left = max(0, 13 * 60 + 30 - (t.hour * 60 + t.minute))
    cands = []
    if ind.get("atr") and price:
        cands.append(ind["atr"] / price * math.sqrt(mins_left / 270) if mins_left else 0.0)
    if ind.get("bb_width_pct"):
        cands.append(ind["bb_width_pct"] / 4)
    if q.get("high") and q.get("low") and price:
        cands.append((q["high"] - q["low"]) / price * 0.6)
    return max(cands) if cands else None

def scan_symbol(st, symbol, q, t):
    ss = st["symbols_state"].setdefault(symbol, new_sym_state())
    row = {"symbol": symbol, "name": q.get("name") if q else None, "quote_time": None,
           "price": None, "score": None, "status": "未取得"}
    if not q or q["date"] != today_str() or q["price"] is None:
        row["note"] = "未取得或非今日行情，不評分"
        ss["last_scan"] = row
        return row
    price = q["price"]
    row["quote_time"] = f"{q['date']} {q['time']}"
    dvol_lots = 0.0
    if ss["last_cum_vol_lots"] is None:
        ss["last_cum_vol_lots"] = q["cum_vol_lots"]; ss["vwap_since"] = t.isoformat()
    else:
        dvol_lots = max(0.0, (q["cum_vol_lots"] or 0) - ss["last_cum_vol_lots"])
        dvol = dvol_lots * 1000
        if dvol > 0:
            ss["vwap_pv"] += price * dvol; ss["vwap_vol"] += dvol
        ss["last_cum_vol_lots"] = q["cum_vol_lots"]
    vwap = ss["vwap_pv"] / ss["vwap_vol"] if ss["vwap_vol"] else None
    bv = sum(v for v in q["bid_vols"] if v); av = sum(v for v in q["ask_vols"] if v)
    obi = (bv - av) / (bv + av) if (bv + av) > 0 else None
    if obi is not None:
        ss["obi_history"] = (ss["obi_history"] + [round(obi, 4)])[-10:]
    obi_stronger = obi is not None and len(ss["obi_history"]) >= 4 and obi > ss["obi_history"][-4]
    obi_weaker = obi is not None and len(ss["obi_history"]) >= 4 and obi < ss["obi_history"][-4]
    daily = fetch_daily(symbol)
    ind = indicators(daily, price) if daily else None
    if ind is None:
        row.update({"price": price, "status": "日K資料不足", "note": "日K不足26根，不評分"})
        ss["last_scan"] = row
        return row
    mins = (t.hour * 60 + t.minute) - 540
    frac = max(mins, 1) / 270
    vol_ratio = ((q["cum_vol_lots"] or 0) * 1000) / (ind["avg_daily_vol"] * frac) if ind["avg_daily_vol"] else None
    score, factors = score_factors(price, vwap, ind, vol_ratio, obi)
    above = vwap is not None and price > vwap
    crossed_up = above and ss["prev_above_vwap"] is False
    crossed_down = (vwap is not None and price < vwap) and ss["prev_above_vwap"] is True
    conds_long = {
        "rsi_le35": ind["rsi"] is not None and ind["rsi"] <= 35,
        "near_bb_lower": price <= ind["bb_lower"] * 1.01,
        "obi_ge010_stronger": obi is not None and obi >= 0.10 and obi_stronger,
        "vwap_cross_up": bool(crossed_up),
    }
    conds_short = {
        "rsi_ge65": ind["rsi"] is not None and ind["rsi"] >= 65,
        "near_bb_upper": price >= ind["bb_upper"] * 0.99,
        "obi_le_m010_weaker": obi is not None and obi <= -0.10 and obi_weaker,
        "vwap_cross_down": bool(crossed_down),
    }
    equity = CFG["capital"] + st["groups"]["A"]["realized_pnl"]
    lots = affordable_lots(equity, price)
    shares = lots * CFG["lot_shares"]
    be = breakeven_pct(symbol, price, shares)
    exp_mv = expected_move_pct(ind, price, q, t)
    net_edge = (exp_mv - be) if (exp_mv is not None and be is not None) else None
    gate_ok = bool(exp_mv is not None and be is not None and exp_mv >= be * CFG["edge_gate_mult"] and lots >= 1)
    row.update({
        "price": price, "vwap": round(vwap, 4) if vwap else None, "score": score, "factors": factors,
        "rsi": round(ind["rsi"], 1) if ind["rsi"] is not None else None,
        "obi": round(obi, 4) if obi is not None else None,
        "conds_long": conds_long, "conds_short": conds_short,
        "long_signal": all(conds_long.values()), "short_signal": all(conds_short.values()),
        "affordable_shares": shares, "lots": lots, "lot_value": round(price * CFG["lot_shares"], 0),
        "breakeven_pct": round(be * 100, 2) if be is not None else None,
        "expected_move_pct": round(exp_mv * 100, 2) if exp_mv is not None else None,
        "net_edge_pct": round(net_edge * 100, 2) if net_edge is not None else None,
        "gate_ok": gate_ok, "status": "已掃描",
        "bids": q["bids"], "asks": q["asks"],
        "bid_vols": q["bid_vols"], "ask_vols": q["ask_vols"],
        "open": q.get("open"), "high": q.get("high"), "low": q.get("low"),
        "prev_close": q.get("prev_close"), "cum_vol_lots": q.get("cum_vol_lots"),
        "change": round(price - q["prev_close"], 4) if q.get("prev_close") else None,
        "change_pct": round((price / q["prev_close"] - 1) * 100, 2) if q.get("prev_close") else None,
        "bid1": q["bids"][0] if q["bids"] else None,
        "ask1": q["asks"][0] if q["asks"] else None,
        "vol_ratio": round(vol_ratio, 2) if vol_ratio is not None else None,
    })
    minute_key = t.strftime("%H:%M")
    series = ss.setdefault("series", [])
    point = {"t": minute_key, "price": price,
             "vwap": round(vwap, 4) if vwap else None, "vol_lots": round(dvol_lots, 1)}
    if series and series[-1]["t"] == minute_key:
        point["vol_lots"] = round(series[-1].get("vol_lots", 0) + dvol_lots, 1)
        series[-1] = point
    else:
        series.append(point)
    ss["series"] = series[-300:]
    ss["prev_above_vwap"] = above
    ss["last_price"] = price
    ss["last_scan"] = row
    return row

def group_unrealized(g, prices):
    p = g["position"]
    if not p:
        return 0.0
    price = prices.get(p["symbol"])
    if price is None:
        return 0.0
    if p["side"] == "long":
        return (price - p["avg_cost"]) * p["shares"]
    return (p["avg_cost"] - price) * p["shares"]

def enter_long(g, row, q, group_name, reason):
    fill = q["asks"][0] if q["asks"] else row["price"]
    equity = CFG["capital"] + g["realized_pnl"]
    lots = affordable_lots(equity, fill)
    if lots < 1:
        return False
    sh = lots * CFG["lot_shares"]
    amt = fill * sh; f = fee(amt)
    g["trades"].append({"time": now_tw().isoformat(),
                        "symbol": row["symbol"], "side": "buy", "direction": "long",
                        "shares": sh, "lots": lots,
                        "signal_price": row["price"], "fill_price": fill,
                        "slippage": round(fill - row["price"], 4), "fee": f, "tax": 0,
                        "amount": round(amt, 2),
                        "score": row["score"], "factors": row["factors"],
                        "net_edge_pct": row["net_edge_pct"], "expected_move_pct": row["expected_move_pct"],
                        "breakeven_pct": row["breakeven_pct"], "group": group_name,
                        "reason": reason, "order_seq": 1})
    g["position"] = {"symbol": row["symbol"], "side": "long", "shares": sh, "lots": lots,
                     "avg_cost": (amt + f) / sh, "entry_fill": fill, "entry_time": now_tw().isoformat()}
    g["entries_today"] += 1
    return True

def enter_short(g, row, q, group_name, reason):
    fill = q["bids"][0] if q["bids"] else row["price"]
    equity = CFG["capital"] + g["realized_pnl"]
    lots = affordable_lots(equity, fill)
    if lots < 1:
        return False
    sh = lots * CFG["lot_shares"]
    amt = fill * sh; f = fee(amt); tx = round(amt * tax_rate(row["symbol"]))
    g["trades"].append({"time": now_tw().isoformat(),
                        "symbol": row["symbol"], "side": "sell", "direction": "short",
                        "shares": sh, "lots": lots,
                        "signal_price": row["price"], "fill_price": fill,
                        "slippage": round(row["price"] - fill, 4), "fee": f, "tax": tx,
                        "amount": round(amt, 2),
                        "score": row["score"], "factors": row["factors"],
                        "net_edge_pct": row["net_edge_pct"], "expected_move_pct": row["expected_move_pct"],
                        "breakeven_pct": row["breakeven_pct"], "group": group_name,
                        "reason": reason + "（現股當沖放空模擬，假設資格具備）", "order_seq": 1})
    g["position"] = {"symbol": row["symbol"], "side": "short", "shares": sh, "lots": lots,
                     "avg_cost": (amt - f - tx) / sh, "entry_fill": fill, "entry_time": now_tw().isoformat()}
    g["entries_today"] += 1
    return True

def exit_position(g, row, q, reason, group_name):
    p = g["position"]
    sh = p["shares"]
    if p["side"] == "long":
        fill = q["bids"][0] if q["bids"] else row["price"]
        amt = fill * sh; f = fee(amt); tx = round(amt * tax_rate(p["symbol"]))
        pnl = amt - f - tx - p["avg_cost"] * sh
        g["trades"].append({"time": now_tw().isoformat(), "symbol": p["symbol"], "side": "sell",
                            "direction": "long", "shares": sh, "signal_price": row["price"],
                            "fill_price": fill, "slippage": round(row["price"] - fill, 4),
                            "fee": f, "tax": tx, "pnl": round(pnl, 2), "reason": reason,
                            "score": row["score"], "factors": row["factors"], "group": group_name})
    else:
        fill = q["asks"][0] if q["asks"] else row["price"]
        amt = fill * sh; f = fee(amt)
        pnl = p["avg_cost"] * sh - amt - f
        g["trades"].append({"time": now_tw().isoformat(), "symbol": p["symbol"], "side": "buy",
                            "direction": "short", "shares": sh, "signal_price": row["price"],
                            "fill_price": fill, "slippage": round(fill - row["price"], 4),
                            "fee": f, "tax": 0, "pnl": round(pnl, 2), "reason": reason,
                            "score": row["score"], "factors": row["factors"], "group": group_name})
    g["realized_pnl"] = round(g["realized_pnl"] + pnl, 2)
    g["daily_realized_pnl"] = round(g.get("daily_realized_pnl", 0.0) + pnl, 2)
    g["position"] = None
    return pnl

def pick_candidate(board, group_key):
    """單一帳戶訊號：四條件成立，或評分>=65且價在VWAP上做多 / <=35且價在VWAP下做空。
    依淨邊際排名，訊號成立且通過成本閘門者取最高。"""
    if group_key != "A":
        return None, None, []
    cands = []
    for r in board:
        if r.get("status") != "已掃描":
            continue
        side = None
        above_vwap = r.get("vwap") is not None and r["price"] > r["vwap"]
        below_vwap = r.get("vwap") is not None and r["price"] < r["vwap"]
        if r["long_signal"] or (r["score"] is not None and r["score"] >= 65 and above_vwap):
            side = "long"
        elif r["short_signal"] or (r["score"] is not None and r["score"] <= 35 and below_vwap):
            side = "short"
        if side:
            cands.append((r, side))
    cands.sort(key=lambda x: (x[0]["net_edge_pct"] if x[0]["net_edge_pct"] is not None else -999), reverse=True)
    for r, side in cands:
        if r["gate_ok"]:
            return r, side, cands
    return None, None, cands

def run_group(st, key, board, quotes, t, hm):
    g = st["groups"][key]
    if key != "A":
        g["last_decision"] = "B組已停用（V2.0 單一帳戶）"
        return g["last_decision"]
    gname = "main"
    prices = {r["symbol"]: r["price"] for r in board if r.get("price") is not None}
    total = g.get("daily_realized_pnl", 0.0) + group_unrealized(g, prices)
    if g["halted"] is None:
        if total <= CFG["daily_loss_stop"]: g["halted"] = f"每日最大虧損NT${abs(CFG['daily_loss_stop']):,}停機"
        elif total >= CFG["daily_profit_stop"]: g["halted"] = f"每日獲利目標NT${CFG['daily_profit_stop']:,}停機"
    note = ""
    if g["position"]:
        p = g["position"]
        row = next((r for r in board if r["symbol"] == p["symbol"]), None)
        q = quotes.get(p["symbol"])
        if row and row.get("price") is not None and q:
            price = row["price"]
            if p["side"] == "long":
                price_ret = price / p["entry_fill"] - 1
                cost_ret = price / p["avg_cost"] - 1
                if hm >= CFG["force_close"]:
                    exit_position(g, row, q, "13:20強制平倉", gname); note = "強制平倉"
                elif g["halted"]:
                    exit_position(g, row, q, g["halted"], gname); note = "停機平倉"
                elif price_ret <= CFG["stop_loss_price"]:
                    exit_position(g, row, q, f"價格停損{CFG['stop_loss_price']*100:.1f}%", gname); note = "價格停損"
                elif cost_ret >= CFG["take_profit"]:
                    exit_position(g, row, q, f"停利+{CFG['take_profit']*100:.1f}%", gname); note = "停利"
                elif row["score"] is not None and row["score"] < 50:
                    exit_position(g, row, q, "評分<50減碼出場", gname); note = "減碼出場"
            else:
                price_ret = p["entry_fill"] / price - 1
                cost_ret = p["avg_cost"] / price - 1
                if hm >= CFG["force_close"]:
                    exit_position(g, row, q, "13:20強制回補", gname); note = "強制回補"
                elif g["halted"]:
                    exit_position(g, row, q, g["halted"], gname); note = "停機回補"
                elif price_ret <= CFG["stop_loss_price"]:
                    exit_position(g, row, q, f"價格停損{CFG['stop_loss_price']*100:.1f}%（空單）", gname); note = "空單停損"
                elif cost_ret >= CFG["take_profit"]:
                    exit_position(g, row, q, f"停利+{CFG['take_profit']*100:.1f}%（空單）", gname); note = "空單停利"
                elif row["score"] is not None and row["score"] > 50:
                    exit_position(g, row, q, "評分>50回補出場", gname); note = "空單回補"
    elif g["halted"] is None and hm < CFG["no_entry_after"] and g["entries_today"] < CFG["max_entries"]:
        row, side, cands = pick_candidate(board, key)
        if row is not None:
            q = quotes.get(row["symbol"])
            if q:
                reason = ("超跌反彈四條件" if row["long_signal"] else "評分≥65且站上VWAP") if side == "long" else (
                    "超漲反轉四條件" if row["short_signal"] else "評分≤35且跌破VWAP")
                ok = enter_long(g, row, q, gname, reason) if side == "long" else enter_short(g, row, q, gname, reason)
                if ok:
                    note = f"{reason}進場{row['symbol']}{'做多' if side=='long' else '做空'}（淨邊際{row['net_edge_pct']}%）"
        elif cands:
            top = cands[0][0]
            note = f"有訊號但成本閘門未過（{top['symbol']}預期{top['expected_move_pct']}%<兩平{top['breakeven_pct']}%×{CFG['edge_gate_mult']}）"
    if not note:
        if g["halted"]:
            note = f"已停機（{g['halted']}），等待結算"
        elif g["position"]:
            p = g["position"]
            note = f"持有{p['symbol']}{'多' if p['side']=='long' else '空'}單{p['shares']}股，監控停損/停利"
        elif hm >= CFG["no_entry_after"]:
            note = "13:00後不開新倉，等待結算"
        elif g["entries_today"] >= CFG["max_entries"]:
            note = "今日進場次數已達上限，等待結算"
        else:
            note = "掃描中，尚無訊號通過成本閘門，等待機會"
    g["last_decision"] = note
    g["equity_curve"].append({"time": t.isoformat(), "pnl": round(g["realized_pnl"] + group_unrealized(g, prices), 2)})
    return note

def summarize_group(g):
    trades = []
    for t in g["trades"]:
        t = dict(t)
        if not t.get("symbol"):
            t["symbol"] = "00406A"  # V1.2 舊成交僅交易 00406A
        if not t.get("direction"):
            # 進場 buy=做多/sell=做空；出場 sell=平多/buy=平空
            t["direction"] = "long" if (t.get("side") == "buy") != ("pnl" in t) else "short"
        trades.append(t)
    exits = [t for t in trades if "pnl" in t]
    wins = [t for t in exits if t.get("pnl", 0) > 0]
    eq = [e["pnl"] for e in g["equity_curve"]] or [0.0]
    peak, mdd = eq[0], 0.0
    for v in eq:
        peak = max(peak, v); mdd = min(mdd, v - peak)
    total_fees = sum(t.get("fee", 0) for t in trades)
    total_tax = sum(t.get("tax", 0) for t in trades)
    slippages = [t["slippage"] for t in trades if t.get("slippage") is not None]
    return {
        "rule": g["rule"], "daily_pnl": g.get("daily_realized_pnl", 0.0),
        "cumulative_pnl": g["realized_pnl"],
        "equity": round(CFG["capital"] + g["realized_pnl"], 2),
        "return_pct": round(g["realized_pnl"] / CFG["capital"] * 100, 4),
        "entries": g["entries_today"],
        "trade_count": len(trades), "exit_count": len(exits),
        "long_entries": sum(1 for t in trades if t.get("direction") == "long" and t["side"] == "buy"
                            and "pnl" not in t and t.get("order_seq", 1) == 1),
        "short_entries": sum(1 for t in trades if t.get("direction") == "short" and t["side"] == "sell"
                             and "pnl" not in t and t.get("order_seq", 1) == 1),
        "symbols_traded": sorted({t["symbol"] for t in trades}),
        "win_rate": (len(wins) / len(exits)) if exits else None,
        "max_drawdown": round(mdd, 2), "total_fees": total_fees, "total_tax": total_tax,
        "cost_total": total_fees + total_tax,
        "cost_ratio_of_capital": round((total_fees + total_tax) / CFG["capital"], 4),
        "avg_slippage": round(sum(slippages) / len(slippages), 4) if slippages else None,
        "take_profit_success": g.get("daily_realized_pnl", 0.0) >= CFG["daily_profit_stop"],
        "halted": g["halted"], "open_position": g["position"], "trades": trades,
    }

PUSH_CFG_PATH = os.path.expanduser("~/.config/daytrade-sim/push.json")

def _group_snapshot(st, prices):
    def grp(g):
        p = g["position"]
        unreal = round(group_unrealized(g, prices), 2)
        cur = prices.get(p["symbol"]) if p else None
        ret_pct = None
        if p and cur:
            ret_pct = round(((cur / p["avg_cost"] - 1) if p["side"] == "long" else (p["avg_cost"] / cur - 1)) * 100, 2)
        be_price = None
        if p:
            sh = p["shares"]; base = p["avg_cost"] * sh
            if p["side"] == "long":
                be_price = round((base + fee(base)) / (sh * (1 - tax_rate(p["symbol"]))), 3)
            else:
                be_price = round((base - fee(base)) / sh, 3)
        tied = p["avg_cost"] * p["shares"] if (p and p["side"] == "long") else 0
        pos_value = round(cur * p["shares"], 2) if (p and cur) else 0
        orders = []
        for tr in g["trades"]:
            o = dict(tr)
            if "pnl" in tr:
                o["status"] = "已出場"
            elif p and tr.get("direction") == p["side"] and tr.get("time", "") >= (p.get("entry_time") or ""):
                o["status"] = "持有中"
            else:
                o["status"] = "已出場"
            o["order_type"] = "先買後賣" if tr.get("direction") == "long" else "先賣後買"
            orders.append(o)
        return {
            "position_shares": p["shares"] if p else 0,
            "position_avg_cost": p["avg_cost"] if p else None,
            "position_symbol": p["symbol"] if p else None,
            "position_side": p["side"] if p else None,
            "entry_fill": p["entry_fill"] if p else None,
            "entry_time": p.get("entry_time") if p else None,
            "current_price": cur, "return_pct": ret_pct, "breakeven_price": be_price,
            "entries_today": g["entries_today"], "realized_pnl": g["realized_pnl"],
            "unrealized": unreal,
            "cash_available": round(CFG["capital"] + g["realized_pnl"] - tied, 2),
            "position_value": pos_value,
            "equity": round(CFG["capital"] + g["realized_pnl"] + unreal, 2),
            "equity_curve": [{"time": e["time"], "equity": round(CFG["capital"] + e["pnl"], 2)}
                             for e in g.get("equity_curve", [])[-300:]],
            "last_decision": g.get("last_decision"),
            "halted": g["halted"], "trades": g["trades"], "orders": orders,
        }
    return grp(st["groups"]["A"]), grp(st["groups"]["B"])

def _read_ticks(n=40):
    p = os.path.join(SIM_DIR, f"ticks-{today_str()}.csv")
    if not os.path.exists(p):
        return []
    rows = []
    with open(p, encoding="utf-8") as f:
        lines = f.read().strip().splitlines()
    for line in lines[1:][-n:]:
        parts = line.split(",", 7)
        if len(parts) < 8:
            continue
        rows.append({"run_time": parts[0], "quote_time": parts[1], "price": _num(parts[2]),
                     "vwap": _num(parts[3]), "score": _num(parts[4]),
                     "position": _num(parts[5]), "realized_pnl": _num(parts[6]), "note": parts[7]})
    return rows

def _daily_candles(symbol):
    """讀既有日K快取（不發網路請求）供公開頁畫日K；無快取回空清單。"""
    try:
        with open(os.path.join(SIM_DIR, f"daily-{symbol}.json"), encoding="utf-8") as f:
            rows = json.load(f).get("rows") or []
        return [{k: r.get(k) for k in ("date", "open", "high", "low", "close", "vol_shares")}
                for r in rows[-60:]]
    except Exception:
        return []

def push_snapshot(st):
    try:
        with open(PUSH_CFG_PATH, encoding="utf-8") as f:
            cfg = json.load(f)
        url, token = cfg["url"], cfg["token"]
    except Exception:
        return
    board = st.get("scan_board") or []
    prices = {r["symbol"]: r["price"] for r in board if r.get("price") is not None}
    ga, gb = _group_snapshot(st, prices)
    primary = board[0] if board else {}
    snap = {
        "pushed_at": now_tw().isoformat(), "date": st["date"], "version": CFG["version"],
        "ui": "trading-terminal-v1",
        "symbol": primary.get("symbol"), "quote_time": primary.get("quote_time"),
        "price": primary.get("price"), "vwap": primary.get("vwap"), "score": primary.get("score"),
        "factors": primary.get("factors"), "rsi": primary.get("rsi"), "obi": primary.get("obi"),
        "conditions": primary.get("conds_long"), "conditions_short": primary.get("conds_short"),
        "scan_board": [{**{k: r.get(k) for k in ("symbol", "name", "price", "vwap", "score", "rsi", "obi",
                        "long_signal", "short_signal", "affordable_shares", "breakeven_pct",
                        "expected_move_pct", "net_edge_pct", "gate_ok", "status", "note",
                        "open", "high", "low", "prev_close", "cum_vol_lots", "change", "change_pct",
                        "bid1", "ask1", "bids", "asks", "bid_vols", "ask_vols", "vol_ratio",
                        "factors", "conds_long", "conds_short", "quote_time", "rank")},
                        "series": (st.get("symbols_state", {}).get(r["symbol"], {}) or {}).get("series", [])[-300:],
                        "daily": _daily_candles(r["symbol"])}
                       for r in board],
        "capital": CFG["capital"], "decisions": st.get("last_decisions"),
        "groupA": ga, "groupB": gb, "settled": st.get("settled", False),
        "push_failures": st.get("push_failures", 0),
    }
    settlements = {}
    import glob as _glob
    for p in sorted(_glob.glob(os.path.join(SIM_DIR, "settlement-*.json"))):
        d = os.path.basename(p)[11:19]
        if d < "20261228":
            continue
        with open(p, encoding="utf-8") as f:
            sdoc = json.load(f)
        settlements[d] = {k: sdoc.get(k) for k in ("date", "daily_pnl", "cumulative_pnl",
                          "return_pct", "entries", "trade_count", "win_rate",
                          "max_drawdown", "cost_total", "halted")}
    weekly = None
    acc = load_account()
    snap["account_summary"] = {
        "initial": CFG["capital"], "equity": ga["equity"],
        "return_pct": round((ga["equity"] / CFG["capital"] - 1) * 100, 4),
        "period": "2026-12-28 09:00 至 2027-01-28 09:00（台北時間）",
        "max_drawdown": acc.get("max_drawdown"),
        "total_fees": sum(t.get("fee", 0) for t in ga.get("trades", [])),
        "total_tax": sum(t.get("tax", 0) for t in ga.get("trades", [])),
    }
    payload = {"snapshot": snap, "log": _read_ticks(), "settlements": settlements, "weekly": weekly}
    try:
        import subprocess
        out = subprocess.run(
            ["curl", "-s", "-o", "/dev/null", "-w", "%{http_code}", "-X", "POST",
             "-H", "Content-Type: application/json", "-H", f"x-push-token: {token}",
             "-A", "daytrade-sim-engine/1.3", "--data-binary", "@-",
             url + "/api/push"],
            input=json.dumps(payload).encode(), capture_output=True, timeout=15)
        if out.stdout.decode().strip() != "200":
            raise RuntimeError(f"push http {out.stdout.decode().strip()}")
        st["push_failures"] = 0
    except Exception as e:
        st["push_failures"] = st.get("push_failures", 0) + 1
        st["notes"].append(f"{now_tw().isoformat()} 公開頁推送失敗（第{st['push_failures']}次）: {e}")
        save_state(st)

def log_tick(st, primary, note):
    p = os.path.join(SIM_DIR, f"ticks-{today_str()}.csv")
    new = not os.path.exists(p)
    with open(p, "a", encoding="utf-8") as f:
        if new: f.write("run_time,quote_time,price,vwap,score,position,realized_pnl,note\n")
        a = st["groups"]["A"]
        pos = a["position"]["shares"] if a["position"] else 0
        f.write(f"{now_tw().isoformat()},{(primary.get('quote_time') or '').split(' ')[-1] if primary else ''},{primary.get('price','') if primary else ''},{primary.get('vwap','') if primary else ''},{primary.get('score','') if primary else ''},{pos},{a['realized_pnl']},{note}\n")

def period_bounds():
    return (datetime.fromisoformat(CFG["period_start"]),
            datetime.fromisoformat(CFG["period_end"]))

def run():
    t = now_tw()
    hm = t.strftime("%H:%M")
    start, end = period_bounds()
    if t < start:
        print("before period start, skip"); return
    if t >= end:
        final_summary()
        print("period ended, final summary written"); return
    if t.weekday() >= 5 or not ("09:00" <= hm <= "13:30"):
        print("outside trading hours, skip"); return
    st = load_state()
    if st["settled"]:
        print("already settled"); return
    try:
        quotes = fetch_quotes(CFG["symbols"])
    except Exception as e:
        quotes = {}
        st["notes"].append(f"{t.isoformat()} 行情未取得: {e}")
    board = []
    for sym in CFG["symbols"]:
        board.append(scan_symbol(st, sym, quotes.get(sym), t))
    board.sort(key=lambda r: (r["net_edge_pct"] if r.get("net_edge_pct") is not None else -999), reverse=True)
    for i, r in enumerate(board):
        r["rank"] = i + 1
    st["scan_board"] = board
    scanned = [r for r in board if r.get("status") == "已掃描"]
    if not scanned:
        log_tick(st, board[0] if board else {}, "全標的未取得或資料不足，不評分不進場")
        save_state(st)
        if not _DEFER_PUSH:
            push_snapshot(st)
        print("all quotes unavailable"); return
    trades_before = sum(len(st["groups"][k].get("trades", [])) for k in ("A", "B"))
    note_a = run_group(st, "A", board, quotes, t, hm)
    note_b = run_group(st, "B", board, quotes, t, hm)
    trades_after = sum(len(st["groups"][k].get("trades", [])) for k in ("A", "B"))
    st["last_decisions"] = {"A": note_a, "B": note_b, "at": t.isoformat()}
    primary = board[0]
    scan_note = "；".join(f"{r['symbol']}評分{r['score']}淨邊際{r['net_edge_pct']}%" for r in board[:3])
    notes = [n for n in (note_a, note_b) if n]
    full_note = ("；".join(notes) + "；" if notes else "") + "掃描榜前三：" + scan_note
    log_tick(st, primary, full_note)
    save_state(st)
    if not _DEFER_PUSH or trades_after != trades_before:
        push_snapshot(st)
    print(json.dumps({"time": t.isoformat(), "version": CFG["version"],
                      "scan_board": [{k: r.get(k) for k in ("rank", "symbol", "price", "score", "rsi", "obi",
                                      "long_signal", "short_signal", "expected_move_pct", "breakeven_pct",
                                      "net_edge_pct", "gate_ok", "status")} for r in board],
                      "groupA": {"position": st["groups"]["A"]["position"], "entries": st["groups"]["A"]["entries_today"],
                                 "realized_pnl": st["groups"]["A"]["realized_pnl"], "note": note_a},
                      "groupB": {"position": st["groups"]["B"]["position"], "entries": st["groups"]["B"]["entries_today"],
                                 "realized_pnl": st["groups"]["B"]["realized_pnl"], "halted": st["groups"]["B"]["halted"], "note": note_b}},
                     ensure_ascii=False))

def settle():
    st = load_state()
    ga = summarize_group(st["groups"]["A"])
    gb = summarize_group(st["groups"]["B"])
    result = {
        "date": st["date"], "version": CFG["version"], "mode": "模擬結算（真行情假下單）",
        "assumptions": CFG["assumptions"], "change_log": CFG["change_log"],
        "capital": CFG["capital"], "symbols_scanned": CFG["symbols"],
        "period": "2026-12-28 09:00 至 2027-01-28 09:00（台北時間）",
        "daily_pnl": ga["daily_pnl"], "cumulative_pnl": ga["cumulative_pnl"],
        "equity": ga["equity"], "return_pct": ga["return_pct"], "entries": ga["entries"], "trade_count": ga["trade_count"],
        "win_rate": ga["win_rate"], "max_drawdown": ga["max_drawdown"],
        "total_fees": ga["total_fees"], "total_tax": ga["total_tax"], "cost_total": ga["cost_total"],
        "cost_ratio_of_capital": ga["cost_ratio_of_capital"], "avg_slippage": ga["avg_slippage"],
        "take_profit_success": ga["take_profit_success"], "halted": ga["halted"],
        "open_position": ga["open_position"], "trades": ga["trades"],
        "group_a": ga, "group_b": gb,
        "shadow70": gb, "notes": st["notes"], "settled_at": now_tw().isoformat(),
        "scan_board": [{k: r.get(k) for k in ("rank", "symbol", "name", "price", "score", "rsi", "obi",
                        "long_signal", "short_signal", "expected_move_pct", "breakeven_pct",
                        "net_edge_pct", "gate_ok", "status", "quote_time")} for r in st.get("scan_board", [])],
        "last_decisions": st.get("last_decisions"),
    }
    p = os.path.join(SIM_DIR, f"settlement-{st['date']}.json")
    with open(p, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=1)
    st["settled"] = True; save_state(st); push_snapshot(st)
    if now_tw() >= period_bounds()[1] or st["date"] >= "20270128":
        final_summary()
    print(json.dumps({"date": result["date"], "daily_pnl": ga["daily_pnl"],
                      "cumulative_pnl": ga["cumulative_pnl"], "equity": ga["equity"],
                      "return_pct": ga["return_pct"], "entries": ga["entries"],
                      "cost_total": ga["cost_total"]}, ensure_ascii=False))
    print("settlement:", p)


def final_summary():
    """一個月測試最終結算：報酬率、最大回撤、勝率、交易次數、總費用、平均滑價。"""
    acc = load_account()
    trades = acc.get("trades", [])
    exits = [t for t in trades if "pnl" in t]
    wins = [t for t in exits if t.get("pnl", 0) > 0]
    slips = [t["slippage"] for t in trades if t.get("slippage") is not None]
    equity = CFG["capital"] + acc["realized_total"]
    result = {
        "period": "2026-12-28 09:00 至 2027-01-28 09:00（台北時間）",
        "version": CFG["version"], "mode": "一個月測試最終結算（真行情假下單）",
        "initial": CFG["capital"], "final_equity": round(equity, 2),
        "total_pnl": round(acc["realized_total"], 2),
        "return_pct": round(acc["realized_total"] / CFG["capital"] * 100, 4),
        "max_drawdown": acc.get("max_drawdown"),
        "max_drawdown_pct": round((acc.get("max_drawdown") or 0) / CFG["capital"] * 100, 4),
        "closed_trades": len(exits), "trade_count": len(trades),
        "win_rate": len(wins) / len(exits) if exits else None,
        "total_fees": sum(t.get("fee", 0) for t in trades),
        "total_tax": sum(t.get("tax", 0) for t in trades),
        "avg_slippage": round(sum(slips) / len(slips), 4) if slips else None,
        "assumptions": CFG["assumptions"],
        "generated_at": now_tw().isoformat(),
    }
    p = os.path.join(SIM_DIR, "final-20261228-20270128.json")
    with open(p, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=1)
    print(json.dumps(result, ensure_ascii=False))
    return result

def weekly_summary():
    days = []
    for d in ("20261221", "20261222", "20261223", "20261224"):
        p = os.path.join(SIM_DIR, f"settlement-{d}.json")
        if os.path.exists(p):
            with open(p, encoding="utf-8") as f:
                days.append(json.load(f))
    def agg(key):
        gs = [day.get(key) or day.get("shadow70" if key == "group_b" else "group_a") or {} for day in days]
        exits = [t for g in gs for t in g.get("trades", []) if "pnl" in t]
        wins = [t for t in exits if t.get("pnl", 0) > 0]
        slips = [t["slippage"] for g in gs for t in g.get("trades", []) if t.get("slippage") is not None]
        return {
            "days": [{"date": day["date"], "daily_pnl": g.get("daily_pnl", 0.0), "entries": g.get("entries", 0),
                      "trade_count": g.get("trade_count", 0), "win_rate": g.get("win_rate"),
                      "cost_total": g.get("cost_total", 0), "halted": g.get("halted"),
                      "symbols_traded": g.get("symbols_traded", [])} for day, g in zip(days, gs)],
            "total_pnl": round(sum(g.get("daily_pnl", 0.0) for g in gs), 2),
            "total_trades": sum(g.get("trade_count", 0) for g in gs),
            "total_entries": sum(g.get("entries", 0) for g in gs),
            "win_rate": (len(wins) / len(exits)) if exits else None,
            "avg_slippage": round(sum(slips) / len(slips), 4) if slips else None,
            "cost_total": sum(g.get("cost_total", 0) for g in gs),
            "cost_ratio_of_capital": round(sum(g.get("cost_total", 0) for g in gs) / CFG["capital"], 4),
            "risk_triggers": [f"{day['date']}: {g['halted']}" for day, g in zip(days, gs) if g.get("halted")],
        }
    ga, gb = agg("group_a"), agg("group_b")
    weekly = {
        "period": "20261221-20261224", "version": CFG["version"], "mode": "一週模擬彙總（真行情假下單）",
        "capital": CFG["capital"], "trading_days": len(days),
        "calendar_note": "2026-12-25（週五）行憲紀念日台股休市，本週實際交易日為12-21至12-24共4天，週彙總於12-24收盤後產出。",
        "assumptions": CFG["assumptions"], "change_log": CFG["change_log"],
        "days": ga["days"], "total_pnl": ga["total_pnl"], "total_trades": ga["total_trades"],
        "total_entries": ga["total_entries"], "win_rate": ga["win_rate"], "avg_slippage": ga["avg_slippage"],
        "cost_total": ga["cost_total"], "cost_ratio_of_capital": ga["cost_ratio_of_capital"],
        "risk_triggers": ga["risk_triggers"], "group_a": ga, "group_b": gb, "shadow70": gb,
        "generated_at": now_tw().isoformat(),
    }
    p = os.path.join(SIM_DIR, "weekly-20261221-24.json")
    with open(p, "w", encoding="utf-8") as f:
        json.dump(weekly, f, ensure_ascii=False, indent=1)
    print("weekly:", p)
    print(json.dumps({"A_total_pnl": ga["total_pnl"], "B_total_pnl": gb["total_pnl"],
                      "A_cost": ga["cost_total"], "B_cost": gb["cost_total"]}, ensure_ascii=False))

def _space_payload(st):
    """組裝私人 Space engine_push 快照（每子輪一份，排程依序推送）。"""
    board = st.get("scan_board") or []
    primary = board[0] if board else {}
    a, b = st["groups"]["A"], st["groups"]["B"]
    prices = {r["symbol"]: r["price"] for r in board if r.get("price") is not None}
    def norm_trades(trades):
        out = []
        for i, t in enumerate(trades or []):
            t = dict(t)
            tm = str(t.get("time") or "")
            if len(tm) > 19:
                tm = tm[:19]
            t["time"] = tm
            if not t.get("reason"):
                t["reason"] = t.get("signal") or "模擬成交"
            if not t.get("round_no"):
                t["round_no"] = (i // 2) + 1
            if not t.get("symbol"):
                t["symbol"] = "00406A"  # V1.2 舊成交僅交易 00406A
            if not t.get("direction"):
                t["direction"] = "long"
            out.append(t)
        return out
    def grp(g):
        p = g["position"]
        return {"position_shares": p["shares"] if p else 0,
                "position_avg_cost": p["avg_cost"] if p else None,
                "position_symbol": p["symbol"] if p else None,
                "position_side": p["side"] if p else None,
                "entries_today": g["entries_today"], "realized_pnl": g["realized_pnl"],
                "halted": g["halted"], "trades": norm_trades(g["trades"])}
    ga, gb = grp(a), grp(b)
    top3 = "、".join(f"{r['symbol']}淨邊際{r['net_edge_pct']}%" if r.get("net_edge_pct") is not None
                     else f"{r['symbol']}未取得" for r in board[:3])
    def pos_txt(g):
        p = g["position"]
        return f"持倉{p['symbol']}{'做多' if p['side']=='long' else '做空'}{p['shares']}股" if p else "未進場"
    log_line = (f"{now_tw().strftime('%H:%M:%S')} 掃描榜首{top3}；A組{pos_txt(a)}、損益{a['realized_pnl']}；"
                f"B組{pos_txt(b)}、損益{b['realized_pnl']}" + (f"（{b['halted']}）" if b["halted"] else "") +
                f"（行情{(primary.get('quote_time') or '').split(' ')[-1]}，MIS約5秒延遲）")
    ga_full, gb_full = _group_snapshot(st, prices)
    for gg in (ga_full, gb_full):
        gg["trades"] = norm_trades(gg.get("trades"))
        gg["orders"] = norm_trades(gg.get("orders"))
        gg["equity_curve"] = [{"time": str(e.get("time") or "")[:19], "equity": e.get("equity")}
                              for e in gg.get("equity_curve", [])]
    watchlist = [{**{k: r.get(k) for k in ("symbol", "name", "price", "vwap", "score", "rsi", "obi",
                    "long_signal", "short_signal", "affordable_shares", "breakeven_pct",
                    "expected_move_pct", "net_edge_pct", "gate_ok", "status", "note",
                    "open", "high", "low", "prev_close", "cum_vol_lots", "change", "change_pct",
                    "bid1", "ask1", "bids", "asks", "bid_vols", "ask_vols", "vol_ratio",
                    "factors", "conds_long", "conds_short", "quote_time", "rank")},
                    "series": (st.get("symbols_state", {}).get(r["symbol"], {}) or {}).get("series", [])[-300:]}
                   for r in board]
    return {
        "run_time": now_tw().isoformat(timespec="seconds"), "quote_time": primary.get("quote_time"),
        "symbol": primary.get("symbol"), "price": primary.get("price"), "vwap": primary.get("vwap"),
        "score": primary.get("score"), "factors": primary.get("factors") or {},
        "conditions": primary.get("conds_long") or {}, "conditions_short": primary.get("conds_short") or {},
        "position_shares": ga["position_shares"], "position_avg_cost": ga["position_avg_cost"],
        "position_symbol": ga["position_symbol"], "position_side": ga["position_side"],
        "entries_today": ga["entries_today"], "realized_pnl": ga["realized_pnl"],
        "halted": ga["halted"], "status": "running",
        "scan_board": [{k: r.get(k) for k in ("rank", "symbol", "name", "price", "vwap", "score", "rsi", "obi",
                        "long_signal", "short_signal", "affordable_shares", "breakeven_pct",
                        "expected_move_pct", "net_edge_pct", "gate_ok", "status")} for r in board],
        "group_b": gb, "trades": norm_trades(a["trades"]), "log_line": log_line,
        "watchlist": watchlist,
        "decisions": ({**st["last_decisions"], "at": str(st["last_decisions"].get("at") or "")[:19]}
                      if st.get("last_decisions") else None),
        "groupA": ga_full, "groupB": gb_full, "capital": CFG["capital"],
    }

def run3():
    """每分鐘排程內做 3 輪檢查（約每 20 秒一輪）：每輪掃描/交易/推送公開頁，
    並把 Space 快照依序存入 space_payloads.json 供排程逐輪推送。"""
    global _DEFER_PUSH
    payloads = []
    for i in range(3):
        _DEFER_PUSH = i < 2
        before = (load_state() or {}).get("last_run")
        run()
        st = load_state()
        # 盤外守衛跳過時 last_run 不變：不產生 payload，避免舊狀態包裝成新快照
        if st.get("scan_board") and st.get("last_run") != before:
            payloads.append(_space_payload(st))
        if i < 2:
            time.sleep(20)
    p = os.path.join(SIM_DIR, "space_payloads.json")
    with open(p, "w", encoding="utf-8") as f:
        json.dump(payloads, f, ensure_ascii=False)
    print(json.dumps({"run3_payloads": len(payloads), "path": p}, ensure_ascii=False))

def _acquire_lock():
    """避免排程重疊時兩個引擎程序同時寫狀態檔。"""
    import fcntl
    lock_path = os.path.join(SIM_DIR, "engine.lock")
    fh = open(lock_path, "w")
    try:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return None
    return fh

if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "run"
    if cmd == "run":
        _lock = _acquire_lock()
        if _lock is None:
            print("another engine run in progress, skip")
        else:
            run()
    elif cmd == "run3":
        _lock = _acquire_lock()
        if _lock is None:
            print("another engine run in progress, skip")
        else:
            run3()
    elif cmd == "settle": settle()
    elif cmd == "final": final_summary()
    elif cmd == "self-test":
        assert fee(100000) == 86, fee(100000)  # 0.1425%*0.6=0.0855%
        assert fee(1000) == 20, "最低手續費 20"
        assert tax_rate("2317") == 0.0015 and tax_rate("0050") == 0.001
        assert affordable_lots(1000000, 100) == 4  # 一張10萬,上限40萬
        assert affordable_lots(1000000, 401) == 0  # 一張>40萬不進場
        assert affordable_lots(1000000, 250) == 1
        be = breakeven_pct("2317", 100, 4000)
        assert 0.0030 < be < 0.0035, be
        be_etf = breakeven_pct("0050", 50, 8000)
        assert 0.0025 < be_etf < 0.0030, be_etf
        acc = load_account()
        assert acc["initial"] == 1000000
        print("PASS: 整張/最低手續費20/稅率/兩平約%.3f%%(個股) %.3f%%(ETF)/本金100萬" % (be*100, be_etf*100))
    elif cmd == "status":
        st = load_state()
        out = {"date": st["date"], "version": st["version"], "settled": st["settled"], "last_run": st.get("last_run"),
               "scan_board": [{k: r.get(k) for k in ("rank", "symbol", "price", "score", "net_edge_pct", "gate_ok", "status")} for r in st.get("scan_board", [])],
               "groupA": {"position": st["groups"]["A"]["position"], "entries": st["groups"]["A"]["entries_today"],
                          "realized_pnl": st["groups"]["A"]["realized_pnl"], "halted": st["groups"]["A"]["halted"]},
               "groupB": {"position": st["groups"]["B"]["position"], "entries": st["groups"]["B"]["entries_today"],
                          "realized_pnl": st["groups"]["B"]["realized_pnl"], "halted": st["groups"]["B"]["halted"]}}
        print(json.dumps(out, ensure_ascii=False, indent=1))
