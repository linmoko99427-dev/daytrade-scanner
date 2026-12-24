"""黃金日內掃描器（每 5 分鐘）：
1) 讀取 Claude 盤前計畫（docs/plan.json），只盯計畫裡的價位；沒有計畫時只盯系統高分價位。
2) 價格到位並出現確認時，推播完整的進出場建議。
3) 追蹤每一筆建議的結果（停損、目標一、目標二、保本、時間出場），寫進紀錄。"""
import os, sys, json, html, time, datetime as dt, urllib.request, urllib.parse
import engine

UTC, TW = engine.UTC, engine.TW
ROOT = os.path.dirname(os.path.abspath(__file__))
STATE = os.path.join(ROOT, "state.json")
DOCS = os.path.join(ROOT, "docs")
PLAN = os.path.join(DOCS, "plan.json")
SNAP = os.path.join(DOCS, "state.json")
ALERTS = os.path.join(DOCS, "alerts.json")
JOURNAL = os.path.join(DOCS, "journal.json")
PAGE = os.environ.get("PAGE_URL", "https://linmoko99427-dev.github.io/daytrade-scanner/")
BOARD = PAGE
ACCOUNT = float(os.environ.get("ACCOUNT_USD") or 5000)
RISK = float(os.environ.get("RISK_PCT") or 0.5)


def load(p, d):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return d


def save(p, x):
    with open(p, "w", encoding="utf-8") as f:
        json.dump(x, f, ensure_ascii=False, indent=1, default=str)


def send(text, title="黃金盯盤", urgent=False, url=None, group=None):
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
    if bark.startswith("http"):
        bark = bark.split("api.day.app/", 1)[-1].strip("/").split("/")[0]
    if bark:
        sent = True
        body = json.dumps({"title": title, "body": plain, "group": group or "黃金盯盤", "url": url or PAGE,
                           "level": "active", "sound": "bell"}).encode()
        try:
            req = urllib.request.Request(f"https://api.day.app/{bark}", data=body, headers={"Content-Type": "application/json; charset=utf-8"})
            urllib.request.urlopen(req, timeout=20).read()
        except Exception as e:
            print("Bark 傳送失敗:", type(e).__name__, file=sys.stderr)
    topic = os.environ.get("NTFY_TOPIC")
    if topic:
        sent = True
        body = json.dumps({"topic": topic, "title": title, "message": plain, "priority": 5 if urgent else 3, "click": url or PAGE}).encode()
        try:
            urllib.request.urlopen(urllib.request.Request("https://ntfy.sh", data=body, headers={"Content-Type": "application/json"}), timeout=20).read()
        except Exception as e:
            print("ntfy 傳送失敗:", type(e).__name__, file=sys.stderr)
    if not sent:
        print("（未設定任何推播，只印出）\n" + plain)


def market_open(now):
    """黃金休市：紐約週五 17:00 到週日 18:00，以及每天 17:00–18:00"""
    n = engine.ny_hour(now)
    wd, h = n.weekday(), n.hour
    if wd == 5: return False
    if wd == 4 and h >= 17: return False
    if wd == 6 and h < 18: return False
    if h == 17: return False
    return True


def tw(t):
    return t.astimezone(TW).strftime("%m/%d %H:%M")


def push_alert(st, a):
    al = load(ALERTS, [])
    al.insert(0, a)
    save(ALERTS, al[:100])


