"""每筆訂單的復盤：進場前狀態、持倉過程、出場後走勢、分類與解讀，加上一張 5 分鐘 K 線圖。
回測基準數字放在 docs/core_baseline.json（由研究程式算好）。"""
import os, json
import numpy as np, pandas as pd

ROOT = os.path.dirname(os.path.abspath(__file__))
DOCS = os.path.join(ROOT, "docs")
RDIR = os.path.join(DOCS, "reviews")
FMT = {"JPY": 3, "NAS": 1, "ETH": 2, "EUR": 5, "GER": 1, "XAU": 2}


def baseline():
    try:
        return json.load(open(os.path.join(DOCS, "core_baseline.json"), encoding="utf-8"))
    except Exception:
        return {}


def path_stats(sig, z, res):
    """持倉過程（最大浮盈、最大浮虧、到最大浮盈的時間）和出場後到原本出場時間為止的走勢"""
    s = sig["side"]; e = sig["entry"]; risk = abs(e - sig["stop"])
    t0 = pd.Timestamp(sig["fill_bar"]); t1 = pd.Timestamp(res["t"])
    held = z[(z.index >= t0) & (z.index < t1)]
    favf = (lambda b: (b.h - e) / risk) if s == 1 else (lambda b: (e - b.l) / risk)
    advf = (lambda b: (b.l - e) / risk) if s == 1 else (lambda b: (e - b.h) / risk)
    fav = favf(held); adv = advf(held)
    mfe = float(max(fav.max(), 0)) if len(fav) else 0.0
    mae = float(min(adv.min(), 0)) if len(adv) else 0.0
    t_mfe = int((fav.idxmax() - t0).total_seconds() // 60) if len(fav) and mfe > 0 else None
    xt = pd.Timestamp(res.get("xt") or res["t"])
    after = z[(z.index > t1) & (z.index < max(xt, t1 + pd.Timedelta(hours=3)))]
    post_fav = float(favf(after).max()) if len(after) else None
    post_adv = float(advf(after).min()) if len(after) else None
    return dict(mfe=round(mfe, 2), mae=round(mae, 2), t_mfe=t_mfe, held_min=int((t1 - t0).total_seconds() // 60),
                post_fav=None if post_fav is None else round(post_fav, 2), post_adv=None if post_adv is None else round(post_adv, 2))


def _hm(m):
    if m is None:
        return "—"
    return f"{m // 60} 小時 {m % 60} 分" if m >= 60 else f"{m} 分鐘"


def make(S, sig, res, ctx, ps):
    """回傳復盤內容（結構化，網頁和推播都用）"""
    B = baseline().get(S["id"], {})
    R = float(res["R"]); why = res["why"]; s = sig["side"]
    # 只把「規則本身」或回測證實有用的條件當檢查項；其他當參考資訊
    sid = S["id"]; checks = []; info = []
    if ctx.get("trend_pct") is not None:
        checks.append(("近期不是單邊行情（暫停條件）", ctx["trend_pct"] <= 2 / 3, f"趨勢日比例在歷史第 {ctx['trend_pct']:.0%} 位置"))
    if "T1" in ctx and ctx["T1"] is not None:
        (checks if sid in ("EN", "GN") else info).append(("順日線趨勢", ctx["T1"] == s, "日線偏多" if ctx["T1"] > 0 else "日線偏空"))
    if ctx.get("T2") is not None:
        (checks if sid == "N3" else info).append(("順 1 小時趨勢", ctx["T2"] == s, ""))
    if ctx.get("width") is not None:
        med = B.get("width_med")
        if sid == "JL":
            checks.append(("區間不太寬（≤0.43 倍日 ATR）", ctx["width"] <= 0.43, f"{ctx['width']:.2f} 倍" + (f"，回測中位數 {med:.2f}" if med else "")))
        else:
            info.append(("區間寬度", True, f"{ctx['width']:.2f} 倍日 ATR"))
    if ctx.get("vr") is not None:
        (checks if sid == "JL" else info).append(("進場前 1 小時波動不過大（≤1.29 倍）", ctx["vr"] <= 1.29, f"近 3 天平均的 {ctx['vr']:.2f} 倍"))
    if ctx.get("moved") is not None:
        (checks if sid == "JP" else info).append(("今天還沒往同方向走太多（≤0.23 倍日 ATR）", ctx["moved"] <= 0.23, f"已走 {ctx['moved']:+.2f} 倍"))
    bad = [c[0] for c in checks if not c[1]]

    mfe, post = ps["mfe"], ps["post_fav"]
    if why == "停利" or R >= 1.5:
        kind = "大賺單"
        text = (f"照規則抱住，賺到 {R:+.2f}R。這種單是策略主要的獲利來源"
                + (f"（回測中 1.5R 以上的單貢獻了總獲利的 {B['big_share']:.0%}）" if B.get("big_share") else "")
                + "。重點是下次也照規則抱到出場，不要因為浮盈就提早平倉。")
    elif R > 0.05:
        kind = "小賺"
        text = f"時間到或規則出場，小賺 {R:+.2f}R。過程最高曾到 {mfe:+.2f}R。"
    elif why == "保本出場":
        kind = "保本出場"
        text = f"先漲到 1R，之後回到進場價出場。規則保護了本金；這類單在回測中很常見，不算判斷錯誤。"
    elif why == "停損" and mfe < 0.2:
        kind = "一進場就錯（假突破）"
        text = ("突破後幾乎沒有往有利方向走就反轉打到停損。"
                + (f"回測中停損單有 {B['fake_share']:.0%} 屬於這一類，" if B.get("fake_share") is not None else "")
                + ("這筆進場時有條件沒過：" + "、".join(bad) + "（照理說不該進場，請檢查掃描器或報價）。" if bad else
                   "規則條件都符合，屬於策略本身的正常虧損，不需要改規則。"))
    elif why == "停損" and mfe >= 0.5:
        kind = "先賺後回吐"
        text = (f"最高曾賺 {mfe:+.2f}R（進場後 {_hm(ps['t_mfe'])}），之後回落打到停損。"
                + (f"回測中停損單有 {B['giveback_share']:.0%} 先浮盈 0.5R 以上，" if B.get("giveback_share") is not None else "")
                + "這是動能策略的正常代價：之前測過提早保本、移動停損，長期都讓結果變差，所以維持原規則。")
    elif why == "停損":
        kind = "普通停損"
        text = f"小幅往有利方向走（最高 {mfe:+.2f}R）後反轉打到停損。" + ("有條件沒過：" + "、".join(bad) + "。" if bad else "規則條件都符合，屬於正常虧損。")
    else:
        kind = "時間出場小虧"
        text = f"到出場時間平倉，{R:+.2f}R。行情沒有延續，但也沒有打到停損。"

    after = None
    if post is not None:
        if why in ("停損", "保本出場") and post >= 1:
            after = f"出場後價格又往原方向走到 {post:+.2f}R（以原進場價計）：被洗掉。單筆不代表要放寬停損，先記錄觀察次數。"
        elif why == "時間出場" and post >= max(1, R + 1):
            after = f"平倉後行情繼續往原方向走到 {post:+.2f}R。"
        elif why in ("停損",) and ps["post_adv"] is not None and ps["post_adv"] <= -2:
            after = f"停損後價格繼續往反方向走到 {ps['post_adv']:+.2f}R，停損有效保護了帳戶。"
        else:
            after = "出場後沒有明顯往原方向延續。"
    lessons = ["實際成交價和推播價差多少（滑價）？", "有沒有照推播的時間進場、照規則出場？"]
    if kind in ("大賺單", "小賺"):
        lessons.append("有沒有忍不住提早平倉？")
    if kind in ("一進場就錯（假突破）", "普通停損", "先賺後回吐"):
        lessons.append("虧損後有沒有想加碼或報復交易？下一筆照常執行就好。")
    return dict(kind=kind, text=text, checks=[dict(name=a, ok=bool(b), note=c) for a, b, c in checks],
                info=[dict(name=a, ok=bool(b), note=c) for a, b, c in info], after=after,
                process=f"持有 {_hm(ps['held_min'])}；最大浮盈 {ps['mfe']:+.2f}R（進場後 {_hm(ps['t_mfe'])}），最大浮虧 {ps['mae']:+.2f}R",
                baseline=dict(avgR=B.get("avgR"), win=B.get("win"), n=B.get("n")), lessons=lessons)


def chart(S, sig, res, z, ctx, fname):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib import font_manager as fm
    for name in ("Noto Sans CJK TC", "Noto Sans CJK JP", "WenQuanYi Zen Hei"):
        if any(name in f.name for f in fm.fontManager.ttflist):
            plt.rcParams["font.family"] = name; break
    os.makedirs(RDIR, exist_ok=True)
    N = S["N"]; t0 = pd.Timestamp(sig["fill_bar"]); t1 = pd.Timestamp(res["t"])
    w = z[(z.index >= t0 - pd.Timedelta(hours=3)) & (z.index <= t1 + pd.Timedelta(hours=1.5))]
    if len(w) > 260:
        w = z[(z.index >= t0 - pd.Timedelta(hours=2)) & (z.index <= t1 + pd.Timedelta(minutes=45))]
        if len(w) > 320:
            w = w.iloc[::2]
    fig, ax = plt.subplots(figsize=(7.2, 3.6), dpi=90)
    x = np.arange(len(w)); up = w.c >= w.o
    ax.vlines(x, w.l, w.h, color=np.where(up, "#0b7a55", "#c0362c"), lw=0.8)
    ax.bar(x, (w.c - w.o).abs().clip(lower=(w.h - w.l).max() * 0.004), bottom=np.minimum(w.o, w.c), color=np.where(up, "#0b7a55", "#c0362c"), width=0.7)
    s = sig["side"]; e = sig["entry"]; risk = abs(e - sig["stop"])
    ax.axhline(e, color="#1d2bd8", lw=1.1, label="進場")
    ax.axhline(sig["stop"], color="#c0362c", lw=1, ls="--", label="停損")
    if sig.get("tp"):
        ax.axhline(e + s * sig["tp"] * risk, color="#0b7a55", lw=1, ls="--", label="停利")
    if ctx.get("LH") is not None:
        ax.axhline(ctx["LH"], color="#888", lw=0.8, ls=":"); ax.axhline(ctx["LL"], color="#888", lw=0.8, ls=":", label="區間")
    try:
        ie = int(np.searchsorted(w.index, t0)); ix = int(np.searchsorted(w.index, t1))
        ax.scatter([ie], [e], marker="^" if s == 1 else "v", s=70, color="#1d2bd8", zorder=5)
        px = e + s * float(res["R"]) * risk
        ax.scatter([min(ix, len(w) - 1)], [px], marker="x", s=70, color="#14110f", zorder=5)
    except Exception:
        pass
    step = max(1, len(w) // 6)
    ax.set_xticks(x[::step]); ax.set_xticklabels([t.tz_convert("Asia/Taipei").strftime("%m/%d %H:%M") for t in w.index[::step]], fontsize=7)
    ax.tick_params(axis="y", labelsize=7); ax.grid(alpha=0.2)
    ax.set_title(f"{S['name']}｜{'做多' if s == 1 else '做空'}｜{res['why']} {float(res['R']):+.2f}R", fontsize=10)
    ax.legend(fontsize=7, loc="best", ncol=4)
    fig.tight_layout(); fig.savefig(os.path.join(RDIR, fname)); plt.close(fig)
    return "reviews/" + fname
