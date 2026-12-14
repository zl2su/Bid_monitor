#!/usr/bin/env python3
"""국방·ICT 입찰공고 수집기.

사용법:
  python3 run.py

API 키는 환경 변수 DATA_GO_KR_SERVICE_KEY (GitHub Actions 시크릿)를 읽고,
없으면 keys.json 의 data_go_kr_service_key 를 읽습니다. 키가 없으면
나라장터·국방전자조달 API 출처는 'API 키 대기'이고, 기관 게시판 수집은 계속됩니다.

출력:
  data/latest.json       전체 결과
  data/seen.json         신규 판정용 ID
  data/detail_cache.json 상세 페이지에서 읽은 마감·금액
  site/data.json         정적 페이지가 읽는 같은 결과
"""
import json, os, re, sys, time, concurrent.futures as cf
import history as life
from datetime import datetime, timedelta, timezone
from urllib.parse import quote
import requests, urllib3
urllib3.disable_warnings()

BASE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(BASE, "data")
SITE_DIR = os.path.join(BASE, "site")
os.makedirs(DATA, exist_ok=True)
os.makedirs(SITE_DIR, exist_ok=True)
KST = timezone(timedelta(hours=9))
NOW = datetime.now(KST)
with open(os.path.join(BASE, "config.json"), encoding="utf-8") as f:
    CFG = json.load(f)
UA = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
    "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7",
}
TO = CFG.get("http_timeout", 20)
KEY_WAIT = "API 키 대기"
DOMESTIC = "국내 대기"
KR_SITE = "IITP"
KR_API = "api:사전규격"

