# 확장 후보 모으기: 공시 횟수, 3년 연속 적자, 최근 석 달 주가 변동, 납입일 연기 횟수. 결과는 공개키로 잠가 기록에 남기고, 회사 이름은 드러내지 않음
import base64, datetime, gzip, io, json, os, re, subprocess, time, urllib.parse, zipfile
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
import requests
CERT = """-----BEGIN CERTIFICATE-----
MIID/zCCAmegAwIBAgIUFhmM6PdpqLNoqWHsN+xReeCNrcAwDQYJKoZIhvcNAQEL
BQAwDzENMAsGA1UEAwwEY2FuZDAeFw0yNjEyMjUxNzEyMDFaFw0yNzAyMjMxNzEy
MDFaMA8xDTALBgNVBAMMBGNhbmQwggGiMA0GCSqGSIb3DQEBAQUAA4IBjwAwggGK
AoIBgQDGmYtH1z/pjXWv0m/pe8cGyc+UNJ0hJTAiQOK8FlGblLm/t0cPm2V+3kL2
AhAyfgvqdkR7hWUOvNgM4xLRvEoELwJsl6i9aJOfqRUu5oa2HHFWnd6iOvOU0Pg5
QYkgOALbvlFm6FvA7iIo4sOH69LidbogOewfOLxue8R8rnBBlb6hVoKxmApEgb3f
sWRN4P4BU31dOuwbyh8KTNBbpvuEWIOxs8TEbw2etWW3DAcBM8EYr7s8VV7e5tbL
0rlWZ6jutvfmZTqIH80WGTABunlBsYEaTYhAgWm6r2gTyPiIgLd/ocLqKZ5NKC6j
Xc+Y2UrAcMhEq0okmRwwqrwQob0zgs/IwYhzszmG3T1DrMTkd2CzqXLJyoTMZdXE
LUZO/gnI+REEwyxePLcaIBY6y7mMk0YdKt4l6IZNw31+JfrLObYSFw5DXbkkoDmK
wSPhy0+B+nkF9fMz7wkzuXFRPgNVgjJdkszPAQnRf6wngf3ALRFGN/9qq2lApX2n
pg/KHjsCAwEAAaNTMFEwHQYDVR0OBBYEFFusyKDqxCo7WTWUNfNlfhG9tyJbMB8G
A1UdIwQYMBaAFFusyKDqxCo7WTWUNfNlfhG9tyJbMA8GA1UdEwEB/wQFMAMBAf8w
DQYJKoZIhvcNAQELBQADggGBAB0XDpRhWkrsJrjy1jxAtk/N8bgNYdoAYb/dLWm6
HNNE9yFU1ovFcInZqAuqZuamsgPMRaYLZpd6XEqCxpNRWNEl2z5ehNN6wizpYpRZ
1r7A6yzmAr3u4pGFt1FrKH8fS6RiDgH8/pOz5rhcXyoUlWlK2fnv4tUChADhpA5/
jiHvw0lulJBx32S361F88+bk+5RrL+l4Qa8OKLu4shmLcabOJPV5XL48ZyiZEwHv
N/qZG9eA2C+NL6BOMvZxKOI075rRudlL9fe5K1pnb3bMcrQNAaZv6rDpvQKpkPgw
OpVRuOcgxpQz8aKywwmfRK+eUPA1o0svqJR3LPf/3sScPsrdj2piJMhr1Ajv1Jq2
VMtewqGIMm7M7DQ0A4h7qWPVJPTmEqdG7coNRJsiOHeBliRUP6SCeBu12azBqicH
xcSbTYL4qP1xY5ABuymWrcE6iQeatvkZF6LbpXa8MbgCJsPsLO91KuRRlyjoCEMV
yLRsJMRNJun4nrUW31ThBYSKfw==
-----END CERTIFICATE-----
"""
DK = os.environ["DART_KEY"]; SK = urllib.parse.unquote(os.environ["DATA_KEY"].strip()); T0 = time.time(); calls = 0
def get(url, tries=6, **p):
    for n in range(tries):
        try:
            r = requests.get(url, params=p, timeout=(15, 90))
            if r.status_code == 200: return r
        except Exception: pass
        time.sleep(3 + 4 * n)
    return None
def dart(path, **p):
    global calls; calls += 1
    return get("https://opendart.fss.or.kr/api/" + path, crtfc_key=DK, **p)
