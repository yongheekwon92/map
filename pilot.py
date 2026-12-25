# 점검: 받아둔 자료로 화면 자료를 다시 만들어 이상한 곳이 있는지 숫자만 남김. 회사는 이름 대신 목록 순번(#)으로 적음. 새 자료는 받지 않음
import hashlib, os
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
cap = market()
if cap:
    import json as _j
    L_ = _j.loads(os.environ["MY_LIST"]); ours = {c for _, c in L_["companies"] + L_["more"]}
    main = {c: i for c, i in cap.items() if i["mrktCtg"] != "KONEX" and c.endswith("0") and "스팩" not in i["itmsNm"]}
    won = lambda i: int(i["mrktTotAmt"]); small = {c for c, i in main.items() if won(i) <= 10 ** 12}
    print(f"CAP 코스피·코스닥 보통주(스팩 제외) {len(main)}곳, 1조 이하 {len(small)}곳, 5천억 이하 {sum(won(i) <= 5 * 10 ** 11 for i in main.values())}곳, 1천억 이하 {sum(won(i) <= 10 ** 11 for i in main.values())}곳")
    B = [(0, 1), (1, 3), (3, 5), (5, 10), (10, 10 ** 9)]; cnt = lambda S: ", ".join(f"{lo}~{hi if hi < 99 else ''}천억 {sum(lo * 10 ** 11 <= won(main[c]) < hi * 10 ** 11 for c in S)}" for lo, hi in B)
    print("CAP 구간 전체:", cnt(main)); print("CAP 구간 지도:", cnt(ours & set(main))); print("CAP 구간 코스피:", cnt([c for c in main if main[c]["mrktCtg"] == "KOSPI"]))
    print(f"CAP 지도 {len(ours)}곳 중 1조 이하 {len(ours & small)}곳, 1조 초과 {len((ours & set(main)) - small)}곳, 시세 없음 {len(ours - set(main))}곳")
if os.environ.get("ONLY") == "cap": raise SystemExit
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