def watch_list(a, plan, now):
    """要盯的價位：有效的盤前計畫優先；沒有計畫時，只用系統評分 6 分以上的價位"""
    out = []
    if plan and plan.get("valid_until") and dt.datetime.fromisoformat(plan["valid_until"]) > now:
        for i, z in enumerate(plan.get("zones", [])):
            if not z.get("active", True):
                continue
            # 對照系統評分
            sc = None
            for s in a["zones"]:
                if s["lo"] - 0.3 * a["atr"]["H1"] <= z["hi"] and s["hi"] + 0.3 * a["atr"]["H1"] >= z["lo"]:
                    sc = max(sc or 0, s["score"])
            out.append({"id": f"P{plan.get('id','')}-{i}", "lo": float(z["lo"]), "hi": float(z["hi"]), "side": z["side"],
                        "src": "計畫", "note": z.get("note", ""), "confirm": z.get("confirm", ""),
                        "score": sc, "tp": z.get("tp", [])})
        return out, True
    for s in a["zones"]:
        if s["score"] >= 6 and s["dist_atr"] <= 3:
            out.append({"id": f"S{s['side']}{s['mid']:.0f}", "lo": s["lo"], "hi": s["hi"], "side": s["side"], "src": "系統",
                        "note": "、".join(k for k, v in s["checks"].items() if v), "confirm": "", "score": s["score"], "tp": []})
    return out, False


def targets(a, side, entry, risk, plan_tp):
    """目標：計畫指定的優先；否則找反方向的價位（新鮮價位、前日高低、1 小時結構點、4 小時區間邊）"""
    s = 1 if side == "買" else -1
    cands = [float(x) for x in plan_tp]
    if not cands:
        for z in a["zones"]:
            if (z["mid"] - entry) * s > 0:
                cands.append(z["lo"] if s == 1 else z["hi"])
        for k in ("pdh", "pdl"):
            cands.append(a[k])
        st = a["structure"]["H1"]
        cands += [x for x in (st["A"], st["V"]) if x]
        cands += a["h4range"]
    cands = sorted({round(c, 2) for c in cands if (c - entry) * s > 0.3 * risk}, key=lambda c: abs(c - entry))
    first = cands[0] if cands else None
    tp1 = next((c for c in cands if abs(c - entry) >= 1.5 * risk), entry + s * 2 * risk)
    tp2 = next((c for c in cands if abs(c - entry) >= abs(tp1 - entry) + 1.0 * risk), entry + s * max(3.5 * risk, abs(tp1 - entry) + 1.5 * risk))
    return first, round(tp1, 2), round(tp2, 2)


def news_block(a, now, before=45, after=30):
    for n in a["news"]:
        t = dt.datetime.fromisoformat(n["t"])
        m = (t - now).total_seconds() / 60
        if -after <= m <= before:
            return n, m
    return None, None


def next_news(a, now):
    fut = [n for n in a["news"] if dt.datetime.fromisoformat(n["t"]) > now]
    return fut[0] if fut else None


def size_text(entry, stop):
    risk_usd = ACCOUNT * RISK / 100
    oz = risk_usd / abs(entry - stop)
    return f"每筆風險 {RISK}% = {risk_usd:.0f} 美元 → 約 {oz:.1f} 盎司（{oz/100:.2f} 手，1 手 = 100 盎司）"


