"""畫出黃金多週期 K 線圖（日線、4 小時、1 小時、15 分鐘），標上新鮮價位區、結構點與計畫價位，給 Claude 盤前看圖分析，也顯示在手機網頁。"""
import os, json, datetime as dt
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle
import engine

N = {"D": 90, "H4": 120, "H1": 150, "M15": 160}
TITLE = {"D": "日線", "H4": "4 小時", "H1": "1 小時", "M15": "15 分鐘"}


def _font():
    from matplotlib import font_manager as fm
    for name in ("Noto Sans CJK TC", "Noto Sans CJK JP", "Noto Sans CJK SC", "WenQuanYi Zen Hei", "Droid Sans Fallback"):
        if any(name in f.name for f in fm.fontManager.ttflist):
            plt.rcParams["font.family"] = name; return
_font()


def render(docs):
    out = os.path.join(docs, "charts"); os.makedirs(out, exist_ok=True)
    try:
        snap = json.load(open(os.path.join(docs, "state.json"), encoding="utf-8"))
    except Exception:
        snap = {}
    try:
        plan = json.load(open(os.path.join(docs, "plan.json"), encoding="utf-8"))
    except Exception:
        plan = {}
    allv = []
    frames = {}
    for tf, cnt in (("D", 200), ("H4", 300), ("H1", 400), ("M15", 400)):
        d = engine.fetch(tf, cnt)
        frames[tf] = d
        lv = [x for x in engine.levels(d[d.done], tf, {"D": 120, "H4": 180, "H1": 200, "M15": 200}[tf]) if x["fresh"] and x["miss"] >= 3]
        a1 = engine.atr(d[d.done]); keep = []
        for x in sorted(lv, key=lambda v: -v["miss"]):   # 同週期太近的價位只留一條
            if all(abs(x["price"] - y["price"]) > 0.25 * a1 for y in keep): keep.append(x)
        allv += keep
    col = {"D": "#7b1fa2", "H4": "#1565c0", "H1": "#2e7d32", "M15": "#9e9e9e"}
    for tf in ("D", "H4", "H1", "M15"):
        d = frames[tf].iloc[-N[tf]:]
        fig, ax = plt.subplots(figsize=(11, 5.5), dpi=100)
        x = range(len(d))
        w = 0.6
        for i, (o, h, l, c) in enumerate(zip(d.o, d.h, d.l, d.c)):
            up = c >= o
            ax.plot([i, i], [l, h], color="#26a69a" if up else "#ef5350", lw=0.8)
            ax.add_patch(Rectangle((i - w / 2, min(o, c)), w, max(abs(c - o), 1e-6), color="#26a69a" if up else "#ef5350"))
        lo, hi = d.l.min(), d.h.max(); pad = (hi - lo) * 0.05
        ax.set_ylim(lo - pad, hi + pad)
        for v in allv:
            if lo - pad <= v["price"] <= hi + pad and (v["tf"] == tf or (["M15", "H1", "H4", "D"].index(v["tf"]) > ["M15", "H1", "H4", "D"].index(tf) and v["tf"] in ("D", "H4"))):
                ax.axhline(v["price"], color=col[v["tf"]], lw=1.4 if v["tf"] in ("D", "H4") else 0.8, alpha=0.8,
                           ls="-" if v["tf"] in ("D", "H4") else "--")
                ax.text(len(d) + 0.5, v["price"], f"{v['tf']} {v['price']:.1f}{'*' if v['flipped'] else ''}", fontsize=7, color=col[v["tf"]], va="center")
        for z in plan.get("zones", []):
            ax.axhspan(float(z["lo"]) - 0.05, float(z["hi"]) + 0.05, color="#ffb300" if z["side"] == "買" else "#ff7043", alpha=0.25)
        st = engine.structure(frames[tf][frames[tf].done].iloc[-200:])
        for (t, p) in st["As"]:
            if t in d.index: ax.plot(d.index.get_loc(t), p, "v", color="#c62828", ms=5)
        for (t, p) in st["Vs"]:
            if t in d.index: ax.plot(d.index.get_loc(t), p, "^", color="#2e7d32", ms=5)
        ax.axhline(d.c.iloc[-1], color="black", lw=0.6, ls=":")
        ticks = list(range(0, len(d), max(1, len(d) // 8)))
        ax.set_xticks(ticks)
        ax.set_xticklabels([d.index[i].astimezone(engine.TW).strftime("%m/%d %H:%M" if tf != "D" else "%m/%d") for i in ticks], fontsize=7)
        ax.set_xlim(-1, len(d) + 8)
        dirs = {1: "多", -1: "空", 0: "未定"}
        ax.set_title(f"黃金 {TITLE[tf]}　結構：{dirs[st['dir']]}　現價 {d.c.iloc[-1]:.2f}　（{engine.source_name()}，台灣時間）", fontsize=10)
        ax.grid(alpha=0.2)
        fig.tight_layout()
        fig.savefig(os.path.join(out, f"{tf}.png"))
        plt.close(fig)
    with open(os.path.join(out, "updated.txt"), "w") as f:
        f.write(dt.datetime.now(engine.UTC).isoformat())
