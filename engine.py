#!/usr/bin/env python3
"""台股當沖真行情假下單模擬引擎（Muse 雲端主機盤中自動運行）

- 行情：證交所 MIS 即時行情（約5秒延遲）；日K：證交所 STOCK_DAY。
- 純模擬假下單，不連任何券商下單介面。
- 每分鐘由排程喚醒跑一輪：抓行情、算指標與多因子評分、檢查進出場、持久化狀態。
- 用法：engine.py run | engine.py settle | engine.py status
"""
import json, math, os, sys, time, urllib.request
from datetime import datetime, timedelta, timezone

TZ = timezone(timedelta(hours=8))
BASE = os.path.dirname(os.path.abspath(__file__))
SIM_DIR = os.path.join(os.path.dirname(BASE), "hidden_files", "sim")
os.makedirs(SIM_DIR, exist_ok=True)

CFG = {
    "version": "V1.2-1000-dual",
    "symbol": "00406A",
    "capital": 1000,
    "fee_rate": 0.001425,
    "fee_discount": 1.0,
    "min_fee": 20,
    "tax_etf": 0.001,
    "tax_stock": 0.003,
    "order_count": 2,
    "order_interval_ms": 100,
    "max_entries": 3,
    "stop_loss": -0.015,
    "take_profit": 0.05,
    "no_entry_after": "13:00",
    "force_close": "13:20",
    "daily_loss_stop": -60,
    "daily_profit_stop": 100,
    "weights": {"ema": 20, "vwap": 20, "rsi": 15, "macd": 15, "volratio": 15, "obi": 15},
    "assumptions": "真行情（證交所MIS，約5秒延遲）假下單模擬；本金NT$1,000、標的00406A；假設前一日以收盤價建倉「可負擔股數」等值部位（小額無法建1,000股整股，此為與原規格的必要偏離，模擬假設）；部位以預留成本後可負擔股數為準、分二筆進場記錄；手續費0.1425%×1.0、最低20元（二筆買入各收最低20元，一趟來回成本約61元、占本金6.1%，損益兩平需漲約+6.37%），ETF證交稅0.1%、零股不減半；停利+5.0%/停損-1.5%（原+1.2%/-0.8%在最低手續費下數學上必虧，故調整）；VWAP自引擎啟動/重置時間起算，非全日；成交以當下最佳買/賣價模擬。雙組對照：A組（主組）超跌反彈四條件齊備才進場；B組（對照組）多因子評分≥70進場，出場、成本、風控與A組相同。兩組皆為假下單模擬，不連券商。",
    "change_log": "V1.1-1000（2026-12-21）：劉泉指示本金改NT$1,000、連續跑一週看能賺多少。標的0050→00406A（0050股價約92元僅可買10股，成本占比更差）；部位改可負擔股數；停利+1.2%→+5.0%、停損-0.8%→-1.5%（最低手續費20元×2對小額部位約4.2%，原停利數學上必虧）；每日停機-600/+1000→-60/+100；建倉改前一交易日收盤價自動抓取之可負擔股數等值部位（偏離原1,000股整股規格，明示）。訊號邏輯不變。 V1.2-1000-dual（2026-12-21 10:10）：加入B組對照（評分≥70進場，與A組同成本同出場同風控），A組規則不變；一週彙總改於2026-12-24（週四）產出，因2026-12-25行憲紀念日台股休市，本週實際交易日為12-21至12-24共4天。",
}
ETF_PREFIX = ("00",)  # 00開頭視為ETF（0050、00406A等）

def now_tw():
    return datetime.now(TZ)

def today_str():
    return now_tw().strftime("%Y%m%d")

def state_path():
    return os.path.join(SIM_DIR, f"state-{today_str()}.json")

def load_state():
    p = state_path()
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    return {
        "date": today_str(), "symbol": CFG["symbol"], "version": CFG["version"],
        "started_at": now_tw().isoformat(), "base_shares": None, "base_cost": None,
        "vwap_since": None, "vwap_pv": 0.0, "vwap_vol": 0.0, "last_cum_vol_lots": None,
        "last_price": None, "prev_above_vwap": None, "obi_history": [],
        "position_shares": 0, "position_avg_cost": None, "entry_time": None,
        "entries_today": 0, "realized_pnl": 0.0, "trades": [], "equity_curve": [],
        "shadow70": new_shadow(),
        "halted": None, "last_run": None, "last_quote_time": None, "last_score": None,
        "last_factors": None, "settled": False, "notes": [],
    }

