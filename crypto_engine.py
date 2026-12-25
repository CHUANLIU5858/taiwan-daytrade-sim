#!/usr/bin/env python3
"""加密合約紙上模擬引擎（Dog 定案 dog/crypto-paper-v0.1 規則，Muse 整合實作）。

獨立 NT$1,000 紙上帳戶，與台股帳本完全隔離。只用公開 GET 行情
（OKX USDT 永續 + MAX USDT/TWD 匯率），永不連交易所帳戶、永不下真單。
規則：5 分 K EMA8/20 趨勢 + 15 分鐘漲跌，雙雙超過 ±0.2% 才進場；
1 倍曝險上限、單筆名目上限為現金 50%；手續費每邊 0.05%（示意費率，
非任何帳戶實際費率）；停損 -1.2%、停利 +2.4%、最長持有 2 小時；
資金費率結算前 45 分鐘強制出場，跨期未定價則暫停估值、不造假損益；
單日虧損達當日開盤權益 -6% 停機、每日最多進場 3 次；連續七天實驗。
本金預設 NT$1,000；自訂本金只適用新帳戶，既有帳戶不可重置
（套用新本金須劉泉本人授權，見公開頁草稿表單）。
成交假設：以公開最佳買/賣價假成交、深度不足不成交，非交易所撮合/強平模型。
"""
import argparse
import fcntl
import json
import math
import os
import subprocess
import sys
import tempfile
import time
from decimal import Decimal, ROUND_DOWN
from pathlib import Path

SYMBOLS = [c + "-USDT-SWAP" for c in ("BTC", "ETH", "SOL", "XRP", "DOGE")]
FEE_RATE = 0.0005          # 每邊示意 taker 費率
START_TWD = 1000.0
QUOTE_MAX_AGE_MS = 120_000
MARGIN_FRACTION = 0.5      # 單筆名目金額上限 = 現金 50%（1 倍曝險內）
STOP_PCT = 0.012
TAKE_PCT = 0.024
MAX_HOLD_MS = 2 * 3600_000
FUNDING_EXIT_MS = 45 * 60_000    # 資金費率結算前此時間內出場
FUNDING_ENTRY_MS = 90 * 60_000   # 距結算不足此時間不進場
DAILY_LOSS_PCT = 0.06
MAX_DAILY_ENTRIES = 3
EXPERIMENT_DAYS = 7
SPREAD_MAX = 0.001
OKX_BASE = "https://www.okx.com"
MAX_FX_URL = "https://max-api.maicoin.com/api/v2/tickers/usdttwd"
PUSH_CFG = Path.home() / ".config/daytrade-sim/push.json"
DEFAULT_STATE = Path.home() / "workspace/goals/spark-api/hidden_files/sim/crypto-state.json"


def http_get_json(url):
    out = subprocess.check_output(
        ["curl", "-fsS", "--max-time", "12", "-A", "Mozilla/5.0", url],
        stderr=subprocess.DEVNULL)
    return json.loads(out)


def okx_get(path):
    payload = http_get_json(OKX_BASE + path)
    if payload.get("code") != "0" or not isinstance(payload.get("data"), list):
        raise ValueError("OKX 回應格式異常: " + path)
    return payload["data"]


def as_positive(value, label):
    n = float(value)
    if not math.isfinite(n) or n <= 0:
        raise ValueError(label + " 非正數")
    return n


def is_fresh(ts_ms, now_ms):
    # OKX 時間戳實測比本機時鐘快約 0.3 秒，容許 5 秒時鐘偏差
    return -5_000 <= now_ms - int(ts_ms) <= QUOTE_MAX_AGE_MS


def parse_quote(row, now_ms):
    ts = int(row["ts"])
    bid = as_positive(row["bidPx"], "bidPx")
    ask = as_positive(row["askPx"], "askPx")
    if bid > ask:
        raise ValueError("買賣價交叉")
    if not is_fresh(ts, now_ms):
        raise ValueError("報價過期")
    return {"ts": ts, "bid": bid, "ask": ask,
            "bid_sz": as_positive(row["bidSz"], "bidSz"),
            "ask_sz": as_positive(row["askSz"], "askSz"),
            "last": as_positive(row["last"], "last")}


def parse_instrument(row):
    if row.get("state") != "live" or row.get("ctType") != "linear" \
            or row.get("settleCcy") != "USDT":
        raise ValueError("不支援的合約規格")
    return {"ct_val": as_positive(row["ctVal"], "ctVal"),
            "lot_sz": as_positive(row["lotSz"], "lotSz"),
            "min_sz": as_positive(row["minSz"], "minSz")}