def log(*a): print("CAND", f"{time.time() - T0:.0f}s", *a, flush=True)
def bail(*a): log("멈춤", *a); raise SystemExit(1)
# 시세: 최근 거래일부터 63거래일
def prices(d):
    out, page, total = [], 1, 1
    while len(out) < total and page < 6:
        r = get("https://apis.data.go.kr/1160100/GetStockSecuritiesInfoService_V3/getStockPriceInfo_V3", tries=9, serviceKey=SK, numOfRows=1000, pageNo=page, resultType="json", basDt=d)
        try: b = r.json()["response"]["body"]
        except Exception: return d, None
        total = int(b.get("totalCount") or 0); got = (b.get("items") or {}).get("item") or []; out += got; page += 1
        if not got: break
    return d, out
last = datetime.date(2026, 12, 23); days = [last - datetime.timedelta(days=i) for i in range(92)]
with ThreadPoolExecutor(4) as ex: P = dict(ex.map(prices, [f"{d:%Y%m%d}" for d in days if d.weekday() < 5]))
fail = sum(v is None for v in P.values()); P = {d: v for d, v in P.items() if v}
log("시세", len(P), "거래일, 실패", fail)
if "20261223" not in P: bail("최근 시세 없음")
main = {i["srtnCd"][-6:]: i for i in P["20261223"] if i["mrktCtg"] != "KONEX" and i["srtnCd"].endswith("0") and not re.search("스팩|리츠", i["itmsNm"])}
lv, path, trade = {}, {}, {}
for d in sorted(P):
    for i in P[d]:
        c = i["srtnCd"][-6:]
        if c not in main: continue
        lv[c] = lv.get(c, 1.0) * (1 + float(i["fltRt"] or 0) / 100); path.setdefault(c, []).append(lv[c]); trade[c] = trade.get(c, 0) + (int(i["trqu"] or 0) > 0)
z = zipfile.ZipFile(io.BytesIO(dart("corpCode.xml").content)); corp = {}
for e in ET.fromstring(z.read(z.namelist()[0])).iter("list"):
    s = (e.findtext("stock_code") or "").strip()
    if s in main: corp[s] = e.findtext("corp_code").strip()
back = {v: k for k, v in corp.items()}; log("대상", len(main), "고유번호", len(corp))
# 재무: 2025 사업보고서의 3개년
num = lambda s: int(re.sub(r"[^\d-]", "", s)) if s and re.search(r"\d", s) else None
fin, cs = {}, sorted(corp.values())
for i in range(0, len(cs), 100):
    r = dart("fnlttMultiAcnt.json", corp_code=",".join(cs[i:i+100]), bsns_year="2025", reprt_code="11011")
    for x in (r.json().get("list") if r else None) or []:
        k = "op" if re.match(r"영업이익", x["account_nm"]) else "net" if re.match(r"(당기)?순(이익|손실)|당기순", x["account_nm"]) else None
        if k and x["sj_div"] in ("IS", "CIS"): fin.setdefault(back[x["corp_code"]], {}).setdefault(x["fs_div"], {}).setdefault(k, [num(x.get(t)) for t in ("bfefrmtrm_amount", "frmtrm_amount", "thstrm_amount")])
log("재무", len(fin))
# 공시 목록
KIND = [("변경", r"^최대주주변경$", "I001"), ("매각", r"^최대주주변경을?수반하는주식양수도계약체결", "I001"), ("담보", r"^최대주주변경을?수반하는주식담보제공계약체결", "I001"),
        ("CB", r"전환사채권?발행결정", "B001"), ("BW", r"신주인수권부사채권?발행결정", "B001"), ("EB", r"교환사채권?발행결정", "B001"), ("증자", r"유(?:상증자|무상증자)결정", "B001")]
hit, fund = {}, []
def scan(a):
    day, to, ty, cls = a; out, page, total = [], 1, 1
    while page <= total:
        r = dart("list.json", bgn_de=day, end_de=to, last_reprt_at="N" if ty == "B001" else "Y", pblntf_detail_ty=ty, corp_cls=cls, page_no=page, page_count=100)
        j = r.json() if r else {}
        if j.get("status") not in ("000", "013"): return a, j.get("status") or "?"
        total = int(j.get("total_page") or 0); out += j.get("list") or []; page += 1
    return a, out
jobs, day, end = [], datetime.date(2024, 12, 25), datetime.date(2026, 12, 24)
while day <= end:
    to = min(day + datetime.timedelta(days=9), end); jobs += [(f"{day:%Y%m%d}", f"{to:%Y%m%d}", ty, c) for ty in ("B001", "I001") for c in "YK"]; day = to + datetime.timedelta(days=1)