def check_triggers(a, st, watch, now, M5):
    """在最後一根已收盤的 5 分鐘 K 線上，檢查每個價位：接近、確認、跌破"""
    bars = M5[M5.done] if "done" in M5 else M5
    last = bars.iloc[-1]; recent = bars.iloc[-6:]
    aM15, aH1 = a["atr"]["M15"], a["atr"]["H1"]
    today = now.astimezone(TW).strftime("%Y%m%d")
    fired = st.setdefault("fired", {})
    out = []
    lost_today = any(t["result"] in ("停損",) and t["day"] == today for t in st.get("closed", []))
    for z in watch:
        s = 1 if z["side"] == "買" else -1
        edge = z["hi"] if s == 1 else z["lo"]   # 先碰到的那一邊
        far = z["lo"] if s == 1 else z["hi"]
        key = z["id"] + today
        if fired.get(key + "broken"):
            continue
        # 跌破（買）/ 突破（賣）：收盤越過價位遠端 0.3 倍 1 小時 ATR → 價位失效
        if (last.c - far) * s < -0.3 * aH1:
            if fired.get(key + "touch") and not fired.get(key + "broken"):
                out.append(("info", z, f"🔴 {z['side']}方價位 {z['lo']:.1f}–{z['hi']:.1f} 已被收盤{'跌破' if s==1 else '突破'}，取消這個價位。"))
            fired[key + "broken"] = now.isoformat()
            continue
        # 接近提醒
        dist = (last.c - edge) * s
        if 0 < dist <= 0.5 * aH1 and not fired.get(key + "near") and not fired.get(key + "touch"):
            fired[key + "near"] = now.isoformat()
            out.append(("near", z, None))
        touched = (recent.l.min() <= edge) if s == 1 else (recent.h.max() >= edge)
        if touched and not fired.get(key + "touch"):
            fired[key + "touch"] = now.isoformat()
        # 確認：碰到價位後，這根 5 分鐘 K 線收在價位之外（影線收回），且是同方向 K 線
        if touched and not fired.get(key + "go"):
            ref = (z["lo"] + z["hi"]) / 2 if z["hi"] - z["lo"] > 0 else edge
            ok = (last.c - ref) * s > 0 and (last.c - last.o) * s > 0
            if ok:
                ext = recent.l.min() if s == 1 else recent.h.max()
                stop = ext - s * 0.15 * aM15
                entry = float(last.c)
                risk = abs(entry - stop)
                if risk < 0.5 * aM15:
                    stop = entry - s * 0.5 * aM15; risk = abs(entry - stop)
                first, tp1, tp2 = targets(a, z["side"], entry, risk, z.get("tp", []))
                reason = None
                if risk > 1.5 * aH1:
                    reason = f"停損距離 {risk:.1f} 太大（超過 1.5 倍 1 小時 ATR）"
                elif first is not None and abs(first - entry) < 1.2 * risk:
                    reason = f"前方 {first:.1f} 就有反向價位，空間不到 1.2R"
                nb, m = news_block(a, now)
                if nb:
                    reason = f"{'即將公布' if m > 0 else '剛公布'} {nb['title']}（{nb['tw']}），新聞前後不進場"
                if lost_today:
                    reason = "今天已經停損一筆，依紀律停手"
                fired[key + "go"] = now.isoformat()
                if reason:
                    out.append(("skip", z, f"⚪ {z['side']}方價位 {z['lo']:.1f}–{z['hi']:.1f} 出現確認，但不做：{reason}。"))
                else:
                    out.append(("go", z, dict(side=z["side"], entry=round(entry, 2), stop=round(stop, 2), tp1=tp1, tp2=tp2,
                                             risk=round(risk, 2), ext=round(float(ext), 2))))
    return out


def track(st, now, M5):
    """追蹤進行中的建議：依 5 分鐘高低點判斷先碰停損還是目標"""
    bars = M5[M5.done] if "done" in M5 else M5
    msgs = []
    still = []
    for t in st.get("open", []):
        s = 1 if t["side"] == "買" else -1
        t0 = dt.datetime.fromisoformat(t["t"])
        seg = bars[bars.index > t0]
        if t.get("checked"):
            seg = seg[seg.index > dt.datetime.fromisoformat(t["checked"])]
        done = None
        for ts, b in seg.iterrows():
            lo, hi = b.l, b.h
            adv = (t["stop"] - lo) if s == 1 else (hi - t["stop"])
            if (lo <= t["stop"]) if s == 1 else (hi >= t["stop"]):
                done = ("保本" if t.get("tp1_hit") else "停損", t["stop"], ts); break
            if not t.get("tp1_hit") and ((hi >= t["tp1"]) if s == 1 else (lo <= t["tp1"])):
                t["tp1_hit"] = ts.isoformat(); t["stop"] = t["entry"]
                msgs.append(f"🎯 目標一到價 {t['tp1']}：先平一半，停損移到進場價 {t['entry']}（保本）。")
            if t.get("tp1_hit") and ((hi >= t["tp2"]) if s == 1 else (lo <= t["tp2"])):
                done = ("目標二", t["tp2"], ts); break
            t["checked"] = ts.isoformat()
        # 時間出場：紐約 16:45 或新聞前
        ny = engine.ny_hour(now)
        if not done and ny.hour == 16 and ny.minute >= 45:
            done = ("時間出場", float(bars.c.iloc[-1]), bars.index[-1])
        if done:
            res, px, ts = done
            r_part = (abs(t["tp1"] - t["entry"]) / t["risk"]) * 0.5 if t.get("tp1_hit") else 0
            r_rest = ((px - t["entry"]) * s / t["risk"]) * (0.5 if t.get("tp1_hit") else 1)
            R = round(r_part + r_rest, 2)
            t.update(result=res, exit=round(px, 2), exit_t=ts.isoformat(), R=R)
            st.setdefault("closed", []).append(t)
            j = load(JOURNAL, []); j.insert(0, t); save(JOURNAL, j[:500])
            msgs.append(f"{'✅' if R > 0 else ('➖' if R == 0 else '❌')} 黃金{t['side']}單結束：{res} {px:.2f}，結果 {R:+.2f}R。")
        else:
            still.append(t)
    st["open"] = still
    st["closed"] = st.get("closed", [])[-50:]
    return msgs