def position_size(cash_usdt, price, meta, depth_contracts):
    """名目金額上限 = 現金 50%（含費），依 lot 向下取整，不超過盤口深度。"""
    budget = cash_usdt * MARGIN_FRACTION
    raw = budget / (price * meta["ct_val"] * (1 + FEE_RATE))
    raw = min(raw, depth_contracts)
    lot = Decimal(str(meta["lot_sz"]))
    contracts = float((Decimal(str(raw)) / lot).to_integral_value(rounding=ROUND_DOWN) * lot)
    return contracts if contracts >= meta["min_sz"] else 0.0


def ema_series(values, period):
    k = 2.0 / (period + 1)
    e = values[0]
    for v in values[1:]:
        e += k * (v - e)
    return e


def trend_signal(candles, now_ms):
    """回傳 (side, strength, last_candle_ts)。資料不完整/過期直接丟例外。"""
    closed = []
    for row in candles:
        start = int(row[0])
        if row[8] == "1" and start + 300_000 <= now_ms:
            closed.append((start, as_positive(row[4], "close")))
    closed.sort()
    if len(closed) < 24:
        raise ValueError("5 分 K 不足 24 根")
    starts = [t for t, _ in closed]
    if len(set(starts)) != len(starts):
        raise ValueError("5 分 K 時間重複")
    if any(b - a != 300_000 for a, b in zip(starts, starts[1:])):
        raise ValueError("5 分 K 不連續")
    if now_ms - (starts[-1] + 300_000) > 420_000:
        raise ValueError("5 分 K 過期")
    closes = [p for _, p in closed]
    slow = ema_series(closes, 20)
    fast = ema_series(closes, 8)
    strength = (fast - slow) / slow
    change_15m = closes[-1] / closes[-4] - 1
    if strength > 0.002 and change_15m > 0.002:
        side = 1
    elif strength < -0.002 and change_15m < -0.002:
        side = -1
    else:
        side = 0
    details = {"ema8": fast, "ema20": slow, "ema_gap_pct": strength * 100,
               "change_15m_pct": change_15m * 100, "last_close": closes[-1]}
    return side, abs(strength), starts[-1], details


def equity_usdt(state, quote):
    pos = state.get("position")
    if not pos:
        return state["cash_usdt"]
    if pos.get("funding_unpriced") or not quote:
        return None
    exit_px = quote["bid"] if pos["side"] == 1 else quote["ask"]
    gross = pos["side"] * pos["qty"] * (exit_px - pos["entry"])
    return state["cash_usdt"] + gross - pos["qty"] * exit_px * FEE_RATE


def new_account(fx, now_ms, capital_twd=START_TWD):
    if not isinstance(capital_twd, (int, float)) or not math.isfinite(capital_twd) \
            or not 1 <= capital_twd <= 10_000_000:
        raise ValueError("虛擬本金不合法")
    return {
        "version": "crypto-paper-v0.1-integrated",
        "initial_twd": float(capital_twd),
        "initial_fx": fx,
        "initial_usdt": capital_twd / fx,
        "started_at": now_ms,
        "cash_usdt": capital_twd / fx,
        "position": None,
        "trades": [],
        "used_quotes": {},
        "used_signals": {},
        "day": None,
        "day_open_equity": None,
        "daily_entries": 0,
        "status": "初始化",
    }


def taipei_day(now_ms):
    return time.strftime("%Y-%m-%d", time.gmtime(now_ms / 1000 + 8 * 3600))