with ThreadPoolExecutor(4) as ex:
    for a, rows in ex.map(scan, jobs):
        if isinstance(rows, str): bail("목록", a, rows)
        for r in rows:
            if r["stock_code"] not in main or "철" in (r.get("rm") or ""): continue
            nm = re.sub(r"\[[^\]]*\]|\s", "", r["report_nm"]); fix = "정정" in r["report_nm"]
            k = next((k for k, p, t in KIND if t == a[2] and re.search(p, nm)), None)
            if not k: continue
            if a[2] == "B001": fund.append((r["stock_code"], k, r["rcept_no"], fix))
            else: hit.setdefault(r["stock_code"], {}).setdefault(k, set()).add(r["rcept_no"])
log("목록 조회", calls, "자금조달 공시", len(fund))
for c, k, no, fix in fund:              # 횟수는 처음 낸 공시만
    if not fix: hit.setdefault(c, {}).setdefault(k, set()).add(no)
# 납입일 연기: 같은 종류의 정정이 3건 이상인 회사만 본문을 읽음
cnt = {}
for c, k, no, fix in fund: cnt[(c, k)] = cnt.get((c, k), 0) + fix
want = [(c, k, no, fix) for c, k, no, fix in fund if cnt[(c, k)] >= 3]; log("연기 확인 대상 회사", len({w[0] for w in want}), "본문", len(want))
dt = lambda m: f"{m[0]}{int(m[1]):02d}{int(m[2]):02d}"
D8 = r"(20\d\d)\s*[년.\-]\s*(\d{1,2})\s*[월.\-]\s*(\d{1,2})"
def doc(w):
    c, k, no, fix = w; r = dart("document.xml", rcept_no=no)
    if not r or not r.content.startswith(b"PK"): return w, None, None
    z = zipfile.ZipFile(io.BytesIO(r.content)); b = z.read(max(z.namelist(), key=lambda n: z.getinfo(n).file_size))
    try: x = b.decode("utf-8")
    except UnicodeDecodeError: x = b.decode("cp949", "replace")
    flat = lambda s: re.sub(r"\s+", " ", re.sub(r"<[^>]+>|&nbsp;|&#160;", " ", s))
    f = re.search(r"최초\s*제출일\D{0,12}" + D8, flat(x[:60000])); pay = re.findall(r"\d+\s*\.\s*납입일\D{0,15}" + D8, flat(re.sub(r"<CORRECTION\b.*?</CORRECTION\s*>", "", x, flags=re.S | re.I)))
    return w, dt(f.groups()) if f else (no[:8] if not fix else None), dt(pay[-1]) if pay else None
chain, bad = {}, 0
with ThreadPoolExecutor(4) as ex:
    for w, first, pay in ex.map(doc, want[:5000]):
        if not first or not pay: bad += 1; continue
        chain.setdefault((w[0], w[1], first), []).append((w[2], pay))
late = {}
for (c, k, f), v in chain.items():
    v.sort(); n, cur = 0, None
    for _, p in v:
        if cur and p > cur: n += 1
        cur = p
    if n > late.get(c, (0,))[0]: late[c] = (n, k, f, v[0][1], v[-1][1])
log("본문 못 읽음", bad, "3회 이상 연기", sum(v[0] >= 3 for v in late.values()))
won = lambda i: int(i["mrktTotAmt"])
rec = {c: dict(n=i["itmsNm"], m=i["mrktCtg"], w=won(i), h={k: len(v) for k, v in hit.get(c, {}).items()}, f=fin.get(c), hi=round(max(path[c]) / min(path[c]), 3) if path.get(c) and min(path[c]) > 0 else None, ch=round(path[c][-1] - 1, 3), td=trade.get(c, 0), dn=len(path[c]), l=late.get(c), o=int(c in ours)) for c, i in main.items()}
open("r.gz", "wb").write(gzip.compress(json.dumps(rec, ensure_ascii=False).encode(), 9)); open("c.pem", "w").write(CERT)
out = subprocess.run("openssl cms -encrypt -binary -aes256 -in r.gz -outform DER -out r.enc c.pem".split(), capture_output=True, text=True)
if out.returncode: bail(out.stderr[:200])
b = base64.b64encode(open("r.enc", "rb").read()).decode()
for i in range(0, len(b), 4000): print("ENC", b[i:i+4000])
log("끝, DART 조회", calls)
