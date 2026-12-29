"""檢查分析師寫的 docs/trader/plan.json：欄位、價位方向、盈虧比、停損距離。有錯就印出並回傳 1"""
import json, sys, pandas as pd
P = sys.argv[1] if len(sys.argv) > 1 else "docs/trader/plan.json"
p = json.load(open(P, encoding="utf-8")); st = json.load(open("docs/trader/state.json", encoding="utf-8"))
err = []
for k in ("id", "t", "session", "title", "valid_until", "headline", "items", "setups"):
    if k not in p: err.append(f"缺少欄位 {k}")
now = pd.Timestamp.now(tz="UTC")
for s in p.get("setups", []):
    tag = s.get("sid", "?")
    for k in ("sid", "N", "side", "kind", "type", "entry", "sl", "tp", "valid_until", "why", "risk"):
        if k not in s: err.append(f"{tag} 缺少 {k}")
    if s.get("N") not in ("XAU", "NAS", "ETH", "BTC"): err.append(f"{tag} 商品錯誤"); continue
    if s.get("type") not in ("limit", "stop"): err.append(f"{tag} type 要是 limit 或 stop")
    if s.get("side") not in (1, -1): err.append(f"{tag} side 要是 1 或 -1")
    sd, e, sl, tp = s["side"], s["entry"], s["sl"], s["tp"]
    if not ((sd == 1 and sl < e < tp) or (sd == -1 and tp < e < sl)): err.append(f"{tag} 停損、進場、停利順序錯誤"); continue
    rr = abs(tp - e) / abs(e - sl); ins = st["ins"][s["N"]]; px = ins["price"]
    if (s.get("risk") or {}).get("verdict") != "否決":
        if not 0.95 <= rr <= 2.6: err.append(f"{tag} 盈虧比 {rr:.2f} 不在 1.0–2.5")
        if abs(e - sl) < max(ins["atr_h1"], 0.15 * ins["atr_d"]) * 0.95: err.append(f"{tag} 停損距離 {abs(e-sl)} 小於最低距離 {max(ins['atr_h1'], 0.15*ins['atr_d']):.2f}")
        if s["type"] == "limit" and (sd == 1 and e > px or sd == -1 and e < px): err.append(f"{tag} 限價在錯的一邊（現價 {px}）")
        if s["type"] == "stop" and (sd == 1 and e < px or sd == -1 and e > px): err.append(f"{tag} 突破價已經被越過（現價 {px}），不能用 stop")
    if pd.Timestamp(s["valid_until"]) <= now: err.append(f"{tag} valid_until 已過")
if err:
    print("\n".join(err)); sys.exit(1)
print("計畫檢查通過，情境", len(p.get("setups", [])), "個")
