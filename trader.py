"""交易員監控（每 5 分鐘）：黃金、那斯達克、ETH、BTC
1) 抓行情，算關鍵價位（今天、前日、前日紐約盤、亞洲、倫敦高低、4 小時未掃波段、1 小時 SNR、ATR、日線方向）
2) 每 15 分鐘畫四週期圖，寫 docs/trader/state.json（分析師開盤前讀這份）
3) 讀 docs/trader/plan.json（分析師＋風控寫的），盯每個情境；觸發、成交、出場都推播
4) 自動結算，寫 docs/trader/trades.json（復盤員收盤後補上復盤）
價格單位：那斯達克已換算成現貨指數（Vest NAS100），黃金用現貨 XAU/USD。"""
import os, sys, json, time, urllib.request, urllib.parse
import numpy as np, pandas as pd

ROOT = os.path.dirname(os.path.abspath(__file__))
D = os.path.join(ROOT, "docs", "trader")
os.makedirs(os.path.join(D, "charts"), exist_ok=True)
STATE, PLAN, TRADES, RUN = (os.path.join(D, x) for x in ("state.json", "plan.json", "trades.json", "run.json"))
PAGE = os.environ.get("PAGE_URL", "https://linmoko99427-dev.github.io/daytrade-scanner/") + "trader.html"
NY, TW = "America/New_York", "Asia/Taipei"
INS = ["XAU", "NAS", "ETH", "BTC"]
NAME = {"XAU": "黃金", "NAS": "那斯達克", "ETH": "ETH", "BTC": "BTC"}
COST = {"XAU": 1e-4, "NAS": 1e-4, "ETH": 6e-4, "BTC": 6e-4}   # 單邊成本（價格比例），和回測相同
DIGITS = {"XAU": 2, "NAS": 1, "ETH": 2, "BTC": 1}


def load(p, d):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return d


def save(p, x):
    with open(p, "w", encoding="utf-8") as f:
        json.dump(x, f, ensure_ascii=False, indent=1, default=str)


def _get(url, tries=3):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            return json.loads(urllib.request.urlopen(req, timeout=30).read())
        except Exception as e:
            err = e; time.sleep(3 * (i + 1))
    raise err


# ---------------- 行情 ----------------
def binance(sym, interval, start_ms, step_ms):
    out = []; t = start_ms
    while True:
        k = _get(f"https://data-api.binance.vision/api/v3/klines?symbol={sym}&interval={interval}&startTime={t}&limit=1000")
        if not k:
            break
        out += k; t = k[-1][0] + step_ms
        if len(k) < 1000:
            break
    df = pd.DataFrame([[float(x[1]), float(x[2]), float(x[3]), float(x[4])] for x in out], columns=list("ohlc"),
                      index=pd.to_datetime([x[0] for x in out], unit="ms", utc=True))
    return df[~df.index.duplicated()]


def yahoo(sym, interval, rng):
    j = _get(f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}?interval={interval}&range={rng}")["chart"]["result"][0]
    q = j["indicators"]["quote"][0]
    df = pd.DataFrame({"o": q["open"], "h": q["high"], "l": q["low"], "c": q["close"]},
                      index=pd.to_datetime(j["timestamp"], unit="s", utc=True)).dropna()
    df = df[(df.index.second == 0) & (df.index.minute % (5 if interval == "5m" else 60) == 0 if interval in ("5m", "1h") else True)]
    return df[~df.index.duplicated()]


def twelve(interval, n):
    key = os.environ.get("TWELVEDATA_KEY", "")
    q = {"symbol": "XAU/USD", "interval": interval, "outputsize": n, "timezone": "UTC", "order": "ASC", "apikey": key}
    j = _get("https://api.twelvedata.com/time_series?" + urllib.parse.urlencode(q))
    if j.get("status") != "ok":
        raise RuntimeError(f"Twelve Data: {j.get('message', '')[:100]}")
    d = pd.DataFrame(j["values"]); d.index = pd.to_datetime(d.datetime, utc=True)
    d = d[["open", "high", "low", "close"]].astype(float); d.columns = list("ohlc")
    return d


_H1 = {}
_BASIS = {}


def nas_basis(now):
    """期貨 NQ 和現貨 NDX 的價差：用最近一根兩邊都有的 5 分鐘 K 收盤價算，每天更新一次"""
    k = now.strftime("%Y-%m-%d")
    if k not in _BASIS:
        try:
            f = yahoo("NQ=F", "5m", "5d").c; s = yahoo("%5ENDX", "5m", "5d").c
            j = f.index.intersection(s.index)
            _BASIS.clear(); _BASIS[k] = float(f[j[-1]] - s[j[-1]]) if len(j) else 0.0
        except Exception:
            _BASIS[k] = _BASIS.get(k, 0.0)
    return _BASIS[k]