def load(p, d):
    try:
        with open(os.path.join(DATA, p), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return d

def dump(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, path)

def save(p, o):
    dump(os.path.join(DATA, p), o)

def service_key():
    """Actions 시크릿 DATA_GO_KR_SERVICE_KEY → 예전 이름 → 로컬 keys.json."""
    for name in ("DATA_GO_KR_SERVICE_KEY", "DATA_GO_KR_KEY"):
        k = (os.environ.get(name) or "").strip()
        if k:
            return k
    try:
        with open(os.path.join(BASE, "keys.json"), encoding="utf-8") as f:
            data = json.load(f)
        k = data.get("data_go_kr_service_key") or ""
    except Exception:
        k = ""
    return str(k).strip()

def redact(msg):
    """로그·JSON에 인증키가 남지 않도록 지웁니다. Actions 로그는 공개 저장소에서 보입니다."""
    msg = str(msg or "")
    key = service_key()
    if key and len(key) >= 8:
        msg = msg.replace(key, "***")
        enc = quote(key, safe="")
        if enc and enc != key:
            msg = msg.replace(enc, "***")
    msg = re.sub(r"((?:service|Service)Key=)[^&\s\"']+", r"\1***", msg)
    return msg

DETAIL_CACHE = load("detail_cache.json", {})

# ---------- helpers ----------
def clean(s): return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", s or "").replace("&nbsp;", " ").replace("&amp;", "&")).strip()

def text_of(html):
    html = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", html)
    return clean(html)

DT_RE = re.compile(r"(20\d\d|'\d\d|\d\d)\s*[./\-년]\s*(\d{1,2})\s*[./\-월]\s*(\d{1,2})\s*[.일]?\s*(?:\([^)]{1,4}\))?\s*(?:(\d{1,2})\s*[:시]\s*(\d{2})?)?")
def parse_dt(s):
    """다양한 날짜 문자열 -> 'YYYY-MM-DD HH:MM' (시간 없으면 'YYYY-MM-DD')"""
    if not s: return ""
    d = re.sub(r"\D", "", s) if len(s) <= 20 else ""
    if len(d) >= 12 and d.startswith("20"): return f"{d[0:4]}-{d[4:6]}-{d[6:8]} {d[8:10]}:{d[10:12]}"
    if len(d) == 8 and d.startswith("20"): return f"{d[0:4]}-{d[4:6]}-{d[6:8]}"
    m = DT_RE.search(s)
    if not m: return ""
    y = m.group(1).strip("'"); y = int(y) + 2000 if len(y) == 2 else int(y)
    try:
        mo, da = int(m.group(2)), int(m.group(3)); datetime(y, mo, da)
    except Exception: return ""
    out = f"{y:04d}-{mo:02d}-{da:02d}"
    if m.group(4) is not None and int(m.group(4)) < 24: out += f" {int(m.group(4)):02d}:{int(m.group(5) or 0):02d}"
    return out

def dt_obj(s, end_of_day=True):
    if not s: return None
    try:
        if len(s) > 10: return datetime.strptime(s, "%Y-%m-%d %H:%M").replace(tzinfo=KST)
        d = datetime.strptime(s, "%Y-%m-%d").replace(tzinfo=KST)
        return d + timedelta(hours=23, minutes=59) if end_of_day else d
    except Exception: return None

def fmt_amount(won):
    try: won = float(won)
    except Exception: return ""
    if won <= 0: return ""
    eok = won / 1e8
    return f"{eok:.1f}억원" if eok >= 0.1 else f"{won/1e4:,.0f}만원"

AMT_KEYS = r"(사업금액|배정예산|사업예산|소요예산|추정가격|기초금액|예정가격|사업비|예산액|예산|금액)"
def find_amount(t):
    for m in re.finditer(AMT_KEYS + r"[^0-9]{0,25}?([\d,]{5,})\s*원", t):
        v = int(m.group(2).replace(",", ""))
        if v >= 1_000_000: return fmt_amount(v)
    for m in re.finditer(AMT_KEYS + r"[^0-9]{0,25}?(\d+(?:\.\d+)?)\s*(억|백만|천만)\s*원", t):
        mult = {"억": 1e8, "백만": 1e6, "천만": 1e7}[m.group(3)]
        return fmt_amount(float(m.group(2)) * mult)
    return ""

def find_deadline(t):
    """'마감'이 들어간 첫 항목(입찰서 제출 마감일시 등)을 우선, 없으면 제출기한/기간(~) 순"""
    for pat in (r"(입찰서|입찰|제안서|투찰)[^.○]{0,20}마감\s*(일시|일자|일)?", r"마감\s*(일시|일자|일)", r"(접수|제출|등록)\s*마감", r"마감",
                r"제출\s*기한", r"(접수|제출)\s*기간[^0-9]{0,10}[^~]{0,30}~"):
        for m in re.finditer(pat, t):
            seg = t[m.end(): m.end() + 45]
            if "시작" in t[max(0, m.start() - 6): m.start()]: continue
            d = parse_dt(seg)
            if d: return d
    return ""

def kind_of(title, busi=""):
    t = title
    nt = "본공고"
    if re.search(r"사전\s*규격", t): nt = "사전규격"
    elif "재공고" in t: nt = "재공고"
    elif re.search(r"정정|변경", t): nt = "정정공고"
    elif "긴급" in t: nt = "긴급공고"
    b = busi
    if not b:
        if "공사" in t: b = "공사"
        elif re.search(r"구매|임차|도입|물품", t) and "용역" not in t: b = "물품"
        else: b = "용역"
    return f"{nt} {b}".strip()

def strip_prefix(title):
    return re.sub(r"^\s*(\[[^\]]{1,20}\]\s*|\([^)]{0,12}공고[^)]{0,6}\)\s*)+", "", title).strip()

def norm(t): return re.sub(r"[^0-9A-Za-z가-힣]", "", strip_prefix(t)).lower()

def ict_match(title):
    up = title.upper()
    return any(k.upper() in up for k in CFG["ict_keywords"])
def excluded(title): return any(k in title for k in CFG["exclude_keywords"])

def tag_agency(*names):
    s = " ".join(n for n in names if n)
    for tag, keys in CFG["agency_tags"].items():
        if any(k in s for k in keys): return tag
    return ""

def blank(v):
    s = clean(str(v or ""))
    return "" if s.lower() in {"", "-", "없음", "해당없음", "null", "none"} else s

def flag(v):
    return str(v or "").strip().upper() == "Y"

def add_tag(tags, tag):
    if tag and tag not in tags:
        tags.append(tag)

def page_fields(text):
    """게시판 본문에 적힌 값만 읽는다. 없는 항목은 비워 두고 추정하지 않는다."""
    notice_no = ""
    m = re.search(r"입찰공고번호\s*[:：]\s*([A-Za-z0-9]+(?:\s*-\s*\d+)?)", text or "")
    if m:
        notice_no = re.sub(r"\s+", "", m.group(1))
    contract = ""
    m = re.search(r"(?<![\w가-힣])계약방법\s*[:：]\s*([^○◇\n]{1,40})", text or "")
    if m:
        contract = clean(m.group(1)).strip(" -/")
    limits = []
    src = text or ""
    i = src.rfind("아래의 입찰참가자격")
    if i < 0:
        i = src.rfind("3. 입찰참가자격")
    if i >= 0:
        sec = src[i:i + 1600]
        if re.search(r"중소기업자|중소기업[ㆍ·]소상공인|중소기업자간", sec):
            add_tag(limits, "중소기업")
        if re.search(r"지역\s*제한|참가가능지역", sec):
            add_tag(limits, "지역제한")
        if re.search(r"실적\s*제한|유사실적", sec):
            add_tag(limits, "실적")
        if "여성기업" in sec:
            add_tag(limits, "여성기업")
        if "장애인기업" in sec or "장애인표준사업장" in sec:
            add_tag(limits, "장애인기업")
    demand = ""
    m = re.search(r"(?<!실)수요기관\s*[:：]\s*([^,○◇\n☎]{2,40})", text or "")
    if m:
        demand = clean(m.group(1)).strip(" -/")
    return {"notice_no": notice_no, "contract": contract, "limits": limits, "demand": demand}

def g2b_limits(it):
    tags = []
    region = blank(it.get("prtcptLmtRgnNm"))
    if region:
        add_tag(tags, "지역제한")
    if flag(it.get("cmmnSpldmdCorpRgnLmtYn")):
        add_tag(tags, "지역제한")
    if any(blank(it.get(f"jntcontrctDutyRgnNm{i}")) for i in (1, 2, 3)):
        add_tag(tags, "지역제한")
    if flag(it.get("dsgntCmptYn")):
        add_tag(tags, "지명")
    if flag(it.get("arsltCmptYn")):
        add_tag(tags, "실적")
    lic = blank(it.get("lcnsLmtNm"))
    if lic:
        if "중소" in lic:
            add_tag(tags, "중소기업")
        if "지역" in lic:
            add_tag(tags, "지역제한")
        if "여성" in lic:
            add_tag(tags, "여성기업")
        if "장애인" in lic:
            add_tag(tags, "장애인기업")
    return tags

def d2b_limits(it):
    tags = []
    if blank(it.get("areaLmttList")):
        add_tag(tags, "지역제한")
    lic = blank(it.get("lcnsLmttList"))
    if lic:
        add_tag(tags, "면허제한")
        if "중소" in lic:
            add_tag(tags, "중소기업")
    return tags

def rec(source, via, title, url, agency, amount, deadline, posted, kind, rid, notice_no="", contract="", limits=None, demand=""):
    kind = kind or ""
    prespec = kind.startswith("사전규격")
    if prespec:
        kind = "사전규격"
    return {"id": rid, "source": source, "via": via, "구분": kind, "title": strip_prefix(clean(title)),
            "url": url, "agency": agency, "amount": amount or "미기재", "deadline": deadline,
            "posted": posted, "notice_no": notice_no or "", "contract": contract or "",
            "limits": list(limits or []), "demand": demand or "", "prespec": prespec}

def get(url, tries=2, **kw):
    for i in range(tries):
        try:
            r = requests.get(url, headers=UA, timeout=TO, verify=False, **kw); r.raise_for_status(); return r
        except Exception:
            if i == tries - 1: raise
            time.sleep(2)

def recent(posted):
    d = dt_obj(posted, end_of_day=True)
    return d is None or d >= NOW - timedelta(days=CFG["lookback_days"])

def detail(key, url_or_fn):
    cached = DETAIL_CACHE.get(key)
    if isinstance(cached, dict) and "notice_no" in cached and "demand" in cached and "err" not in cached:
        return cached
    try:
        t = url_or_fn() if callable(url_or_fn) else text_of(get(url_or_fn).text)
        fields = page_fields(t)
        info = {"deadline": find_deadline(t), "amount": find_amount(t), **fields}
    except Exception as e:
        return {"deadline": "", "amount": "", "notice_no": "", "contract": "", "limits": [], "err": redact(str(e))[:80]}
    DETAIL_CACHE[key] = info
    return info

# ---------- 기관 사이트 수집기 ----------
def src_nia():
    h = get("https://www.nia.or.kr/site/nia_kor/ex/bbs/List.do?cbIdx=78336").text
    out = []
    for m in re.finditer(r"doBbsFView\('78336','(\d+)','[^']*','(\d+)'\).*?<span class=\"subject searchItem\">(.*?)</span>.*?<span class=\"src\">\s*<em>([\d.]+)</em>", h, re.S):
        bc, ps, title, posted = m.group(1), m.group(2), clean(re.sub(r"<em.*", "", m.group(3), flags=re.S)), parse_dt(m.group(4))
        url = f"https://www.nia.or.kr/site/nia_kor/ex/bbs/View.do?cbIdx=78336&bcIdx={bc}&parentSeq={ps}"
        out.append(("NIA", "기관 사이트", title, url, "한국지능정보사회진흥원", posted, "nia-" + bc))
    return out

def src_nipa():
    h = get("https://www.nipa.kr/home/2-3").text
    out = []
    for m in re.finditer(r'<a href="(/home/2-3/(\d+))">(.*?)</a>.*?(20\d\d-\d\d-\d\d)</td>', h, re.S):
        title = clean(re.sub(r"<!--.*?-->", "", m.group(3), flags=re.S))
        out.append(("NIPA", "기관 사이트", title, "https://www.nipa.kr" + m.group(1), "정보통신산업진흥원", m.group(4), "nipa-" + m.group(2)))
    return out

def src_keit():
    h = get("https://www.keit.re.kr/board.es?bid=0009&mid=a10301030000").text
    out = []
    for tr in re.findall(r"<tr>(.*?)</tr>", h, re.S):
        if "icon_notice" in tr or "goView" not in tr: continue
        m = re.search(r"goView\('(\d+)'\).*?>(.*?)</a>", tr, re.S); d = re.search(r"등록일\">\s*([\d.]+)", tr)
        if not m: continue
        title = clean(re.sub(r'<span class="sr_only">.*?</span>', "", m.group(2)))
        url = f"https://www.keit.re.kr/board.es?mid=a10301030000&bid=0009&act=view&list_no={m.group(1)}"
        out.append(("KEIT", "기관 사이트", title, url, "한국산업기술기획평가원", parse_dt(d.group(1)) if d else "", "keit-" + m.group(1)))
    return out

IITP_S = {}
def iitp_session():
    if "s" not in IITP_S:
        s = requests.Session(); r = s.get("https://www.iitp.kr/web/lay1/bbs/S1T12C38/A/8/list.do", headers=UA, timeout=TO)
        IITP_S["s"] = s; IITP_S["tok"] = re.search(r'name="_csrf" content="([^"]+)"', r.text).group(1)
    return IITP_S["s"], {**UA, "X-CSRF-TOKEN": IITP_S["tok"]}

def src_iitp():
    s, h = iitp_session()
    r = s.post("https://www.iitp.kr/board-svc/api/bbs/A/list.do", json={"cms_menu_seq": "38", "cpage": 1, "rows": 30, "keyword": "", "condition": "", "sort": ""}, headers=h, timeout=TO)
    out = []
    for it in r.json().get("list", []):
        url = f"https://www.iitp.kr/web/lay1/bbs/S1T12C38/A/8/view.do?article_seq={it['article_seq']}"
        out.append(("IITP", "기관 사이트", it["title"], url, "정보통신기획평가원", it.get("reg_dt", ""), f"iitp-{it['article_seq']}"))
    return out

def src_iitp_iris():
    """IITP IRIS 사업공고. 목록 HTML에 노출된 상세 링크만 수집하며 URL을 추정하지 않는다."""
    from html import unescape
    from urllib.parse import urljoin, urlparse, parse_qs
    list_url = "https://www.iitp.kr/web/lay1/program/S1T44C51/iris/list.do"
    html = get(list_url).text
    out = []
    # 상세 링크로 보이는 앵커만 채택한다. 사이트가 JS/API 렌더링으로 바뀌면 빈 결과를 반환한다.
    for m in re.finditer(r'<a\\b([^>]*?)href\\s*=\\s*["\\']([^"\\']+)["\\']([^>]*)>(.*?)</a>', html, re.I | re.S):
        attrs, href, tail, raw_title = m.groups()
        title = clean(unescape(re.sub(r'<[^>]+>', ' ', raw_title)))
        href = unescape(href).strip()
        if not title or len(title) < 5 or href.startswith(("javascript:", "#", "mailto:")):
            continue
        low = href.lower()
        if not any(k in low for k in ("view", "detail", "article", "seq=", "idx=", "ntt")):
            continue
        detail_url = urljoin(list_url, href)
        parsed = urlparse(detail_url)
        if parsed.netloc.lower() not in ("www.iitp.kr", "iitp.kr"):
            continue
        # 링크 주변 행에서 게시일을 찾는다. 없으면 빈 값으로 둔다.
        around = html[max(0, m.start()-1200):min(len(html), m.end()+1200)]
        dm = re.search(r'20\\d{2}[.\\-/]\\s?\\d{1,2}[.\\-/]\\s?\\d{1,2}', clean(around))
        posted = parse_dt(dm.group(0)) if dm else ""
        qs = parse_qs(parsed.query)
        ident = next((vals[0] for k, vals in qs.items() if k.lower() in ("id", "seq", "article_seq", "ntt_id", "idx", "no")), "")
        if not ident:
            ident = re.sub(r"[^A-Za-z0-9_-]", "", parsed.path.rsplit("/", 1)[-1])[:80]
        if not ident:
            continue
        rid = "iitp-iris-" + ident
        if any(x[6] == rid for x in out):
            continue
        out.append(("IITP", "IITP 사업공고", title, detail_url, "정보통신기획평가원", posted, rid))
    return out

def src_iitp_all():
    """IITP 입찰공고와 IRIS 사업공고를 하나의 기관 수집 결과로 합친다."""
    return src_iitp() + src_iitp_iris()

def iitp_detail_text(seq):
    def fn():
        s, h = iitp_session()
        r = s.post("https://www.iitp.kr/board-svc/api/bbs/A/view.do", json={"cms_menu_seq": "38", "article_seq": int(seq)}, headers=h, timeout=TO)
        d = r.json().get("data", {})
        cur = d.get("view") or d.get("article") or d
        return text_of(json.dumps(cur, ensure_ascii=False).replace("\\n", " "))
    return fn

def probe(url):
    def f():
        get(url, tries=1); return []
    return f

# ---------- 공공데이터 API ----------
def api_items(url, params):
    key = service_key()
    if not key: raise RuntimeError("API 키 필요 (data.go.kr 활용신청)")
    out, page = [], 1
    while page <= 10:
        p = {"serviceKey": key, "pageNo": page, "numOfRows": 500, "type": "json", **params}
        r = requests.get(url, params=p, timeout=30); txt = r.text
        if "SERVICE_KEY" in txt or "등록되지 않은" in txt or r.status_code in (401, 403):
            raise RuntimeError("API 키 오류: " + re.sub(r"\s+", " ", redact(txt))[:120])
        try:
            j = r.json(); body = j.get("response", j).get("body", {})
            items = body.get("items") or []
            if isinstance(items, dict): items = items.get("item", [])
            if isinstance(items, dict): items = [items]
            total = int(body.get("totalCount", 0) or 0)
        except ValueError:  # XML
            items = [dict(re.findall(r"<(\w+)>([^<]*)</\1>", x)) for x in re.findall(r"<item>(.*?)</item>", txt, re.S)]
            m = re.search(r"<totalCount>(\d+)", txt); total = int(m.group(1)) if m else len(items)
            if not items and "<resultCode>00" not in txt and "<resultCode>0<" not in txt:
                raise RuntimeError("API 응답 오류: " + re.sub(r"\s+", " ", redact(txt))[:120])
        out += items
        if page * 500 >= total or not items: break
        page += 1
    return out

def src_g2b():
    base = "https://apis.data.go.kr/1230000/ad/BidPublicInfoService"
    bg = (NOW - timedelta(days=CFG["lookback_days"])).strftime("%Y%m%d0000"); ed = NOW.strftime("%Y%m%d%H%M")
    out = []
    for op, busi in (("getBidPblancListInfoServc", "용역"), ("getBidPblancListInfoThng", "물품")):
        for it in api_items(f"{base}/{op}", {"inqryDiv": 1, "inqryBgnDt": bg, "inqryEndDt": ed}):
            title = it.get("bidNtceNm", ""); inst = it.get("ntceInsttNm", ""); dm = it.get("dminsttNm", "")
            tag = tag_agency(inst, dm)
            if CFG.get("g2b_require_defense_or_target") and not tag and not any(k in (inst + dm + title) for k in CFG["defense_keywords"]):
                continue
            amt = fmt_amount(it.get("asignBdgtAmt") or 0) or fmt_amount(it.get("presmptPrce") or 0)
            nk = it.get("ntceKindNm", "")
            kind = kind_of(("재공고 " if "재공고" in nk else "") + ("정정 " if "변경" in nk else "") + title, busi)
            agency = blank(inst) or blank(dm)
            no, odr = it.get("bidNtceNo") or "", it.get("bidNtceOrd") or ""
            notice_no = f"{no}-{odr}" if no and odr else no
            r = rec(tag or "나라장터", "나라장터 API", title, it.get("bidNtceDtlUrl") or "https://www.g2b.go.kr/", agency, amt,
                    parse_dt(it.get("bidClseDt", "")), parse_dt(it.get("bidNtceDt", "")), kind, f"g2b-{no}-{odr}",
                    notice_no, blank(it.get("cntrctCnclsMthdNm")), g2b_limits(it), blank(dm))
            r.update(track="api:나라장터", base_no=no, ord=str(odr or ""),
                     cancel="취소" in (nk or ""), amend=any(k in (nk or "") for k in ("변경", "정정")),
                     rebid=("재공고" in (nk or "")) or flag(it.get("reNtceYn")),
                     spec_ref=blank(it.get("bfSpecRgstNo")), ref_no=blank(it.get("refNo")), bid_refs=[])
            out.append(r)
    return out

def src_prespec():
    """나라장터 사전규격(data.go.kr 15129437). 용역·물품만, 본공고와 같은 기관/국방 필터."""
    base = "https://apis.data.go.kr/1230000/ao/HrcspSsstndrdInfoService"
    bg = (NOW - timedelta(days=CFG["lookback_days"])).strftime("%Y%m%d0000"); ed = NOW.strftime("%Y%m%d%H%M")
    out = []
    for op, busi in (("getPublicPrcureThngInfoServc", "용역"), ("getPublicPrcureThngInfoThng", "물품")):
        for it in api_items(f"{base}/{op}", {"inqryDiv": 1, "inqryBgnDt": bg, "inqryEndDt": ed}):
            title = it.get("prdctClsfcNoNm") or ""
            inst = it.get("orderInsttNm") or ""
            dm = it.get("rlDminsttNm") or ""
            tag = tag_agency(inst, dm)
            if CFG.get("g2b_require_defense_or_target") and not tag and not any(k in (inst + dm + title) for k in CFG["defense_keywords"]):
                continue
            agency = blank(inst) or blank(dm)
            url = next((u for i in range(1, 6) if str(u := it.get(f"specDocFileUrl{i}") or "").startswith("http")), "https://www.g2b.go.kr/")
            rid = it.get("bfSpecRgstNo") or ""
            if not rid:
                continue
            raw_refs = it.get("bidNtceNoList") or ""
            if isinstance(raw_refs, list):
                raw_refs = ",".join(str(x) for x in raw_refs)
            bid_refs = [x.strip() for x in re.split(r"[,，\s]+", str(raw_refs)) if x.strip() and x.strip() != "-"]
            row = rec(tag or "나라장터", "나라장터 사전규격 API", title, url, agency, fmt_amount(it.get("asignBdgtAmt") or 0),
                      parse_dt(it.get("opninRgstClseDt") or ""), parse_dt(it.get("rgstDt") or ""), "사전규격 " + busi,
                      f"spec-{rid}", rid, "", [], blank(dm))
            row.update(track="api:사전규격", base_no=rid, ord="", spec_ref=rid, ref_no=blank(it.get("refNo")),
                       bid_refs=bid_refs, cancel=False, amend=False, rebid=False)
            out.append(row)
    return out

def src_d2b():
    base = "https://apis.data.go.kr/1690000/BidPblancInfoService/getDmstcCmpetBidPblancList"
    items = api_items(base, {"anmtDateBegin": (NOW - timedelta(days=CFG["lookback_days"])).strftime("%Y%m%d"), "anmtDateEnd": NOW.strftime("%Y%m%d")})
    out = []
    for it in items:
        title = it.get("bidNm", ""); ornt = it.get("ornt", "")
        tag = tag_agency(ornt) or "국방전자조달"
        if tag in ("IITP", "NIA", "NIPA", "KEIT", "조달청 서울"): tag = "국방전자조달"
        busi = it.get("busiDivs", "") or ""
        kind = kind_of(("재공고 " if "재공고" in it.get("pblancSe", "") else "") + ("정정 " if "정정" in it.get("pblancSe", "") else "") + title, busi)
        dl = parse_dt(it.get("biddocPresentnClosDt") or it.get("bidPartcptRegistClosDt") or "")
        publisher = blank(it.get("pblictInstt")) or blank(ornt)
        se = it.get("pblancSe") or ""

        # API 응답에 상세 URL 또는 화면 key가 실제로 포함된 경우에만 연결한다.
        # pblancNo/pblancOdr만으로 화면 key를 추정하지 않는다.
        direct_url = next((blank(it.get(k)) for k in ("detailUrl", "dtlUrl", "bidAnnounceUrl", "pblancUrl", "viewUrl", "url") if blank(it.get(k)).startswith("http")), "")
        screen_key = next((blank(it.get(k)) for k in ("key", "bidKey", "pblancKey", "announceKey") if blank(it.get(k))), "")
        detail_url = direct_url or (f"https://www.d2b.go.kr/pdb/bid/bidAnnounceView.do?key={quote(screen_key, safe='')}" if screen_key else "")
        row = rec(tag, "국방전자조달 API", title, detail_url, publisher, fmt_amount(it.get("bsicExpt") or 0),
                  dl, parse_dt(it.get("pblancDate", "")), kind, f"d2b-{it.get('pblancNo')}-{it.get('pblancOdr')}",
                  blank(it.get("pblancNo")), blank(it.get("cntrctMth")), d2b_limits(it), blank(ornt))
        row.update(track="api:국방전자조달", base_no=str(it.get("pblancNo") or ""), ord=str(it.get("pblancOdr") or ""),
                   cancel="취소" in se, amend=("정정" in se or "변경" in se),
                   rebid="재공고" in se, spec_ref=blank(it.get("bfSpecRgstNo")), ref_no=blank(it.get("refNo")), bid_refs=[])
        out.append(row)
    return out

# ---------- 실행 ----------
SITE = {"NIA": src_nia, "NIPA": src_nipa, "KEIT": src_keit, "IITP": src_iitp_all}
# 해외(박스) 망에서 접속이 막힌 기관 사이트: 연결만 확인하고, 공고는 API(나라장터/국방전자조달)로 받는다
PROBE = {"방위사업청": "https://www.dapa.go.kr/", "국방부": "https://www.mnd.go.kr/", "ADD": "https://www.add.re.kr/",
         "기품원": "https://www.dtaq.re.kr/", "국방전자조달": "https://www.d2b.go.kr/", "나라장터": "https://www.g2b.go.kr/"}
ORDER = ["방위사업청", "국방부", "국방전자조달", "조달청 서울", "나라장터", "ADD", "군수사", "국기연", "기품원", "IITP", "NIA", "NIPA", "KEIT"]

def key_waiting(x):
    # 'API 키 오류'(키는 있으나 거절)와 구분한다. 없는 키만 'API 키 필요'로 올라온다.
    return x[0] != "ok" and "키 필요" in x[1]

def api_note(x, name):
    if x[0] == "ok": return f"{name} API 정상"
    if key_waiting(x): return KEY_WAIT
    msg = x[1] if len(x) > 1 else ""
    if any(s in msg for s in ("키 오류", "SERVICE_KEY", "SERVICE_KE", "OpenAPI")):
        return f"{name} 키 승인 대기"
    if overseas_block(x):
        return f"{name} 국내 수집 대기"
    return f"{name} API 오류"

def overseas_block(res):
    """GitHub 호스티드 러너에서 국내 사이트에 막힌 경우."""
    if not res or res[0] == "ok":
        return False
    msg = " ".join(str(x) for x in res[1:]).lower()
    return any(s in msg for s in ("접속 실패", "해외", "connection", "timed out", "timeout", "disconnected", "reset by peer"))

def domestic_wait_note(updated, prefix="국내 수집 대기"):
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})(?:\s+(\d{2}:\d{2}))?", updated or "")
    if not m:
        return prefix
    clock = f"{int(m.group(2))}-{int(m.group(3))}"
    if m.group(4):
        clock += " " + m.group(4)
    return f"{prefix}, 마지막 확인 {clock}"