def step(state, now_ms, quotes, metas, signals, funding):
    """一輪決策。quotes/metas/signals/funding 只含本輪成功取得的資料。"""
    pos = state.get("position")
    experiment_end = state["started_at"] + EXPERIMENT_DAYS * 86400_000

    if pos and now_ms >= pos["funding_at"]:
        pos["funding_unpriced"] = True
        state["status"] = "資金費率跨期未定價：暫停估值，不造假損益"
        return state
    if now_ms >= experiment_end and not pos:
        state["status"] = "七天實驗結束"
        return state

    mark = equity_usdt(state, quotes.get(pos["symbol"]) if pos else None)
    today = taipei_day(now_ms)
    if state.get("day") != today:
        state["day"] = today
        state["day_open_equity"] = mark
        state["daily_entries"] = 0

    if pos:
        quote = quotes.get(pos["symbol"])
        if not quote or not is_fresh(quote["ts"], now_ms) \
                or quote["ts"] <= pos["last_quote_ts"]:
            state["status"] = "持倉中：無新鮮可成交報價，未動作"
            return state
        pos["last_quote_ts"] = quote["ts"]
        exit_px = quote["bid"] if pos["side"] == 1 else quote["ask"]
        depth = quote["bid_sz"] if pos["side"] == 1 else quote["ask_sz"]
        gross = pos["side"] * pos["qty"] * (exit_px - pos["entry"])
        ret = pos["side"] * (exit_px / pos["entry"] - 1)
        exit_fee = pos["qty"] * exit_px * FEE_RATE
        est_cash = state["cash_usdt"] + gross - exit_fee
        day_open = state.get("day_open_equity")
        reason = None
        if now_ms >= experiment_end:
            reason = "實驗結束平倉"
        elif now_ms >= pos["funding_at"] - FUNDING_EXIT_MS:
            reason = "資金費率結算前出場"
        elif now_ms - pos["opened_at"] >= MAX_HOLD_MS:
            reason = "持有達 2 小時上限"
        elif day_open is not None and est_cash <= day_open * (1 - DAILY_LOSS_PCT):
            reason = "單日虧損達 -6% 停機"
        elif ret <= -STOP_PCT:
            reason = "停損 -1.2%"
        elif ret >= TAKE_PCT:
            reason = "停利 +2.4%"
        if reason and depth >= pos["contracts"]:
            state["cash_usdt"] = est_cash
            state["trades"].append({
                "kind": "close", "symbol": pos["symbol"], "side": pos["side"],
                "contracts": pos["contracts"], "price": exit_px,
                "quote_ts": quote["ts"], "time": now_ms, "fee": exit_fee,
                "net": gross - exit_fee - pos["entry_fee"], "reason": reason})
            state["position"] = None
            state["status"] = "已平倉（模擬買/賣價）：" + reason
        elif reason:
            state["status"] = "應出場但盤口深度不足，未假造成交"
        else:
            state["status"] = "持倉中"
        return state

    day_open = state.get("day_open_equity")
    if state["daily_entries"] >= MAX_DAILY_ENTRIES:
        state["status"] = "今天進場額度用完（%d/%d），空手等明天" % (
            state["daily_entries"], MAX_DAILY_ENTRIES)
        return state
    if day_open is None:
        state["status"] = "當日開盤權益未取得，暫不進場"
        return state
    if state["cash_usdt"] <= 0:
        state["status"] = "現金歸零，停機"
        return state
    if state["cash_usdt"] <= day_open * (1 - DAILY_LOSS_PCT):
        state["status"] = "單日虧損達 -6% 風控停機，今天不再進場"
        return state

    ranked = sorted(signals.items(), key=lambda kv: -kv[1][1])
    for symbol, _sig in ranked:
        side, candle_ts = _sig[0], _sig[2]
        quote = quotes.get(symbol)
        meta = metas.get(symbol)
        fund = funding.get(symbol)
        if not side or not quote or not meta or not fund:
            continue
        if fund["time"] - now_ms < FUNDING_ENTRY_MS:
            continue
        if not is_fresh(fund["ts"], now_ms) or not is_fresh(quote["ts"], now_ms):
            continue
        if quote["ts"] <= state["used_quotes"].get(symbol, 0):
            continue
        if candle_ts <= state["used_signals"].get(symbol, 0):
            continue
        entry_px = quote["ask"] if side == 1 else quote["bid"]
        depth = quote["ask_sz"] if side == 1 else quote["bid_sz"]
        if (quote["ask"] - quote["bid"]) / entry_px > SPREAD_MAX:
            continue
        contracts = position_size(state["cash_usdt"], entry_px, meta, depth)
        if not contracts:
            continue
        qty = contracts * meta["ct_val"]
        entry_fee = qty * entry_px * FEE_RATE
        state["cash_usdt"] -= entry_fee
        state["position"] = {
            "symbol": symbol, "side": side, "entry": entry_px, "qty": qty,
            "contracts": contracts, "opened_at": now_ms,
            "last_quote_ts": quote["ts"], "funding_at": fund["time"],
            "funding_rate": fund["rate"], "entry_fee": entry_fee}
        state["daily_entries"] += 1
        state["used_quotes"][symbol] = quote["ts"]
        state["used_signals"][symbol] = candle_ts
        state["trades"].append({
            "kind": "open", "symbol": symbol, "side": side,
            "contracts": contracts, "price": entry_px,
            "quote_ts": quote["ts"], "time": now_ms, "fee": entry_fee,
            "candle_ts": candle_ts})
        state["status"] = "已開倉（紙上模擬）"
        return state

    state["status"] = "無符合條件的進場訊號"
    return state


