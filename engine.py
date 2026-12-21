"""黃金（XAUUSD）多週期 SNR 分析引擎：結構、關鍵價位、擁塞區、折價溢價、新聞、評分。
行情來源：設定 OANDA_TOKEN 時用 OANDA 模擬帳戶（XAU_USD 中間價），否則暫用幣安 PAXGUSDT 代替。"""
import os, json, math, datetime as dt, urllib.request, urllib.parse
import pandas as pd, numpy as np

UTC = dt.timezone.utc
TW = dt.timezone(dt.timedelta(hours=8))
OANDA = os.environ.get("OANDA_TOKEN", "").strip()
TD_KEY = os.environ.get("TWELVEDATA_KEY", "").strip()
TD_SYMBOL = os.environ.get("TD_SYMBOL", "XAU/USD")
# Twelve Data 免費版每天 800 次、每分鐘 8 次：每個週期抓一次最多 500 根並快取，依週期設定重抓間隔（秒）
TD_TTL = {"M1": 60, "M5": 240, "M15": 840, "H1": 840, "H4": 3540, "D": 3540}
TD_IV = {"D": "1day", "H4": "4h", "H1": "1h", "M15": "15min", "M5": "5min", "M1": "1min"}
TD_MIN = {"D": 1440, "H4": 240, "H1": 60, "M15": 15, "M5": 5, "M1": 1}
_cache = {}
TD_CALLS = {"n": 0}
OANDA_HOST = os.environ.get("OANDA_HOST", "https://api-fxpractice.oanda.com")