def load_prev_site():
    path = os.path.join(SITE_DIR, "data.json")
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}

def sort_key(r):
    d = r.get("deadline") or ""
    if not d: return ("1", "9999", r.get("title") or "")
    if len(d) == 10: d += " 23:59"  # 날짜만 있으면 그날 끝으로 본다
    return ("0", d, r.get("title") or "")

def main(kr_only=False):
    prev = load_prev_site()
    if kr_only:
        jobs = {"site:" + KR_SITE: src_iitp, KR_API: src_prespec}
    else:
        jobs = {"site:" + k: v for k, v in SITE.items()}
        jobs["api:나라장터"] = src_g2b; jobs["api:국방전자조달"] = src_d2b; jobs[KR_API] = src_prespec
        for k, u in PROBE.items(): jobs["probe:" + k] = probe(u)
    results = {}
    with cf.ThreadPoolExecutor(12) as ex:
        futs = {ex.submit(fn): name for name, fn in jobs.items()}
        for f in cf.as_completed(futs):
            name = futs[f]
            try: results[name] = ("ok", f.result())
            except Exception as e:
                msg = redact(str(e))
                low = msg.lower()
                if "키 필요" not in msg and ("ssl" in low or "timed out" in low or "max retries" in low or "connection" in low):
                    msg = "접속 실패(해외망 차단 추정)"
                results[name] = ("error", msg[:180])

    # 사이트 게시판 -> 상세 확인 후 레코드화
    site_recs = []
    for name in SITE:
        packed = results.get("site:" + name)
        if not packed or packed[0] != "ok": continue
        st, val = packed[0], packed[1]
        cand = [v for v in val if ict_match(v[2]) and not excluded(v[2]) and recent(v[5])]
        def build(v):
            src, via, title, url, agency, posted, rid = v
            key = rid
            info = detail(key, iitp_detail_text(rid.split("-")[1]) if src == "IITP" and rid.startswith("iitp-") and not rid.startswith("iitp-iris-") else url)
            row = rec(src, via, title, url, agency, info.get("amount"), info.get("deadline"), posted, kind_of(title), rid,
                      info.get("notice_no") or "", info.get("contract") or "", info.get("limits") or [], info.get("demand") or "")
            base, odr = life.split_no(row.get("notice_no") or "")
            row.update(track="site:" + src, base_no=base or rid, ord=odr, spec_ref="", ref_no="", bid_refs=[],
                       cancel="취소공고" in (row.get("구분") or "") or "취소공고" in (row.get("title") or ""),
                       amend="정정" in (row.get("구분") or ""), rebid="재공고" in (row.get("구분") or ""))
            return row
        with cf.ThreadPoolExecutor(6) as ex: site_recs += list(ex.map(build, cand))
        results["site:" + name] = ("ok", val, len(cand))

    api_recs = []
    for name in ("api:나라장터", "api:국방전자조달", KR_API):
        packed = results.get(name)
        if not packed or packed[0] != "ok": continue
        api_recs += [r for r in packed[1] if ict_match(r["title"]) and not excluded(r["title"])]

    # 중복 제거. 사전규격은 본공고와 같은 제목이어도 별도 행으로 둔다.
    merged = {}
    for r in api_recs + site_recs:
        k = ("pre:" if r.get("prespec") else "bid:") + norm(r["title"])
        if k in merged:
            o = merged[k]
            if not o["deadline"] and r["deadline"]: o["deadline"] = r["deadline"]
            if o["amount"] == "미기재" and r["amount"] != "미기재": o["amount"] = r["amount"]
            if not o.get("notice_no") and r.get("notice_no"): o["notice_no"] = r["notice_no"]
            if not o.get("contract") and r.get("contract"): o["contract"] = r["contract"]
            if not o.get("limits") and r.get("limits"): o["limits"] = r["limits"]
            if not o.get("demand") and r.get("demand"): o["demand"] = r["demand"]
            for field in ("spec_ref", "ref_no", "base_no", "track"):
                if not o.get(field) and r.get(field): o[field] = r[field]
            if r.get("bid_refs") and not o.get("bid_refs"): o["bid_refs"] = r["bid_refs"]
            if r.get("cancel"): o["cancel"] = True
            if r.get("amend"): o["amend"] = True
            if r.get("rebid"): o["rebid"] = True
            if life.ord_num(r.get("ord")) > life.ord_num(o.get("ord")):
                o["ord"] = r.get("ord")
                o["deadline"] = r.get("deadline") or o.get("deadline")
                o["amount"] = r.get("amount") or o.get("amount")
                o["notice_no"] = r.get("notice_no") or o.get("notice_no")
                o["id"] = r.get("id") or o.get("id")
            continue
        merged[k] = dict(r)
    recs = list(merged.values())

    ok_tracks = set()
    for name in SITE:
        if results.get("site:" + name, ("error",))[0] == "ok":
            ok_tracks.add("site:" + name)
    for name in ("api:나라장터", "api:국방전자조달", KR_API):
        if results.get(name, ("error",))[0] == "ok":
            ok_tracks.add(name)
    # 해외 망에서 막힌 출처는 성공으로 세지 않는다. 빠진 공고를 삭제·취소로 보지 않기 위해서다.
    blocked = set()
    # 조회 자체가 실패하면(해외 차단이든 키 오류든) 지난 공고를 삭제 판정에 넣지 않는다.
    if results.get("site:" + KR_SITE, ("error",))[0] != "ok":
        blocked.add("site:" + KR_SITE)
    if results.get(KR_API, ("error",))[0] != "ok":
        blocked.add(KR_API)
    ok_tracks -= blocked
    today = NOW.strftime("%Y-%m-%d")
    hist = load("history.json", {"items": {}})
    life.hold_tracks(hist, prev.get("notices") or [], blocked)
    hist = life.apply_history(hist, recs, ok_tracks, today)
    save("history.json", hist)
    keep = life.display_notices(hist)

    seen = load("seen.json", {"ids": []}); seen_ids = set(seen.get("ids", []))
    first_run = not seen_ids
    soon_limit = NOW + timedelta(days=CFG["closing_soon_days"])
    for r in keep:
        r["is_new"] = (not first_run) and r["id"] not in seen_ids
        d = dt_obj(r["deadline"]); r["closing_soon"] = bool(d and NOW <= d <= soon_limit)
    keep.sort(key=sort_key)
    save("seen.json", {"ids": sorted(seen_ids | {r["id"] for r in keep}), "updated": NOW.isoformat()})
    save("detail_cache.json", dict(sorted(DETAIL_CACHE.items())))

    # 기관별 상태
    api_g = results.get("api:나라장터", ("skip", ""))
    api_d = results.get("api:국방전자조달", ("skip", ""))
    api_p = results.get(KR_API, ("skip", ""))
    iitp_wait = overseas_block(results.get("site:" + KR_SITE))
    prespec_wait = overseas_block(api_p)
    prev_by = {row.get("source"): row for row in (prev.get("sources") or [])}
    wait_note = domestic_wait_note(prev.get("updated") or "")
    prespec_note = domestic_wait_note(prev.get("updated") or "", "사전규격은 국내 수집 대기")
    G2B_COVER = ("나라장터", "조달청 서울", "ADD", "국기연", "기품원", "국방부", "IITP", "NIA", "NIPA", "KEIT")
    D2B_COVER = ("국방전자조달", "방위사업청", "군수사", "ADD", "국기연", "기품원", "국방부")
    EXTRA = {"국기연": "자체 입찰 게시판 없음(공고는 나라장터·국방전자조달에 게시)",
             "군수사": "국방전자조달 발주기관 '군수사령부'(육·해·공군)로 분류",
             "조달청 서울": "나라장터 공고기관 '서울지방조달청'으로 분류",
             "국방부": "국방부 직할 부대·기관 공고를 기관명으로 분류"}
    per = []
    for s in ORDER:
        n = sum(1 for r in keep if r["source"] == s and not r.get("prespec") and r.get("life") not in ("cancelled", "removed"))
        n_pre = sum(1 for r in keep if r["source"] == s and r.get("prespec") and r.get("life") not in ("cancelled", "removed"))
        if kr_only and s != KR_SITE:
            old = prev_by.get(s) or {}
            note = old.get("note") or ""
            if s == "나라장터":
                note = re.sub(r"(?: · )?사전규격은 국내 수집 대기[^·]*", "", note).strip(" ·")
                if prespec_wait:
                    note = (note + " · " + prespec_note) if note else prespec_note
            per.append({"source": s, "status": old.get("status") or "ok", "count": n, "prespec": n_pre, "note": note})
            continue
        if s == KR_SITE and iitp_wait:
            per.append({"source": s, "status": DOMESTIC, "count": n, "prespec": n_pre, "note": wait_note})
            continue
        notes, site_ok = [], False
        if s in SITE and results.get("site:" + s):
            x = results["site:" + s]
            if x[0] == "ok":
                site_ok = True; notes.append(f"기관 사이트 게시판 확인 (최근 {len(x[1])}건 중 ICT {x[2]}건)")
            else: notes.append("기관 사이트 실패: " + x[1])
        if s in PROBE and results.get("probe:" + s, ("error", ""))[0] != "ok":
            notes.append("기관 사이트 직접 접속 불가")
        if s in EXTRA: notes.append(EXTRA[s])
        apis = []
        if s in G2B_COVER and api_g[0] != "skip":
            apis.append((api_g, "나라장터"))
            if not prespec_wait and api_p[0] != "skip":
                apis.append((api_p, "사전규격"))
        if s in D2B_COVER and api_d[0] != "skip": apis.append((api_d, "국방전자조달"))
        if prespec_wait and s == "나라장터":
            notes.append(prespec_note)
        api_ok = any(x[0] == "ok" for x, _ in apis)
        if apis: notes.extend(api_note(x, nm) for x, nm in apis)
        if s == "IITP" and api_g[0] != "ok": notes.append("마감·금액은 나라장터 원문 확인 필요")
        if site_ok or api_ok:
            st = "ok"
        elif s not in SITE and apis and all(key_waiting(x) for x, _ in apis):
            st = KEY_WAIT
        else:
            st = "error"
        if n_pre:
            notes.append(f"사전규격 {n_pre}건")
        per.append({"source": s, "status": st, "count": n, "prespec": n_pre, "note": " · ".join(dict.fromkeys(notes))})

    bids = [r for r in keep if not r.get("prespec")]
    specs = [r for r in keep if r.get("prespec")]
    out = {"updated": NOW.strftime("%Y-%m-%d %H:%M"), "updated_tz": "KST", "first_run": first_run,
           "total": len(bids), "prespec": len(specs), "new": sum(r["is_new"] for r in bids),
           "closing_soon": sum(r["closing_soon"] for r in bids),
           "sources": per, "notices": keep}
    blob = json.dumps(out, ensure_ascii=False)
    key = service_key()
    if key and len(key) >= 12 and key in blob:
        raise SystemExit("수집 결과에 API 키가 포함되어 저장을 중단합니다.")
    save("latest.json", out)
    dump(os.path.join(SITE_DIR, "data.json"), out)

    waiting = [p["source"] for p in per if p["status"] == KEY_WAIT]
    failed = [p["source"] for p in per if p["status"] == "error"]
    print(f"[{out['updated']} KST] 본공고 {len(bids)}건 · 사전규격 {len(specs)}건 · 신규 {out['new']}건 · 3일 내 마감 {out['closing_soon']}건")
    for p in per:
        print(f"  - {p['source']}: {p['status']} ({p['count']}) {p['note']}")
    print("API 키 대기: " + (", ".join(waiting) if waiting else "없음"))
    print("실패: " + (", ".join(failed) if failed else "없음"))
    print(f"사이트 데이터: {os.path.join(SITE_DIR, 'data.json')}")

if __name__ == "__main__":
    main(kr_only="--kr-only" in sys.argv)