def fetch(N, now):
    ms = int(now.timestamp() * 1000); hk = (N, now.strftime("%Y-%m-%d %H"))
    if N in ("ETH", "BTC"):
        sym = N + "USDT"
        m5 = binance(sym, "5m", ms - 12 * 86400_000, 300_000)
        if hk not in _H1:
            _H1[hk] = binance(sym, "1h", ms - 220 * 86400_000, 3600_000)
    elif N == "XAU":
        m5 = twelve("5min", 3200)
        if hk not in _H1:
            _H1[hk] = twelve("1h", 3500)
    else:
        b = nas_basis(now)
        m5 = yahoo("NQ=F", "5m", "15d") - b
        if hk not in _H1:
            _H1[hk] = yahoo("NQ=F", "1h", "300d") - b
    for k in [k for k in _H1 if k[0] == N and k != hk]:
        del _H1[k]
    h1 = _H1[hk]
    return m5[m5.index + pd.Timedelta(minutes=5) <= now], h1[h1.index + pd.Timedelta(hours=1) <= now]


# ---------------- 價位 ----------------
def tday_start(t):
    tn = t.tz_convert(NY); s = tn.normalize() + pd.Timedelta(hours=18)
    return (s if tn >= s else s - pd.Timedelta(days=1)).tz_convert("UTC")


def hl(m, a, b):
    w = m[(m.index >= a) & (m.index < b)]
    return (float(w.h.max()), float(w.l.min())) if len(w) >= 3 else (None, None)


def resample(h1, rule):
    if rule == "1D":
        x = h1.copy(); x["d"] = (x.index.tz_convert(NY) + pd.Timedelta(hours=6)).normalize()
        g = x.groupby("d").agg(o=("o", "first"), h=("h", "max"), l=("l", "min"), c=("c", "last"), n=("c", "size"))
        g = g[g.n >= 6].drop(columns="n"); g.index = g.index.tz_convert("UTC"); return g
    return h1.resample(rule, offset="1h").agg({"o": "first", "h": "max", "l": "min", "c": "last"}).dropna()