def plan_notice(st, plan):
    if not plan or plan.get("id") == st.get("plan_notified"):
        return None
    st["plan_notified"] = plan.get("id")
    lines = [f"🧭 <b>{html.escape(plan.get('title','盤前計畫'))}</b>", html.escape(plan.get("headline", ""))]
    for z in plan.get("zones", []):
        lines.append(f"• {z['side']} {float(z['lo']):.1f}–{float(z['hi']):.1f}：{html.escape(z.get('note',''))}")
    if plan.get("no_trade"):
        lines.append("不做：" + html.escape(plan["no_trade"]))
    return "\n".join(lines)


def main(now=None):
    now = now or dt.datetime.now(UTC)
    st = load(STATE, {})
    plan = load(PLAN, None)
    if not market_open(now):
        print(tw(now), "休市"); return st, None
    a = engine.analyze(now)
    M5 = a.pop("_frames")["M5"]
    watch, has_plan = watch_list(a, plan, now)
    msgs = track(st, now, M5)
    pn = plan_notice(st, plan) if has_plan else None
    if pn:
        send(pn, title="盤前計畫")
    for kind, z, info in check_triggers(a, st, watch, now, M5):
        q = "A" if (z["src"] == "計畫" and (z["score"] or 0) >= 5) else "B"
        head = f"黃金 {z['lo']:.1f}–{z['hi']:.1f}（{z['src']}價位{'' if z['score'] is None else f'，評分 {z['score']}/7'}）"
        if kind == "near":
            txt = f"🟡 價格接近{z['side']}方價位 {head}\n現價 {a['price']:.2f}，準備等確認，先不要掛單追。\n{html.escape(z['note'])}"
            send(txt, title="接近價位")
            push_alert(st, dict(t=now.isoformat(), tw=tw(now), kind="near", title=f"接近{z['side']}方價位", body=txt))
        elif kind in ("skip", "info"):
            send(info, title="價位更新")
            push_alert(st, dict(t=now.isoformat(), tw=tw(now), kind=kind, title="價位更新", body=info))
        else:
            g = info; s = 1 if g["side"] == "買" else -1
            nn = next_news(a, now)
            lines = [
                f"🟢 <b>黃金 {'做多' if s==1 else '做空'}（品質 {q}）</b>",
                f"價位：{head}",
                f"進場：市價 {g['entry']:.2f}（或掛 {z['hi'] if s==1 else z['lo']:.2f} 等回測）",
                f"停損：{g['stop']:.2f}（{'低點' if s==1 else '高點'} {g['ext']:.2f} 外，距離 {g['risk']:.2f}）",
                f"目標一：{g['tp1']:.2f}（{abs(g['tp1']-g['entry'])/g['risk']:.1f}R）→ 平一半，停損移到進場價",
                f"目標二：{g['tp2']:.2f}（{abs(g['tp2']-g['entry'])/g['risk']:.1f}R）",
                f"出場紀律：紐約 16:45 前未結束就平倉" + (f"；{nn['tw']} {html.escape(nn['title'])} 前 10 分鐘出場或保本" if nn else ""),
                size_text(g["entry"], g["stop"]),
                f"理由：{html.escape(z['note'] or '')}",
                f"價格已離進場價超過 0.5R 就不要追。",
            ]
            txt = "\n".join(lines)
            send(txt, title=f"黃金{'做多' if s==1 else '做空'}機會", urgent=True)
            today = now.astimezone(TW).strftime("%Y%m%d")
            st.setdefault("open", []).append(dict(id=z["id"], t=now.isoformat(), tw=tw(now), day=today, q=q, src=z["src"], **g))
            push_alert(st, dict(t=now.isoformat(), tw=tw(now), kind="go", title=f"黃金{'做多' if s==1 else '做空'}（{q}）", body=txt))
    for m in msgs:
        send(m, title="持倉更新")
        push_alert(st, dict(t=now.isoformat(), tw=tw(now), kind="trade", title="持倉更新", body=m))
    # 清理舊紀錄
    cut = (now - dt.timedelta(days=5)).isoformat()
    st["fired"] = {k: v for k, v in st.get("fired", {}).items() if v > cut}
    save(STATE, st)
    snap = {k: v for k, v in a.items()}
    snap.update(watch=watch, plan_active=has_plan, open=st.get("open", []), updated=now.isoformat())
    save(SNAP, snap)
    print(tw(now), a["src"], a["price"], "盯", len(watch), "個價位", "計畫" if has_plan else "系統")
    return st, a