def save_state(st):
    st["last_run"] = now_tw().isoformat()
    with open(state_path(), "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=1)

def http_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Referer": "https://mis.twse.com.tw/stock/index.jsp"})
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read().decode("utf-8", "ignore"))

def fetch_quote(symbol):
    ex = "tse" if not symbol.endswith("A") or symbol.startswith("00") else "tse"
    url = f"https://mis.twse.com.tw/stock/api/getStockInfo.jsp?ex_ch={ex}_{symbol}.tw&json=1&delay=0"
    last_err = None
    for attempt in range(3):
        try:
            data = http_json(url)
            break
        except Exception as e:
            last_err = e
            time.sleep(2)
    else:
        raise last_err
    arr = data.get("msgArray") or []
    if not arr:
        return None
    m = arr[0]
    def num(x):
        try: return float(x)
        except Exception: return None
    def levels(s):
        return [num(v) for v in (s or "").split("_") if v not in ("", "-")]
    price = num(m.get("z"))
    if price is None:
        price = num((m.get("trade") or {}).get("z"))
    bids, asks = levels(m.get("b")), levels(m.get("a"))
    bid_vols, ask_vols = levels(m.get("g")), levels(m.get("f"))
    if price is None and bids and asks:
        price = (bids[0] + asks[0]) / 2
    return {
        "date": m.get("d"), "time": m.get("t"), "price": price,
        "open": num(m.get("o")), "high": num(m.get("h")), "low": num(m.get("l")),
        "prev_close": num(m.get("y")), "cum_vol_lots": num(m.get("v")),
        "bids": bids, "asks": asks, "bid_vols": bid_vols, "ask_vols": ask_vols,
        "name": m.get("n"),
    }

def fetch_daily(symbol):
    cache = os.path.join(SIM_DIR, f"daily-{symbol}.json")
    if os.path.exists(cache):
        with open(cache, encoding="utf-8") as f:
            c = json.load(f)
        if c.get("fetched") == today_str():
            return c["rows"]
    rows = []
    d = now_tw().replace(day=1)
    for _ in range(4):
        ds = d.strftime("%Y%m%d")
        try:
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
            "rsi": rsi14(closes), "ema12": e12[-1], "ema26": e26[-1],
            "macd_hist": hist, "macd_hist_prev": hist_prev,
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