def levels(N, m5, h1, now):
    px = float(m5.c.iloc[-1]); ds = tday_start(now); LV = {}
    LV["今天高"], LV["今天低"] = hl(m5, ds, now)
    k = 1
    while k < 6:
        pds = ds - pd.Timedelta(days=k)
        if len(h1[(h1.index >= pds) & (h1.index < pds + pd.Timedelta(days=1))]) >= 6:
            break
        k += 1
    LV["前日高"], LV["前日低"] = hl(h1, pds, pds + pd.Timedelta(days=1))
    nyo = (pds + pd.Timedelta(hours=6)).tz_convert(NY).normalize()
    LV["前日紐約高"], LV["前日紐約低"] = hl(m5, (nyo + pd.Timedelta(hours=9.5)).tz_convert("UTC"), (nyo + pd.Timedelta(hours=16)).tz_convert("UTC"))
    cur = (ds + pd.Timedelta(hours=6)).tz_convert(NY).normalize()
    if now >= cur.tz_convert("UTC"):
        LV["亞洲高"], LV["亞洲低"] = hl(m5, (cur - pd.Timedelta(hours=4)).tz_convert("UTC"), min(now, cur.tz_convert("UTC")))
    if now >= (cur + pd.Timedelta(hours=5)).tz_convert("UTC"):
        LV["倫敦高"], LV["倫敦低"] = hl(m5, (cur + pd.Timedelta(hours=2)).tz_convert("UTC"), (cur + pd.Timedelta(hours=5)).tz_convert("UTC"))
    # 前週高低
    wk = h1[h1.index >= now - pd.Timedelta(days=14)]
    if len(wk):
        wn = wk.index.tz_convert(NY); this_mon = (now.tz_convert(NY) - pd.Timedelta(days=now.tz_convert(NY).weekday())).normalize()
        pw = wk[(wn < this_mon) & (wn >= this_mon - pd.Timedelta(days=7))]
        if len(pw):
            LV["前週高"], LV["前週低"] = float(pw.h.max()), float(pw.l.min())
    LV = {k: v for k, v in LV.items() if v is not None}
    H4 = resample(h1, "4h").iloc[-200:]; h, l = H4.h.values, H4.l.values; sh, sl = [], []
    for i in range(2, len(H4) - 2):
        if h[i] == h[i - 2:i + 3].max() and h[i + 1:].max() < h[i]: sh.append(h[i])
        if l[i] == l[i - 2:i + 3].min() and l[i + 1:].min() > l[i]: sl.append(l[i])
    for j, x in enumerate(sorted([x for x in sh if x > px])[:3]): LV[f"4H未掃高{j+1}"] = float(x)
    for j, x in enumerate(sorted([x for x in sl if x < px], reverse=True)[:3]): LV[f"4H未掃低{j+1}"] = float(x)
    b = h1.iloc[-400:]; o, c, hh, ll = b.o.values, b.c.values, b.h.values, b.l.values; n = len(b); S = []
    sufh = np.maximum.accumulate(hh[::-1])[::-1]; sufl = np.minimum.accumulate(ll[::-1])[::-1]
    for i in range(n - 1):
        if (c[i] > o[i]) != (c[i + 1] > o[i + 1]):
            y = c[i]
            if i + 2 < n and sufl[i + 2] <= y <= sufh[i + 2]:
                continue
            S.append(float(y))
    S = np.array(sorted(set(np.round(S, 6))))
    for j, x in enumerate(S[S > px][:4]): LV[f"SNR上{j+1}"] = float(x)
    for j, x in enumerate(S[S < px][::-1][:4]): LV[f"SNR下{j+1}"] = float(x)
    Dd = resample(h1, "1D"); Dd = Dd[Dd.index < ds]
    pc = Dd.c.shift(); tr = np.maximum(Dd.h - Dd.l, np.maximum((Dd.h - pc).abs(), (Dd.l - pc).abs()))
    atr = float(tr.rolling(14).mean().iloc[-1]); ema = float(Dd.c.ewm(span=20).mean().iloc[-1])
    trh = (h1.h - h1.l).rolling(24).mean().iloc[-1]
    dg = DIGITS[N]
    return dict(price=round(px, dg), t=str(m5.index[-1] + pd.Timedelta(minutes=5)), atr_d=round(atr, dg), atr_h1=round(float(trh), dg),
                ema20_d=round(ema, dg), daily_bias="偏多" if Dd.c.iloc[-1] > ema else "偏空",
                chg_today=round(px - float(m5[m5.index < ds].c.iloc[-1]), dg) if len(m5[m5.index < ds]) else None,
                levels={k: round(v, dg) for k, v in sorted(LV.items(), key=lambda kv: -kv[1])})


