# 전체 기간 확장 시험: 옛 공시가 몇 건인지, 지금 코드가 얼마나 읽는지 숫자만 남김 (회사·인물 이름은 찍지 않음)
import random
src = open("update.py", encoding="utf-8").read()
a = src.index("info, failed = {}, []"); b = src.index("# ---- 보고서 본문 ----"); c = src.index("need = {}\nfor cc, d in info.items():")
exec(compile(src[:a] + src[b:c], "update.py", "exec"))
CUT = (today - datetime.timedelta(days=round(365.25 * 10))).strftime("%Y%m%d")      # 지금 모으는 10년보다 앞선 공시만
BOX = [("2005년까지", "0000", "2005"), ("2006~2010", "2006", "2010"), ("2011~10년 전", "2011", "9999")]
box = lambda r: next(n for n, lo, hi in BOX if lo <= r["rcept_dt"][:4] <= hi)
squeeze = lambda r: re.sub(r"\[.*?\]|\s", "", r["report_nm"])
def old(cc):
    out = []
    for ty in ("D", "B", "I"):
        page = 1
        while True:
            d = call("list.json", corp_code=cc, pblntf_ty=ty, bgn_de="19990101", end_de=CUT, last_reprt_at="N", page_no=page, page_count=100)
            out += [{**r, "ty": ty} for r in d["list"] if r.get("corp_code") == cc]
            if page >= min(int(d.get("total_page") or 1), 15): break
            page += 1
    big = [r for r in out if r["ty"] == "D" and "대량보유" in r["report_nm"]]
    iss = [r for r in out if r["ty"] in "BI" and re.search(r"(?:전환사채|신주인수권부사채|교환사채).{0,3}발행|유(?:상증자|무상증자).{0,2}결정", squeeze(r)) and "자회사" not in r["report_nm"]]
    chg = [r for r in out if r["ty"] == "I" and squeeze(r).startswith("최대주주변경") and "수반" not in r["report_nm"]]
    return big, iss, chg
random.seed(7); note = []
pick = random.sample(sorted(cc for cc in targets if cc not in helper), min(25, len(targets) - len(helper)))
got = {}
try:
    for cc in pick: got[cc] = old(cc); time.sleep(0.2)
    n = [sum(len(x) for x in v) for v in got.values()]; tot = [sum(len(v[i]) for v in got.values()) for i in range(3)]
    note.append(f"목록 {len(got)}곳: 10년보다 앞선 공시 5%보고 {tot[0]} · 발행결정 {tot[1]} · 최대주주변경 {tot[2]}건, 회사당 평균 {sum(n)/len(n):.0f}건, 중앙값 {sorted(n)[len(n)//2]}건, 최대 {max(n)}건, 0건인 곳 {n.count(0)}곳")
    top = sorted(got, key=lambda k: -sum(len(x) for x in got[k]))[:3]
    for kind, label in ((0, "5%보고"), (1, "발행결정"), (2, "최대주주변경")):
        for bx in [x[0] for x in BOX]:
            pool_ = [r for cc in top for r in got[cc][kind] if box(r) == bx]
            s = random.sample(pool_, min(20, len(pool_))); st = dict(doc=0, ok=0, hold=0, birth=0, err=0, code=0)
            for r in s:
                x = document(r["rcept_no"]); time.sleep(0.2)
                if not x: continue
                st["doc"] += 1; st["code"] += "ACODE=" in x
                try:
                    if kind == 0:
                        p = parse(x); st["ok"] += bool(p["name"]) and p["rate"] is not None; st["hold"] += any(num(q.get("votes")) for q in p["hold"]); st["birth"] += any(birth6(q.get("id")) for q in p["people"] + p["hold"] + [dict(id=p["id"])])
                    elif kind == 1:
                        p = parse_issue(x, r["report_nm"]); st["ok"] += bool(p["seen"]); st["hold"] += bool(p["inv"])
                    else: st["ok"] += bool(parse_change(x))
                except Exception: st["err"] += 1
            extra_ = {0: f", 개인별 주식 수 {st['hold']}, 출생연월 {st['birth']}", 1: f", 인수자 이름 {st['hold']}"}.get(kind, "")
            note.append(f"{label} {bx}: 3곳 합계 {len(pool_)}건 중 {len(s)}건 시험, 본문 있음 {st['doc']}, 읽음 {st['ok']}{extra_}, 오류 {st['err']}, 새 양식 {st['code']}")
except Stop as err: note.append("DART 한도 등으로 멈춤: " + str(err)[:40])
note.append(f"조회 {used['n']}번")
for i in range(0, len(note), 2): say("::notice title=pilot::" + " // ".join(note[i:i+2]))
