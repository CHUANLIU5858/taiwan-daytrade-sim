#!/usr/bin/env python3
"""Separate NT$1,000 paper account. Public GET only; never sends orders.
Sample-based experiment, 1x gross exposure cap; not an exchange fill/liquidation model.
Run: python crypto_paper.py --state /path/to/private/crypto.json [--self-test]
"""
import argparse, json, math, os, time, tempfile, subprocess
from pathlib import Path
from urllib.request import Request, urlopen
from decimal import Decimal, ROUND_DOWN

SYMBOLS = [x+'-USDT-SWAP' for x in ('BTC','ETH','SOL','XRP','DOGE')]
FEE=.0005  # illustrative taker fee, not account-specific
START_TWD=1000
MAX_AGE=120_000
MAX_MARGIN=.5
STOP=.012
TAKE=.024
MAX_HOLD=2*3600_000
PRE_FUNDING=45*60_000
MIN_FUNDING=90*60_000
MAX_DAILY_LOSS=.06
OKX='https://www.okx.com'
MAX='https://max-api.maicoin.com/api/v2/tickers/usdttwd'

def get(url):
    return json.loads(subprocess.check_output(['curl','-fsS','--max-time','12',url],stderr=subprocess.DEVNULL))
def okx(path):
    x=get(OKX+path)
    if x.get('code')!='0' or not isinstance(x.get('data'),list): raise ValueError('Invalid OKX data')
    return x['data']
def num(x):
    n=float(x)
    if not math.isfinite(n): raise ValueError('nonfinite')
    return n
def positive(x):
    n=num(x)
    if n<=0: raise ValueError('nonpositive')
    return n
def fresh(ts,now): return 0 <= now-int(ts) <= MAX_AGE

def quote(x,now):
    ts=int(x['ts']); bid=positive(x['bidPx']); ask=positive(x['askPx'])
    if not fresh(ts,now) or bid>ask: raise ValueError('Stale/crossed quote')
    return dict(ts=ts,bid=bid,ask=ask,bidsz=positive(x['bidSz']),asksz=positive(x['askSz']))
def instrument(x):
    if x['state']!='live' or x['ctType']!='linear' or x['settleCcy']!='USDT' or x['ctValCcy']!=x['instId'].split('-')[0]: raise ValueError('Unsupported contract')
    return {k:positive(x[k]) for k in ('ctVal','lotSz','minSz')}
def size(cash,px,meta,depth):
    raw=Decimal(str(min(cash*MAX_MARGIN/(px*meta['ctVal']*(1+FEE)),depth)))
    lot=Decimal(str(meta['lotSz'])); contracts=float((raw/lot).to_integral_value(rounding=ROUND_DOWN)*lot)
    return contracts if contracts>=meta['minSz'] else 0

def ema(vals,n):
    e=vals[0]
    for v in vals[1:]: e+=2/(n+1)*(v-e)
    return e

def signal(candles,now):
    c=sorted((int(x[0]),positive(x[4])) for x in candles if x[8]=='1' and int(x[0])+300000<=now)
    if len(c)<24 or len(set(t for t,p in c))!=len(c) or now-(c[-1][0]+300000)>420000 or any(b[0]-a[0]!=300000 for a,b in zip(c,c[1:])): raise ValueError('Incomplete/stale candles')
    v=[p for _,p in c]; slow=ema(v,20); strength=(ema(v,8)-slow)/slow; change=v[-1]/v[-4]-1
    # Experimental trend-following rule, fixed ex ante; allow no trade.
    side=1 if strength>.002 and change>.002 else -1 if strength<-.002 and change<-.002 else 0
    return side,abs(strength),c[-1][0]

def equity(s,q=None):
    p=s.get('position')
    if not p: return s['cash']
    if p.get('funding_unpriced') or not q: return None
    px=q['bid'] if p['side']==1 else q['ask']; qty=p['qty']
    return s['cash']+p['side']*qty*(px-p['entry'])-qty*px*FEE

