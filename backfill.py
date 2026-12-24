"""用最近約 60 天的資料回放掃描器，產生「回放」訂單紀錄和每日狀態，並補上即時訂單的復盤。"""
import sys, json, pandas as pd
import core as C

def run(start_live="2026-12-22"):
    now = pd.Timestamp.now(tz="UTC"); journal = [j for j in C.load(C.CJOURNAL, []) if j.get("source", "即時") == "即時"]
    days = {k: v for k, v in C.load(C.CDAYS, {}).items() if v.get("source") == "即時"}
    rp = []; Z = {}; DD = {}
    for N in ("JPY", "NAS", "ETH"):
        if N == "ETH":
            ms = int(now.timestamp() * 1000); m5 = C.binance("5m", ms - 62 * 86400_000, 300_000); h1 = C.binance("1h", ms - 760 * 86400_000, 3600_000)
            m5 = m5[m5.index + pd.Timedelta(minutes=5) <= now]
        else:
            m5, h1 = C.fetch(N, now)
        z = C.prep(m5); D = C.daily(h1); Z[N] = z; DD[N] = D
        for day in sorted(z.day.unique())[16:]:
            key = f"{day:%Y-%m-%d}"
            if key >= start_live:
                break
            st = C.day_stats(D, day)
            for S in [x for x in C.SETUPS if x["N"] == N]:
                r = C.eval_day(S, z[z.day <= day], st, day)
                days[f"{key}:{S['id']}"] = dict(day=key, id=S["id"], status=r["status"], why=C.day_why(dict(r, N=N)), source="回放")
                if r["status"] == "訊號" and not r.get("pending"):
                    res = C.follow(r, z, N)
                    if res["done"]:
                        rp.append(C.close_entry(S, r, res, z, key, "回放"))
    # 補即時訂單的復盤
    stt = C.load(C.CSTATE, {}).get("sig", {}); S_ = {s["id"]: s for s in C.SETUPS}
    for j in journal:
        rec = stt.get(f"{j['day']}:{j['id']}")
        if j["id"] not in S_:
            continue          # 已移除的策略：保留原本紀錄
        if rec and rec.get("sig") and not rec.get("skipped"):
            S = S_[j["id"]]; z = Z[S["N"]]; day = pd.Timestamp(j["day"])
            r = C.eval_day(S, z[z.day <= day], C.day_stats(DD[S["N"]], day), day)
            if r.get("ctx"):
                rec["sig"]["ctx"] = r["ctx"]
            res = C.follow(rec["sig"], z, S["N"])
            if res["done"]:
                j.update(C.close_entry(S, rec["sig"], res, Z[S["N"]], j["day"], "即時"))
    allj = sorted(rp + journal, key=lambda x: x["t"])
    C.save(C.CJOURNAL, allj); C.save(C.CDAYS, dict(sorted(days.items())))
    print("回放訂單", len(rp), "即時訂單", len(journal))
    print(pd.DataFrame(allj).groupby(["id"]).R.agg(["count", "sum", "mean"]).round(2))

if __name__ == "__main__":
    run()
