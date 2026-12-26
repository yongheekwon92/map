# 지분·인물 지도 자동 갱신 (깃허브 액션에서 실행). 인증키와 비밀번호는 깃허브 Secrets에서만 읽습니다.
import os, json
시험실행 = False
SAVE = "data"
os.makedirs(SAVE + "/받은자료", exist_ok=True)
KEY = os.environ.get("DART_KEY", "").strip()
PASSWORD = os.environ.get("PAGE_PASSWORD", "").strip()
if not KEY: raise SystemExit("Secrets에 DART_KEY가 없습니다.")
if len(PASSWORD) < 12: raise SystemExit("Secrets의 PAGE_PASSWORD는 12자 이상이어야 합니다.")
VIEW = os.environ.get("VIEW_PASSWORD", "").strip() or PASSWORD      # 화면을 여는 비밀번호. 따로 정하지 않으면 PAGE_PASSWORD로 엶 (받은 자료는 늘 PAGE_PASSWORD로 잠금)
if len(VIEW) < 12: raise SystemExit("Secrets의 VIEW_PASSWORD는 12자 이상이어야 합니다.")

try: MY = json.loads(os.environ.get("MY_LIST", ""))
except ValueError: raise SystemExit("Secrets의 MY_LIST를 읽지 못했습니다. 파일 내용을 처음부터 끝까지 복사했는지 확인하세요.") from None
if os.path.exists("list_more.enc"):     # 나중에 더한 회사: 이름이 드러나지 않게 잠가 저장소에 둔 목록. 열쇠는 PAGE_PASSWORD로 풂
    import subprocess, tempfile
    with tempfile.TemporaryDirectory() as tmp:
        for c in (["enc", "-d", "-aes-256-cbc", "-pbkdf2", "-iter", "600000", "-pass", "env:PAGE_PASSWORD", "-in", "list_key.enc", "-out", tmp + "/k"],
                  ["cms", "-decrypt", "-binary", "-inform", "DER", "-in", "list_more.enc", "-inkey", tmp + "/k", "-recip", "list_pub.pem", "-out", tmp + "/m"]):
            if subprocess.run(["openssl", *c], capture_output=True).returncode: raise SystemExit("잠가 둔 회사 목록을 열지 못했습니다. 화면은 이전 것을 그대로 둡니다.")
        MY["more"] = MY.get("more", []) + json.load(open(tmp + "/m", encoding="utf-8"))
COMPANIES = [tuple(x) for x in MY["companies"]]
HELPERS = [tuple(x) for x in MY["helpers"]]
_old = {c for _, c in COMPANIES}; _help = {c for _, c in HELPERS}
MORE = list({x[1]: tuple(x) for x in MY.get("more", []) if x[1] not in _old}.values())     # 나중에 더한 회사
COMPANIES += MORE
HELPERS = [x for x in HELPERS if x[1] not in {c for _, c in COMPANIES}]                    # 출처 확인용이던 회사를 더하면 정식 회사로
EXTRA = {c for _, c in MORE} - _help                                                      # 자료를 다 받은 뒤에 화면에 넣을 회사
TEST = []
say, print = print, lambda *a, **k: None      # 실행 기록은 공개되므로 회사·인물 이름을 찍지 않음


#@title 2. 공시 수집 (끊기면 다시 '모두 실행'을 누르세요. 이어서 받습니다)
import urllib.parse, os, requests, zipfile, io, re, time, datetime, json, gzip, glob, html, threading
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from zoneinfo import ZoneInfo
import pandas as pd

API = "https://opendart.fss.or.kr/api/"
session = requests.Session()
class Stop(RuntimeError): pass          # 더 진행하면 안 되는 오류 (인증키, 하루 한도)
today = datetime.datetime.now(ZoneInfo("Asia/Seoul")).date()

START, DAY_CAP, TIME_CAP = time.time(), 15000, 4 * 3600    # 새 회사 첫 수집은 하루 1만5천 번, 한 번에 4시간까지만 (나머지는 매일 갱신 몫)
if (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=9)).strftime("%Y%m%d") == "20261226": DAY_CAP = 0     # 이날은 점검으로 조회를 이미 많이 써서 새로 받지 않음
use_file, use_lock = SAVE + "/받은자료/사용량.json.gz", threading.Lock()
used = {"day": str(today), "n": 0}
def room():                             # 새 회사를 더 받아도 되는지
    return used["n"] < DAY_CAP and time.time() - START < TIME_CAP

def fetch(path, **params):
    why = ""
    for attempt in range(5):
        with use_lock: used["n"] += 1
        try:
            r = session.get(API + path, params={"crtfc_key": KEY, **params}, timeout=(15, 90))
            if r.status_code == 200:
                return r
            why = f"응답 {r.status_code}"
        except requests.RequestException as err:
            why = type(err).__name__                        # 오류 문구에 키가 섞여 나올 수 있어 출력하지 않음
        time.sleep(3 * (attempt + 1))
    raise RuntimeError(f"DART 접속 실패({why}). 런타임 → 런타임 연결 해제 및 삭제 후 다시 모두 실행을 누르세요.")

def check(status, message=""):
    if status in ("010", "011", "012", "901"):
        raise Stop(f"인증키를 확인하세요. DART 답변: {message}({status})")
    if status == "020":
        raise Stop("오늘 DART 사용 한도를 다 썼습니다. 지금까지 받은 자료는 저장됐으니 내일 다시 '모두 실행'을 누르세요.")
    if status == "800":
        raise Stop("DART가 점검 중입니다. 잠시 뒤 다시 '모두 실행'을 누르세요.")

def call(path, **params):
    try:
        d = fetch(path, **params).json()
    except ValueError:
        raise RuntimeError("DART 응답을 읽지 못함") from None
    check(d.get("status"), d.get("message"))
    if d.get("status") == "013":        # 해당 자료 없음
        return {"list": []}
    if d.get("status") != "000":
        raise RuntimeError(f"DART 오류 {d.get('status')}: {d.get('message')}")
    return d

def save(path, data):                   # 쓰다가 끊겨도 파일이 깨지지 않게
    with gzip.open(path + ".tmp", "wt", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(path + ".tmp", path)
def load(path):
    try:
        with gzip.open(path, "rt", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError, EOFError):
        return None

_u = load(use_file)
if _u and _u.get("day") == used["day"]: used["n"] = _u["n"]

# ---- 회사 고유번호 ----
print("DART 접속 중...")
corp_file = SAVE + "/받은자료/회사목록.zip"
try:
    age = time.time() - os.path.getmtime(corp_file) if os.path.exists(corp_file) else 1e9
    raw = open(corp_file, "rb").read() if age < 20 * 3600 or age < 72 * 3600 and today.weekday() > 4 else b""      # 하루에 한 번만 새로 받음 (주말에는 금요일 것)
    if not raw.startswith(b"PK"): age = 1e9; raw = fetch("corpCode.xml").content
    if raw.startswith(b"PK") and age == 1e9: open(corp_file, "wb").write(raw)
except RuntimeError:                    # 회사 목록은 거의 안 바뀌므로 저장해 둔 것으로 대신함
    if not os.path.exists(corp_file): raise
    raw = open(corp_file, "rb").read()
if not raw.startswith(b"PK"):
    t = raw.decode("utf-8", "replace")
    m = re.search(r"<status>(.*?)</status>", t); n = re.search(r"<message>(.*?)</message>", t)
    check(m and m.group(1), n and n.group(1))
    raise RuntimeError("회사 목록을 받지 못했습니다. 잠시 뒤 다시 실행하세요.")
z = zipfile.ZipFile(io.BytesIO(raw))
listed = []
for e in ET.fromstring(z.read(z.namelist()[0])).iter("list"):
    g = lambda k: (e.findtext(k) or "").strip()
    if g("stock_code"):
        listed.append((g("corp_name"), g("stock_code"), g("corp_code")))
by_code = {c: (n, cc) for n, c, cc in listed}
targets = {}                            # 고유번호 -> (화면 이름, 종목코드)
for name, code in [c for c in COMPANIES if c[1] in TEST or not 시험실행] + HELPERS:
    if code in by_code:
        targets[by_code[code][1]] = (name, code)
        if re.sub(r"\W", "", name) != re.sub(r"\W", "", by_code[code][0]):
            print(f"  사명이 바뀐 것으로 보입니다: {name} → {by_code[code][0]}({code}). 화면에는 {name}(으)로 나옵니다.")
    else:
        print(f"  DART 목록에서 찾지 못함: {name}({code})")
helper = {cc for cc, v in targets.items() if v[1] in {c for _, c in HELPERS}}
extra = {cc for cc, v in targets.items() if v[1] in EXTRA}
ready_file = SAVE + "/받은자료/완료회사.json.gz"
ready = {cc for cc in extra if targets[cc][1] in set(load(ready_file) or [])}      # 이미 화면에 들어간 새 회사
print(f"대상 {len(targets) - len(helper)}개사 + 공시 출처 확인용 {len(helper)}개사")

# ---- 정기보고서: 임원, 최대주주, 출자 (최근 3개 사업보고서 + 올해 반기·3분기) ----
last = today.year - 1 if today.month >= 4 else today.year - 2
PERIODS = [(y, "11011", f"{y} 사업보고서") for y in range(last - 2, last + 1)]
PERIODS += [(last + 1, "11012", f"{last+1} 반기보고서"), (last + 1, "11014", f"{last+1} 3분기보고서")]
YEARS = 1 if 시험실행 else 10
since = min("20161224", (today - datetime.timedelta(days=round(365.25 * YEARS))).strftime("%Y%m%d")) if not 시험실행 else (today - datetime.timedelta(days=365)).strftime("%Y%m%d")   # 날짜를 못박아 둠: 해가 지나도 받아둔 공시가 빠지지 않게
OLD_FROM = "20060101"                   # 옛 공시는 여기부터 since 전날까지. 2005년 이전은 출생연월이 없어 같은 사람인지 확인할 수 없으므로 받지 않음
since2 = (today - datetime.timedelta(days=730)).strftime("%Y%m%d")

def filings(cc, ty, bgn, end=None):               # 공시 목록 (정정공시 포함). ty가 None이면 모든 종류
    out, page = [], 1
    while True:
        d = call("list.json", corp_code=cc, pblntf_ty=ty, bgn_de=bgn, end_de=end or today.strftime("%Y%m%d"), last_reprt_at="N", page_no=page, page_count=100)
        out += d["list"]
        if page >= int(d.get("total_page") or 1): return out
        page += 1

ISSUE = re.compile(r"(?:전환사채|신주인수권부사채|교환사채)권?발행결정|유(?:상증자|무상증자)결정")
WATCH = re.compile(r"사업보고서|반기보고서|분기보고서|대량보유|최대주주|소유상황|발행결정|증자결정|철회")
def quiet(at):                          # 지난번에 받은 뒤로 공시가 올라올 시간(평일 오전 7시~오후 8시)이 없었는지
    kst = ZoneInfo("Asia/Seoul"); a, n = datetime.datetime.fromtimestamp(at, kst), datetime.datetime.now(kst); d = a.date()
    if n < a or (n - a).days > 5: return False
    while d <= n.date():
        if d.weekday() < 5 and a < datetime.datetime(d.year, d.month, d.day, 20, tzinfo=kst) and n > datetime.datetime(d.year, d.month, d.day, 7, tzinfo=kst): return False
        d += datetime.timedelta(days=1)
    return True
def periodic(cc, code):
    path = f"{SAVE}/받은자료/정기_{code}.json.gz"
    old = load(path); per = [p[2] for p in PERIODS]
    if not (old and old["years"] >= YEARS and "ele" in old and "b" in old and old.get("hp") == (cc in helper) and old.get("per") == per): old = None
    if old and (time.time() - old["at"] < 3 * 3600 or quiet(old["at"])):
        return old
    # 지난번 뒤로 새 공시가 있는지 한 번만 물어보고, 볼 만한 공시가 없으면 받아둔 자료를 그대로 씀.
    # 최근 이틀 공시는 DART 표 자료가 늦게 올라올 수 있어 다시 받고, 놓친 것이 없게 5~9일마다 전부 새로 받음
    asof = today if not old else datetime.date.fromisoformat(old["day"])
    new = filings(cc, None, (asof - datetime.timedelta(days=3)).strftime("%Y%m%d"))
    two = (today - datetime.timedelta(days=2)).strftime("%Y%m%d")
    if old and time.time() - old["full"] < (5 + sum(map(ord, code)) % 5) * 86400:
        if not any(WATCH.search(re.sub(r"\s", "", r["report_nm"])) and (r["rcept_no"] not in old["known"] or r["rcept_dt"] >= two) for r in new):
            old.update(at=time.time(), day=str(today), known=[r["rcept_no"] for r in new]); save(path, old)
            return old
    d = {"at": time.time(), "full": time.time(), "day": str(today), "known": [r["rcept_no"] for r in new], "per": per, "hp": cc in helper, "years": YEARS, "exec": [], "hold": [], "inv": [], "chg": [], "big": []}
    for y, rc, label in PERIODS:
        p = dict(corp_code=cc, bsns_year=str(y), reprt_code=rc)
        for k, api in (("exec", "exctvSttus"), ("hold", "hyslrSttus"), ("inv", "otrCprInvstmntSttus"), ("chg", "hyslrChgSttus")):
            d[k] += [{**r, "보고서": label} for r in call(api + ".json", **p)["list"]]
        time.sleep(0.1)
    d["big"] = call("majorstock.json", corp_code=cc)["list"]
    d["ele"] = call("elestock.json", corp_code=cc)["list"]     # 임원·주요주주 소유상황보고
    d["list"] = [r for r in filings(cc, "D", max(since, since2) if cc in helper else since) if "대량보유" in r["report_nm"] and r.get("corp_code") == cc]
    d["list"] += [r for r in filings(cc, "I", since2) if re.sub(r"\[.*?\]|\s", "", r["report_nm"]) == "최대주주변경"]
    d["b"] = [] if cc in helper else [r for r in filings(cc, "B", since) if ISSUE.search(re.sub(r"\s", "", r["report_nm"])) and "자회사" not in r["report_nm"]]   # 전환사채·유상증자 등 발행 결정
    save(path, d)
    return d

# ---- 최근 3개 사업연도 손익: 회사 100곳씩 한 번에 조회하고 일주일에 한 번만 새로 받음. 못 받아도 나머지는 그대로 진행 ----
def yearly():
    path = f"{SAVE}/받은자료/손익.json.gz"; old = load(path) or {}; ids_ = sorted(cc for cc in targets if cc not in helper)
    if old.get("year") == last and "past" in old and set(ids_) <= set(old["ids"]) and time.time() - old["at"] < 7 * 86400: return old["v"]
    def get(y):
        v = {}
        for i in range(0, len(ids_), 100):
            for x in call("fnlttMultiAcnt.json", corp_code=",".join(ids_[i:i+100]), bsns_year=str(y), reprt_code="11011")["list"]:
                k = "op" if re.match(r"영업(?:이익|손실)", x["account_nm"]) else "net" if re.match(r"(?:당기)?순(?:이익|손실)|당기순", x["account_nm"]) else ""
                if k and x["sj_div"] in ("IS", "CIS"):
                    w = v.setdefault(x["corp_code"], {}).setdefault(x["fs_div"], {"cur": x.get("currency") or "KRW"})
                    w.setdefault(k, [int(m) if (m := re.sub(r"[^\d-]", "", x.get(t) or "")).strip("-") else None for t in ("bfefrmtrm_amount", "frmtrm_amount", "thstrm_amount")])
        return v
    try: v = get(last)
    except (RuntimeError, KeyError, ValueError): return old.get("v") or {}
    past = dict(old.get("past") or {}) if set(ids_) <= set(old.get("ids") or []) else {}      # 지난 보고서는 바뀌지 않으므로 한 번만 받음
    for y in (last - 3, last - 6, last - 9):
        if str(y) in past or y < 2015: continue
        try: past[str(y)] = get(y)
        except (RuntimeError, KeyError, ValueError): break
    save(path, dict(year=last, at=time.time(), ids=ids_, v=v, past=past)); return v
def streak(cc, fs, k):                  # 적자가 몇 년째 이어졌는지. 같은 기준(연결/별도)으로 끊기지 않고 이어진 만큼만 셈
    d = load(f"{SAVE}/받은자료/손익.json.gz") if not hasattr(streak, "d") else streak.d; streak.d = d or {}
    n = 0
    for y in range(last, last - 12, -3):
        src = streak.d.get("v") if y == last else (streak.d.get("past") or {}).get(str(y)); w = (((src or {}).get(cc) or {}).get(fs) or {}).get(k) or []
        for v in reversed(w):
            if v is None or v >= 0: return n
            n += 1
        if len(w) < 3: return n
    return n
profit = yearly()

# ---- 시가총액: 공공데이터포털(금융위원회 주식시세정보)에서 가장 최근 거래일 종가. 이미 받은 날짜면 건너뛰고, 못 받으면 지난번 것을 씀 ----
def market():
    path = f"{SAVE}/받은자료/시총.json.gz"; old = load(path) or {}; t0 = time.time()
    key = urllib.parse.unquote(os.environ.get("DATA_KEY", "").strip())
    if not key: return old
    url = "https://apis.data.go.kr/1160100/GetStockSecuritiesInfoService_V3/getStockPriceInfo_V3"
    for back in range(1, 12):
        day = today - datetime.timedelta(days=back)
        if str(day) <= old.get("d", "") and "m" in old and "r" in old: return old
        if day.weekday() > 4: continue
        items, page, total = [], 1, 1
        while len(items) < total and page < 9:
            b = None
            for n in range(3):           # 접속이 자주 끊겨 쉬었다 다시 시도. 주소에 인증키가 들어가므로 오류 내용은 남기지 않음
                if time.time() - t0 > 240: say("시총: 시간이 오래 걸려 지난번 것을 씀"); return old
                try: b = requests.get(url, params=dict(serviceKey=key, numOfRows=1000, pageNo=page, resultType="json", basDt=day.strftime("%Y%m%d")), timeout=(15, 60)).json()["response"]["body"]; break
                except Exception as err: say("시총 다시 시도", type(err).__name__); time.sleep(4 + 4 * n)
            if b is None: return old
            total = int(b.get("totalCount") or 0); got_ = (b.get("items") or {}).get("item") or []; items += got_; page += 1
            if not got_: break
        if items and len(items) >= total:
            new = dict(d=str(day), v={i["srtnCd"][-6:]: int(i["mrktTotAmt"]) for i in items if i.get("mrktTotAmt")}, m={i["srtnCd"][-6:]: {"KOSPI": "코스피", "KOSDAQ": "코스닥", "KONEX": "코넥스"}.get(str(i.get("mrktCtg", "")).split()[0] if i.get("mrktCtg") else "", "") for i in items}, r={i["srtnCd"][-6:]: [float(i.get("fltRt") or 0), int(i.get("clpr") or 0)] for i in items}); save(path, new); return new
    return old
caps = market()

info, failed = {}, []
halt = ""                               # 새 회사 수집을 여기서 멈춘 까닭
def early(t):                           # 이미 화면에 있는 회사는 네 곳씩 동시에 확인. 결과나 오류는 아래에서 차례로 처리
    try: return t[0], periodic(t[0], t[1][1])
    except Exception as err: return t[0], err
with ThreadPoolExecutor(4) as pool_: seen_ = dict(pool_.map(early, [t for t in targets.items() if t[0] not in extra - ready]))
def got(cc, code):
    if cc not in seen_: return periodic(cc, code)
    if isinstance(seen_[cc], Exception): raise seen_[cc]
    return seen_[cc]
for i, (cc, (name, code)) in enumerate(sorted(targets.items(), key=lambda t: t[0] in extra - ready), 1):     # 이미 화면에 있는 회사부터
    fresh = cc in extra - ready
    if fresh and (halt or not room()): continue
    print(f"\r[1/2] 정기보고서와 공시 목록 {i}/{len(targets)} {name}" + " " * 20, end="")
    try:
        info[cc] = got(cc, code)
    except Stop as err:
        if fresh: halt = str(err); continue
        save(use_file, used); raise RuntimeError(str(err)) from None
    except RuntimeError:
        old = load(f"{SAVE}/받은자료/정기_{code}.json.gz")
        if old: info[cc] = old
        failed.append(name)
if failed:
    print("\n  이번에 새로 받지 못한 회사(다시 실행하면 재시도):", ", ".join(failed))

# ---- 옛 공시 목록 (한 번만 받음). 새로 더한 회사가 모두 들어온 뒤에 시작 ----
old_docs = {}                           # 접수번호 -> 공시. 회사별로 본문을 다 받은 뒤에만 화면에 씀
def old_list(cc, code):
    path = f"{SAVED_}/옛목록_{code}.json.gz"; d = load(path)
    if d is not None: return d
    if halt or extra - ready or not room(): return None
    d = [r for r in filings(cc, "D", OLD_FROM, since) if "대량보유" in r["report_nm"] and r.get("corp_code") == cc]
    d += [r for ty in "BI" for r in filings(cc, ty, OLD_FROM, since if ty == "B" else min(since, "20090204"))          # 2009년 2월 전에는 발행 결정이 거래소 공시로 올라옴
          if ISSUE.search(re.sub(r"\s", "", r["report_nm"])) and "자회사" not in r["report_nm"]]
    d = [r for r in d if OLD_FROM <= r["rcept_dt"] < since]; save(path, d); return d
SAVED_ = SAVE + "/받은자료"
for cc in [c for c in targets if c in info and c not in helper]:
    try: d = old_list(cc, targets[cc][1])
    except Stop as err: halt = str(err); d = None
    except RuntimeError: d = None
    for r in d or []:
        if "철" not in (r.get("rm") or ""): old_docs[r["rcept_no"]] = {**r, "cc": cc}

# ---- 보고서 본문 ----
def scrub(x):                           # 실무 담당자(업무상 연락처) 칸은 저장하기 전에 지움
    x = re.sub(r'(<T[EUDH]\b[^>]*A(?:CODE|UNIT)="RSP_MAN[^>]*>).*?(</T[EUDH]\s*>)', r"\1\2", x, flags=re.S)
    def table(m):
        t, on, out = m.group(0), 0, []
        for part in re.split(r"(<TR\b.*?</TR\s*>)", t, flags=re.S | re.I):
            p = re.sub(r"<[^>]+>|\s", "", part)
            if re.search(r"업무상연락처|담당자|작성책임자", p) and len(p) < 400: on = 1
            if on and part.upper().startswith("<TR") and re.search(r"업무상연락처|담당자|작성책임자|소속회사|부서|직위|직책|전화|팩스|이메일", p): continue
            out.append(part)
        return "".join(out)
    return re.sub(r"<TABLE(?=[\s>]).*?</TABLE\s*>", table, x, flags=re.S | re.I)

def document(no):
    c = fetch("document.xml", rcept_no=no).content
    if not c.startswith(b"PK"):
        m = re.search(r"<status>(.*?)</status>", c.decode("utf-8", "replace"))
        check(m and m.group(1)); return "" if m and m.group(1) in ("013", "014") else None     # "": DART에 본문 파일이 없음
    z = zipfile.ZipFile(io.BytesIO(c)); names = z.namelist()
    main = next((n for n in names if n.rsplit("/", 1)[-1].split(".")[0] == no), None) or max(names, key=lambda n: z.getinfo(n).file_size)
    b = z.read(main)
    for enc in ("utf-8", "cp949"):
        try: return scrub(b.decode(enc))
        except UnicodeDecodeError: pass
    return scrub(b.decode("cp949", "replace"))

#@title 3. 보고서 본문에서 인물 뽑기
norm = lambda s: re.sub(r"주식회사|유한회사|\(주\)|\(유\)|㈜|[^0-9A-Za-z가-힣]", "", s or "").upper()
clean = lambda s: re.sub(r"\s+", " ", str(s or "")).strip()
nm = lambda s: re.sub(r"(?<=[가-힣]) (?=[가-힣])", "", tidy(s))
def tidy(s):                            # 이름에 붙은 (주1), (*2), 주3), (홍콩) 같은 꼬리표와 바깥 괄호 제거
    s = clean(str(s or "").replace("&cr;", " "))
    s = re.sub(r"\(\s*(?:\*\s*)?(?:주\s*)?[\d*,\s]+\)|\(\s*\*?\s*주\s*[\d,\s]+\)|\*?주\s*\d+(?:\s*,\s*\d+)*\)|\((?:홍콩|중국|미국|일본|대만|싱가포르)\)", " ", s)
    s = clean(s).strip(" ,_")
    s = re.sub(r"^([가-힣])(?:0{2}|[oOＯ○〇]{2})$", r"\1○○", s)      # 가린 이름의 00과 ○○은 같은 표기
    m = re.fullmatch(r"\(([가-힣]{2,4})[)_]?", s)
    return m.group(1) if m else s
def num(s):
    m = re.search(r"-?\d[\d,]*\.?\d*|-?\.\d+", str(s or ""))
    try: return float(m.group(0).replace(",", "")) if m else None
    except ValueError: return None
def day(s):                             # 2026.10.23 / 2026년 10월 23일 / 20261023 -> 2026-10-23
    m = re.search(r"((?:19|20)\d{2})\s*[.\-/년]\s*(\d{1,2})\s*[.\-/월]\s*(\d{1,2})", str(s or "")) or re.search(r"((?:19|20)\d{2})(\d{2})(\d{2})", str(s or ""))
    try: return datetime.date(*map(int, m.groups())).isoformat() if m else ""
    except ValueError: return ""
def birth6(s):                          # 생년월일은 연·월까지만 씀
    m = re.fullmatch(r"(\d{2})(0[1-9]|1[0-2])([0-3]\d)(?:-?[\d*]*)?", re.sub(r"\s", "", s or ""))
    if m and not re.fullmatch(r"\d{3}-?\d{2}-?\d{5}", re.sub(r"\s", "", s)):
        return f"{'19' if int(m.group(1)) > today.year % 100 else '20'}{m.group(1)}.{m.group(2)}"
    m = re.match(r"((?:19|20)\d{2})\D{0,2}(\d{1,2})(?!\d{3})", clean(s))
    return f"{m.group(1)}.{int(m.group(2)):02d}" if m and 1 <= int(m.group(2)) <= 12 else ""

OLD = re.compile(r"\s*[(\[]\s*(?:구\s*[ .,:)(㈜주]|舊|前|상호\s*변경\s*전|변경\s*전)(?:[^()\[\]]|\([^()]*\))*[)\]]")     # (구, (주)옛 이름)처럼 괄호가 겹친 옛 이름
def corp_name(s):                       # (비상장), (*1), 주1), (구 ○○) 같은 꼬리표 제거
    s = clean(str(s or "").replace("&cr;", " "))
    s = OLD.sub("", s)
    s = re.sub(r"\s*사업자\s*등록\s*번호.*$|\s+보통주$|\s*\(자기주식\)$|\s*[외外]\s*\d+\s*(?:인|명|개사|사|곳)?$", "", s)
    s = re.sub(r"^(.{2,}?)\s*\(\s*\1\s*\)$", r"\1", s)              # '홍길동 (홍길동)'
    s = re.sub(r"(?<=[0-9A-Za-z가-힣)])\s+\(?구\s*[).:]\s*\S.*$", "", s)     # '새 이름 구) 옛 이름'
    s = re.sub(r"[(\[](?:비?상장|코스닥|코스피|\*|주\s*\d|구[ .,:)]|舊|前|전[ .,:])[^)\]]*[)\]]|주\d+\)|(?<![가-힣*])\*+\d*|(?<=[가-힣]{3})\*+\d*(?![가-힣])", "", s)
    return clean(re.sub(r"주식회사|\(주\)|㈜", " ", s)).strip(" -")
CORP = re.compile(r"주식회사|\(주\)|㈜|\(유\)|조합|펀드|유한|합자|재단|홀딩스|투자|파트너스|은행|증권|신탁|학교|법인|공사|공단|캐피탈|저축|보험|금융|금고|자산운용|인베스트|그룹|회사|호$|Ltd|Inc|Corp|LLC|L\.?P\b|Co\b|GmbH|Limited|Fund|Capital|Partners|Holdings|Invest", re.I)
JUNK = re.compile(r"^(?:[-–ㅡ.*\s]*|해당\s*사항\s*없음\.?|해당\s*없음\.?|없음\.?|미상|N/?A|상동|좌동|발행\s*회사|당사|동사|본인|보고자|보고자\s*본인|특별관계자|이사회|주주총회|사원총회|조합원\s*총회|기타|(?:합\s*계|소계|계)(?:\(.*\))?|비공개|주\s*\d*\)?|다수|불특정.*|장내.*|\d[\d.,%]*)$", re.I)
TITLE = r"(?:공동|각자|단독)?\s*(?:대표\s*(?:이사|조합원|집행임원|사원|청산인|자|업무집행조합원)?|사내이사|사외이사|이사장|이사회\s*의장|업무\s*집행\s*(?:조합원|사원|자)|조합장|무한책임사원|청산인|관리인|이사|회장|부회장|사장|부사장|행장|의장|원장|감사|GP|CEO)"

def names(text):                        # 한 칸에 적힌 여러 이름을 나눔
    t = OLD.sub(" ", clean(text))
    if re.match(r"\(주\)|㈜", t): t = re.sub(r"(?<=[0-9A-Za-z가-힣)])\s*(?=(?:\(주\)|㈜)\s*[0-9A-Za-z가-힣])", " , ", t)      # '(주)가나 (주)다라'처럼 쉼표 없이 적은 두 회사
    elif re.fullmatch(r"(?:[^\s()]+\s*(?:\(주\)|㈜)\s*){2,}", t): t = re.sub(r"(\(주\)|㈜)\s*(?=\S)", r"\1 , ", t)
    t = re.sub(r"[(\[](?:구[ .,:)]|舊|前|전[ .,:])[^)\]]*[)\]]|주\s*\d+\)|(?<![가-힣*])\*+\d*|(?<=[가-힣]{3})\*+\d*(?![가-힣])", " ", t)
    t = re.sub(r"\((?!주\)|유\)|재\)|사\)|합\)|학\))[^()]*?" + TITLE + r"\s*[:：]?\s*([^()]*)\)", r" , \1", t)
    t = re.sub(r"\(\s*(?:공동|각자|단독)?\s*(?:대표이사|대표자|대표|사내이사|이사|업무집행조합원|GP)\s*\)", " ", t)
    t = re.sub(r"\s*(?:외|등)\s*(?:특별관계자|특수관계인)?\s*\d*\s*(?:인|명|개사|사|곳|개 ?기관)(?=$|[\s,)])", " ", t)
    parts, depth, cur = [], 0, ""
    for c in t:
        depth += (c == "(") - (c == ")")
        if depth <= 0 and c in ",/·ㆍ;、，\n": parts.append(cur); cur = ""
        else: cur += c
    parts.append(cur); out = []
    for p in parts:
        for q in re.split(r"\s+(?:및|그리고)\s+|\s*\d+\)\s*", p):
            for w in re.split(r"(?:^|(?<=[\s:：]))" + TITLE + r"(?=[\s:：]|$)|(?<=[가-힣]{3})\s+" + TITLE + "$", q):
                w = clean(w).strip(" -:：·")
                toks = w.split(" ")
                if len(toks) > 1 and all(re.fullmatch(r"[가-힣]{3}", k) for k in toks) and not CORP.search(w): out += toks
                elif w and not JUNK.match(w) and len(w) <= 60: out.append(w)
    return list(dict.fromkeys(out))

CELL = re.compile(r"<(T[EUDH])(?=[\s>])([^>]*)>(.*?)</\1\s*>", re.S | re.I)
TOKEN = re.compile(r'<TABLE-GROUP\b[^>]*ACLASS="(\w+)"|<(TABLE|TITLE|P)(?=[\s>])[^>]*(?<!/)>(.*?)</\2\s*>', re.S | re.I)
text = lambda s: clean(html.unescape(re.sub(r"<[^>]+>|&(?:amp;)?cr;", " ", s)))
def grid(t):                            # 합쳐진 칸을 풀어 (칸코드, 글자, 머리글여부) 표로
    out, span = [], {}
    for tr in re.findall(r"<TR\b[^>]*>(.*?)</TR\s*>", t, re.S | re.I):
        row, c = [], 0
        def fill():
            nonlocal c
            while span.get(c, (0,))[0] > 0:
                n, v = span[c]; span[c] = (n - 1, v); row.append(v); c += 1
        for tag, attr, body in CELL.findall(tr):
            fill()
            code = re.search(r'A(?:CODE|UNIT)="(\w+)"', attr)
            v = (code.group(1) if code else "", text(body), tag.upper() == "TH")
            rs, cs = (int(m.group(1)) if (m := re.search(k + r'="(\d+)"', attr)) else 1 for k in ("ROWSPAN", "COLSPAN"))
            for _ in range(min(cs, 30)):
                if rs > 1: span[c] = (rs - 1, v)
                row.append(v); c += 1
        fill(); out.append(row)
    return out

# 칸 코드(새 양식)와 머리글(옛 양식)을 모두 봄
CODES = dict(SEQ_NO="seq", SEQ_NO2="seq", SPC_NM="name", SPC_TP="type", IFR_RLT="rel", IFR_RLT2="rel", SPC_ID="id", SPC_ID2="id", FLT_CRP_RLT="post", JOB="job",
    ATK_CNT="votes", STK_RT="rate", TRD_RVL="party", TRD_KND="kind", TRD_SIN="date", TRD_PRD="term", TRD_RT="rate", TRD_RMK="memo", SEC_CNT="qty", STK_CNT="qty", SEC_MOY="loan", SEC_DEB="debtor",
    ASS_NM="name", ASS_RAT="rate", PRH_NM="name", PRH_ID="id", HA_DTL="how", JA_DTL="how")
HEADS = [("seq", r"^연번$"), ("party", r"계약상대"), ("kind", r"^계약의종류"), ("date", r"^계약체결"), ("term", r"^계약기간"), ("loan", r"^대출금액"), ("debtor", r"^채무자"),
    ("how", r"조성경위"), ("id", r"생년월일|사업자등록|주민등록|^등록번호"), ("post", r"발행회사와의"), ("rel", r"보고자와의|^관계$"), ("type", r"^구분"), ("job", r"^직업"),
    ("lender", r"^차입처"), ("borrower", r"^차입자"), ("amount", r"^차입금액"), ("name", r"성명|명칭"), ("votes", r"의결권있는주식$|주권.*의결권있는주식"), ("rate", r"비율"), ("memo", r"^비고"), ("qty", r"^주식등의수")]
def records(g):
    h = 0
    while h < len(g) and g[h] and (all(c[2] for c in g[h] if c[1]) or (h == 0 and not any(c[0] for c in g[0]))): h += 1
    width = max(map(len, g[:h]), default=0); cols = []
    for i in range(width):
        lab = "".join(dict.fromkeys(re.sub(r"\s", "", r[i][1]) for r in g[:h] if i < len(r)))
        cols.append(next((k for k, p in HEADS if re.search(p, lab)), ""))
    out = []
    for r in g[h:]:
        d = {}
        for i, (code, v, _) in enumerate(r):
            k = CODES.get(code) or (cols[i] if i < len(cols) and not code else "")
            if k and k not in d: d[k] = "" if re.fullmatch(r"[-–ㅡ\s]*", v) else v
        out.append(d)
    return out

def pairs(g_raw):                       # '이름표 | 값' 모양의 표
    out = []
    for tr in re.findall(r"<TR\b[^>]*>(.*?)</TR\s*>", g_raw, re.S | re.I):
        c = [text(b) for _, _, b in CELL.findall(tr)]
        out += [(re.sub(r"\s", "", c[i]), c[i+1]) for i in range(len(c) - 1)]
    return out

def parse(x):
    corr = "".join(re.findall(r"<CORRECTION\b.*?</CORRECTION\s*>", x, re.S | re.I))
    body = re.sub(r"<CORRECTION\b.*?</CORRECTION\s*>", "", x, flags=re.S | re.I)
    if "<TABLE" not in body.upper(): body = x
    m = re.search(r"최초\s*제출일\s*[:：]?\s*(.{0,60})", text(corr or x[:30000]))
    d = dict(first=day(m.group(1)) if m else "", people=[], hold=[], contracts=[], loans=[], subs=[], members=[], how=[])
    f = {}
    for code, v in re.findall(r'<T[EU]\b[^>]*?A(?:CODE|UNIT)="(\w+)"[^>]*>(.*?)</T[EU]\s*>', body, re.S): f.setdefault(code, text(v))
    d.update(duty=day(f.get("RPT_RSP_DT")), base=day(f.get("RPT_REF_DT")), issuer=f.get("CRP_CD", ""), type=f.get("CRP_TP", ""), name=f.get("IFR_NM") or f.get("RPT_RSP_NM", ""), id=f.get("IFR_ID", ""),
        post=f.get("FLT_CRP_RLT", ""), kind=f.get("RPT_DST1", ""), before=num(f.get("SUM_BMT_RT")), rate=num(f.get("SUM_TMT_RT")), why=f.get("SUM_CHN_RWN", ""), shares=num(f.get("FLT_STK_CNT")))
    if d["rate"] is None: d["rate"] = num(f.get("THS_STK_RT"))
    if d["before"] is None: d["before"] = num(f.get("BFR_STK_RT"))
    part, heads, group, sub_src = "", [], "", []
    for cls, tag, inner in TOKEN.findall(body):
        if cls: group = cls; continue
        if tag.upper() != "TABLE":
            s = text(inner)
            if tag.upper() == "TITLE":
                if s: part = re.sub(r"\s", "", s); heads = []
            elif s: heads.append(s)
            continue
        flat = re.sub(r"\s", "", text(inner)); kv = pairs(inner); keys = [k for k, _ in kv]
        head = " ".join(heads[-3:])
        if any(k.startswith("대표자") for k in keys) and any(k.startswith("최대주주") or k.startswith("최다출자자") for k in keys):
            get = lambda p: next((v for k, v in kv if re.match(p, k)), "")
            d["subs"].append(dict(rep=get("대표자"), top=get(r"(?:최대주주|최다출자자)(?!.*(?:지분율|출자비율))"), rate=num(get(r"(?:최대주주|최다출자자).*(?:지분율|출자비율)")),
                part=part, head=head, cls=group))
        elif "차입자" in keys and "차입처" in keys:
            cur = None
            for k, v in kv:
                if k == "차입자": cur = dict(borrower=v, lender="", amount="", term=""); d["loans"].append(cur)
                elif cur and k in ("차입처", "차입금액", "차입기간"): cur[{"차입처": "lender", "차입금액": "amount", "차입기간": "term"}[k]] = v
        else:
            if not d["duty"] and "보고의무발생일" in flat: d["duty"] = day(flat.split("보고의무발생일")[1][:30])
            if not d["name"] and "보고구분" in keys and any(k.startswith("성명") for k in keys):
                d["name"] = next((v for k, v in kv if k == "한글"), "") or next((v for k, v in kv if k.startswith("성명")), "")
                d["id"] = next((v for k, v in kv if "생년월일" in k or "사업자" in k), "")
            if d["rate"] is None and "요약정보" in flat:
                for lab, k in (("이번보고서", "rate"), ("직전보고서", "before")):   # 첫 줄: 주식 수, 비율
                    row = next((r for r in grid(inner) if any(re.sub(r"\s", "", c[1]) == lab for c in r)), [])
                    v = [num(c[1]) for c in row if re.fullmatch(r"[\d,.]+", c[1])]
                    if v and v[-1] <= 100: d[k] = v[-1]
                d["why"] = d["why"] or next((v for k, v in kv if k == "보고사유"), "")
            if "요약정보" in flat and "주요계약체결" in flat:         # 주식을 사기로 계약만 하고 아직 의결권은 없는 보고인지
                now_ = {}
                for r_ in grid(inner):
                    c_ = [re.sub(r"\s", "", c[1]) for c in r_]
                    if "이번보고서" in c_: now_.setdefault(c_[0], c_[c_.index("이번보고서") + 1:])
                g_ = lambda k: next((num(v[0]) if v else None for n, v in now_.items() if n.startswith(k)), None)
                d["deal"] = bool(g_("보유주식등의수") and g_("보유주식등의수") == g_("주요계약체결주식등의수") and any(n.startswith("의결권의수") for n in now_) and not g_("의결권의수"))
            if "계약상대" in flat: d["contracts"] += [r for r in records(grid(inner)) if r.get("party") and not re.match(r"합\s*계", r.get("seq") or r.get("name") or "")]
            elif "대출금액" in flat and "채무자" in flat: d.setdefault("sec", []).extend(records(grid(inner)))
            elif "조합원" in flat and "출자비율" in flat:
                tb = len(d["members"])
                d["members"] += [{**r, "of": heads[-1] if heads else "", "tb": tb} for r in records(grid(inner)) if r.get("name")]
            elif "차입처" in flat:
                d["loans"] += [dict(borrower=r.get("borrower", ""), lender=r["lender"], amount=r.get("amount", ""), term="") for r in records(grid(inner)) if r.get("lender")]
            elif "조성경위" in flat: d["how"] += [r for r in records(grid(inner)) if r.get("how")]
            elif group == "SPC_NM" or ("보고자와의" in flat and "국적" in flat):
                d["people"] += [r for r in records(grid(inner)) if r.get("name")]
            elif group == "CST_CNT1" or ("보유주식등의내역" in flat and "의결권있는주식" in flat):
                d["hold"] += [r for r in records(grid(inner)) if r.get("name") and not re.fullmatch(r"합\s*계", r["name"])]
        if "단위" not in flat[:8]: heads = []
    # 담보계약의 대출금액을 연번으로 이어 붙임
    sec = {}
    for s in d.pop("sec", []): sec.setdefault(s.get("seq"), []).append(s)
    for c in d["contracts"]:
        s = sec.get(c.get("seq"), [])
        qty = lambda a: abs(num(a) or 0)
        s = [a for a in s if qty(a.get("qty")) == qty(c.get("qty"))] or (s if len(s) == 1 else [])
        if s: c.update(loan=s[0].get("loan", ""), debtor=s[0].get("debtor", ""))
    # 대표·최대주주가 어느 법인 것인지 찾기
    is_corp = lambda r: ("개인" not in r["type"]) if r.get("type") else not birth6(r.get("id"))
    corps = [r["name"] for r in d["people"] if is_corp(r)]
    def named(head):                    # 표 위 제목에 적힌 법인 이름
        h = norm(re.sub(r"【.*?】", "", head)); hit = [c for c in [d["name"]] + corps if len(norm(corp_name(c))) > 1 and norm(corp_name(c)) in h]
        return max(hit, key=len) if hit else ""
    plain, upper = [], []
    for s in d["subs"]:
        if "집합투자업자" in s["part"]: s["of"] = ""; s["mng"] = 1
        elif "최대주주" in re.sub(r"\(.*?\)", "", s["head"]) or s["cls"] in ("REP_LAR_SUB",): upper.append(s)
        elif "특별관계자" in s["part"]: plain.append(s)
        else: s["of"] = d["name"]
    for i, s in enumerate(plain):
        s["of"] = named(s["head"]) or (corps[i] if len(plain) == len(corps) else "")
    nth = {}
    for s in upper:                     # '○○의 최대주주'에 관한 표
        base = named(s["head"]) or (d["name"] if s["cls"] == "REP_LAR_SUB" or "보고자의" in s["head"] else "")
        tops = next((names(p["top"]) for p in d["subs"] if base and p.get("of") == base and names(p["top"])), [])
        k = nth[base] = nth.get(base, -1) + 1; me_ = {norm(corp_name(n)) for n in names(s["top"])}
        s["of"] = next((n for n in tops[k:] + tops if norm(corp_name(n)) not in me_ and (len(tops) == 1 or named(s["head"]) in ("", base) or norm(corp_name(named(s["head"]))) == norm(corp_name(n)))), "")   # 최대주주가 둘이면 표 순서대로 짝지음
    for i, r in enumerate(d["members"]):
        h = r["of"]; r["of"] = named(h) or clean(re.sub(r"\[.*?\]|^\s*\d+[.)]\s*", "", h)) if re.search("조합|펀드|투자", h) else ""
    for tb in {r["tb"] for r in d["members"]}:     # 조합 이름이 안 적힌 표는 최대출자자와 비율이 같은 조합을 찾음
        rs = [r for r in d["members"] if r["tb"] == tb]
        if any(r["of"] for r in rs): continue
        hit = {s["of"] for s in d["subs"] for r in rs if s.get("of") and names(s["top"]) and s["rate"] is not None and num(r.get("rate")) is not None
               and norm(corp_name(names(s["top"])[0])) == norm(corp_name(r["name"])) and abs(s["rate"] - num(r["rate"])) < .05}
        if len({norm(h) for h in hit}) == 1:
            for r in rs: r["of"] = next(iter(hit))
    d["corps"] = corps
    return d

def parse_change(x):                    # 거래소 '최대주주 변경' 공시
    rows_ = [[text(b) for _, _, b in CELL.findall(tr)] for tr in re.findall(r"<TR\b[^>]*>(.*?)</TR\s*>", x, re.S | re.I)]
    cells = [c for r in rows_ for c in r]
    key = [re.sub(r"\s", "", c) for c in cells]
    def after(p, start=0, near=None):   # start 뒤에서 처음 나오는 이름표의 값
        end = len(key) - 1 if near is None else min(len(key) - 1, start + near)
        return next((cells[i + 1] for i in range(start, end) if re.search(p, key[i])), "")
    WHO = r"^최대주주등?(?:\(.*\))?$"
    def part(lab):                      # '변경전' '변경후' 바로 옆에 최대주주 이름표가 있는 곳 (정정 전후 표가 앞에 있으면 마지막 것)
        hit = [i for i, k in enumerate(key) if k == lab and after(WHO, i, 4)]
        return hit[-1] if hit else None
    A, B_ = part("변경전"), part("변경후")
    if B_ is None: return None
    d = dict(a=after(WHO, A, 4) if A is not None else "", b=after(WHO, B_, 4), p=num(after(r"^소유비율\(%\)$", B_, 12)), date=day(after(r"^\d+\.변경일자$", B_)), why=after(r"^\d+\.변경사유$", B_), rows=[])
    for r in rows_:
        if len(r) >= 6 and re.search(r"최대주주|특수관계|특별관계", r[1]) and num(r[5]) is not None:
            d["rows"].append((r[0], r[1], num(r[5]), num(r[4])))
    # 세부표 검산: 본표의 주식 수와 비율로 구한 발행주식 총수와 맞지 않는 줄(오타, 증자 전 비율을 그대로 적은 줄)은 주식 수로 다시 계산
    old_n, old_p = (num(after(r"^소유주식수\(주\)$", A, 8)), num(after(r"^소유비율\(%\)$", A, 12))) if A is not None else (None, None)
    cnt = num(after(r"^소유주식수\(주\)$", B_, 8))
    if cnt and d["p"] and old_n and old_p:
        N, N0 = cnt / d["p"] * 100, old_n / old_p * 100
        if "유상증자" in d["why"]: d["grow"] = (N0, N)
        imp = [q / p * 100 if p and q else None for _, _, p, q in d["rows"]]
        near = lambda x, y, tol: abs(x / y - 1) <= tol
        if N0 * .2 < N < N0 * 5:
            for k, (n, rel, p, q) in enumerate(d["rows"]):
                if not imp[k] or abs(q / N * 100 - p) <= .5 or q / N > 1: continue
                stale_ = near(imp[k], N0, .01) and N > N0 * 1.005          # 증자 전 주식 수로 계산한 비율
                alone = not near(imp[k], N0, .01) and not any(j != k and v and near(v, imp[k], .02) for j, v in enumerate(imp))
                if stale_ or alone: d["rows"][k] = (n, rel, round(q / N * 100, 2), q)
    # 세부표에서 끝 글자가 잘린 이름은 본표 이름으로
    for k, (n, rel, p, q) in enumerate(d["rows"]):
        full = next(iter(names(d["a"] if "변경전" in rel.replace(" ", "") else d["b"])), "")
        x, y = norm(corp_name(n)), norm(corp_name(full))
        if len(x) >= 4 and x != y and y.startswith(x) and len(y) - len(x) <= 2: d["rows"][k] = (full, rel, p, q)
    return d if d["b"] and d["date"] and not re.search(r"관계$|^구분|^변경|^최대주주", clean(d["b"])) else None

# ---- 전환사채·신주인수권부사채·교환사채·제3자배정 유상증자의 인수자 ----
FUND = r"[(\[]([^()\[\]]*(?:집합투자업자|신탁업자|수탁자|신탁업자로서|투자일임업자)[^()\[\]]*)[)\]]"
def investors(cell):                    # 한 칸 -> [(이름, 덧붙임)], 업무집행조합원
    t = clean(str(cell).replace("&cr;", " ")); gp = ""
    m = re.search(r"\(\s*(?:업무집행조합원|업무집행사원|대표조합원|GP)\s*[:：]?\s*((?:[^()]|\([^()]*\))+)\)", t)
    if m and clean(m.group(1)): gp = clean(m.group(1)); t = clean(t[:m.start()] + t[m.end():])
    caps = list(re.finditer(FUND, t))
    if caps:                            # 펀드 돈으로 산 경우: 운용사를 앞세우고, 없으면 신탁업자
        rest = [clean(q) for q in re.split(FUND, t)[::2]]; pre = not rest[0]
        who_ = [q for q in rest if q]; out = []
        if not who_:
            f = clean(re.sub(r"(?:의)?\s*(?:집합투자업자|신탁업자|수탁자).*$", "", caps[0].group(1))); return [(f, "펀드")], gp
        for i, n in enumerate(who_):
            c = caps[min(i, len(caps) - 1)].group(1); mng = "집합투자업자" in c or "일임" in c
            f = clean(re.sub(r"(?:의)?\s*(?:집합투자업자|신탁업자|수탁자).*$", "", c)); f = "" if re.match(r"본건|자본시장|이하", f) else f
            out.append((n.strip(" ,/"), ("펀드 운용사" if mng else "펀드 신탁업자(실제 투자자 확인 필요)") + (f" · {f}" if f else ""), mng))
        return [(n, k) for n, k, g in out if g] or [(n, k) for n, k, g in out], gp
    m = re.fullmatch(r"(.*?\S)\s*\[(.+)\]", t)
    if m and re.search(r"증권|은행|금융", m.group(1)): return [(m.group(1), "펀드 신탁업자(실제 투자자 확인 필요) · " + clean(m.group(2)))], gp
    ns = [n for n in names(re.sub(r"\s*(?:외|등)\s*\d+\s*(?:인|명|개사).*$", "", t)) if not re.search(r"미정|추후|확정\s*예정", n)]
    return [(n, "여러 명 합산 금액" if len(ns) > 1 else "") for n in ns], gp
def parse_issue(x, title):
    corr = "".join(re.findall(r"<CORRECTION\b.*?</CORRECTION\s*>", x, re.S | re.I))
    body = re.sub(r"<CORRECTION\b.*?</CORRECTION\s*>", "", x, flags=re.S | re.I)
    if "<TABLE" not in body.upper(): body = x
    m = re.search(r"최초\s*제출일\s*[:：]?\s*(.{0,60})", text(corr or x[:30000]))
    T_ = re.sub(r"\s", "", title)
    d = dict(first=day(m.group(1)) if m else "", kind="신주인수권부사채" if "신주인수권부" in T_ else "교환사채" if "교환사채" in T_ else "전환사채" if "전환사채" in T_ else "유상증자", seq="", total=None, pay="", inv=[], subs=[], seen=0, off=0)
    why = re.sub(r"\s", "", text(corr or "")) if "정정" in title else ""
    d["was"] = ""                       # 정정 전 납입일. 같은 날 여러 건을 결정한 회사에서 어느 건의 정정인지 찾는 데 씀
    for t in re.findall(r"<TABLE(?=[\s>]).*?</TABLE\s*>", corr, re.S | re.I) if corr else []:
        for r in grid(t):
            c = [x_[1] for x_ in r]
            if len(c) < 3 or d["was"]: continue
            m = re.search(r"납\s*입\s*(?:기)?\s*일[^0-9]{0,20}(20\d\d\s*[년.\-/]\s*\d{1,2}\s*[월.\-/]\s*\d{1,2})", c[-2])
            if m: d["was"] = day(m.group(1))
            elif re.search(r"납입(?:기)?일", re.sub(r"\s", "", c[0])) and "정정전" not in re.sub(r"\s", "", c[-2]): d["was"] = day(c[-2])
    qty, price, inv = [], {}, None
    for t in re.findall(r"<TABLE(?=[\s>]).*?</TABLE\s*>", body, re.S | re.I):
        flat = re.sub(r"\s", "", text(t)); g = [[c[1] for c in r] for r in grid(t)]; key = [[re.sub(r"\s", "", c) for c in r] for r in g]
        hd = key[0] if key else []
        a = next((i for i, c in enumerate(hd) if "대상자" in c and re.search(r"대상자(?:명)?$", c)), None)
        b = next((i for i, c in enumerate(hd) if re.search(r"권면.*총액|배정주식수|발행금액", c)), None)
        if a is not None and b is not None and len(g) > 1:      # 정정 전·후 표가 함께 실리면 마지막 표가 최종본
            inv = [(r[a], num(r[b]), next((r[i] for i, c in enumerate(hd) if "관계" in c), "")) for r in g[1:] if len(r) > max(a, b)]; d["subs"] = []; d["seen"] = 1; continue
        if "출자자수" in flat and len(g) > 2 and "명칭" in hd[0]:
            for r in g[2:]:
                if len(r) < 8 or JUNK.match(r[0]): continue
                s = next((q for q in d["subs"] if q["of"] == r[0]), None)
                if not s: s = dict(of=r[0], rep=[], mng=[], top=[]); d["subs"].append(s)
                for k, i in (("rep", 2), ("mng", 4), ("top", 6)):
                    if not JUNK.match(r[i]) and (r[i], num(r[i+1])) not in s[k]: s[k].append((r[i], num(r[i+1])))
            continue
        for r, k in zip(g, key):
            if not k: continue
            if "사채의종류" in k[0] and "회차" in k: d["seq"] = re.sub(r"\D", "", r[len(k) - 1 - k[::-1].index("회차") + 1])[:3] if k.index("회차") + 1 < len(r) else ""
            elif re.match(r"2\.사채의권면", k[0]): d["seen"] = 1; d["total"] = num(r[-1]) if re.search(r"\d", r[-1]) else None
            elif re.match(r"1\.신주의종류와수", k[0]): d["seen"] = 1; qty.append(num(r[-1]) if re.search(r"\d", r[-1]) else None)
            elif "신주발행가액" in k[0] and any("주식(원)" in c for c in k):
                v = next((num(c) for c in reversed(r) if re.fullmatch(r"[\d,.\s]+", c) and num(c)), None)
                if v: price.setdefault("보통" if any("보통주식" in c for c in k) else "기타", v)
            elif re.match(r"\d+\.납입일", k[0]): d["pay"] = day(r[-1])
            elif re.match(r"\d+\.증자방식", k[0]): d["way"] = clean(r[-1])[:40]
    if d["kind"] == "유상증자":
        d["total"] = sum(q for q in qty if q) or None
    p1 = next(iter(price.values())) if len(price) == 1 else None
    if d["kind"] == "유상증자" and d["total"] and p1: d["sum"] = d["total"] * p1
    # 증자 배정표에 주식 수 대신 금액을 적은 공시: 합계가 새 주식 수가 아니라 새 주식 수 x 발행가와 맞으면 금액으로 봄
    if d["kind"] == "유상증자" and inv and d["total"] and p1 and p1 > 1.5:
        sum_ = sum(v for c_, v, _ in inv if v and not JUNK.match(clean(c_)))
        if sum_ > d["total"] * 1.5 and abs(sum_ / (d["total"] * p1) - 1) < .05: inv = [(c_, v and round(v / p1), rel) for c_, v, rel in inv]
    for cell, v, rel in inv or []:
        if JUNK.match(clean(cell)) or not v: continue
        ns, gp = investors(cell); rel = "" if re.match(r"^(?:[-–\s]*|(?:해당\s*사항\s*)?(?:관계\s*)?없음\.?|해당\s*없음\.?|무|미해당)$", clean(rel)) else clean(rel)
        for n, note in ns:
            won_ = v if d["kind"] != "유상증자" else v * p1 if p1 else None
            o = next((q for q in d["inv"] if norm(corp_name(q["name"])) == norm(corp_name(n))), None)
            if o:
                o["amt"] = (o["amt"] or 0) + won_ if won_ else o["amt"]; o["sh"] = (o["sh"] or 0) + v if d["kind"] == "유상증자" else None
            else: d["inv"].append(dict(name=n, amt=won_, sh=v if d["kind"] == "유상증자" else None, rel=rel, note=note))
        if gp and ns and not any(norm(corp_name(s["of"])) == norm(corp_name(ns[0][0])) for s in d["subs"]): d["subs"].append(dict(of=ns[0][0], rep=[], mng=[(gp, None)], top=[]))
    d["off"] = 1 if d["seen"] and "정정" in title and d["total"] is None and not d["inv"] else 0       # 금액과 대상자가 모두 지워짐 = 철회·취소
    d["ask"] = 1 if not d["off"] and re.search(r"철회|발행취소|결정취소|미발행|불발행", why) else 0
    return d
# ---- 본문 한 건을 읽어 필요한 내용만 남김 (원문은 파일로 저장돼 있으므로 메모리에 쌓지 않음) ----
parsed, odd, issues, odd2, moves, nofile, have_doc = {}, [], {}, [], {}, [], set()
def digest(no, x):
    have_doc.add(no); title = need[no]["report_nm"]
    if not x: nofile.append(no); return
    if "대량보유" in title:
        try:
            p = parse(x)
            if not p["name"] or p["rate"] is None: odd.append(no)
            parsed[no] = p
        except Exception: odd.append(no)
    if ISSUE.search(re.sub(r"\s", "", title)):
        try: issues[no] = parse_issue(x, title)
        except Exception: odd2.append(no)
    if "최대주주" in title:
        c = parse_change(x)
        if c: moves[no] = c

need = {}
for cc, d in info.items():
    for r in d["list"] + d.get("b", []):
        if r["rcept_dt"] >= (since2 if "최대주주" in r["report_nm"] else since) and "철" not in (r.get("rm") or ""):   # 철회된 보고서 제외
            need[r["rcept_no"]] = {**r, "cc": cc}
recent = set(need); need.update({n: r for n, r in old_docs.items() if n not in need})
SAVED = SAVE + "/받은자료"
def retry(f, ok, n=5):                  # 드라이브가 파일 목록이나 내용을 늦게 내줄 때가 있어 잠시 쉬었다 다시 읽음
    for k in range(n):
        try: v = f()
        except OSError: v = None
        if ok(v): return v
        time.sleep(2 * (k + 1))
    return v
stored = retry(lambda: os.listdir(SAVED), lambda v: v and any(x.startswith("본문_") for x in v), 5 if os.path.exists(f"{SAVED}/회사목록.zip") else 1) or []
index = load(f"{SAVED}/파일목록.json.gz") or []      # 목록이 안 읽혀도 이름으로 바로 열 수 있게 따로 적어 둠
index = sorted({x for x in stored if x.startswith("본문_") and x.endswith(".json.gz")} | set(index))
# 해석 결과 저장: 본문 해석 코드(3번 부분)가 그대로면 지난번 결과를 쓰고, 바뀌었으면 여러 묶음으로 나눠 동시에 다시 해석
import gc, hashlib, multiprocessing, pickle
code_ = open("update.py", encoding="utf-8").read() if os.path.exists("update.py") else ""
READ_VER = hashlib.sha1(code_[code_.find("#@title 3."):code_.find("# ---- 본문 한 건을 읽어")].encode()).hexdigest() if "#@title 3." in code_ else ""
NOTE = f"{SAVED}/해석"; os.makedirs(NOTE, exist_ok=True)
def note(name, body=True):              # 저장된 해석 결과. 쓸 수 없으면 None. 앞부분(판 번호)만 읽으면 금방 끝남
    try:
        with gzip.open(f"{NOTE}/{name}.pkl", "rb") as f:
            v = pickle.load(f)
            if not READ_VER or v.get("ver") != READ_VER or any(k_ in need for k_ in v["skip"]): return None
            return pickle.load(f) if body else v
    except Exception: return None
def read_file(name):                    # 본문 파일 하나를 해석해 결과를 저장하고 돌려줌
    global parsed, odd, issues, odd2, moves, nofile, have_doc
    part = retry(lambda: load(f"{SAVED}/{name}"), lambda v: v is not None, 3)
    if part is None: return None
    keep = parsed, odd, issues, odd2, moves, nofile, have_doc
    parsed, odd, issues, odd2, moves, nofile, have_doc = {}, [], {}, [], {}, [], set()
    for k_, v in part.items():
        if k_ in need: digest(k_, v)
    head_ = dict(ver=READ_VER, skip=[k_ for k_ in part if k_ not in need]); out = dict(parsed=parsed, odd=odd, issues=issues, odd2=odd2, moves=moves, nofile=nofile, have=[k_ for k_ in part if k_ in need])
    parsed, odd, issues, odd2, moves, nofile, have_doc = keep
    with gzip.open(f"{NOTE}/{name}.tmp{os.getpid()}", "wb", compresslevel=3) as f: pickle.dump(head_, f); pickle.dump(out, f)
    os.replace(f"{NOTE}/{name}.tmp{os.getpid()}", f"{NOTE}/{name}.pkl"); return out
t_ = time.time(); gc.disable()          # 기록이 많아 메모리 정리 작업이 오히려 시간을 씀
again = [n for n in index if note(n, False) is None]; cores = min(4, os.cpu_count() or 1)
if len(again) > 3 and cores > 1:
    def some(names):
        for n in names:
            try: read_file(n)
            except Exception: pass
    fork = multiprocessing.get_context("fork"); team = [fork.Process(target=some, args=(again[i::cores],)) for i in range(cores)]
    for w in team: w.start()
    for w in team: w.join()
unread = []
for k, name in enumerate(index, 1):
    part = note(name) or read_file(name)
    if part is None: unread.append(name)
    else:
        for no in (n for n in part["have"] if n not in have_doc):
            for a, b in ((parsed, "parsed"), (issues, "issues"), (moves, "moves")):
                if no in part[b]: a[no] = part[b][no]
            for a, b in ((odd, "odd"), (odd2, "odd2"), (nofile, "nofile")):
                if no in part[b]: a.append(no)
        have_doc |= set(part["have"])
    if k % 10 == 0: print(f"\r  저장된 파일 여는 중 {k}/{len(index)}", end="")
say(f"본문 파일 {len(index)}개 가운데 새로 해석한 것 {len(again)}개, 읽는 데 {time.time() - t_:.0f}초, 처음부터 {time.time() - START:.0f}초, 그 앞 단계 {t_ - START:.0f}초"); gc.enable()
print(f"\n저장된 본문 파일 {len(index)}개" + (f", 이 가운데 {len(unread)}개는 읽지 못함" if unread else ""))
if len(unread) > 5:
    raise RuntimeError("드라이브에 저장된 파일을 읽지 못했습니다. 처음부터 다시 받지 않도록 멈췄습니다. 런타임 → 런타임 연결 해제 및 삭제 후 다시 모두 실행을 누르세요.")
todo = [n for n in sorted(need, reverse=True) if n not in have_doc]

def one(no):
    try:
        x = document(no); time.sleep(0.2); return no, x, None
    except Stop as err: return no, None, str(err)
    except Exception: return no, None, None
def gather(nos, go=lambda: True):       # 40건마다 저장. 멈춰야 하면 그 까닭을 돌려줌
    for i in range(0, len(nos), 40):
        if not go(): return "오늘 몫을 다 받음"
        part, stop = {}, None
        for no, x, err in pool.map(one, nos[i:i+40]):
            if x is not None: part[no] = x
            stop = stop or err
        if part:
            name = f"본문_{time.time_ns()}.json.gz"
            save(f"{SAVED}/{name}", part); index.append(name)
            save(f"{SAVED}/파일목록.json.gz", index)
            for no, x in part.items(): digest(no, x)
        save(use_file, used)
        if stop: return stop
fresh = extra - ready
with ThreadPoolExecutor(4) as pool:
    stop = gather([n for n in todo if n in recent and need[n]["cc"] not in fresh])                 # 이미 화면에 있는 회사 먼저
    if stop: raise RuntimeError(stop)
    for cc in [c for c in targets if c in fresh and c in info]:                    # 새 회사는 한 곳씩 끝까지
        if halt: break
        halt = gather([n for n in todo if n in recent and need[n]["cc"] == cc], room) or ""
    by_old = {}
    for n in todo:
        if n not in recent: by_old.setdefault(need[n]["cc"], []).append(n)
    for cc in targets:                                                             # 옛 공시는 맨 나중에, 한 곳씩 끝까지
        if halt: break
        if cc in by_old: halt = gather(by_old[cc], room) or ""
save(f"{SAVED}/파일목록.json.gz", index)
lack = {need[n]["cc"] for n in recent if n not in have_doc}
lack_old = {r["cc"] for n, r in old_docs.items() if n not in have_doc}               # 옛 공시를 다 못 받은 회사는 옛 공시를 아직 쓰지 않음
need = {n: r for n, r in need.items() if n in recent or r["cc"] not in lack_old}
old_ok = {cc for cc in targets if cc in info and cc not in helper and cc not in lack_old and os.path.exists(f"{SAVED}/옛목록_{targets[cc][1]}.json.gz")}
ready |= {cc for cc in fresh if cc in info and cc not in lack}
save(ready_file, sorted(targets[cc][1] for cc in ready))
save(use_file, used)
wait = extra - ready                    # 아직 다 못 받은 새 회사는 이번 화면에서 뺌 (받은 자료는 남아 있어 다음에 이어받음)
for cc in wait: info.pop(cc, None); targets.pop(cc)
gone_co = [cc for cc in targets if cc in info and cc not in helper and not info[cc]["hold"] and not info[cc]["exec"] and not any(r["rcept_dt"] >= since2 for r in info[cc]["list"])]     # 3년 치 정기보고서도 최근 2년 지분 공시도 없음: 합병·상장폐지된 옛 종목코드
for cc in gone_co: info.pop(cc); targets.pop(cc)
need = {n: r for n, r in need.items() if r["cc"] in targets}
parsed, issues, moves = ({n: v for n, v in d.items() if n in need} for d in (parsed, issues, moves))
odd, odd2, nofile = ([n for n in d if n in need] for d in (odd, odd2, nofile))
miss = [n for n in need if n not in have_doc]

# 어느 법인의 대표·최대주주인지 못 정한 표: 같은 회사의 다른 보고서에서 대표와 최대주주가 똑같은 법인이 하나뿐이면 그 법인으로
who = lambda s: (tuple(sorted(norm(n) for n in names(s["rep"]))), tuple(sorted(norm(corp_name(n)) for n in names(s["top"]))))
known = {}
for no, p in parsed.items():
    for s in p["subs"]:
        if s.get("of") and all(who(s)): known.setdefault((need[no]["cc"], who(s)), {})[norm(corp_name(s["of"]))] = s["of"]
for no, p in parsed.items():
    for s in p["subs"]:
        k = known.get((need[no]["cc"], who(s)), {})
        if not s.get("of") and not s.get("mng") and all(who(s)) and len(k) == 1: s["of"] = next(iter(k.values()))
cnt = lambda k: sum(len(p[k]) for p in parsed.values())
print(f"\r본문 {len(parsed)}건을 읽음: 특별관계자 {cnt('people')}줄, 계약 {cnt('contracts')}줄, 차입 {cnt('loans')}줄, 대표·최대주주 표 {cnt('subs')}개")
if odd:
    print(f"양식이 달라 일부만 읽은 보고서 {len(odd)}건. 원문에서 직접 확인하세요:")
    for no in odd[:15]: print(f"  {targets[need[no]['cc']][0]} {need[no]['flr_nm']} https://dart.fss.or.kr/dsaf001/main.do?rcpNo={no}")

print(f"손익을 받은 회사 {len(profit)}곳")
print(f"발행 결정 공시 {len(issues)}건을 읽음: 인수자가 적힌 것 {sum(1 for d in issues.values() if d['inv'])}건" + (f", 읽지 못한 것 {len(odd2)}건" if odd2 else ""))

print(f"최대주주변경 공시 {len(moves)}건을 읽음")

#@title 4. 정리하고 화면·엑셀 만들기
import os, copy
order = {p[2]: i for i, p in enumerate(PERIODS)}
def table(data):
    df = pd.DataFrame(data).astype(object).fillna("")
    if len(df):
        df = df[~df["이름"].astype(str).str.strip().isin(["", "-", "계", "합계", "소계"])].astype(str).drop_duplicates()
    return df
COLS = dict(
    exec=dict(이름="nm", 출생연월="birth_ym", 직위="ofcps", 등기="rgist_exctv_at", 상근="fte_at", 담당="chrg_job", 주요경력="main_career", 최대주주관계="mxmm_shrholdr_relate", 재직기간="hffc_pd", 임기만료="tenure_end_on", 접수번호="rcept_no"),
    hold=dict(이름="nm", 관계="relate", 주식종류="stock_knd", 기말주식수="trmend_posesn_stock_co", 기말지분율="trmend_posesn_stock_qota_rt", 기준일="stlm_dt", 접수번호="rcept_no"),
    chg=dict(이름="mxmm_shrholdr_nm", 변동일="change_on", 지분율="qota_rt", 변동원인="change_cause", 접수번호="rcept_no"),
    inv=dict(이름="inv_prm", 목적="invstmnt_purps", 기말수량="trmend_blce_qy", 기말지분율="trmend_blce_qota_rt", 기말장부가액="trmend_blce_acntbk_amount", 기준일="stlm_dt", 접수번호="rcept_no"))
def sheet(k):
    return table([{"회사": targets[cc][0], "종목코드": targets[cc][1], "보고서": r["보고서"], **{a: r.get(b) for a, b in COLS[k].items()}} for cc, d in info.items() for r in d[k]])
execs, holders, changes, invs = sheet("exec"), sheet("hold"), sheet("chg"), sheet("inv")
if len(holders): holders = holders[~holders["이름"].str.strip().str.fullmatch(r"(?:기타|일반|소액)\s*(?:소액)?\s*주주.*")]     # 나머지 주주를 합친 줄은 한 사람이 아님

# ---- 5% 보고: 정정공시는 원래 보고 날짜로, 고쳐진 원본은 정정본으로 바꿔 씀 ----
ymd = lambda s: f"{s[:4]}-{s[4:6]}-{s[6:8]}"
def basis(r):                           # 정기보고서가 기준으로 삼은 날 (접수일이 아님)
    return day(r["기준일"]) or r["보고서"][:4] + {"사": "-12-31", "반": "-06-30", "3": "-09-30"}[r["보고서"][5]]
api = {r["rcept_no"]: r for d in info.values() for r in d["big"]}
reports = []
for no, r in need.items():
    if "대량보유" not in r["report_nm"]: continue
    p, a = parsed.get(no), api.get(no, {})
    name = (p and p["name"]) or a.get("repror") or r["flr_nm"]
    rid = re.sub(r"\D", "", p["id"]) if p else ""
    reports.append(dict(no=no, cc=r["cc"], co=targets[r["cc"]][0], filed=ymd(r["rcept_dt"]), date=ymd(r["rcept_dt"]), fix="정정" in r["report_nm"], p=p, name=nm(name), key=(r["cc"], norm(corp_name(name))), rid=rid,
        rate=p["rate"] if p and p["rate"] is not None else num(a.get("stkrt")), before=p["before"] if p else None, why=clean((p and p["why"]) or a.get("report_resn")).lstrip("- "), root=no))
idname = {}                             # 이름이 바뀐 보고자는 등록번호로 이어 줌
for r in sorted(reports, key=lambda r: r["no"]):
    if len(r["rid"]) >= 6: r["key"] = idname.setdefault((r["cc"], r["rid"]), r["key"])
reports.sort(key=lambda r: r["no"]); by_key = {}
for r in reports:
    if r["fix"]:
        first, duty = (r["p"] or {}).get("first", ""), (r["p"] or {}).get("duty", "")
        prev = by_key.get(r["key"], [])
        o = next((q for q in reversed(prev) if first and q["filed"] == first and not (duty and q["p"] and q["p"]["duty"] and q["p"]["duty"] != duty)), None) \
            or next((q for q in reversed(prev) if first and q["filed"] == first), None) or next((q for q in reversed(prev) if duty and q["p"] and q["p"]["duty"] == duty), None)
        r["root"] = o["root"] if o else r["no"]
        r["date"] = o["date"] if o else first or duty or r["filed"]
        r["nodate"] = not (o or first or duty)
    by_key.setdefault(r["key"], []).append(r)
final = {}
for r in reports: final[r["root"]] = r  # 접수 순서라 마지막 정정본이 남음
good = sorted(final.values(), key=lambda r: (r["date"], r["root"]))
seen = {}
for r in good:                          # 직전 비율이 안 적혀 있으면 앞 보고서의 비율로
    if r["before"] is None and "신규" not in ((r["p"] or {}).get("kind") or r["why"]): r["before"] = seen.get(r["key"])
    if r["rate"] is not None: seen[r["key"]] = r["rate"]
bigs = table([{"회사": r["co"], "종목코드": targets[r["cc"]][1], "이름": r["name"], "보고일": r["date"], "정정제출일": r["filed"] if r["fix"] else "", "보유비율": r["rate"], "직전비율": r["before"], "보고사유": r["why"],
    "비고": "원래 보고 날짜 확인 필요" if r.get("nodate") else "", "접수번호": r["no"]} for r in good])

# ---- 개인과 법인 구분 ----
official = {norm(corp_name(v[0])) for v in targets.values()} | {norm(corp_name(a[0])) for a in listed}     # 상장사 이름
known_person, known_corp = set(), set()
for r in good:
    if not r["p"]: continue
    for q in r["p"]["people"] + [dict(name=r["p"]["name"], type=r["p"]["type"], id=r["p"]["id"])]:
        if q.get("type"): (known_person if "개인" in q["type"] else known_corp).add(norm(corp_name(q["name"])))
    known_corp |= {norm(corp_name(s["of"])) for s in r["p"]["subs"] if s.get("of") and names(s["rep"])}
investees = {norm(corp_name(r["이름"])) for r in invs.to_dict("records")}
def is_person(raw, relate=""):
    k = norm(corp_name(raw))
    if CORP.search(raw) or k in official: return False
    if k in known_person: return True
    if k in known_corp or k in investees: return False
    return bool(re.fullmatch(r"[가-힣]{2,4}|[가-힣](?=.*[*○])[가-힣*○]{1,3}", nm(raw)) or (re.search(r"친인척|배우자|자녀|임원", relate) and "계열회사" != relate))

# ---- 인물: 이름과 출생연월이 모두 같을 때만 한 사람 ----
people, roster = {}, {}
def person(n, b, *where):               # 출생연월이 없으면 나온 곳마다 따로 둠
    return people.setdefault((n, b) if b else (n, "", *where), {"name": n, "birth": b, "jobs": {}, "roles": {}})
if len(execs):
    recs = execs.to_dict("records")
    for r in recs: roster.setdefault((r["회사"], r["보고서"]), []).append(nm(r["이름"]))
    for r in sorted(recs, key=lambda r: order[r["보고서"]]):
        n = nm(r["이름"])
        j = person(n, birth6(r["출생연월"]), r["회사"], "임원")["jobs"].setdefault(r["회사"], {"co": r["회사"], "from": r["보고서"], "_p": set()})
        j["_p"].update(roster[(r["회사"], r["보고서"])])
        j.update(to=r["보고서"], pos=clean(r["직위"]), reg=clean(r["등기"]), duty=clean(r["담당"]), term=clean(r["재직기간"]).strip("-"), career=clean(r["주요경력"]).strip("-"), no=r["접수번호"])

won = lambda s: (lambda v: "" if not v else f"{v/1e8:,.1f}".rstrip("0").rstrip(".") + "억원" if v >= 1e8 else f"{v/1e4:,.0f}만원" if v >= 1e4 else f"{v:,.0f}원")(num(s))
join = lambda *a: " · ".join(dict.fromkeys(x for x in a if x and x != "-"))
pc = lambda v: f"{num(v):g}%" if num(v) is not None else ""
corp_recs, found, births5, lar, parts = {}, [], {}, {}, {}
def put(r, raw, role, where, detail="", relate="", b="", amt=None):
    if norm(corp_name(raw)) == norm(r["co"]) or JUNK.match(clean(raw)): return
    if is_person(raw, relate) or b:
        n = nm(corp_name(raw)); box = person(n, b, r["co"], where)["roles"]; kind = "개인"
    else:
        n = corp_name(raw); b = ""; box = corp_recs.setdefault(norm(n), {"name": n, "roles": {}})["roles"]; kind = "법인·조합"
    j = box.setdefault((r["co"], role, where if re.search("계약|대여|인수자", role) else ""), {"co": r["co"], "role": role, "from": r["date"]})
    if r["date"] >= j.get("to", ""):
        j.update(to=r["date"], detail=detail or j.get("detail", ""), no=r["no"]); j.pop("src", None)
        if r.get("src"): j["src"] = r["src"]
        if amt: j["amt"] = round(amt)
    else: j["from"] = min(j["from"], r["date"])
    found.append({"회사": r["co"], "이름": n, "구분": kind, "출생연월": b, "역할": role, "내용": detail, "보고일": r["date"], "보고자": r["name"], "접수번호": r["no"]})
for r in good:
    p = r["p"]
    if not p: continue
    me = corp_name(p["name"]) or r["name"]
    B = {}                              # 같은 보고서 안에서 출생연월이 확인된 이름
    for q in p["people"] + p["hold"] + [dict(name=p["name"], id=p["id"])]:
        if birth6(q.get("id")) and not CORP.search(q["name"]): B.setdefault(nm(corp_name(q["name"])), set()).add(birth6(q["id"]))
    bd = lambda n: next(iter(B[nm(corp_name(n))])) if len(B.get(nm(corp_name(n)), ())) == 1 else ""
    r["bd"] = {n: next(iter(b)) for n, b in B.items() if len(b) == 1}
    for n, b in r["bd"].items(): births5.setdefault((n, r["co"]), set()).add(b)
    own = {norm(corp_name(h["name"])): h.get("rate") for h in p["hold"]}
    if is_person(p["name"]) or bd(p["name"]): put(r, p["name"], "5% 보고자", "5% 보고자", join(p["post"], r["rate"] is not None and f"합산 {r['rate']:g}%" or ""), b=bd(p["name"]))
    for q in p["people"]:
        put(r, q["name"], f"{me}의 특별관계자", me, join(q.get("rel"), q.get("post"), pc(own.get(norm(corp_name(q["name"]))))), q.get("rel", ""), bd(q["name"]))
    for s in p["subs"]:
        of = corp_name(s.get("of")) or ("집합투자업자" if s.get("mng") else "법인명 확인 필요(특별관계자)")
        if s["cls"].endswith("_LAR_SUB") and not s.get("of"): of = "법인명 확인 필요(상위 주주)"
        for n in names(s["rep"]): put(r, n, f"{of} 대표", of, b=bd(n))
        for n in names(s["top"]): put(r, n, f"{of} 최대주주", of, pc(s["rate"]), b=bd(n))
        if s.get("of") and names(s["top"]): lar[norm(of)] = dict(of=of, top=names(s["top"]), p=s["rate"], date=r["date"], no=r["no"], bd=r["bd"])
    mm = {}
    for q in p["members"]:
        put(r, q["name"], f"{corp_name(q['of']) or '조합명 확인 필요'} 조합원", q["of"], "출자 " + pc(q.get("rate")) if pc(q.get("rate")) else "", b=bd(q["name"]))
        if q["of"]: mm.setdefault(norm(corp_name(q["of"])), []).append((q["name"], num(q.get("rate"))))
    for k, v in mm.items(): parts[k] = dict(rows=v, date=r["date"], no=r["no"], bd=r["bd"])
    for q in p["contracts"]:
        t = q.get("kind", "") + " " + q.get("memo", "")
        role = "담보 계약 상대방" if re.search(r"담보|질권|대출|소비대차", t) or num(q.get("loan")) else "매매 계약 상대방" if re.search(r"매매|양수|양도|매수|매도|옵션|인수|취득|처분", t) else "그 밖의 계약 상대방"
        for n in names(q["party"]):
            if norm(corp_name(n)) != norm(corp_name(q.get("name"))):
                put(r, n, role, corp_name(q.get("name")) or me, join(corp_name(q.get("name")), clean(q.get("kind")), q.get("qty") and num(q["qty"]) and f"{abs(num(q['qty'])):,.0f}주" or "", won(q.get("loan")) and "대출 " + won(q.get("loan")), day(q.get("date"))), b=bd(n))
    for q in p["loans"]:
        for n in names(q["lender"]): put(r, n, "자금 대여자(차입처)", corp_name(q["borrower"]) or me, join(corp_name(q["borrower"]) and corp_name(q["borrower"]) + "에게", won(q["amount"]), q["term"]), b=bd(n))
    for q in p["how"]:
        for m in re.finditer(r"([가-힣A-Za-z0-9()㈜&]{2,25}?)(?:으로|로)부터\s*(?:[가-힣]+\s*){0,3}?(?:차입|대여|대출|빌)", q["how"]):
            for n in names(m.group(1)): put(r, n, "자금 대여자(본문 문장)", corp_name(q.get("name")) or me, clean(q["how"])[:120], b=bd(n))

# ---- 최대주주 변경 예정: '최대주주 변경을 수반하는 주식양수도 계약' 공시에서 잔금과 변경 예정일을 읽음 ----
SALE = re.compile(r"최대주주변경을수반하는주식양수도계약")
def parse_sale(x):                      # 정정공시는 앞에 정정 전후 표가 붙으므로 같은 이름표가 여러 번 나오면 마지막 것을 씀
    v = {}
    for t in re.findall(r"<TABLE(?=[\s>]).*?</TABLE\s*>", x, re.S | re.I):
        for row in grid(t):
            c = [k[1] for k in row]; k = [re.sub(r"[\s\-–]", "", z) for z in c]
            for i, z in enumerate(k[:-1]):
                n = next((f for f, p in (("sell", r"^양도인$"), ("buy", r"^양수인$"), ("qty", r"^양수도주식수\(주\)$"), ("amt", r"^양수도대금\(원\)$"), ("plan", r"양수도대금의지급일정"), ("top", r"^\d*\.?변경예정최대주주$"), ("due", r"^변경예정일자$"), ("pct", r"^예정소유비율\(%\)$"), ("date", r"^\d*\.?계약일자$")) if re.search(p, z)), "")
                w = next((c[j] for j in range(i + 1, len(k)) if k[j] != z), "")
                if n and w: v[n] = w
    if not v.get("amt") and not v.get("top"):        # '투자판단 관련 주요경영사항'으로 낸 것은 표가 아니라 글로 적혀 있음
        t = text(x); i = t.rfind("주요내용"); t = t[i:i + 3000] if i >= 0 else ""; f = lambda p: (re.search(p, t) or ["", ""])[1].strip()
        v = dict(sell=f(r"양도인\s*:\s*(.+?)\s*\d+[).]"), buy=f(r"양수인\s*:\s*(.+?)\s*\d+[).]"), amt=f(r"(?:양수도\s*(?:금액|대금)|매매대금)\s*:\s*([\d,]+)\s*원"), date=f(r"계약\s*체결일\s*:\s*(20\d{2}\s*[년.\-]\s*\d{1,2}\s*[월.\-]\s*\d{1,2})"), plan=t)
        if not v["amt"] or not v["buy"]: return None
    amt, plan, bal, bd, tbd = num(v.get("amt")), clean(v.get("plan")), None, "", False
    for m in re.finditer(r"잔\s*금", plan):         # '잔금 : 5,197,035,000원 (2026.12.28 지급 예정)' '잔금(2025년 2월 28일) : 15,901,473,668원'
        seg = plan[m.start():m.start() + 150]; seg = seg[:4] + re.split(r"계약금|중도금|합\s*계|총\s*액|잔\s*금", seg[4:])[0]
        a = next((num(q) for q in re.findall(r"\d{1,3}(?:,\d{3}){2,}(?![\d,]*\s*주)", seg)), None)
        if a and a >= 1e8 and (not amt or a <= amt * 1.001): bal, bd = a, day(seg) or bd; tbd = "미정" in seg and not day(seg)
    return dict(sell=corp_name(v.get("sell")), buy=corp_name(v.get("buy")), amt=amt, qty=num(v.get("qty")), top=corp_name(v.get("top")) if re.search(r"[A-Za-z가-힣]", v.get("top") or "") else "", due=day(v.get("due")), pct=num(v.get("pct")), date=day(v.get("date")), bal=bal, bd=bd, tbd=tbd, last=max([d_ for d_ in map(day, re.findall(r"20\d{2}\s*[.\-/년]\s*\d{1,2}\s*[.\-/월]\s*\d{1,2}", plan)) if d_], default=""), plan=plan[:900])
def sales():
    path = f"{SAVE}/받은자료/양수도계약.json.gz"; b = load(path) or dict(at=0, day=str(today), done={}, items={}, docs={}); year = today - datetime.timedelta(days=365)
    keep_ = lambda r: SALE.search(re.sub(r"\[.*?\]|\s", "", r["report_nm"])) and r.get("corp_code") in targets and r["corp_code"] not in helper
    try:
        new = [cc for cc in targets if cc not in helper and cc not in b["done"]]
        def first(cc): return cc, [r for r in filings(cc, "I", year.strftime("%Y%m%d")) if keep_(r)]
        with ThreadPoolExecutor(4) as pool_:
            for cc, rs in pool_.map(first, new[:600]):
                b["done"][cc] = str(today)
                for r in rs: b["items"][r["rcept_no"]] = dict(cc=cc, nm=r["report_nm"], dt=r["rcept_dt"])
        if b["at"] and not quiet(b["at"]):      # 그 뒤로는 회사별로 묻지 않고 날짜별 전체 목록에서 고름
            for r in filings(None, "I", (datetime.date.fromisoformat(b["day"]) - datetime.timedelta(days=1)).strftime("%Y%m%d")):
                if keep_(r): b["items"][r["rcept_no"]] = dict(cc=r["corp_code"], nm=r["report_nm"], dt=r["rcept_dt"])
        with ThreadPoolExecutor(4) as pool_:
            for no, x in pool_.map(lambda n: (n, document(n)), [n for n in b["items"] if n not in b["docs"]]):
                if x is not None: b["docs"][no] = x
        b.update(at=time.time(), day=str(today))
    except (RuntimeError, Stop, KeyError) as err: say("양수도 계약 공시를 다 받지 못함", type(err).__name__)
    b["items"] = {n: r for n, r in b["items"].items() if r["dt"] >= year.strftime("%Y%m%d")}; b["docs"] = {n: x for n, x in b["docs"].items() if n in b["items"]}; save(path, b); return b
sale_, soon = sales(), {}
sale_docs = {no: parse_sale(x) for no, x in sale_["docs"].items() if x}; live_ = {}
for no in sorted(sale_["items"]):
    r = sale_["items"][no]; p = sale_docs.get(no); L_ = live_.setdefault(r["cc"], []); t = re.sub(r"\s", "", r["nm"])
    same = lambda q, p: 4 * (q["date"] == p["date"] != "") + 2 * (norm(q["sell"]) == norm(p["sell"]) != "") + 2 * (norm(q["buy"]) == norm(p["buy"]) != "")
    if re.search(r"해제|취소|해지|철회", re.sub(r"\[.*?\]", "", t)):
        x = re.sub(r"\s", "", text(sale_["docs"].get(no) or "")); hit = [q for q in L_ if norm(q["buy"])[:6] and norm(q["buy"])[:6] in x.upper() or q["date"] and q["date"] in x] if len(L_) > 1 else L_
        for q in hit or L_: q["off"] = 1
        live_[r["cc"]] = [q for q in L_ if not q.get("off")]; continue
    if not p: continue
    o = max(L_, key=lambda q: same(q, p), default=None) if "정정" in t else None
    if o and (same(o, p) >= 2 or len(L_) == 1):
        when = lambda q: q["bd"] or q["due"]
        if when(p) and when(o) and when(p) > when(o): o.update(n=o["n"] + 1, lp=when(o), ld=ymd(r["dt"]))
        o.update({k: v for k, v in p.items() if v or k in ("due", "bd", "bal", "tbd", "last")}); o["no"] = no; o["a"] = o["a"] or when(p)
    else: L_.append(dict(p, no=no, n=0, a=p["bd"] or p["due"], f=ymd(r["dt"])))
for cc, L_ in live_.items():
    for q in L_:
        done = any(need[n]["cc"] == cc and c["date"] >= (q["date"] or q["f"]) and norm(corp_name(c["b"]))[:5] == norm(q["top"] or q["buy"])[:5] for n, c in moves.items())      # 이미 최대주주가 바뀜
        pay = q["bd"] if q["bd"] and (not q["due"] or abs((datetime.date.fromisoformat(q["bd"]) - datetime.date.fromisoformat(q["due"])).days) <= 60) else q["due"]
        if q["tbd"] or pay and pay < str(today) <= q["last"]: pay = ""      # 잔금일이 미정이거나, 칸에 적힌 날은 지났는데 본문에 더 뒤의 지급일이 있음
        if done or pay and pay < str(today): continue
        soon.setdefault(norm(targets[cc][0]), []).append(dict(y="구주 매각 잔금", d=q["date"] or q["f"], no=q["no"], pay=pay, t=won(q["bal"] or q["amt"]) if q["bal"] or q["amt"] else "", tot=won(q["amt"]) if q["amt"] else "", bal=1 if q["bal"] else 0, bd=1 if pay and pay == q["bd"] else 0, sl=q["sell"], nt=q["top"], pc=q["pct"], due=q["due"], w=[[q["buy"], "", ""]], **({"lt": q["n"], "a": q["a"], "lp": q["lp"], "ld": q["ld"]} if q["n"] else {})))
say(f"양수도 계약 공시 {len(sale_['items'])}건, 읽은 것 {sum(1 for v in sale_docs.values() if v)}건, 최대주주 변경 예정 {sum(map(len, soon.values()))}건 (날짜 있음 {sum(bool(c['pay']) for v in soon.values() for c in v)}건)")

# ---- 전환사채·유상증자 인수자: 정정공시는 원래 결정 날짜로 묶고 마지막 정정본만 씀 ----
issue, by_iss, lost = {}, {}, 0
for no in sorted(issues):
    d, r = issues[no], need[no]; filed = ymd(r["rcept_dt"]); fix = "정정" in r["report_nm"]
    q = dict(no=no, cc=r["cc"], co=targets[r["cc"]][0], filed=filed, date=filed, fix=fix, name=targets[r["cc"]][0], src="발행 공시", d=d, root=no)
    prev = by_iss.setdefault((r["cc"], d["kind"]), [])
    if fix:
        if not d["seen"]: continue                                  # 첨부만 고친 공시
        q["date"] = d["first"] or filed
        c = [o for o in prev if o["date"] == q["date"] or not o["fix"] and ymd(o["no"][:8]) == q["date"]]
        # 장 마감 뒤 낸 공시는 접수일이 다음 영업일로 찍히지만 정정공시에는 실제로 낸 날이 적힘. 그래서 며칠 안에 접수된 원래 공시도 후보로 봄
        lim_ = str(datetime.date.fromisoformat(q["date"]) + datetime.timedelta(days=5)) if re.fullmatch(r"\d{4}-\d\d-\d\d", q["date"]) else ""
        near_ = [o for o in prev if not o["fix"] and q["date"] < o["date"] <= lim_ and o not in c]
        ns_ = {norm(corp_name(i["name"])) for i in d["inv"]}
        tip = {}
        for o in c: tip[o["root"]] = o                              # 결정별 마지막 공시
        def fit(o):                                                 # 같은 결정일 만한 정도: 회차, 정정 전 납입일, 금액, 인수자
            e = o["d"]
            if d["seq"] and e["seq"] and d["seq"] != e["seq"]: return 0
            return 6 * bool(d["seq"] and d["seq"] == e["seq"]) + (4 * (e["pay"] == d["was"]) if d["was"] else 3 * bool(d["pay"] and e["pay"] == d["pay"])) + 2 * bool(d["total"] and e["total"] == d["total"]) \
                + 2 * bool(ns_ & {norm(corp_name(i["name"])) for i in e["inv"]}) + bool(ns_ & {norm(corp_name(i["name"])) for z in c if z["root"] == o["root"] for i in z["d"]["inv"]})
        o = next(iter(tip.values())) if len(tip) == 1 and not (d["seq"] and next(iter(tip.values()))["d"]["seq"] not in ("", d["seq"])) else None
        if not o and tip:
            o = min(tip.values(), key=lambda o: (-fit(o), o["no"]))     # 똑같이 맞으면 가장 오래 안 고친 결정
            if not fit(o): o = None
        if near_ and (not o or fit(o) < 4):
            z_ = max(near_, key=fit)
            if fit(z_) >= 4 and (not o or fit(z_) > fit(o)): o = z_
        if not o and d["seq"]:              # 정정공시에 최초 제출일이 잘못 적힌 경우: 회차가 같으면 같은 결정
            o = next((z for z in reversed(prev) if z["d"]["seq"] == d["seq"] and 0 <= (datetime.date.fromisoformat(filed) - datetime.date.fromisoformat(z["filed"])).days <= 400), None)
            if o: q["date"] = o["date"]
        if not o and not d["off"]:          # 최초 제출일 칸에 직전 정정일을 적은 경우: 그날 낸 공시가 있거나 정정 전 납입일이 이어지고, 금액이나 인수자도 같은 결정
            best, tips_ = 0, {z["root"]: z for z in prev if (datetime.date.fromisoformat(filed) - datetime.date.fromisoformat(z["filed"])).days <= 400}
            for z in tips_.values():
                e = z["d"]; same_ = any(q["date"] in (y["filed"], ymd(y["no"][:8])) for y in prev if y["root"] == z["root"]); was_ = bool(d["was"]) and e["pay"] == d["was"]
                if e["off"] or not (same_ or was_) or d["seq"] and e["seq"] and d["seq"] != e["seq"]: continue
                p_ = 3 * same_ + 4 * was_ + 2 * bool(d["pay"] and d["pay"] == e["pay"]) + 2 * bool(d["total"] and d["total"] == e["total"]) + 2 * bool(ns_ & {norm(corp_name(i["name"])) for i in e["inv"]})
                if p_ >= 6 and p_ > best: best, o = p_, z
            if o: q["date"] = o["date"]
        if o: q["root"] = o["root"]
    prev.append(q); issue[q["root"]] = q
# 철회 공시에 회차가 없어 어느 결정인지 못 찾은 것: 같은 날 결정한 것 중 그때 납입 전이던 수와 철회 수가 같으면 모두 철회로, 아니면 확인 필요로 표시
void = {}
for q in issue.values():
    if q["d"]["off"] and q["root"] == q["no"] and q["fix"]: void.setdefault((q["cc"], q["d"]["kind"], q["date"]), []).append(q)
for (cc_, kind_, date_), offs in void.items():
    tips = [q for q in issue.values() if q["cc"] == cc_ and q["d"]["kind"] == kind_ and q["date"] == date_ and not q["d"]["off"] and (q["d"]["pay"] or "9") >= min(o["filed"] for o in offs)]
    if tips and len(tips) == len(offs):
        for t_, o in zip(tips, offs): issue.pop(o["no"]); o["root"] = t_["root"]; issue[t_["root"]] = o
    else:
        for t_ in tips: t_["d"] = dict(t_["d"], ask=1)
# 납입일을 몇 번 미뤘는지: 같은 결정의 정정공시를 순서대로 보고 납입일이 뒤로 간 횟수를 셈
late = {}
for q in sorted((q for v in by_iss.values() for q in v), key=lambda q: q["no"]):
    pay = q["d"].get("pay") or ""
    if not re.fullmatch(r"20\d\d-\d\d-\d\d", pay): continue
    l_ = late.setdefault(q["root"], dict(n=0, a=pay, b=pay))
    if pay > l_["b"]: l_.update(n=l_["n"] + 1, ld=q["filed"], lp=l_["b"])      # 마지막으로 미룬 날과 그때의 납입일
    l_["b"] = pay
delays = {}                             # 회사별로 보여줄 것: 아직 납입 전이면 한 번, 1년 안에 끝난 것이면 두 번부터
for root, l_ in late.items():
    q = issue[root]; off = bool(q["d"]["off"]); wait_ = not off and l_["b"] >= str(today)
    if l_["n"] >= (1 if wait_ else 2) and max(l_["b"], q["filed"]) >= str(today - datetime.timedelta(days=365)):
        delays.setdefault(norm(q["co"]), []).append(dict(y=q["d"]["kind"] + (f" {q['d']['seq']}회차" if q["d"]["seq"] else ""), n=l_["n"], a=l_["a"], b=l_["b"], no=q["no"], d=q["date"], **({"off": 1} if off else {"wait": 1} if wait_ else {})))
for v in delays.values(): v.sort(key=lambda c: (c.get("wait", 0), c["n"], c["b"]), reverse=True)
for root in [k for k, q in issue.items() if q["d"]["off"]]: issue.pop(root); lost += 1
opens = {}
for q in issue.values():
    d = q["d"]
    if d["kind"] == "유상증자" and not d["inv"] and (d["pay"] or "") >= str(today):
        opens.setdefault(norm(q["co"]), []).append(dict(y="유상증자", way=d.get("way") or "", d=q["date"], no=q["no"], pay=d["pay"], t=won(d["sum"]) if d.get("sum") else "", w=[], **({"lt": late[q["root"]]["n"], "a": late[q["root"]]["a"], **({"ld": late[q["root"]]["ld"], "lp": late[q["root"]]["lp"]} if late[q["root"]]["ld"] >= str(today - datetime.timedelta(days=31)) else {})} if late.get(q["root"], {}).get("n") else {}), **({"fx": q["filed"]} if q["fix"] else {}), **({"ask": 1} if d["ask"] else {})))
issue = sorted((q for q in issue.values() if q["d"]["inv"]), key=lambda q: (q["date"], q["no"]))
cbs, cb_rows = {}, []
for q in issue:
    d = q["d"]; label = d["kind"] + (f" {d['seq']}회차" if d["seq"] else ""); role = ("제3자배정 유상증자" if d["kind"] == "유상증자" else d["kind"]) + " 인수자"
    cbs.setdefault(norm(q["co"]), []).append(dict(y=label, d=q["date"], no=q["no"], **({"lt": late[q["root"]]["n"], "a": late[q["root"]]["a"], **({"ld": late[q["root"]]["ld"], "lp": late[q["root"]]["lp"]} if late[q["root"]]["ld"] >= str(today - datetime.timedelta(days=31)) else {})} if late.get(q["root"], {}).get("n") else {}), t=won(sum(i["amt"] or 0 for i in d["inv"])) if any(i["amt"] for i in d["inv"]) else "", pay=d["pay"], **({"fx": q["filed"]} if q["fix"] else {}), **({"ask": 1} if d["ask"] else {}),
        w=[[nm(corp_name(i["name"])) if is_person(i["name"]) else corp_name(i["name"]), won(i["amt"]) if i["amt"] else f"{i['sh']:,.0f}주" if i["sh"] else "", join(i["rel"], i["note"])] for i in d["inv"]]))
    for i in d["inv"]:
        put(q, i["name"], role, q["root"], join(f"{d['seq']}회차" if d["seq"] else "", won(i["amt"]) if i["amt"] else "", f"{i['sh']:,.0f}주" if i["sh"] else "", i["rel"], i["note"], "철회·취소 언급 있음, 확인 필요" if d["ask"] else ""), i["rel"], amt=i["amt"])
        cb_rows.append({"회사": q["co"], "종목코드": targets[q["cc"]][1], "결정일": q["date"], "정정제출일": q["filed"] if q["fix"] else "", "종류": d["kind"], "회차": d["seq"], "인수자": corp_name(i["name"]), "금액(원)": f"{i['amt']:.0f}" if i["amt"] else "", "주식수": f"{i['sh']:.0f}" if i["sh"] else "", "회사와의 관계": i["rel"], "비고": i["note"], "납입 예정일": d["pay"], "확인할 점": "철회·취소 언급" if d["ask"] else "", "접수번호": q["no"]})
    for s in d["subs"]:
        of = corp_name(s["of"])
        for n, p in s["rep"]: put(q, n, f"{of} 대표", of, pc(p) and "지분 " + pc(p))
        for n, p in s["mng"]: put(q, n, f"{of} 업무집행자", of, pc(p) and "지분 " + pc(p))
        for n, p in s["top"]: put(q, n, f"{of} 최대주주", of, pc(p))
        if s["top"] and norm(of) not in {norm(corp_name(n)) for n, _ in s["top"]} and q["date"] > lar.get(norm(of), {}).get("date", ""):
            lar[norm(of)] = dict(of=of, top=[n for n, _ in s["top"]], p=s["top"][0][1], date=q["date"], no=q["no"], bd={}, src="발행 공시")
for v in cbs.values(): v.sort(key=lambda c: (c["d"], c["no"]), reverse=True)

# ---- 화면용 인물 목록과 '동일인 확인 필요' ----
same = {}
for p in people.values(): same.setdefault(p["name"], []).append(p)
for p in people.values():
    p["jobs"] = list(p["jobs"].values())
    for j in p["jobs"]: j["peers"] = sorted(j.pop("_p") - {p["name"]})
    p["roles"] = sorted(p["roles"].values(), key=lambda j: j["to"], reverse=True)
    n = sum(1 for o in same[p["name"]] if o is not p and not (o["birth"] and p["birth"]))
    if n: p["q"] = n

H, pct = [], lambda s: f"{s}%" if s and s != "-" else ""
for r in holders.to_dict("records"):
    H.append(dict(name=nm(r["이름"]), co=r["회사"], kind="최대주주 등", detail=" ".join(filter(None, [clean(r["관계"]), clean(r["주식종류"]), pct(r["기말지분율"])])), when=r["보고서"], no=r["접수번호"]))
for r in changes.to_dict("records"):
    H.append(dict(name=nm(r["이름"]), co=r["회사"], kind="최대주주 변동", detail=" ".join(filter(None, [r["지분율"].strip("%") and pct(r["지분율"].strip("%")), clean(r["변동원인"])])), when="변동일 " + r["변동일"], no=r["접수번호"]))
for r in reversed(good):
    H.append(dict(name=r["name"], co=r["co"], kind="5% 보고", detail=join(r["rate"] is not None and f"{r['rate']:g}%" or "", r["why"]), when="보고일 " + r["date"] + (f" ({r['filed']} 정정)" if r["fix"] else ""), no=r["no"]))
for c in corp_recs.values():
    for j in sorted(c["roles"].values(), key=lambda j: j["to"], reverse=True):
        H.append(dict(name=c["name"], co=j["co"], kind=j["role"], detail=j["detail"], when=(j["from"] if j["from"] == j["to"] else j["from"] + " ~ " + j["to"]) + f" {j.get('src', '5% 보고')}에 기재", no=j["no"], b=1, **({"amt": j["amt"]} if j.get("amt") else {})))

# ---- 지분 구조 ----
MANUAL = MY["manual"]
listed_by = {norm(a): c for a, c, _ in listed}
canon = {norm(corp_name(by_code[c][0])): norm(n) for n, c in targets.values()}   # 사명이 바뀐 회사도 같은 곳으로
canon.update(MY["alias"])
# 상장사의 정식 명칭(예: 종목 이름은 '가나', 정식 명칭은 '가나코퍼레이션')도 같은 회사로. 맨 아래 formal()이 모아 둔 것
formal_ = load(f"{SAVE}/받은자료/정식명칭.json.gz") or {}
for c_, f_ in formal_.items():
    for n_ in f_["n"]:
        k_, z_ = norm(corp_name(n_)), by_code.get(c_, ("",))[0]
        if len(k_) >= 3 and z_ and k_ not in listed_by: canon.setdefault(k_, canon.get(norm(z_), norm(z_)))
# 영문 약자를 한글로 읽은 표기(예: AB전자, 에이비전자)는 같은 회사로 봄. 상장사 이름이 있으면 그 이름을 씀
ABC = dict(zip("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "에이 비 씨 디 이 에프 지 에이치 아이 제이 케이 엘 엠 엔 오 피 큐 알 에스 티 유 브이 더블유 엑스 와이 제트".split()))
read = lambda k: re.sub(r"[A-Z]+", lambda m: "".join(ABC[c] for c in m[0]) if len(m[0]) < 5 else m[0], k)
sound, same_sound = {}, set()
for a, b in [(k, k) for k in listed_by] + list(canon.items()):
    if sound.setdefault(read(a), b) != b and canon.get(sound[read(a)], sound[read(a)]) != canon.get(b, b): same_sound.add(read(a))      # 소리가 같은 상장사가 둘이면 합치지 않음
listed_name = {norm(a): a for a, _, _ in listed}; listed_name.update({norm(n): n for n, _ in targets.values()})
def key_of(k):
    k = canon.get(k, k); q = read(k)
    if not k or k in listed_by or q in same_sound: return k
    k = sound.get(q, k) if len(q) >= 3 and (q in sound) else sound.setdefault(q, k) if len(q) >= 5 else k
    return canon.get(k, k)
kor = {}                                # 5% 보고 본문에는 영문, 제출인란에는 한글로 적힌 법인은 한글 이름 하나로
for r in good:
    en, ko = corp_name((r["p"] or {}).get("name")), corp_name(need[r["no"]]["flr_nm"])
    if en and ko and re.search(r"[A-Za-z]{3}", en) and not re.search(r"[가-힣]", en) and len(re.findall(r"[가-힣]", ko)) >= 4 and "개인" not in (r["p"]["type"] or "") and not re.search(r"법무법인|회계법인|법률사무소", ko):
        canon.setdefault(norm(en), canon.get(norm(ko), norm(ko))); kor[canon[norm(en)]] = ko
lar = {key_of(k): v for k, v in lar.items()}; parts = {key_of(k): v for k, v in parts.items()}
exec_birth = {}
for p in people.values():
    for j in p["jobs"]:
        if p["birth"]: exec_birth.setdefault((p["name"], j["co"]), set()).add(p["birth"])
insider = {(nm(r["이름"]), r["회사"]) for r in execs.to_dict("records") if clean(r["최대주주관계"]) not in ("", "-", "없음", "해당없음", "해당사항없음", "타인")} if len(execs) else set()
nodes, edges = {}, {}
def node(raw, company="", relate="", b=""):
    if b or is_person(raw, relate):
        n = nm(corp_name(raw)); have = births5.get((n, company)) or (exec_birth.get((n, company)) if (n, company) in insider or re.search(r"임원|이사", relate) else None) or set()
        b = b or (next(iter(have)) if len(have) == 1 else "")
        i = f"p:{n}:{b}" if b else f"p:{n}@{company}"
        nodes.setdefault(i, dict(id=i, n=n, k="person")); return i
    n = corp_name(raw)
    if (g_ := re.match(r"(.{3,}?)\s*구\s+\S{2,}", n)) and norm(g_[1]) in listed_by: n = g_[1]      # '새 이름구 옛 이름'
    k = key_of(norm(n)); n = listed_name.get(k) or kor.get(k, n)
    if not k: return None
    kind = "listed" if k in listed_by else "fund" if re.search(r"조합|펀드|사모|신탁|제\s*\d+\s*호", n) else "corp"
    nodes.setdefault(k, dict(id=k, n=n, k=kind, code=listed_by.get(k, ""))); return k
SKIP = re.compile(r"^(기타|자기주식|(?:기타|일반|소액)\s*(?:소액)?\s*주주.*|.*(합계|소계|총계)|계|-)$")
TOPREL = re.compile(r"(?:현\)?\s*)?(?:최대주주|최다출자자|본인|최대주주\s*\(?본인\)?|본인\s*\(?최대주주\)?)")
def latest(df):                         # 회사별로 자료가 있는 가장 최근 보고서만
    recs = df.to_dict("records"); top = {}
    for r in recs: top[r["회사"]] = max(top.get(r["회사"], -1), order[r["보고서"]])
    return [r for r in recs if order[r["보고서"]] == top[r["회사"]]]
def edge(s, t, p, k, d, w, r, **x):
    if s and t and s != t and (s, t) not in edges: edges[(s, t)] = dict(s=s, t=t, p=p, k=k, d=d, w=w, r=r, **x)

meta, verdict, gone = {}, [], set()   # gone: 최근 공시에서 지분이 0%가 된 관계
year2 = (today - datetime.timedelta(days=730)).isoformat()
moved = {}
for r in changes.to_dict("records"): moved.setdefault(r["회사"], []).append(r)
snap = {}
for r in latest(holders): snap.setdefault(r["회사"], []).append(r)
market = {cc: {"Y": "코스피", "K": "코스닥", "N": "코넥스"}.get(next((r.get("corp_cls") for r in d["hold"] + d["list"]), ""), "") for cc, d in info.items()}
for cc, (co, code) in targets.items():
    t = norm(co); nodes[t] = dict(id=t, n=co, k="listed", code=code, m=market.get(cc, ""))
for cc, (co, code) in targets.items():
    t = norm(co); hold, group, top, why, base = {}, set(), None, "", ""
    # (1) 가장 최근 정기보고서
    main, pref = [], None
    for r in snap.get(co, []):
        p = num(r["기말지분율"]); base = max(base, basis(r))
        if SKIP.match(clean(r["이름"])) or re.search(r"우선|없는|종류주", r["주식종류"]) or p == 0: continue
        i = node(r["이름"], co, clean(r["관계"])); rel = clean(r["관계"])
        if i in hold: hold[i]["p"] = round((hold[i]["p"] or 0) + (p or 0), 2)
        else: hold[i] = dict(p=p, d=rel, w=r["보고서"], r=r["접수번호"], dt="")
        group.add(i)
        if TOPREL.fullmatch(rel): main.append(i)
    if not main:                        # 최대주주가 우선주만 가진 회사: 비율은 보통주와 견줄 수 없어 비워 두고 '우선주'로 표시
        r = max((r for r in snap.get(co, []) if TOPREL.fullmatch(clean(r["관계"])) and "우선" in r["주식종류"] and (num(r["기말주식수"]) or 0) > 0), key=lambda r: num(r["기말주식수"]), default=None)
        if r:
            pref = node(r["이름"], co, clean(r["관계"]))
            hold.setdefault(pref, dict(p=None, d=f"최대주주, 우선주 {num(r['기말주식수']):,.0f}주", w=r["보고서"], r=r["접수번호"], dt="")); main.append(pref); group.add(pref)
    for h in hold.values(): h["dt"] = base
    pick = lambda ids: max(ids, key=lambda i: hold[i]["p"] or 0, default=None)
    top = pick(main) or pick(hold)
    if top: why = hold[top]["w"]; topdate = base; topno = hold[top]["r"]
    else: topdate, topno = "", ""
    # (2) 그 뒤에 나온 최대주주변경 공시
    chg = {}
    for no in sorted(moves):
        if need[no]["cc"] == cc: chg[moves[no]["date"]] = (no, moves[no])          # 같은 날짜는 마지막 정정본
    chg_after = False
    for dt in sorted(chg):
        no, c = chg[dt]
        if dt <= base or not names(c["b"]): continue
        chg_after = True
        first = names(c["b"])[0]; rel_of = {norm(corp_name(n)): (rel, p) for n, rel, p, _ in c["rows"]}
        w = "최대주주변경 공시 " + ymd(need[no]["rcept_dt"]); new = set()
        for n, rel, p, _ in c["rows"]:
            i = node(n, co, rel)
            if p: hold[i] = dict(p=p, d=rel.replace("변경후 ", ""), w=w, r=no, dt=dt)
            else: hold.pop(i, None); gone.add((i, t))
            if p and ("변경후" in rel.replace(" ", "") or norm(corp_name(n)) == norm(corp_name(first))): new.add(i)
        i = node(first, co)
        if i not in hold: hold[i] = dict(p=c["p"], d="최대주주", w=w, r=no, dt=dt)
        top, group, why, topdate, topno = i, new | {i}, w, dt, no
    # (3) 그 뒤에 나온 5% 보고: 전환사채 등을 뺀, 의결권 있는 주식만의 비율로 고침
    ex, last_of = [], {}
    for r in good:
        if r["cc"] == cc: last_of[r["key"]] = r
    for r in good:
        p = r["p"]
        if r["cc"] != cc or not p or not p["shares"]: continue
        dt = p["base"] or p["duty"] or r["date"]
        ids, own = {}, {}
        for q in p["hold"]:             # 한 사람이 두 줄(조합원으로 한 줄, 본인으로 한 줄)로 나오면 더함
            i = node(q["name"], co, q.get("rel", ""), r["bd"].get(nm(corp_name(q["name"])), "")); v = (num(q.get("votes")) or 0) / p["shares"] * 100
            own.setdefault(i, []).append(round(v, 2)); ids[i] = round(ids.get(i, 0) + v, 2)
        # 조합 주식이 조합원 이름으로 적힌 보고서: 주주는 조합이므로 조합 몫으로 합침
        boss = node(p["name"], co, "", r["bd"].get(nm(corp_name(p["name"])), ""))
        if re.search("조합", p["name"] + p["type"]) and not ids.get(boss):
            part_ = [node(q["name"], co, q.get("rel", ""), r["bd"].get(nm(corp_name(q["name"])), "")) for q in p["people"] if "조합원" in q.get("rel", "")]
            part_ = [i for i in part_ if i != boss and ids.get(i)]
            self_ = {i: next((v for v in reversed(own[i]) if v and i in hold and hold[i]["p"] and abs(v - hold[i]["p"]) < .02), 0) if len(own[i]) > 1 else 0 for i in part_}     # 두 줄 가운데 본인 몫
            if part_: ids[boss] = round(sum(ids[i] - self_[i] for i in self_), 2)
            for i, v in self_.items(): ids.pop(i) if not v else ids.update({i: v})
        r["ids"] = ids; r["votes"] = round(sum(ids.values()), 2); r["cnt"] = sum(num(q.get("votes")) or 0 for q in p["hold"])
        ended = re.search(r"연명\s*보고.{0,6}(?:종료|해소)|대표\s*보고자.{0,4}변경", r["why"])     # 연명보고를 끝내며 다른 사람 몫까지 0으로 적은 것은 판 것이 아님
        for i, v in ids.items():
            if v == 0 and i in hold and ((ended and i != boss) or (i == pref and hold[i]["p"] is None)): continue
            if i in hold:
                h = hold[i]
                if dt > h["dt"] or (dt == h["dt"] and v > 0 and h["p"] == 0 and i == boss):
                    if abs((h["p"] or 0) - v) >= .01:
                        was = next((e[1] for e in ex if e[0] == nodes[i]["n"]), h["p"])     # 정기보고서 때 비율
                        ex = [e for e in ex if e[0] != nodes[i]["n"]] + [[nodes[i]["n"], was, v, r["date"], r["no"]]]
                        h.update(p=v, w="5% 보고 " + r["date"], r=r["no"])
                    h["dt"] = dt
            elif top in ids and v > 0 and dt > base:
                hold[i] = dict(p=v, d="특별관계자", w="5% 보고 " + r["date"], r=r["no"], dt=dt); group.add(i)
    # (3-1) 정기보고서가 주주명부 기준이라 최대주주를 달리 적은 경우: 같은 보고서의 최대주주 변동내역에 마지막으로 적힌 사람이 그 뒤 5% 보고에서 더 많이 가졌으면 그 사람
    last_ = max((r for r in moved.get(co, []) if day(r["변동일"])), key=lambda r: (order[r["보고서"]], day(r["변동일"])), default=None)
    if top and last_ and not chg_after and hold[top]["p"]:
        i = node(last_["이름"], co)
        r = max((r for r in last_of.values() if r.get("ids", {}).get(i) and r["no"] > topno), key=lambda r: r["no"], default=None)
        if r and i != top and top not in r["ids"] and r["ids"][i] > hold[top]["p"]:
            hold[top]["d"] = "정기보고서에 적힌 최대주주"; dt = r["p"]["base"] or r["p"]["duty"] or r["date"]
            for j, v in r["ids"].items():
                if v > 0: hold[j] = dict(p=v, d="최대주주" if j == i else "특별관계자", w="5% 보고 " + r["date"], r=r["no"], dt=dt)
            top, group, why, topdate, topno = i, {j for j, v in r["ids"].items() if v > 0}, "5% 보고 " + r["date"], dt, r["no"]
    note = ""
    if top and hold[top]["p"] == 0:     # 판정된 최대주주가 주식을 모두 내놓은 경우
        note = f"{nodes[top]['n']}의 지분이 0%가 됐지만 새 최대주주 공시를 찾지 못함"; group.discard(top)
        top = pick([i for i in hold if hold[i]["p"]]); 
        if top: why, topdate, topno, group = hold[top]["w"] + " (추정)", hold[top]["dt"], hold[top]["r"], group | {top}
    # (4) 최대주주가 들어 있는 가장 최근 5% 보고의 특별관계자. 정기보고서의 특수관계인보다 범위가 넓어, 빠진 사람을 같은 편으로 더함
    side = {}
    rs = [r for r in last_of.values() if r.get("ids", {}).get(top) and r["date"] >= year2 and not (why.startswith("최대주주변경") and r["date"] < topdate)] if top else []
    if rs:
        r = max(rs, key=lambda r: (r["date"], r["no"])); dt = r["p"]["base"] or r["p"]["duty"] or r["date"]
        for i, v in r["ids"].items():
            later = any(i in q.get("ids", {}) and top not in q["ids"] and (q["date"], q["no"]) > (r["date"], r["no"]) for q in good if q["cc"] == cc)
            if v > 0 and i not in hold and not later:
                hold[i] = dict(p=v, d="최대주주의 특별관계자", w="5% 보고 " + r["date"], r=r["no"], dt=dt); group.add(i)
        if r["rate"] is not None and r["rate"] - r["votes"] >= .01: side = dict(all=r["rate"], ad=r["date"], an=r["no"])
    # (5) 앞뒤가 안 맞는 옛 숫자 빼기. 최대주주는 가장 많이 가진 사람이므로, 그 기준일보다 앞선 숫자가 최대주주 측보다 크면 그 뒤에 줄어든 것
    only = bool(top) and top == pref and hold[top]["p"] is None      # 최대주주가 우선주만 가짐
    old_, sure = [], bool(top) and "추정" not in why and not only
    part = lambda: round(sum(hold[i]["p"] or 0 for i in group if i in hold), 2)
    def stale(i, v, w, no, dt): old_.append([nodes[i]["n"], v, dt, no]); gone.add((i, t))
    if sure:
        for i in [i for i in hold if i != top and hold[i]["dt"] < topdate]:
            h = hold[i]
            if (h["p"] or 0) > (hold[top]["p"] or 0 if i in group else part()): stale(i, h["p"], h["w"], h["r"], h["dt"]); hold.pop(i); group.discard(i)
    for i, h in hold.items():
        if h["p"] == 0: gone.add((i, t))
        else: edge(i, t, h["p"], "h", h["d"], h["w"], h["r"], dt=h["dt"], **({"g": 1} if i == top else {"m": 1} if i in group and top in group else {}), **({"pref": 1} if i == pref and h["p"] is None else {}))
    total = round(sum(hold[i]["p"] or 0 for i in group if i in hold), 2) if group else None
    chk = [["새 최대주주", hold[top]["p"] if top else None, note]] if note else []; cvt = []      # cvt: 전환사채 등을 모두 주식으로 바꾸면 최대주주 측보다 많아지는 곳
    now = max((r for r in good if r["cc"] == cc and r["p"] and r["p"]["shares"]), key=lambda r: (r["date"], r["no"]), default=None)     # 가장 최근에 적힌 발행주식 수
    for r in last_of.values():
        if r["rate"] is None or r["date"] < year2: continue
        i = node((r["p"] or r)["name"], co, "", (r["p"] and r["bd"].get(nm(corp_name(r["p"]["name"])))) or "")
        ids = r.get("ids", {}); ours = [j for j in ids if ids[j] > 0 and j in group and j in hold]
        if ours and i not in group:     # 최대주주 측이 다른 이름으로 낸 보고서: 같은 주식을 두 번 세지 않음
            e = edges.get((top, t))
            if e and "f5" not in e and abs(r["rate"] - (e["p"] or 0)) >= .01: e["f5"] = [r["rate"], "보고일 " + r["date"], r["no"]]
            continue
        rdt = (r["p"] and (r["p"]["base"] or r["p"]["duty"])) or r["date"]; most = max(ids.values(), default=0) if len([1 for v in ids.values() if v > 0]) > 1 else r.get("votes", r["rate"])
        if sure and (i, t) not in edges and rdt <= topdate and most > (total or 0):
            if r["rate"] >= 5: stale(i, r.get("votes") or r["rate"], "", r["no"], r["date"])
            continue
        if (r["p"] or {}).get("deal") and (i, t) not in edges:      # 끝났거나 깨진 옛 매매계약은 그리지 않음
            if r["date"] < (today - datetime.timedelta(days=365)).isoformat() or any(q["cc"] == cc and (q["date"], q["no"]) > (r["date"], r["no"]) and re.search(r"(?:매매|양수도|계약)[^,·]{0,12}(?:해제|해지|취소)", q["why"]) and not re.search("담보|질권|대출|대차", q["why"]) and set(q.get("ids", {})) & group for q in good): continue
        if (i, t) in edges:
            if abs(r["rate"] - (edges[(i, t)]["p"] or 0)) >= .01 and edges[(i, t)]["k"] == "h": edges[(i, t)]["f5"] = [r["rate"], "보고일 " + r["date"], r["no"]]
        elif r["rate"] >= 5:            # 그림에는 의결권 있는 주식만의 비율. 신고 뒤 신주가 나와 주식 수가 늘었으면 지금 주식 수로 다시 계산
            x, v = {}, r["rate"]
            if "votes" in r:
                deal = r["p"].get("deal") and top and any(abs(r["rate"] - (z or 0)) <= .1 for z in (hold[top]["p"], total))
                if deal: x["pot"] = x["deal"] = 1; v = r["rate"]          # 최대주주 지분을 사기로 계약만 한 곳
                elif not r["votes"]: x["pot"] = 1                     # 전환사채 등만 가진 곳
                else:
                    v = r["votes"]; was, new = r["p"]["shares"], now["p"]["shares"]
                    if r["rate"] - v >= .01: x["all"] = r["rate"]
                    raised = any(c.get("grow") and r["date"] <= d_ and abs(was / c["grow"][0] - 1) < .01 and abs(new / c["grow"][1] - 1) < .01 for d_, (_, c) in chg.items())
                    if was * 1.0005 < new and (new <= was * 1.3 or raised): x["rc"] = v; v = round(r["cnt"] / new * 100, 2)      # 크게 늘면 무상증자·분할일 수 있어 그대로 둠
                    if x.get("rc") == v: x.pop("rc")
            edge(i, t, v, "5", "5% 보고(특별관계자 합산)", "보고일 " + r["date"], r["no"], dt=r["date"], **x)
            if x.get("deal"): cvt.append([nodes[i]["n"], r["rate"], r["date"], "deal"])
        if top and not only and i != top and top not in r.get("ids", {}) and i not in group and r["rate"] > (total or 0):
            e_ = edges.get((i, t)) or {}
            if e_.get("deal"): pass
            elif "votes" not in r or r["votes"] > (total or 0):
                if not (sure and rdt < topdate): chk.append([nodes[i]["n"], r["rate"], r["date"] + (f", 의결권 있는 주식만 {r['votes']:g}%" if "votes" in r else "")])
            elif r["rate"] >= 5 and (not r["votes"] or not (sure and rdt < topdate)): cvt.append([nodes[i]["n"], r["rate"], r["date"], r["votes"]])
    # 주주 지분을 모두 더해 100%가 넘으면 누군가는 이미 판 것: 같은 주식으로 보이는 앞선 신고, 그다음 가장 오래된 신고부터 뺌
    es = [e for (a, b), e in edges.items() if b == t and e["k"] in "5h" and not e.get("g") and not e.get("m") and not e.get("pot")]
    while es and (total or 0) + sum(e["p"] or 0 for e in es) > 100.5:
        twin = [e for e in es if (e["p"] or 0) >= 5 and any(o is not e and abs((o["p"] or 0) - e["p"]) <= .02 and (o["dt"], o["r"]) > (e["dt"], e["r"]) for o in es)]
        e = min(twin or es, key=lambda e: (e["dt"], -(e["p"] or 0))); es.remove(e); del edges[(e["s"], t)]; stale(e["s"], e["p"], e["w"], e["r"], e["dt"])
    for e in es:                        # 그래도 최대주주 측보다 큰 주주가 남으면 확인할 곳에 올림
        if top and not only and (e["p"] or 0) > (total or 0) and not any(c[0] == nodes[e["s"]]["n"] for c in chk): chk.append([nodes[e["s"]]["n"], e["p"], e["dt"]])
    old_ = sorted({(o[0], o[1]): o for o in old_}.values(), key=lambda o: o[2], reverse=True)
    ex = [e for e in ex if abs((e[1] or 0) - e[2]) >= .01]
    meta[t] = {k: v for k, v in dict(co=co, shared=[], sum=total, side=side, chk=sorted(chk, key=lambda c: -(c[1] or 0)), cvt=sorted(cvt, key=lambda c: -(c[1] or 0)), ex=ex, old=old_).items() if v or k in ("co", "shared", "sum")}
    if top and hold[top]["w"] not in why: why += f" (지분율은 {hold[top]['w']})"; topdate = max(topdate, hold[top]["dt"]); topno = hold[top]["r"]
    verdict.append({"회사": co, "종목코드": code, "최대주주": nodes[top]["n"] if top else "확인 필요", "지분율": hold[top]["p"] if top else "", "특수관계인 포함": total, "기준일": topdate, "판정 근거": why, "확인할 점": "; ".join(f"{c[0]} {c[1]}% ({c[2]})" for c in chk), "접수번호": topno})
for r in latest(invs):
    p, q = num(r["기말지분율"]), num(r["기말수량"])
    if SKIP.match(clean(r["이름"])) or p == 0 or (p is None and not q): continue
    s, k = node(r["회사"]), node(r["이름"])
    if (s, k) in gone: continue
    if k in meta and (s, k) not in edges: edge(s, k, p, "i", clean(r["목적"]), r["보고서"], r["접수번호"], dt=basis(r))
    elif k not in meta: edge(s, k, p, "i", clean(r["목적"]), r["보고서"], r["접수번호"], dt=basis(r))

# 손으로 넣은 관계 (출처 링크 포함)는 그대로 유지
for n in MANUAL["nodes"]:
    if n["id"] not in nodes: nodes[n["id"]] = n
    elif n["id"] not in meta: nodes[n["id"]].update({k: n[k] for k in ("k", "code", "m") if n.get(k)})
def swap(a, b):                         # a를 b로 바꿔 이름표를 하나로 합침
    if a == b: return
    for (s, t) in list(edges):
        if a in (s, t):
            e = edges.pop((s, t)); e["s"], e["t"] = (b if s == a else s), (b if t == a else t)
            if e["s"] != e["t"] and (e["s"], e["t"]) not in edges: edges[(e["s"], e["t"])] = e
    nodes.pop(a, None)
hand = copy.deepcopy(MANUAL["edges"])
def upward():                           # 5% 보고서에 적힌 법인·조합의 최대주주와 조합원을 위로 이어 붙임
    seen = set()
    while True:
        ids = [i for i in nodes if i not in seen and i not in meta]
        if not ids: return
        for i in ids:
            seen.add(i); L = lar.get(i)
            if L:
                for n in L["top"]:
                    s = node(n, L["of"], b=L["bd"].get(nm(corp_name(n)), ""))
                    if (s, i) not in edges: edge(s, i, L["p"] if len(L["top"]) == 1 else None, "h", "최대주주", L.get("src", "5% 보고서") + " " + L["date"] + " 기재", L["no"], dt=L["date"])
                    if len(L["top"]) == 1: edges.get((s, i), {})["lar"] = L["date"]
            for n, p in parts.get(i, {}).get("rows", []):
                P_ = parts[i]; edge(node(n, nodes[i]["n"], b=P_["bd"].get(nm(corp_name(n)), "")), i, p, "h", "조합원", "5% 보고서 " + P_["date"] + " 기재", P_["no"], dt=P_["date"])
upward()
hand.sort(key=lambda e: e["t"] not in meta)
for e in hand:                          # 같은 주주가 다른 표기로 두 번 나오지 않게
    a = nodes[e["s"]]["n"]
    for (s, t), o in list(edges.items()):
        if t == e["t"] and s != e["s"] and s in nodes and s not in meta:
            b = nodes[s]["n"]; near = norm(a) == norm(b) or (len(os.path.commonprefix([norm(a), norm(b)])) >= 5 and abs((o["p"] or 0) - (e["p"] or 0)) < .06) \
                or (e["p"] and o["p"] and abs(o["p"] - e["p"]) < .006 and "corp" == nodes[s]["k"] == nodes[e["s"]]["k"] and bool(re.search(r"[가-힣]", a)) != bool(re.search(r"[가-힣]", b)))     # 한글 이름과 영문 이름, 비율까지 같은 경우
            if near and e["s"].startswith("p:") and not e["s"].endswith("@보완"):
                if "@" in s: swap(s, e["s"])   # 출생연월이 확인된 쪽으로
            elif near and e["s"].startswith("p:"):
                old = e["s"]; [h.update({k: s}) for h in hand for k in ("s", "t") if h[k] == old]; nodes.pop(old, None)
            elif near: swap(s, e["s"])
upward()
for e in hand:
    e.pop("c", None); e["dt"] = day(e["w"]) or (ymd(e["r"]) if e["r"] else "") or "2026-12-22"
    o = edges.get((e["s"], e["t"]))
    if e.get("x"):                      # 기사·웹 출처: 공시 원문이 있으면 공시로 바꿈
        proof = [(o.get("dt", ""), o["p"], o["w"], o["r"], o["k"])] if o and o.get("r") and o["p"] is not None else []
        a = norm(corp_name(nodes[e["s"]]["n"])); cc_t = next((cc for cc, v in targets.items() if norm(v[0]) == e["t"]), None)
        for q in info.get(cc_t, {}).get("ele", []):
            v = num(q.get("sp_stock_lmp_rate"))
            if v and norm(corp_name(q.get("repror"))) == a:
                proof.append((day(q.get("rcept_dt")), v, "소유상황보고 " + day(q.get("rcept_dt")), q["rcept_no"], "h"))
        for q in good:                  # 다른 사람이 낸 5% 보고서의 보유내역에 적힌 경우
            if q["cc"] == cc_t and q.get("ids", {}).get(e["s"]): proof.append((q["date"], q["ids"][e["s"]], "5% 보고 " + q["date"], q["no"], "h"))
        if proof:
            dt, v, w, no, k = max(proof, key=lambda q: (q[0], abs(q[1] - (e["p"] or 0)) < .01, q[3]))
            if abs(v - (e["p"] or 0)) >= .06: e["ref"] = [e["p"], e["w"], e["x"]]     # 수치가 다르면 보도는 참고로만
            e.update(p=v, w=w, r=no, dt=dt, k=k if o else e["k"])
            for z_ in ("x", "est"): e.pop(z_, None)
        elif "kind.krx.co.kr" not in e["x"]: e["web"] = 1
        if o and o.get("f5"): e["f5"] = o["f5"]
        if o and o.get("lar"): e["lar"] = o["lar"]
        edges[(e["s"], e["t"])] = e; continue
    if o and o.get("dt", "") > e["dt"]: # 더 새로운 공시가 있으면 숫자만 고치고 출처 링크는 남김
        e = {**e, **{k: o[k] for k in ("p", "w", "r", "dt", "k", "f5") if k in o}}; e.pop("est", None)
        if not o.get("g") and e["t"] in meta: e.pop("g", None)
    if o and o.get("lar"): e["lar"] = o["lar"]
    edges[(e["s"], e["t"])] = e
# 최대주주 표시(파란색): 더 최근 근거가 우선
into = {}
for e in edges.values(): into.setdefault(e["t"], []).append(e)
for t, es in into.items():
    mark = [e for e in es if e.get("g") or e.get("lar")]
    best = max(mark, key=lambda e: (max(e.get("dt", "") if e.get("g") else "", e.get("lar", "")), 1 if e.get("add") else 0, e["p"] or 0), default=None)
    if best is None and t not in meta: best = next((e for e in es if (e["p"] or 0) > 50), None)
    for e in es:
        e.pop("g", None); e.pop("lar", None)
        if e is best: e["g"] = 1
    if t in meta and best and best.get("add"):
        v = next(v for v in verdict if v["회사"] == meta[t]["co"])
        if v["최대주주"] != nodes[best["s"]]["n"] or best["dt"] >= v["기준일"]:
            v.update({"최대주주": nodes[best["s"]]["n"], "지분율": best["p"], "기준일": best["dt"], "판정 근거": best["w"] + (" (공시 미확인, 보도)" if best.get("x") else ""), "접수번호": best["r"]})
        if meta[t].get("sum") is None or meta[t]["sum"] < (best["p"] or 0): meta[t]["sum"] = best["p"]
        v["특수관계인 포함"] = meta[t]["sum"]
        if meta[t].get("chk"):
            meta[t]["chk"] = [c for c in meta[t]["chk"] if (c[1] or 0) > (meta[t]["sum"] or 0) and c[0] not in ("새 최대주주", nodes[best["s"]]["n"])]
for n in nodes.values():                # 구조도에도 동일인 확인 표시
    if n["k"] == "person" and not re.search(r":\d{4}(\.\d+)?$", n["id"]):
        at = norm(n["id"].split("@")[-1])   # 같은 곳에서 나온 기록은 빼고 셈
        c = sum(1 for p in same.get(n["n"], []) if p["birth"] or not any(at in norm(j["co"] + j.get("role", "")) for j in p["roles"] + p["jobs"]))
        if c: n["q"] = f"이름이 같은 기록이 {c}건 더 있지만 출생연월이 확인되지 않아 합치지 않았습니다."

# 순환·상호출자: 내보낸 지분이 돌고 돌아 자기에게 오는 고리
out = {}
for s, t in edges: out.setdefault(s, []).append(t)
def reach(a):
    seen, st = set(), [a]
    while st:
        for t in out.get(st.pop(), []):
            if t not in seen: seen.add(t); st.append(t)
    return seen
R = {n: reach(n) for n in out}
for (s, t), e in edges.items():
    if s in R.get(t, ()): e["c"] = 1
    e.pop("dt", None)
ids = {m["co"]: k for k, m in meta.items()}; share = {}
for p in people.values():
    cos = [j["co"] for j in p["jobs"]] if p["birth"] else []
    for a in cos:
        for b in cos:
            if a != b: share.setdefault((a, b), []).append(p["name"])
for cc, (co, _) in targets.items():     # 설명란에 한 줄로 보여줄 납입일 연기와 3년 연속 적자
    t = norm(co)
    if t not in meta or cc in helper: continue
    if delays.get(t): meta[t]["late"] = delays[t][:4]
    f_ = profit.get(cc) or {}; f_ = f_.get("CFS") or f_.get("OFS") and dict(f_["OFS"], own=1) or {}
    bad_ = {k: f_[k] for k in ("op", "net") if len(f_.get(k) or []) == 3 and all(v is not None and v < 0 for v in f_[k])}
    if bad_: meta[t]["loss"] = dict(y=last, **({"own": 1} if f_.get("own") else {}), **{k: [won(-v) for v in w] if f_["cur"] == "KRW" else 1 for k, w in bad_.items()}, n={k: max(3, streak(cc, "OFS" if f_.get("own") else "CFS", k)) for k in bad_})
for (a, b), who in share.items(): meta[ids[a]]["shared"].append(dict(id=ids[b], n=b, who=sorted(set(who))))

# ---- 오늘 변동 ----
month = (today - datetime.timedelta(days=31)).isoformat(); day60 = (today - datetime.timedelta(days=60)).isoformat()
feed = [dict(i=norm(r["co"]), c=r["co"], w=r["name"], d=r["date"], b=r["before"], v=r["rate"], y=r["why"], r=r["no"], **({"nw": 1} if r["before"] is None and "신규" in ((r["p"] or {}).get("kind") or r["why"]) else {}),
    **({"fix": 1, "fx": f"{int(r['filed'][5:7])}월 {int(r['filed'][8:])}일 정정 제출"} if r["fix"] else {})) for r in reversed(good) if r["date"] >= month and r["rate"] is not None]
big = {}
for no in sorted(moves):
    c = moves[no]; co = targets[need[no]["cc"]][0]
    if c["date"] >= day60: big[(co, c["date"])] = dict(i=norm(co), d=c["date"], a=corp_name((names(c["a"]) or [c["a"]])[0]), b=corp_name((names(c["b"]) or [c["b"]])[0]), p=c["p"], y=clean(c["why"]), r=no)
have = {k[0] for k in big}
big = list(big.values()) + [b for b in MANUAL["big"] if b["d"] >= day60 and b["i"] in meta and nodes[b["i"]]["n"] not in have]

for cc in helper:                       # 출처 확인용 회사는 '오늘 변동' 탭에서 뺌
    if norm(targets[cc][0]) in meta: meta[norm(targets[cc][0])]["hp"] = 1
hp = {norm(targets[cc][0]) for cc in helper}
feed = [f for f in feed if f["i"] not in hp]; big = [b for b in big if b["i"] not in hp]
web = [e for e in edges.values() if e.get("web")]
data = dict(cb=cbs, op=opens, dl=soon, nodes=list(nodes.values()), edges=list(edges.values()), meta=meta, date=str(today), companies=len(targets) - len(helper), people=sorted(people.values(), key=lambda p: (p["name"], p["birth"] or "9")), holders=H,
    T=dict(l=feed, big=sorted(big, key=lambda b: b["d"], reverse=True)), ver=f"손으로 넣은 관계 {len(hand)}건 (공시 {len(hand) - len(web)}, 보도 {len(web)})" + (" · 시험 실행" if 시험실행 else ""))
# 상장사 이름으로 시작하는(또는 반대인) 비상장 법인이 있으면 그 상장사의 정식 명칭을 DART에 물어 적어 둠. 다음 실행부터 합쳐짐
def formal():
    corp_ = [k for k, n in nodes.items() if n["k"] == "corp"]; ask = set()
    byk = {}
    for a, c, cc in listed: byk.setdefault(norm(a)[:2], []).append((norm(a), c, cc))
    for k in corp_:
        for a, c, cc in byk.get(k[:2], []):
            if c not in formal_ and len(a) >= 2 and (k.startswith(a) or a.startswith(k)): ask.add((c, cc))
    ask |= {(v[1], cc) for cc, v in targets.items() if v[1] not in formal_}; new = 0
    try:
        for c, cc in sorted(ask)[:900]:
            if used["n"] >= max(DAY_CAP, 15000): break
            x = call("company.json", corp_code=cc); formal_[c] = dict(n=[v for v in (x.get("corp_name"), x.get("corp_name_eng"), x.get("stock_name")) if v]); new += 1
    except (RuntimeError, Stop): pass
    if new: save(f"{SAVE}/받은자료/정식명칭.json.gz", formal_)
    hit = [k for k in corp_ if any(norm(corp_name(n_)) == k for f_ in formal_.values() for n_ in f_["n"])]
    say(f"정식 명칭: 물어볼 상장사 {len(ask)}곳, 새로 받은 것 {new}곳, 다음에 합쳐질 법인 {len(hit)}곳")
formal()
for n in nodes.values():                # 수집하지 않은 상장사도 코스피·코스닥을 적음
    if n["k"] == "listed" and not n.get("m"): n["m"] = (caps.get("m") or {}).get(n.get("code"), "")
gone_ = [n for i, n in nodes.items() if n["k"] == "listed" and not n["m"] and i not in meta] if caps.get("m") else []
for n in gone_: n["k"], n["code"] = "corp", ""      # 종목코드는 남아 있지만 지금 거래소 명단에 없는 회사(상장폐지, 합병 등)는 상장사로 적지 않음
say("상장폐지 등으로 상장사 표시를 뺀 곳", len(gone_))
say("시장 이름을 못 찾은 상장사", sum(n["k"] == "listed" and not n.get("m") for n in nodes.values()), "곳 / 상장사", sum(n["k"] == "listed" for n in nodes.values()), "곳")
if caps.get("v"):
    data["cap"] = dict(d=caps["d"], v={n["id"]: round(caps["v"][n["code"]] / 1e8) for n in nodes.values() if n["id"] in meta and n.get("code") not in {targets[c][1] for c in helper} and caps["v"].get(n.get("code"))})
    data["cap"]["r"] = {n["id"]: caps["r"][n["code"]] for n in nodes.values() if n["id"] in data["cap"]["v"] and abs((caps.get("r") or {}).get(n.get("code"), [0])[0]) >= 5}      # 전 거래일에 5% 넘게 움직인 곳: [등락률, 종가]
    say("5% 넘게 움직인 곳", len(data["cap"]["r"]), "10% 넘게", sum(abs(v[0]) >= 10 for v in data["cap"]["r"].values()))
    since_ = str(today - datetime.timedelta(days=365)); amt_ = {k: sum(i["amt"] or 0 for q in issue if norm(q["co"]) == k and q["date"] >= since_ for i in q["d"]["inv"]) / 1e8 for k in data["cap"]["v"]}
    say(f"시총: {caps['d']} 종가, {len(data['cap']['v'])}곳 (못 찾은 곳 {len(targets) - len(helper) - len(data['cap']['v'])}), 1년 메자닌/증자가 시총의 30% 넘는 곳 {sum(amt_[k] > .3 * v for k, v in data['cap']['v'].items())}, 100% 넘는 곳 {sum(amt_[k] > v for k, v in data['cap']['v'].items())}")
if MANUAL["start"] in meta: data["start"] = MANUAL["start"]
PAGE = r"""<!doctype html><html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>거버맵스</title><script>(()=>{let v;try{v=localStorage.getItem('jt')}catch{}document.documentElement.dataset.t=v||(matchMedia('(prefers-color-scheme:dark)').matches?'d':'l')})()</script><link rel="icon" href="/favicon.ico" sizes="16x16 32x32 48x48"><link rel="apple-touch-icon" sizes="180x180" href="/apple-touch-icon.png"><meta name="apple-mobile-web-app-title" content="거버맵스"><meta name="application-name" content="거버맵스"><link rel="manifest" href="/site.webmanifest"><link rel="icon" type="image/svg+xml" href="data:image/svg+xml;base64,PHN2ZyB4bWxucz0iaHR0cDovL3d3dy53My5vcmcvMjAwMC9zdmciIHZpZXdCb3g9IjAgMCAxMDAwIDEwMDAiPjxyZWN0IHdpZHRoPSIxMDAwIiBoZWlnaHQ9IjEwMDAiIHJ4PSIyMTAiIGZpbGw9IiMxNzM4NmMiLz48ZyB0cmFuc2Zvcm09InRyYW5zbGF0ZSgyNCAxNDE4KSBzY2FsZSgxLjc1IC0xLjc1KSI+PHBhdGggZD0iTTYyIDc0MEwyMDIgNjkyTDM0MiA3NDBMNDgyIDY5MlYzMjhMMzQyIDM3NkwyMDIgMzI4TDYyIDM3NloiIGZpbGw9IiNmZmYiIHN0cm9rZT0iI2ZmZiIgc3Ryb2tlLXdpZHRoPSI0MCIgc3Ryb2tlLWxpbmVqb2luPSJyb3VuZCIvPjxwYXRoIGQ9Ik0yMDIgNjkyVjMyOE0zNDIgNzQwVjM3NiIgc3Ryb2tlPSIjMTczODZjIiBzdHJva2Utd2lkdGg9IjIyIi8+PHBhdGggZD0iTTI3MiAzOTJDMjM4IDQ1NCAxNzYgNTEyIDE3NiA1ODRBOTYgOTYgMCAwIDAgMzY4IDU4NEMzNjggNTEyIDMwNiA0NTQgMjcyIDM5MloiIGZpbGw9IiMyZjZmZWQiIHN0cm9rZT0iI2ZmZiIgc3Ryb2tlLXdpZHRoPSIzMCIgcGFpbnQtb3JkZXI9InN0cm9rZSIgc3Ryb2tlLWxpbmVqb2luPSJyb3VuZCIvPjxjaXJjbGUgY3g9IjI3MiIgY3k9IjU4NCIgcj0iMzQiIGZpbGw9IiNmZmYiLz48L2c+PC9zdmc+">
<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/@fontsource/noto-sans-kr@5/400.css"><link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/@fontsource/noto-sans-kr@5/700.css"><style>
:root{--bg:#fff;--sub:#f2f4f6;--ink:#191f28;--mut:#5f6976;--line:#e5e8eb;--rule:#cfd4da;--up:#e42939;--dn:#2272eb;--un:#a85a00;--dl:#8c1622;--ac:#17386c;--hl:#e3e9f3;--bk:#333538;--hl2:#e9edf2;--th:#fbfcfd;--zb:#f2f4f6;--tx:#333d4b;color-scheme:light}
:root[data-t=d]{--bg:#15171c;--sub:#2c2f37;--ink:#fff;--mut:#b9c0ca;--line:#3c404a;--rule:#646a76;--up:#ff7d86;--dn:#7fb3ff;--un:#ffc06b;--dl:#ff9d98;--ac:#b5cdf8;--hl:#2b4272;--bk:#f0f2f4;--hl2:#3a3e48;--th:#20232a;--zb:#23262d;--tx:#eceff2;color-scheme:dark}
*{box-sizing:border-box}html,body{height:100%}
body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.55 'Noto Sans KR','Malgun Gothic','Apple SD Gothic Neo',sans-serif;word-break:keep-all;overflow-wrap:anywhere;display:flex;flex-direction:column}
button,input,select{font:inherit;color:inherit;border-radius:0}button{cursor:pointer}
:focus-visible{outline:2px solid var(--dn);outline-offset:2px}
h1,h2,.big b{font-family:'Noto Sans KR','Malgun Gothic','Apple SD Gothic Neo',sans-serif;font-weight:700;letter-spacing:-.035em}
header{padding:14px 24px 0;border-bottom:1px solid var(--rule)}
.mast{display:flex;flex-wrap:wrap;justify-content:space-between;align-items:baseline;gap:2px 20px;padding-bottom:10px;border-bottom:3px solid var(--rule)}
h1{font-size:27px;line-height:1.2;letter-spacing:-.02em;margin:0}
.nav{display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:0 24px}
.tabs{display:flex;gap:8px}.tabs button,.seg button{border:0;background:none;padding:10px 0 7px;border-bottom:3px solid transparent;color:var(--mut)}
.tabs [aria-pressed=true],.seg [aria-pressed=true]{color:var(--ink);font-weight:700;border-color:var(--rule)}.tabs button:hover,.seg button:hover{color:var(--ink)}
.s{position:relative;flex:0 1 300px}.s input{width:100%;padding:5px 9px;border:1px solid var(--mut);background:var(--bg)}
#sug,#sug2{position:absolute;z-index:9;left:0;right:0;top:calc(100% - 1px);background:var(--bg);border:1px solid var(--rule);max-height:340px;overflow:auto}
#sug:empty,#sug2:empty{display:none}#sug button,#sug2 button{display:flex;justify-content:space-between;gap:12px;width:100%;border:0;border-bottom:1px solid var(--line);background:none;text-align:left;padding:8px 9px}#sug button:hover,#sug button:focus,#sug2 button:hover,#sug2 button:focus{background:var(--sub)}
.m{color:var(--mut);font-size:12.5px}
.demo{background:var(--sub);padding:8px 24px}
#map{flex:1;min-height:0;display:grid;grid-template-columns:1fr 350px}
button .ic{width:15px;height:15px;margin-left:5px;vertical-align:-2px}#stage{position:relative;min-width:0;overflow:hidden}
#stage>svg{position:absolute;inset:0;width:100%;height:100%;touch-action:none;cursor:grab;user-select:none}#stage svg.drag{cursor:grabbing}
.bar{position:absolute;left:24px;top:14px;display:flex;flex-wrap:wrap;gap:6px;max-width:calc(100% - 40px)}
.bar select,.bar button,.zoom button,.ob select{background:var(--bg);border:1px solid var(--mut);padding:4px 9px;font-size:13px;min-height:32px}.bar button:disabled{color:var(--mut);border-color:var(--line);cursor:default}
.zoom{position:absolute;right:16px;bottom:16px;display:flex}.zoom button{min-width:34px;margin-left:-1px}
.leg{position:absolute;left:24px;bottom:16px;display:flex;flex-wrap:wrap;gap:3px 16px;font-size:12.5px;max-width:calc(100% - 190px)}
.leg i{display:inline-block;width:16px;height:11px;margin-right:6px;vertical-align:-1px;border:1px solid}
.leg i.ln{height:0;width:20px;border:0;border-top:2px dashed;vertical-align:4px}
aside{border-left:1px solid var(--rule);overflow:auto;padding:18px 20px 40px}
aside h2{font-size:25px;line-height:1.25;letter-spacing:-.02em;margin:0 0 2px}aside h3{font-size:14px;margin:26px 0 0;padding-bottom:5px;border-bottom:1px solid var(--rule)}
.big{margin:16px 0 0}.big b{font-size:21px;margin-right:4px}
.r{display:grid;grid-template-columns:1fr auto;gap:0 10px;padding:7px 0;border-bottom:1px solid var(--line)}
.r button{border:0;background:none;padding:0;text-align:left;font-weight:700}.r button:hover,.row button:hover{text-decoration:underline;text-underline-offset:3px}
.r span{font-variant-numeric:tabular-nums}.r .m{grid-column:1/-1}
.warn{color:var(--up);font-weight:700;margin:14px 0 0}
.note{border-left:3px solid var(--rule);padding:0 0 0 11px;margin:16px 0 0;font-size:13px}
.tg{font-size:12px;font-weight:700;margin-left:7px}
a{color:inherit;text-decoration:underline;text-decoration-color:var(--mut);text-underline-offset:3px}a:hover{color:var(--dn)}
#day,#ppl,#ov,#fnd{flex:1;overflow:auto;padding:0 24px 48px}#day>div,#ov>div,#fnd>div{max-width:1400px}#ppl>div{max-width:760px}
#day h2{font-size:20px;letter-spacing:-.02em;margin:28px 0 8px}
.wt+.wt{margin-top:8px}.un{color:var(--un);font-size:12.5px;font-weight:700;margin-left:6px;font-family:'Noto Sans KR','Malgun Gothic',sans-serif}.p h2 .by{font-size:15px;font-weight:400;font-family:'Noto Sans KR','Malgun Gothic',sans-serif}.uw{margin-top:12px;border-left:3px solid var(--un);padding-left:12px}.uw>summary{color:var(--un);font-weight:700}
.p{border-top:1px solid var(--rule);padding:14px 0 22px}.p h2{font-size:20px;margin:0}.p h2 .tg{color:var(--up);font-family:'Noto Sans KR','Malgun Gothic',sans-serif}
.c{margin-top:12px}.c b{display:block}.lnk{border:0;background:none;padding:8px 0;text-decoration:underline;text-decoration-color:var(--mut);text-underline-offset:3px}
.row{display:grid;gap:0 16px;align-items:baseline;width:100%;border:0;border-bottom:1px solid var(--line);background:none;padding:7px 0;text-align:left}button.row:hover,div.row:not(.th):hover{background:var(--sub)}
.row.th{border-top:1px solid var(--rule);border-bottom:1px solid var(--rule);padding:4px 0;color:var(--mut);font-size:12.5px}
#hom{flex:1;display:flex;flex-direction:column;justify-content:center;overflow:auto;padding:0 24px}#hb{width:100%;margin:auto;padding:20px 0 15vh}h1 button{border:0;background:none;padding:0;font:inherit;letter-spacing:inherit;cursor:pointer;color:inherit}h1 button:hover{color:var(--ac)}.mg{display:none}#hs .s{flex:none;max-width:800px;margin:0 auto}#hs .mg{display:block;position:absolute;left:26px;top:50%;width:21px;height:21px;margin-top:-10px;color:var(--mut)}#hs .s input{border:1px solid var(--line);border-radius:32px;padding:18px 28px 18px 62px;font-size:17.5px;box-shadow:0 2px 8px rgba(0,0,0,.08)}#hs .s input:hover,#hs .s input:focus{outline:0;box-shadow:0 3px 14px rgba(0,0,0,.14)}#hs .s input:focus-visible{border-color:var(--ac)}#hs #sug{top:calc(100% + 8px);border:1px solid var(--line);border-radius:20px;box-shadow:0 6px 22px rgba(0,0,0,.14);padding:6px 0}#hs #sug button{padding:10px 24px;border-bottom:0}
#tl{display:grid;grid-template-columns:repeat(3,1fr);gap:14px;max-width:744px;margin:26px auto 0}#tl button{display:grid;grid-template-columns:1fr auto;align-items:center;gap:1px 10px;border:0;border-radius:20px;background:var(--hl2);padding:14px 18px 15px;text-align:left}#tl .a{font-weight:700;font-size:14.5px;white-space:nowrap}#tl b{grid-column:2;grid-row:1/3;font-size:23px;line-height:1;letter-spacing:-.02em;color:var(--ink);font-variant-numeric:tabular-nums}#tl small{font-weight:400;font-size:13px;margin-left:2px;letter-spacing:0}#tl .u{font-size:12.5px;color:var(--mut)}#tl button:hover:enabled,#tl [aria-expanded=true]{background:var(--hl)}#tl button:disabled{cursor:default}
.q4{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:44px 48px;padding:30px 0 40px;align-items:start}.pn{min-width:0}.pn .hd{min-height:34px}.pn .hd h2{margin-top:0!important}.pn>.m{margin:0 0 7px!important}.pn .nn{padding:14px 0;border-top:1px solid var(--rule)}.pn .row{gap:0 12px}.pn .row>*{overflow-wrap:anywhere;word-break:keep-all}.pn .now{color:var(--ac)}
.kr .row{grid-template-columns:minmax(0,1.6fr) 92px 92px minmax(92px,auto)}.kb .row{grid-template-columns:44px minmax(0,.9fr) minmax(0,1fr) minmax(0,1.15fr)}.kd .row{grid-template-columns:44px minmax(0,1fr) minmax(0,1fr) minmax(0,1.5fr) 60px 84px 50px}.kn .row{grid-template-columns:44px minmax(0,1.05fr) minmax(0,1fr) minmax(0,1.3fr) 66px}.wd{grid-column:1/-1}.kr .row.th>:last-child{min-width:92px}
.mr{display:block;width:100%;border:0;border-bottom:1px solid var(--line);background:none;padding:9px 0;color:var(--ac);font-weight:700;font-size:13px}.mr:hover{background:var(--hl2)}#cks>.m{margin:0 0 8px}#cks #chk{display:grid;grid-template-columns:1fr 1fr;gap:0 44px}
#chg .row{grid-template-columns:44px minmax(0,.9fr) minmax(0,1fr) minmax(0,1.15fr)}
#mv .row{grid-template-columns:44px minmax(0,.9fr) minmax(0,1.2fr) 58px 58px 68px}#mv .row{gap:0 12px}.num{font-variant-numeric:tabular-nums;white-space:nowrap;text-align:right}.up{color:var(--up);font-weight:700}.dn{color:var(--dn);font-weight:700}.row .why{grid-column:3/-1}
#mv .row>button{border:0;background:none;padding:0;text-align:left;font-weight:700}
#chk .row{grid-template-columns:1fr auto}#chk .row .m{grid-column:1/-1}.cols{display:grid;grid-template-columns:minmax(0,1fr) 290px;gap:44px}.hd{display:flex;flex-wrap:wrap;gap:0 18px;align-items:baseline}.hd h2{margin-right:auto!important}
.seg{display:flex;flex-wrap:wrap;gap:0 16px}.seg button{padding:5px 0 3px;border-bottom-width:2px}
.dt{font-variant-numeric:tabular-nums}#cnt{margin:0 0 6px}#chk{border-top:1px solid var(--rule)}
.tabs button{padding-left:9px;padding-right:9px}.tabs [aria-pressed=true]{color:var(--ac);border-color:var(--ac)}.seg [aria-pressed=true]{color:var(--ac);border-color:var(--ac)}
#chg .row:not(.th) .now{justify-self:start;background:var(--hl);padding:0 5px;margin-left:-5px}.big b{display:inline-block;line-height:1.3;background:var(--hl);padding:2px 8px 3px;margin-left:-8px}.r .tg{background:var(--hl);padding:0 5px}.row.th{background:var(--hl2)}.note{border-left-color:var(--ac)}#chg .row:not(.th) .now,.big b,.r .tg{color:var(--ac)}.mast{border-bottom-color:var(--ac)}
button.row:hover,div.row:not(.th):hover,#ovl>details>summary:hover,#sug button:hover,#sug button:focus,#sug2 button:hover,#sug2 button:focus{background:var(--hl2)!important}
.sd{border-bottom:1px solid var(--line)}.sd>summary{padding:7px 0;color:var(--ac);font-weight:700;text-decoration:none;cursor:pointer}.sd>summary b{float:right;color:var(--ink)}.sd[open]{border-left:3px solid var(--hl);padding-left:10px}.sd .r:last-child{border-bottom:0}
aside h2 .cd{font:400 14px 'Noto Sans KR','Malgun Gothic',sans-serif;letter-spacing:0;color:var(--mut);margin-left:4px;white-space:nowrap}.cap{margin:5px 0 0}.cap b{font-size:16px}
.fk{display:flex;flex-wrap:wrap;gap:4px 16px}#fo .row{grid-template-columns:minmax(120px,1.1fr) 100px 100px 110px minmax(150px,1.3fr) minmax(150px,1.3fr)}#fo .th button{border:0;background:none;padding:0;color:var(--mut);font-size:12.5px;text-align:right}#fo .th .so[aria-pressed=true]{color:var(--ink);font-weight:600}#fo .wy,#fo .wh{padding-left:18px}#fo .hi{color:var(--ac);font-weight:700}.seg .m{font-weight:400}
#ck{margin:0 0 6px}#ck label{white-space:nowrap}#ck .sp{border-left:1px solid var(--line);padding-left:16px}
#cal{flex:1;min-height:0;display:grid;grid-template-columns:minmax(0,1fr) 330px}#cl{overflow:auto;padding:0 24px 40px}#cm{align-items:baseline}#cm b{font-size:17px}#cm button:disabled{color:var(--mut);opacity:.5;cursor:default}#cn{margin:0 0 8px}
#cg{display:grid;grid-template-columns:.42fr repeat(5,minmax(0,1fr)) .42fr;border-top:1px solid var(--rule);border-left:1px solid var(--line)}#cg .wk{padding:3px 8px;font-size:12.5px;color:var(--mut);background:var(--hl2);border-right:1px solid var(--line);border-bottom:1px solid var(--rule)}
.dd{min-width:0;min-height:92px;padding:4px 7px 6px;border-right:1px solid var(--line);border-bottom:1px solid var(--line)}.dd i{font-style:normal;font-weight:700;font-size:13px;font-variant-numeric:tabular-nums}.dd.off i{color:var(--mut);font-weight:400}.dd.has{cursor:pointer}.dd.on{background:var(--hl2);box-shadow:inset 0 2px 0 var(--ac)}.dd button{display:block;width:100%;border:0;background:none;padding:0;text-align:left}.dd em{display:none;font-style:normal}
.dd .it{padding:2px 4px;margin:1px -4px;width:calc(100% + 8px);font-size:12.5px;line-height:1.4;font-weight:700;word-break:keep-all}.it .k,.ci .k{font-weight:400;white-space:nowrap}.it.m{font-weight:400}.it b,.ci b{display:inline-block}.it b,.ci b,.dl{color:var(--dl)}.dd .it:hover{background:var(--hl)}.dd .it[aria-pressed=true]{background:var(--ac);color:var(--bg)}.it[aria-pressed=true] b{color:var(--bg)}
.ci{display:block;width:100%;border:0;border-bottom:1px solid var(--line);background:none;padding:9px 0;text-align:left;font-weight:700}.ci:hover{background:var(--hl2)}#cd .gr>span>b{font-size:15px}
#day>div{min-height:100%;display:flex;flex-direction:column}#day>div>*{width:100%}#day .foot{margin-top:auto}#day{padding-bottom:20px}
.foot{margin:44px 0 0;padding-top:8px;border-top:1px solid var(--rule)}
summary{cursor:pointer;padding:4px 0;text-decoration:underline;text-decoration-color:var(--mut);text-underline-offset:3px}[hidden]{display:none!important}
.ob{display:flex;flex-wrap:wrap;gap:6px 22px;align-items:center;margin:16px 0 8px}
#ovl{border-top:1px solid var(--rule)}#ovl>details{border-bottom:1px solid var(--line)}#ovl>details[open]{border-bottom-color:var(--rule)}
#ovl>details>summary{display:grid;grid-template-columns:minmax(120px,230px) 50px 1fr;gap:0 16px;align-items:baseline;padding:7px 0;list-style:none;text-decoration:none}#ovl>details>summary::-webkit-details-marker{display:none}#ovl>details>summary:hover{background:var(--sub)}
#ovl summary em{font-style:normal;font-variant-numeric:tabular-nums}#ovl .in{padding:0 0 18px}
@media(max-width:1000px){.q4{grid-template-columns:minmax(0,1fr);gap:34px}}
@media(max-width:820px){body{height:auto}header{padding:12px 16px 0}h1{font-size:23px}.tabs{gap:2px}#hs .s{margin:0!important}#hs .s input{padding:14px 18px 14px 48px;font-size:16px}#hs .mg{left:19px;width:19px;height:19px}#tl{gap:8px;margin:14px 0 0}#tl button{grid-template-columns:1fr;align-content:start;padding:12px 12px 13px;gap:5px;border-radius:16px}#tl b{grid-column:1;grid-row:auto;font-size:21px}#tl .u{order:3}#tl b{order:2}#tl .a{font-size:13px;letter-spacing:-.03em;white-space:normal;word-break:keep-all;line-height:1.3;min-height:2.6em}#tl .u{font-size:11.5px;line-height:1.35;letter-spacing:-.03em;word-break:keep-all}#hom{padding:0 16px;min-height:calc(100dvh - 158px)}#hb{margin:auto!important}.q4{padding:20px 0 30px}.pn .row.th{display:grid!important;font-size:11.5px}.kr .row{grid-template-columns:minmax(0,1fr) 78px 72px 74px}.kr .row.th>:last-child{min-width:0}.kb .row{grid-template-columns:38px minmax(0,1fr) minmax(0,1fr) minmax(0,1.1fr)}.kd .row{grid-template-columns:38px minmax(0,1fr) minmax(0,1.05fr) 38px 58px 30px}.kn .row{grid-template-columns:36px minmax(0,1fr) 74px minmax(0,1.1fr) 44px}.kn .row>:nth-child(2){white-space:nowrap;letter-spacing:-.03em}.pn.kr .row,.pn.kb .row,.pn.kn .row,.pn.kd .row{gap:0 7px;font-size:13px}#mvs .row.th{display:none!important}.s{flex:1 1 100%;margin:4px 0 10px}.s input{padding:8px 10px;font-size:16px}#day,#ppl,#ov,#fnd{padding:0 16px 40px}
.cols{grid-template-columns:1fr;gap:0}.row.th{display:none}#chg,#mv{border-top:1px solid var(--rule)}
#chg .row{grid-template-columns:1fr auto;padding:9px 0}#chg .row>*{grid-column:1/-1}#chg .row>.co{grid-column:1;grid-row:1}#chg .row>.dt{grid-column:2;grid-row:1}#chg .row>.was::before{content:'이전 '}#chg .row:not(.th)>.now{margin-left:0}#chg .row>.now{grid-column:1}#chg .row>.num{grid-column:2;align-self:end}#chg .row>.dt{text-align:right}
#mv .row{grid-template-columns:1fr auto auto;gap:0 12px;padding:9px 0}#mv .row>.co{grid-column:1/3;grid-row:1}#mv .row>.dt{grid-column:3;grid-row:1;text-align:right}#mv .row>.was{display:none}#mv .row .why{grid-column:1/-1}
#fo .row{grid-template-columns:1fr auto auto;gap:0 12px;padding:9px 0}#fo .row.th{display:flex;flex-wrap:wrap;gap:4px 14px}#fo .wh{padding-left:0}#fo .am{grid-column:1/-1;grid-row:2;text-align:left;font-size:13px}#fo .am:has(.m){display:none}#fo .am::before{content:'1년 조달 '}#fo .co{grid-column:1}#fo .pc:not(:empty)::before{content:'시총의 ';font-weight:400}#fo .cp{grid-column:3;grid-row:1}#fo .cp::before{content:'시총 ';color:var(--mut)}#fo .pc{grid-column:2/-1;grid-row:2;text-align:right;font-size:13px}#fo .pc:empty{display:none}#fo .row .wy{padding-left:0}#fo .wy,#fo .tp{grid-column:1/-1;font-size:13px}#fo .tp{color:var(--mut)}#fo .wy:empty{display:none}
#cal{display:block}#cl{padding:0 16px 16px;overflow:visible}#cg{grid-template-columns:repeat(7,minmax(0,1fr))}#cg .wk{padding:3px 0;text-align:center}.dd{min-height:50px;padding:4px 0;text-align:center}.dd .it{display:none}.dd .dn_{text-align:center}.dd em{display:block;color:var(--ac);font-weight:700;font-size:12px}.dd em.dl{color:var(--dl)}.tabs{gap:0;width:100%;justify-content:space-between}.tabs button{padding-left:3px;padding-right:3px;font-size:13.5px;white-space:nowrap;letter-spacing:-.03em}
#map{display:block}#stage{height:64vh}.bar,.leg{left:16px}aside{border-left:0;border-top:1px solid var(--rule);padding:16px}.leg{max-width:calc(100% - 150px);font-size:12px;gap:2px 10px}
#ovl>details>summary{grid-template-columns:1fr auto}#ovl>details>summary .m:last-child{grid-column:1/-1}}
#grp{flex:1;overflow:auto;padding:0 24px 40px}.gh{display:flex;flex-wrap:wrap;gap:8px;align-items:center;padding:12px 0}.gh button{background:var(--bg);border:1px solid var(--mut);padding:4px 11px;font-size:13px;min-height:34px}.gh p{flex:1 1 420px;margin:0 0 0 4px;background:var(--hl);padding:7px 13px;font-size:15px}.gh p b{color:var(--ac)}
.bar button.on{background:var(--ac);border-color:var(--ac);color:var(--bg);font-weight:700}
.gg{display:grid;grid-template-columns:minmax(0,1.35fr) minmax(0,1fr) minmax(0,.78fr);gap:0 28px}.gg>div+div{border-left:1px solid var(--line);padding-left:28px}.gg h2{font-size:19px;letter-spacing:-.02em;margin:26px 0 4px}.gg h2:first-child{margin-top:4px}.gg svg{display:block;width:100%;max-height:calc(100vh - 235px);min-height:360px}.gg svg g{cursor:pointer}.gg .m{margin:0 0 6px}
.gc{padding:9px 0 10px;border-top:1px solid var(--line)}.gt{display:flex;justify-content:space-between;align-items:baseline;gap:10px}.gt button{border:0;background:none;padding:0;font-weight:700;font-size:15px;text-align:left}.gt button:hover{text-decoration:underline;text-underline-offset:3px}.gt span{white-space:nowrap;color:var(--mut);font-size:13px}.gt b{color:var(--ac);font-size:17px;margin-left:4px}
.gb{display:flex;height:18px;background:var(--sub);margin:5px 0 6px}.gb i{border-right:2px solid var(--bg);background-clip:padding-box}.gk{display:flex;flex-wrap:wrap;gap:2px 14px;font-size:13px}.gk i{display:inline-block;width:10px;height:10px;margin-right:5px}.gb i,.gk i{background-color:var(--ac)}
.gr{display:flex;justify-content:space-between;gap:12px;padding:8px 0;border-top:1px solid var(--line);font-size:13.5px}.gr b{flex:0 1 auto;min-width:4.2em}.gr span{text-align:right}.gr .m{display:block;margin:0}
@media(max-width:480px){.bar{gap:4px;right:12px}.bar button{padding-left:7px;padding-right:7px;white-space:nowrap}.bar select{padding-left:8px;padding-right:8px}.bar .ic{margin-left:3px}}
@media(max-width:1000px){.gg{grid-template-columns:1fr}.gg>div+div{border-left:0;padding-left:0}.gg>div+div h2,.gg h2:first-child{margin-top:24px}.gg svg{max-height:none;min-height:0}#grp{padding:0 16px 40px}.gh p{margin:2px 0 0;flex-basis:100%}}
/* 머리글: 이름과 메뉴 */
header{padding:0;border:0}.mast{flex-wrap:nowrap;align-items:center;gap:0 16px;height:62px;padding:0 24px;border:0;border-bottom:1px solid var(--line)}h1{font:800 25px/1 'Noto Sans KR','Malgun Gothic','Apple SD Gothic Neo',sans-serif;letter-spacing:-.055em;margin-right:22px}h1 button{white-space:nowrap}h1 button:hover{color:inherit}#info{margin-left:auto;font-size:13px;white-space:nowrap}
.tabs{align-self:stretch;gap:28px;overflow-x:auto;scrollbar-width:none;margin-bottom:-1px}.tabs::-webkit-scrollbar{display:none}.tabs button{flex:none;padding:3px 1px 0;border:0;border-bottom:3px solid transparent;font-size:15.5px;font-weight:500;letter-spacing:-.02em;color:var(--mut);white-space:nowrap}.tabs button:hover{color:var(--ink)}.tabs button[aria-pressed=true]{color:var(--ink);font-weight:800;border-color:var(--ink)}
@media(max-width:820px){header{padding:0}.mast{flex-wrap:wrap;height:auto;padding:0 16px;gap:0 10px}h1{font-size:22px;line-height:52px;margin-right:0}#info{font-size:12px}.tabs{order:9;flex:0 0 calc(100% + 32px);margin:0 -16px -1px;padding:0 16px;border-top:1px solid var(--line);gap:8px;justify-content:space-between}.tabs button{font-size:15px;letter-spacing:-.03em;padding:10px 0 8px}}
/* 인물: 검색창과 겹치는 인물 목록을 한 화면에 */
.pq{padding:22px 0 14px}.pq .s{max-width:460px;margin:0}.pq .s input{padding:9px 12px;border-color:var(--line);font-size:15px}.pq .s input:focus{border-color:var(--ink)}#ov h2{margin:14px 0 6px}#ppl>div{padding-top:0}
/* 최근 변동의 표: 회사 칸 폭, 줄 높이, 양옆 여백을 모두 같게 */
.q4{gap:52px 48px}.q4 .pn>.m{margin:0 0 10px!important}.q4 .row,.q4 #mv .row{gap:0 14px;padding:6px 14px;min-height:46px;align-items:center;line-height:1.4;font-size:14.5px}.q4 .row.th,.q4 #mv .row.th{min-height:36px;padding:0 14px;border-top:1px solid var(--rule);border-bottom:1px solid var(--line);font-size:12.5px}.q4 .dt{font-size:13px;color:var(--mut)}.q4 .mr{border-bottom:1px solid var(--line);padding:12px 0}.q4 .pn .nn{padding:14px}
.q4 .kr .row{grid-template-columns:28% repeat(3,minmax(0,1fr))}.q4 .kr .row.th>:last-child{min-width:0}.q4 .kn .row{grid-template-columns:28% minmax(0,1fr) minmax(0,1.15fr) 58px 44px}.q4 .kb .row{grid-template-columns:28% minmax(0,1fr) minmax(0,1.1fr) 44px}.q4 #mv .row{grid-template-columns:28% minmax(0,1fr) 54px 54px 68px 44px}.q4 .kd .row{grid-template-columns:13.2% minmax(0,1fr) minmax(0,1.6fr) 90px 90px 70px 60px}.q4 #mv .row>*{grid-column:auto;grid-row:auto}
@media(max-width:820px){.q4{grid-template-columns:minmax(0,1fr);gap:36px}.q4 #mv{border-top:0}.q4 .pn .row,.q4 #mv .row{gap:0 7px;padding:6px 8px;font-size:13px;min-height:44px}.q4 .pn .row.th,.q4 #mvs #mv .row.th{display:grid!important;padding:0 8px;min-height:32px;font-size:11.5px}.q4 .dt{font-size:12px}.q4 .kr .row{grid-template-columns:27% repeat(3,minmax(0,1fr))}.q4 .kn .row{grid-template-columns:27% 72px minmax(0,1fr) 42px 34px}.q4 .kb .row{grid-template-columns:27% minmax(0,1fr) minmax(0,1.05fr) 34px}.q4 #mv .row{grid-template-columns:27% minmax(0,1fr) 48px 56px 34px}.q4 .kd .row{grid-template-columns:27% minmax(0,1fr) 56px 34px 36px}.q4 .kd .row>:nth-child(2){white-space:nowrap}.q4 .kd .row>:nth-child(3),.q4 .kd .row>:nth-child(4),.q4 #mv .row>.was{display:none}}
/* 머리글 검색창. 휴대폰 메뉴는 이름 왼쪽의 굵은 세 줄을 눌러 펼침 */
#mn{display:none}#sh{flex:0 0 270px}#sh[hidden]{display:none}#sh .s{margin:0}#sh .mg{display:block;position:absolute;left:13px;top:50%;width:16px;height:16px;margin-top:-8px;color:var(--mut)}#sh .s input{border:1px solid var(--line);border-radius:20px;padding:7px 12px 7px 36px;font-size:14px;line-height:1.4}#sh .s input:focus{outline:0;border-color:var(--mut);box-shadow:0 1px 6px rgba(0,0,0,.14)}#sh #sug{left:auto;width:340px;top:calc(100% + 8px);border:1px solid var(--line);border-radius:14px;box-shadow:0 6px 22px rgba(0,0,0,.14);padding:5px 0;z-index:40}#sh #sug button{padding:9px 16px;border-bottom:0}
@media(max-width:1120px){header{position:relative;z-index:30}.mast{flex-wrap:nowrap}h1{margin-right:0}#mn{display:block;border:0;background:none;padding:9px;margin:0 -8px 0 -9px;line-height:0;color:var(--ink);border-radius:12px}#mn svg{width:24px;height:24px}#mn[aria-expanded=true]{background:var(--sub)}.tabs{display:none;position:absolute;left:14px;top:calc(100% + 6px);width:220px;margin:0;padding:6px 16px;background:var(--bg);border:1px solid var(--line);border-radius:14px;box-shadow:0 8px 24px rgba(0,0,0,.14)}.tabs.on{display:block}.tabs button{display:block;width:100%;padding:13px 2px;border:0;border-bottom:1px solid var(--line);font-size:16px;text-align:left;letter-spacing:-.02em}.tabs button:last-child{border-bottom:0}.tabs button[hidden]{display:none}}
@media(max-width:820px){#mn{margin-right:-4px}.tabs{left:0;right:0;top:100%;width:auto;padding:4px 16px 8px;border:0;border-bottom:1px solid var(--line);border-radius:0;box-shadow:0 10px 20px rgba(0,0,0,.1)}#sh{flex:1 1 0;min-width:0;margin-left:6px}#sh .s input{font-size:16px;padding:6px 10px 6px 34px}#sh #sug{width:calc(100vw - 32px);max-height:60vh}.mast:has(#sh:not([hidden])) #info{display:none}#hom{min-height:calc(100dvh - 115px)}
#tl{margin-top:24px}#day,#ppl,#ov,#fnd,#grp{padding-bottom:calc(72px + env(safe-area-inset-bottom))}aside{padding-bottom:calc(72px + env(safe-area-inset-bottom))}#day .foot{margin-top:52px}}
/* 로고: 함렛(Hahmlet, SIL OFL 1.1) 글자를 그림으로 바꾸고 맵의 ㅁ을 접은 지도로 고침 */
.lg{--pin:#3f7cf0;display:block;height:29px;width:auto;color:var(--ac)}h1 button{display:block}@media(max-width:820px){.mast h1{line-height:0;padding:14px 0}.lg{height:24px}}:root[data-t=d] .lg{--pin:#6ea8ff}
/* 지분 구조로 바로 가는 단추와 회사 이름 */
.gs{border:1px solid var(--ac);border-radius:8px;background:none;color:var(--ac);font-weight:700;font-size:12.5px;padding:3px 9px;white-space:nowrap}.gs:hover{background:var(--hl)}aside>.gs,.p>.gs{margin-top:10px;font-size:13.5px;padding:5px 12px}.gl{border:0;background:none;padding:0;font:inherit;color:inherit;text-align:left;text-decoration:underline;text-decoration-color:var(--mut);text-underline-offset:3px;cursor:pointer}.gl:hover{color:var(--ac)}.cw{display:flex;align-items:center;gap:10px;border-bottom:1px solid var(--line)}.cw .ci{flex:1;min-width:0;border-bottom:0}
/* 표: 머리줄은 옅은 회청색, 줄은 한 칸씩 번갈아 바탕을 깔고 가로선은 뺌 */
.row.th,.q4 .row.th,.q4 #mv .row.th{background:var(--th);border-top:1px solid var(--line);border-bottom:1px solid var(--line);color:var(--mut)}
.row:not(.th){border-bottom:0;color:var(--tx)}.row:not(.th):nth-child(even){background:var(--zb)}.row b,.row .co{font-weight:600}.q4 .kr .co,.q4 .co{color:var(--ink)}.up,.dn{font-weight:600}
#fo .row{padding:11px 14px}#fo .row.th{padding:8px 14px}.q4 .mr,.mr{border-bottom:0;border-top:1px solid var(--line)}
#ovl{border-top:1px solid var(--line)}#ovl>details{border-bottom:0}#ovl>details>summary{padding:11px 14px;color:var(--tx)}#ovl>details:nth-child(odd)>summary{background:var(--zb)}#ovl .in{padding:4px 14px 20px}#ovl>details[open]{border-bottom:1px solid var(--line)}
.r{padding:9px 0}.r button,.r b,.gr b{color:var(--tx)}#cg{border-color:var(--line)}#cg .wk{background:var(--th);border-bottom-color:var(--line);padding:6px 8px}.dd.on{background:var(--zb)}
button.row:hover,div.row:not(.th):hover,#ovl>details>summary:hover{background:var(--hl2)!important}
/* 고르는 단추: 회색 묶음 안에서 고른 것만 흰 바탕 */
#seg,#fc,#os,#ovs,#gsg,#cv{flex-wrap:nowrap;gap:2px;background:var(--sub);border-radius:9px;padding:3px;overflow-x:auto;scrollbar-width:none;max-width:100%}#seg button,#fc button,#os button,#ovs button,#gsg button,#cv button{border:0;border-radius:7px;padding:4px 11px;font-size:13.5px;white-space:nowrap;color:var(--mut)}#seg [aria-pressed=true],#fc [aria-pressed=true],#os [aria-pressed=true],#ovs [aria-pressed=true],#gsg [aria-pressed=true],#cv [aria-pressed=true]{background:var(--bg);color:var(--ink);font-weight:600;box-shadow:0 1px 3px rgba(0,0,0,.14)}
.bar select,.bar button,.ob select,.gh button{border:0;background:var(--sub);border-radius:8px;color:var(--tx);padding:5px 11px}.bar button.on{background:var(--ac);color:var(--bg)}.bar button:disabled{color:var(--mut);opacity:.6}.zoom{background:var(--sub);border-radius:8px}.zoom button{border:0;background:none;margin:0;color:var(--tx)}.gh p{border-radius:8px}.big b,.r .tg,#chg .now{border-radius:4px}.gb,.gb i:first-child{border-radius:4px 0 0 4px}
@media(max-width:820px){#fo .row{padding:11px 10px}#fo .row.th{padding:8px 10px}#ovl>details>summary{padding:11px 10px}#cg .wk{padding:5px 0}}
@media(max-width:480px){.bar button,.bar select{padding-left:6px;padding-right:6px}.bar select{letter-spacing:-.03em}}
.pq .s input{border-radius:20px;padding:9px 16px}
/* 체크 박스는 누르는 필터 단추로: 끄면 회색, 켜면 옅은 남색 바탕에 남색 글씨 */
.fk{gap:7px}.fk label,#ofl,#mvs .hd label{position:relative;display:inline-flex;align-items:center;min-height:32px;padding:4px 12px;border-radius:8px;background:var(--sub);color:var(--tx);font-size:13.5px;white-space:nowrap;cursor:pointer;user-select:none}.fk label:hover,#ofl:hover,#mvs .hd label:hover{background:var(--hl2)}.fk label:has(:checked),#ofl:has(:checked),#mvs .hd label:has(:checked){background:var(--hl);color:var(--ink);font-weight:600}.fk input,#ofl input,#mvs .hd input{position:absolute;inset:0;width:100%;height:100%;margin:0;opacity:0;cursor:pointer}.fk label:has(:focus-visible),#ofl:has(:focus-visible),#mvs .hd label:has(:focus-visible){outline:2px solid var(--dn);outline-offset:2px}
/* 달력: 앞의 셋은 종류, 뒤의 셋은 걸러 내는 조건이라 흰 바탕에 테두리로 구분 */
#fnd .fk label,#ofl,#mvs .hd label,#ck .sp,#ck .sp~label{background:var(--bg);box-shadow:inset 0 0 0 1px var(--rule)}#fnd .fk label:hover,#ofl:hover,#mvs .hd label:hover,#ck .sp:hover,#ck .sp~label:hover{background:var(--sub)}#fnd .fk label:has(:checked),#ofl:has(:checked),#mvs .hd label:has(:checked),#ck .sp:has(:checked),#ck .sp~label:has(:checked){background:var(--bg);box-shadow:inset 0 0 0 1.8px var(--ac)}
/* 종류 세 개: 끄면 흰 바탕에 테두리, 켜면 검정 바탕에 흰 글씨 */
.dp,#ck>label:has([data-t]){background:var(--bg);box-shadow:inset 0 0 0 1px var(--rule)}#ck>label:has([data-t]:checked),.dp:has([data-t]:checked){background:var(--bk);box-shadow:none;color:var(--bg)}.dp{position:relative;display:inline-flex;align-items:stretch;border-radius:8px}#ck .dp>label{background:none;padding-right:3px}#ck .dp>label:has(:checked){color:var(--bg)}.dp:has([data-t]:checked) .vv{color:var(--bg)}.vv{display:flex;align-items:center;border:0;background:none;padding:0 10px 0 5px;border-radius:0 8px 8px 0;color:var(--ink)}.vv svg{width:12px;height:12px;transition:transform .15s}.vv[aria-expanded=true] svg{transform:rotate(180deg)}.mnu{position:absolute;z-index:12;left:0;top:calc(100% + 6px);min-width:142px;padding:6px;background:var(--bg);border:1px solid var(--line);border-radius:12px;box-shadow:0 6px 22px rgba(0,0,0,.14)}#ck .mnu label{display:flex;gap:9px;padding:6px 10px;background:none;font-weight:400;color:var(--tx)}#ck .mnu label:hover{background:var(--sub)}#ck .mnu label:has(:checked){font-weight:600;color:var(--ink)}#ck .mnu input{position:static;width:16px;height:16px;opacity:1;accent-color:var(--ac)}
#ck{margin:4px 0 10px}#ck .sp{border-left:0;padding-left:12px;margin-left:15px}#ck .sp::before{content:'';position:absolute;left:-12px;top:7px;bottom:7px;width:1px;background:var(--rule)}#mvs .hd{align-items:center;gap:6px 10px}
@media(max-width:820px){.fk{gap:6px}.fk label,#ofl,#mvs .hd label{padding:4px 10px;font-size:13px}#ck .sp{margin-left:0;padding-left:10px}#ck .sp::before{display:none}}
#s2 input:focus{outline:0;border-color:var(--mut);box-shadow:0 1px 6px rgba(0,0,0,.14)}
.bk_,#cm .bk_,#cm button[data-m],#cm button[data-w]{border:0;border-radius:8px;background:var(--sub);color:var(--tx);font-size:13px;padding:5px 11px;min-height:32px}.bk_:hover,#cm button[data-m]:hover:enabled,#cm button[data-w]:hover:enabled,.bar button:not(.on):hover:enabled,.gh button:hover,.bar select:hover,.ob select:hover{background-color:var(--hl2)}#cm{align-items:center;gap:6px 10px}#cm .bk_{font-weight:400}#cd h2{margin-top:12px}#cd>h2:first-child{margin-top:0}
.bar select,.ob select{appearance:none;-webkit-appearance:none;padding-right:28px;background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 12 12'%3E%3Cpath d='M2.5 4.5L6 8l3.5-3.5' fill='none' stroke='%237b838e' stroke-width='1.8' stroke-linecap='round' stroke-linejoin='round'/%3E%3C/svg%3E");background-repeat:no-repeat;background-position:right 9px center;background-size:12px;min-height:32px;font-size:13px}@media(max-width:480px){.bar select{padding-right:22px;background-position:right 6px center}}
#gsg{width:max-content;margin:2px 0 14px}#gsg button:disabled{opacity:.45;cursor:default}
.sd>summary{display:flex;align-items:baseline;gap:8px;list-style:none}.sd>summary::-webkit-details-marker{display:none}.sd>summary::before{content:"▶";font-size:10px}.sd[open]>summary::before{content:"▼"}.sd>summary span{flex:1;min-width:0}.sd>summary b{float:none}.nb{white-space:nowrap}
.r .tg{display:inline-block;line-height:1.3;padding:1px 6px 2px;vertical-align:1px}
.so{display:inline-flex;align-items:center;gap:4px;white-space:nowrap}.so.num{justify-content:flex-end}#fo .th .so{padding:4px 0}#fo .th>.so:not(.num){justify-self:start}.so svg{width:9px;height:13px;flex:none}.so path{fill:none;stroke:var(--mut);stroke-width:1.5;stroke-linecap:round;stroke-linejoin:round;opacity:.4}.so path.on{stroke:var(--ac);stroke-width:2.1;opacity:1}.so:hover{color:var(--ink)!important}
.wh{position:relative;display:inline-flex;align-items:center}#fo .wh .vv{padding:4px 8px 4px 7px;color:var(--ink)}#fo .mnu{left:10px;min-width:190px}#fo .mnu label{display:flex;align-items:center;gap:9px;padding:7px 10px;border-radius:8px;font-size:13.5px;color:var(--tx);white-space:nowrap;cursor:pointer}#fo .mnu label:hover{background:var(--sub)}#fo .mnu label:has(:checked){font-weight:600;color:var(--ink)}#fo .mnu input{width:16px;height:16px;margin:0;accent-color:var(--ac)}
@media(max-width:820px){#fo .row.th{position:relative}#fo .wh{position:static}#fo .mnu{left:10px;top:calc(100% + 4px)}}
#map>.leg{position:static;max-width:none;padding:10px 16px 14px;border-top:1px solid var(--line)}
#pt{display:none}@media(max-width:1120px){#pt:not([hidden]){display:block;margin:0;padding:16px 24px 0;font-size:21px;letter-spacing:-.035em}#map{display:block;overflow:auto}#map>aside{border-left:0;border-top:1px solid var(--rule)}.q4{padding-top:16px}.pq{padding-top:14px}}
@media(max-width:820px){#pt:not([hidden]){padding:14px 16px 0;font-size:19px}#map{overflow:visible}}
@media(max-width:385px){#q::placeholder{font-size:14px;letter-spacing:-.05em}#sh .s input{padding-right:4px}}
.wp{position:relative}#cm .wt_{display:inline-flex;align-items:center;gap:6px;border:0;background:none;border-radius:8px;padding:4px 7px;margin:0 -7px;font-size:17px;font-weight:700;letter-spacing:-.02em;color:var(--ink)}#cm .wt_:hover,#cm .wt_[aria-expanded=true]{background:var(--sub)}.wt_ svg{width:13px;height:13px;transition:transform .15s}.wt_[aria-expanded=true] svg{transform:rotate(180deg)}
.wkl{left:-7px;width:max-content;max-width:min(470px,calc(100vw - 32px));padding:12px 14px}.wr_{display:grid;grid-template-columns:38px 1fr;gap:8px;align-items:start}.wr_+.wr_{margin-top:9px;padding-top:9px;border-top:1px solid var(--line)}.wr_ i{font-style:normal;font-size:13px;color:var(--mut);padding-top:7px}.wr_>span{display:flex;flex-wrap:wrap;gap:5px}#cm .wkl button{display:inline-flex;align-items:baseline;gap:5px;border:0;border-radius:8px;background:var(--sub);padding:6px 11px;min-height:34px;color:var(--ink);font-size:14px;font-weight:600;letter-spacing:-.02em}#cm .wkl small{font-size:12px;font-weight:400;color:var(--mut);letter-spacing:0}#cm .wkl .no{font-weight:400;color:var(--mut)}#cm .wkl button:not([aria-current]):hover{background:var(--hl2)}#cm .wkl [aria-current]{background:var(--ac);color:var(--bg)}#cm .wkl [aria-current] small{color:inherit;opacity:.8}@media(max-width:480px){#cm .wkl button{padding:6px 9px}}
#th:disabled{opacity:.45}#cm .ys{appearance:none;-webkit-appearance:none;justify-self:start;border:0;border-radius:8px;min-height:36px;padding:5px 32px 5px 13px;font-size:14.5px;font-weight:600;color:var(--ink);background:var(--sub) url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 12 12'%3E%3Cpath d='M2.5 4.5L6 8l3.5-3.5' fill='none' stroke='%237b838e' stroke-width='1.8' stroke-linecap='round' stroke-linejoin='round'/%3E%3C/svg%3E") no-repeat right 11px center/12px;cursor:pointer}#cm .ys:hover{background-color:var(--hl2)}#cm .g6>span{display:grid;grid-template-columns:repeat(6,minmax(0,1fr));gap:5px}#cm .g6 button{flex-direction:column;align-items:center;gap:0;padding:5px 2px!important;line-height:1.35;white-space:nowrap}#cm .g6 i{padding-top:14px}#cm .wkl{width:min(470px,calc(100vw - 32px))}#fo .th .so[data-s=w]{padding-left:18px}#fso{display:none}
.wi{font-size:11.5px;padding:1px 7px;border-radius:6px;margin-left:3px;vertical-align:1px}.wi:hover{text-decoration:none}
@media(max-width:820px){#fso{display:block}#fo .row.th{display:none}#fo{border-top:1px solid var(--line)}#fnd #fx{order:1}#fnd #fso{order:2}#fnd #fc{order:0}}
#cd.inl{margin:2px 4px 12px;padding:14px;border:1px solid var(--rule);border-radius:10px;background:var(--bg);overflow:visible;text-align:left}#cd.inl>.bk_{display:none}#cd.inl h2{font-size:19px;margin-top:0}#cd.inl p:last-child{margin-bottom:0}#cd.inl .gbs .gs{display:inline-block;width:auto;margin:0;background:none;border:1px solid var(--ac);color:var(--ac);font-size:13.5px;font-weight:700;padding:5px 12px;border-radius:8px;line-height:1.3}#cd.inl .r button:not(.gs){width:auto;background:none}.gr>b{white-space:nowrap}
#gtip{min-height:3.2em}.thm svg{width:20px;height:20px;display:block;flex:none}.thm .su,:root[data-t=d] .thm .mo{display:none}:root[data-t=d] .thm .su{display:inline}.tp{flex:none;border:0;background:none;color:var(--mut);padding:8px;margin:0 -8px 0 -6px;border-radius:10px;line-height:0}.tp:hover{background:var(--sub);color:var(--ink)}.tabs .tm{display:none}@media(max-width:1120px){.tp{display:none}.tabs .tm{display:flex!important;align-items:center;gap:9px;margin-top:4px;border-top:1px solid var(--line)!important;border-radius:0;color:var(--mut)}.tm svg{width:18px;height:18px}}
:root[data-t=d] :is(#seg,#fc,#os,#ovs,#gsg,#cv) [aria-pressed=true]{background:#5a606d;color:#fff;box-shadow:none}:root[data-t=d] :is(#seg,#fc,#os,#ovs,#gsg,#cv) [aria-pressed=true] .m{color:#e3e6ea}:root[data-t=d] :is(#hs,#sh,#s2) input{background:#23262d;border-color:var(--rule)}:root[data-t=d] .mnu,:root[data-t=d] #sug{background:#23262d;border-color:var(--rule)}
.wb{display:inline-flex;align-items:center;justify-content:center;border:1px solid var(--rule);border-radius:7px;background:var(--bg);color:var(--tx)!important;font-size:12.5px;font-weight:600;line-height:1.3;padding:3px 10px;white-space:nowrap;text-decoration:none!important}.wb:hover{border-color:var(--ac);color:var(--ac)!important}.gbs .gs,.gbs .wb{font-size:13.5px;padding:5px 12px;border-radius:8px}#cd>.gbs{margin:10px 0 0}.wc{text-align:center}#day div.row[data-id]{cursor:pointer}
.q4 .kn .row{grid-template-columns:23% minmax(0,1fr) minmax(0,1.1fr) 54px 42px 50px}.q4 .kb .row{grid-template-columns:23% minmax(0,1fr) minmax(0,1.1fr) 42px 50px}.q4 #mv .row{grid-template-columns:23% minmax(0,1fr) 54px 54px 66px 42px 50px}.q4 .kd .row{grid-template-columns:13.2% minmax(0,1fr) minmax(0,1.5fr) 90px 90px 60px 60px 50px}.q4 .kr .row{grid-template-columns:23% repeat(3,minmax(0,1fr))}
@media(max-width:820px){.q4 .kr .row{grid-template-columns:27% repeat(3,minmax(0,1fr))}.q4 .kn .row{grid-template-columns:27% 72px minmax(0,1fr) 40px 42px}.q4 .kb .row{grid-template-columns:27% minmax(0,1fr) minmax(0,1.05fr) 42px}.q4 #mv .row{grid-template-columns:27% minmax(0,1fr) 46px 54px 42px}.q4 .kd .row{grid-template-columns:27% minmax(0,1fr) 54px 32px 42px}.q4 .row:has(.wb)>*,.q4 .row.th:has(.wc)>*{grid-row:1/3}.q4 .row:has(.wb)>:nth-last-child(2),.q4 .row.th:has(.wc)>:nth-last-child(2){grid-row:1;align-self:end;text-align:center}.q4 .row:has(.wb)>.wc,.q4 .row.th>.wc{grid-row:2;grid-column:-2/-1;align-self:start}.q4 .pn .row:has(.wb),.q4 #mv .row:has(.wb){row-gap:3px;padding-top:7px;padding-bottom:7px}.q4 .pn .row.th:has(.wc),.q4 #mvs #mv .row.th:has(.wc){row-gap:0;padding-top:4px;padding-bottom:4px}.q4 #mv .row>*,.q4 #mv .row.th>*{grid-row:1/3;grid-column:auto}.q4 #mv .row>:nth-last-child(2){grid-row:1;align-self:end;text-align:center}.q4 #mv .row>.wc{grid-row:2;grid-column:-2/-1;align-self:start}.wc .wb{font-size:12px;padding:2px 8px}}
#ovf[hidden]{display:none}.gbs{display:flex;flex-wrap:wrap;gap:6px;margin:6px 0 10px}.sl2{display:inline-flex;gap:8px}.xb{position:relative;display:inline-flex}.xbt{display:inline-flex;align-items:center;gap:7px;min-height:32px;padding:4px 11px 4px 12px;border:0;border-radius:8px;background:var(--bg);box-shadow:inset 0 0 0 1px var(--rule);color:var(--tx);font-size:13.5px;white-space:nowrap}.xbt:hover{background:var(--sub)}.xb.on .xbt{box-shadow:inset 0 0 0 1.8px var(--ac);color:var(--ink);font-weight:600}.xbt svg{width:12px;height:12px;transition:transform .15s}.xbt[aria-expanded=true] svg{transform:rotate(180deg)}.xb .mnu{min-width:178px}#fx .mnu label{display:flex;align-items:center;gap:9px;padding:7px 10px;border-radius:8px;font-size:13.5px;color:var(--tx);white-space:nowrap;cursor:pointer}#fx .mnu label:hover{background:var(--sub)}#fx .mnu label:has(:checked){font-weight:600;color:var(--ink)}#fx .mnu input{width:16px;height:16px;margin:0;accent-color:var(--ac)}#fnd .ob{gap:8px 10px}@media(max-width:820px){.xbt{padding:4px 9px 4px 10px;font-size:13px}}#cm{row-gap:8px}#cal #cm #cv{margin-left:auto}@media(max-width:760px){#cal #cm #cv{margin-left:0}#cal #cm{position:relative}#cal #cm .wp{position:static}#cal #cm .wkl{left:0;top:40px;max-width:100%}}@media(max-width:480px){#cm .wr0{display:none}}#cm .ar_{display:inline-flex;align-items:center;justify-content:center;width:32px;height:32px;min-height:0;padding:0}.ar_ svg{width:14px;height:14px}#cm .wt_{margin:0 -3px}
#cg.wkv{grid-template-columns:repeat(var(--n),minmax(0,1fr))}.wkv .dd{min-height:340px;padding:0 0 12px;cursor:default}.wkv .dd.has{cursor:pointer}.wd_{display:flex;align-items:baseline;gap:5px;padding:9px 12px;margin-bottom:6px;background:var(--th);border-bottom:1px solid var(--line);color:var(--mut);font-size:13px}.wd_ b{color:var(--ink);font-size:16px;font-variant-numeric:tabular-nums}.wd_ .m{margin-left:auto}.td_{color:var(--ac);font-weight:600}.wkv .dd.off b,.wkv .dd.no b{color:var(--mut);font-weight:500}.wkv .dd .it{display:block;width:calc(100% - 12px);margin:2px 6px;padding:7px 6px;font-size:14px;line-height:1.45}.wkv .dd>.m{padding:4px 12px}.nx_{grid-column:1/-1;margin:0;padding:14px 12px;border-right:1px solid var(--line);border-bottom:1px solid var(--line);color:var(--mut)}
@media(max-width:820px){#cm #cv{margin-left:0;order:9;flex-basis:auto}#cg.wkv{grid-template-columns:minmax(0,1fr)}.wkv .dd{min-height:0;text-align:left;padding:0 0 8px}.wkv .dd.no{display:flex;align-items:center;padding:0;background:var(--th)}.wkv .dd.no .wd_{border:0;margin:0;background:none}.wkv .wd_{padding:8px 10px}}
.gr b.dl{color:var(--dl)}.dd .it{border-radius:5px}.p{border-top-color:var(--line)}
.pg{display:flex;flex-wrap:wrap;justify-content:center;align-items:center;gap:4px;margin:22px 0 6px}.pg button{min-width:34px;min-height:34px;padding:4px 10px;border:0;border-radius:8px;background:none;color:var(--tx);font-variant-numeric:tabular-nums}.pg button:hover:enabled{background:var(--hl2)}.pg [aria-current]{background:var(--ac);color:var(--bg);font-weight:600}.pg [aria-current]:hover{background:var(--ac)!important}.pg button:disabled{color:var(--mut);opacity:.45;cursor:default}.pg span{color:var(--mut)}.pgm{text-align:center}.pq .s{max-width:560px}#sug2{top:calc(100% + 8px);border:1px solid var(--line);border-radius:14px;box-shadow:0 6px 22px rgba(0,0,0,.14);padding:5px 0;z-index:14}#sug2 button{padding:9px 18px;border-bottom:0}.pq .mg{display:block;position:absolute;left:16px;top:50%;width:18px;height:18px;margin-top:-9px;color:var(--ac)}#s2 input{padding:12px 18px 12px 44px;border-radius:26px}#ov .ob{margin-top:4px}@media(max-width:480px){.pg{gap:0}.pg button{min-width:30px;padding:4px 6px}}.nwc{color:var(--ac);font-weight:600}.rl{color:var(--ink);font-weight:500}.ot{margin-left:8px}
/* 첫 화면도 남색 계열 */
#tl button{background:var(--zb)}#tl button:hover:enabled,#tl [aria-expanded=true]{background:var(--hl2)}#hs .s input:focus-visible{border-color:var(--ac)}#hs .mg{color:var(--ac)}
@media print{.tabs,#mn,#sh,.bar,.zoom{display:none}}
</style></head><body>
<header><div class="mast"><button id="mn" aria-label="메뉴" title="메뉴" aria-expanded="false"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3.5 5.5h17M3.5 12h17M3.5 18.5h17" stroke="currentColor" stroke-width="3" stroke-linecap="round"/></svg></button><h1><button id="home" title="첫 화면으로"><svg class="lg" viewBox="24 -812 3540 932" role="img" aria-label="거버맵스"><g transform="scale(1 -1)" fill="currentColor"><path transform="translate(0)" d="M47 153Q41 159 42 162Q42 166 49 170Q127 210 188 265Q248 320 290 384Q331 448 351 519Q371 590 369 660L376 686L394 710Q399 716 404 718Q408 719 415 717Q431 714 454 705Q478 696 502 686Q526 675 543 666Q550 662 550 658Q551 654 546 648L527 622Q527 564 506 501Q484 438 446 376Q409 315 359 258Q309 202 250 158Q191 115 127 90Q114 85 105 95ZM108 566Q93 564 91 577L65 677Q64 684 66 687Q68 690 76 690H440L432 592Q333 588 254 582Q174 576 108 566ZM690 -103Q676 -103 676 -89V714L670 785Q670 798 683 798H845Q859 798 853 786Q848 775 842 766Q836 756 830 747V-66Q830 -83 816 -91Q801 -99 770 -100L690 -103ZM717 366Q651 366 602 358Q553 350 517 342Q510 340 507 342Q504 344 502 352L488 451Q487 458 490 460Q492 463 500 462Q531 459 566 458Q600 457 638 457Q676 457 717 457Z"/><path transform="translate(880)" d="M98 92Q84 91 84 105V617L81 683Q80 697 93 697H232Q246 697 241 684Q237 675 232 666Q227 657 222 647V207L219 167V135Q219 121 216 114Q214 107 202 104Q191 101 165 98L98 92ZM159 129V231H466V129ZM184 406V501H441V414ZM413 105Q400 104 400 117V167L397 202V617L395 683Q394 697 407 697H549Q562 697 558 684Q554 675 550 666Q545 657 539 647V147Q539 133 536 126Q533 119 522 116Q510 113 485 111L413 105ZM690 -103Q676 -103 676 -89V714L670 785Q670 798 683 798H845Q859 798 853 786Q848 775 842 766Q836 756 830 747V-66Q830 -83 816 -91Q801 -99 770 -100L690 -103ZM715 417Q678 418 646 410Q614 402 590 396Q582 393 579 396Q576 398 575 405L565 500Q563 514 577 512Q597 510 620 508Q642 507 666 508Q690 508 715 509Z"/><path transform="translate(1760)" d="M611 447V556H774V447ZM734 304Q721 304 721 317V723L715 785Q714 798 728 798H860Q868 798 870 796Q871 793 869 786Q864 776 858 766Q853 756 848 747V339Q848 321 834 314Q820 306 789 305L734 304ZM551 304Q537 304 537 317V703L532 764Q531 777 545 777H654Q662 777 664 774Q666 772 664 764Q662 756 660 745Q657 734 656 726V337Q656 319 642 312Q627 305 596 304H551ZM350 101V188H739V109ZM267 -106Q253 -106 253 -93V217L249 265Q246 278 261 278H398Q412 278 408 266Q405 259 402 252Q400 246 397 240V-70Q397 -87 382 -94Q368 -102 337 -104L267 -106ZM708 -106Q695 -106 695 -93V224L691 265Q690 278 704 278H840Q854 278 849 266Q846 259 844 252Q841 246 838 240V-70Q838 -87 824 -94Q809 -102 778 -104L708 -106ZM321 -77V18H755V-77Z"/><path transform="translate(2640)" d="M94 314Q89 320 90 324Q90 327 97 330Q148 357 195 398Q242 440 278 490Q315 540 336 592Q357 645 357 692L354 715Q353 723 356 726Q358 729 365 729L548 724Q562 724 555 713L538 685Q536 626 505 562Q474 497 422 436Q371 374 306 324Q242 273 173 243Q160 237 152 248ZM700 264Q686 265 680 276Q658 311 631 345Q604 379 574 410Q543 440 510 466Q476 491 441 508L479 580Q524 569 570 547Q616 525 658 498Q701 470 734 442Q767 413 786 387Q806 361 806 343Q806 321 792 302Q777 284 753 274Q729 264 700 264ZM56 9Q42 7 39 21L20 115Q18 123 20 126Q22 128 30 127Q90 122 158 119Q227 116 300 114Q372 112 444 112Q516 111 585 112Q654 113 714 116Q774 118 821 122L775 101L835 150Q842 155 846 154Q850 154 855 148Q871 128 887 99Q903 70 912 39Q915 25 914 18Q913 12 902 11Q891 10 865 11Q789 14 702 16Q616 18 526 18Q436 19 350 18Q263 17 188 15Q113 13 56 9Z"/><g transform="translate(1760)"><path d="M62 740L202 692L342 740L482 692V328L342 376L202 328L62 376Z" fill="var(--bg)" stroke="currentColor" stroke-width="60" stroke-linejoin="round"/><path d="M202 692V328M342 740V376" stroke="currentColor" stroke-width="24"/><path d="M272 436C246 484 198 528 198 584A74 74 0 0 0 346 584C346 528 298 484 272 436Z" fill="var(--pin)" stroke="var(--bg)" stroke-width="40" paint-order="stroke" stroke-linejoin="round"/><circle cx="272" cy="584" r="27" fill="var(--bg)"/></g></g></svg></button></h1><div class="tabs"><button id="t0" aria-pressed="false">최근 변동</button><button id="t6" aria-pressed="false" hidden>달력</button><button id="t1" aria-pressed="false">지분 구조</button><button id="t2" aria-pressed="false">인물</button><button id="t5" aria-pressed="false" hidden>회사 찾기</button><button class="thm tm"><svg viewBox="0 0 24 24" aria-hidden="true"><path class="mo" d="M20 14.2A8.2 8.2 0 0 1 9.8 4a8.2 8.2 0 1 0 10.2 10.2z" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linejoin="round"/><g class="su" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"><circle cx="12" cy="12" r="4.2"/><path d="M12 2.5v2.2M12 19.3v2.2M2.5 12h2.2M19.3 12h2.2M5.3 5.3l1.5 1.5M17.2 17.2l1.5 1.5M5.3 18.7l1.5-1.5M17.2 6.8l1.5-1.5"/></g></svg><span></span></button></div><span class="m" id="info"></span><div id="sh"><div class="s"><svg class="mg" viewBox="0 0 20 20" aria-hidden="true"><circle cx="8.5" cy="8.5" r="6" fill="none" stroke="currentColor" stroke-width="1.7"/><path d="M13 13l5 5" stroke="currentColor" stroke-width="1.7"/></svg><input id="q" type="search" placeholder="회사나 사람 이름 검색" aria-label="회사나 사람 이름" autocomplete="off"><div id="sug"></div></div></div><button class="thm tp"><svg viewBox="0 0 24 24" aria-hidden="true"><path class="mo" d="M20 14.2A8.2 8.2 0 0 1 9.8 4a8.2 8.2 0 1 0 10.2 10.2z" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linejoin="round"/><g class="su" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"><circle cx="12" cy="12" r="4.2"/><path d="M12 2.5v2.2M12 19.3v2.2M2.5 12h2.2M19.3 12h2.2M5.3 5.3l1.5 1.5M17.2 17.2l1.5 1.5M5.3 18.7l1.5-1.5M17.2 6.8l1.5-1.5"/></g></svg></button></div></header>
<h2 id="pt" hidden></h2>
<div class="demo" id="demo" hidden>디자인 견본입니다. 회사, 인물, 숫자는 모두 지어낸 것입니다.</div>
<main id="hom"><div id="hb"><div id="hs"></div><div id="tl"></div></div></main>
<main id="day" hidden><div><div class="q4"><section class="pn kr" id="q-r"></section><section class="pn kn" id="q-n"></section><section class="pn kb" id="q-b"></section>
<section class="pn" id="mvs"><div class="hd"><h2>지분 변동</h2><div class="seg" id="seg"><button data-n="0" aria-pressed="false">오늘</button><button data-n="7" aria-pressed="true">1주일</button><button data-n="30" aria-pressed="false">한 달</button></div><label><input type="checkbox" id="srt"> 변동 큰 순</label></div><p class="m" id="cnt"></p><div id="mv"></div></section>
<section class="pn kd wd" id="q-d"></section></div><p class="m foot">전자공시시스템(DART)에 올라온 공시로 만들었고 평일 아침, 오후, 저녁에 새로 고칩니다. <span id="exn"></span></p></div></main>
<main id="map" hidden><div id="stage"><svg id="v" role="img" aria-label="지분 구조도"></svg>
<div class="bar"><button id="back" disabled>이전</button><select id="th" aria-label="표시할 지분율"><option value="-1">모든 지분</option><option value="1">1% 이상</option><option value="5" selected>5% 이상</option><option value="20">20% 이상</option><option value="50">50% 이상</option></select>
<select id="dp" aria-label="어디까지 볼지"><option value="0" selected>대주주만</option><option value="1">직접 연결</option><option value="2">한 다리 건너</option><option value="3">두 다리 건너</option></select><button id="grpb" class="on" hidden>그룹 보기</button><button id="png" aria-label="그림으로 저장">저장<svg class="ic" viewBox="0 0 16 16" aria-hidden="true"><path d="M8 2v8M4.5 7L8 10.5L11.5 7M2.5 13.5h11" fill="none" stroke="currentColor" stroke-width="1.6"/></svg></button></div>
<div class="leg" id="leg"></div><div class="zoom"><button id="zo" aria-label="축소">−</button><button id="zi" aria-label="확대">＋</button><button id="fit">맞춤</button></div></div><aside id="side"></aside></main>
<main id="grp" hidden></main>
<main id="ppl" hidden><div><button class="bk_" id="multi">인물 목록으로</button><p class="m">이름과 출생연월이 모두 같을 때만 한 사람으로 묶었습니다. 공시에 생년월일이 없으면 ‘동명이인 가능성’으로 따로 두었습니다. 기사에 쓰기 전 원문을 확인하세요.</p><div id="out" aria-live="polite"></div></div></main>
<main id="cal" hidden><div id="cl"><div class="ob"><div class="seg" id="cm"></div></div><div class="fk" id="ck"><span class="dp"><label><input type="checkbox" data-t="u" checked> <span>유증</span></label><button class="vv" aria-label="유증 종류 고르기" aria-expanded="false"><svg viewBox="0 0 12 12" aria-hidden="true"><path d="M2.5 4.5L6 8l3.5-3.5" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg></button><span class="mnu" hidden><label><input type="checkbox" data-u="h" checked> 주주배정</label><label><input type="checkbox" data-u="t" checked> 제3자배정</label><label><input type="checkbox" data-u="g" checked> 일반공모</label></span></span><span class="dp"><label><input type="checkbox" data-t="m" checked> <span>메자닌</span></label><button class="vv" aria-label="메자닌 종류 고르기" aria-expanded="false"><svg viewBox="0 0 12 12" aria-hidden="true"><path d="M2.5 4.5L6 8l3.5-3.5" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg></button><span class="mnu" hidden><label><input type="checkbox" data-u="CB" checked> CB</label><label><input type="checkbox" data-u="BW" checked> BW</label><label><input type="checkbox" data-u="EB" checked> EB</label></span></span><label><input type="checkbox" data-t="s"> 구주 매각 잔금</label><span class="xb" id="cx"><button class="xbt" aria-expanded="false"><span>특이 사항</span><svg viewBox="0 0 12 12" aria-hidden="true"><path d="M2.5 4.5L6 8l3.5-3.5" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg></button><span class="mnu" hidden><label><input type="checkbox" id="c3"> 3번 이상 연기</label><label><input type="checkbox" id="c5"> 마지노선 임박</label><label><input type="checkbox" id="c7"> 새로 나온 조달</label></span></span></div><p class="m" id="cn">공시에 적힌 예정일입니다. 또 미룰 수 있으니 그날 공시를 확인하세요.</p><div id="cg"></div></div><aside id="cd"></aside></main>
<main id="fnd" hidden><div><div class="ob"><div class="seg" id="fc"></div><select id="fso" aria-label="정렬"></select><span class="xb" id="fx"><button class="xbt" aria-expanded="false"><span>특이 사항</span><svg viewBox="0 0 12 12" aria-hidden="true"><path d="M2.5 4.5L6 8l3.5-3.5" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg></button><span class="mnu" hidden><label><input type="checkbox" data-w="l"> 납입일 연기</label><label><input type="checkbox" data-w="r"> 3년 이상 연속 적자</label><label><input type="checkbox" data-w="b"> 시총의 30% 넘게 조달</label></span></span></div><p class="m" id="fn"></p><div id="fo"></div></div></main>
<main id="ov" hidden><div><div class="pq" id="pq3"><div class="s" id="s2"><svg class="mg" viewBox="0 0 20 20" aria-hidden="true"><circle cx="8.5" cy="8.5" r="6" fill="none" stroke="currentColor" stroke-width="1.7"/><path d="M13 13l5 5" stroke="currentColor" stroke-width="1.7"/></svg><input id="q2" type="search" placeholder="회사나 사람 이름 검색" aria-label="회사나 사람 이름" autocomplete="off"></div></div><div class="ob" id="ovf"><div class="seg" id="os"><button data-k="a" aria-pressed="false">전체</button><button data-k="p" aria-pressed="true">확인된 인물</button><button data-k="n" aria-pressed="false">이름만 같은 인물</button><button data-k="c" aria-pressed="false">조합·법인</button><button data-k="b" aria-pressed="false">메자닌/증자 인수자</button><button data-k="m" aria-pressed="false">담보권자·전주</button></div>
<div class="seg" id="ovs"><button data-o="n" aria-pressed="true">새로 이름 올린 순</button><button data-o="c" aria-pressed="false">회사 많은 순</button></div><span class="sl2"><select id="of" aria-label="금융사 관련 기록" title="은행, 증권사, 저축은행 같은 금융사와 관련된 기록"><option value="1" selected>금융사 제외</option><option value="">금융사 포함</option></select><select id="oy" aria-label="기간"><option value="0">전체 기간</option><option value="10" selected>최근 10년</option><option value="3">최근 3년</option><option value="1">최근 1년</option></select></span></div><p class="m" id="on"></p><div id="ovl"></div><div id="ovg"></div></div></main>
<script id="d" type="application/json">__DATA__</script>
<script>
const D=JSON.parse(document.getElementById('d').textContent),$=i=>document.getElementById(i);
const E=s=>String(s??'').replace(/[&<>"']/g,c=>'&#'+c.charCodeAt(0)+';'),Q=s=>String(s).replace(/\s/g,'').toUpperCase();
// 원문 단추: DART 공시를 새 창으로 엶. 표에서는 '보기', 달력에서는 '원문'
const WB=(r,t='보기')=>/^\d{14}$/.test(r||'')?`<a class="wb" target="_blank" rel="noopener" href="https://dart.fss.or.kr/dsaf001/main.do?rcpNo=${r}" aria-label="공시 원문 보기, 새 창">${t}</a>`:'';
const L=r=>/^\d{14}$/.test(r)?` <a class="wb wi" target="_blank" rel="noopener" href="https://dart.fss.or.kr/dsaf001/main.do?rcpNo=${r}">원문</a>`:'';
const X=e=>L(e.r)+(e.x?` <a class="wb wi" target="_blank" rel="noopener" href="${E(e.x)}">${/kind\.krx\.co\.kr/.test(e.x)?'공시(KIND)':'보도·웹 자료'}</a>${/kind\.krx\.co\.kr/.test(e.x)?'':' (공시 미확인)'}`:'')+(e.ref?`<br>참고: ${P(e.ref[0])}, ${E(e.ref[1])} <a class="wb wi" target="_blank" rel="noopener" href="${E(e.ref[2])}">보도·웹 자료</a>`:'');
const PE=e=>e.pref?'우선주':(e.deal?'계약 ':e.pot?'전환 시 ':'')+(e.est||e.rc?'약 ':'')+(e.est?(+e.p.toFixed(1))+'%':P(e.p));
const J=a=>[...new Set(a)].filter(x=>x&&x!=='-').map(x=>E(x).replaceAll(' · ',', ')).join(', '),P=p=>p==null?'미기재':(+p.toFixed(2))+'%';
const G=new Map(D.nodes.map(n=>[n.id,{...n,i:[],o:[]}]));D.edges.forEach(e=>{G.get(e.s).o.push(e);G.get(e.t).i.push(e)});
const big=(a,b)=>(b.g?1:0)-(a.g?1:0)||(b.m?1:0)-(a.m?1:0)||(b.p??-1)-(a.p??-1),big2=(a,b)=>(b.p??-1)-(a.p??-1);G.forEach(n=>{n.i.sort(big);n.o.sort(big2)});
$('demo').hidden=!D.demo;$('exn').textContent=D.ver?D.ver+'입니다.':'';$('info').textContent=`${+D.date.slice(5,7)}월 ${+D.date.slice(8)}일 기준, 상장사 ${D.companies}곳`;
const dark={get matches(){return document.documentElement.dataset.t==='d'}};
// 구조도 칸은 [바탕, 테두리, 글자, 작은 글자]
const pal=()=>dark.matches?{bg:'#15171c',ink:'#fff',mut:'#b9c0ca',edge:'#a0a8b5',red:'#ff7d86',big:'#b5cdf8',sh:.5,f:['#2f62bd','#7fa6ee','#fff','#e3ecfd'],top:['#2f62bd','#7fa6ee','#fff','#e3ecfd'],sp:['#2b4272','#7fa6ee','#fff','#d5e1f7'],listed:['#69727f','#a3acb9','#fff','#f3f5f7'],corp:['#434854','#7b8290','#fff','#dde1e6'],fund:['#54447a','#9684c4','#fff','#e4dcf5'],person:['#275a80','#6ba3cc','#fff','#d6e8f5']}
:{bg:'#fff',ink:'#191f28',mut:'#5f6976',edge:'#7b838e',red:'#e42939',big:'#17386c',sh:.13,f:['#17386c','#17386c','#fff','#cdd8ea'],top:['#17386c','#17386c','#fff','#cdd8ea'],sp:['#e3e9f3','#8b9dbd','#191f28','#4a5a75'],listed:['#6c737d','#6c737d','#fff','#eceef0'],corp:['#e4e7eb','#e4e7eb','#191f28','#535d6a'],fund:['#e9e4f1','#e9e4f1','#191f28','#5d5470'],person:['#dce8f6','#dce8f6','#191f28','#48607d']};
// 그림자: 첫 화면 검색창과 같은 값(아래로 2, 번짐 8). 이름은 화면 안의 다른 id와 겹치면 안 됨
const SHD=(c,k)=>`<filter id="sf${k}" x="-10%" y="-30%" width="120%" height="170%"><feDropShadow dx="0" dy="2" stdDeviation="4" flood-color="#000" flood-opacity="${c.sh}"/></filter>`;
const KIND={listed:'상장사',corp:'그 외 법인',fund:'조합·펀드',person:'개인'},MK=n=>n.k==='listed'&&n.m||KIND[n.k];
const H=60,RY=82,RX=7,phone=()=>innerWidth<760;let W=210,CX=308,DPN=0,cur,rest=[],open=new Set,box,view;
function pick(n,up){const th=+$('th').value,a=n[up?'i':'o'];let r=a.filter(e=>th<0||(e.p??-1)>=th);if(up&&a.length&&(a[0].g||!r.length)&&!r.includes(a[0]))r=[a[0],...r];if(!up&&!r.length&&n.k==='person'&&n.id===cur)r=a;return r}
// 어디까지 볼지: 0 대주주만(위로는 최대주주를 끝까지, 아래로는 최대주주로 있는 상장사로 이어지는 줄만), 1 직접 연결, 2 한 다리 건너, 3 두 다리 건너
const dpS=()=>{$('th').disabled=!DPN;$('th').title=DPN?'':'대주주만 볼 때는 지분율로 거르지 않습니다'};dpS();
const LD=(id,v=new Set)=>{if(v.has(id))return false;v.add(id);const n=G.get(id);return n.k==='listed'||n.o.some(e=>e.g&&LD(e.t,v))};
const topOf=id=>{const e=G.get(id).i[0];return e&&e.g?e:null};
// 최대주주 측: 최대주주와 특관을 한 칸으로 묶어 두고, 누르면 펼침
const side_=id=>{const n=G.get(id),g=n.i[0];if(!g?.g)return null;const ms=n.i.filter(e=>e.m&&e.p>0),sum=D.meta[id]?.sum;return ms.length&&sum>(g.p??0)+.004?{g,ms,sum,key:'g:'+id}:null};
function layout(id){const only=!DPN,dep=DPN||1,pos=new Map,tree=new Map,root={id,ky:id,k:[],lv:0,ch:1};pos.set(id,root);
 for(const up of[true,false]){let lay=[root];for(let d=1;d<=(only&&!up?8:dep);d++){const nx=[];for(const n of lay){const kids=[],sd=up?side_(n.id):null,op=sd&&open.has(sd.key);let es=pick(G.get(n.id),up);if(sd)es=op?[sd.g,...sd.ms,...es.filter(e=>!e.g&&!e.m)]:es.filter(e=>!e.m||e.c);if(only)es=up?es.filter(e=>e.g||op&&e.m):G.get(n.id).o.filter(e=>e.g&&LD(e.t));for(const e of es){const o=up?e.s:e.t,rp=!up&&o!==id&&pos.get(o)?.lv<0,ky=rp?'r:'+n.id+o:o;if(rp||!pos.has(o)){const c={id:o,ky,rep:rp?1:0,k:[],lv:up?-d:d,ch:up&&n.ch&&e.g?1:0,gm:up&&e.m?1:0,grp:sd&&!op&&e.g?sd:null,par:n.id,pk:n.ky};pos.set(ky,c);kids.push([c,e])}}
  const key=n.id+up,cap=9;let show=kids;if(kids.length>cap&&!open.has(key)){show=kids.slice(0,cap-1);kids.slice(cap-1).forEach(([c])=>pos.delete(c.ky))}
  const arr=show.map(([c,e])=>{tree.set(e,up?[c.ky,n.ky]:[n.ky,c.ky]);if(!c.rep)nx.push(c);return c});if(show!==kids){const c={id:'+'+key,more:key,num:kids.length-show.length,k:[],lv:up?-d:d};pos.set(c.id,c);arr.push(c)}
  if(op){const c={id:'-'+sd.key,fold:sd.key,k:[],lv:-d};pos.set(c.id,c);arr.splice(arr.findLastIndex(x=>x.gm||x.id===sd.g.s)+1,0,c)}
  n[up?'u':'k2']=arr;if(n!==root)n.k=arr}lay=nx}}
 const hh=n=>n.h=Math.max(RY,n.k.reduce((s,c)=>s+hh(c),0));
 const put=(kids,y)=>{let t=y-kids.reduce((s,c)=>s+c.h,0)/2;for(const c of kids){c.x=c.lv*CX;c.y=t+c.h/2;t+=c.h;put(c.k,c.y)}};
 // 대주주만 볼 때 아래쪽: 한 곳으로만 이어지면 밑으로 쌓고, 갈라지면 오른쪽으로 폄
 const blk=n=>{const k=n.k,b=k.reduce((v,c)=>v+blk(c),0);if(k.length===1){n.ay=RY/2;return n.h=104+b}n.h=Math.max(RY,b);n.ay=n.h/2;return n.h},pl=(n,x,t)=>{n.x=x;n.y=t+n.ay;if(n.k.length===1)pl(n.k[0],x,t+104);else{let u=t+(n.h-n.k.reduce((v,c)=>v+c.h,0))/2;for(const c of n.k){pl(c,x+CX,u);u+=c.h}}};
 root.x=root.y=0;for(const s of['u','k2']){const a=root[s]||[];if(only&&s==='k2'){let t=-a.reduce((v,c)=>v+blk(c),0)/2;for(const c of a){pl(c,CX,t);t+=c.h}}else{a.forEach(hh);put(a,0)}}
 let t=[...pos.values()].filter(n=>n.ch).sort((a,b)=>a.lv-b.lv)[0];
 for(let e,k=0;t&&-t.lv>=dep&&k<20&&(e=topOf(t.id));k++){if(pos.has(e.s))break;const c={id:e.s,k:[],lv:t.lv-1,ch:1,par:t.id,x:t.x,y:t.y-104};c.ky=e.s;pos.set(e.s,c);tree.set(e,[e.s,t.ky]);t=c}
 const ex=D.edges.filter(e=>!tree.has(e)&&pos.has(e.s)&&pos.has(e.t)&&(+$('th').value<0||(e.p??-1)>=+$('th').value));return{pos,tree,ex}}
const wid=c=>/[\u1100-\uffff]/.test(c)?1:/[A-Z]/.test(c)?.74:.58;function cut(s,m){let w=0,o='';for(const c of s){w+=wid(c);if(w>m)return o+'…';o+=c}return o}
function tag(n){const c=pal(),sm=D.meta[n.par]?.sum,tp=topOf(n.par),t=n.par===cur?(!n.grp&&sm>(tp?.p??0)+.01?`최대주주, 특관 포함 ${P(sm)}`:'최대주주'):cut(G.get(n.par).n,phone()?5:6)+' 최대주주';let w=14;for(const h of t)w+=h===' '?4:wid(h)*11.6;const x=n.x-W/2+10,y=n.y-H/2-15;
 return `<text x="${n.x-W/2}" y="${n.y-H/2-7}" font-size="12" font-weight="700" fill="${c.big}" stroke="${c.bg}" stroke-width="4" paint-order="stroke">${E(t)}</text>`}
function draw(keep){$('grpb').hidden=!CN.has(cur);W=phone()?132:210;CX=phone()?166:308;const c=pal(),{pos,tree,ex}=layout(cur);rest=ex;const lines=[],labs=[],nodes=[];
 const lab=(x,y,t,col)=>labs.push(`<text x="${x}" y="${y}" text-anchor="middle" font-size="14" font-weight="700" fill="${col}" stroke="${c.bg}" stroke-width="5" paint-order="stroke" stroke-linejoin="round">${E(t)}</text>`);
 let x0=-W/2,x1=W/2,y0=-H,y1=H;const inb=new Map;     // 지분율은 그 주주(오른쪽은 그 회사) 칸 안에 적음. 위아래로 이어진 최대주주만 화살표 옆에 적음
 for(const[e,[ka,kb]]of tree){const a=pos.get(ka),b=pos.get(kb);if(!a||!b)continue;const col=e.g||e.m?c.big:c.edge,w=e.g?2.6:1.3,dash=!e.g&&e.k==='5'?'stroke-dasharray="2 5" stroke-linecap="round"':'';let d,lx,ly;
  if(a.x===b.x){const x=a.x+(phone()?W/2-9:W/3);d=`M${x} ${a.y+H/2}V${b.y-H/2-5}`;lx=x+(phone()?30:36);ly=(a.y+b.y)/2+4;x1=Math.max(x1,lx+30)}
  else{const p=a.x+W/2,q=b.x-W/2-(b.id===cur&&!b.rep?10:5),m=(a.x+b.x)/2;d=`M${p+(a.id===cur&&!a.rep?6:0)} ${a.y}H${m}V${b.y}H${q}`}
  lines.push([e.g?1:0,`<path d="${d}" fill="none" stroke="${col}" stroke-width="${w}" ${dash} marker-end="url(#${e.g?'b':'g'})"/>`]);const pt=a.grp&&e.g&&a.par===e.t?P(a.grp.sum):PE(e);if(a.x===b.x)lab(lx,ly,pt,e.g?c.big:c.ink);else inb.set(b.lv>0?b:a,[pt,e.g?c.big:c.ink])}
 const tz=t=>[...t].reduce((w,h)=>w+(h===' '?.28:h==='.'?.3:wid(h)),0),low=(n,g,S)=>{const v=inb.get(n);let t=n.rep?(v?'왼쪽에도 있음':'순환출자, 왼쪽에도 있음'):n.grp?`${v?'':'외 '}특관 ${n.grp.ms.length}명 펼치기`:v?MK(g)+(n.gm?', 특관':''):[MK(g),g.code].filter(Boolean).join(' ')+(n.gm?', 특관':'');const col=S[3];
  if(v&&tz(v[0])*14.5+tz(t)*12+6>W-6)t=n.grp?`특관 ${n.grp.ms.length}명`:n.gm?'특관':'';
  return `<text x="${n.x}" y="${n.y+19}" text-anchor="middle" font-size="${v?12:13}" ${n.grp?'font-weight="700"':''} fill="${col}">${v?`<tspan font-size="14.5" font-weight="700" fill="${S[2]}">${E(v[0])}</tspan>${t?`<tspan dx="6">${E(t)}</tspan>`:''}`:E(t)}</text>`};
 for(const n of pos.values()){x0=Math.min(x0,n.x-W/2);x1=Math.max(x1,n.x+W/2);y0=Math.min(y0,n.y-H/2);y1=Math.max(y1,n.y+H/2);
  if(n.more){nodes.push(`<g data-more="${E(n.more)}" tabindex="0" role="button" style="cursor:pointer"><rect x="${n.x-W/2}" y="${n.y-18}" width="${W}" height="36" rx="${RX}" fill="${c.bg}" stroke="${c.edge}" stroke-dasharray="4 4"/><text x="${n.x}" y="${n.y+5}" text-anchor="middle" font-size="14" fill="${c.mut}">${n.num}곳 더 보기</text></g>`);continue}
  if(n.fold){nodes.push(`<g data-fold="${E(n.fold)}" tabindex="0" role="button" style="cursor:pointer"><rect x="${n.x-W/2}" y="${n.y-15}" width="${W}" height="30" rx="${RX}" fill="${c.bg}" stroke="${c.edge}" stroke-dasharray="4 4"/><text x="${n.x}" y="${n.y+5}" text-anchor="middle" font-size="13" fill="${c.mut}">특관 접기</text></g>`);continue}
  const g=G.get(n.id),f=n.id===cur,T=n.ch&&!f,S=n.rep?[c.bg,c.red,c.ink,c.red]:f?c.f:T?c.top:n.gm?c.sp:c[g.k],[bg,bd,tx]=S;
  nodes.push(`<g ${n.grp?`data-more="${E(n.grp.key)}"`:`data-id="${E(n.id)}"`} tabindex="0" role="button" aria-label="${E(g.n)}${n.grp?` 외 특관 ${n.grp.ms.length}명, 눌러서 펼치기`:''}" style="cursor:pointer"><title>${E(g.n)}</title><rect x="${n.x-W/2}" y="${n.y-H/2}" width="${W}" height="${H}" rx="${RX}" fill="${bg}" stroke="${bd}" stroke-width="${n.rep?1.6:1}" ${n.rep?'stroke-dasharray="6 4"':'filter="url(#sfa)"'}/>${f?`<rect x="${n.x-W/2-5}" y="${n.y-H/2-5}" width="${W+10}" height="${H+10}" rx="${RX+4}" fill="none" stroke="${c.big}" stroke-width="1.6"/>`:''}<text x="${n.x}" y="${n.y-1}" text-anchor="middle" font-size="17" font-weight="700" fill="${tx}">${E(cut(g.n,phone()?6.9:11.2))}</text>${low(n,g,S)}${T?tag(n):''}</g>`)}
 const mk=(i,col)=>`<marker id="${i}" viewBox="0 0 8 8" refX="6" refY="4" markerWidth="11" markerHeight="11" markerUnits="userSpaceOnUse" orient="auto"><path d="M0 0L8 4L0 8z" fill="${col}"/></marker>`;
 $('v').innerHTML=`<defs>${SHD(c,"a")}${mk('g',c.edge)}${mk('b',c.big)}</defs>${lines.sort((a,b)=>a[0]-b[0]).map(l=>l[1]).join('')}${nodes.join('')}${labs.join('')}`;
 {const k=phone()?11:24;box=[x0-k,y0-24,x1-x0+2*k,y1-y0+48]}
 $('leg').innerHTML=`<span><i style="background:${c.top[0]};border-color:${c.top[1]};border-radius:3px"></i>최대주주</span><span><i style="background:${c.sp[0]};border-color:${c.sp[1]};border-radius:3px"></i>특관</span><span><i class="ln" style="border-top:3px solid ${c.big}"></i>최대주주 지분</span>`+Object.keys(KIND).map(k=>`<span><i style="background:${c[k][0]};border-color:${c[k][1]};border-radius:3px"></i>${KIND[k]}</span>`).join('')+`${[...pos.values()].some(n=>n.rep)?`<span><i style="background:none;border:1.5px dashed ${c.red}"></i>순환출자</span>`:''}<span><i class="ln" style="border-top-style:dotted;border-color:${c.edge}"></i>5% 보고</span>`;if(!keep)fit()}
const setV=()=>$('v').setAttribute('viewBox',view.join(' '));
function fit(){const st=$('stage'),top=phone()?document.querySelector('.bar').offsetHeight+18:Math.max(64,document.querySelector('.bar').offsetHeight+30),nar=innerWidth<=1120,bot=phone()?52:nar?Math.max(64,$('leg').offsetHeight+30):64;st.style.height=nar?Math.min(innerHeight*.88,Math.max(innerHeight*.64,box[3]*Math.max(.56,Math.min(innerWidth/box[2],1.15))+top+bot))+'px':'';const r=st.getBoundingClientRect(),ah=Math.max(120,r.height-top-bot),small=r.width<700;let s=Math.min(r.width/box[2],ah/box[3],1.15);const lo=phone()?.66:small?.56:.5;let mx=box[0]+box[2]/2,my=box[1]+box[3]/2;if(s<lo){s=lo;if(box[2]*s>r.width)mx=0;if(box[3]*s>ah)my=0}
 view=[mx-r.width/2/s,my-(top+ah/2)/s,r.width/s,r.height/s];setV()}
function zoom(f,px,py){const r=$('stage').getBoundingClientRect();px??=r.width/2;py??=r.height/2;const nw=view[2]/f;if(nw<r.width/3||nw>r.width*6)return;const ux=view[0]+px/r.width*view[2],uy=view[1]+py/r.height*view[3];view=[ux-(ux-view[0])/f,uy-(uy-view[1])/f,view[2]/f,view[3]/f];setV()}
const list=(a,up)=>a.map(e=>`<div class="r"><button data-id="${E(up?e.s:e.t)}">${E(G.get(up?e.s:e.t).n)}${up&&e.g?'<span class="tg">최대주주</span>':up&&e.m?'<span class="tg">특관</span>':''}</button><span>${PE(e)}</span><div class="m">${J([e.d,e.w])}${X(e)}${e.rc?`<br>신고 때는 ${P(e.rc)}였고, 그 뒤 늘어난 주식 수로 다시 계산한 값입니다.`:''}${e.all?`<br>전환사채 등까지 합치면 ${P(e.all)}`:''}${e.deal?'<br>최대주주 지분을 사기로 계약만 한 상태입니다.':e.pot?'<br>지금은 주식이 아니라 전환사채 등으로 갖고 있습니다.':''}${e.f5?`<br>5% 보고 합산 ${P(e.f5[0])}, ${E(e.f5[1])}${L(e.f5[2])}`:''}</div></div>`).join('');
// ---- 시총: 공공데이터포털 종가. 최근 1년 메자닌/증자 결정 금액을 시총과 견줌 ----
const CP=D.cap?.v||{},WN=t=>{const a=/(?:([\d,.]+)조)?\s*(?:([\d,.]+)억)?(?:원)?\s*(?:([\d,.]+)만)?/.exec(t||'')||[],f=x=>+(x||'0').replace(/,/g,'');return f(a[1])*1e4+f(a[2])+f(a[3])/1e4},WT=v=>v>=1e4?`${Math.floor(v/1e4)}조${v%1e4>=1?' '+Math.round(v%1e4).toLocaleString():''}${v%1e4>=1?'억':''}원`:`${Math.round(v).toLocaleString()}억원`,CD=D.cap?.d?(([y,m,d])=>`${+m}.${+d}`)(D.cap.d.split('-')):'';
const Y1=(d=>{d.setFullYear(d.getFullYear()-1);return d.toISOString().slice(0,10)})(new Date(D.date+'T00:00:00Z')),RZ=id=>{const a=(D.cb?.[id]||[]).filter(c=>c.d>=Y1&&WN(c.t)),v=a.reduce((x,c)=>x+WN(c.t),0);return{n:a.length,v,p:CP[id]?v/CP[id]*100:null}};
function side(){const n=G.get(cur),co=D.meta[cur],cyc=[...n.i,...n.o].filter(e=>e.c).length;let h=`<h2>${E(n.n)}<span class="cd">(${n.k==='listed'?[n.m||'상장사',n.code].filter(Boolean).map(E).join(' '):{corp:'법인',fund:/조합/.test(n.n)?'조합':'펀드',person:'개인'}[n.k]})</span></h2>`;const xs=[...rest].sort(big2);
 if(CP[cur])h+=`<div class="cap"><b>시총 ${WT(CP[cur])}</b> <span class="m">(${CD} 기준)</span></div>`;
 if(co?.late||co?.loss){const L_=co.loss,am=(k,t)=>L_[k]?.map?`<br>${t} ${L_[k].map(E).join(', ')}`:'';
  h+=`<div class="note">${(co.late||[]).map(k=>`<div class="wt"><b>${E(k.y)} 납입일 ${k.n}번 연기${k.off?' 뒤 철회':''}</b><div class="m">처음 ${E(k.a)}, ${k.off?'마지막':k.wait?'지금':'마지막'} ${E(k.b)}${L(k.no)}</div></div>`).join('')}${L_?`<div class="wt"><b>${(n=>L_.op&&L_.net?n.op===n.net?n.op+'년 연속 영업적자와 순손실':`${n.op}년 연속 영업적자, ${n.net}년 연속 순손실`:L_.op?n.op+'년 연속 영업적자':n.net+'년 연속 순손실')(L_.n||{op:3,net:3})}</b><div class="m">${L_.y-2}~${L_.y}년 사업보고서, ${L_.own?'별도':'연결'} 기준${am('op','영업손실')}${am('net','순손실')}</div></div>`:''}</div>`}
 const cv=co?.cvt||[],dl=cv.filter(k=>k[3]==='deal'),cx=cv.filter(k=>k[3]!=='deal');
 if(dl.length)h+=`<div class="note"><b>최대주주가 바뀔 예정</b><br>최대주주 지분을 사기로 계약한 곳입니다. 잔금을 치르기 전이라 지금 지분에는 넣지 않았습니다.${dl.map(k=>`<br>${E(k[0])} ${P(k[1])} (${E(k[2])} 보고)`).join('')}</div>`;
 if(co?.chk?.length)h+=`<div class="note"><b>최대주주 확인 필요</b><br>5% 보고에서 최대주주 측보다 많은 주식을 신고한 곳이 있습니다.${co.chk.map(k=>`<br>${E(k[0])} ${P(k[1])} (${E(k[2])})`).join('')}</div>`;
 const main=topOf(cur),sd=side_(cur);if(main)h+=`<p class="big">최대주주<br><b>${E(G.get(main.s).n)}</b> <span class="nb">${sd?`외 특관 ${sd.ms.length}명 <strong>${P(sd.sum)}</strong>`:PE(main)}</span></p>${sd?`<div>${E(G.get(main.s).n)} 본인 ${PE(main)}</div>`:''}${co?.side?.all?`<div class="m">전환사채 등까지 합치면 ${P(co.side.all)} (${E(co.side.ad)} 5% 보고)${L(co.side.an)}</div>`:''}`;
 const ch=[],sn=new Set([cur]);for(let e=main;e&&!sn.has(e.s);e=topOf(e.s)){ch.push(e);sn.add(e.s)}
 if(ch.length>1)h+=`<h3>맨 위까지 따라가기</h3>`+ch.map((e,i)=>`<div class="r"><button data-id="${E(e.s)}">${i+1}. ${E(G.get(e.s).n)}</button><span>${PE(e)}</span><div class="m">${E(G.get(e.t).n)}의 최대주주${X(e)}</div></div>`).join('')+(G.get(ch.at(-1).s).k==='person'?'':'<p class="m">그 위 주주는 수집된 자료에 없습니다. 확인이 필요합니다.</p>');
 if(co?.old?.length)h+=`<details class="note"><summary>계산에서 뺀 옛 신고 ${co.old.length}건</summary><div class="m">그 뒤 최대주주가 바뀌었거나 지분 합계가 100%를 넘어, 이미 팔았거나 비율이 줄어든 것으로 보고 그림에서 뺐습니다. 지금 지분은 확인이 필요합니다.</div>${co.old.map(k=>`<div>${E(k[0])} ${P(k[1])} <span class="m">(${E(k[2])} 기준)</span>${L(k[3])}</div>`).join('')}</details>`;
 if(co?.ex?.length)h+=`<div class="note"><b>최근 공시로 바뀐 주주</b>${co.ex.map(k=>`<br>${E(k[0])} ${P(k[1])}에서 ${P(k[2])}로 (${E(k[3])})${L(k[4])}`).join('')}</div>`;
 if(cx.length)h+=`<div class="note"><b>주식으로 바꾸면 최대주주보다 많아지는 곳</b><br>전환사채 같은 채권을 가진 곳입니다. 보고 뒤에 갚거나 팔았을 수 있습니다.${cx.map(k=>`<br>${E(k[0])} ${P(k[1])} (${E(k[2])} 보고${k[3]?', 지금 주식은 '+P(k[3]):''})`).join('')}</div>`;
 if(n.q)h+=`<div class="note"><b>동일인 확인 필요</b><br>${E(n.q)}</div>`;
 if(cyc)h+=`<p class="warn">순환·상호출자 고리에 들어 있습니다.</p>`;
 if(xs.length)h+=`<details class="note"><summary>그림에서 뺀 서로의 지분 ${xs.length}건</summary><div class="m">그림에 나온 회사끼리 갖고 있는 지분입니다. 선이 겹쳐 읽기 어려워 표로 옮겼습니다.</div>${xs.map(e=>`<div class="r"><b>${E(G.get(e.s).n)}</b><span>${PE(e)}</span><div class="m">${E(G.get(e.t).n)} 지분${X(e)}</div></div>`).join('')}</details>`;
 if(n.i.length)h+=`<h3>주주 ${n.i.length}</h3>`+(sd?`<details class="sd"><summary><span>${E(G.get(main.s).n)} 외 특관 ${sd.ms.length}명</span><b>${P(sd.sum)}</b></summary>${list([main,...sd.ms],1)}</details>`+list(n.i.filter(e=>e!==main&&!sd.ms.includes(e)),1):list(n.i,1));if(n.o.length)h+=`<h3>${n.k==='person'?'보유 지분':'출자한 곳'} ${n.o.length}</h3>`+list(n.o,0);
 const cb=D.cb?.[cur];if(cb){const one=c=>`<div class="r"><b>${E(c.y)}</b><span>${E(c.t)}</span><div class="m">${E(c.d)} 결정${c.pay?', 납입 예정 '+E(c.pay):''}${c.lt?` (${c.lt}번 연기)`:''}${c.fx?', '+E(c.fx)+' 정정본':''}${L(c.no)}${c.ask?'<br><b style="color:var(--up)">철회·취소 언급 있음, 확인 필요</b>':''}${c.w.slice(0,20).map(w=>`<br><button data-p="${E(w[0])}" style="font-weight:600">${E(w[0])}</button> ${J([w[1],w[2]])}`).join('')}${c.w.length>20?`<br>외 ${c.w.length-20}곳`:''}</div></div>`;
  h+=`<h3>메자닌/증자 인수자 ${cb.length}건</h3><p class="m" style="margin:0 0 6px">발행 결정 공시 기준입니다. 실제 납입 여부는 따로 확인하세요.</p>`+cb.slice(0,4).map(one).join('')+(cb.length>4?`<details><summary>${cb.length-4}건 더 보기</summary>${cb.slice(4).map(one).join('')}</details>`:'')}
 if(co?.shared?.length)h+=`<h3>임원이 겹치는 회사</h3>`+co.shared.map(s=>`<div class="r"><button data-id="${E(s.id)}">${E(s.n)}</button><span></span><div class="m">${s.who.map(E).join(', ')}</div></div>`).join('');
 if(co)h+=`<p><button class="lnk" data-co="${E(n.n)}">이 회사 임원 보기</button></p>`;else if(n.k!=='person')h+=`<p class="m">${[...n.i,...n.o].some(e=>e.add)?'이 회사는 공시와 보도로 일부 관계만 보완했습니다. 빠진 주주나 출자가 있을 수 있습니다.':'이 법인의 주주와 출자 현황은 따로 수집하지 않았습니다. 수집한 회사의 공시에 나온 관계만 보입니다.'}</p>`;
 if(n.k==='person'){const at=n.id.split('@')[1],same=D.people.filter(p=>Q(p.name)===Q(n.n)),mine=same.filter(p=>p.birth?n.id.endsWith(':'+p.birth):at&&[...p.jobs,...(p.roles||[])].some(j=>Q(j.co+(j.role||'')).includes(Q(at)))),rs=mine.flatMap(p=>[...(p.roles||[]),...p.jobs.map(j=>({co:j.co,role:j.pos,detail:j.duty,from:j.from,no:j.no,job:1}))]);
  if(rs.length)h+=`<h3>맡은 역할 ${rs.length}</h3>`+rs.slice(0,12).map(j=>`<div class="r"><b>${E(j.role)}</b><span></span><div class="m">${J([j.co,j.detail,j.job?j.from:(j.to||j.from)+' '+(j.src||'5% 보고')])}${L(j.no)}</div></div>`).join('');
  if(same.length)h+=`<p><button class="lnk" data-p="${E(n.n)}">이 이름의 기록 모두 보기</button></p>`}
 $('side').innerHTML=h;$('side').scrollTop=0}
let DPU=0;
function go(id,d){if(!G.has(id))return;if(d!=null)DPN=d;else if(TB===2||TB===3)DPN=3;else if(TB!==1&&TB!==4)DPN=DPU;$('dp').value=DPN;dpS();$('q').value='';cur=id;open.clear();tab(1);draw();side()}
const SB=$('q').parentElement,SH=SB.parentElement;let TB=null;
// 뒤로가기: 화면이 바뀔 때마다 브라우저 방문 기록을 남김. 떠나는 화면의 스크롤 자리도 적어 둠
let HS=null,HY=null,HQ=0,GI=null,PA=['',0];const PN={0:'day',2:'ppl',3:'ov',4:'grp',5:'fnd',6:'cal'},HK=h=>h&&[h.t,h.a,h.b].join('|'),
HN=()=>({t:TB,a:TB===1?cur:TB===4?GI:TB===2?PA[0]:'',b:TB===2?+!!PA[1]:'',d:TB===1?DPN:undefined}),HW=(h,p)=>{try{history[p?'pushState':'replaceState'](h,'')}catch{}},
HV=()=>{HQ=0;const h=HN();if(!HS){h.n=history.state?.n||0;HW(h);HS=h}else if(HK(h)!==HK(HS)){HW({...HS,...HY},0);h.n=HS.n+1;HW(h,1);HS=h;scrollTo(0,0)}HY=null;$('back').disabled=!HS.n};
try{history.scrollRestoration='manual'}catch{}
addEventListener('popstate',e=>{const h=e.state;if(!h||h.t==null)return;HS=h;const t=h.t;if(t===1&&G.has(h.a))go(h.a,h.d??DPU);else if(t===2)people(h.a,h.b);else if(t===4&&G.has(h.a))grpOpen(h.a);else{tab(t);if(t===3&&!$('ovl').innerHTML)ov();if(t===5&&!$('fo').innerHTML)fnd();if(t===6&&!$('cg').innerHTML)cal()}HS=h;scrollTo(0,h.y||0);if(PN[t])$(PN[t]).scrollTop=h.s||0});
function tab(k){if(!HQ){HQ=1;if(TB!=null)HY={y:scrollY,s:PN[TB]?$(PN[TB]).scrollTop:0};queueMicrotask(HV)}TB=k;$('pt').textContent={0:'최근 변동',1:'지분 구조',2:'인물',3:'인물',4:'지분 구조',5:'회사 찾기',6:'달력'}[k]||'';$('pt').hidden=k===7;(k===7?$('hs'):SH).appendChild(SB);$('hom').hidden=k!==7;$('sh').hidden=k===7;$('day').hidden=k!==0;$('map').hidden=k!==1;$('ppl').hidden=k!==2;$('ov').hidden=k!==3;$('grp').hidden=k!==4;$('fnd').hidden=k!==5;$('cal').hidden=k!==6;$('t6').setAttribute('aria-pressed',k===6);$('t5').setAttribute('aria-pressed',k===5);$('t0').setAttribute('aria-pressed',k===0);$('t1').setAttribute('aria-pressed',k===1||k===4);$('t2').setAttribute('aria-pressed',k===2||k===3)}
// ---- 그룹 보기: 서로 지분이 돌고 도는 회사들만 모아 고리와 막대로 ----
const CN=new Map;D.edges.forEach(e=>{if(e.c)for(const[a,b]of[[e.s,e.t],[e.t,e.s]]){if(!CN.has(a))CN.set(a,new Set);CN.get(a).add(b)}});
let gs=null,gbox,GR;const gO={c:0,t:0,k:0};   // 그룹 보기 표시: c 최근 지분 변동, t 가장 얇은 곳, k 가장 두꺼운 곳
const real=e=>e.p>0&&!e.pot&&!e.pref;
function chgOf(e){const a=T.l.filter(f=>f.i===e.t&&NK(f.w)===NK(G.get(e.s).n));if(!a.length)return null;const z=a.at(-1),d=z.b==null?null:a[0].v-z.b;return d!=null&&Math.abs(d)<.01?null:{d,f:a[0],b:z.b,t:d==null?'새로 보고':`${+Math.abs(d).toFixed(2)}%p ${d>0?'늘어남':'줄어듦'}`}}
function group(id){const S=new Set([id]),q=[id];while(q.length)for(const x of CN.get(q.pop()))if(!S.has(x)){S.add(x);q.push(x)}
 const M=[...S].sort(),es=D.edges.filter(e=>S.has(e.s)&&S.has(e.t));let loop=[],lo=-1,left=2e5;
 for(const ok of[e=>real(e)&&e.p>=1,()=>1]){const nx=new Map(M.map(m=>[m,es.filter(e=>e.s===m&&ok(e))]));
  const dfs=(st,path,seen,mn)=>{for(const e of nx.get(path.at(-1))){if(left--<0)return;const m=Math.min(mn,e.p??0);if(e.t===st){if(path.length>loop.length||path.length===loop.length&&m>lo){loop=[...path];lo=m}}else if(path.length<10&&!seen.has(e.t)&&e.t>st){seen.add(e.t);path.push(e.t);dfs(st,path,seen,m);path.pop();seen.delete(e.t)}}};
  for(const m of M)dfs(m,[m],new Set([m]),1e9);if(loop.length)break}
 const own=M.map(m=>[m,topOf(m)]).filter(([m,e])=>e&&!S.has(e.s)).map(([m,e])=>({m,e,sd:side_(m),on:loop.includes(m)})).sort((a,b)=>b.on-a.on||(b.e.p??0)-(a.e.p??0));
 const k=loop.indexOf((own.find(o=>o.on)||{m:id}).m);if(k>0)loop=[...loop.slice(k),...loop.slice(0,k)];
 return{M,es,loop,own,nx:e=>{const i=loop.indexOf(e.s);return i>=0&&loop[(i+1)%loop.length]===e.t}}}
function ringLay(g){const N=g.loop.length,R=N>2?Math.max(118,92/Math.sin(Math.PI/N)):104,P=new Map,rd=a=>a*Math.PI/180;
 g.loop.forEach((id,i)=>{const a=rd(-90+360/N*i);P.set(id,{id,x:R*Math.cos(a),y:R*Math.sin(a),r:40,w:48,h:24,on:1})});
 const segs=[],near=(p,a,b)=>{const dx=b.x-a.x,dy=b.y-a.y,t=Math.max(0,Math.min(1,((p.x-a.x)*dx+(p.y-a.y)*dy)/(dx*dx+dy*dy||1)));return Math.hypot(p.x-a.x-t*dx,p.y-a.y-t*dy)},ccw=(a,b,c)=>(b.x-a.x)*(c.y-a.y)-(b.y-a.y)*(c.x-a.x),X=(a,b,c,d)=>ccw(a,b,c)*ccw(a,b,d)<0&&ccw(c,d,a)*ccw(c,d,b)<0;
 const put=(id,o,nb)=>{let best=null,bc=1e9;const V=[...P.values()],bx=[Math.min(...V.map(v=>v.x-v.r)),Math.max(...V.map(v=>v.x+v.r)),Math.min(...V.map(v=>v.y-v.r)),Math.max(...V.map(v=>v.y+v.r))];
  for(const q of[80,104,122,140,170,215,270,330])for(let a=0;a<360;a+=15){const p={...o,id,x:(R+q)*Math.cos(rd(a)),y:(R+q)*Math.sin(rd(a))};if(V.some(v=>Math.hypot(v.x-p.x,v.y-p.y)<v.r+p.r+24)||o.own&&(n=>{const dx=n.x-p.x,dy=n.y-p.y,l=Math.hypot(dx,dy);return l-n.r-Math.min(50*l/Math.abs(dx||1e-6),22*l/Math.abs(dy||1e-6))<66})(nb[0])||segs.some(([u,w])=>near(p,u,w)<p.r+6))continue;
   let c=1.2*(Math.max(0,bx[0]-p.x+p.r)+Math.max(0,p.x+p.r-bx[1]))+.5*(Math.max(0,bx[2]-p.y+p.r)+Math.max(0,p.y+p.r-bx[3]));for(const n of nb){c+=Math.hypot(n.x-p.x,n.y-p.y)/nb.length;for(const v of V)if(v!==n&&near(v,p,n)<v.r+8)c+=260;for(const[u,w]of segs)if(u!==n&&w!==n&&X(p,n,u,w))c+=70}if(c<bc){bc=c;best=p}}
  if(!best){best={...o,id,x:R+320,y:P.size*70-200}}P.set(id,best);nb.forEach(n=>segs.push([best,n]))};
 const rest_=g.M.filter(m=>!P.has(m)),nbs=m=>[...new Set(g.es.filter(e=>e.s===m||e.t===m).map(e=>e.s===m?e.t:e.s))].filter(x=>P.has(x)).map(x=>P.get(x));
 while(rest_.length){rest_.sort((a,b)=>nbs(b).length-nbs(a).length);const m=rest_.shift();put(m,{r:36,w:40,h:20},nbs(m))}
 for(const o of g.own.filter(o=>o.on).slice(0,2))put('o:'+o.m,{r:46,w:45,h:20,own:o},[P.get(o.m)]);return{P,R}}
function ringSvg(){const g=GR,{P:O,R}=g.lay,N=g.loop.length,c=pal(),blue=dark.matches?'#7fb3ff':'#2272eb',gray=dark.matches?'#7b8290':'#c5cad1',up=dark.matches?'#ff7d86':'#e42939',dn=dark.matches?'#7fb3ff':'#2272eb';
 const bz=[...O.values()].map(p=>({x:p.x-p.w,y:p.y-p.h,w:2*p.w,h:2*p.h})),inR=(p,x,y,k)=>Math.abs(x-p.x)<p.w+k&&Math.abs(y-p.y)<p.h+k,edge=(p,dx,dy,k)=>{const l=Math.hypot(dx,dy)||1,t=Math.min(p.w/Math.abs(dx/l||1e-6),p.h/Math.abs(dy/l||1e-6))+k;return[p.x+dx/l*t,p.y+dy/l*t]},hit=b=>bz.some(z=>z.c?Math.hypot(Math.max(b.x-z.c.x,0,z.c.x-b.x-b.w),Math.max(b.y-z.c.y,0,z.c.y-b.y-b.h))<z.c.r+2:b.x<z.x+z.w&&z.x<b.x+b.w&&b.y<z.y+z.h&&z.y<b.y+b.h);
 let Ls='',T_='',Ns='',x0=1e9,x1=-1e9,y0=1e9,y1=-1e9;const grow=(x,y)=>{x0=Math.min(x0,x);x1=Math.max(x1,x);y0=Math.min(y0,y);y1=Math.max(y1,y)};bz.forEach(b=>{grow(b.x,b.y);grow(b.x+b.w,b.y+b.h)});
 const tw=(t,z)=>[...t].reduce((a,h)=>a+(h===' '?.28:h==='.'?.3:wid(h))*z,0),on=e=>gs?e.s===gs||e.t===gs:g.nx(e),lp=g.es.filter(g.nx).filter(real).sort((a,b)=>a.p-b.p),thin=gO.t&&lp.length>1?lp[0]:null,thick=gO.k&&lp.length>1?lp.at(-1):null;
 const label=(at,rows,col,st,dry)=>{const w=Math.max(st?90:0,Math.max(...rows.map((t,i)=>tw(i?t[0]:t,i?11.5:14)))+(st?14:4)),h=(st?9:2)+15*rows.length+1;let p=null;for(const k of[0,10,20,30,42,56]){for(const t of[.5,.44,.56,.38,.62,.3,.7]){const q=at(t),l=Math.hypot(...q)||1;q[0]+=q[0]/l*k;q[1]+=q[1]/l*k;if(!hit({x:q[0]-w/2,y:q[1]-h/2,w,h})){p=q;break}}if(p)break}p??=at(.5);const[x,y]=p;const zb={x:x-w/2,y:y-h/2,w,h};bz.push(zb);if(dry)return zb;grow(x-w/2,y);grow(x+w/2,y);
  T_+=`<rect x="${x-w/2}" y="${y-h/2}" width="${w}" height="${h}" rx="${st?RX:0}" fill="${c.bg}" ${st?`stroke="${c.big}" stroke-width="1.5"`:''}/>`+rows.map((t,i)=>`<text x="${x}" y="${y-h/2+(st?17:13)+15*i}" text-anchor="middle" font-size="${i?11.5:14}" font-weight="700" fill="${i?t[1]:col}">${E(i?t[0]:t)}</text>`).join('')};
 const line=(d,col,w,m)=>`<path d="${d}" fill="none" stroke="${col}" stroke-width="${w}" marker-end="url(#${m})"/>`,done=[];
 for(const e of[...g.es].sort((a,b)=>on(a)-on(b)||(a.p??0)-(b.p??0))){const o=on(e),A=O.get(e.s),Z=O.get(e.t),col=!o?gray:!gs||e.s===gs?c.big:blue,w=o?1.8+(e.p||0)/17:1.3,mk=!o?'kg':!gs||e.s===gs?'kb':'kh';let d,at;
  if(g.nx(e)){const i=g.loop.indexOf(e.s),z=360/N,q=a=>[R*Math.cos(a*Math.PI/180),R*Math.sin(a*Math.PI/180)];let a0=-90+z*i,a1=a0+z;while(inR(A,...q(a0),3))a0+=.5;while(inR(Z,...q(a1),3))a1-=.5;a1-=(11/R)*57.3;d=`M${q(a0)}A${R} ${R} 0 0 1 ${q(a1)}`;at=t=>q(a0+(a1-a0)*t);const[x,y]=q(a1+(6/R)*57.3);if(o)bz.push({c:{x,y,r:7},x,y,w:0,h:0})}
  else{const dx=Z.x-A.x,dy=Z.y-A.y,l=Math.hypot(dx,dy),rev=g.es.some(f=>f.s===e.t&&f.t===e.s&&!g.nx(f)),mid=k=>[(A.x+Z.x)/2+dy/l*k,(A.y+Z.y)/2-dx/l*k],ks=rev?[13,34,58,84,112,-34,-58,-84,-112]:[0,28,-28,52,-52,80,-80,112,-112];let best;
   const B=(m,t)=>[(1-t)**2*A.x+2*t*(1-t)*m[0]+t*t*Z.x,(1-t)**2*A.y+2*t*(1-t)*m[1]+t*t*Z.y],bad=k=>{const m=mid(k);let b=0;for(let t=.05;t<1;t+=.05){const[x,y]=B(m,t);for(const v of O.values())if(v!==A&&v!==Z&&inR(v,x,y,6))b++;if(!gs&&Math.abs(x)<40&&Math.abs(y)<24)b+=.5}return b};best=ks.map(k=>[bad(k),k]).sort((a,b)=>a[0]-b[0]||Math.abs(a[1])-Math.abs(b[1]))[0][1];
   const m=mid(best),ct=(p,k)=>edge(p,m[0]-p.x,m[1]-p.y,k);d=`M${ct(A,3)}Q${m} ${ct(Z,15)}`;at=t=>B(m,t);grow(...B(m,.5))}
  Ls+=line(d,col,w,mk);const h=gO.c?chgOf(e):null;if(o||h||e===thin||e===thick)done.push([e,at,o?col:c.mut,h])}
 const late=[];for(const[e,at,col,h]of done){const rows=[PE(e)];if(e===thin)rows.push(['가장 얇은 곳',c.ink]);if(e===thick)rows.push(['가장 두꺼운 곳',c.ink]);if(h)rows.push([h.t,h.d<0?dn:up]);if(rows.length>1)late.push([at,rows,col,on(e)?label(at,[rows[0]],col,false,1):null]);else label(at,rows,col,false)}
 const near=i=>gs?i===gs||g.es.some(e=>on(e)&&(e.s===i||e.t===i)):O.get(i).on;
 for(const p of O.values()){if(p.own){const{e,m,sd}=p.own,Z=O.get(m),dx=Z.x-p.x,dy=Z.y-p.y,l=Math.hypot(dx,dy),k=Math.min(45/Math.abs(dx||1e-6),20/Math.abs(dy||1e-6)),a=[p.x+dx*k,p.y+dy*k],b=edge(Z,-dx,-dy,15),dim=gs&&gs!==m,h=G.get(e.s);Ls+=line(`M${a}L${b}`,dim?gray:c.big,dim?1.3:3,dim?'kg':'kb');if(!dim)label(t=>[a[0]+(b[0]-a[0])*t,a[1]+(b[1]-a[1])*t],[sd?P(sd.sum):PE(e)],c.big,'');
   Ns+=`<g data-go="${E(e.s)}" tabindex="0" role="button" aria-label="${E(h.n)}"><title>${E(h.n)}</title><rect x="${p.x-45}" y="${p.y-20}" width="90" height="40" rx="${RX}" fill="${c.bg}" filter="url(#sfb)" stroke="${dim?c.edge:c.big}" stroke-width="1.5"/><text x="${p.x}" y="${p.y-3}" text-anchor="middle" font-size="14" font-weight="700" fill="${c.ink}">${E(cut(h.n,5.8))}</text><text x="${p.x}" y="${p.y+12}" text-anchor="middle" font-size="11.5" fill="${c.mut}">${sd?'외 특관 '+sd.ms.length+'명':'최대주주'}</text></g>`;continue}
  const f=p.id===gs,n=G.get(p.id).n,z=p.on?15:12.5,s_=p.on?12.5:11,mx=2*p.w-12;let t=[n],fs=z;if(tw(n,z)>mx){fs=s_;if(tw(n,s_)>mx){const lim=(mx-6)/s_,sp=n.indexOf(' ');let i=sp>0&&tw(n.slice(0,sp),1)<=lim?sp:0;if(!i){const half=tw(n,1)/2;for(let a=0;i<n.length&&a+wid(n[i])<=Math.min(lim,half+.6);i++)a+=wid(n[i])}t=[n.slice(0,i),cut(n.slice(i).trim(),lim)]}}
  Ns+=`<g data-n="${E(p.id)}" tabindex="0" role="button" aria-label="${E(n)}"><title>${E(n)}</title><rect x="${p.x-p.w}" y="${p.y-p.h}" width="${2*p.w}" height="${2*p.h}" rx="${RX}" fill="${near(p.id)?c.top[0]:c.corp[0]}" filter="url(#sfb)"/>${f?`<rect x="${p.x-p.w-4}" y="${p.y-p.h-4}" width="${2*p.w+8}" height="${2*p.h+8}" rx="${RX+3}" fill="none" stroke="${c.big}" stroke-width="1.6"/>`:''}${t.map((x,i)=>`<text x="${p.x}" y="${p.y+fs*.36+(t.length>1?(i?.62:-.62)*fs:0)}" text-anchor="middle" font-size="${fs}" font-weight="700" fill="${near(p.id)?c.top[2]:c.corp[2]}">${E(x)}</text>`).join('')}</g>`}
 for(const[at,rows,col,z]of late){if(z)bz.splice(bz.indexOf(z),1);label(at,rows,col,true)}
 const mk=(i,col)=>`<marker id="${i}" viewBox="0 0 10 10" refX="1" refY="5" markerWidth="13" markerHeight="13" markerUnits="userSpaceOnUse" orient="auto"><path d="M0 0L10 5L0 10z" fill="${col}"/></marker>`;
 const mid=gs?'':`<text x="0" y="-5" text-anchor="middle" font-size="13" fill="${c.mut}" stroke="${c.bg}" stroke-width="5" paint-order="stroke">${N}개 회사가</text><text x="0" y="14" text-anchor="middle" font-size="15" font-weight="700" fill="${c.red}" stroke="${c.bg}" stroke-width="5" paint-order="stroke">${N>2?'순환출자':'상호출자'}</text>`;
 gbox=[x0-12,y0-12,x1-x0+24,y1-y0+24];if(ringSvg.t)return'';const fb=g.fb||gbox;return`<svg id="gv" role="img" aria-label="서로 얽힌 지분 고리" viewBox="${fb.join(' ')}" style="max-width:${Math.round(fb[2]*(phone()?1.15:1.7))}px;margin:auto"><defs>${SHD(c,"b")}${mk('kg',gray)}${mk('kb',c.big)}${mk('kh',blue)}</defs>${Ls}${mid}${Ns}${T_}</svg>`}
const ringFix=()=>{const k={...gO},g0=gs;let b=[1e9,1e9,-1e9,-1e9];ringSvg.t=1;try{for(const n of[null,...(GR.M.length<41?GR.M:[])])for(let i=0;i<(n?2:8);i++){gs=n;gO.c=n?i:i&1;gO.t=n?i:i>>1&1;gO.k=n?i:i>>2&1;ringSvg();b=[Math.min(b[0],gbox[0]),Math.min(b[1],gbox[1]),Math.max(b[2],gbox[0]+gbox[2]),Math.max(b[3],gbox[1]+gbox[3])]}}finally{ringSvg.t=0;Object.assign(gO,k);gs=g0}GR.fb=[b[0],b[1],b[2]-b[0],b[3]-b[1]]};
function grpDraw(){if(!GR.fb)ringFix();$('gring').innerHTML=ringSvg();$('gtip').innerHTML=gs?`<b>${E(G.get(gs).n)}</b> 기준입니다. 남색은 이 회사가 가진 지분, 밝은 파랑은 이 회사 지분을 가진 곳입니다. <button class="lnk" data-id="${E(gs)}" style="padding:0">구조도 보기</button>`:'선이 굵을수록 지분이 많습니다. 회색은 고리 밖에서 서로 가진 지분입니다. 회사를 누르면 숫자가 나옵니다.'}
function grpOpen(id){GI=id;gO.c=gO.t=gO.k=0;const g=GR=group(id);g.lay=ringLay(g);gs=null;const nm=i=>G.get(i).n,row=(a,b)=>`<div class="gr"><b>${a}</b><span>${b}</span></div>`,S=new Set(g.M),o1=g.own[0],op=[1,.62,.34];
 const bars=g.M.map(m=>{const a=g.es.filter(e=>e.t===m).sort(big2),h=a.filter(real);return{m,a,h,s:h.reduce((x,e)=>x+e.p,0)}}).sort((a,b)=>b.s-a.s).map(({m,a,h,s})=>`<div class="gc"><div class="gt"><button data-id="${E(m)}">${E(nm(m))}</button><span>그룹 지분<b>${P(s)}</b></span></div><div class="gb">${h.map((e,i)=>`<i style="width:${e.p/Math.max(100,s)*100}%;opacity:${op[Math.min(i,2)]}"></i>`).join('')}</div><div class="gk">${a.map(e=>{const i=h.indexOf(e);return`<span><i style="${i<0?'background:none;border:1px solid var(--mut)':'opacity:'+op[Math.min(i,2)]}"></i>${E(nm(e.s))} <b>${PE(e)}</b></span>`}).join('')}</div></div>`).join('');
 let h='';if(g.own.length)h+=`<h2>고리 밖 최대주주</h2>`+g.own.map(o=>{let t=o.e.s;const sn=new Set([t]);for(let e;(e=topOf(t))&&!sn.has(e.s);){t=e.s;sn.add(t)}return row(E(nm(o.m)),`${E(nm(o.e.s))}${o.sd?` 외 특관 ${o.sd.ms.length}명 ${P(o.sd.sum)}`:' '+PE(o.e)}${X(o.e)}${t!==o.e.s?`<span class="m">맨 위 ${E(nm(t))}</span>`:''}`)}).join('');
 const ch=[...g.es,...g.own.map(o=>o.e)].map(e=>[e,chgOf(e)]).filter(x=>x[1]).sort((a,b)=>a[1].f.d<b[1].f.d?1:-1),mv=T.big.filter(b=>S.has(b.i));
 if(ch.length||mv.length)h+=`<h2>최근 변동</h2><p class="m">지분은 한 달, 최대주주 변경은 60일 안의 공시입니다. 5% 보고는 특별관계자 몫을 합친 비율입니다.</p>`+mv.map(b=>row(E(nm(b.i))+' 최대주주 변경',`${E(b.a||'미기재')}에서 ${E(b.b)}로<span class="m">${DT(b.d)}${b.p!=null?', '+P(b.p):''}</span>`)).join('')+ch.map(([e,c])=>row(`${E(nm(e.s))}의 ${E(nm(e.t))} 지분`,`<span class="${c.d<0?'dn':'up'}">${c.t}</span><span class="m">${DT(c.f.d)}, ${c.b!=null?P(c.b)+'에서 ':''}${P(c.f.v)}${L(c.f.r)}</span>`)).join('');
 const W_=new Map;for(const m of g.M)for(const s of D.meta[m]?.shared||[])if(S.has(s.id))for(const w of s.who){if(!W_.has(w))W_.set(w,new Set);W_.get(w).add(m).add(s.id)}
 if(W_.size)h+=`<h2>겹치는 임원</h2>`+[...W_].sort((a,b)=>b[1].size-a[1].size).slice(0,15).map(([w,c])=>row(`<button class="lnk" style="padding:0" data-p="${E(w)}">${E(w)}</button>`,[...c].map(i=>E(nm(i))).join(', '))).join('')+(W_.size>15?`<p class="m">외 ${W_.size-15}명</p>`:'');
 const nk=new Map(g.M.map(m=>[NK(nm(m)),m])),cb=g.M.flatMap(m=>(D.cb?.[m]||[]).flatMap(c=>c.w.filter(w=>nk.has(NK(w[0]))&&nk.get(NK(w[0]))!==m).map(w=>({m,c,w})))).sort((a,b)=>a.c.d<b.c.d?1:-1);
 if(cb.length)h+=`<h2>서로 받아 준 메자닌/증자</h2><p class="m">발행 결정 공시 기준이라 실제 납입 여부는 따로 확인하세요.</p>`+cb.slice(0,12).map(({m,c,w})=>row(`${E(nm(m))} ${E(c.y)}`,`${E(nm(nk.get(NK(w[0]))))} ${E(w[1])}<span class="m">${E(c.d)}${L(c.no)}</span>`)).join('')+(cb.length>12?`<p class="m">외 ${cb.length-12}건</p>`:'');
 $('grp').innerHTML=`<div class="gh"><button id="gback">구조도로 돌아가기</button><button id="gpng" aria-label="그림으로 저장">저장<svg class="ic" viewBox="0 0 16 16" aria-hidden="true"><path d="M8 2v8M4.5 7L8 10.5L11.5 7M2.5 13.5h11" fill="none" stroke="currentColor" stroke-width="1.6"/></svg></button><p>${o1?`고리 밖 최대주주는 <b>${E(nm(o1.e.s))}</b> (${E(nm(o1.m))} <b>${o1.sd?P(o1.sd.sum):PE(o1.e)}</b>)${new Set(g.own.map(o=>o.e.s)).size>1?` 등 ${new Set(g.own.map(o=>o.e.s)).size}곳`:''}입니다. `:'고리 밖 최대주주는 수집된 자료에 없습니다. '}고리에 든 회사는 ${g.loop.length}곳${g.M.length>g.loop.length?`, 서로 얽힌 회사는 모두 ${g.M.length}곳`:''}입니다.</p></div><div class="gg${g.M.length>8?' many':''}"><div class="g1"><div class="seg" id="gsg">${[["c","최근 지분 변동",g.es.some(chgOf)],["t","가장 얇은 곳",1],["k","가장 두꺼운 곳",1]].map(([k,t,y])=>`<button data-w="${k}" aria-pressed="${!!(gO[k]&&y)}" ${y?"":"disabled title=\"최근 한 달 안에 바뀐 지분이 없습니다\""}>${t}</button>`).join("")}</div><div id="gring"></div><p class="m" id="gtip" style="margin-top:10px"></p></div><div><h2>회사마다 서로 쥔 지분</h2><p class="m">막대 전체가 100%이고, 색칠된 만큼이 여기 나온 회사들 몫입니다.</p>${bars}</div><div>${h||'<p class="m">겹치는 임원이나 최근 변동이 없습니다.</p>'}</div></div>`;
 tab(4);grpDraw();$('grp').scrollTop=0;scrollTo(0,0)}
const gAct=t=>{const g=t.closest?.('#gv g');if(g){if(g.dataset.go)go(g.dataset.go);else{gs=gs===g.dataset.n?null:g.dataset.n;grpDraw()}return}if(t.closest?.('#gv')&&gs){gs=null;grpDraw()}};
$('grp').onclick=e=>{const b=e.target.closest('button');if(!b)return gAct(e.target);if(b.dataset.w){gO[b.dataset.w]^=1;b.setAttribute('aria-pressed',!!gO[b.dataset.w]);grpDraw()}else if(b.id==='gback'){history.back()}else if(b.id==='gpng')savePng($('gv'),gbox,'_그룹보기');else if(b.dataset.id)go(b.dataset.id);else if(b.dataset.p)people(b.dataset.p)};
$('grp').onkeydown=e=>{if((e.key==='Enter'||e.key===' ')&&e.target.closest('#gv g')){e.preventDefault();gAct(e.target)}};$('grpb').onclick=()=>grpOpen(cur);
$('t1').onclick=()=>{tab(1);if(cur)draw()};$('t2').onclick=()=>{$('q').value=$('q2').value='';$('sug').innerHTML='';tab(3);if(sq||!$('ovl').innerHTML){sq='';ov()}};
const FIN=/은행|증권|캐피탈|보험|화재|생명|카드|금고|거래소|국민연금|자산운용|투자운용|자산신탁|투자신탁|금융지주|금융투자|모태펀드|여신|대부|리드코프|미래에셋대우|시큐리티|모건/,GEN=/확인\s*필요|^(기타|개인|특수관계|공동보유|보고자|본인|상동|해당|소액|자기주식|자사주|우리사주|미정|없음|합계|발행회사|임원|직원|주주|채권자|채무자|매수인|매도인|양수인|양도인|투자자|조합원|최대주주|대표)|개인$|특수관계|^LLC$|\d+인$|외\s*\d+/;
const N0=s=>Q(String(s).replace(/\([^)]*\)?|㈜|주식회사/g,'')),ABC='에이 비 씨 디 이 에프 지 에이치 아이 제이 케이 엘 엠 엔 오 피 큐 알 에스 티 유 브이 더블유 엑스 와이 제트'.split(' '),NK=s=>N0(s).replace(/[A-Z]+/g,m=>m.length<5?[...m].map(c=>ABC[c.charCodeAt(0)-65]).join(''):m);
const YR=s=>Math.max(0,...(String(s).match(/20\d\d-\d\d-\d\d|20\d\d/g)||[]).map(x=>x.length>4?+x.slice(0,4)+(+x.slice(5,7)-1)/12+(+x.slice(8)-1)/365:+x+.99));
const OV=(()=>{const pn=new Set([...D.people.map(p=>NK(p.name)),...D.nodes.filter(n=>n.k==='person').map(n=>NK(n.n))]),cn=new Set(D.nodes.filter(n=>n.k!=='person').map(n=>NK(n.n))),R=[];
 const isP=n=>{const k=NK(n);return (pn.has(k)&&!cn.has(k))||(pn.has(k)||!cn.has(k))&&(/^[김이박최정강조윤장임한오서신권황안송류유전홍고문양손배백허남심노하곽성차주우구민진나지엄채원천방공현함변염여추도소석선설마길연위표명기반라왕금옥육인맹제모탁국어은편용][가-힣]{2}$/.test(N0(n)))};
 const add=(o)=>{if(!o.co||NK(o.name)===NK(o.co)||GEN.test(o.name)||NK(o.name).length<2)return;o.y=YR(o.when);o.buy=/인수자$/.test(o.what);o.lend=/담보 계약|자금 대여/.test(o.what);o.fin=FIN.test(o.name+' '+o.what+' '+(o.why||''));R.push(o)};
 for(const p of D.people){for(const j of p.jobs)add({name:p.name,birth:p.birth,per:1,co:j.co,what:j.pos,why:j.duty,when:(j.from===j.to?j.from:j.from+' ~ '+j.to)+' 기재',no:j.no,job:1,reg:j.reg});for(const j of p.roles||[])add({name:p.name,birth:p.birth,per:1,co:j.co,what:j.role,why:j.detail,when:(j.from===j.to?j.from:j.from+' ~ '+j.to)+' '+(j.src||'5% 보고'),no:j.no,amt:j.amt})}
 for(const h of D.holders)add({name:h.name,per:isP(h.name)?1:0,co:h.co,what:h.kind,why:h.detail,when:h.when,no:h.no,amt:h.amt});return R})();
// 인물 목록에 적을 짧은 역할. 다른 곳의 대표나 조합원이면 그 이름을 앞에 남김(그 상장사의 대표가 아니므로)
const RL=r=>{const w=r.what||'',y=r.why||'',b=w.replace(/\s/g,'');if(r.job)return r.reg&&r.reg!=='미등기'?(/대표/.test(b)&&!/대표이사직무|부대표/.test(b)?'대표이사':r.reg):b?(b.length>14?b.slice(0,13)+'…':b):'임원';
 if(/인수자$/.test(w))return/유상증자/.test(w)?'유증 대상자':/전환/.test(w)?'CB 인수자':/신주/.test(w)?'BW 인수자':/교환/.test(w)?'EB 인수자':w;
 if(w==='최대주주 등')return/^(최대주주(?!\s*의)|본인)/.test(y)&&!/특수|특별|임원|친인척/.test(y)?'최대주주':/^(-|기타)\s/.test(y)?'주요 주주':/임원/.test(y)&&!/계열/.test(y)?'임원 주주':'최대주주 특수관계인';
 if(w==='최대주주 변동')return'최대주주';if(/^5% 보고/.test(w))return'5% 보고자';if(/^자금 대여자/.test(w))return'자금 대여자';const m=/^(.+?)(의)?\s(특별관계자|조합원|대표|최대주주|업무집행자)$/.exec(w);return m?(NK(m[1])===NK(r.co)?'':m[1]+' ')+m[3]:w};
const RK=t=>/이사|감사|임원/.test(t)?0:/^최대주주$/.test(t)?1:/대상자|인수자/.test(t)?2:/주주$/.test(t)&&t!=='5% 보고자'?3:t==='5% 보고자'?6:4,RS=a=>{let u=[...new Set(a.map(RL))].filter(Boolean).sort((x,y)=>RK(x)-RK(y));if(u.includes('최대주주'))u=u.filter(t=>!/^(5% 보고자|최대주주 특수관계인|주요 주주)$/.test(t));return u.slice(0,3).join(' / ')+(u.length>3?' 등':'')};
// 처음 나온 때. 정기보고서는 제출 시기로 어림(1분기 5월, 반기 8월, 3분기 11월, 사업보고서 이듬해 3월)
const Y0=s=>{const m=/(20\d\d)(?:-(\d\d)-(\d\d))?\s*(1분기|반기|3분기|사업)?/.exec(s);return!m?0:m[2]?+m[1]+(m[2]-1)/12+(m[3]-1)/365:+m[1]+({'1분기':.37,'반기':.62,'3분기':.87,'사업':1.2}[m[4]]??.99)},YM=y=>`${Math.floor(y+1e-6)}.${String(Math.min(12,Math.floor((y%1)*12+1e-6)+1)).padStart(2,'0')}`;
const NOW=YR(D.date);let osr='n',ovp=0;let ok='p',og=[],omap,sq='',sqt=0;
// 인물 화면 안의 검색: 이름이나 회사로 찾아 사람마다(이름과 출생연월) 한 줄씩. 화면을 옮기지 않음
const ovq=()=>{const q=Q(sq),M=new Map,K=r=>NK(r.name)+(r.birth?'|'+r.birth:''),hit=new Map,n0=x=>x.replace(/\(주\)|㈜|주식회사/g,'').trim().replace(/\s*\((대표|업무|무한)[^)]*\)?/g,'');
 for(const r of OV){r.qn??=Q(r.name);r.qc??=Q(r.co);const s=r.qn===q?3:r.qn.includes(q)?2:r.qc.includes(q)?1:0;if(s){const k=K(r);if((hit.get(k)||0)<s)hit.set(k,s)}}
 for(const r of OV){const k=K(r),s=hit.get(k);if(!s)continue;let g=M.get(k);if(!g)M.set(k,g={k,s,name:n0(r.name),birth:r.birth,cs:new Map,bs:new Set,nob:0,per:r.per,sum:0});if(!g.cs.has(r.co))g.cs.set(r.co,[]);g.cs.get(r.co).push(r);r.per&&(g.per=1)}
 const nm=new Set([...M.values()].map(g=>NK(g.name)));for(const n of G.values())if((Q(n.n).includes(q)||n.code===q)&&!nm.has(NK(n.n)))M.set('#'+n.id,{k:'#'+n.id,s:Q(n.n)===q||n.code===q?3:2,name:n.n,node:n,birth:'',cs:new Map,bs:new Set,per:n.k==='person'?1:0,sum:0});
 return[...M.values()]},
// 이어지는 구조도. 사람은 출생연월까지 같을 때, 출생연월이 없으면 같은 회사가 적힌 것만
GL=g=>{if(g.node)return[[g.node.id,'']];if(!g.per){const i=IDS.get(NK(g.name));return i?[[i,'']]:[]}const a=[...G.values()].filter(n=>n.k==='person'&&NK(n.n)===NK(g.name));if(g.birth)return a.filter(n=>n.id.endsWith(':'+g.birth)).map(n=>[n.id,'']);const c=new Set([...g.cs.keys()].map(NK));return a.filter(n=>!/:\d{4}\D?\d{2}$/.test(n.id)&&(n.i.concat(n.o).some(e=>c.has(NK(G.get(e.t).n)))||c.has(NK(n.id.split('@')[1]||'')))).map(n=>[n.id,n.id.split('@')[1]||''])},
LK=i=>{const n=G.get(i);return!!n&&n.i.length+n.o.length>0},GB=g=>{const a=GL(g).filter(x=>LK(x[0]));return a.length?`<div class="gbs">${a.slice(0,6).map(([i,t])=>`<button class="gs" data-id="${E(i)}">지분 구조 보기${a.length>1&&t?' ('+E(t)+')':''}</button>`).join('')}</div>`:''};
function ov(p=0){ovp=p;$('ovf').hidden=!!sq;const okk=ok;if(sq)ok='a';try{ov_()}finally{ok=okk}}
function ov_(){const yr=+$('oy').value,nf=$('of').value&&ok!=='m',M=new Map;$('of').hidden=ok==='m';
 if(!sq)for(const r of OV){if(yr&&r.y<NOW-yr)continue;if(ok==='m'){if(!r.lend)continue}else{if(nf&&r.fin)continue;if(ok!=='a'&&(ok==='b'?!r.buy:ok==='c'?r.per:!r.per))continue;if(ok==='p'&&!r.birth)continue}
  const k=NK(r.name)+(ok==='p'||ok==='a'&&r.birth?'|'+r.birth:'');let g=M.get(k);if(!g)M.set(k,g={k,name:r.name.replace(/\(주\)|㈜|주식회사/g,'').trim().replace(/\s*\((대표|업무|무한)[^)]*\)?/g,''),birth:r.birth,cs:new Map,bs:new Set,nob:0,per:r.per,sum:0});if(!g.cs.has(r.co))g.cs.set(r.co,[]);g.cs.get(r.co).push(r);if(r.buy)g.sum+=r.amt||0;r.birth?g.bs.add(r.birth):g.nob=1}
 og=sq?ovq():[...M.values()].filter(g=>g.cs.size>1&&(ok!=='n'||g.bs.size>1||g.nob));og.forEach(g=>{g.last=Math.max(0,...[...g.cs.values()].flat().map(r=>r.y));g.fs=[...g.cs].map(([c,a])=>[c,Math.min(...a.map(r=>Y0(r.when)||9999))]).filter(x=>x[1]<9999).sort((a,b)=>b[1]-a[1]);g.nw=g.fs[0]?.[1]||0});og.sort((a,b)=>sq&&((b.s-a.s)||(a.s>1&&(a.name<b.name?-1:a.name>b.name?1:0))||!!b.birth-!!a.birth)||(osr==='n'?b.nw-a.nw:0)||b.cs.size-a.cs.size||b.last-a.last||(a.name<b.name?-1:1));omap=new Map(og.map(g=>[g.k,g]));
 $('on').innerHTML=sq?(og.length?`‘${E(sq)}’ 검색 결과 ${og.length.toLocaleString()}건입니다. 이름이 같아도 출생연월이 다르면 다른 사람입니다. 출생연월이 없는 기록은 동명이인이 섞였을 수 있습니다.`:''):{a:'인물, 조합, 법인, 인수자, 담보권자를 모두 모았습니다. 출생연월이 없는 이름은 이름만 같은 다른 사람일 수 있습니다.',p:'이름과 출생연월이 모두 같은 사람만 셌습니다. 공시에 출생연월이 없는 기록은 빠지므로 실제보다 적을 수 있습니다.',n:'<b style="color:var(--up)">동일인 확인 필요.</b> 이름만 같은 기록을 모은 것이라 서로 다른 사람이 섞여 있을 수 있습니다.',c:'이름이 같은 조합·법인을 묶었습니다. 이름만 같은 다른 곳일 수 있으니 원문을 확인하세요.',m:'5% 보고에 담보 계약 상대방이나 자금 대여자로 적힌 곳입니다. 이미 끝난 계약도 들어 있습니다.',b:'전환사채·신주인수권부사채·교환사채·제3자배정 유상증자를 받기로 한 곳입니다. <b>발행 결정 공시 기준</b>이라 실제 납입했는지는 따로 확인해야 합니다. 이름이 같은 다른 사람·법인이 섞였을 수 있습니다.'}[ok]+` 수집한 ${D.companies}개사 기준, 두 곳 이상 ${og.length.toLocaleString()}${ok==='a'?'건':'pn'.includes(ok)?'명':'곳'}.`;
 $('ovs').querySelectorAll('button').forEach(b=>b.setAttribute('aria-pressed',b.dataset.o===osr));$('ovl').innerHTML=og.slice(ovp*50,ovp*50+50).map((g,i)=>`<details data-k="${E(g.k)}"><summary><span><b>${E(g.name)}${ok==='p'||ok==='a'?` <span class="m" style="font-weight:400">${g.birth?E(g.birth):g.per?'출생연월 미기재':g.node?MK(g.node):'조합·법인'}</span>`:''}</b></span><em>${g.cs.size?g.cs.size+'곳':''}</em><span class="m">${osr==='n'&&g.fs[0]?`<b class="nwc">${E(g.fs[0][0])} ${YM(g.nw)}</b> <span class="rl">${E(RS(g.cs.get(g.fs[0][0])))}</span>${g.cs.size>1?' <span class="ot">그 외 ':''}`:''}${[...g.cs.keys()].filter(c=>osr!=='n'||c!==g.fs[0]?.[0]).slice(0,osr==='n'?7:8).map(E).join(', ')}${g.cs.size>8?' 외 '+(g.cs.size-8)+'곳':''}${osr==='n'&&g.fs[0]&&g.cs.size>1?'</span>':''}${ok==='b'&&g.sum?`, 합계 ${Math.round(g.sum/1e8).toLocaleString()}억원`:''}</span></summary><div class="in"></div></details>`).join('')||(sq?'<p>수집한 회사 안에서는 찾지 못했습니다.</p>':'<p>해당하는 기록이 없습니다.</p>');$('ovg').innerHTML=PGN(og.length,ovp,50,ok==='a'?'건':'pn'.includes(ok)?'명':'곳')}
function ovin(g){const pp=sq&&g.birth&&D.people.find(p=>p.birth===g.birth&&NK(p.name)===NK(g.name));if(g.node)return GB(g)+'<p class="m">임원이나 계약 기록은 없습니다.</p>';if(pp)return GB(g)+body(pp);const near=sq?[]:og.filter(x=>x!==g).map(x=>[x,[...x.cs.keys()].filter(c=>g.cs.has(c))]).filter(x=>x[1].length>1).sort((a,b)=>b[1].length-a[1].length||a[0].cs.size-b[0].cs.size).slice(0,8);
 return GB(g)+(ok==='n'&&g.bs.size?`<p class="m">공시에 적힌 출생연월: ${[...g.bs].sort().map(E).join(', ')}${g.nob?', 출생연월이 없는 기록도 있음':''}</p>`:'')+[...g.cs].map(([c,a])=>[c,a.sort((x,y)=>y.y-x.y)]).sort((a,b)=>b[1][0].y-a[1][0].y).map(([c,a])=>{const u=[...new Map(a.map(r=>[r.what+r.why,r])).values()];const f=r=>`<div>${J([r.what,r.why])}<span class="m"> ${E(r.when)}${L(r.no)}</span></div>`;return `<div class="c"><b>${CO(c)}</b>${u.slice(0,3).map(f).join('')}${u.length>3?`<details style="border:0"><summary style="display:block;padding:4px 0">${u.length-3}건 더 보기</summary>${u.slice(3).map(f).join('')}</details>`:''}</div>`}).join('')
 +(near.length?`<div class="note"><b>같은 회사들에 함께 나온 ${ok==='a'?'이름':'pn'.includes(ok)?'인물':'곳'}</b>${near.map(([x,c])=>`<br><button class="lnk" style="padding:2px 0" data-j="${E(x.k)}">${E(x.name)}</button> ${c.length}곳 <span class="m">${c.map(E).join(', ')}</span>`).join('')}</div>`:'')+(sq?'':`<p><button class="lnk" data-q="${E(g.name)}">이 이름의 기록 모두 보기</button></p>`)}
// ---- 회사 찾기: 시총 구간과 조건으로 거르기 ----
const FB=[['전체',0,1e9],['300억 미만',0,300],['300억~500억',300,500],['500억~1천억',500,1000],['1천억 이상',1000,1e9]],FR=Object.keys(CP).filter(i=>D.meta[i]&&G.has(i)).map(i=>({i,n:G.get(i).n,c:CP[i],z:RZ(i),l:Math.max(0,...(D.meta[i].late||[]).map(k=>k.n)),r:D.meta[i].loss?Math.max(3,...Object.values(D.meta[i].loss.n||{})):0,t:topOf(i),tp:side_(i)?side_(i).sum:topOf(i)?.p}));let fb=0,fs_='c',fd=1,fp=0;const fk={l:0,r:0,b:0};
// 정렬: 처음 누르면 fd=1, 다시 누르면 -1. 회사는 가나다순, 시총은 작은 순, 나머지는 큰 순이 처음. 값이 없는 회사는 늘 뒤로
const FW=()=>{const u=['l','r','b'].filter(k=>fk[k]);return u.length?u:['l','r','b']},FV={l:x=>x.l||0,r:x=>x.r||0,b:x=>x.z.p>30?x.z.p:0},FK={n:x=>x.n,c:x=>x.c,a:x=>x.z.n?x.z.v:null,p:x=>x.z.n?x.z.p:null,w:x=>FW().some(k=>FV[k](x))?1:null,t:x=>x.tp??null},
FC=(x,y)=>{const f=FK[fs_],a=f(x),b=f(y);if(a==null||b==null)return(a==null)-(b==null)||x.c-y.c;if(fs_==='n')return fd*x.n.localeCompare(y.n,'ko');if(fs_==='w'){for(const k of FW()){const d=FV[k](y)-FV[k](x);if(d)return fd*d}return x.c-y.c}return fd*(fs_==='c'?a-b:b-a)||x.c-y.c},
FT_={n:['가나다순','가나다 역순'],c:['시총 작은 순','시총 큰 순'],a:['1년 조달 많은 순','1년 조달 적은 순'],p:['시총 대비 조달 큰 순','시총 대비 조달 작은 순'],w:['특이 사항 많은 순','특이 사항 적은 순'],t:['최대주주 지분 많은 순','최대주주 지분 적은 순']},
FH=(k,t,c='')=>{const on=fs_===k,up=on&&(k==='n'||k==='c'?fd>0:fd<0);return`<button class="so ${c}" data-s="${k}" aria-pressed="${on}" title="${FT_[k][on&&fd>0?1:0]}으로 보기">${t}<svg viewBox="0 0 10 14" aria-hidden="true"><path d="M2 5.5L5 2.5L8 5.5" class="${on&&up?'on':''}"/><path d="M2 8.5L5 11.5L8 8.5" class="${on&&!up?'on':''}"/></svg></button>`};const FN=50;
$('fso').innerHTML=Object.entries(FT_).flatMap(([k,[a,b]])=>[[k+1,a],[k+-1,b]]).map(([v,t])=>`<option value="${v}">${t}</option>`).join('');$('fso').onchange=()=>{const v=$('fso').value;fs_=v[0];fd=+v.slice(1);fnd()};
function fnd(p=0){fp=p;$('fso').value=fs_+fd;xbN($('fx'));const ok=x=>(!fk.l||x.l)&&(!fk.r||x.r)&&(!fk.b||x.z.p>30),A=FR.filter(ok),a=A.filter(x=>x.c>=FB[fb][1]&&x.c<FB[fb][2]).sort(FC);
 $('fc').innerHTML=FB.map((b,i)=>`<button data-b="${i}" aria-pressed="${i===fb}">${b[0]} <span class="m">${A.filter(x=>x.c>=b[1]&&x.c<b[2]).length}</span></button>`).join('');
 $('fn').textContent=`${FT_[fs_][fd>0?0:1]}입니다. 시총은 ${CD} 종가 기준입니다. 1년 조달은 최근 1년 안에 결정한 메자닌/증자 금액을 더한 것이고 인수자가 적힌 공시만 셌습니다. 실제 납입 여부는 따로 확인하세요.`;
 $('fo').innerHTML=`<div class="row th">${FH('n','회사')}${FH('c','시총','num')}${FH('a','1년 조달','num')}${FH('p','시총 대비','num')}${FH('w','특이 사항')}${FH('t','최대주주')}</div>`+(a.slice(fp*FN,fp*FN+FN).map(x=>`<button class="row" data-id="${E(x.i)}"><b class="co">${E(x.n)}</b><span class="num cp">${WT(x.c)}</span><span class="num am">${x.z.n?WT(x.z.v):'<span class="m">없음</span>'}</span><span class="num pc${x.z.p>30?' hi':''}">${x.z.n?Math.round(x.z.p)+'%':''}</span><span class="wy">${[x.l?`납입일 ${x.l}번 연기`:'',x.r?`${x.r}년 연속 적자`:''].filter(Boolean).join(', ')}</span><span class="tp">${x.t?`${E(G.get(x.t.s).n)} ${side_(x.i)?P(side_(x.i).sum):PE(x.t)}`:''}</span></button>`).join('')||'<p>해당하는 회사가 없습니다.</p>')+PGN(a.length,fp,FN)}
// 쪽 번호: 앞뒤 두 쪽과 처음, 끝만 보이고 사이는 …
const PGN=(n,p,z,u='곳')=>{const t=Math.ceil(n/z);if(t<2)return'';const k=[...Array(t).keys()].filter(i=>!i||i===t-1||Math.abs(i-p)<3);return`<nav class="pg" aria-label="쪽"><button data-g="${p-1}" ${p?'':'disabled'}>이전</button>${k.map((i,j)=>`${j&&i-k[j-1]>1?'<span>…</span>':''}<button data-g="${i}" ${i===p?'aria-current="page"':''}>${i+1}</button>`).join('')}<button data-g="${p+1}" ${p<t-1?'':'disabled'}>다음</button></nav><p class="m pgm">${n.toLocaleString()}${u} 가운데 ${p*z+1}~${Math.min(n,p*z+z)}번째</p>`};
$('fc').onclick=e=>{const b=e.target.closest('button');if(b){fb=+b.dataset.b;fnd()}};$('fo').onclick=e=>{const b=e.target.closest('button');if(!b)return;if(b.dataset.g){fnd(+b.dataset.g);$('fnd').scrollTop=0;$('fo').scrollIntoView({block:'start'})}else if(b.dataset.s){const k=b.dataset.s;if(fs_===k)fd=-fd;else{fs_=k;fd=1}fnd()}else if(b.dataset.id)go(b.dataset.id)};
$('fx').onchange=e=>{const k=e.target.dataset.w;if(!k)return;fk[k]=e.target.checked?1:0;if(fk.l+fk.r+fk.b){fs_='w';fd=1}else if(fs_==='w'){fs_='c';fd=1}fnd()};
// '특이 사항' 단추(달력 cx, 회사 찾기 fx): 누르면 체크 창이 나오고 고른 수를 적음. 창이 오른쪽으로 넘치면 오른쪽 끝에 맞춤
const XB=[...document.querySelectorAll('.xb')],xbN=b=>{const a=[...b.querySelectorAll('input')].filter(x=>x.checked);b.classList.toggle('on',!!a.length);b.querySelector('.xbt span').textContent='특이 사항'+(a.length?' '+a.length:'')},xbO=k=>XB.forEach(b=>{const o=b===k;const m=b.querySelector('.mnu');m.hidden=!o;m.style.left=m.style.right='';if(o&&m.getBoundingClientRect().right>innerWidth-8){m.style.left='auto';m.style.right='0'}b.querySelector('.xbt').setAttribute('aria-expanded',o)});
document.addEventListener('click',e=>{const t=e.target.closest('.xbt');if(t)xbO(t.getAttribute('aria-expanded')==='true'?null:t.parentElement);else if(!e.target.closest('.xb'))xbO(null)});document.addEventListener('keydown',e=>{if(e.key==='Escape')xbO(null)});
// ---- 조달 달력: 납입 예정일이 오늘 이후인 메자닌/증자와 최대주주 지분 매각 잔금일을 달력에 적고, 누르면 오른쪽에 자세히 ----
const AD=(d,n)=>{const x=new Date(d+'T00:00:00Z');x.setUTCDate(x.getUTCDate()+n);return x.toISOString().slice(0,10)},DW=d=>new Date(d+'T00:00:00Z').getUTCDay(),DK=d=>`${+d.slice(5,7)}월 ${+d.slice(8)}일 ${'일월화수목금토'[DW(d)]}요일`,SL=x=>x.c.y==='구주 매각 잔금',UK=x=>/^유상/.test(x.c.y)?(x.c.w.length||/제\s*3\s*자/.test(x.c.way||'')?'t':/주주/.test(x.c.way||'')?'h':'g'):SK(x.c.y),KOK=x=>$('ck').querySelector(`[data-t=${SL(x)?'s':/^유상/.test(x.c.y)?'u':'m'}]`).checked&&(SL(x)||$('ck').querySelector(`[data-u=${UK(x)}]`).checked),SK=y=>/^전환/.test(y)?'CB':/^신주/.test(y)?'BW':/^교환/.test(y)?'EB':'유증';
// 코스닥은 처음 공시한 납입일보다 6개월 이상 미루면 공시변경으로 불성실공시 사유가 됨(코스닥시장 공시규정 제29조). 코스피에는 이 규정이 없음
const AM=(d,n)=>{const y=+d.slice(0,4),m=+d.slice(5,7)-1+n,e=new Date(Date.UTC(y,m+1,0)).getUTCDate();return new Date(Date.UTC(y,m,Math.min(+d.slice(8),e))).toISOString().slice(0,10)},ML=x=>SL(x)||G.get(x.i).m!=='코스닥'||!x.c.a||!x.c.lt?'':x.c.pay>=AM(x.c.a,6)?'6개월 넘김':x.c.pay>=AM(x.c.a,5)?'마지노선 임박':'',HOT=x=>x.c.lt>2||!!ML(x);
const PY=[...Object.entries(D.cb||{}),...Object.entries(D.op||{}),...Object.entries(D.dl||{})].flatMap(([i,a])=>G.has(i)?a.filter(c=>c.pay>=D.date).map(c=>({i,c,v:WN(c.t)})):[]).sort((a,b)=>a.c.pay<b.c.pay?-1:a.c.pay>b.c.pay?1:(ML(b)?1:0)-(ML(a)?1:0)||(b.c.lt||0)-(a.c.lt||0)||b.v-a.v),DU=Object.entries(D.dl||{}).flatMap(([i,a])=>G.has(i)?a.filter(c=>!c.pay).map(c=>({i,c,v:WN(c.t)})):[]).sort((a,b)=>a.c.d<b.c.d?1:-1),AY=[...PY,...DU],PM=(()=>{const a=[],y0=+D.date.slice(0,4),y9=Math.max(y0,...PY.slice(-1).map(x=>+x.c.pay.slice(0,4)));for(let y=y0;y<=y9;y++)for(let m=1;m<13;m++)a.push(`${y}-${String(m).padStart(2,'0')}`);return a})();let pm=PM.indexOf(D.date.slice(0,7)),pk=null;
// 몇째 주인지는 그 주의 목요일이 속한 달로 셈(ISO 8601 방식). 기본은 이번 주. 금요일까지는 그 주, 토요일부터는 다가오는 주가 '이번 주'(W0). 토요일과 일요일에는 돌아오는 월요일부터 보임. '전체 달력'을 누르면 한 달
const MO=d=>{const w=DW(d);return AD(d,w===6?2:w===0?1:1-w)},TD_=(t=>t>D.date?t:D.date)(new Date(Date.now()+324e5).toISOString().slice(0,10)),W0=MO(TD_),TH=m=>AD(m,3),WN_=m=>{const t=TH(m);return`${+t.slice(0,4)}년 ${+t.slice(5,7)}월 ${['첫','둘','셋','넷','다섯'][Math.ceil(+t.slice(8)/7)-1]}째 주`},SD=d=>`${+d.slice(5,7)}.${+d.slice(8)}`;let wv=1,ww=W0,wo=0;const TW=W0;
// 주 고르기: 연도, 달, 주차를 한 줄씩. 연도나 달을 고르면 그 안에서 일정이 있는 첫 주로 가고, 주차를 고르면 닫힘
const WK=x=>{const q=x.c.pay;return DW(q)===6?AD(q,-5):MO(q)},WS=(()=>{const a=[],mo=d=>AD(d,-((DW(d)+6)%7));for(let w=mo(PM[0].slice(0,4)+'-01-04'),z=mo(PM.at(-1).slice(0,4)+'-12-28');w<=z;w=AD(w,7))a.push(w);return a})(),
WJ=p=>{const a=WS.filter(w=>TH(w).startsWith(p)),c=new Set(PY.filter(FT).map(WK));return a.find(w=>c.has(w))||a[0]},
YS=Y=>`<select class="ys" aria-label="연도">${[...new Set(PM.map(m=>m.slice(0,4)))].map(y=>`<option value="${y}" ${y===Y?'selected':''}>${y}년</option>`).join('')}</select>`,
WL=A=>{if(!wv){const M=PM[pm],Y=M.slice(0,4),n=p=>A.filter(x=>x.c.pay.startsWith(p)).length,bt=(v,on,l)=>`<button data-wy="${v}" ${on?'aria-current="true"':''} class="${n(v)?'':'no'}">${l}<small>${n(v)}건</small></button>`,row=(t,b)=>`<span class="wr_${t==='연도'?'':' g6'}"><i>${t}</i><span>${b}</span></span>`;return row('연도',YS(Y))+row('달',PM.filter(m=>m.startsWith(Y)).map(m=>bt(m,m===M,+m.slice(5)+'월')).join(''))}const c=new Map;for(const x of A){const k=WK(x);c.set(k,(c.get(k)||0)+1)}const n=p=>WS.reduce((a,w)=>a+(TH(w).startsWith(p)?c.get(w)||0:0),0),t=TH(ww),Y=t.slice(0,4),M=t.slice(0,7),U=k=>[...new Set(WS.map(w=>TH(w).slice(0,k)))],
 row=(t,b)=>`<span class="wr_${t==='연도'?'':' g6'}"><i>${t}</i><span>${b}</span></span>`,bt=(a,on,l,k)=>`<button ${a} ${on?'aria-current="true"':''} class="${k?'':'no'}">${l}${k==null?'':`<small>${k}건</small>`}</button>`;
 let h=row('연도',YS(Y))+row('달',U(7).filter(m=>m.startsWith(Y)).map(m=>bt(`data-wy="${m}"`,m===M,+m.slice(5)+'월',n(m))).join(''))+row('주차',WS.filter(w=>TH(w).startsWith(M)).map(w=>bt(`data-wg="${w}" title="${SD(w)}~${SD(AD(w,4))}"`,w===ww,WN_(w).split('월 ')[1].replace(' 주',''),c.get(w)||0)).join(''));return h},WC=()=>{if(wo){wo=0;const e=$('cm').querySelector('.wkl');if(e){e.hidden=true;$('cm').querySelector('.wt_').setAttribute('aria-expanded',false)}}};
document.addEventListener('click',e=>{if(e.target.isConnected&&!e.target.closest('.wp'))WC()});document.addEventListener('keydown',e=>{if(e.key==='Escape')WC()});
const CM=(t,m,n,k,lo,hi,A)=>{const nm=wv?'주':'달',at=wv?'w':'m',st=wv?7:1,sg=[[TW,'이번 주',wv&&ww===TW],[AD(TW,7),'다음 주',wv&&ww===AD(TW,7)],['0','한 달',!wv]];
 $('cm').innerHTML=`<button class="ar_" data-${at}="-${st}" aria-label="이전 ${nm}" title="이전 ${nm}" ${lo?'':'disabled'}><svg viewBox="0 0 12 12" aria-hidden="true"><path d="M7.5 2.5L4 6l3.5 3.5" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg></button><span class="wp"><button class="wt_" data-wk="1" aria-expanded="${!!wo}" title="${wv?'연도, 달, 주차':'연도, 달'} 고르기">${t}<svg viewBox="0 0 12 12" aria-hidden="true"><path d="M2.5 4.5L6 8l3.5-3.5" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg></button><span class="mnu wkl" ${wo?'':'hidden'}>${wo?WL(A):''}</span></span>${m?`<span class="m wr0">${m}</span>`:''}<button class="ar_" data-${at}="${st}" aria-label="다음 ${nm}" title="다음 ${nm}" ${hi?'':'disabled'}><svg viewBox="0 0 12 12" aria-hidden="true"><path d="M4.5 2.5L8 6l-3.5 3.5" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg></button><span class="m">${n}건</span>${T_('s')&&DU.length?`<button class="bk_" data-d="U">날짜 미정 ${DU.length}건</button>`:''}<span class="seg" id="cv">${sg.map(([v,l,on])=>`<button data-wv="${v}" aria-pressed="${!!on}">${l}</button>`).join('')}</span>`};
function week(){const B=new Map,A=PY.filter(FT);for(const x of A){if(!B.has(x.c.pay))B.set(x.c.pay,[]);B.get(x.c.pay).push(x)}
 const we=[-1,5].map(k=>AD(ww,k)),ds=[...(B.has(we[0])&&we[0]>=TD_?[we[0]]:[]),0,1,2,3,4].map(k=>typeof k==='number'?AD(ww,k):k).concat(B.has(we[1])?[we[1]]:[]),n=ds.reduce((a,d)=>a+(B.get(d)||[]).length,0);
 if(pk==null)pk=ds.find(d=>B.has(d))??null;const sd=typeof pk==='number'?AY[pk].c.pay:pk,nx=n?null:A.find(x=>x.c.pay>ds.at(-1))?.c.pay;
 CM(WN_(ww),SD(ww)+'~'+SD(AD(ww,4)),n,0,ww>WS[0],ww<WS.at(-1),A);
 $('cg').className='wkv';$('cg').style.setProperty('--n',ds.length);$('cg').innerHTML=ds.map(d=>{const a=B.get(d)||[];return`<div class="dd${d<TD_?' off':''}${a.length?' has':' no'}${a.length&&d===sd?' on':''}"${a.length?` data-d="${d}"`:''}><div class="wd_"><b>${SD(d)}</b> ${'일월화수목금토'[DW(d)]}${d===TD_?' <span class="td_">오늘</span>':''}<span class="m">${a.length?a.length+'건':''}</span></div>${a.map(x=>`<button class="it" data-x="${AY.indexOf(x)}" aria-pressed="${pk===AY.indexOf(x)}">${LB(x)}</button>`).join('')||'<span class="m">없음</span>'}</div>`}).join('')+(n?'':`<p class="nx_">이 주에는 납입 예정이 없습니다.${nx?` <button class="bk_" data-go_="${nx}">다음 일정 ${DK(nx)}</button>`:''}</p>`);calD()}
const FT=x=>KOK(x)&&(!$('c3').checked||x.c.lt>2)&&(!$('c5').checked||ML(x)==='마지노선 임박')&&(!$('c7').checked||x.c.d>=AD(D.date,-7)),T_=k=>$('ck').querySelector(`[data-t=${k}]`).checked,SO=()=>T_('s')&&!T_('u')&&!T_('m'),LON=()=>$('c5').checked||$('c7').checked||SO();
const LB=x=>`${E(G.get(x.i).n)} <span class="k">${SL(x)?(x.c.bal?'구주 잔금':'구주'):SK(x.c.y)} ${E(x.c.t||'금액 미기재')}</span>${HOT(x)?` <b>(${x.c.lt}번 연기${ML(x)?'·'+ML(x):''})</b>`:''}`;
function calD(){if(pk==='L'||pk==='U'){const A=(pk==='U'?DU:SO()?AY:PY).filter(FT);let p=null;$('cd').innerHTML=`<h2>${[$('c5').checked?'마지노선 임박':'',$('c7').checked?'새로 나온 조달':'',pk==='U'||SO()?'최대주주 변경 예정':''].filter(Boolean).join(', ')}</h2><div class="m">${pk==='U'?'잔금일이 정해지지 않은 계약 ':SO()?'구주 매각 계약 ':$('c7').checked?'일주일 안에 결정했고 아직 납입 전인 것 ':'납입 예정 '}${A.length}건</div>`+A.map(x=>{const n=x.c.pay!==p;p=x.c.pay;return(n?`<h3>${p?DK(p):'날짜 미정'}</h3>`:'')+`<div class="cw"><button class="ci" data-x="${AY.indexOf(x)}">${LB(x)}</button><button class="gs" data-id="${E(x.i)}">지분 구조</button></div>`}).join('');return}
 const M=PM[pm],a=AY.filter(x=>typeof pk==='number'?AY.indexOf(x)===pk:x.c.pay===pk&&FT(x));if(!a.length){$('cd').innerHTML='<p class="m">달력에서 회사나 날짜를 누르면 자세한 내용이 여기에 나옵니다.</p>';return}
 if(typeof pk!=='number'){$('cd').innerHTML=`<h2>${DK(pk)}</h2><div class="m">예정 ${a.length}건</div><div style="margin-top:12px;border-top:1px solid var(--rule)">${a.map(x=>`<div class="cw"><button class="ci" data-x="${AY.indexOf(x)}">${LB(x)}</button><button class="gs" data-id="${E(x.i)}">지분 구조</button></div>`).join('')}</div>`;return}
 const x=a[0],c=x.c,row=(k,v)=>v?`<div class="gr"><b>${k}</b><span>${v}</span></div>`:'',pc=CP[x.i]&&x.v?Math.round(x.v/CP[x.i]*100):0;
 $('cd').innerHTML=`${LON()?'<button class="bk_" data-d="L" style="margin-right:6px">목록으로</button>':''}${c.pay?`<button class="bk_" data-d="${c.pay}">${DK(c.pay)} 전체 보기</button>`:LON()?'':'<button class="bk_" data-d="U">날짜 미정 목록</button>'}<h2>${E(G.get(x.i).n)}<span class="cd">(${[G.get(x.i).m,G.get(x.i).code].filter(Boolean).map(E).join(' ')})</span></h2>${CP[x.i]?`<div class="cap"><b>시총 ${WT(CP[x.i])}</b> <span class="m">(${CD} 기준)</span></div>`:''}<div class="gbs"><button class="gs" data-id="${E(x.i)}">지분 구조 보기</button>${WB(c.no,'원문')}</div><div style="margin-top:14px">${SL(x)?row('종류','최대주주 지분 매각')+row(c.bal?'잔금':'매각 대금',c.t?`<b>${E(c.t)}</b>${c.bal&&c.tot?`<span class="m">전체 대금 ${E(c.tot)}</span>`:''}`:'미기재')+row(c.bd?'잔금 예정일':'변경 예정일',(c.pay?DK(c.pay):'미정')+(c.a&&c.lt?`<span class="m">처음 예정일 ${E(c.a)}</span>`:''))+(c.bd&&c.due&&c.due!==c.pay?row('변경 예정일',DK(c.due)):'')+(c.lt?row('연기',`<b class="dl">${c.lt}번</b>`):'')+row('파는 쪽',E(c.sl||''))+row('새 최대주주',c.nt?`<b>${E(c.nt)}</b>${c.pc?`<span class="m">예정 지분율 ${P(c.pc)}</span>`:''}`:'')+row('계약일',E(c.d)):row('종류',E(c.y)+(c.way?`<span class="m">${E(c.way)}</span>`:''))+`${row('금액',c.t?`<b>${E(c.t)}</b>${pc?`<span class="m">시총의 ${pc}%</span>`:''}${c.w.length?'':'<span class="m">발행가가 확정되면 바뀔 수 있음</span>'}`:'미기재')}${row('납입 예정일',DK(c.pay)+(c.a?`<span class="m">처음 예정일 ${E(c.a)}</span>`:''))}${c.lt?row('연기',`<b class="dl">${c.lt}번${ML(x)?', '+ML(x):''}</b>${ML(x)?`<span class="m">${`마지노선 ${E(AM(c.a,6))}`}</span>`:''}`):''}${row('결정일',E(c.d)+(c.fx?`<span class="m">${E(c.fx)} 정정</span>`:''))}`}</div>${ML(x)?'<p class="m">코스닥 상장사는 처음 공시한 납입일보다 6개월 이상 미루면 불성실공시법인으로 지정될 수 있습니다.</p>':''}${c.w.length?`<h3>${SL(x)?'사는 쪽':'인수자'} ${c.w.length}</h3>`:'<p class="m">특정 인수자 없이 주주나 일반 투자자에게 파는 증자입니다.</p>'}${c.w.map(w=>`<div class="r"><button data-p="${E(w[0])}">${E(w[0])}</button><span>${E(w[1])}</span>${IDS.get(NK(w[0]))?`<div><button class="gs" data-id="${E(IDS.get(NK(w[0])))}">지분 구조</button></div>`:''}${w[2]?`<div class="m">${J([w[2]])}</div>`:''}</div>`).join('')}${c.ask?'<p class="warn">철회·취소 언급이 있어 확인이 필요합니다.</p>':''}`}
// 휴대폰 주 보기에서는 자세한 내용(cd)을 누른 회사 바로 밑으로 옮김. 목록이 필요한 때만 맨 밑에 둠
const cdH=()=>{if($('cg').contains($('cd')))$('cal').appendChild($('cd'))},cdP=()=>{const on=wv&&phone(),b=on&&typeof pk==='number'?$('cg').querySelector(`.it[data-x="${pk}"]`):null;if(b)b.after($('cd'));$('cd').classList.toggle('inl',!!b);$('cd').hidden=on&&!b&&pk!=='L'&&pk!=='U'};
function cal(){cdH();cal_();cdP();$('cn').textContent=(wv?ww<W0:PM[pm]<TD_.slice(0,7))?'납입일이 지난 건은 실제로 납입했는지 알 수 없어 표시하지 않습니다.':'공시에 적힌 예정일입니다. 또 미룰 수 있으니 그날 공시를 확인하세요.'}
function cal_(){xbN($('cx'));if(wv)return week();$('cg').className='';const A=PY.filter(x=>FT(x)),M=PM[pm],B=new Map;for(const x of A){if(!B.has(x.c.pay))B.set(x.c.pay,[]);B.get(x.c.pay).push(x)}
 if(pk==null)pk=[...B.keys()].find(d=>d.slice(0,7)===M)??null;const sd=typeof pk==='number'?AY[pk].c.pay:pk;
 CM(`${+M.slice(0,4)}년 ${+M.slice(5)}월`,'',A.filter(x=>x.c.pay.slice(0,7)===M).length,0,pm>0,pm<PM.length-1,A);
 const s=AD(M+'-01',-DW(M+'-01'));let h=[...'일월화수목금토'].map(w=>`<span class="wk">${w}</span>`).join('');
 for(let k=0;k<42;k++){const d=AD(s,k),inn=d.slice(0,7)===M;if(k&&k%7===0&&!inn)break;const a=inn?B.get(d)||[]:[],n=a.length>5?4:5;
  h+=`<div class="dd${!inn||d<D.date?' off':''}${a.length&&d===sd?' on':''}${a.length?' has':''}"${a.length?` data-d="${d}"`:''}>${a.length?`<button class="dn_" data-d="${d}" aria-label="${DK(d)} ${a.length}건"><i>${+d.slice(8)}</i><em class="${a.some(HOT)?'dl':''}">${a.length}건</em></button>`:`<i>${inn?+d.slice(8):''}</i>`}${a.slice(0,n).map(x=>`<button class="it" data-x="${AY.indexOf(x)}" aria-pressed="${pk===AY.indexOf(x)}">${LB(x)}</button>`).join('')}${a.length>n?`<button class="it m" data-d="${d}">외 ${a.length-n}건</button>`:''}</div>`}
 $('cg').innerHTML=h;calD()}
const wyS=v=>{if(wv)ww=WJ(v);else{const q=PY.find(x=>FT(x)&&x.c.pay.startsWith(v));pm=Math.max(0,q?PM.indexOf(q.c.pay.slice(0,7)):PM.findIndex(m=>m.startsWith(v)));if(v.length>4)wo=0}pk=LON()?'L':null;cal()};
$('cm').onchange=e=>{if(e.target.matches('.ys')){wyS(e.target.value);$('cm').querySelector('.ys')?.focus()}};
$('cal').onclick=e=>{const b=e.target.closest('button,.dd.has');if(!b||$('cd').contains(e.target)&&!$('cd').contains(b))return;const z=b.dataset;if(z.wk){wo^=1;cal()}else if(z.wy){wyS(z.wy);$('cm').querySelector(`[data-wy="${z.wy}"]`)?.focus()}else if(z.wg){wo=0;ww=z.wg;pk=LON()?'L':null;cal()}else if(z.w){wo=0;ww=AD(ww,+z.w);pk=LON()?'L':null;cal()}else if(z.wv){wo=0;if(z.wv==='0'){if(wv){wv=0;const q=PY.find(x=>FT(x)&&x.c.pay>=ww&&x.c.pay<=AD(ww,6));pm=Math.max(0,PM.indexOf((q?q.c.pay:TH(ww)).slice(0,7)))}}else{wv=1;ww=z.wv}pk=LON()?'L':null;cal()}else if(z.go_){ww=MO(z.go_);pk=LON()?'L':z.go_;cal()}else if(z.m){wo=0;pm=Math.max(0,Math.min(PM.length-1,pm+ +z.m));pk=LON()?'L':null;cal()}else if(z.x!=null||z.d){const same=wv&&phone()&&z.x!=null&&pk===+z.x&&!$('cd').contains(b);pk=same?null:z.x!=null?+z.x:z.d;if(wv&&z.x!=null&&!same&&AY[pk].c.pay){const q=AY[pk].c.pay,w=DW(q)===6?AD(q,-5):MO(q);if(w!==ww&&q!==AD(ww,-1))ww=w}cal();if(phone()&&!same)$('cd').scrollIntoView({behavior:'smooth',block:'nearest'})}else if(z.id)go(z.id);else if(z.p)people(z.p)};
// 유증과 메자닌: v를 누르면 세부 종류를 고름. 하나도 안 고르면 꺼지고, 일부만 고르면 이름 옆에 적음
const DP=[...$('ck').querySelectorAll('.dp')],SU=d=>[...d.querySelectorAll('[data-u]')].filter(x=>!x.parentElement.hidden),dpN=()=>DP.forEach(d=>{const t=d.querySelector('[data-t]'),u=SU(d),on=u.filter(x=>x.checked);t.nextElementSibling.textContent=(t.dataset.t==='u'?'유증':'메자닌')+(t.checked&&on.length<u.length?' '+on.map(x=>x.parentElement.textContent.trim()).join(', '):'')}),dpX=k=>DP.forEach(d=>{const o=d===k;d.querySelector('.mnu').hidden=!o;d.querySelector('.vv').setAttribute('aria-expanded',o)}),dpA=()=>{DP.forEach(d=>SU(d).forEach(x=>x.checked=true));dpN()};
if(!PY.some(x=>UK(x)==='g'))$('ck').querySelector('[data-u=g]').parentElement.hidden=true;
$('ck').onclick=e=>{const b=e.target.closest('.vv');if(b)dpX(b.getAttribute('aria-expanded')==='true'?null:b.parentElement)};document.addEventListener('click',e=>{if(!e.target.closest('.dp'))dpX(null)});document.addEventListener('keydown',e=>{if(e.key==='Escape')dpX(null)});
$('ck').onchange=e=>{const d=e.target.closest('.dp');if(d){const t=d.querySelector('[data-t]'),u=SU(d);if(e.target===t){if(t.checked&&!u.some(x=>x.checked))u.forEach(x=>x.checked=true)}else t.checked=u.some(x=>x.checked);dpN()}pk=LON()?'L':null;cal()};
$('t6').hidden=!PY.length;$('t6').onclick=()=>{tab(6);cal()};
$('t5').hidden=!FR.length;$('t5').onclick=()=>{tab(5);fnd()};
$('ovl').addEventListener('toggle',e=>{const d=e.target,k=d.dataset?.k;if(k&&d.open){const b=d.querySelector('.in');if(!b.innerHTML)b.innerHTML=ovin(omap.get(k))}},true);
const sqS=v=>{sq=v.trim();ov();$('ov').scrollTop=0};$('q2').oninput=()=>{clearTimeout(sqt);sqt=setTimeout(()=>sqS($('q2').value),160)};$('q2').onkeydown=e=>{if(e.key==='Enter'&&!e.isComposing){clearTimeout(sqt);sqS($('q2').value)}else if(e.key==='Escape'){clearTimeout(sqt);$('q2').value='';sqS('')}};
$('ovl').onclick=e=>{const b=e.target.closest('button');if(!b)return;if(b.dataset.q){$('q2').value=b.dataset.q;sqS(b.dataset.q);$('pq3').scrollIntoView({block:'start'});return}if(b.dataset.id)go(b.dataset.id);else if(b.dataset.p)people(b.dataset.p);else if(b.dataset.j){const t=(()=>{const i=og.findIndex(x=>x.k===b.dataset.j);if(i>=0&&Math.floor(i/50)!==ovp)ov(Math.floor(i/50));return[...$('ovl').children].find(x=>x.dataset.k===b.dataset.j)})();if(t){t.open=true;t.scrollIntoView({block:'start'})}else people(omap.get(b.dataset.j).name)}};
$('os').onclick=e=>{const b=e.target.closest('button');if(!b)return;ok=b.dataset.k;[...$('os').children].forEach(x=>x.setAttribute('aria-pressed',x===b));ov()};$('oy').onchange=$('of').onchange=()=>ov();$('ovs').onclick=e=>{const b=e.target.closest('button');if(b){osr=b.dataset.o;ov()}};$('ovg').onclick=e=>{const b=e.target.closest('[data-g]');if(b){ov(+b.dataset.g);$('ov').scrollTop=0;$('on').scrollIntoView({block:'start'})}};
$('back').onclick=()=>history.back();$('th').onchange=()=>{open.clear();draw();side()};$('dp').onchange=()=>{DPN=DPU=+$('dp').value;if(HS){HS.d=DPN;HW(HS)}open.clear();dpS();draw();side()};if(phone())$('stage').after($('leg'));$('fit').onclick=fit;$('zi').onclick=()=>zoom(1.25);$('zo').onclick=()=>zoom(.8);
$('side').onclick=e=>{const b=e.target.closest('button');if(!b)return;if(b.dataset.id)go(b.dataset.id);else if(b.dataset.co)people(b.dataset.co,1);else if(b.dataset.p)people(b.dataset.p)};
const V=$('v'),pt=new Map;let moved=0,hitEl=null;
const act=t=>{const g=t?.closest?.('g[data-id],g[data-more],g[data-fold]');if(!g)return;if(g.dataset.fold){open.delete(g.dataset.fold);draw();return}if(g.dataset.more){open.add(g.dataset.more);draw()}else go(g.dataset.id)};
V.onpointerdown=e=>{if(!pt.size){moved=0;hitEl=e.target}pt.set(e.pointerId,[e.clientX,e.clientY]);V.setPointerCapture(e.pointerId);V.classList.add('drag')};
V.onpointermove=e=>{const o=pt.get(e.pointerId);if(!o)return;const r=V.getBoundingClientRect(),n=[e.clientX,e.clientY];if(pt.size===1){moved+=Math.abs(n[0]-o[0])+Math.abs(n[1]-o[1]);view[0]-=(n[0]-o[0])/r.width*view[2];view[1]-=(n[1]-o[1])/r.height*view[3];setV()}
 else{moved=99;const q=[...pt].find(([k])=>k!==e.pointerId)[1],l=(a,b)=>Math.hypot(a[0]-b[0],a[1]-b[1]);zoom(l(n,q)/Math.max(1,l(o,q)),(n[0]+q[0])/2-r.left,(n[1]+q[1])/2-r.top)}pt.set(e.pointerId,n)};
V.onpointerup=e=>{pt.delete(e.pointerId);if(!pt.size){V.classList.remove('drag');if(moved<6)act(hitEl)}};V.onpointercancel=e=>{pt.delete(e.pointerId)};
V.onkeydown=e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();act(e.target)}};
V.addEventListener('wheel',e=>{e.preventDefault();const r=V.getBoundingClientRect();zoom(Math.exp(-e.deltaY*.0015),e.clientX-r.left,e.clientY-r.top)},{passive:false});
function savePng(el,box,nm){const s=el.cloneNode(true),[x,y,w,h]=box,c=pal();s.removeAttribute('style');s.setAttribute('viewBox',box.join(' '));s.setAttribute('width',w*2);s.setAttribute('height',h*2);s.setAttribute('xmlns','http://www.w3.org/2000/svg');s.setAttribute('font-family','Noto Sans KR,Malgun Gothic,Apple SD Gothic Neo,sans-serif');s.insertAdjacentHTML('afterbegin',`<rect x="${x}" y="${y}" width="${w}" height="${h}" fill="${c.bg}"/>`);
 const im=new Image;im.onload=()=>{const k=document.createElement('canvas');k.width=w*2;k.height=h*2;k.getContext('2d').drawImage(im,0,0);const a=document.createElement('a');a.download=G.get(cur).n.replace(/[^0-9A-Za-z가-힣]/g,'')+nm+'.png';a.href=k.toDataURL('image/png');a.click()};im.src='data:image/svg+xml;charset=utf-8,'+encodeURIComponent(new XMLSerializer().serializeToString(s))}
$('png').onclick=()=>savePng(V,box,'_지분구조');
// 같은 이름을 셋으로 나눔: 출생연월까지 같은 기록(한 카드), 출생연월이 없어 동명이인일 수 있는 기록, 출생연월이 달라 다른 사람인 기록
const UN='<span class="un">(생년월일 미기재, 동명이인 가능성)</span>',NM=new Map;D.people.forEach(p=>NM.has(p.name)?NM.get(p.name).push(p):NM.set(p.name,[p]));
// 공시에 적힌 이름으로 지도 속 회사나 사람을 찾음. 사람은 출생연월까지 같을 때만 이음
const IDS=new Map;D.nodes.forEach(n=>{if(n.k==='person')return;const k=NK(n.n);if(!IDS.has(k)||D.meta[n.id])IDS.set(k,n.id)});
const CO=(n,id=IDS.get(NK(n)))=>id?`<button class="gl" data-id="${E(id)}" title="지분 구조 보기">${E(n)}</button>`:E(n),PID=p=>p.birth?[...G.values()].find(n=>n.k==='person'&&n.n===p.name&&n.id.endsWith(':'+p.birth))?.id:null;
const cos=p=>new Set([...p.jobs,...(p.roles||[])].map(j=>j.co)).size;
const role=(j,t)=>`<div class="c"><b>${CO(j.co)}${t===1?UN:''}</b>${J([j.role,j.detail])}<div class="m">${E(j.from===j.to?j.from:j.from+' ~ '+j.to)} ${j.src||'5% 보고'}에 기재${L(j.no)}</div></div>`;
const roles=a=>!a?.length?'':a.slice(0,6).map(j=>role(j)).join('')+(a.length>6?`<details><summary>기록 ${a.length-6}건 더 보기</summary>${a.slice(6).map(j=>role(j)).join('')}</details>`:'');
const weak=p=>p.jobs.map(j=>role({co:j.co,role:j.pos,detail:j.duty,from:j.from,to:j.to,no:j.no,src:'정기보고서'},1)).join('')+(p.roles||[]).map(j=>role(j,1)).join('');
function person(p){const S=NM.get(p.name),un=p.birth?S.filter(o=>!o.birth):[],ot=S.filter(o=>o!==p&&o.birth),n=un.reduce((a,o)=>a+o.jobs.length+(o.roles||[]).length,0);
 return `<section class="p"><h2>${E(p.name)}${p.birth?` <span class="by">(${E(p.birth)} 출생)</span>`:S.length>1?UN:'<span class="un">(생년월일 미기재)</span>'}</h2><div class="m">회사 ${cos(p)}곳</div>${LK(PID(p))?`<button class="gs" data-id="${E(PID(p))}">지분 구조 보기</button>`:''}`+body(p)+(n?`<details class="uw"><summary>이름만 같은 기록 ${n}건 보기</summary><p class="m">공시에 생년월일이 없어 위 사람과 같은 사람인지 알 수 없습니다.</p>${un.map(weak).join('')}</details>`:'')+(ot.length?`<p class="m">이름은 같지만 출생연월이 다른 사람: ${ot.slice(0,6).map(o=>`${E(o.birth)} 출생 (${E([...new Set([...o.jobs,...(o.roles||[])].map(j=>j.co))].slice(0,2).join(', '))})`).join(', ')}${ot.length>6?` 외 ${ot.length-6}명`:''}</p>`:'')+'</section>'}
const body=p=>''+p.jobs.map(j=>`<div class="c"><b>${CO(j.co)}</b>${J([j.pos,j.reg,j.duty])}<div class="m">${E(j.from===j.to?j.from:j.from+' ~ '+j.to)}에 기재${j.term?', 재직기간 '+E(j.term):''}${L(j.no)}</div>`+(j.career?`<details><summary>주요 경력</summary>${E(j.career)}</details>`:'')+`<details><summary>같은 보고서에 나온 임원</summary>${j.peers.length?j.peers.map(E).join(', '):'없음'}</details></div>`).join('')+roles(p.roles);
function show(ps,hs,empty){const c=80;$('out').innerHTML=(ps.length?`<p class="m">인물 ${ps.length}명${ps.length>c?' (앞 '+c+'명 표시)':''}</p>`+ps.slice(0,c).map(person).join(''):'')+(hs.length?`<section class="p"><h2>주주·계약 기록</h2><div class="m">이름만으로 찾은 기록입니다. 같은 사람이나 같은 법인인지는 원문 확인이 필요합니다.${hs.length>c?' 앞 '+c+'건만 표시.':''}</div>${hs.slice(0,c).map(h=>`<div class="c"><b>${CO(h.name)} <span style="font-weight:400">(${CO(h.co)})</span></b>${J([h.kind,h.detail])}<div class="m">${E(h.when)}${L(h.no)}</div></div>`).join('')}</section>`:'')||`<p>${E(empty)}</p>`}
function people(s,co){PA=[s,co];const q=Q(s);tab(2);$('sug').innerHTML='';$('q').value='';const nmd=new Set(D.people.filter(p=>p.birth&&!co&&Q(p.name).includes(q)).map(p=>p.name));show(D.people.filter(p=>(p.birth||!nmd.has(p.name))&&(co?p.jobs.some(j=>Q(j.co)===q):Q(p.name).includes(q)||p.jobs.some(j=>Q(j.co).includes(q))||(p.roles||[]).some(j=>Q(j.co+j.role).includes(q)))).sort((a,b)=>co?0:Q(b.name).includes(q)-Q(a.name).includes(q)),co?[]:D.holders.filter(h=>Q(h.name).includes(q)),'수집한 회사 안에서는 찾지 못했습니다.');$('ppl').scrollTop=0}
$('out').onclick=e=>{const b=e.target.closest('[data-id]');if(b)go(b.dataset.id)};
$('multi').onclick=()=>$('t2').click();
for(const[I,S]of[[$('q'),$('sug')]]){I.oninput=()=>{const q=Q(I.value);if(!q){S.innerHTML='';return}
 const a=[...G.values()].filter(n=>Q(n.n).includes(q)||n.code===q).sort((x,y)=>(!!D.meta[y.id]-!!D.meta[x.id])||(y.i.length+y.o.length)-(x.i.length+x.o.length)).slice(0,8),pm=new Map;for(const p of D.people)if(Q(p.name).includes(q))pm.set(p.name,pm.get(p.name)||p.jobs.length>0);const b=[...pm].slice(0,6),gn=new Set(a.map(n=>Q(n.n))),hc=[...new Set(D.holders.filter(h=>h.b&&Q(h.name).includes(q)&&!gn.has(Q(h.name))).map(h=>h.name))].filter(n=>!pm.has(n)).slice(0,6);
 const ar=a.filter(n=>n.k!=='person'),ap=a.filter(n=>n.k==='person'),nb=n=>`<button data-id="${E(n.id)}">${E(n.n)}<span class="m">${n.k==='person'?'개인, 구조도':MK(n)}</span></button>`;
 S.innerHTML=ar.map(nb).join('')+b.map(([n,x])=>`<button data-p="${E(n)}">${E(n)}<span class="m">${x?'임원 이력':'공시 속 인물'}</span></button>`).join('')+ap.map(nb).join('')+hc.map(n=>`<button data-p="${E(n)}">${E(n)}<span class="m">공시 기록</span></button>`).join('')||'<p class="m" style="padding:0 14px">찾지 못했습니다</p>'};
S.onclick=e=>{const b=e.target.closest('button');if(!b)return;S.innerHTML='';b.dataset.id?go(b.dataset.id):people(b.dataset.p)};
I.onkeydown=e=>{if(e.key==='Enter')S.querySelector('button')?.click();if(e.key==='Escape')S.innerHTML=''};
document.addEventListener('click',e=>{if(e.target.closest('.s')!==I.parentElement)S.innerHTML=''});}
const thm=v=>{document.documentElement.dataset.t=v;for(const b of document.querySelectorAll('.thm')){const t=v==='d'?'밝은 화면으로':'어두운 화면으로';b.setAttribute('aria-label',t);b.title=t;const x=b.querySelector('span');if(x)x.textContent=t}if(cur)draw(1);if(!$('grp').hidden)grpDraw()};
for(const b of document.querySelectorAll('.thm'))b.onclick=()=>{const v=dark.matches?'l':'d';try{localStorage.setItem('jt',v)}catch{}thm(v)};matchMedia('(prefers-color-scheme:dark)').addEventListener('change',e=>{let v;try{v=localStorage.getItem('jt')}catch{}if(!v)thm(e.matches?'d':'l')});thm(dark.matches?'d':'l');addEventListener('resize',()=>{if(!$('cal').hidden){cdH();cdP()}if(!$('map').hidden&&cur)fit()});
const T=D.T,DT=d=>+d.slice(5,7)+'.'+(+d.slice(8,10));let days=7;
const mn=o=>{document.querySelector('.tabs').classList.toggle('on',o);$('mn').setAttribute('aria-expanded',o)};$('mn').onclick=e=>{e.stopPropagation();mn($('mn').getAttribute('aria-expanded')!=='true')};document.addEventListener('click',()=>mn(false));document.addEventListener('keydown',e=>{if(e.key==='Escape')mn(false)});
$('t0').onclick=()=>tab(0);$('home').onclick=()=>{$('q').value='';$('sug').innerHTML='';tab(7);scrollTo(0,0)};
const TOP=5,MR=(id,n,op)=>n>TOP?`<button class="mr" data-more="${id}">${op?'접기':`더보기 (${n-TOP}건 더)`}</button>`:'';let mvo=0;


function mv(){const lim=new Date(new Date(D.date)-days*864e5).toISOString().slice(0,10);let a=T.l.filter(x=>x.d>=lim&&(days||x.d===D.date));if($('srt').checked)a=[...a].sort((p,q)=>Math.abs(q.v-(q.b??(q.nw?0:q.v)))-Math.abs(p.v-(p.b??(p.nw?0:p.v))));
 $('cnt').textContent=`${new Set(a.map(x=>x.i)).size}개사 ${a.length}건`;
 const N_=a.length;if(!mvo)a=a.slice(0,TOP);$('mv').innerHTML=(a.length?'<div class="row th"><span>회사</span><span>보고자</span><span class="num was">직전</span><span class="num">이번</span><span class="num">증감</span><span class="num">공시일</span><span class="wc">원문</span></div>':'')+a.map(x=>{const f=x.b==null?0:x.v-x.b;const s=x.b==null?(x.nw?'<span class="up">신규</span>':'<span class="m">직전 미기재</span>'):Math.abs(f)<.005?'<span class="m">변동 없음</span>':`<span class="${f>0?'up':'dn'}">${f>0?'▲':'▼'} ${Math.abs(f).toFixed(2)}</span>`;
 return `<div class="row"><button class="co" data-id="${E(x.i)}">${E(G.get(x.i).n)}</button><span>${E(x.w)}</span><span class="num was">${x.b==null?'':P(x.b)}</span><b class="num">${P(x.v)}</b><span class="num">${s}</span><span class="num m dt">${DT(x.d)}</span><span class="wc">${WB(x.r)}</span></div>`}).join('')+MR('m',N_,mvo)+(a.length?'':'<p class="m">이 기간에는 변동이 없습니다.</p>')}
// 오늘 볼 것: 가장 가까운 납입일, 마지노선 임박, 최대주주 변경 예정
const PC=PY.filter(x=>!SL(x)),DL=AY.filter(SL),nd=PC[0]?.c.pay,HM=PC.filter(x=>ML(x)==='마지노선 임박'),NW=PC.filter(x=>x.c.d>=AD(D.date,-7)).sort((a,b)=>a.c.d<b.c.d?1:a.c.d>b.c.d?-1:b.v-a.v),NP=PC.filter(x=>x.c.pay===nd),HL=HM.map(x=>AM(x.c.a,6)).sort()[0];
$('tl').innerHTML=[['납입 예정',NP.length,nd?(nd===D.date?'오늘':DK(nd)):'예정 없음','p'],['마지노선 임박',HM.length,HL?`빠르면 ${+HL.slice(5,7)}월 ${+HL.slice(8)}일`:'해당 없음','m'],['최대주주 변경\u00a0예정',DL.length,DL[0]?.c.pay?`빠르면 ${+DL[0].c.pay.slice(5,7)}월 ${+DL[0].c.pay.slice(8)}일`:DL.length?'날짜 미정':'해당 없음','s']].map(([a,n,u,k])=>`<button data-k="${k}"${n?'':' disabled'}><span class="a">${a}</span><b>${n}<small>건</small></b><span class="u">${u}</span></button>`).join('');
$('tl').onclick=e=>{const b=e.target.closest('button');if(!b)return;const k=b.dataset.k,x=(k==='p'?NP:k==='m'?HM:DL)[0];$('ck').querySelectorAll('[data-t]').forEach(x=>x.checked=(x.dataset.t==='s')===(k==='s'));dpA();$('c3').checked=false;$('c5').checked=k==='m';$('c7').checked=false;pm=Math.max(0,PM.indexOf((x.c.pay||'').slice(0,7)));pk=k==='p'?nd:'L';wv=1;wo=0;ww=x.c.pay?MO(x.c.pay):W0;tab(6);cal();scrollTo(0,0)};
// 최근 변동: 주가 급변동, 새로 나온 조달, 최대주주 변경, 지분 변동(mv), 납입일 연기
const nm_=i=>`<b class="co">${E(G.get(i).n)}</b>`,op_={},BY=x=>x.c.w.length?E(x.c.w[0][0])+(x.c.w.length>1?` <span class="m">외 ${x.c.w.length-1}</span>`:''):'<span class="m">주주 대상</span>',PD=x=>(x.c.pay.slice(0,4)!==D.date.slice(0,4)?x.c.pay.slice(2,4)+'.':'')+DT(x.c.pay),Q4={
 r:{t:'주가 급변동',a:Object.entries(D.cap?.r||{}).filter(([i,v])=>Math.abs(v[0])>=10&&G.has(i)).map(([i,v])=>({i,v})).sort((a,b)=>Math.abs(b.v[0])-Math.abs(a.v[0])),d:n=>D.cap?`${CD} 종가가 전날보다 10% 넘게 움직인 ${n}개사`:'',h:['회사','=등락률','=종가','=시총'],r:x=>[nm_(x.i),`=<span class="${x.v[0]>0?'up':'dn'}">${x.v[0]>0?'▲':'▼'} ${Math.abs(x.v[0]).toFixed(2)}%</span>`,'='+x.v[1].toLocaleString()+'원','='+(CP[x.i]?WT(CP[x.i]):'')],z:'10% 넘게 움직인 곳이 없습니다.'},
 n:{t:'새로 나온 조달',a:NW,d:n=>`최근 1주일 ${n}건${n?` ${WT(NW.reduce((t,x)=>t+x.v,0))}`:''}`,h:['회사','종류','인수자','=납입일','=공시일'],r:x=>[nm_(x.i),`${SK(x.c.y)} ${E(x.c.t||'')}`,BY(x),'='+PD(x),`=<span class="m dt">${DT(x.c.d)}</span>`],o:x=>x.c.no,z:'최근 1주일 안에 새로 결정한 조달이 없습니다.'},
 b:{t:'최대주주가 바뀐 회사',a:T.big.filter(x=>x.d>=AD(D.date,-30)),d:n=>`최근 한 달 ${n}건`,h:['회사','이전 최대주주','새 최대주주','=변경일'],r:x=>[nm_(x.i),E(x.a||'미기재'),`<b class="now">${E(x.b)}</b>`,`=<span class="m dt">${DT(x.d)}</span>`],o:x=>x.r,z:'최근 한 달 안에 확인된 변경이 없습니다.'},
 d:{t:'납입일을 또 미룬 회사',a:[...Object.entries(D.cb||{}),...Object.entries(D.op||{})].flatMap(([i,a])=>G.has(i)?a.filter(c=>c.ld>=AD(D.date,-7)).map(c=>({i,c})):[]).sort((a,b)=>a.c.ld<b.c.ld?1:a.c.ld>b.c.ld?-1:b.c.lt-a.c.lt),d:n=>`최근 1주일 ${n}건`,h:['회사','종류','인수자','=이전 납입일','=새 납입일','=연기','=공시일'],r:x=>[nm_(x.i),`${SK(x.c.y)} ${E(x.c.t)}`,BY(x),'='+DT(x.c.lp),`=<b>${PD(x)}</b>`,`=<b class="${x.c.lt>2?'dl':''}">${x.c.lt}번</b>`,`=<span class="m dt">${DT(x.c.ld)}</span>`],o:x=>x.c.no,z:'최근 1주일 안에 납입일을 미룬 곳이 없습니다.'}};
function q4(k){const p=Q4[k],cl=v=>v[0]==='='?`<span class="num">${v.slice(1)}</span>`:`<span>${v}</span>`;$('q-'+k).innerHTML=`<div class="hd"><h2>${p.t}</h2></div><p class="m">${p.d(p.a.length)}</p>`+(p.a.length?`<div class="row th">${p.h.map(cl).join('')}${p.o?'<span class="wc">원문</span>':''}</div>`+(op_[k]?p.a:p.a.slice(0,TOP)).map(x=>p.o?`<div class="row" data-id="${E(x.i)}" role="button" tabindex="0">${p.r(x).map(cl).join('')}<span class="wc">${WB(p.o(x))}</span></div>`:`<button class="row" data-id="${E(x.i)}">${p.r(x).map(cl).join('')}</button>`).join('')+MR(k,p.a.length,op_[k]):`<p class="m nn">${p.z}</p>`)}
for(const k in Q4)q4(k);
$('day').onkeydown=e=>{if(e.key==='Enter'&&e.target.matches('div.row[data-id]')){go(e.target.dataset.id);fit()}};
$('day').onclick=e=>{if(e.target.closest('a'))return;const k=e.target.closest('[data-more]');if(k){const m=k.dataset.more;if(m==='m'){mvo=!mvo;mv()}else{op_[m]=!op_[m];q4(m)}return}const b=e.target.closest('#day .row[data-id],#day .row [data-id]');if(b){go(b.dataset.id);fit()}};
$('seg').onclick=e=>{const b=e.target.closest('button');if(!b)return;days=+b.dataset.n;mvo=0;[...$('seg').children].forEach(x=>x.setAttribute('aria-pressed',x===b));mv()};$('srt').onchange=mv;mv();
const st=D.start||Object.keys(D.meta).filter(k=>G.has(k)).sort((a,b)=>G.get(b).i.length+G.get(b).o.length-G.get(a).i.length-G.get(a).o.length)[0];if(st)go(st);tab(7);if(st){}else $('side').textContent='표시할 지분 관계가 없습니다.';
</script></body></html>
"""
tail = "_시험" if 시험실행 else ""
html_file, xlsx_file = f"지분인물지도{tail}.html", f"지분인물_원자료{tail}.xlsx"
with open(html_file, "w", encoding="utf-8") as f:
    f.write(PAGE.replace("__DATA__", json.dumps(data, ensure_ascii=False).replace("<", "\\u003c")))
bad = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
with pd.ExcelWriter(xlsx_file) as w:
    for title, df in [("최대주주판정", pd.DataFrame(verdict).astype(object).fillna("").astype(str)), ("본문인물", pd.DataFrame(found).drop_duplicates()), ("임원", execs), ("최대주주", holders), ("최대주주변동", changes), ("5%보고", bigs), ("메자닌 증자 인수자", pd.DataFrame(cb_rows)), ("타법인출자", invs)]:
        df.apply(lambda c: c.map(lambda v: bad.sub("", str(v)))).to_excel(w, sheet_name=title, index=False)
import shutil
for f in (html_file, xlsx_file): shutil.copy(f, SAVE)
print(f"손으로 넣은 관계 {len(hand)}건: 공시 원문으로 연결 {len(hand) - len(web)}건, 공시를 찾지 못해 보도로 남은 것 {len(web)}건")
for e in web: print(f"  공시 미확인: {nodes[e['s']]['n']} → {nodes[e['t']]['n']} {e['p']}%")
body_only = sum(1 for p in people.values() if not p["jobs"])
print(f"완성: 회사·주주 {len(nodes)}곳, 지분 관계 {len(edges)}건, 인물 {len(people)}명(이 가운데 공시 본문에서 새로 찾은 인물 {body_only}명), 5% 보고 {len(good)}건, 메자닌/증자 {len(issue)}건(철회·취소로 뺀 것 {lost}건)")
print(f"구글 드라이브 '지분인물지도' 폴더에도 저장했습니다: {html_file}, {xlsx_file}")

# ---- 비밀번호로 잠근 화면 만들기 ----
if len(people) < 1000 or len(edges) < 500 or len(info) < len(targets) - 3:
    raise SystemExit("모은 자료가 평소보다 너무 적어 화면을 바꾸지 않았습니다. 기존 화면은 그대로 있습니다.")
import base64, zlib
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
from cryptography.hazmat.primitives import hashes
salt, iv = os.urandom(16), os.urandom(12)
key = PBKDF2HMAC(hashes.SHA256(), 32, salt, 600000).derive(VIEW.encode())
packed = gzip.compress(open(html_file, "rb").read())
b64 = lambda b: base64.b64encode(b).decode()
lock = open("lock.html", encoding="utf-8").read()
os.makedirs("site", exist_ok=True)
for f in os.listdir("icon"): shutil.copy(f"icon/{f}", f"site/{f}")          # 휴대폰 홈 화면과 북마크용 아이콘
with open("site/index.html", "w", encoding="utf-8") as f:
    f.write(lock.replace("__SALT__", b64(salt)).replace("__IV__", b64(iv)).replace("__BODY__", b64(AESGCM(key).encrypt(iv, packed, None))))
if extra: say(f"새로 더한 회사 {len(extra)}곳 중 화면에 들어간 곳 {len(ready)}곳, 아직 받는 중 {len(wait)}곳, 공시가 끊겨 뺀 곳 {len(gone_co)}곳" + (" (다음 실행 때 이어받습니다)" if wait else ""))
say(f"2006년까지 넓힌 회사 {len(old_ok)}곳" + ("" if extra <= ready else " (새 회사를 모두 받은 뒤 시작)") + f", 옛 공시 {sum(1 for n in need if n not in recent)}건")
_sum = {t: (m.get("sum") or 0) + sum(e["p"] or 0 for (a, b), e in edges.items() if b == t and e["k"] in "5h" and not e.get("g") and not e.get("m") and not e.get("pot")) for t, m in meta.items()}
say(f"점검: 주주 합계 100% 초과 {sum(1 for v in _sum.values() if v > 100.5)}곳, 옛 신고를 뺀 곳 {sum(1 for m in meta.values() if m.get('old'))}곳, 최대주주 확인 필요 {sum(1 for m in meta.values() if m.get('chk'))}곳, 전환하면 앞서는 곳 {sum(1 for m in meta.values() if any(c[3] != 'deal' for c in m.get('cvt', [])))}곳, 바뀔 예정 {sum(1 for m in meta.values() if any(c[3] == 'deal' for c in m.get('cvt', [])))}곳")
say(f"오늘 DART 조회 {used['n']}번")
say(f"완료: 회사 {len(info)}곳, 5% 보고 {len(good)}건, 인물 {len(people)}명, 새로 받은 본문 {len(todo) - len([n for n in todo if n not in have_doc])}건, 못 받은 본문 {len(miss)}건")
say(f"발행 결정 공시 {len(issues)}건 중 인수자 표가 있는 것 {sum(1 for d in issues.values() if d['inv'])}건, 읽지 못한 것 {len(odd2)}건, 화면에 넣은 것 {len(issue)}건, 철회로 뺀 것 {lost}건")