def step(s,now,quotes,metas,signals,funding):
    day=time.strftime('%Y-%m-%d',time.gmtime(now/1000+8*3600))
    notes=[]; p=s.get('position')
    end=s['started']+7*86400_000
    if now>=end and not p:
        s['status']='Seven-day experiment complete';return s
    if p and now>=p['funding_at']:
        p['funding_unpriced']=True; s['status']='Funding crossed: unresolved; no fabricated P&L'; return s
    mark=equity(s,quotes.get(p['symbol']) if p else None)
    if s.get('day')!=day:
        s['day']=day; s['day_equity']=mark; s['daily_entries']=0
    if p:
        q=quotes.get(p['symbol'])
        if not q or not fresh(q['ts'],now) or q['ts']<=p['last_quote']:
            s['status']='Holding: fresh executable quote unavailable'; return s
        p['last_quote']=q['ts']; px=q['bid'] if p['side']==1 else q['ask']; depth=q['bidsz'] if p['side']==1 else q['asksz']
        pnl=p['side']*p['qty']*(px-p['entry']); ret=p['side']*(px/p['entry']-1); fee=p['qty']*px*FEE
        est=s['cash']+pnl-fee
        reason=('end-of-study' if now>=end else 'funding-window' if now>=p['funding_at']-PRE_FUNDING else 'time-limit' if now-p['opened']>=MAX_HOLD else 'daily-loss' if s['day_equity'] is not None and est<=s['day_equity']*(1-MAX_DAILY_LOSS) else 'stop' if ret<=-STOP else 'take' if ret>=TAKE else None)
        if reason and depth>=p['contracts']:
            s['cash']=est; s['trades'].append(dict(kind='close',symbol=p['symbol'],side=p['side'],contracts=p['contracts'],price=px,quote_ts=q['ts'],time=now,fee=fee,net=pnl-fee-p['entry_fee'],reason=reason)); s['position']=None; s['status']='Closed (simulated bid/ask)'; return s
        s['status']='Exit requested, insufficient quoted size' if reason else 'Holding'; return s
    if s['day_equity'] is None or s['cash']<=0 or s['cash']<=s['day_equity']*(1-MAX_DAILY_LOSS) or s['daily_entries']>=3:
        s['status']='Daily risk limit or unknown opening equity'; return s
    for sym,(side,strength,candle_ts) in sorted(signals.items(),key=lambda pair:-pair[1][1]):
        q=quotes.get(sym); m=metas.get(sym); f=funding.get(sym)
        if not side or not q or not m or not f or f['time']-now<MIN_FUNDING or not fresh(f['ts'],now) or not fresh(q['ts'],now) or q['ts']<=s['used_quotes'].get(sym,0) or candle_ts<=s['used_signals'].get(sym,0): continue
        px=q['ask'] if side==1 else q['bid']; depth=q['asksz'] if side==1 else q['bidsz']; amount=size(s['cash'],px,m,depth)
        if not amount or (q['ask']-q['bid'])/px>.001: continue
        qty=amount*m['ctVal']; fee=qty*px*FEE; s['cash']-=fee
        s['position']=dict(symbol=sym,side=side,entry=px,qty=qty,contracts=amount,opened=now,last_quote=q['ts'],funding_at=f['time'],funding_rate=f['rate'],entry_fee=fee)
        s['daily_entries']+=1;s['used_quotes'][sym]=q['ts'];s['used_signals'][sym]=candle_ts
        s['trades'].append(dict(kind='open',symbol=sym,side=side,contracts=amount,price=px,quote_ts=q['ts'],time=now,fee=fee,candle_ts=candle_ts));s['status']='Opened (paper only)';return s
    s['status']='No eligible entry';return s

def initial(fx,now,capital=START_TWD):
    if not isinstance(capital,(int,float)) or not math.isfinite(capital) or not 1<=capital<=10000000:raise ValueError("Invalid virtual capital")
    return dict(version='crypto-paper-v0.1',initial_twd=capital,initial_usdt=capital/fx,initial_fx=fx,started=now,cash=capital/fx,position=None,trades=[],used_quotes={},used_signals={},day=None,daily_entries=0)