# ---------------- 圖 ----------------
def chart(N, m5, h1, st):
    import matplotlib; matplotlib.use("Agg"); import matplotlib.pyplot as plt
    plt.rcParams["font.family"] = ["Noto Sans CJK JP", "Noto Sans CJK TC", "DejaVu Sans"]
    D1 = resample(h1, "1D").iloc[-60:]; H4 = resample(h1, "4h").iloc[-90:]; H1 = h1.iloc[-120:]
    M15 = m5.resample("15min").agg({"o": "first", "h": "max", "l": "min", "c": "last"}).dropna().iloc[-160:]
    f, ax = plt.subplots(2, 2, figsize=(14, 9))
    for a, b, t in ((ax[0, 0], D1, "日線"), (ax[0, 1], H4, "4 小時"), (ax[1, 0], H1, "1 小時"), (ax[1, 1], M15, "15 分鐘")):
        x = np.arange(len(b)); up = b.c >= b.o
        a.vlines(x, b.l, b.h, color="#666", lw=0.6)
        a.bar(x, (b.c - b.o).abs().clip(lower=1e-9), bottom=np.minimum(b.o, b.c), color=np.where(up, "#2a9d8f", "#e76f51"), width=0.7)
        lo, hi = b.l.min(), b.h.max(); pad = (hi - lo) * 0.08
        if t != "日線":
            for k, v in st["levels"].items():
                if lo - pad <= v <= hi + pad:
                    col = "#1d3557" if "SNR" in k else "#e76f51" if "4H" in k else "#457b9d"
                    a.axhline(v, color=col, lw=0.7, ls="--"); a.text(len(b) + 0.5, v, f"{k} {v}", fontsize=6, color=col, va="center")
        a.axhline(st["price"], color="#6a4c93", lw=0.8)
        a.set_ylim(lo - pad, hi + pad); a.set_xlim(-1, len(b) + 16); a.set_title(t, fontsize=10)
        tk = list(range(0, len(b), max(1, len(b) // 5))); a.set_xticks(tk)
        a.set_xticklabels([b.index[i].tz_convert(TW).strftime("%m-%d %H:%M") for i in tk], fontsize=7)
    f.suptitle(f"{NAME[N]}  {st['price']}   台灣 {pd.Timestamp(st['t']).tz_convert(TW):%m/%d %H:%M}", fontsize=11)
    f.tight_layout(); f.savefig(os.path.join(D, "charts", f"{N}.png"), dpi=80); plt.close(f)


def review_chart(t, m):
    """出場後畫 15 分鐘圖：計畫前 1 天到出場後，標進場、停損、停利"""
    import matplotlib; matplotlib.use("Agg"); import matplotlib.pyplot as plt
    plt.rcParams["font.family"] = ["Noto Sans CJK JP", "Noto Sans CJK TC", "DejaVu Sans"]
    os.makedirs(os.path.join(D, "reviews"), exist_ok=True)
    a = pd.Timestamp(t["t_plan"]) - pd.Timedelta(hours=18); b = pd.Timestamp(t["t_exit"]) + pd.Timedelta(hours=2)
    w = m[(m.index >= a) & (m.index <= b)].resample("15min").agg({"o": "first", "h": "max", "l": "min", "c": "last"}).dropna()
    f, ax = plt.subplots(figsize=(11, 5)); x = np.arange(len(w)); up = w.c >= w.o
    ax.vlines(x, w.l, w.h, color="#666", lw=0.6)
    ax.bar(x, (w.c - w.o).abs().clip(lower=1e-9), bottom=np.minimum(w.o, w.c), color=np.where(up, "#2a9d8f", "#e76f51"), width=0.7)
    for k, v, c in (("進場", t["fill"] or t["entry"], "#6a4c93"), ("停損", t["sl"], "#c0362c"), ("停利", t["tp"], "#0b7a55")):
        ax.axhline(v, color=c, lw=1, ls="--"); ax.text(len(w) + 0.5, v, f"{k} {v}", fontsize=8, color=c, va="center")
    for k, tt, c in (("計畫", t["t_plan"], "#999"), ("成交", t.get("t_fill"), "#6a4c93"), ("出場", t["t_exit"], "#333")):
        if tt:
            i = int(w.index.searchsorted(pd.Timestamp(tt))); ax.axvline(i, color=c, lw=0.8, ls=":"); ax.text(i, ax.get_ylim()[1], k, fontsize=8, color=c, ha="center", va="bottom")
    tk = list(range(0, len(w), max(1, len(w) // 6))); ax.set_xticks(tk)
    ax.set_xticklabels([w.index[i].tz_convert(TW).strftime("%m-%d %H:%M") for i in tk], fontsize=8); ax.set_xlim(-1, len(w) + 10)
    ax.set_title(f"{NAME[t['N']]} {'多' if t['side'] == 1 else '空'}｜{t['status']} {t['R']:+.2f}R", fontsize=11)
    f.tight_layout(); f.savefig(os.path.join(D, "reviews", f"{t['sid']}.png"), dpi=80); plt.close(f)
    t["chart"] = f"trader/reviews/{t['sid']}.png"


# ---------------- 監控與結算 ----------------
def fmt(N, x):
    return f"{x:,.{DIGITS[N]}f}"


def push(text, title):
    try:
        from scanner import send
        send(text, title=title, url=PAGE, group="交易員")
    except Exception as e:
        print("推播失敗", repr(e), file=sys.stderr)


def settle_R(N, side, fill, sl, px_exit):
    risk = abs(fill - sl)
    return round((px_exit - fill) * side / risk - 2 * COST[N] * fill / risk, 3)


def monitor(bars, now):
    plan = load(PLAN, {}); trades = load(TRADES, []); by = {t["sid"]: t for t in trades}; run = load(RUN, {})
    if plan.get("id") and run.get("pushed_plan") != plan["id"]:
        ok = [s for s in plan.get("setups", []) if s.get("risk", {}).get("verdict") != "否決"]
        lines = [plan.get("headline", "")]
        for s in ok:
            lines.append(f"・{NAME[s['N']]} {'多' if s['side'] == 1 else '空'}｜{'限價掛單' if s['type'] == 'limit' else '5 分鐘收盤突破後市價'} {fmt(s['N'], s['entry'])}｜停損 {fmt(s['N'], s['sl'])}｜停利 {fmt(s['N'], s['tp'])}")
        if not ok:
            lines.append("這個時段沒有交易機會。")
        push("\n".join(lines), f"交易員計畫：{plan.get('title', '')}")
        run["pushed_plan"] = plan["id"]
        for s in plan.get("setups", []):
            if s["sid"] in by:
                continue
            t = dict(s); t.update(plan_id=plan["id"], plan_title=plan.get("title", ""), t_plan=plan.get("t"), session=plan.get("session"),
                                  status="否決" if s.get("risk", {}).get("verdict") == "否決" else "等待", fill=None, t_fill=None, t_exit=None, exit=None, R=None, path=dict(mfe=0.0, mae=0.0))
            trades.append(t); by[s["sid"]] = t
    for t in trades:
        if t["status"] not in ("等待", "已觸發", "持倉"):
            continue
        N = t["N"]; m = bars.get(N)
        if m is None or not len(m):
            continue
        side, e, sl, tp = t["side"], t["entry"], t["sl"], t["tp"]
        start = pd.Timestamp(t.get("t_last") or t["t_plan"])
        new = m[m.index >= start]
        for ts, b in new.iterrows():
            bend = ts + pd.Timedelta(minutes=5)
            if t["status"] == "等待":
                if bend > pd.Timestamp(t["valid_until"]):
                    t["status"] = "未成交"; t["t_exit"] = str(bend); break
                if t["type"] == "limit":
                    if (side == 1 and b.h >= tp) or (side == -1 and b.l <= tp):
                        t["status"] = "錯過"; t["t_exit"] = str(bend)
                        push(f"{NAME[N]} 還沒回到 {fmt(N, e)} 就先到停利價，這筆取消，請刪掉限價單。", "交易員：取消")
                        break
                    if (side == 1 and b.l < e) or (side == -1 and b.h > e):
                        t["fill"] = float(min(b.o, e) if side == 1 else max(b.o, e)); t["t_fill"] = str(ts); t["status"] = "持倉"
                        push(f"{NAME[N]} {'多' if side == 1 else '空'} 限價 {fmt(N, e)} 已成交（以價格穿過計）。停損 {fmt(N, sl)}，停利 {fmt(N, tp)}。", "交易員：成交")
                else:  # 突破收盤 → 下一根開盤成交
                    if (side == 1 and b.c > e) or (side == -1 and b.c < e):
                        t["status"] = "已觸發"; t["t_trigger"] = str(bend)
                        push(f"{NAME[N]} 5 分鐘收盤 {fmt(N, b.c)} 已{'站上' if side == 1 else '跌破'} {fmt(N, e)}，請市價{'做多' if side == 1 else '做空'}。停損 {fmt(N, sl)}，停利 {fmt(N, tp)}。", "交易員：進場")
                        continue
            if t["status"] == "已觸發":
                t["fill"] = float(b.o); t["t_fill"] = str(ts); t["status"] = "持倉"
                if (side == 1 and b.o <= sl) or (side == -1 and b.o >= sl):
                    t["status"] = "取消"; t["t_exit"] = str(ts); break
            if t["status"] == "持倉":
                f = t["fill"]; risk = abs(f - sl)
                t["path"]["mfe"] = round(max(t["path"]["mfe"], ((b.h if side == 1 else -b.l) - side * f) / risk), 2)
                t["path"]["mae"] = round(min(t["path"]["mae"], ((b.l if side == 1 else -b.h) - side * f) / risk), 2)
                hit_sl = (b.l <= sl) if side == 1 else (b.h >= sl)
                hit_tp = (b.h >= tp) if side == 1 else (b.l <= tp)
                maxh = pd.Timestamp(t["t_fill"]) + pd.Timedelta(hours=float(t.get("max_hold_h", 24)))
                if hit_sl:
                    t.update(status="停損", exit=sl, t_exit=str(bend))
                elif hit_tp:
                    t.update(status="停利", exit=tp, t_exit=str(bend))
                elif bend >= maxh:
                    t.update(status="時間出場", exit=float(b.c), t_exit=str(bend))
                if t["status"] in ("停損", "停利", "時間出場"):
                    t["R"] = settle_R(N, side, t["fill"], sl, t["exit"])
                    try:
                        review_chart(t, m)
                    except Exception as ex:
                        print("復盤圖失敗", repr(ex), file=sys.stderr)
                    push(f"{NAME[N]} {'多' if side == 1 else '空'} {t['status']}，{t['R']:+.2f}R。請確認平台上的單已結束。", f"交易員：{t['status']}")
                    break
        t["t_last"] = str(m.index[-1])
    save(TRADES, trades); save(RUN, run)


def scan(now=None, draw=None):
    now = now or pd.Timestamp.now(tz="UTC")
    st = load(STATE, {}); st.setdefault("ins", {}); bars = {}
    draw = draw if draw is not None else (now.minute // 5) % 3 == 0
    for N in INS:
        try:
            m5, h1 = fetch(N, now); bars[N] = m5
            s = levels(N, m5, h1, now); st["ins"][N] = s
            if draw:
                chart(N, m5, h1, s)
        except Exception as e:
            print(N, "失敗", repr(e), file=sys.stderr)
            st["ins"].setdefault(N, {})["error"] = repr(e)[:200]
    st["updated"] = str(now); st["nas_basis"] = round(next(iter(_BASIS.values()), 0.0), 1)
    st["note"] = "那斯達克價格＝NQ 期貨減去價差，接近 Vest NAS100；黃金為現貨 XAU/USD；ETH、BTC 為幣安現貨。"
    save(STATE, st)
    monitor(bars, now)
    return st


def sync_branch():
    """分析師／復盤員只能推到 claude/plan 分支：把計畫、復盤、手冊同步回 main"""
    import subprocess as sp
    g = lambda *a: sp.run(["git", *a], cwd=ROOT, capture_output=True, text=True)
    if g("fetch", "-q", "origin", "claude/plan").returncode:
        return
    def show(p):
        r = g("show", f"FETCH_HEAD:docs/trader/{p}")
        return r.stdout if r.returncode == 0 else None
    b = show("plan.json")
    if b:
        try:
            bp = json.loads(b)
            if bp.get("id") and bp.get("id") != load(PLAN, {}).get("id") and bp.get("id") > str(load(PLAN, {}).get("id") or ""):
                save(PLAN, bp)
        except Exception as e:
            print("同步計畫失敗", repr(e), file=sys.stderr)
    ls = g("ls-tree", "--name-only", "FETCH_HEAD", "docs/trader/plans/").stdout.split()
    for f in ls:
        dst = os.path.join(ROOT, f)
        if not os.path.exists(dst):
            os.makedirs(os.path.dirname(dst), exist_ok=True); open(dst, "w", encoding="utf-8").write(show("plans/" + os.path.basename(f)) or "")
    b = show("reviews.json")
    if b:
        try:
            cur = load(os.path.join(D, "reviews.json"), {}); new = json.loads(b); add = {k: v for k, v in new.items() if k not in cur}
            if add:
                cur.update(add); save(os.path.join(D, "reviews.json"), cur)
        except Exception as e:
            print("同步復盤失敗", repr(e), file=sys.stderr)
    b = show("practice.json")
    if b:
        try:
            P = load(os.path.join(D, "practice.json"), {}); have = {r["title"] for r in P.get("reviews", [])}
            add = [r for r in json.loads(b).get("reviews", []) if r["title"] not in have]
            if add:
                P.setdefault("reviews", []).extend(add); save(os.path.join(D, "practice.json"), P)
        except Exception as e:
            print("同步檢討失敗", repr(e), file=sys.stderr)
    b = show("changelog.json")
    if b:
        try:
            if len(json.loads(b)) > len(load(os.path.join(D, "changelog.json"), [])):
                open(os.path.join(D, "changelog.json"), "w", encoding="utf-8").write(b)
                open(os.path.join(D, "handbook.md"), "w", encoding="utf-8").write(show("handbook.md") or "")
        except Exception as e:
            print("同步手冊失敗", repr(e), file=sys.stderr)


def loop(hours):
    import scanner, subprocess as sp
    end = time.time() + hours * 3600
    while time.time() < end:
        try:
            sp.run(["git", "pull", "--rebase", "-q", "-X", "theirs"], cwd=ROOT, capture_output=True)
            sync_branch(); scan(); scanner.commit([D], "交易員監控更新")
        except Exception as e:
            print("本輪失敗:", repr(e), file=sys.stderr)
        nxt = (time.time() // 300 + 1) * 300 + 40
        if nxt > end:
            break
        time.sleep(max(5, nxt - time.time()))


if __name__ == "__main__":
    if "--loop" in sys.argv:
        loop(float(sys.argv[sys.argv.index("--loop") + 1]))
    else:
        s = scan(draw=True); print(json.dumps({k: {kk: vv for kk, vv in v.items() if kk != "levels"} for k, v in s["ins"].items()}, ensure_ascii=False, indent=1))
