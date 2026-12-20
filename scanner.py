"""日內交易掃描器：每 5 分鐘由 GitHub Actions 執行。
偵測 BTC、ETH、SOL、黃金(PAXG) 的型態 A（亞洲區間順勢突破）、型態 B（紐約開盤區間順勢突破）、
killzone 內掃前日高低後收回；條件成立就推播到 Telegram。另在台灣 08:00、20:00 後送出盤前摘要。
環境變數：TELEGRAM_TOKEN、TELEGRAM_CHAT_ID（GitHub Secrets），ACCOUNT_USD、RISK_PCT（GitHub Variables，可省略）。"""
import json, os, sys, html, urllib.request, urllib.parse, datetime as dt
from zoneinfo import ZoneInfo

BASE = "https://data-api.binance.vision/api/v3/klines"
SYMS = {"BTC": "BTCUSDT", "ETH": "ETHUSDT", "SOL": "SOLUSDT", "黃金": "PAXGUSDT"}
UTC, NY, TW = dt.timezone.utc, ZoneInfo("America/New_York"), ZoneInfo("Asia/Taipei")
ACCOUNT = float(os.environ.get("ACCOUNT_USD") or 10000)
RISK = float(os.environ.get("RISK_PCT") or 0.5) / 100
BOARD = "https://claude.ai/artifact/BEa8zQzkajTT6viKGWDwtX"
PAGE = "https://linmoko99427-dev.github.io/daytrade-scanner/"
STATE, ALERTS = "state.json", "docs/alerts.json"
KZ = [("亞洲盤", 1200, 1440), ("倫敦盤", 120, 300), ("紐約早盤", 420, 600), ("倫敦收盤", 600, 720), ("紐約午後", 810, 960)]


def get(url):
    with urllib.request.urlopen(url, timeout=20) as r:
        return json.load(r)


def kl(sym, iv, limit):
    return [dict(t=dt.datetime.fromtimestamp(x[0] / 1000, UTC), o=float(x[1]), h=float(x[2]), l=float(x[3]),
                 c=float(x[4]), v=float(x[5])) for x in get(f"{BASE}?symbol={sym}&interval={iv}&limit={limit}")]


def ema(vals, n):
    k, e = 2 / (n + 1), vals[0]
    for v in vals[1:]:
        e = v * k + e * (1 - k)
    return e


def fmt(x):
    if x is None:
        return "-"
    return f"{x:,.1f}" if x >= 1000 else (f"{x:,.2f}" if x >= 10 else f"{x:,.4f}")


def ny_min(t):
    n = t.astimezone(NY)
    return n.hour * 60 + n.minute


def killzones(t):
    m = ny_min(t)
    return [z[0] for z in KZ if z[1] <= m < z[2]]


def tw(t):
    return t.astimezone(TW).strftime("%m/%d %H:%M")