def _get(url, headers=None, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": "scanner", **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())

GRAN = {"D": ("D", "1d"), "H4": ("H4", "4h"), "H1": ("H1", "1h"), "M15": ("M15", "15m"), "M5": ("M5", "5m"), "M1": ("M1", "1m")}

def _fetch_td(tf):
    import time as _t
    hit = _cache.get(tf)
    if hit and _t.time() - hit[0] < TD_TTL[tf]:
        return hit[1]
    q = {"symbol": TD_SYMBOL, "interval": TD_IV[tf], "outputsize": 500, "timezone": "UTC", "order": "ASC", "apikey": TD_KEY}
    j = _get("https://api.twelvedata.com/time_series?" + urllib.parse.urlencode(q))
    TD_CALLS["n"] += 1
    if j.get("status") != "ok":
        if hit:  # 額度用完或暫時錯誤時，先用快取
            return hit[1]
        raise RuntimeError(f"Twelve Data 錯誤 {j.get('code')}: {j.get('message','')[:120]}")
    d = pd.DataFrame(j["values"])
    d["t"] = pd.to_datetime(d.datetime, utc=True)
    d = d.set_index("t")[["open", "high", "low", "close"]].astype(float)
    d.columns = ["o", "h", "l", "c"]
    now = pd.Timestamp.now(tz="UTC")
    d["done"] = d.index + pd.Timedelta(minutes=TD_MIN[tf]) <= now
    _cache[tf] = (_t.time(), d)
    return d


def fetch(tf, count):
    if TD_KEY:
        return _fetch_td(tf).iloc[-count:]
    if OANDA:
        q = {"granularity": GRAN[tf][0], "count": count, "price": "M"}
        if tf == "D":
            q.update(dailyAlignment=17, alignmentTimezone="America/New_York")
        j = _get(f"{OANDA_HOST}/v3/instruments/XAU_USD/candles?" + urllib.parse.urlencode(q),
                 {"Authorization": f"Bearer {OANDA}"})
        rows = [(c["time"], float(c["mid"]["o"]), float(c["mid"]["h"]), float(c["mid"]["l"]), float(c["mid"]["c"]), c["complete"])
                for c in j["candles"]]
        d = pd.DataFrame(rows, columns=["t", "o", "h", "l", "c", "done"])
        d["t"] = pd.to_datetime(d.t.str[:19], utc=True)
    else:
        j = _get(f"https://data-api.binance.vision/api/v3/klines?symbol=PAXGUSDT&interval={GRAN[tf][1]}&limit={min(count,1000)}")
        d = pd.DataFrame([(int(k[0]), *map(float, k[1:5]), int(k[6])) for k in j], columns=["t", "o", "h", "l", "c", "ct"])
        d["t"] = pd.to_datetime(d.t, unit="ms", utc=True)
        d["done"] = d.ct < int(dt.datetime.now(UTC).timestamp() * 1000)
        d = d.drop(columns="ct")
    return d.set_index("t")

def source_name():
    if TD_KEY: return f"Twelve Data {TD_SYMBOL}"
    return "OANDA XAU/USD" if OANDA else "幣安 PAXG（暫代黃金）"

def atr(d, n=14):
    pc = d.c.shift()
    tr = np.maximum(d.h - d.l, np.maximum((d.h - pc).abs(), (d.l - pc).abs()))
    return float(tr.rolling(n).mean().iloc[-1])

def structure(d):
    """Mr. T 方式：收盤突破前一個尖頂（A）轉多，跌破前一個尖底（V）轉空。回傳方向、最後 A、V 價位與轉向時間"""
    c = d.c.values; t = d.index
    s = 0; lastA = lastV = None; flip_t = None; As = []; Vs = []
    for x in range(2, len(c)):
        p = x - 1
        if c[p] > c[p - 1] and c[p] >= c[x]:
            lastA = c[p]; As.append((t[p], c[p]))
        if c[p] < c[p - 1] and c[p] <= c[x]:
            lastV = c[p]; Vs.append((t[p], c[p]))
        ns = s
        if lastA is not None and c[x] > lastA: ns = 1
        if lastV is not None and c[x] < lastV: ns = -1
        if ns != s: flip_t = t[x]
        s = ns
    return {"dir": s, "A": lastA, "V": lastV, "flip": flip_t.isoformat() if flip_t is not None else None,
            "As": As[-6:], "Vs": Vs[-6:]}

def levels(d, tf, lookback):
    """SNR 價位：A 位（陽轉陰，取收盤轉折）、V 位、吞沒/缺口位（Mr. T）。追蹤新鮮度與角色互換。"""
    d = d.iloc[-lookback:]
    o, h, l, c = d.o.values, d.h.values, d.l.values, d.c.values; t = d.index
    n = len(c); out = []
    for j in range(1, n - 2):
        for typ in ("A", "V"):
            bull_j, bear_j = c[j] > o[j], c[j] < o[j]
            if typ == "A" and not bull_j: continue
            if typ == "V" and not bear_j: continue
            k = j + 1
            if (typ == "A" and not c[k] < o[k]) or (typ == "V" and not c[k] > o[k]): continue
            L = c[j]; kind = "一般"
            # 吞沒：反向 K 線收盤越過 j 的開盤；第一根吞不掉時取吞掉那根的開盤（缺口位）
            for q in range(k, min(k + 3, n)):
                if (typ == "A" and not c[q] < o[q]) or (typ == "V" and not c[q] > o[q]): break
                if (typ == "A" and c[q] < o[j]) or (typ == "V" and c[q] > o[j]):
                    kind = "吞沒" if q == k else "缺口"; L = o[q]; k = q; break
            sweep = (h[j + 1:k + 1].max() > h[j]) if typ == "A" else (l[j + 1:k + 1].min() < l[j])
            # 只留重要價位：Mr. T 的吞沒/缺口位，或折線圖上的波段轉折（前後 3 根收盤的最高/最低）
            win = c[max(0, j - 3):min(n, j + 4)]
            swing = (c[j] >= win.max()) if typ == "A" else (c[j] <= win.min())
            if kind == "一般" and not swing: continue
            # 之後的走勢：新鮮度、角色互換
            fresh = True; touches = 0; flipped = False; miss = 0; first_touch = None
            for q in range(k + 1, n):
                hit = l[q] <= L <= h[q]
                body_cross = (min(o[q], c[q]) < L < max(o[q], c[q])) or ((c[q] - L) * (o[q] - L) < 0)
                if body_cross:
                    flipped = not flipped; fresh = True; touches = 0; miss = 0; first_touch = None
                    continue
                if hit:
                    touches += 1; fresh = False
                    if first_touch is None: first_touch = t[q]
                elif fresh:
                    miss += 1
            out.append({"tf": tf, "price": round(float(L), 2), "type": typ, "kind": kind, "t": t[k].isoformat(),
                        "fresh": fresh, "touches": touches, "flipped": flipped, "miss": miss, "sweep": bool(sweep)})
    return out

def news_today(now):
    """ForexFactory 本週行事曆中，美元高影響數據（未來 36 小時內與過去 2 小時）"""
    try:
        j = _get("https://nfs.faireconomy.media/ff_calendar_thisweek.json")
    except Exception:
        return []
    out = []
    for e in j:
        if e.get("country") != "USD" or e.get("impact") not in ("High",): continue
        try:
            t = dt.datetime.fromisoformat(e["date"]).astimezone(UTC)
        except Exception:
            continue
        if now - dt.timedelta(hours=2) <= t <= now + dt.timedelta(hours=36):
            out.append({"t": t.isoformat(), "tw": t.astimezone(TW).strftime("%m/%d %H:%M"), "title": e["title"],
                        "forecast": e.get("forecast", ""), "previous": e.get("previous", "")})
    return out

def ny_hour(now):
    import zoneinfo
    return now.astimezone(zoneinfo.ZoneInfo("America/New_York"))

def killzone(now):
    n = ny_hour(now); h = n.hour + n.minute / 60
    for nm, a, b in [("亞洲", 20, 24), ("倫敦", 2, 5), ("紐約早盤", 7, 10), ("倫敦收盤", 10, 12), ("紐約午盤", 13.5, 16)]:
        if a <= h < b: return nm
    return None

def analyze(now=None):
    now = now or dt.datetime.now(UTC)
    D = fetch("D", 220); H4 = fetch("H4", 400); H1 = fetch("H1", 500); M15 = fetch("M15", 400); M5 = fetch("M5", 300)
    done = lambda x: x[x.done] if "done" in x else x
    Dd, H4d, H1d, M15d = done(D), done(H4), done(H1), done(M15)
    Dd = Dd[Dd.index.dayofweek < 5]  # 週日只有幾小時的小 K 線，不當成一天（前日高低才正確）
    price = float(M5.c.iloc[-1])
    st = {k: structure(v) for k, v in (("D", Dd.iloc[-120:]), ("H4", H4d.iloc[-200:]), ("H1", H1d.iloc[-200:]), ("M15", M15d.iloc[-200:]))}
    A = {"D": atr(Dd), "H4": atr(H4d), "H1": atr(H1d), "M15": atr(M15d), "M5": atr(done(M5))}
    ema20 = float(Dd.c.ewm(span=20).mean().iloc[-1])
    lv = []
    for tf, d, lb in (("D", Dd, 120), ("H4", H4d, 180), ("H1", H1d, 200), ("M15", M15d, 200)):
        lv += levels(d, tf, lb)
    # 只留新鮮、離現價 3 倍日 ATR 內
    fresh = [x for x in lv if x["fresh"] and x["miss"] >= 3 and abs(x["price"] - price) <= 3 * A["D"]]
    # 擁塞區：相鄰價位距離 < 0.35 倍 H1 ATR 就合併
    tol = 0.35 * A["H1"]; zones = []
    for x in sorted(fresh, key=lambda z: z["price"]):
        if zones and x["price"] - zones[-1]["hi"] <= tol and x["price"] - zones[-1]["lo"] <= 2 * tol:
            z = zones[-1]; z["hi"] = x["price"]; z["lv"].append(x)
        else:
            zones.append({"lo": x["price"], "hi": x["price"], "lv": [x]})
    W = {"D": 4, "H4": 3, "H1": 2, "M15": 1}
    for z in zones:
        tfs = sorted({x["tf"] for x in z["lv"]}, key=lambda s: -W[s])
        z["tfs"] = tfs; z["weight"] = sum(W[x["tf"]] for x in z["lv"]); z["mid"] = round((z["lo"] + z["hi"]) / 2, 2)
        z["side"] = "賣" if z["mid"] > price else "買"
        z["dist_atr"] = round(abs(z["mid"] - price) / A["H1"], 2)
        z["max_miss"] = max(x["miss"] for x in z["lv"]); z["sweep"] = any(x["sweep"] for x in z["lv"])
        z["flip"] = any(x["flipped"] for x in z["lv"])
        z["kinds"] = sorted({x["kind"] for x in z["lv"]})
    # 折價 / 溢價：H1 最近一段（最後 A、V 收盤）
    hi = max(st["H1"]["A"] or price, price); lo = min(st["H1"]["V"] or price, price)
    rngH4 = (float(H4d.h.iloc[-30:].max()), float(H4d.l.iloc[-30:].min()))
    eq = (rngH4[0] + rngH4[1]) / 2
    news = news_today(now)
    # 前日高低、亞洲區間
    pdh, pdl = float(Dd.h.iloc[-1]), float(Dd.l.iloc[-1])
    bias_votes = st["D"]["dir"] + st["H4"]["dir"] + (1 if Dd.c.iloc[-1] > ema20 else -1)
    bias = 1 if bias_votes >= 2 else (-1 if bias_votes <= -2 else 0)
    for z in zones:
        s = 1 if z["side"] == "買" else -1
        chk = {
            "順日線結構": st["D"]["dir"] == s,
            "順4小時結構": st["H4"]["dir"] == s,
            "1小時同向或剛轉向": st["H1"]["dir"] == s,
            "含日線或4小時價位": any(t in ("D", "H4") for t in z["tfs"]),
            "多週期擁塞（2個以上）": len(z["tfs"]) >= 2,
            "位置對（買在折價、賣在溢價）": (z["mid"] < eq) if s == 1 else (z["mid"] > eq),
            "空檔夠（5根以上）": z["max_miss"] >= 5,
        }
        z["checks"] = chk; z["score"] = sum(chk.values()); z["of"] = len(chk)
    zones.sort(key=lambda z: z["dist_atr"])
    near = [z for z in zones if z["dist_atr"] <= 4][:10]
    for z in near:
        z["lv"] = [{k: x[k] for k in ("tf", "price", "type", "kind", "miss", "sweep", "flipped")} for x in z["lv"]]
    return {
        "src": source_name(), "now": now.isoformat(), "tw": now.astimezone(TW).strftime("%m/%d %H:%M"),
        "price": round(price, 2), "killzone": killzone(now),
        "atr": {k: round(v, 2) for k, v in A.items()}, "ema20D": round(ema20, 2),
        "structure": {k: {"dir": v["dir"], "A": v["A"] and round(float(v["A"]), 2), "V": v["V"] and round(float(v["V"]), 2), "flip": v["flip"]} for k, v in st.items()},
        "bias": bias, "pdh": round(pdh, 2), "pdl": round(pdl, 2),
        "h4range": [round(rngH4[1], 2), round(rngH4[0], 2)], "eq": round(eq, 2),
        "zones": near, "news": news,
        "_frames": {"D": Dd, "H4": H4d, "H1": H1d, "M15": M15d, "M5": M5},
    }