def charts(now=None):
    import charts as C
    C.render(DOCS)


def commit(paths, msg="掃描紀錄更新"):
    import subprocess as sp
    run = lambda *a: sp.run(a, capture_output=True, text=True, cwd=ROOT)
    run("git", "add", "-A", *paths)
    if run("git", "diff", "--cached", "--quiet").returncode == 0:
        return
    run("git", "commit", "-q", "-m", msg)
    for _ in range(3):
        if run("git", "pull", "--rebase", "-q", "-X", "theirs").returncode == 0 and run("git", "push", "-q").returncode == 0:
            return
        time.sleep(5)


def sync_plan():
    """盤前計畫由 Claude 推到 claude/plan 分支；複製到 docs/plan.json 讓掃描器與網頁使用"""
    import subprocess as sp
    if sp.run(["git", "fetch", "-q", "origin", "claude/plan"], cwd=ROOT, capture_output=True).returncode != 0:
        return
    r = sp.run(["git", "show", "FETCH_HEAD:docs/plan.json"], cwd=ROOT, capture_output=True, text=True)
    if r.returncode != 0:
        return
    try:
        new = json.loads(r.stdout)
    except Exception:
        return
    if new != load(PLAN, None):
        save(PLAN, new)


def loop(hours):
    import subprocess as sp
    end = time.time() + hours * 3600
    last_pub = 0; last_chart = 0
    while time.time() < end:
        try:
            sp.run(["git", "pull", "--rebase", "-q", "-X", "theirs"], cwd=ROOT, capture_output=True)
            sync_plan()
            alerts_before = len(load(ALERTS, []))
            st, a = main()
            event = len(load(ALERTS, [])) != alerts_before
            if a and time.time() - last_chart > 1800:
                try:
                    charts(); last_chart = time.time()
                except Exception as e:
                    print("畫圖失敗:", e, file=sys.stderr)
            if event or time.time() - last_pub > 900:
                commit([STATE, SNAP, ALERTS, JOURNAL, PLAN, os.path.join(DOCS, "charts")]); last_pub = time.time()
        except Exception as e:
            print("本輪失敗:", repr(e), file=sys.stderr)
        nxt = (time.time() // 300 + 1) * 300 + 20
        if nxt > end:
            break
        time.sleep(max(5, nxt - time.time()))


if __name__ == "__main__":
    if "--test" in sys.argv:
        send("✅ 測試成功：黃金掃描器的推播設定正常。", title="測試推播")
    elif "--loop" in sys.argv:
        loop(float(sys.argv[sys.argv.index("--loop") + 1]))
    elif "--charts" in sys.argv:
        charts()
    else:
        main()