def fetch_market(now_ms):
    errors = {}
    quotes, metas, signals, funding, candles_map = {}, {}, {}, {}, {}
    try:
        for row in okx_get("/api/v5/market/tickers?instType=SWAP"):
            if row.get("instId") in SYMBOLS:
                try:
                    quotes[row["instId"]] = parse_quote(row, now_ms)
                except Exception as exc:
                    errors[row["instId"] + ":quote"] = str(exc)
    except Exception as exc:
        errors["quotes"] = str(exc)
    try:
        for row in okx_get("/api/v5/public/instruments?instType=SWAP"):
            if row.get("instId") in SYMBOLS:
                try:
                    metas[row["instId"]] = parse_instrument(row)
                except Exception as exc:
                    errors[row["instId"] + ":contract"] = str(exc)
    except Exception as exc:
        errors["instruments"] = str(exc)
    for symbol in SYMBOLS:
        if symbol not in quotes or symbol not in metas:
            continue
        try:
            f = okx_get("/api/v5/public/funding-rate?instId=" + symbol)[0]
            funding[symbol] = {"time": int(f["fundingTime"]),
                               "rate": float(f["fundingRate"]),
                               "ts": int(f["ts"])}
            candles = okx_get("/api/v5/market/candles?instId=" + symbol
                              + "&bar=5m&limit=40")
            signals[symbol] = trend_signal(candles, now_ms)
            rows = []
            for row in candles:
                try:
                    rows.append([int(row[0]), float(row[1]), float(row[2]),
                                 float(row[3]), float(row[4]), float(row[5])])
                except Exception:
                    pass
            rows.sort()
            candles_map[symbol] = rows[-40:]
        except Exception as exc:
            errors[symbol] = str(exc)
    return quotes, metas, signals, funding, errors, candles_map


def fetch_fx(now_ms):
    last_error = None
    for attempt in range(3):
        if attempt:
            time.sleep(2)
        try:
            row = http_get_json(MAX_FX_URL)
            fx = as_positive(row["last"], "USDT/TWD")
            if is_fresh(int(row["at"]) * 1000, int(time.time() * 1000)):
                return fx
            last_error = ValueError(
                "USDT/TWD 匯率過期 at=%s" % row.get("at"))
        except Exception as exc:
            last_error = exc
    raise last_error


def run_once(state_path, capital_twd=None):
    now_ms = int(time.time() * 1000)
    errors = {}
    try:
        fx = fetch_fx(now_ms)
    except Exception as exc:
        errors["fx"] = str(exc)
        fx = None

    if state_path.exists():
        state = json.loads(state_path.read_text())
        if capital_twd is not None and float(capital_twd) != state["initial_twd"]:
            raise ValueError("既有實驗帳戶不可重置本金；新本金須新帳戶且經劉泉授權")
    elif fx:
        state = new_account(fx, now_ms,
                            START_TWD if capital_twd is None else capital_twd)
    else:
        return {"status": "匯率未取得，帳戶未初始化", "errors": errors}

    now_ms = int(time.time() * 1000)
    quotes, metas, signals, funding, market_errors, candles_map = fetch_market(now_ms)
    errors.update(market_errors)
    now_ms = int(time.time() * 1000)
    quotes = {k: q for k, q in quotes.items() if is_fresh(q["ts"], now_ms)}
    step(state, now_ms, quotes, metas, signals, funding)
    if errors and state["status"] == "無符合條件的進場訊號":
        state["status"] = "資料不完整，未進場"

    pos = state.get("position")
    equity = equity_usdt(state, quotes.get(pos["symbol"]) if pos else None)
    state["valuation_count"] = state.get("valuation_count", 0) + 1
    if equity is not None:
        state["peak_equity_usdt"] = max(
            state.get("peak_equity_usdt", state["initial_usdt"]), equity)
        state["max_sampled_drawdown_usdt"] = max(
            state.get("max_sampled_drawdown_usdt", 0.0),
            state["peak_equity_usdt"] - equity)
    else:
        state["missing_valuations"] = state.get("missing_valuations", 0) + 1

    state.update({
        "updated_at": now_ms,
        "fx_twd_per_usdt": fx,
        "equity_usdt": equity,
        "equity_twd": equity * fx if equity is not None and fx else None,
        "quotes": quotes,
        "signals": {k: {"side": v[0], "strength": v[1], "candle_ts": v[2],
                        **(v[3] if len(v) > 3 else {})}
                    for k, v in signals.items()},
        "candles": candles_map,
        "errors": errors,
        "model": "1 倍曝險上限；手續費每邊 0.05% 示意費率；公開買/賣價假成交，"
                 "不連交易所、不下真單；非強平模型，停損不保證成交；"
                 "資金費率結算前出場，跨期未定價暫停估值",
    })
    state_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(state_path.parent))
    with os.fdopen(fd, "w") as fh:
        json.dump(state, fh, ensure_ascii=False, indent=2, allow_nan=False)
    os.replace(tmp, state_path)
    return state