def affordable_shares(cash, fill):
    """預留二筆最低手續費後可負擔股數（盡量買滿）。"""
    budget = cash - CFG["min_fee"] * CFG["order_count"]
    if budget <= 0 or fill <= 0:
        return 0
    return int(budget // fill)

def do_buy(st, q, score, factors, conds):
    sig_price = q["price"]
    fill = q["asks"][0] if q["asks"] else sig_price
    cash = CFG["capital"] + st["realized_pnl"]
    sh = affordable_shares(cash, fill)
    if sh < 10:
        st["notes"].append(f"{now_tw().isoformat()} 可負擔股數{sh}<10，跳過進場")
        return False
    t0 = now_tw()
    total_cost = 0.0
    first = sh // 2
    splits = [first, sh - first]
    for i, part in enumerate(splits):
        amt = fill * part; f = fee(amt)
        total_cost += amt + f
        st["trades"].append({
            "time": (t0 + timedelta(milliseconds=CFG["order_interval_ms"] * i)).isoformat(),
            "side": "buy", "shares": part, "signal_price": sig_price,
            "fill_price": fill, "slippage": round(fill - sig_price, 4), "fee": f, "tax": 0,
            "score": score, "factors": factors, "conditions": conds, "order_seq": i + 1,
        })
    st["position_shares"] = sh
    st["position_avg_cost"] = total_cost / sh
    st["entry_time"] = t0.isoformat()
    st["entries_today"] += 1
    return True

def do_sell(st, q, reason, score, factors):
    sig_price = q["price"]
    fill = q["bids"][0] if q["bids"] else sig_price
    sh = st["position_shares"]
    amt = fill * sh; f = fee(amt); tx = round(amt * tax_rate(st["symbol"]))
    pnl = amt - f - tx - st["position_avg_cost"] * sh
    st["trades"].append({
        "time": now_tw().isoformat(), "side": "sell", "shares": sh,
        "signal_price": sig_price, "fill_price": fill, "slippage": round(sig_price - fill, 4),
        "fee": f, "tax": tx, "pnl": round(pnl, 2), "reason": reason,
        "score": score, "factors": factors,
    })
    st["realized_pnl"] = round(st["realized_pnl"] + pnl, 2)
    st["position_shares"] = 0; st["position_avg_cost"] = None; st["entry_time"] = None
    return pnl

def unrealized(st, price):
    if st["position_shares"] and price:
        return (price - st["position_avg_cost"]) * st["position_shares"]
    return 0.0

def new_shadow():
    """B組對照：評分≥70進場，與A組同成本同出場同風控，獨立記帳。"""
    return {"started_at": now_tw().isoformat(), "position_shares": 0, "position_avg_cost": None,
            "entry_time": None, "entries_today": 0, "realized_pnl": 0.0, "trades": [],
            "equity_curve": [], "halted": None}

def shadow_buy(sh, q, score, factors):
    sig_price = q["price"]
    fill = q["asks"][0] if q["asks"] else sig_price
    cash = CFG["capital"] + sh["realized_pnl"]
    shares = affordable_shares(cash, fill)
    if shares < 10:
        return False
    t0 = now_tw()
    total_cost = 0.0
    first = shares // 2
    for i, part in enumerate([first, shares - first]):
        amt = fill * part; f = fee(amt)
        total_cost += amt + f
        sh["trades"].append({
            "time": (t0 + timedelta(milliseconds=CFG["order_interval_ms"] * i)).isoformat(),
            "side": "buy", "shares": part, "signal_price": sig_price,
            "fill_price": fill, "slippage": round(fill - sig_price, 4), "fee": f, "tax": 0,
            "score": score, "factors": factors, "group": "B-score70", "order_seq": i + 1,
        })
    sh["position_shares"] = shares
    sh["position_avg_cost"] = total_cost / shares
    sh["entry_time"] = t0.isoformat()
    sh["entries_today"] += 1
    return True

def shadow_sell(sh, q, reason, score, factors, symbol):
    sig_price = q["price"]
    fill = q["bids"][0] if q["bids"] else sig_price
    shares = sh["position_shares"]
    amt = fill * shares; f = fee(amt); tx = round(amt * tax_rate(symbol))
    pnl = amt - f - tx - sh["position_avg_cost"] * shares
    sh["trades"].append({
        "time": now_tw().isoformat(), "side": "sell", "shares": shares,
        "signal_price": sig_price, "fill_price": fill, "slippage": round(sig_price - fill, 4),
        "fee": f, "tax": tx, "pnl": round(pnl, 2), "reason": reason,
        "score": score, "factors": factors, "group": "B-score70",
    })
    sh["realized_pnl"] = round(sh["realized_pnl"] + pnl, 2)
    sh["position_shares"] = 0; sh["position_avg_cost"] = None; sh["entry_time"] = None
    return pnl

def shadow_unrealized(sh, price):
    if sh["position_shares"] and price:
        return (price - sh["position_avg_cost"]) * sh["position_shares"]
    return 0.0

def summarize_group(trades, equity_curve, realized_pnl, entries, halted):
    sells = [t for t in trades if t["side"] == "sell"]
    wins = [t for t in sells if t.get("pnl", 0) > 0]
    eq = [e["pnl"] for e in equity_curve] or [0.0]
    peak, mdd = eq[0], 0.0
    for v in eq:
        peak = max(peak, v); mdd = min(mdd, v - peak)
    total_fees = sum(t.get("fee", 0) for t in trades)
    total_tax = sum(t.get("tax", 0) for t in trades)
    slippages = [t["slippage"] for t in trades if t.get("slippage") is not None]
    return {
        "daily_pnl": realized_pnl, "entries": entries, "trade_count": len(trades),
        "sell_count": len(sells), "win_rate": (len(wins) / len(sells)) if sells else None,
        "max_drawdown": round(mdd, 2), "total_fees": total_fees, "total_tax": total_tax,
        "cost_total": total_fees + total_tax,
        "cost_ratio_of_capital": round((total_fees + total_tax) / CFG["capital"], 4),
        "avg_slippage": round(sum(slippages) / len(slippages), 4) if slippages else None,
        "take_profit_success": realized_pnl >= CFG["daily_profit_stop"], "halted": halted,
        "trades": trades,
    }

PUSH_CFG_PATH = os.path.expanduser("~/.config/daytrade-sim/push.json")

def _group_snapshot(st, price):
    sh = st.get("shadow70", {})
    def grp(g, un):
        return {
            "position_shares": g.get("position_shares", 0),
            "position_avg_cost": g.get("position_avg_cost"),
            "entries_today": g.get("entries_today", 0),
            "realized_pnl": g.get("realized_pnl", 0.0),
            "unrealized": round(un, 2),
            "halted": g.get("halted"),
            "trades": g.get("trades", []),
        }
    return grp(st, unrealized(st, price)), grp(sh, shadow_unrealized(sh, price))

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
        def num(x):
            try: return float(x)
            except Exception: return None
        rows.append({"run_time": parts[0], "quote_time": parts[1], "price": num(parts[2]),
                     "vwap": num(parts[3]), "score": num(parts[4]),
                     "position": num(parts[5]), "realized_pnl": num(parts[6]), "note": parts[7]})
    return rows

def push_snapshot(st, settlement=None):
    """把引擎狀態推送到公開頁（Cloudflare Worker）。失敗只計數、不影響引擎。"""
    try:
        with open(PUSH_CFG_PATH, encoding="utf-8") as f:
            cfg = json.load(f)
        url, token = cfg["url"], cfg["token"]
    except Exception:
        return
    price = st.get("last_price")
    ga, gb = _group_snapshot(st, price)
    snap = {
        "pushed_at": now_tw().isoformat(), "date": st["date"], "symbol": st["symbol"],
        "version": CFG["version"], "quote_time": st.get("last_quote_time"),
        "price": price, "vwap": st.get("last_vwap"), "score": st.get("last_score"),
        "factors": st.get("last_factors"), "rsi": st.get("last_rsi"), "obi": st.get("last_obi"),
        "conditions": st.get("last_conds"), "groupA": ga, "groupB": gb,
        "settled": st.get("settled", False), "push_failures": st.get("push_failures", 0),
    }
    settlements = {}
    for d in ("20261221", "20261222", "20261223", "20261224"):
        p = os.path.join(SIM_DIR, f"settlement-{d}.json")
        if os.path.exists(p):
            with open(p, encoding="utf-8") as f:
                s = json.load(f)
            settlements[d] = {k: s.get(k) for k in ("date", "daily_pnl", "entries", "trade_count",
                              "win_rate", "max_drawdown", "cost_total", "halted", "take_profit_success")}
            settlements[d]["shadow70"] = {k: s.get("shadow70", {}).get(k) for k in
                                          ("daily_pnl", "entries", "trade_count", "win_rate", "cost_total", "halted")}
    weekly = None
    wp = os.path.join(SIM_DIR, "weekly-20261221-24.json")
    if os.path.exists(wp):
        with open(wp, encoding="utf-8") as f:
            weekly = json.load(f)
    payload = {"snapshot": snap, "log": _read_ticks(), "settlements": settlements, "weekly": weekly}
    try:
        import subprocess
        out = subprocess.run(
            ["curl", "-s", "-o", "/dev/null", "-w", "%{http_code}", "-X", "POST",
             "-H", "Content-Type: application/json", "-H", f"x-push-token: {token}",
             "-A", "daytrade-sim-engine/1.0", "--data-binary", "@-",
             url + "/api/push"],
            input=json.dumps(payload).encode(), capture_output=True, timeout=15)
        if out.stdout.decode().strip() != "200":
            raise RuntimeError(f"push http {out.stdout.decode().strip()}")
        st["push_failures"] = 0
    except Exception as e:
        st["push_failures"] = st.get("push_failures", 0) + 1
        st["notes"].append(f"{now_tw().isoformat()} 公開頁推送失敗（第{st['push_failures']}次）: {e}")
        save_state(st)

def log_tick(st, q, score, note):
    p = os.path.join(SIM_DIR, f"ticks-{today_str()}.csv")
    new = not os.path.exists(p)
    with open(p, "a", encoding="utf-8") as f:
        if new: f.write("run_time,quote_time,price,vwap,score,position,realized_pnl,note\n")
        vwap = st["vwap_pv"] / st["vwap_vol"] if st["vwap_vol"] else ""
        f.write(f"{now_tw().isoformat()},{q.get('time','') if q else ''},{q.get('price','') if q else ''},{vwap},{score if score is not None else ''},{st['position_shares']},{st['realized_pnl']},{note}\n")

def run():
    t = now_tw()
    hm = t.strftime("%H:%M")
    if t.weekday() >= 5 or not ("09:00" <= hm <= "13:30"):
        print("outside trading hours, skip"); return
    st = load_state()
    if st["settled"]:
        print("already settled"); return
    try:
        q = fetch_quote(st["symbol"])
    except Exception as e:
        q = None; st["notes"].append(f"{t.isoformat()} 行情未取得: {e}")
    if not q or q["date"] != today_str() or q["price"] is None:
        log_tick(st, q, None, "未取得或非今日行情，不評分不進場")
        save_state(st); push_snapshot(st); print("quote unavailable or stale"); return
    st["last_quote_time"] = f"{q['date']} {q['time']}"
    price = q["price"]
    # VWAP 累積（自啟動起算）
    if st["last_cum_vol_lots"] is None:
        st["last_cum_vol_lots"] = q["cum_vol_lots"]; st["vwap_since"] = t.isoformat()
    else:
        dvol = max(0.0, (q["cum_vol_lots"] or 0) - st["last_cum_vol_lots"]) * 1000
        if dvol > 0:
            st["vwap_pv"] += price * dvol; st["vwap_vol"] += dvol
        st["last_cum_vol_lots"] = q["cum_vol_lots"]
    vwap = st["vwap_pv"] / st["vwap_vol"] if st["vwap_vol"] else None
    # OBI
    bv = sum(v for v in q["bid_vols"] if v); av = sum(v for v in q["ask_vols"] if v)
    obi = (bv - av) / (bv + av) if (bv + av) > 0 else None
    if obi is not None:
        st["obi_history"] = (st["obi_history"] + [round(obi, 4)])[-10:]
    obi_stronger = obi is not None and len(st["obi_history"]) >= 4 and obi > st["obi_history"][-4]
    # 指標與評分
    daily = fetch_daily(st["symbol"])
    # 建倉假設：前一交易日收盤價、可負擔股數等值部位（模擬假設）
    if st.get("base_cost") is None and daily:
        prev_rows = [r for r in daily if r["date"] < today_str()]
        if prev_rows:
            st["base_cost"] = prev_rows[-1]["close"]
            st["base_shares"] = affordable_shares(CFG["capital"], st["base_cost"])
            st["notes"].append(f"{t.isoformat()} 建倉假設：前一交易日{prev_rows[-1]['date']}收盤{st['base_cost']}，可負擔{st['base_shares']}股等值部位（模擬假設）")
    ind = indicators(daily, price) if daily else None
    if ind is None:
        log_tick(st, q, None, "日K資料不足，不評分")
        save_state(st); push_snapshot(st); print("daily insufficient"); return
    mins = (t.hour * 60 + t.minute) - 540
    frac = max(mins, 1) / 270
    vol_ratio = ((q["cum_vol_lots"] or 0) * 1000) / (ind["avg_daily_vol"] * frac) if ind["avg_daily_vol"] else None
    score, factors = score_factors(price, vwap, ind, vol_ratio, obi)
    st["last_score"] = score; st["last_factors"] = factors
    above_vwap = vwap is not None and price > vwap
    crossed_up = above_vwap and st["prev_above_vwap"] is False
    conds = {
        "rsi_le35": ind["rsi"] is not None and ind["rsi"] <= 35,
        "near_bb_lower": price <= ind["bb_lower"] * 1.01,
        "obi_ge010_stronger": obi is not None and obi >= 0.10 and obi_stronger,
        "vwap_cross_up": bool(crossed_up),
    }
    st["last_conds"] = conds
    st["last_rsi"] = round(ind["rsi"], 1) if ind["rsi"] is not None else None
    st["last_obi"] = round(obi, 4) if obi is not None else None
    st["last_vwap"] = round(vwap, 4) if vwap else None
    note = ""
    total_pnl = st["realized_pnl"] + unrealized(st, price)
    # 風控：每日停機
    if st["halted"] is None:
        if total_pnl <= CFG["daily_loss_stop"]: st["halted"] = f"每日最大虧損{abs(CFG['daily_loss_stop'])}停機"
        elif total_pnl >= CFG["daily_profit_stop"]: st["halted"] = f"獲利目標{CFG['daily_profit_stop']}停機（今日停利條件成功）"
    # 出場
    if st["position_shares"] > 0:
        ret = price / st["position_avg_cost"] - 1
        if hm >= CFG["force_close"]:
            do_sell(st, q, "13:20強制平倉", score, factors); note = "強制平倉"
        elif st["halted"]:
            do_sell(st, q, st["halted"], score, factors); note = "停機平倉"
        elif ret <= CFG["stop_loss"]:
            do_sell(st, q, f"停損{CFG['stop_loss']*100:.1f}%", score, factors); note = "停損"
        elif ret >= CFG["take_profit"]:
            do_sell(st, q, f"停利+{CFG['take_profit']*100:.1f}%", score, factors); note = "停利"
        elif score < 50:
            do_sell(st, q, "評分<50減碼出場", score, factors); note = "減碼"
    # 進場（A組：超跌反彈四條件齊備）
    elif (st["halted"] is None and hm < CFG["no_entry_after"]
          and st["entries_today"] < CFG["max_entries"] and all(conds.values())):
        do_buy(st, q, score, factors, conds); note = "A組超跌反彈四條件進場"
    # B組對照：評分≥70進場，出場/成本/風控與A組相同，獨立記帳
    sh = st.setdefault("shadow70", new_shadow())
    sh_note = ""
    sh_total = sh["realized_pnl"] + shadow_unrealized(sh, price)
    if sh["halted"] is None:
        if sh_total <= CFG["daily_loss_stop"]: sh["halted"] = f"每日最大虧損{abs(CFG['daily_loss_stop'])}停機"
        elif sh_total >= CFG["daily_profit_stop"]: sh["halted"] = f"獲利目標{CFG['daily_profit_stop']}停機（今日停利條件成功）"
    if sh["position_shares"] > 0:
        sh_ret = price / sh["position_avg_cost"] - 1
        if hm >= CFG["force_close"]:
            shadow_sell(sh, q, "13:20強制平倉", score, factors, st["symbol"]); sh_note = "B組強制平倉"
        elif sh["halted"]:
            shadow_sell(sh, q, sh["halted"], score, factors, st["symbol"]); sh_note = "B組停機平倉"
        elif sh_ret <= CFG["stop_loss"]:
            shadow_sell(sh, q, f"停損{CFG['stop_loss']*100:.1f}%", score, factors, st["symbol"]); sh_note = "B組停損"
        elif sh_ret >= CFG["take_profit"]:
            shadow_sell(sh, q, f"停利+{CFG['take_profit']*100:.1f}%", score, factors, st["symbol"]); sh_note = "B組停利"
        elif score < 50:
            shadow_sell(sh, q, "評分<50減碼出場", score, factors, st["symbol"]); sh_note = "B組減碼出場"
    elif (sh["halted"] is None and hm < CFG["no_entry_after"]
          and sh["entries_today"] < CFG["max_entries"] and score >= 70):
        if shadow_buy(sh, q, score, factors):
            sh_note = "B組評分≥70進場"
    sh["equity_curve"].append({"time": t.isoformat(), "pnl": round(sh["realized_pnl"] + shadow_unrealized(sh, price), 2)})
    st["prev_above_vwap"] = above_vwap
    st["last_price"] = price
    st["equity_curve"].append({"time": t.isoformat(), "pnl": round(st["realized_pnl"] + unrealized(st, price), 2)})
    base_note = note or f"conds={conds}"
    full_note = base_note + (f"；{sh_note}" if sh_note else f"；B組持倉{sh['position_shares']}")
    log_tick(st, q, score, full_note)
    save_state(st)
    push_snapshot(st)
    print(json.dumps({"time": t.isoformat(), "quote_time": st["last_quote_time"], "price": price,
                      "vwap": round(vwap, 3) if vwap else None, "score": score, "factors": factors,
                      "rsi": round(ind["rsi"], 1) if ind["rsi"] else None, "obi": round(obi, 3) if obi is not None else None,
                      "conds": conds, "position": st["position_shares"], "note": note,
                      "shadow70": {"position": sh["position_shares"], "entries": sh["entries_today"],
                                   "realized_pnl": sh["realized_pnl"], "note": sh_note}}, ensure_ascii=False))

def settle():
    st = load_state()
    sells = [t for t in st["trades"] if t["side"] == "sell"]
    wins = [t for t in sells if t.get("pnl", 0) > 0]
    eq = [e["pnl"] for e in st["equity_curve"]] or [0.0]
    peak, mdd = eq[0], 0.0
    for v in eq:
        peak = max(peak, v); mdd = min(mdd, v - peak)
    total_fees = sum(t.get("fee", 0) for t in st["trades"])
    total_tax = sum(t.get("tax", 0) for t in st["trades"])
    slippages = [t["slippage"] for t in st["trades"] if t.get("slippage") is not None]
    result = {
        "date": st["date"], "symbol": st["symbol"], "version": CFG["version"],
        "mode": "模擬結算（真行情假下單）",
        "assumptions": CFG["assumptions"], "change_log": CFG["change_log"],
        "vwap_since": st["vwap_since"],
        "capital": CFG["capital"], "base_shares": st.get("base_shares"), "base_cost": st.get("base_cost"),
        "daily_pnl": st["realized_pnl"], "entries": st["entries_today"],
        "trade_count": len(st["trades"]), "sell_count": len(sells),
        "win_rate": (len(wins) / len(sells)) if sells else None,
        "max_drawdown": round(mdd, 2),
        "total_fees": total_fees, "total_tax": total_tax,
        "cost_total": total_fees + total_tax,
        "cost_ratio_of_capital": round((total_fees + total_tax) / CFG["capital"], 4),
        "avg_slippage": round(sum(slippages) / len(slippages), 4) if slippages else None,
        "take_profit_success": st["realized_pnl"] >= CFG["daily_profit_stop"],
        "halted": st["halted"], "open_position": st["position_shares"],
        "trades": st["trades"], "notes": st["notes"],
        "group_a_rule": "A組（主組）：超跌反彈四條件齊備才進場",
        "shadow70": dict(
            {"rule": "B組（對照組）：多因子評分≥70進場，出場/成本/風控與A組相同，獨立記帳",
             "open_position": st.get("shadow70", {}).get("position_shares", 0)},
            **summarize_group(st.get("shadow70", {}).get("trades", []),
                              st.get("shadow70", {}).get("equity_curve", []),
                              st.get("shadow70", {}).get("realized_pnl", 0.0),
                              st.get("shadow70", {}).get("entries_today", 0),
                              st.get("shadow70", {}).get("halted"))),
        "settled_at": now_tw().isoformat(),
    }
    p = os.path.join(SIM_DIR, f"settlement-{st['date']}.json")
    with open(p, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=1)
    st["settled"] = True; save_state(st); push_snapshot(st, settlement=result)
    print(json.dumps({k: result[k] for k in ("date", "daily_pnl", "entries", "trade_count", "win_rate", "max_drawdown", "cost_total", "take_profit_success", "halted")}, ensure_ascii=False))
    print("settlement:", p)
    print(json.dumps({"shadow70_pnl": result["shadow70"]["daily_pnl"],
                      "shadow70_entries": result["shadow70"]["entries"],
                      "shadow70_cost_total": result["shadow70"]["cost_total"]}, ensure_ascii=False))
    if st["date"] == "20261224":
        weekly_summary()

def weekly_summary():
    days = []
    for d in ("20261221", "20261222", "20261223", "20261224"):
        p = os.path.join(SIM_DIR, f"settlement-{d}.json")
        if os.path.exists(p):
            with open(p, encoding="utf-8") as f:
                days.append(json.load(f))
    sells = [t for day in days for t in day["trades"] if t["side"] == "sell"]
    wins = [t for t in sells if t.get("pnl", 0) > 0]
    slippages = [t["slippage"] for day in days for t in day["trades"] if t.get("slippage") is not None]
    sh_days = [day.get("shadow70", {}) for day in days]
    sh_sells = [t for sd in sh_days for t in sd.get("trades", []) if t["side"] == "sell"]
    sh_wins = [t for t in sh_sells if t.get("pnl", 0) > 0]
    sh_slippages = [t["slippage"] for sd in sh_days for t in sd.get("trades", []) if t.get("slippage") is not None]
    weekly = {
        "period": "20261221-20261224", "symbol": CFG["symbol"], "version": CFG["version"],
        "mode": "一週模擬彙總（真行情假下單）", "capital": CFG["capital"],
        "trading_days": len(days),
        "calendar_note": "2026-12-25（週五）行憲紀念日台股休市，本週實際交易日為12-21至12-24共4天，週彙總於12-24收盤後產出。",
        "assumptions": CFG["assumptions"], "change_log": CFG["change_log"],
        "days": [{k: day[k] for k in ("date", "daily_pnl", "entries", "trade_count", "win_rate", "max_drawdown", "cost_total", "halted", "take_profit_success")} for day in days],
        "shadow70": {
            "rule": "B組（對照組）：多因子評分≥70進場，出場/成本/風控與A組相同",
            "days": [{"date": day["date"], "daily_pnl": sd.get("daily_pnl", 0.0), "entries": sd.get("entries", 0),
                      "trade_count": sd.get("trade_count", 0), "win_rate": sd.get("win_rate"),
                      "cost_total": sd.get("cost_total", 0), "halted": sd.get("halted")}
                     for day, sd in zip(days, sh_days)],
            "total_pnl": round(sum(sd.get("daily_pnl", 0.0) for sd in sh_days), 2),
            "total_trades": sum(sd.get("trade_count", 0) for sd in sh_days),
            "total_entries": sum(sd.get("entries", 0) for sd in sh_days),
            "win_rate": (len(sh_wins) / len(sh_sells)) if sh_sells else None,
            "avg_slippage": round(sum(sh_slippages) / len(sh_slippages), 4) if sh_slippages else None,
            "cost_total": sum(sd.get("cost_total", 0) for sd in sh_days),
            "cost_ratio_of_capital": round(sum(sd.get("cost_total", 0) for sd in sh_days) / CFG["capital"], 4),
            "risk_triggers": [f"{day['date']}: {sd['halted']}" for day, sd in zip(days, sh_days) if sd.get("halted")],
        },
        "total_pnl": round(sum(day["daily_pnl"] for day in days), 2),
        "total_trades": sum(day["trade_count"] for day in days),
        "total_entries": sum(day["entries"] for day in days),
        "win_rate": (len(wins) / len(sells)) if sells else None,
        "avg_slippage": round(sum(slippages) / len(slippages), 4) if slippages else None,
        "total_fees": sum(day["total_fees"] for day in days),
        "total_tax": sum(day["total_tax"] for day in days),
        "cost_total": sum(day["cost_total"] for day in days),
        "cost_ratio_of_capital": round(sum(day["cost_total"] for day in days) / CFG["capital"], 4),
        "risk_triggers": [f"{day['date']}: {day['halted']}" for day in days if day.get("halted")],
        "generated_at": now_tw().isoformat(),
    }
    p = os.path.join(SIM_DIR, "weekly-20261221-24.json")
    with open(p, "w", encoding="utf-8") as f:
        json.dump(weekly, f, ensure_ascii=False, indent=1)
    print("weekly:", p)
    print(json.dumps({k: weekly[k] for k in ("total_pnl", "total_trades", "win_rate", "cost_total", "cost_ratio_of_capital")}, ensure_ascii=False))

if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "run"
    if cmd == "run": run()
    elif cmd == "settle": settle()
    elif cmd == "status":
        st = load_state()
        out = {k: st.get(k) for k in ("date", "started_at", "vwap_since", "last_quote_time", "last_price", "last_score", "position_shares", "entries_today", "realized_pnl", "halted", "settled", "last_run")}
        sh = st.get("shadow70", {})
        out["shadow70"] = {k: sh.get(k) for k in ("position_shares", "entries_today", "realized_pnl", "halted")}
        print(json.dumps(out, ensure_ascii=False, indent=1))
