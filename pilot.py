# 점검: 받아둔 자료로 화면 자료를 다시 만들어 이상한 곳이 있는지 숫자만 남김. 회사는 이름 대신 목록 순번(#)으로 적음. 새 자료는 받지 않음
import hashlib, os
src = open("update.py", encoding="utf-8").read(); k = "START, DAY_CAP, TIME_CAP = time.time(), 15000, 4 * 3600"; assert src.count(k) == 1
exec(compile(src.replace(k, "START, DAY_CAP, TIME_CAP = time.time(), 0, 0"), "update.py", "exec"))
code = {n["id"]: n.get("code") for n in data["nodes"]}; mine = sorted({c for _, c in COMPANIES}); no = lambda t: mine.index(code[t]) if code.get(t) in mine else -1
into = {}
for e in data["edges"]: into.setdefault(e["t"], []).append(e)
rep = {r["no"]: r for r in good}; rows = []
for t, m in data["meta"].items():
    es = [e for e in into.get(t, []) if e["k"] in "5h" and not e.get("pot")]; g = next((e for e in es if e.get("g")), None); s = m.get("sum") or 0; tot = s + sum(e["p"] or 0 for e in es if not e.get("g") and not e.get("m"))
    big_ = any((e["p"] or 0) > s for e in es if not e.get("g") and not e.get("m"))
    if not g: rows.append(f"없음 {no(t)} 주주{len(es)}"); continue
    if tot <= 100.5 and s <= 100.5 and not big_: continue
    x = []
    for e in sorted(es, key=lambda e: -(e["p"] or 0))[:9]:
        r = rep.get(e.get("r") or ""); tag = "최대" if e.get("g") else "특" if e.get("m") else e["k"]
        # 이 주주가 최대주주나 다른 주주의 보고에 함께 이름이 올라 있는지 (같은 주식을 두 번 세는지)
        dup = [("특" if o.get("m") else "최대" if o.get("g") else "기타") for o in es if o is not e and (q := rep.get(o.get("r") or "")) and e["s"] in q.get("ids", {})]
        x.append(f"{tag}{e['p']}@{(r['date'] if r else e.get('w') or '')[-10:]}{'/신고' + str(e['rc']) if e.get('rc') else ''}{'/겹침' + dup[0] if dup else ''}{'/인원' + str(len(r['ids'])) if r and len(r.get('ids', {})) > 1 else ''}")
    rows.append(f"{no(t)} 합{s} 전체{tot:.0f} {m.get('why') or ''}: " + " ".join(x))
for i in range(0, len(rows), 4): say("CHK " + " || ".join(rows[i:i+4]))