def send(text, title="日內盯盤", urgent=False):
    """依設定推播到 Telegram、Bark（iPhone）、ntfy；可同時設定多個。"""
    plain = __import__("re").sub(r"<[^>]+>", "", html.unescape(text))
    sent = False
    tok, chat = os.environ.get("TELEGRAM_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if tok and chat:
        sent = True
        data = urllib.parse.urlencode({"chat_id": chat, "text": text, "parse_mode": "HTML",
                                       "disable_web_page_preview": "true"}).encode()
        try:
            urllib.request.urlopen(f"https://api.telegram.org/bot{tok}/sendMessage", data=data, timeout=20).read()
        except Exception as e:
            print("Telegram 傳送失敗:", type(e).__name__, file=sys.stderr)
    bark = (os.environ.get("BARK_KEY") or "").strip()
    if bark.startswith("http"):  # 貼了完整網址也可以：取出 api.day.app/ 後面的 key
        bark = bark.split("api.day.app/", 1)[-1].strip("/").split("/")[0]
    if bark:
        sent = True
        body = json.dumps({"title": title, "body": plain, "group": "日內盯盤", "url": PAGE or BOARD,
                           "level": "timeSensitive" if urgent else "active", "sound": "alarm" if urgent else "bell"}).encode()
        try:
            req = urllib.request.Request(f"https://api.day.app/{bark}", data=body, headers={"Content-Type": "application/json; charset=utf-8"})
            urllib.request.urlopen(req, timeout=20).read()
        except Exception as e:
            print("Bark 傳送失敗:", type(e).__name__, file=sys.stderr)
    topic = os.environ.get("NTFY_TOPIC")
    if topic:
        sent = True
        body = json.dumps({"topic": topic, "title": title, "message": plain, "priority": 5 if urgent else 3,
                           "click": PAGE or BOARD}).encode()
        try:
            urllib.request.urlopen(urllib.request.Request("https://ntfy.sh", data=body, headers={"Content-Type": "application/json"}), timeout=20).read()
        except Exception as e:
            print("ntfy 傳送失敗:", type(e).__name__, file=sys.stderr)
    if not sent:
        print("（未設定任何推播，只印出）\n" + plain)


def size_line(entry, stop):
    dist = abs(entry - stop)
    if not dist:
        return ""
    usd = ACCOUNT * RISK
    qty = usd / dist
    notional = qty * entry
    return (f"部位（帳戶 {ACCOUNT:,.0f}、風險 {RISK*100:.2f}%）：最多虧 {usd:,.0f} USD，"
            f"數量 {qty:.4g}，名目 {notional:,.0f} USD，約 {notional/ACCOUNT:.1f} 倍")


def analyse(name, sym, now):
    d = kl(sym, "1d", 60)
    m5 = kl(sym, "5m", 600)
    m5 = [b for b in m5 if b["t"] + dt.timedelta(minutes=5) <= now]  # 只用已收盤 K 線
    closed = d[:-1]
    e20 = ema([x["c"] for x in closed], 20)
    bias = 1 if closed[-1]["c"] > e20 else -1
    today = now.date()
    tb = [b for b in m5 if b["t"].date() == today]
    asia = [b for b in tb if b["t"].hour < 6]
    vw = None
    if tb:
        vv = sum(b["v"] for b in tb)
        vw = sum((b["h"] + b["l"] + b["c"]) / 3 * b["v"] for b in tb) / vv if vv else None
    nyd = now.astimezone(NY).date()
    s0 = dt.datetime.combine(nyd, dt.time(9, 30), NY).astimezone(UTC)
    s1, s2 = s0 + dt.timedelta(minutes=30), s0 + dt.timedelta(hours=3, minutes=30)
    orb = [b for b in m5 if s0 <= b["t"] < s1]
    return dict(name=name, sym=sym, price=m5[-1]["c"], e20=e20, bias=bias, pdh=closed[-1]["h"], pdl=closed[-1]["l"],
                vwap=vw, tb=tb, m5=m5, today=str(today), nyd=str(nyd), s1=s1, s2=s2,
                asiaH=max(b["h"] for b in asia) if len(asia) >= 60 else None,
                asiaL=min(b["l"] for b in asia) if len(asia) >= 60 else None,
                orbH=max(b["h"] for b in orb) if len(orb) == 6 else None,
                orbL=min(b["l"] for b in orb) if len(orb) == 6 else None)


def first_break(bars, H, L):
    for b in bars:
        if b["c"] > H:
            return b, 1
        if b["c"] < L:
            return b, -1
    return None, 0


def check(a, now, fired):
    out = []
    weekend = now.astimezone(NY).weekday() >= 5
    if weekend:  # 週末不交易，也不發提醒
        return out
    bias_txt = "偏多" if a["bias"] > 0 else "偏空"

    def setup(key, label, H, L, bars):
        if H is None or key in fired:
            return
        b, side = first_break(bars, H, L)
        if not b:
            return
        fired[key] = now.isoformat()
        stop = L if side > 0 else H
        entry = b["c"]
        risk = abs(entry - stop)
        target = entry + side * 3 * risk
        drift = side * (a["price"] - entry) / risk if risk else 0
        dir_txt = "做多" if side > 0 else "做空"
        if side != a["bias"]:
            out.append(dict(kind="info", title=f"{a['name']} {label}：逆勢突破，不做",
                            body=f"往{'上' if side > 0 else '下'}突破，但日線{bias_txt}；可能是假突破，留意收回。", t=b["t"]))
            return
        if not 0.0015 <= risk / entry <= 0.03:
            out.append(dict(kind="info", title=f"{a['name']} {label}{dir_txt}：停損 {risk/entry*100:.2f}% 超出範圍，不做",
                            body="回測只採用停損距離 0.15%–3% 的訊號；區間太窄容易被雜訊洗掉，太寬則報酬比不划算。", t=b["t"]))
            return
        if weekend:
            out.append(dict(kind="info", title=f"{a['name']} {label}{dir_txt}：週末，手冊建議不做",
                            body=f"進場 {fmt(entry)} 停損 {fmt(stop)} 目標 {fmt(target)}", t=b["t"]))
            return
        warn = "\n⚠️ 價格已離進場價超過 0.5R，不追，等回測。" if drift > 0.5 else ""
        out.append(dict(kind="go", title=f"{a['name']} {label}　{dir_txt}",
                        body=(f"觸發 K 線 {tw(b['t'])}（台灣）收盤 {fmt(entry)}，現價 {fmt(a['price'])}\n"
                              f"進場 {fmt(entry)}｜停損 {fmt(stop)}（{risk/entry*100:.2f}%）｜目標 3R {fmt(target)}\n"
                              f"{size_line(entry, stop)}\n日線{bias_txt}，順勢。下單前先過主觀檢查。{warn}"),
                        t=b["t"], entry=entry, stop=stop, target=target))

    # 型態 A：UTC 06–11 突破亞洲區間
    setup("A" + a["today"] + a["name"], "型態 A（亞洲區間）", a["asiaH"], a["asiaL"],
          [b for b in a["tb"] if 6 <= b["t"].hour < 11])
    # 型態 B：紐約 10:00–13:00 突破開盤區間
    setup("B" + a["nyd"] + a["name"], "型態 B（紐約開盤區間）", a["orbH"], a["orbL"],
          [b for b in a["m5"] if a["s1"] <= b["t"] < a["s2"]])
    # 掃前日高低後收回（killzone 內、最近 30 分鐘）
    recent = [] if weekend else [b for b in a["tb"] if b["t"] >= now - dt.timedelta(minutes=35) and killzones(b["t"])]
    for b in recent:
        if b["h"] > a["pdh"] > b["c"] and ("SH" + a["today"] + a["name"]) not in fired:
            fired["SH" + a["today"] + a["name"]] = now.isoformat()
            out.append(dict(kind="info", title=f"{a['name']} 掃過前日高點後收回",
                            body=f"前日高 {fmt(a['pdh'])}，K 線 {tw(b['t'])} 收 {fmt(b['c'])}。日線{bias_txt}"
                                 + ("，可留意轉弱的空單機會。" if a["bias"] < 0 else "，逆日線方向，只觀察。"), t=b["t"]))
        if b["l"] < a["pdl"] < b["c"] and ("SL" + a["today"] + a["name"]) not in fired:
            fired["SL" + a["today"] + a["name"]] = now.isoformat()
            out.append(dict(kind="info", title=f"{a['name']} 掃過前日低點後收回",
                            body=f"前日低 {fmt(a['pdl'])}，K 線 {tw(b['t'])} 收 {fmt(b['c'])}。日線{bias_txt}"
                                 + ("，可留意轉強的多單機會。" if a["bias"] > 0 else "，逆日線方向，只觀察。"), t=b["t"]))
    return out


def summary(res, now, label):
    lines = [f"<b>{label}</b>　{tw(now)}（台灣）"]
    for a in res:
        lines.append(f"\n<b>{html.escape(a['name'])}</b> {fmt(a['price'])}　日線{'偏多' if a['bias'] > 0 else '偏空'}（EMA20 {fmt(a['e20'])}）"
                     f"\n前日高 {fmt(a['pdh'])}／低 {fmt(a['pdl'])}　VWAP {fmt(a['vwap'])}"
                     + (f"\n亞洲區間 {fmt(a['asiaL'])}–{fmt(a['asiaH'])}" if a["asiaH"] else "")
                     + (f"\n紐約開盤區間 {fmt(a['orbL'])}–{fmt(a['orbH'])}" if a["orbH"] else ""))
    lines.append(f"\n詳細劇本：{BOARD}")
    return "\n".join(lines)


def main():
    now = dt.datetime.fromisoformat(os.environ["SCAN_NOW"]) if os.environ.get("SCAN_NOW") else dt.datetime.now(UTC)
    try:
        state = json.load(open(STATE))
    except Exception:
        state = {}
    fired = state.get("fired", {})
    try:
        alerts = json.load(open(ALERTS))
    except Exception:
        alerts = []
    res, new = [], []
    for n, s in SYMS.items():
        try:
            a = analyse(n, s, now)
            res.append(a)
            new += check(a, now, fired)
        except Exception as e:
            print(n, "失敗:", e, file=sys.stderr)
    for x in new:
        icon = "🟢" if x["kind"] == "go" else "🟡"
        send(f"{icon} <b>{html.escape(x['title'])}</b>\n{html.escape(x['body'])}\n\n盤勢板：{BOARD}",
             title=f"{icon} {x['title']}", urgent=x["kind"] == "go")
        alerts.insert(0, dict(time=now.isoformat(), bar=tw(x["t"]), kind=x["kind"], title=x["title"], body=x["body"]))
    # 盤前摘要：台灣 08:00 與 20:00 之後各一次（週一到週五）
    twn = now.astimezone(TW)
    for hh, label in [(8, "亞洲盤前摘要"), (20, "紐約盤前摘要")]:
        key = f"S{twn:%Y%m%d}{hh}"
        if twn.weekday() < 5 and hh <= twn.hour < hh + 2 and key not in fired and res:
            fired[key] = now.isoformat()
            send(summary(res, now, label), title=label)
    # 只保留 10 天內的紀錄
    cutoff = (now - dt.timedelta(days=10)).isoformat()
    old = dict(fired)
    try:
        old = json.load(open(STATE)).get("fired", {})
    except Exception:
        old = {}
    state = {"fired": {k: v for k, v in fired.items() if v >= cutoff}, "last_run": now.isoformat()}
    if new or state["fired"] != old:
        json.dump(state, open(STATE, "w"), ensure_ascii=False, indent=1)
        os.makedirs("docs", exist_ok=True)
        json.dump(alerts[:100], open(ALERTS, "w"), ensure_ascii=False, indent=1)
    print(f"{tw(now)} 掃描完成，新提醒 {len(new)} 則")


def commit():
    import subprocess as sp
    run = lambda *a: sp.run(a, capture_output=True, text=True)
    run("git", "add", "-A", STATE, ALERTS)
    if run("git", "diff", "--cached", "--quiet").returncode == 0:
        return
    run("git", "commit", "-q", "-m", "掃描紀錄更新")
    for _ in range(3):
        if run("git", "pull", "--rebase", "-q").returncode == 0 and run("git", "push", "-q").returncode == 0:
            return
        __import__("time").sleep(5)


def loop(hours):
    """連續運行：每根 5 分鐘 K 線收盤後 20 秒掃描一次，直到時間用完。"""
    import time
    end = time.time() + hours * 3600
    while time.time() < end:
        try:
            main()
            commit()
        except Exception as e:
            print("本輪失敗:", e, file=sys.stderr)
        nxt = (time.time() // 300 + 1) * 300 + 20
        if nxt > end:
            break
        time.sleep(max(5, nxt - time.time()))


if __name__ == "__main__":
    if "--loop" in sys.argv:
        loop(float(sys.argv[sys.argv.index("--loop") + 1]))
    elif "--test" in sys.argv:
        send("✅ 掃描器測試訊息：推播設定成功。之後條件成立時會在這裡通知你。", title="✅ 測試成功", urgent=True)
    else:
        main()
