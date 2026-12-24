# 점검: 받아둔 자료로 화면 자료를 다시 만들어 이상한 곳이 있는지 숫자만 남김. 회사는 이름 대신 목록 순번(#)으로 적음. 새 자료는 받지 않음
import hashlib, os
src = open("update.py", encoding="utf-8").read(); k = "START, DAY_CAP, TIME_CAP = time.time(), 15000, 4 * 3600"; assert src.count(k) == 1
exec(compile(src.replace(k, "START, DAY_CAP, TIME_CAP = time.time(), 0, 0"), "update.py", "exec"))
code = {n["id"]: n.get("code") for n in data["nodes"]}; order = {c: i for i, c in enumerate(sorted(c for c in code.values() if c))}
no = lambda t: "#%s" % order.get(code.get(t), "?")
into = {}
for e in data["edges"]: into.setdefault(e["t"], []).append(e)
M = data["meta"]; out = {k: [] for k in ("최대주주 없음", "합계 100 초과", "합계가 본인보다 작음", "주주 전체 100 초과", "다른 주주가 최대주주 측보다 큼", "특관 새로 붙음(+10%p 이상)")}
for t in M:
    es = into.get(t, []); g = next((e for e in es if e.get("g")), None); s = M[t].get("sum") or 0
    if not g: out["최대주주 없음"].append(no(t)); continue
    if s > 100.5: out["합계 100 초과"].append(f"{no(t)}={s}")
    if s + .02 < (g["p"] or 0): out["합계가 본인보다 작음"].append(f"{no(t)}={s}<{g['p']}")
    rest = [e for e in es if not e.get("g") and not e.get("m") and e["k"] in "5h" and not e.get("pot")]
    if s + sum(e["p"] or 0 for e in rest) > 100.5: out["주주 전체 100 초과"].append(f"{no(t)}={s + sum(e['p'] or 0 for e in rest):.0f}")
    if any((e["p"] or 0) > s for e in rest): out["다른 주주가 최대주주 측보다 큼"].append(f"{no(t)}={s}<{max(e['p'] for e in rest)}")
    add = sum(e["p"] for e in es if e.get("d") == "최대주주의 특별관계자")
    if add >= 10: out["특관 새로 붙음(+10%p 이상)"].append(f"{no(t)}+{add:.1f}={s}")
note = [f"회사 {len(M)} 관계 {len(data['edges'])} 확인필요 {sum(1 for m in M.values() if m.get('chk'))} 재계산 {sum(1 for e in data['edges'] if e.get('rc'))} 전환시만 {sum(1 for e in data['edges'] if e.get('pot'))} 특관추가 {sum(1 for e in data['edges'] if e.get('d') == '최대주주의 특별관계자')} 화면 {os.path.getsize('site/index.html') / 1e6:.1f}MB 조회 {used['n']}"]
note += [f"{k} {len(v)}곳: " + " ".join(v[:45]) for k, v in out.items()]
for t in M:
    if hashlib.sha256((code.get(t) or "").encode()).hexdigest().startswith(os.environ["ONE"]):
        note.append("한 곳 확인: 합계 %s, 전환사채 등 포함 %s, 주주 %s" % (M[t].get("sum"), (M[t].get("side") or {}).get("all"), [(e["p"], "최대" if e.get("g") else "특관" if e.get("m") else e["k"], e.get("rc")) for e in sorted(into[t], key=lambda e: -(e["p"] or 0)) if (e["p"] or 0) >= 1]))
for x in note: say("::notice title=check::" + x)
