"""把手機頁面送出的「實際成交紀錄」（GitHub issue）合併進 docs/fills.json"""
import json, os, re, sys, datetime as dt
ev = json.load(open(os.environ["GITHUB_EVENT_PATH"]))
iss = ev["issue"]; owner = os.environ.get("OWNER", "")
if iss["user"]["login"].lower() != owner.lower():
    print("不是帳號本人送出的，略過"); sys.exit(0)
m = re.search(r"```(?:json)?\s*(.+?)```", iss.get("body") or "", re.S)
if not m:
    print("找不到資料區塊"); sys.exit(1)
rows = json.loads(m.group(1))
path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "docs", "fills.json")
cur = json.load(open(path)) if os.path.exists(path) else {}
n = 0
for k, v in rows.items():
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}:[A-Z0-9]{2}", k) or not isinstance(v, dict):
        continue
    def num(x):
        try:
            return None if x in (None, "") else float(x)
        except Exception:
            return None
    rec = dict(done=bool(v.get("done")), entry=num(v.get("entry")), exit=num(v.get("exit")),
               note=str(v.get("note", ""))[:200], updated=str(v.get("updated") or dt.datetime.utcnow().isoformat()))
    if k not in cur or rec["updated"] >= cur[k].get("updated", ""):
        cur[k] = rec; n += 1
json.dump(dict(sorted(cur.items())), open(path, "w"), ensure_ascii=False, indent=1)
print(f"更新 {n} 筆")
