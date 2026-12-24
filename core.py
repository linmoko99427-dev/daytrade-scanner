"""核心日內動能掃描器（日圓、那斯達克、ETH），每 5 分鐘一次。
規則和回測一致：
- 每天開盤前算各商品的「暫停條件」（過去 20 天單邊趨勢日比例偏高就整天不做）
- 日圓：Williams 突破（台灣 13:00 掛單）、前日高低突破、倫敦區間突破、紐約開盤區間突破
- 那斯達克：紐約 8:00 開盤區間突破（30 分、60 分）、倫敦開盤區間突破後回踩
- ETH：噪音區間動能（台灣 23:30 檢查一次，只做順日線方向）
訊號成立就推播完整進出場建議，並自動追蹤結果（模擬交易紀錄）。
時間都以紐約時間計算；一個交易日從紐約 17:00 開始。"""
import os, sys, json, time, math, datetime as dt, urllib.request
import numpy as np, pandas as pd

ROOT = os.path.dirname(os.path.abspath(__file__))
DOCS = os.path.join(ROOT, "docs")
CSTATE = os.path.join(ROOT, "core_state.json")
CJOURNAL = os.path.join(DOCS, "core_journal.json")
CBOARD = os.path.join(DOCS, "core.json")
CDAYS = os.path.join(DOCS, "core_days.json")
ACCOUNT = float(os.environ.get("ACCOUNT_USD") or 2500)
RISK = float(os.environ.get("RISK_PCT") or 0.25)
PAGE = os.environ.get("PAGE_URL", "https://linmoko99427-dev.github.io/daytrade-scanner/") + "core.html"
NYZ = "America/New_York"
NAMES = {"JPY": "美元/日圓", "NAS": "那斯達克", "ETH": "ETH"}
FMT = {"JPY": 3, "NAS": 1, "ETH": 2}

# ---------------- 策略設定（和回測相同） ----------------
SETUPS = [
    dict(id="JP", N="JPY", name="日圓 前日高低突破", kind="brk", rng="pd", win=("ny", -420, 720), stop="other", be=1.0, tp=0, exit="ny12", moved_max=0.225),
    dict(id="JL", N="JPY", name="日圓 倫敦區間突破", kind="brk", rng=("lo", 480, 240), win=("ny", 480, 720), stop="other", be=1.0, tp=0, exit="ny12", width_max=0.43, vol_max=1.287),
    dict(id="JN", N="JPY", name="日圓 紐約開盤區間突破", kind="brk", rng=("ny", 480, 30), win=("ny", 510, 570), maxw=0.15, stop=0.5, be=0, tp=2, exit="ny12"),
    dict(id="N1", N="NAS", name="那斯達克 開盤區間突破（30 分）", kind="brk", rng=("ny", 480, 30), win=("ny", 510, 570), maxw=0.3, stop="other", be=1.0, tp=0, exit="ny1650", news_skip=True),
    dict(id="N2", N="NAS", name="那斯達克 開盤區間突破（60 分）", kind="brk", rng=("ny", 480, 60), win=("ny", 540, 600), maxw=0.3, stop="other", be=1.0, tp=0, exit="ny1650"),
    dict(id="N3", N="NAS", name="那斯達克 倫敦開盤區間回踩", kind="retest", rng=("lo", 480, 30), win=("lo", 510, 570), maxw=0.15, off=0.05, stop=0.5, be=0, tp=0, exit="ny1650", trend="T2"),
    dict(id="EN", N="ETH", name="ETH 噪音區間動能", kind="noise", S=570, chk=11, k=1.0, sig_stop=1.5, exit="tw08", trend="T1"),
]


# ---------------- 經濟日曆（重大數據日不做那斯達克 30 分） ----------------
_CAL = {}
def news_today(today):
    """今天紐約 8:00–9:30 有沒有美國高影響數據（CPI、非農等）。抓不到日曆時，每月第一個週五（非農）當作有。"""
    k = str(today.date())
    if k in _CAL:
        return _CAL[k]
    ev = None
    try:
        raw = _get("https://nfs.faireconomy.media/ff_calendar_thisweek.json")
        raw = json.loads(raw) if isinstance(raw, (str, bytes)) else raw
        ev = []
        for e in raw:
            if e.get("country") != "USD" or e.get("impact") != "High":
                continue
            t = pd.Timestamp(e["date"]).tz_convert(NYZ)
            if t.date() == today.date() and 480 <= t.hour * 60 + t.minute <= 570:
                ev.append(f"{t:%H:%M} {e.get('title', '')}")
    except Exception as e:
        print("日曆失敗:", repr(e), file=sys.stderr)
        if today.dayofweek == 4 and today.day <= 7:
            ev = ["08:30 非農就業（推估，日曆抓取失敗）"]
    _CAL[k] = ev or []
    return _CAL[k]


