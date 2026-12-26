# 점검: 받아둔 자료로 화면 자료를 다시 만들어 이상한 곳이 있는지 숫자만 남김. 회사는 이름 대신 목록 순번(#)으로 적음. 새 자료는 받지 않음
import hashlib, os
if os.environ.get("ONLY") == "key": raise SystemExit
if os.environ.get("ONLY") == "names":    # 주식으로 바뀌는 증권 공시가 어떤 제목으로 올라오는지 세어 봄 (회사 이름은 찍지 않음)
    import re, io, zipfile, datetime, collections, requests
    K = os.environ["DART_KEY"]; B = "https://opendart.fss.or.kr/api/"; t = datetime.date.today(); C = collections.Counter(); S = {}; calls = 0
    P = re.compile(r"행사|전환|보호예수|의무보유|추가상장|주식매수선택권|우선주")
    for k in range(6):
        e = t - datetime.timedelta(days=15 * k); b = e - datetime.timedelta(days=14); pg = 1
        while True:
            d = requests.get(B + "list.json", params=dict(crtfc_key=K, pblntf_ty="I", bgn_de=b.strftime("%Y%m%d"), end_de=e.strftime("%Y%m%d"), last_reprt_at="N", page_no=pg, page_count=100), timeout=60).json(); calls += 1
            for r in d.get("list", []):
                m = re.sub(r"\(제?\s*\d+.*?\)", "(회차)", r["report_nm"].strip())
                if P.search(m) and r["corp_cls"] in "YK": C[m] += 1; S.setdefault(re.sub(r"\[.*?\]|\(.*?\)|\s", "", m), []).append(r["rcept_no"])
            if pg >= int(d.get("total_page") or 1): break
            pg += 1
    def _bad(b, c):
        try: b.decode(c); return False
        except UnicodeDecodeError: return True
    print("조회", calls)
    for m, n in C.most_common(70): print(n, m)
    for m, v in S.items():
        if not re.search(r"(?:청구권|인수권|선택권)행사$", m): continue
        for no in v[:3]:
            z = zipfile.ZipFile(io.BytesIO(requests.get(B + "document.xml", params=dict(crtfc_key=K, rcept_no=no), timeout=60).content)); x = z.read(z.namelist()[0]); x = (lambda b: next(b.decode(c) for c in ("utf-8", "cp949", "latin-1") if not (lambda: [0 for _ in [0] if __import__("codecs").lookup(c) and _bad(b, c)])()))(x)
            print("==", m)
            for q in re.findall(r"<TR\b.*?</TR\s*>", x, re.S | re.I)[:26]:
                c = [re.sub(r"<[^>]+>|&[a-z]+;|\s+", " ", w).strip()[:44] for w in re.findall(r"<T[DHUE]\b.*?</T[DHUE]\s*>", q, re.S | re.I)]
                if c and not re.search(r"관련공시|회사와의|성명|대상자", c[0]): print("  ", " | ".join(c)[:230])
    raise SystemExit
if os.environ.get("ONLY") == "list":     # 잠가 둔 회사 목록이 풀리는지만 확인
    s = open("update.py", encoding="utf-8").read(); exec(s[:s.index("\n", s.index("EXTRA = {c for _"))]); print("LIST 회사", len(COMPANIES), "나중에 더한", len(EXTRA)); raise SystemExit
# 시가총액: 공공데이터포털(금융위원회 주식시세정보)에서 가장 최근 거래일의 전 종목을 받아 스몰캡이 몇 곳인지 셈. 숫자만 남김
def market():
    import requests, datetime, time, urllib.parse
    key = urllib.parse.unquote(os.environ.get("DATA_KEY", "").strip())
    if not key: print("CAP 키 없음"); return {}
    for v in ("V3", "V2"):
        url = f"https://apis.data.go.kr/1160100/GetStockSecuritiesInfoService_{v}/getStockPriceInfo_{v}"
        for back in range(1, 12):
            d = (datetime.date.today() - datetime.timedelta(days=back)).strftime("%Y%m%d"); items, page, total = [], 1, 1
            while len(items) < total and page < 9:
                r = None
                for n in range(6):           # 접속이 자주 끊겨 쉬었다 다시 시도
                    try: r = requests.get(url, params=dict(serviceKey=key, numOfRows=1000, pageNo=page, resultType="json", basDt=d), timeout=(15, 60)); break
                    except Exception as e: print("CAP", v, d, type(e).__name__); time.sleep(5 + 5 * n)
                if r is None: break
                try: b = r.json()["response"]["body"]
                except Exception:
                    t = r.text.replace(key, "*").replace(urllib.parse.quote(key, safe=""), "*"); print("CAP", v, d, r.status_code, " ".join(t.split())[:160]); break
                total = int(b.get("totalCount") or 0); got = (b.get("items") or {}).get("item") or []; items += got; page += 1
                if not got: break
            else:
                if items: print("CAP", v, d, f"전체 {total}줄, 받은 {len(items)}줄, 항목 {sorted(items[0])}"); return {i["srtnCd"][-6:]: i for i in items}
            if not items and total == 1: break
    return {}
