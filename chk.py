# 최대주주 확인 필요로 나온 회사의 판정 근거(받아둔 공시에서 읽은 값)를 모아 공개키로 잠가 기록에 남김. 회사·인물 이름은 드러내지 않음. pilot.py가 update.py를 돌린 뒤에 부름
import base64, gzip, json, subprocess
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
code_ = {n["id"]: n.get("code") for n in data["nodes"]}; name_ = {n["id"]: n["n"] for n in data["nodes"]}; out_ = []
for t, m in data["meta"].items():
    if not m.get("chk") and not m.get("cvt"): continue
    cc = next((c for c, v in targets.items() if v[1] == code_.get(t)), None)
    out_.append(dict(co=m["co"], code=code_.get(t), meta=m, verdict=next((v for v in verdict if v["회사"] == m["co"]), None),
        edges=[dict(e, name=name_.get(e["s"])) for e in data["edges"] if e["t"] == t],
        big=[dict(no=r["no"], date=r["date"], name=r["name"], rate=r["rate"], votes=r.get("votes"), before=r["before"], why=r["why"], kind=(r["p"] or {}).get("kind"), shares=(r["p"] or {}).get("shares"), hold=[(h.get("name"), h.get("relate"), h.get("votes"), h.get("rate")) for h in (r["p"] or {}).get("hold", [])][:40]) for r in good if r["cc"] == cc][-15:],
        moves=[(no, moves[no]["date"], {k: v for k, v in moves[no].items() if isinstance(v, (str, int, float, tuple))}) for no in moves if need[no]["cc"] == cc][-4:],
        reg=holders[holders["종목코드"] == code_.get(t)].tail(60).to_dict("records")))
open("r.gz", "wb").write(gzip.compress(json.dumps(out_, ensure_ascii=False, default=str).encode(), 9)); open("c.pem", "w").write(CERT)
o_ = subprocess.run("openssl cms -encrypt -binary -aes256 -in r.gz -outform DER -out r.enc c.pem".split(), capture_output=True, text=True)
if o_.returncode: raise SystemExit("잠그지 못함")
b_ = base64.b64encode(open("r.enc", "rb").read()).decode()
for i in range(0, len(b_), 4000): say("ENC " + b_[i:i+4000])
say(f"CHKN {len(out_)}")
# 두 회사 이름이 한 이름으로 붙은 것으로 보이는 곳과 그 근거 표 (이름은 잠가서만 남김)
def glued(n_):
    w = str(n_).split(); k = norm(n_)
    if k in official: return ""
    if len(w) > 1 and any(norm(x) in official for x in w): return "빈칸"
    for i in range(3, len(k) - 2):
        a, b = k[:i], k[i:]
        if b.startswith(a) or (a in official and b in official): return "붙음"
    return ""
bad_ = {i: (n["n"], glued(n["n"])) for i, n in nodes.items() if n["k"] != "person" and glued(n["n"])}; ev_ = []
for e in edges.values():
    if e["s"] in bad_ or e["t"] in bad_: ev_.append(dict(s=nodes[e["s"]]["n"], t=nodes[e["t"]]["n"], p=e["p"], k=e["k"], d=e["d"], w=e["w"], r=e["r"]))
subs_ = {no: dict(co=targets[need[no]["cc"]][0], name=parsed[no]["name"], subs=parsed[no]["subs"], members=parsed[no]["members"][:20]) for no in {x["r"] for x in ev_} if parsed.get(no)}
open("r.gz", "wb").write(gzip.compress(json.dumps(dict(dlt={n_: text(sale_['docs'].get(n_) or '')[:5000] for n_ in sale_['items'] if not sale_docs.get(n_)}, dl=soon, dlx=[dict(co=targets[r_['cc']][0], no=n_, nm=r_['nm'], p={k: v for k, v in (sale_docs.get(n_) or {}).items()} or None) for n_, r_ in sorted(sale_['items'].items())], nomkt=[(n['n'], n.get('code')) for n in nodes.values() if n['k'] == 'listed' and not n.get('m')], twin=[(nodes[t]['n'], x_['p'], nodes[x_['s']]['n'], nodes[x_['s']]['k'], nodes[y_['s']]['n'], nodes[y_['s']]['k'], x_['r'], y_['r']) for t in nodes for es_ in [[e for e in edges.values() if e['t'] == t and e['p'] and nodes[e['s']]['k'] != 'person']] for i_, x_ in enumerate(es_) for y_ in es_[i_ + 1:] if abs(x_['p'] - y_['p']) < .015], near=[(n['n'], a) for k_, n in nodes.items() if n['k'] == 'corp' for a, c, cc in listed if len(norm(a)) >= 3 and k_.startswith(norm(a))], cap=data.get('cap'), cb1={k_: [c_ for c_ in v if c_['d'] >= str(today - datetime.timedelta(days=365))] for k_, v in data['cb'].items()}, late={code_.get(t): (m['co'], m.get('late'), m.get('loss')) for t, m in data['meta'].items() if m.get('late') or m.get('loss')}, alllate=[(issue_['co'], issue_['no'], late[k_]) for k_, issue_ in {q['root']: q for v in by_iss.values() for q in v}.items() if late.get(k_, {}).get('n', 0) > 2], rows=[(q['co'], q['d']['kind'], q['no'], q['date'], int(q['fix']), q['root'], q['d'].get('pay'), q['d'].get('was'), q['d']['total'], q['d']['seq'], q['d']['off'], q['d']['seen'], [norm(corp_name(i['name'])) for i in q['d']['inv']][:8]) for v in by_iss.values() for q in v if q['no'] > '2023'], bad=list(bad_.values()), edges=ev_, subs=subs_), ensure_ascii=False, default=str).encode(), 9))
o_ = subprocess.run("openssl cms -encrypt -binary -aes256 -in r.gz -outform DER -out r.enc c.pem".split(), capture_output=True, text=True)
if o_.returncode: raise SystemExit("잠그지 못함")
b_ = base64.b64encode(open("r.enc", "rb").read()).decode()
for i in range(0, len(b_), 4000): say("EN2 " + b_[i:i+4000])
say(f"CHKN2 {len(bad_)}")