SID = {x["id"]: x for x in SETUPS}
MAX_SAME = 2


# ---------------- 資料 ----------------
def _get(url, tries=3):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            return json.loads(urllib.request.urlopen(req, timeout=30).read())
        except Exception as e:
            err = e; time.sleep(3 * (i + 1))
    raise err


def yahoo(sym, interval, rng):
    j = _get(f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}?interval={interval}&range={rng}")["chart"]["result"][0]
    q = j["indicators"]["quote"][0]
    df = pd.DataFrame({"o": q["open"], "h": q["high"], "l": q["low"], "c": q["close"]},
                      index=pd.to_datetime(j["timestamp"], unit="s", utc=True)).dropna()
    return df[~df.index.duplicated()]


def binance(interval, start_ms, step_ms):
    out = []; t = start_ms
    while True:
        k = _get(f"https://data-api.binance.vision/api/v3/klines?symbol=ETHUSDT&interval={interval}&startTime={t}&limit=1000")
        if not k:
            break
        out += k; t = k[-1][0] + step_ms
        if len(k) < 1000:
            break
    df = pd.DataFrame([[float(x[1]), float(x[2]), float(x[3]), float(x[4])] for x in out], columns=list("ohlc"),
                      index=pd.to_datetime([x[0] for x in out], unit="ms", utc=True))
    return df[~df.index.duplicated()]


_H1 = {}


def fetch(N, now):
    """回傳已收盤的 5 分鐘 K 線，和 1 小時 K 線（算日線用，每個交易日只抓一次）"""
    key = (N, str(tday(pd.DatetimeIndex([now]))[0]))
    ms = int(now.timestamp() * 1000)
    if N == "ETH":
        m5 = binance("5m", ms - 20 * 86400_000, 300_000)
        if key not in _H1:
            _H1[key] = binance("1h", ms - 760 * 86400_000, 3600_000)
    else:
        sym = {"JPY": "JPY=X", "NAS": "NQ=F"}[N]
        m5 = yahoo(sym, "5m", "60d")
        if key not in _H1:
            _H1[key] = yahoo(sym, "1h", "730d")
    h1 = _H1[key]
    m5 = m5[m5.index + pd.Timedelta(minutes=5) <= now]
    h1 = h1[h1.index + pd.Timedelta(hours=1) <= now]
    return m5, h1


def tday(idx):
    """交易日：紐約 17:00 起算"""
    ny = idx.tz_convert(NYZ)
    return (ny + pd.Timedelta(hours=7)).normalize().tz_localize(None)


def daily(h1):
    d = h1.copy(); d["day"] = tday(d.index)
    D = d.groupby("day").agg(o=("o", "first"), h=("h", "max"), l=("l", "min"), c=("c", "last"), n=("c", "size"))
    return D[D.n >= 12]


def day_stats(D, today):
    """今天開盤前就知道的數值：前日高低、日 ATR、日線方向、暫停條件"""
    D = D[D.index < today]
    pc = D.c.shift(); tr = np.maximum(D.h - D.l, np.maximum((D.h - pc).abs(), (D.l - pc).abs()))
    atr = tr.rolling(14).mean().iloc[-1]; ema = D.c.ewm(span=20).mean().iloc[-1]
    f = ((D.c - D.o).abs() / (D.h - D.l)).rolling(20).mean()
    w = f.dropna().iloc[-500:]
    pct = float((w.iloc[:-1] < w.iloc[-1]).mean()) if len(w) > 100 else 0.0
    return dict(pdh=float(D.h.iloc[-1]), pdl=float(D.l.iloc[-1]), prng=float(D.h.iloc[-1] - D.l.iloc[-1]),
                atr=float(atr), T1=int(np.sign(D.c.iloc[-1] - ema)), trend_pct=pct, pause=bool(pct > 2 / 3))


def prep(m5):
    z = m5.copy(); ny = z.index.tz_convert(NYZ); lo = z.index.tz_convert("Europe/London")
    z["day"] = tday(z.index); z["nym"] = ny.hour * 60 + ny.minute; z["lom"] = lo.hour * 60 + lo.minute
    e = z.c.ewm(span=600).mean(); z["T2"] = np.sign(z.c - e).shift()
    z["vr"] = (z.h - z.l).rolling(12).mean() / (z.h - z.l).rolling(288 * 3).mean()
    return z


def tzm(z, tz):
    return z.nym if tz == "ny" else z.lom


def rel(z, tz, a, b):
    """時段過濾；ny 的負數代表前一天紐約時間（交易日從 17:00 開始）"""
    m = tzm(z, tz)
    if a < 0:
        return (m >= 1440 + a) | (m < b)
    return (m >= a) & (m < b)