cap = {} if os.environ.get("ONLY") == "chk" else market()
if cap:
    import json as _j
    L_ = _j.loads(os.environ["MY_LIST"]); ours = {c for _, c in L_["companies"] + L_["more"]}
    main = {c: i for c, i in cap.items() if i["mrktCtg"] != "KONEX" and c.endswith("0") and "스팩" not in i["itmsNm"]}
    won = lambda i: int(i["mrktTotAmt"]); small = {c for c, i in main.items() if won(i) <= 10 ** 12}
    print(f"CAP 코스피·코스닥 보통주(스팩 제외) {len(main)}곳, 1조 이하 {len(small)}곳, 5천억 이하 {sum(won(i) <= 5 * 10 ** 11 for i in main.values())}곳, 1천억 이하 {sum(won(i) <= 10 ** 11 for i in main.values())}곳")
    B = [(0, 1), (1, 3), (3, 5), (5, 10), (10, 10 ** 9)]; cnt = lambda S: ", ".join(f"{lo}~{hi if hi < 99 else ''}천억 {sum(lo * 10 ** 11 <= won(main[c]) < hi * 10 ** 11 for c in S)}" for lo, hi in B)
    print("CAP 구간 전체:", cnt(main)); print("CAP 구간 지도:", cnt(ours & set(main))); print("CAP 구간 코스피:", cnt([c for c in main if main[c]["mrktCtg"] == "KOSPI"]))
    print(f"CAP 지도 {len(ours)}곳 중 1조 이하 {len(ours & small)}곳, 1조 초과 {len((ours & set(main)) - small)}곳, 시세 없음 {len(ours - set(main))}곳")
# 확장 후보: 최근 2년 공시를 회사별로 세어 점수를 매기고 구간별 회사 수만 남김 (회사 이름은 적지 않음)
def score():
    import requests, datetime, time, re
    KIND = [("변경", r"^최대주주변경$", "I", 3, 4), ("매각", r"^최대주주변경을?수반하는주식양수도계약체결", "I", 3, 2), ("담보", r"^최대주주변경을?수반하는주식담보제공계약체결", "I", 2, 2),
            ("CB", r"전환사채권?발행결정", "B", 1.5, 5), ("BW", r"신주인수권부사채권?발행결정", "B", 1.5, 3), ("EB", r"교환사채권?발행결정", "B", 1, 3), ("증자", r"유(?:상증자|무상증자)결정", "B", 1, 5)]
    end = datetime.date(2026, 12, 24); day = datetime.date(2024, 12, 25); hit, calls = {}, 0
    while day <= end:
        to = min(day + datetime.timedelta(days=29), end)
        for ty in ("B", "I"):
            for cls in ("Y", "K"):
                page = total = 1
                while page <= total:
                    j = None
                    for n in range(6):
                        try: j = requests.get("https://opendart.fss.or.kr/api/list.json", params=dict(crtfc_key=os.environ["DART_KEY"], bgn_de=f"{day:%Y%m%d}", end_de=f"{to:%Y%m%d}", last_reprt_at="Y", pblntf_ty=ty, corp_cls=cls, page_no=page, page_count=100), timeout=(15, 60)).json(); break
                        except Exception: time.sleep(4 + 4 * n)
                    calls += 1
                    if not j or j.get("status") not in ("000", "013"): print("SCORE 멈춤", day, ty, cls, page, j and j.get("status")); return {}
                    total = int(j.get("total_page") or 0)
                    for r in j.get("list") or []:
                        nm = re.sub(r"\[[^\]]*\]|\s", "", r["report_nm"])
                        for k, p, t, w, cap_ in KIND:
                            if t == ty and re.search(p, nm) and "철" not in (r.get("rm") or ""): hit.setdefault(r["stock_code"], {}).setdefault(k, set()).add(r["rcept_no"]); break
                    page += 1; time.sleep(.08)
        day = to + datetime.timedelta(days=1)
    print("SCORE 조회", calls, "회사", len(hit), "공시", sum(len(v) for d in hit.values() for v in d.values()))
    return {c: (sum(min(len(d.get(k, ())), m) * w for k, _, _, w, m in KIND), d) for c, d in hit.items()}
if os.environ.get("ONLY") == "score" and cap:
    sc = {c: v for c, v in score().items() if c in main and won(main[c]) <= 10 ** 12 and "리츠" not in main[c]["itmsNm"]}; new = {c: v for c, v in sc.items() if c not in ours}
    ctl = lambda d: any(k in d for k in ("변경", "매각", "담보"))
    print(f"SCORE 1조 이하 후보 {len(sc)}곳, 지도에 있는 곳 {len(set(sc) & ours)}, 6.5점 이상 {sum(v[0] >= 6.5 for v in sc.values())}곳 가운데 지도에 있는 곳 {sum(v[0] >= 6.5 and c in ours for c, v in sc.items())}")
    for lo in (6.5, 6, 5, 4.5, 4, 3, 2, 1):
        s = [c for c, v in new.items() if v[0] >= lo]
        print(f"SCORE {lo}점 이상 새 회사 {len(s)}곳, 경영권 공시 있음 {sum(ctl(new[c][1]) for c in s)}, 1천억 미만 {sum(won(main[c]) < 10 ** 11 for c in s)}, 1~3천억 {sum(10 ** 11 <= won(main[c]) < 3 * 10 ** 11 for c in s)}, 경영권 공시 있고 3천억 미만 {sum(ctl(new[c][1]) and won(main[c]) < 3 * 10 ** 11 for c in s)}")
    print("SCORE 경영권 공시 있는 새 회사 전체", sum(ctl(v[1]) for v in new.values()), "증자만 있는 곳", sum(set(v[1]) == {"증자"} for v in new.values()))
if os.environ.get("ONLY") == "cand": exec(compile(open("cand.py", encoding="utf-8").read(), "cand.py", "exec"))
if os.environ.get("ONLY") not in (None, "", "chk"): raise SystemExit
src = open("update.py", encoding="utf-8").read(); k = "START, DAY_CAP, TIME_CAP = time.time(), 15000, 4 * 3600"; assert src.count(k) == 1
exec(compile(src.replace(k, "START, DAY_CAP, TIME_CAP = time.time(), 0, 0"), "update.py", "exec"))
if os.environ.get("ONLY") == "chk": exec(compile(open("chk.py", encoding="utf-8").read(), "chk.py", "exec")); raise SystemExit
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