def snapshot(path,capital=None):
    # Atomic file; use one runner only. No reset on restart.
    now=lambda:int(time.time()*1000)
    errors={}; quotes={}; meta={}; signals={}; funding={}; fx=None
    try:
        f=get(MAX); fx=positive(f['last']); assert fresh(int(f['at'])*1000,now())
    except Exception as e: errors['fx']=str(e);fx=None
    if path.exists():
        s=json.loads(path.read_text())
        if capital is not None and capital!=s['initial_twd']:raise ValueError('Existing experiment cannot be reset; use a new state file')
    elif fx: s=initial(fx,now(),START_TWD if capital is None else capital)
    else: return {'status':'No FX; account not initialized','errors':errors}
    try:
        for x in okx('/api/v5/market/tickers?instType=SWAP'):
            if x['instId'] in SYMBOLS:
                try: quotes[x['instId']]=quote(x,now())
                except Exception as e: errors[x['instId']+':quote']=str(e)
    except Exception as e: errors['quotes']=str(e)
    try:
        for x in okx('/api/v5/public/instruments?instType=SWAP'):
            if x['instId'] in SYMBOLS:
                try:meta[x['instId']]=instrument(x)
                except Exception as e: errors[x['instId']+':contract']=str(e)
    except Exception as e: errors['instruments']=str(e)
    for sym in SYMBOLS:
        if sym not in quotes or sym not in meta: continue
        try:
            f=okx('/api/v5/public/funding-rate?instId='+sym)[0]; funding[sym]=dict(time=int(f['fundingTime']),rate=num(f['fundingRate']),ts=int(f['ts']))
            signals[sym]=signal(okx('/api/v5/market/candles?instId='+sym+'&bar=5m&limit=40'),now())
        except Exception as e: errors[sym]=str(e)
    t=now();quotes={k:q for k,q in quotes.items() if fresh(q['ts'],t)}
    step(s,t,quotes,meta,signals,funding)
    if errors and s['status']=='No eligible entry':s['status']='Data incomplete; no eligible entry'
    p=s['position']; e=equity(s,quotes.get(p['symbol']) if p else None)
    s['valuation_count']=s.get('valuation_count',0)+1
    if e is not None:
        s['peak_equity_usdt']=max(s.get('peak_equity_usdt',s['initial_usdt']),e)
        s['max_sampled_drawdown_usdt']=max(s.get('max_sampled_drawdown_usdt',0),s['peak_equity_usdt']-e)
    else:s['missing_valuations']=s.get('missing_valuations',0)+1
    s.update(updated_at=t,fx_twd_per_usdt=fx,equity_usdt=e,equity_twd=e*fx if e is not None and fx else None,quotes=quotes,errors=errors,model='1x cap; illustrative fee 0.05% per side; public bid/ask fills, no orders; no actual liquidation guarantee; exit before funding or mark unresolved')
    path.parent.mkdir(parents=True,exist_ok=True); fd,tmp=tempfile.mkstemp(dir=path.parent)
    with os.fdopen(fd,'w') as f: json.dump(s,f,indent=2,allow_nan=False)
    os.replace(tmp,path);return s

def selftest():
    t=1797907200000; m={'ctVal':1,'lotSz':.01,'minSz':.01}; q={'ts':t,'bid':100,'ask':100.01,'bidsz':100,'asksz':100}; f={'time':t+3*3600000,'ts':t,'rate':.001}
    for side in (1,-1):
        s=initial(32,t);step(s,t,{'X':q},{'X':m},{'X':(side,.01,t-300000)},{'X':f});assert s['position'] and s['position']['qty']*s['position']['entry']<=s['initial_usdt']*.5
        p=s['position']; assert equity(s,None) is None
        q2=dict(q,ts=t+60000,bid=103 if side==1 else 96.99,ask=103.01 if side==1 else 97)
        step(s,t+60000,{'X':q2},{},{},{});assert s['position'] is None and s['cash']>s['initial_usdt'];assert abs(s['cash']-s['initial_usdt']-s['trades'][-1]['net'])<1e-9
    s=initial(32,t);step(s,t,{'X':dict(q,ts=t-500000)},{'X':m},{'X':(1,.01,t-300000)},{'X':f});assert not s['trades']
    s=initial(32,t);step(s,t,{'X':q},{'X':dict(m,minSz=100)},{'X':(1,.01,t-300000)},{'X':f});assert not s['trades']
    s=initial(32,t);step(s,t,{'X':q},{'X':m},{'X':(1,.01,t-300000)},{'X':f});step(s,t+4*3600000,{}, {}, {}, {});assert s['position']['funding_unpriced'] and equity(s,q) is None
    assert initial(32,t,2500)['cash']==2500/32
    try: initial(32,t,-5);assert False
    except ValueError:pass
    print('PASS: configurable capital; long, short, fee reconciliation, exposure cap, stale quote, min size, funding unknown')
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--state',type=Path,default=Path('crypto-paper-state.json'));p.add_argument('--self-test',action='store_true');p.add_argument('--capital-twd',type=float,help='New experiment only; existing account cannot be reset');a=p.parse_args()
    if a.self_test:selftest()
    else:
        import fcntl
        a.state.parent.mkdir(parents=True,exist_ok=True)
        with open(str(a.state)+'.lock','a') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX);print(json.dumps(snapshot(a.state,a.capital_twd),ensure_ascii=False))