# ---------------- 每天的訊號判斷（即時與回放共用） ----------------
def eval_day(S, z, st, today):
    """回傳這個設定今天的狀態：等待、訊號（含進場價、停損、目標）、或不做的原因"""
    d = z[z.day == today]
    if st["pause"]:
        return dict(status="暫停", why=f"過去 20 天單邊趨勢日比例偏高（歷史第 {st['trend_pct']:.0%} 位置），今天不做")
    if len(d) < 2:
        return dict(status="等待", why="今天的資料還不夠")
    atr = st["atr"]
    if S["kind"] == "williams":
        i0 = d.index[(d.nym == 0)]
        if len(i0) == 0:
            return dict(status="等待", why="紐約 0:00（台灣 13:00）開盤後掛單")
        O = float(d.loc[i0[0], "o"]); up = O + S["k"] * st["prng"]; dn = O - S["k"] * st["prng"]
        dd = d[(d.index >= i0[0]) & (d.nym < 720)]
        for t, r in dd.iterrows():
            u, v = r.h >= up, r.l <= dn
            if u and v:
                return dict(status="不做", why="同一根 K 線上下都觸發，這天不做")
            if u or v:
                s = 1 if u else -1; lv = up if u else dn; e = max(r.o, lv) if s == 1 else min(r.o, lv)
                ctx = dict(T1=st["T1"], T2=_i(r.T2), trend_pct=st["trend_pct"], LH=up, LL=dn)
                return dict(status="訊號", t=str(t), side=s, entry=e, stop=O, tp=0, be=S["be"], exit=S["exit"], fill_bar=str(t), ctx=ctx)
        return dict(status="掛單中", orders=dict(buy_stop=up, sell_stop=dn, stop=O), why="上下兩張突破單，觸發一張就取消另一張，紐約 12:00（台灣 01:00）沒觸發就取消")
    if S["kind"] == "noise":
        dd = d[(d.nym >= S["S"]) & (d.nym < 960)]
        if len(dd) == 0 or dd.nym.iloc[0] != S["S"]:
            return dict(status="等待", why="紐約 9:30 開盤後，10:30（台灣 23:30）檢查一次")
        sig = noise_sigma(z, today, S)
        if sig is None:
            return dict(status="不做", why="歷史資料不足")
        if len(dd) <= S["chk"]:
            O = float(dd.o.iloc[0])
            return dict(status="等待", why="紐約 10:30（台灣 23:30）檢查", levels=dict(up=O * (1 + S["k"] * sig), dn=O * (1 - S["k"] * sig)))
        O = float(dd.o.iloc[0]); b = dd.iloc[: S["chk"] + 1]; c = float(b.c.iloc[-1])
        twap = float(((b.h + b.l + b.c) / 3).mean()); up = O * (1 + S["k"] * sig); dn = O * (1 - S["k"] * sig)
        s = 1 if (c > up and c > twap) else (-1 if (c < dn and c < twap) else 0)
        if s == 0:
            return dict(status="不做", why=f"10:30 收盤 {c:.2f} 沒有超出噪音區間（{dn:.2f}～{up:.2f}）")
        if st["T1"] != s:
            return dict(status="不做", why="訊號方向和日線趨勢相反，依過濾規則不做")
        if len(dd) <= S["chk"] + 1:
            return dict(status="等待", why="下一根開盤進場")
        e = float(dd.o.iloc[S["chk"] + 1]); t = dd.index[S["chk"] + 1]
        ctx = dict(T1=st["T1"], trend_pct=st["trend_pct"], LH=up, LL=dn)
        return dict(status="訊號", t=str(t), side=s, entry=e, stop=e - s * S["sig_stop"] * sig * O, tp=0, be=0, exit="tw08", fill_bar=str(t), ctx=ctx)
    # 區間類
    if S["rng"] == "pd":
        LH, LL = st["pdh"], st["pdl"]
    else:
        tz, a, ln = S["rng"]; r = d[rel(d, tz, a, a + ln)]
        last_in = len(r) and d.index[-1] <= r.index[-1]
        if len(r) == 0 or last_in:
            return dict(status="等待", why=f"區間還沒結束（{'紐約' if tz == 'ny' else '倫敦'} {a // 60}:{a % 60:02d} 起 {ln} 分鐘）")
        if len(r) < max(2, ln // 5 * 0.6):
            return dict(status="不做", why="區間資料不足")
        LH, LL = float(r.h.max()), float(r.l.min())
        if "maxw" in S and LH - LL > S["maxw"] * atr:
            return dict(status="不做", why=f"區間 {LH - LL:.{FMT[S['N']]}f} 太寬（超過日 ATR 的 {S['maxw']} 倍）")
        if "width_max" in S and LH - LL > S["width_max"] * atr:
            return dict(status="不做", why=f"區間太寬（超過日 ATR 的 {S['width_max']} 倍），依過濾規則不做")
    tz, a, b = S["win"]; w = d[rel(d, tz, a, b)]
    if S["rng"] == "pd":
        w = w[~((w.nym >= 720) & (w.nym < 1020))]
    prev_c = None
    stop_entry = S["kind"] == "brk" and not S.get("close_entry")          # 突破類：和回測一樣，在區間邊緣掛突破單（碰到就成交）
    for t, r in d.iterrows():
        pc = prev_c; prev_c = r.c
        if t not in w.index or pc is None:
            continue
        if stop_entry:
            up = r.h > LH and r.o <= LH; dn = r.l < LL and r.o >= LL
            if up == dn:
                continue
            s = 1 if up else -1
        else:
            s = 1 if (r.c > LH and pc <= LH) else (-1 if (r.c < LL and pc >= LL) else 0)
        if s == 0:
            continue
        if S.get("trend") == "T2" and r.T2 != s:
            continue
        k = d.index.get_loc(t)
        if S.get("vol_max") and d.vr.iloc[max(k - 1, 0)] > S["vol_max"]:
            return dict(status="不做", why="進場前 1 小時波動太大，依過濾規則不做")
        if S.get("moved_max") and (pc - d.o.iloc[0]) * s / atr > S["moved_max"]:
            return dict(status="不做", why="今天已經往突破方向走太多，依過濾規則不做")
        ctx = dict(T1=st["T1"], T2=_i(r.T2), trend_pct=st["trend_pct"], LH=LH, LL=LL, vr=_f(d.vr.iloc[k]),
                   moved=round(float((r.c - d.o.iloc[0]) * s / atr), 3), width=None if S["rng"] == "pd" else round((LH - LL) / atr, 3))
        if S["kind"] == "retest":
            lv = (LH if s == 1 else LL) - s * S["off"] * atr
            out = retest_track(S, d, k, s, lv, atr, t); out["ctx"] = ctx
            return out
        if not stop_entry:
            if k + 1 >= len(d):
                return dict(status="訊號", t=str(t), side=s, entry=float(r.c), stop=None, pending=True, LH=LH, LL=LL)
            e = float(d.o.iloc[k + 1]); sd = (e - (LL if s == 1 else LH)) * s if S["stop"] == "other" else S["stop"] * atr
            return dict(status="訊號", t=str(t), side=s, entry=e, stop=e - s * sd, tp=S["tp"], be=S["be"], exit=S["exit"], fill_bar=str(d.index[k + 1]), ctx=ctx)
        e = float(LH if s == 1 else LL); sd = (LH - LL) if S["stop"] == "other" else S["stop"] * atr
        return dict(status="訊號", t=str(t), side=s, entry=e, stop=e - s * sd, tp=S["tp"], be=S["be"], exit=S["exit"], fill_bar=str(t), ctx=ctx)
    if len(w) and d.index[-1] > w.index[-1]:
        return dict(status="不做", why="時段內沒有突破")
    if S["kind"] == "brk":
        sd = (LH - LL) if S["stop"] == "other" else S["stop"] * atr
        return dict(status="掛單中", levels=dict(up=LH, dn=LL), orders=dict(buy_stop=LH, sell_stop=LL, buy_sl=LH - sd, sell_sl=LL + sd),
                    why="在區間高點掛買進突破單、低點掛賣出突破單，觸發一張就取消另一張")
    return dict(status="等待", levels=dict(up=LH, dn=LL), why="收盤突破區間就進場")


def _i(x):
    return None if x is None or (isinstance(x, float) and math.isnan(x)) else int(x)


def _f(x):
    return None if x is None or (isinstance(x, float) and math.isnan(x)) else round(float(x), 3)


def retest_track(S, d, k, s, lv, atr, t):
    end = d.index[k] + pd.Timedelta(minutes=5 + 180)
    for j in range(k + 1, len(d)):
        tj = d.index[j]
        if tj >= end:
            return dict(status="不做", why="突破後 3 小時內沒有回踩到掛單價")
        r = d.iloc[j]
        if (s == 1 and r.l <= lv) or (s == -1 and r.h >= lv):
            e = r.o if ((s == 1 and r.o < lv) or (s == -1 and r.o > lv)) else lv
            return dict(status="訊號", t=str(tj), side=s, entry=float(e), stop=float(e - s * S["stop"] * atr), tp=0, be=0, exit=S["exit"], fill_bar=str(tj), limit=True)
    return dict(status="掛單中", orders=dict(limit=lv, stop=lv - s * S["stop"] * atr, side=s, until=str(end)), why="突破後掛限價單等回踩，3 小時內有效")


def noise_sigma(z, today, S):
    vals = []
    for dday in sorted(z.day.unique()):
        if dday >= today:
            break
        dd = z[(z.day == dday) & (z.nym >= S["S"]) & (z.nym < 960)]
        if len(dd) > S["chk"] and dd.nym.iloc[0] == S["S"]:
            vals.append(abs(dd.c.iloc[S["chk"]] / dd.o.iloc[0] - 1))
    vals = vals[-14:]
    return float(np.mean(vals)) if len(vals) >= 10 else None


def exit_time(sig, N, entry_t):
    t = pd.Timestamp(entry_t)
    if sig["exit"] == "ny1650":
        ny = t.tz_convert(NYZ); x = ny.normalize() + pd.Timedelta(hours=16, minutes=50)
        if ny >= x:
            x += pd.Timedelta(days=1)
        return x.tz_convert("UTC")
    if sig["exit"] == "ny12":
        ny = t.tz_convert(NYZ); x = ny.normalize() + pd.Timedelta(hours=12)
        if ny.hour >= 12:
            x += pd.Timedelta(days=1)
        return x.tz_convert("UTC")
    x = (t.tz_convert("UTC").normalize() + pd.Timedelta(days=1))
    if N != "ETH" and x.tz_convert(NYZ).dayofweek == 5:  # 週五晚上：週末休市前出場
        x = x.tz_convert(NYZ).normalize() - pd.Timedelta(days=1) + pd.Timedelta(hours=16, minutes=50)
        x = x.tz_convert("UTC")
    return x


def follow(sig, z, N):
    """用之後的 5 分鐘 K 線追蹤：停損、保本、停利、時間出場"""
    s = sig["side"]; e = sig["entry"]; stp = sig["stop"]; risk = abs(e - stp); tp = sig.get("tp") or 0
    xt = exit_time(sig, N, sig["fill_bar"]); moved = False
    after = z[z.index >= pd.Timestamp(sig["fill_bar"])]
    for t, r in after.iterrows():
        if t >= xt:
            return dict(done=True, R=(r.o - e) * s / risk, why="時間出場", t=str(t), moved=moved, xt=str(xt))
        first = t == pd.Timestamp(sig["fill_bar"])
        if (s == 1 and r.l <= stp) or (s == -1 and r.h >= stp):
            px = stp if first else (min(r.o, stp) if s == 1 else max(r.o, stp))
            return dict(done=True, R=(px - e) * s / risk, why="保本出場" if moved else "停損", t=str(t), moved=moved, xt=str(xt))
        if first and not sig.get("limit"):
            pass
        fav = (r.h - e) * s if s == 1 else (e - r.l)
        if tp and fav >= tp * risk:
            return dict(done=True, R=float(tp), why="停利", t=str(t), moved=moved, xt=str(xt))
        if sig.get("be") and not moved and fav >= sig["be"] * risk:
            stp = e; moved = True
    last = float(z.c.iloc[-1]) if len(z) else e
    return dict(done=False, R=(last - e) * s / risk, moved=moved, xt=str(xt))


# ---------------- 訊息 ----------------
def tw(t):
    return pd.Timestamp(t).tz_convert("Asia/Taipei").strftime("%m/%d %H:%M")


def size_line(N, e, stp):
    risk_usd = ACCOUNT * RISK / 100; dist = abs(e - stp)
    if dist <= 0:
        return ""
    if N == "JPY":
        units = risk_usd * e / dist
        return f"部位：約 {units / 100000:.2f} 手（{units:,.0f} 美元），停損約 {risk_usd:.1f} 美元（帳戶 {ACCOUNT:,.0f} 的 {RISK}%）"
    if N == "NAS":
        return f"部位：每點 1 美元的合約約 {risk_usd / dist:.2f} 口；停損約 {risk_usd:.1f} 美元（帳戶 {ACCOUNT:,.0f} 的 {RISK}%）"
    return f"部位：約 {risk_usd / dist:.3f} ETH；停損約 {risk_usd:.1f} 美元（帳戶 {ACCOUNT:,.0f} 的 {RISK}%）"


def exit_text(sig):
    t = {"ny12": "紐約 12:00（台灣 01:00，夏令 00:00）平倉", "ny1650": "紐約 16:50（台灣 05:50，夏令 04:50）前平倉，不留過夜（避開過夜費）"}.get(
        sig["exit"], "隔天台灣 08:00 平倉（週五改在美股收盤前）")
    extra = []
    if sig.get("tp"):
        extra.append(f"停利 {sig['tp']}R")
    if sig.get("be"):
        extra.append(f"漲到 {sig['be']:.0f}R 後停損移到進場價（保本）")
    return "、".join(extra + [t])


def signal_msg(S, sig, st):
    N = S["N"]; f = FMT[N]; s = sig["side"]; e = sig["entry"]; stp = sig["stop"]; risk = abs(e - stp)
    lines = [f"🔔 <b>{S['name']}</b>：{'做多' if s == 1 else '做空'} {NAMES[N]}",
             f"進場：{'限價成交' if sig.get('limit') else '市價'} 約 {e:.{f}f}（訊號 {tw(sig['t'])}）",
             f"停損：{stp:.{f}f}（距離 {risk:.{f}f}）"]
    if sig.get("tp"):
        lines.append(f"停利：{e + s * sig['tp'] * risk:.{f}f}")
    lines += [f"出場：{exit_text(sig)}", size_line(N, e, stp)]
    if N == "NAS":
        lines.append("※ 價格是那斯達克期貨（NQ），Vest 報價可能差幾點，請用「停損距離」換算到自己的報價。")
    return "\n".join(x for x in lines if x)


def plan_msg(day, rows):
    out = [f"📋 <b>今日計畫</b>（交易日 {day:%m/%d}）"]
    for N in ("JPY", "NAS", "ETH"):
        st = rows.get(N)
        if not st:
            continue
        out.append(f"\n<b>{NAMES[N]}</b>：" + ("⛔ 今天暫停（近期單邊趨勢日太多）" if st["pause"] else f"✅ 可以做（趨勢日比例在歷史第 {st['trend_pct']:.0%} 位置）"))
        if not st["pause"]:
            out.append(f"前日高 {st['pdh']:.{FMT[N]}f}／前日低 {st['pdl']:.{FMT[N]}f}／日 ATR {st['atr']:.{FMT[N]}f}／日線{'偏多' if st['T1'] > 0 else '偏空'}")
    out.append("\n時間（台灣，冬令；夏令全部提早 1 小時）：16:00–20:00 倫敦區間、21:00 起紐約開盤區間、23:30 ETH 檢查、01:00 日圓平倉、05:50 那斯達克平倉、08:00 ETH 平倉。")
    return "\n".join(out)


# ---------------- 主流程 ----------------
def load(p, d):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return d


def save(p, x):
    with open(p, "w", encoding="utf-8") as f:
        json.dump(x, f, ensure_ascii=False, indent=1, default=str)


def scan(now=None, push=True):
    from scanner import send as _send
    def send(*a, **k):
        return _send(*a, url=PAGE, group="核心日內", **k)
    now = now or pd.Timestamp.now(tz="UTC")
    state = load(CSTATE, {}); journal = load(CJOURNAL, [])
    today = tday(pd.DatetimeIndex([now]))[0]; key = f"{today:%Y-%m-%d}"
    board = dict(updated=str(now), day=key, instruments={}, setups=[])
    stats = {}; Z = {}
    for N in ("JPY", "NAS", "ETH"):
        try:
            m5, h1 = fetch(N, now)
            st = day_stats(daily(h1), today); stats[N] = st; Z[N] = prep(m5)
            board["instruments"][N] = dict(name=NAMES[N], last=float(m5.c.iloc[-1]), last_t=str(m5.index[-1]), **st)
        except Exception as e:
            print(N, "資料失敗:", repr(e), file=sys.stderr)
    if stats and state.get("plan_sent") != key and push:
        send(plan_msg(today, stats), title="今日計畫"); state["plan_sent"] = key
    for S in SETUPS:
        N = S["N"]
        if N not in Z:
            continue
        sk = f"{key}:{S['id']}"; rec = state.setdefault("sig", {}).get(sk, {})
        news = news_today(today) if S.get("news_skip") and not rec.get("sent") else []
        if news and not stats[N]["pause"]:
            sig = dict(status="不做", why="今天有美國重大數據（" + "、".join(news) + "），8:30 突破單滑價大，依規則不做")
        else:
            sig = eval_day(S, Z[N], stats[N], today)
        if sig["status"] == "訊號" and not sig.get("pending") and not rec.get("sent"):
            same = [v for k2, v in state["sig"].items() if v.get("sent") and not v.get("closed") and not v.get("skipped")
                    and k2.split(":")[1] in SID and SID[k2.split(":")[1]]["N"] == N and v["sig"]["side"] == sig["side"]]
            if len(same) >= MAX_SAME:
                state["sig"][sk] = rec = dict(sent=True, skipped=True, sig=sig)
        if rec.get("skipped"):
            sig = dict(status="不做", why=f"同一商品同方向已經有 {MAX_SAME} 筆持倉，這筆不做（避免同一個走勢押太多）")
        row = dict(id=S["id"], name=S["name"], N=N, **{k: v for k, v in sig.items() if k in ("status", "why", "orders", "levels")})
        if sig["status"] == "訊號" and not sig.get("pending"):
            row.update(side=sig["side"], entry=sig["entry"], stop=sig["stop"], t=sig["t"])
            if not rec.get("sent"):
                if push:
                    send(signal_msg(S, sig, stats[N]), title=S["name"], urgent=True)
                rec = dict(sent=True, sig=sig); state["sig"][sk] = rec
            res = follow(rec["sig"], Z[N], N); row["result"] = res
            if res.get("moved") and not rec.get("be_sent") and push:
                send(f"🛡️ {S['name']}：已漲到 1R，停損移到進場價 {rec['sig']['entry']:.{FMT[N]}f}", title=S["name"]); rec["be_sent"] = True
            if res["done"] and not rec.get("closed"):
                rec["closed"] = True
                j = close_entry(S, rec["sig"], res, Z[N], key, "即時")
                journal.append(j)
                if push:
                    rv = j.get("review") or {}
                    send(f"{'✅' if res['R'] > 0 else '❌'} {S['name']}：{res['why']}，{res['R']:+.2f}R\n"
                         f"復盤：{rv.get('kind', '')}｜{rv.get('text', '')}\n詳細和 K 線圖：{PAGE}#{S['id']}", title=S["name"])
        elif sig["status"] == "掛單中" and push and not rec.get("order_sent"):
            o = sig["orders"]; f = FMT[N]
            if S["kind"] == "williams":
                msg = (f"📌 <b>{S['name']}</b>：掛兩張突破單（觸發一張就取消另一張）\n"
                       f"買進停損單 {o['buy_stop']:.{f}f}／賣出停損單 {o['sell_stop']:.{f}f}\n停損：{o['stop']:.{f}f}（今天開盤價）\n"
                       f"出場：漲到 1R 後移到保本、紐約 12:00（台灣 01:00）平倉；沒觸發就在那時取消\n"
                       + size_line(N, o["buy_stop"], o["stop"]))
            elif S["kind"] == "brk":
                msg = (f"📌 <b>{S['name']}</b>：掛兩張突破單（觸發一張就取消另一張）\n"
                       f"買進停損單 {o['buy_stop']:.{f}f}（停損 {o['buy_sl']:.{f}f}）\n賣出停損單 {o['sell_stop']:.{f}f}（停損 {o['sell_sl']:.{f}f}）\n"
                       f"出場：{exit_text(dict(exit=S['exit'], tp=S['tp'], be=S['be']))}\n"
                       + size_line(N, o["buy_stop"], o["buy_sl"]))
            else:
                msg = (f"📌 <b>{S['name']}</b>：{'做多' if o['side'] == 1 else '做空'}限價單 {o['limit']:.{f}f}\n停損 {o['stop']:.{f}f}，"
                       f"{tw(o['until'])} 前沒成交就取消；成交後{exit_text(dict(exit=S['exit']))}\n" + size_line(N, o["limit"], o["stop"]))
            send(msg, title=S["name"]); rec["order_sent"] = True; state["sig"][sk] = rec
        board["setups"].append(row)
    # 只保留最近 5 天的狀態
    state["sig"] = {k: v for k, v in state.get("sig", {}).items() if k[:10] >= f"{today - pd.Timedelta(days=5):%Y-%m-%d}"}
    tw_now = now.tz_convert("Asia/Taipei"); wkey = f"{tw_now:%G-W%V}"
    if tw_now.dayofweek == 5 and tw_now.hour >= 10 and state.get("weekly_sent") != wkey:
        rep = weekly_report(now, journal); hist = load(CWEEK, [])
        save(CWEEK, (hist + [rep])[-52:]); state["weekly_sent"] = wkey
        if push:
            send(rep["text"], title="每週報告")
    save(CSTATE, state); save(CJOURNAL, journal[-1000:]); save(CBOARD, board); log_days(key, board)
    return board


def close_entry(S, sig, res, z, key, source):
    """平倉後建立訂單紀錄：結果、進場前狀態、持倉過程、復盤、K 線圖"""
    import review
    j = dict(day=key, id=S["id"], name=S["name"], N=S["N"], side=sig["side"], entry=sig["entry"], stop=sig["stop"], tp=sig.get("tp") or 0,
             t=sig["t"], fill=sig["fill_bar"], exit_t=res["t"], why=res["why"], R=round(float(res["R"]), 2), source=source, ctx=sig.get("ctx", {}))
    try:
        ps = review.path_stats(sig, z, res); j["path"] = ps
        j["review"] = review.make(S, sig, res, sig.get("ctx", {}), ps)
        j["chart"] = review.chart(S, sig, res, z, sig.get("ctx", {}), f"{key}_{S['id']}.png")
    except Exception as e:
        print("復盤失敗:", repr(e), file=sys.stderr)
    return j


def day_why(r):
    if r.get("status") == "訊號" and r.get("side"):
        return f"{'做多' if r['side'] > 0 else '做空'}，進場約 {r['entry']:.{FMT.get(r.get('N'), 2)}f}"
    return r.get("why", "")


def log_days(key, board, source="即時"):
    days = load(CDAYS, {})
    for r in board["setups"]:
        days[f"{key}:{r['id']}"] = dict(day=key, id=r["id"], status=r.get("status"), why=day_why(r), source=source)
    keep = sorted({k[:10] for k in days})[-90:]
    save(CDAYS, {k: v for k, v in sorted(days.items()) if k[:10] in keep})


CWEEK = os.path.join(DOCS, "core_weekly.json")
CFILLS = os.path.join(DOCS, "fills.json")
RISK_USD = float(os.environ.get("ACCOUNT_USD") or 2500) * float(os.environ.get("RISK_PCT") or 0.25) / 100


def fill_R(j, f):
    """用實際成交價算 R（部位照推播的停損距離計算）"""
    if not f or not f.get("done") or f.get("entry") is None or f.get("exit") is None:
        return None
    risk = abs(j["entry"] - j["stop"]) or None
    return None if not risk else (f["exit"] - f["entry"]) * j["side"] / risk


def weekly_report(now, journal):
    base = load(os.path.join(DOCS, "core_baseline.json"), {}); fills = load(CFILLS, {})
    live = [j for j in journal if j.get("source", "即時") == "即時" and j["id"] in SID]
    end = now.tz_convert("Asia/Taipei").normalize(); start = end - pd.Timedelta(days=7)
    wk = [j for j in live if start <= pd.Timestamp(j["exit_t"]).tz_convert("Asia/Taipei") < end]
    rows = []
    for S in SETUPS:
        a = [j for j in live if j["id"] == S["id"]]; w = [j for j in wk if j["id"] == S["id"]]; b = base.get(S["id"], {})
        avg = sum(j["R"] for j in a) / len(a) if a else None
        flag = bool(len(a) >= 15 and avg is not None and b.get("avgR") is not None and avg < b["avgR"] - 0.3)
        rows.append(dict(id=S["id"], name=S["name"], week_n=len(w), week_R=round(sum(j["R"] for j in w), 2), all_n=len(a),
                         all_avg=None if avg is None else round(avg, 3), base_avg=b.get("avgR"), base_win=b.get("win"),
                         all_win=None if not a else round(sum(j["R"] > 0 for j in a) / len(a), 3), flag=flag))
    done = [(j, fills.get(f"{j['day']}:{j['id']}")) for j in live]
    took = [(j, f) for j, f in done if f and f.get("done")]; miss = [(j, f) for j, f in done if f and not f.get("done")]
    slip = [fill_R(j, f) - j["R"] for j, f in took if fill_R(j, f) is not None]
    rep = dict(week=f"{start:%m/%d}–{(end - pd.Timedelta(days=1)):%m/%d}", made=str(now), n=len(wk), R=round(sum(j["R"] for j in wk), 2),
               win=None if not wk else round(sum(j["R"] > 0 for j in wk) / len(wk), 3), usd=round(sum(j["R"] for j in wk) * RISK_USD, 1),
               live_n=len(live), live_R=round(sum(j["R"] for j in live), 2), took=len(took), missed=len(miss), unfilled=len(live) - len(took) - len(miss),
               slip=None if not slip else round(sum(slip) / len(slip), 3), rows=rows)
    lines = [f"📊 週報（{rep['week']}）", f"本週 {rep['n']} 筆，合計 {rep['R']:+.2f}R（約 {rep['usd']:+.0f} 美元）" + (f"，勝率 {rep['win']:.0%}" if rep["win"] is not None else "")]
    for r in rows:
        if r["all_n"]:
            lines.append(f"・{r['name']}：本週 {r['week_n']} 筆 {r['week_R']:+.2f}R｜上線以來每筆 {r['all_avg']:+.2f}R（回測 {r['base_avg']:+.2f}R）" + (" ⚠️ 明顯低於回測" if r["flag"] else ""))
    lines.append(f"上線以來 {rep['live_n']} 筆，合計 {rep['live_R']:+.2f}R")
    lines.append(f"實際成交：有做 {rep['took']} 筆、沒做 {rep['missed']} 筆、還沒填 {rep['unfilled']} 筆" + (f"；實際比推播平均差 {rep['slip']:+.2f}R" if rep["slip"] is not None else ""))
    if rep["unfilled"]:
        lines.append("請到頁面「模擬盤」補填成交價。")
    rep["text"] = "\n".join(lines)
    return rep


def loop(hours):
    import scanner
    end = time.time() + hours * 3600
    while time.time() < end:
        try:
            import subprocess as sp
            sp.run(["git", "pull", "--rebase", "-q", "-X", "theirs"], cwd=ROOT, capture_output=True)
            scan(); scanner.commit([CSTATE, CJOURNAL, CBOARD, CDAYS, CWEEK, os.path.join(DOCS, "reviews")], "核心掃描更新")
        except Exception as e:
            print("本輪失敗:", repr(e), file=sys.stderr)
        nxt = (time.time() // 300 + 1) * 300 + 25
        if nxt > end:
            break
        time.sleep(max(5, nxt - time.time()))


if __name__ == "__main__":
    if "--loop" in sys.argv:
        loop(float(sys.argv[sys.argv.index("--loop") + 1]))
    else:
        print(json.dumps(scan(push="--push" in sys.argv), ensure_ascii=False, indent=1, default=str)[:3000])