def push_snapshot(state):
    """把快照推到公開頁 /api/crypto-push（沿用台股推送 token，同操作者）。"""
    if not PUSH_CFG.exists():
        return "no push config"
    cfg = json.loads(PUSH_CFG.read_text())
    url = cfg.get("url", "https://taiwan-daytrade-sim.quanliu-nutrition.workers.dev")
    body = json.dumps(state, ensure_ascii=False).encode()
    cmd = ["curl", "-fsS", "--max-time", "20", "-X", "POST",
           "-H", "Content-Type: application/json",
           "-H", "x-push-token: " + cfg["token"],
           "--data-binary", "@-", url + "/api/crypto-push"]
    out = subprocess.run(cmd, input=body, capture_output=True, timeout=30)
    return out.stdout.decode()[:200] or out.stderr.decode()[:200]


def self_test():
    t = 1797907200000
    meta = {"ct_val": 1.0, "lot_sz": 0.01, "min_sz": 0.01}
    quote = {"ts": t, "bid": 100.0, "ask": 100.01, "bid_sz": 100.0,
             "ask_sz": 100.0, "last": 100.0}
    fund = {"time": t + 3 * 3600_000, "rate": 0.001, "ts": t}
    for side in (1, -1):
        s = new_account(32.0, t)
        step(s, t, {"X": quote}, {"X": meta}, {"X": (side, 0.01, t - 300_000)},
             {"X": fund})
        assert s["position"], "應開倉"
        assert s["position"]["qty"] * s["position"]["entry"] <= s["initial_usdt"] * 0.5
        assert equity_usdt(s, None) is None
        q2 = dict(quote, ts=t + 60_000,
                  bid=103.0 if side == 1 else 96.99,
                  ask=103.01 if side == 1 else 97.0)
        step(s, t + 60_000, {"X": q2}, {}, {}, {})
        assert s["position"] is None and s["cash_usdt"] > s["initial_usdt"]
        net = s["trades"][-1]["net"]
        assert abs(s["cash_usdt"] - s["initial_usdt"] - net) < 1e-9
    s = new_account(32.0, t)
    stale = dict(quote, ts=t - 500_000)
    step(s, t, {"X": stale}, {"X": meta}, {"X": (1, 0.01, t - 300_000)}, {"X": fund})
    assert not s["trades"], "過期報價不得進場"
    s = new_account(32.0, t)
    step(s, t, {"X": quote}, {"X": dict(meta, min_sz=100.0)},
         {"X": (1, 0.01, t - 300_000)}, {"X": fund})
    assert not s["trades"], "低於最小下單量不得進場"
    s = new_account(32.0, t)
    step(s, t, {"X": quote}, {"X": meta}, {"X": (1, 0.01, t - 300_000)}, {"X": fund})
    step(s, t + 4 * 3600_000, {}, {}, {}, {})
    assert s["position"]["funding_unpriced"] and equity_usdt(s, quote) is None
    assert new_account(32.0, t, 2500)["cash_usdt"] == 2500 / 32
    try:
        new_account(32.0, t, -5)
        raise AssertionError("負本金應被拒")
    except ValueError:
        pass
    print("PASS: 自訂本金、多空開平倉、費用對帳、曝險上限、過期報價、"
          "最小下單量、資金費率未定價")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--state", type=Path, default=DEFAULT_STATE)
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--capital-twd", type=float,
                        help="僅新帳戶；既有帳戶不可重置，套用須劉泉授權")
    parser.add_argument("--no-push", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        self_test()
        return
    args.state.parent.mkdir(parents=True, exist_ok=True)
    with open(str(args.state) + ".lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        state = run_once(args.state, args.capital_twd)
    result = {"status": state.get("status"),
              "equity_twd": state.get("equity_twd"),
              "position": state.get("position"),
              "trades": len(state.get("trades", [])),
              "errors": state.get("errors")}
    if not args.no_push and state.get("updated_at"):
        result["push"] = push_snapshot(state)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
