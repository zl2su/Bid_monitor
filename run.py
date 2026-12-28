#!/usr/bin/env python3
"""국방·ICT 입찰공고 수집기.

사용법:
  python3 run.py

API 키는 환경 변수 DATA_GO_KR_SERVICE_KEY (GitHub Actions 시크릿)를 읽고,
없으면 keys.json 의 data_go_kr_service_key 를 읽습니다. 키가 없으면
나라장터·국방전자조달 API 출처는 'API 키 대기'이고, 기관 게시판 수집은 계속됩니다.

출력:
  data/latest.json         전체 결과
  data/seen.json           알림용 ID와 공고별 최초 발견 KST 날짜
  data/detail_cache.json   상세 페이지에서 읽은 마감·금액
  data/pending_notify.json 아직 알리지 않은 신규 공고. 본 수집과 국내 수집이 합치고, 알림 성공 뒤에 비운다
  data/notified.json       Google Chat(또는 카카오)으로 이미 보낸 공고 ID·키
  site/data.json           정적 페이지가 읽는 같은 결과
"""
import html as htmlmod
import json, os, re, sys, time, subprocess, concurrent.futures as cf
import history as life
import notify as kakao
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
NOW_STR = NOW.strftime("%Y-%m-%d %H:%M")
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
# 해외 호스티드 러너에서 막히거나, 막힐 수 있어 국내 러너가 보충하는 게시판.
KR_BOARDS = ("IITP", "IITP_사업공고", "ADD", "ICMTC")
DUAL_SOURCES = {"ADD", "ICMTC"}

def load(p, d):
    try:
        with open(os.path.join(DATA, p), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return d

def is_prespec_row(rec):
    """사전규격 행인지. 본공고 건수(total)에는 넣지 않는다."""
    return bool((rec or {}).get("prespec")) or str((rec or {}).get("구분") or "").startswith("사전규격")


DROPPED_LIFE = {"cancelled", "removed"}


def summary_counts(notices):
    """total·prespec은 예전처럼 본공고/사전규격을 나누고, 신규·3일 내 마감은 둘 다 센다."""
    rows = list(notices or [])
    bids = [r for r in rows if not is_prespec_row(r)]
    specs = [r for r in rows if is_prespec_row(r)]
    return {
        "total": len(bids),
        "prespec": len(specs),
        "new": sum(1 for r in rows if r.get("is_new") and (r.get("life") or "active") not in DROPPED_LIFE),
        "closing_soon": sum(1 for r in rows if r.get("closing_soon")),
    }


def kst_day(value):
    """날짜·시각 문자열에서 KST 달력 날짜 YYYY-MM-DD만 꺼낸다."""
    text = str(value or "").strip()
    if len(text) >= 10 and text[4] == "-" and text[7] == "-":
        return text[:10]
    return ""


def dropped_life(rec):
    return ((rec or {}).get("life") or "active") in DROPPED_LIFE


def load_first_seen_map(seen=None, history=None):
    """seen.json 의 ID별 최초 발견일을 읽는다. history 항목은 ID가 같을 때만 보탠다."""
    out = {}
    raw = (seen or {}).get("first_seen") or {}
    if isinstance(raw, dict):
        for rid, value in raw.items():
            day = kst_day(value)
            if rid and day:
                out[str(rid)] = day
    seen_ids = {str(x) for x in ((seen or {}).get("ids") or []) if x}
    for item in ((history or {}).get("items") or {}).values():
        latest = item.get("latest") or {}
        rid = str(latest.get("id") or "")
        day = kst_day(item.get("first_seen") or latest.get("first_seen"))
        # 차수가 바뀌어 ID가 달라진 경우에는 이력의 옛 날짜를 새 ID에 붙이지 않는다.
        if rid and day and rid not in out and (not seen_ids or rid in seen_ids):
            out[rid] = day
    return out


def _commit_kst_day(iso):
    try:
        stamp = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except ValueError:
        return ""
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return stamp.astimezone(KST).strftime("%Y-%m-%d")


def git_seen_snapshots(repo=None):
    """data/seen.json 이력. [(kst_date, ids), ...] 오래된 순. git이 없으면 빈 목록."""
    repo = repo or BASE
    try:
        log = subprocess.check_output(
            ["git", "-C", repo, "log", "--reverse", "--format=%H %cI", "--", "data/seen.json"],
            text=True, stderr=subprocess.DEVNULL,
        )
    except Exception:
        return []
    snaps = []
    for line in log.splitlines():
        parts = line.split(" ", 1)
        if len(parts) != 2:
            continue
        sha, iso = parts
        try:
            blob = subprocess.check_output(
                ["git", "-C", repo, "show", f"{sha}:data/seen.json"],
                text=True, stderr=subprocess.DEVNULL,
            )
            data = json.loads(blob)
        except Exception:
            continue
        day = _commit_kst_day(iso)
        ids = [str(x) for x in (data.get("ids") or []) if x]
        if day:
            snaps.append((day, ids, data.get("first_seen") if isinstance(data.get("first_seen"), dict) else {}))
    return snaps


def git_baseline_ids(repo=None, snapshots=None):
    """첫 수집 때 한꺼번에 들어간 ID. 이날 신규로 보지 않는다."""
    snaps = git_seen_snapshots(repo) if snapshots is None else snapshots
    if not snaps:
        return set()
    return set(snaps[0][1])


def git_first_seen_dates(repo=None, snapshots=None):
    """seen.json 이력에서 ID가 처음 나타난 KST 날짜. 첫 수집 기준 ID는 빼 둔다."""
    snaps = git_seen_snapshots(repo) if snapshots is None else snapshots
    if not snaps:
        return {}
    baseline = set(snaps[0][1])
    found = {}
    for day, ids, recorded in snaps:
        for rid, value in (recorded or {}).items():
            stamp = kst_day(value)
            if rid and stamp and str(rid) not in baseline:
                found[str(rid)] = stamp
        for rid in ids:
            if rid in baseline or rid in found:
                continue
            found[rid] = day
    return found


def remember_first_seen(first_seen, keep, seen_ids, today, first_run=False, baseline_ids=None,
                        prev_notices=None, prev_updated="", git_dates=None):
    """공고 ID별 최초 발견 KST 날짜를 채운다. 첫 수집 기준 목록은 비워 둔다."""
    out = dict(first_seen or {})
    baseline = {str(x) for x in (baseline_ids or []) if x}
    seen_ids = {str(x) for x in (seen_ids or []) if x}
    prev_day = kst_day(prev_updated)
    prev_new = {str(n.get("id")) for n in (prev_notices or []) if n.get("is_new") and n.get("id")}
    git_dates = git_dates or {}
    ids = {str(r.get("id")) for r in (keep or []) if r.get("id")} | seen_ids
    for rid in ids:
        if not rid or rid in out or rid in baseline:
            continue
        if first_run:
            continue
        if rid not in seen_ids:
            out[rid] = today
            continue
        if rid in prev_new and prev_day:
            out[rid] = prev_day
            continue
        day = kst_day(git_dates.get(rid))
        if day:
            out[rid] = day
    return out


def posted_day(value):
    """게시일에서 달력 날짜 YYYY-MM-DD만 꺼낸다. 없거나 읽을 수 없으면 빈 값."""
    text = str(value or "").strip()
    if not text:
        return ""
    parsed = parse_dt(text)
    day = kst_day(parsed)
    if day:
        try:
            datetime.strptime(day, "%Y-%m-%d")
            return day
        except ValueError:
            return ""
    return ""


def apply_is_new(keep, first_seen, today, first_run=False, baseline_ids=None):
    """게시일이 오늘(KST)인 공고를 신규로 표시한다. 게시일이 없을 때만 최초 발견일을 본다."""
    first_seen = first_seen or {}
    baseline = {str(x) for x in (baseline_ids or []) if x}
    today = kst_day(today) or str(today or "")[:10]
    for rec in keep or []:
        rid = str(rec.get("id") or "")
        rec["first_seen"] = first_seen.get(rid) or kst_day(rec.get("first_seen"))
        if dropped_life(rec) or not rid:
            rec["is_new"] = False
            continue
        posted = posted_day(rec.get("posted"))
        if posted:
            rec["is_new"] = posted == today
            continue
        rec["is_new"] = (
            (not first_run)
            and rid not in baseline
            and (first_seen.get(rid) or rec.get("first_seen")) == today
        )
    return keep


def stamp_history_first_seen(history, first_seen):
    """이력 항목에 최초 발견일을 남긴다. 이미 있는 값은 덮지 않는다."""
    first_seen = first_seen or {}
    for item in ((history or {}).get("items") or {}).values():
        rid = str((item.get("latest") or {}).get("id") or "")
        day = first_seen.get(rid) or kst_day(item.get("first_seen")) or ""
        if day:
            item["first_seen"] = day
        elif "first_seen" in item and not item.get("first_seen"):
            item["first_seen"] = ""
    return history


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
def clean(s): return re.sub(r"\s+", " ", htmlmod.unescape(re.sub(r"<[^>]+>", " ", s or "")).replace("\xa0", " ")).strip()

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
    elif "재공고" in t or "재공모" in t: nt = "재공고"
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

def ict_notice(title, body=""):
    """제목 또는 공고 본문에 ICT 키워드가 있으면 True. 사이트 메뉴·바닥글은 보지 않는다."""
    return ict_match(title or "") or ict_match(body or "")

def dual_title_key(title):
    """ADD와 민군협력진흥원에 같이 올라온 같은 공모를 한 건으로 보기 위한 제목 키."""
    t = norm(title)
    t = t.replace("재공모", "").replace("재공고", "")
    return t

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

IRIS_LIST = "https://www.iitp.kr/web/lay1/program/S1T44C51/iris/list.do"
IRIS_VIEW = "https://www.iitp.kr/web/lay1/program/S1T44C51/iris/view.do?id="

def _iris_dates(text):
    d = re.search(r"(\d{4})[.\-](\d{2})[.\-](\d{2})\s*~\s*(\d{4})[.\-](\d{2})[.\-](\d{2})", text)
    return ("-".join(d.group(1, 2, 3)), "-".join(d.group(4, 5, 6))) if d else ("", "")

def parse_iris(html):
    """IITP 주요사업 > (현)사업공고 목록 HTML에서 (id, 제목, 접수 시작일, 접수 마감일)을 뽑는다.
    1차: 공고 id(PBD…)가 들어 있는 <a> 태그. 2차: id가 들어 있는 표의 행/목록 항목에서 가장 긴 글을 제목으로 본다."""
    out, seen = [], set()
    hits = list(re.finditer(r"<a\b[^>]*?(PBD\d+)[^>]*>(.*?)</a>", html, re.S))
    for i, m in enumerate(hits):
        rid = m.group(1)
        title = clean(m.group(2))
        if rid in seen or not title: continue
        seen.add(rid)
        chunk = html[m.end(): hits[i + 1].start() if i + 1 < len(hits) else m.end() + 600]
        out.append((rid, title) + _iris_dates(chunk))
    if out: return out
    for blk in re.findall(r"<(?:tr|li)\b[^>]*>.*?</(?:tr|li)>", html, re.S):
        m = re.search(r"PBD\d+", blk)
        if not m or m.group(0) in seen: continue
        parts = [p.strip() for p in re.sub(r"<[^>]+>", "\n", blk).split("\n") if p.strip()]
        texts = [p for p in parts if not re.fullmatch(r"[\d\s.~\-:/]+", p) and len(p) >= 6]
        if not texts: continue
        seen.add(m.group(0))
        out.append((m.group(0), clean(max(texts, key=len))) + _iris_dates(" ".join(parts)))
    return out

def iris_diagnose(html, session=None, headers=None):
    """사업공고 목록을 못 읽었을 때, 실제 데이터 주소를 찾을 단서를 로그에 남긴다(공개 페이지의 구조 정보만)."""
    def ends(t): return sorted(set(re.findall(r"""["']([^"'\s<>]*(?:\.do|/api/)[^"'\s<>]*)["']""", t)))
    body = clean(re.sub(r"(?is)<(script|style).*?</\1>", " ", html))
    print(f"[IRIS 진단] HTML {len(html)}자 · 본문 앞부분: {body[:300]}")
    for m in list(re.finditer(r"PBD\d+", html))[:2]:
        print("[IRIS 진단] PBD 주변: " + clean(html[max(0, m.start() - 150): m.end() + 150]))
    print("[IRIS 진단] 화면 안 주소: " + ", ".join(ends(html)[:15]))
    print("[IRIS 진단] v-for: " + " | ".join(re.findall(r'v-for="([^"]+)"', html)[:8]))
    print("[IRIS 진단] 링크/클릭: " + " | ".join((re.findall(r'(?::href|@click|onclick)="([^"]*(?:view|iris|item)[^"]*)"', html))[:8]))
    allsrc = re.findall(r"""<script[^>]+src=["']([^"']+)""", html)
    print(f"[IRIS 진단] 스크립트 {len(allsrc)}개: " + ", ".join(allsrc[:40]))
    pat = r"iris|api|ajax|list|notice|pbanc|bsns|program|S1T44C51|board"
    for u in [x for x in allsrc if not re.search(r"jquery|bootstrap|swiper|slick|polyfill|purify|vue\.min|axios\.min", x, re.I)][:30]:
        try:
            url = u if u.startswith("http") else "https://www.iitp.kr" + (u if u.startswith("/") else "/" + u)
            if "iitp.kr" not in url: continue
            t = (session or requests).get(url, headers=UA, timeout=TO).text[:400000]
            e = [x for x in ends(t) if re.search(pat, x, re.I)][:12]
            if e: print(f"[IRIS 진단] {u} 안 주소: " + ", ".join(e))
        except Exception as ex:
            print(f"[IRIS 진단] {u} 읽기 실패: {redact(str(ex))[:80]}")
    def excerpt(t, pat, w=220, cap=4000):
        spans = []
        for m in re.finditer(pat, t):
            a, b = max(0, m.start() - w), min(len(t), m.end() + w)
            if spans and a <= spans[-1][1]: spans[-1][1] = b
            else: spans.append([a, b])
        return " ⟫ ".join(re.sub(r"\s+", " ", t[a:b]) for a, b in spans)[:cap]
    ses = session or requests
    base = "https://www.iitp.kr"
    try:  # 사업공고 화면 전용 스크립트의 관련 부분
        t = ses.get(base + "/lib/vue/programs/vue-iris.js", headers=UA, timeout=TO).text
        print(f"[IRIS 진단] vue-iris.js {len(t)}자 발췌: " + excerpt(t, r"axios|list\.do|makeViewLink|link_url|params|csrf"))
        t2 = ses.get(base + "/lib/vue/vue-axios-common.js", headers=UA, timeout=TO).text
        print("[IRIS 진단] vue-axios-common.js 앞부분: " + re.sub(r"\s+", " ", t2)[:1200])
    except Exception as ex:
        print("[IRIS 진단] vue-iris.js 읽기 실패: " + redact(str(ex))[:100])
    # 목록 주소에 여러 방식으로 물어보고 응답 모양을 남긴다
    q = {"sort": "latest", "cpage": 1, "rows": 5}
    tries = [("GET+ajax", lambda: ses.get(IRIS_LIST, params=q, headers={**UA, "X-Requested-With": "XMLHttpRequest", "Accept": "application/json"}, timeout=TO)),
             ("POST json", lambda: ses.post(IRIS_LIST, json=q, headers={**(headers or UA), "Accept": "application/json"}, timeout=TO)),
             ("POST form", lambda: ses.post(IRIS_LIST, data=q, headers={**(headers or UA), "X-Requested-With": "XMLHttpRequest"}, timeout=TO))]
    for name, fn in tries:
        try:
            r = fn()
            print(f"[IRIS 진단] 시도 {name}: {r.status_code} {r.headers.get('content-type', '')} {len(r.text)}자 → " + re.sub(r"\s+", " ", r.text)[:500])
        except Exception as ex:
            print(f"[IRIS 진단] 시도 {name} 실패: {redact(str(ex))[:100]}")
    return [x for x in ends(html) if re.search(r"iris|api", x, re.I)][:3]

IRIS_NO_DATE = re.compile(r"^(\d{4})[.\-/]?(\d{2})[.\-/]?(\d{2})(?:[ T]?(\d{2}):?(\d{2}))?")

def iris_date(v):
    """'2026-12-28', '20261228', '2026.12.28 15:00' 같은 값을 'YYYY-MM-DD[ HH:MM]'로. 날짜가 아니면 빈 값."""
    v = str(v or "").strip()
    if not re.fullmatch(r"\d{4}[.\-/]?\d{2}[.\-/]?\d{2}(?:[ T]?\d{2}:?\d{2}(?::?\d{2})?)?", v): return ""
    m = IRIS_NO_DATE.match(v)
    return f"{m.group(1)}-{m.group(2)}-{m.group(3)}" + (f" {m.group(4)}:{m.group(5)}" if m.group(4) else "")

def parse_iris_json(items):
    """사업공고 목록 JSON(list)에서 (id, 제목, 접수 시작, 접수 마감)을 뽑는다. 필드 이름은 키워드로 찾는다."""
    rows, no_end = [], 0
    for it in items:
        if not isinstance(it, dict): continue
        rid = str(it.get("id") or it.get("seq") or "").strip()
        title = next((str(it[k]).strip() for k in ("title", "subject", "name", "nm") if it.get(k)), "")
        if not title:  # 이름을 모르는 필드: 날짜·주소가 아닌 가장 긴 글을 제목으로
            cands = [str(v) for k, v in it.items() if isinstance(v, str) and not iris_date(v) and not re.match(r"https?://|/", v) and k not in ("id", "link_url")]
            title = clean(max(cands, key=len)) if cands else ""
        start = end = ""
        for k, v in it.items():
            if not isinstance(v, str): continue
            rng = re.search(r"(\d{4}[.\-]\d{2}[.\-]\d{2}(?:\s+\d{2}:\d{2})?)\s*~\s*(\d{4}[.\-]\d{2}[.\-]\d{2}(?:\s+\d{2}:\d{2})?)", v)
            if rng: start, end = iris_date(rng.group(1)), iris_date(rng.group(2)); break
            d = iris_date(v)
            if not d: continue
            if re.search(r"end|clos|dead|expir|fin|to_|_to|until|mag|마감", k, re.I): end = end or d
            elif re.search(r"start|strt|begin|bgn|from|open|rcpt|시작", k, re.I): start = start or d
            elif re.search(r"reg|date|dt", k, re.I): start = start or d
        if not (rid and title): continue
        if not end: no_end += 1; continue  # 마감을 모르는 공고는 만료를 판단할 수 없어 담지 않는다
        rows.append((rid, title, start, end))
    return rows, no_end

def iris_api_url(session):
    """vue-axios-common.js 가 axiosPostLink 에 붙이는 앞부분을 읽어 목록 API 주소를 만든다."""
    prefix = "/link-svc/api"
    try:
        t = session.get("https://www.iitp.kr/lib/vue/vue-axios-common.js", headers=UA, timeout=TO).text
        body = re.search(r"function axiosPostLink\(.*?\)\s*\{(.*?)\n\}", t, re.S)
        var = re.search(r"api_url\s*=\s*(\w+)\s*\+\s*url", body.group(1)).group(1) if body else ""
        val = re.search(r"let\s+" + re.escape(var) + r"\s*=\s*[\"']([^\"']+)", t) if var else None
        if val: prefix = val.group(1)
    except Exception:
        pass
    return "https://www.iitp.kr" + prefix + "/iris/list.do"

def src_iitp_iris():
    s, hdr = iitp_session()  # 용역 게시판과 같은 세션(쿠키·보안토큰)으로 접속
    page = s.get(IRIS_LIST + "?sort=latest&cpage=1&rows=30", headers=UA, timeout=TO)
    page.raise_for_status()
    seq = re.search(r"cms_menu_seq[\"']?\s*[:=]\s*[\"']?(\d+)", page.text)  # 화면 안에 있으면 그 값, 없으면 메뉴 번호(S1T44C51 → 51)
    seq = seq.group(1) if seq else re.search(r"S\d+T\d+C(\d+)", IRIS_LIST).group(1)
    url = iris_api_url(s)
    r = s.post(url, json={"cms_menu_seq": seq, "cpage": 1, "rows": 30, "keyword": "", "condition": "", "sort": "latest"}, headers=hdr, timeout=TO)
    try: j = r.json()
    except ValueError: j = {}
    items = j.get("list") or []
    if j.get("result") == "SUCCESS" and items:
        rows, no_end = parse_iris_json(items)
        if rows:
            out = []
            for rid, title, start, end in rows:
                out.append(("IITP", "기관 사이트", title, IRIS_VIEW + rid, "정보통신기획평가원", start, "iitp-iris-" + rid,
                            {"deadline": end, "amount": "", "notice_no": rid, "contract": "", "limits": [], "demand": ""}))
            return out
        print("[IRIS] 첫 항목: " + json.dumps(items[0], ensure_ascii=False)[:600])
        raise RuntimeError(f"IITP 사업공고 목록은 받았으나 마감일 필드를 찾지 못함 (필드: {', '.join(items[0].keys())})")
    if j.get("result") == "SUCCESS":
        return []  # 목록이 정말 비어 있음
    # 예상한 응답이 아니면 화면 쪽 단서를 남기고 실패로 처리
    print(f"[IRIS] API 응답 {r.status_code}: " + re.sub(r"\s+", " ", r.text)[:300])
    rows = parse_iris(page.text)
    if not rows:
        hints = iris_diagnose(page.text, s, hdr)
        raise RuntimeError(f"IITP 사업공고 API 응답 이상({r.status_code}) · 주소 {url.replace('https://www.iitp.kr', '')} · 단서: " + (", ".join(hints) or "없음"))
    return [("IITP", "기관 사이트", t, IRIS_VIEW + rid, "정보통신기획평가원", st, "iitp-iris-" + rid,
             {"deadline": en, "amount": "", "notice_no": rid, "contract": "", "limits": [], "demand": ""}) for rid, t, st, en in rows if en]

ADD_LIST = "https://www.add.re.kr/kps/publicNtis/ntisList?menuId=MENU02201"
ADD_VIEW = "https://www.add.re.kr/kps/publicNtis/ntisView?noticeId={notice}&titleId={title}&menuId=MENU02201"
ICMTC_LIST = "https://www.icmtc.re.kr/board?menuId=MENU00333"
ICMTC_VIEW = "https://www.icmtc.re.kr/board/view?linkId={link}&menuId=MENU00333"

def add_deadline(date_s, time_s=""):
    day = parse_dt(date_s)
    if not day:
        return ""
    clock = re.sub(r"\s+", "", time_s or "")
    m = re.match(r"(\d{1,2}):(\d{2})", clock)
    if m and int(m.group(1)) < 24:
        return f"{day[:10]} {int(m.group(1)):02d}:{m.group(2)}"
    return day[:10]

def range_deadline(text):
    """'~ 2027년 1월 28일 12:00까지'처럼 기간의 끝 시각을 마감으로 읽는다."""
    found = find_deadline(text or "")
    if found:
        return found
    last = ""
    for m in re.finditer(r"~\s*([^~]{0,40}?)(?:까지|$)", text or ""):
        d = parse_dt(m.group(1))
        if d:
            last = d
    if last:
        return last
    m = re.search(r"(20\d\d\s*[./\-년]\s*\d{1,2}\s*[./\-월]\s*\d{1,2}.*?)\s*까지", text or "")
    return parse_dt(m.group(1)) if m else ""

def parse_add_list(html):
    """ADD 공모안내 목록에서 (공고번호, titleId, 제목, 공고일, 접수마감일)을 뽑는다."""
    rows, seen = [], set()
    for tr in re.findall(r"<tr>(.*?)</tr>", html or "", re.S):
        tds = re.findall(r"<td\b[^>]*>(.*?)</td>", tr, re.S)
        if len(tds) < 5:
            continue
        notice = clean(tds[0])
        if not re.fullmatch(r"\d{5,6}", notice) or notice in seen:
            continue
        link = tds[1]
        title_m = re.search(r'title="([^"]+)"', link) or re.search(r"<a\b[^>]*>(.*?)</a>", link, re.S)
        title = clean(title_m.group(1) if title_m else link)
        tid = re.search(r"titleId=(\d+)", link)
        if not (title and tid):
            continue
        seen.add(notice)
        rows.append({
            "notice_no": notice,
            "title_id": tid.group(1),
            "title": title,
            "posted": parse_dt(clean(tds[2])),
            "deadline": parse_dt(clean(tds[4])),
            "url": ADD_VIEW.format(notice=notice, title=tid.group(1)),
        })
    return rows

def parse_add_detail(html):
    """ADD 공모 상세에서 공고기관·마감 시각·본문을 읽는다. 본문은 표 안 공고 글만 본다."""
    def field(name):
        m = re.search(rf"{re.escape(name)}</th>\s*<td\b[^>]*>\s*(.*?)</td>", html or "", re.S)
        return clean(m.group(1)) if m else ""
    body_m = re.search(r'<td colspan="4">(.*?)</td>', html or "", re.S)
    body = text_of(body_m.group(1) if body_m else "")
    notice = field("공고번호")
    posted = parse_dt(field("공고일"))
    deadline = add_deadline(field("접수마감일"), field("접수마감시간")) or range_deadline(body)
    return {
        "notice_no": notice,
        "title": field("공고명"),
        "agency": field("공고기관") or "국방과학연구소",
        "demand": field("부처명"),
        "posted": posted,
        "deadline": deadline,
        "amount": find_amount(body),
        "body": body,
    }

def parse_icmtc_list(html):
    """민군협력진흥원 공지사항 목록에서 (linkId, 제목, 등록일)을 뽑는다."""
    rows, seen = [], set()
    for tr in re.findall(r"<tr>(.*?)</tr>", html or "", re.S):
        m = re.search(r'href="([^"]*linkId=(\d+)[^"]*)"', tr)
        if not m:
            continue
        link_id = m.group(2)
        if link_id in seen:
            continue
        title_m = re.search(r'title="([^"]+)"', tr) or re.search(r"<a\b[^>]*>(.*?)</a>", tr, re.S)
        title = clean(title_m.group(1) if title_m else "")
        posted = ""
        dm = re.search(r"(20\d\d-\d\d-\d\d)", tr)
        if dm:
            posted = dm.group(1)
        if not title:
            continue
        seen.add(link_id)
        href = htmlmod.unescape(m.group(1))
        url = href if href.startswith("http") else "https://www.icmtc.re.kr" + (href if href.startswith("/") else "/" + href)
        rows.append({
            "link_id": link_id,
            "title": title,
            "posted": posted,
            "url": ICMTC_VIEW.format(link=link_id),
        })
    return rows

def parse_icmtc_detail(html):
    """민군협력진흥원 공지 상세에서 작성일·본문·마감을 읽는다."""
    title_m = re.search(r'<th\b[^>]*class="text-left"[^>]*>(.*?)</th>', html or "", re.S)
    posted_m = re.search(r"작성일</strong>\s*([0-9.\-]+)", html or "")
    body_m = re.search(r'class="view-contents"(.*?)</div>', html or "", re.S)
    body = text_of(body_m.group(1) if body_m else "")
    notice = ""
    nm = re.search(r"공고번호\s*[:：]\s*([A-Za-z0-9제\-]+(?:\s*호)?)", body)
    if nm:
        notice = clean(nm.group(1))
    return {
        "title": clean(title_m.group(1) if title_m else ""),
        "posted": parse_dt(posted_m.group(1) if posted_m else ""),
        "deadline": range_deadline(body),
        "amount": find_amount(body),
        "notice_no": notice,
        "body": body,
        "agency": "민군협력진흥원",
        "demand": "민군협력진흥원",
    }

def _cached_detail(key, loader):
    cached = DETAIL_CACHE.get(key)
    if isinstance(cached, dict) and cached.get("body") and "err" not in cached:
        return cached
    info = loader()
    DETAIL_CACHE[key] = info
    return info

def src_add():
    out = []
    seen = set()
    for page in range(1, 6):
        html = get(f"{ADD_LIST}&pageNum={page}&rowCnt=10").text
        rows = parse_add_list(html)
        if not rows:
            break
        fresh = [r for r in rows if r["notice_no"] not in seen]
        if not fresh:
            break
        for row in fresh:
            seen.add(row["notice_no"])
            if excluded(row["title"]):
                continue
            if row.get("deadline") and not life.still_open(row["deadline"], NOW_STR):
                continue
            try:
                info = _cached_detail("add-" + row["notice_no"], lambda u=row["url"]: parse_add_detail(get(u).text))
            except Exception:
                info = {"title": row["title"], "body": "", "deadline": row.get("deadline") or "",
                        "posted": row.get("posted") or "", "agency": "국방과학연구소",
                        "notice_no": row["notice_no"], "amount": "", "demand": ""}
            title = info.get("title") or row["title"]
            deadline = info.get("deadline") or row.get("deadline") or ""
            if deadline and not life.still_open(deadline, NOW_STR):
                continue
            posted = info.get("posted") or row.get("posted") or ""
            out.append((
                "ADD", "기관 사이트", title, row["url"], info.get("agency") or "국방과학연구소", posted,
                "add-" + row["notice_no"],
                {"deadline": deadline, "amount": info.get("amount") or "", "notice_no": info.get("notice_no") or row["notice_no"],
                 "contract": "", "limits": [], "demand": info.get("demand") or "", "body": info.get("body") or ""},
            ))
        if len(rows) < 10:
            break
    return out

def src_icmtc():
    out = []
    seen = set()
    for page in range(1, 6):
        html = get(f"{ICMTC_LIST}&pageNum={page}&rowCnt=10").text
        rows = parse_icmtc_list(html)
        if not rows:
            break
        fresh = [r for r in rows if r["link_id"] not in seen]
        if not fresh:
            break
        oldest_recent = False
        for row in fresh:
            seen.add(row["link_id"])
            if recent(row.get("posted")):
                oldest_recent = True
            if excluded(row["title"]):
                continue
            try:
                info = _cached_detail("icmtc-" + row["link_id"], lambda u=row["url"]: parse_icmtc_detail(get(u).text))
            except Exception:
                info = {"title": row["title"], "body": "", "deadline": "", "posted": row.get("posted") or "",
                        "notice_no": row["link_id"], "amount": ""}
            title = info.get("title") or row["title"]
            deadline = info.get("deadline") or ""
            posted = info.get("posted") or row.get("posted") or ""
            if deadline:
                if not life.still_open(deadline, NOW_STR):
                    continue
            elif posted and not recent(posted):
                continue
            out.append((
                "ICMTC", "기관 사이트", title, row["url"], "민군협력진흥원", posted,
                "icmtc-" + row["link_id"],
                {"deadline": deadline, "amount": info.get("amount") or "", "notice_no": row["link_id"],
                 "contract": "", "limits": [], "demand": "민군협력진흥원", "body": info.get("body") or ""},
            ))
        if not oldest_recent or len(rows) < 10:
            break
    return out

def merge_dual_records(recs, prev_notices=None):
    """ADD와 ICMTC에 같은 공모가 있으면 한 건만 남긴다. ADD 원문을 우선한다."""
    prev_dual = {}
    for rec in prev_notices or []:
        if rec.get("source") in DUAL_SOURCES and rec.get("title"):
            prev_dual.setdefault(dual_title_key(rec["title"]), rec)
    kept, dual = [], {}
    for rec in recs or []:
        if rec.get("source") not in DUAL_SOURCES:
            kept.append(rec)
            continue
        key = dual_title_key(rec.get("title") or "")
        prev = prev_dual.get(key)
        if prev and prev.get("source") != rec.get("source") and rec.get("source") != "ADD":
            continue
        old = dual.get(key)
        if old is None:
            dual[key] = rec
            continue
        prefer, other = (rec, old) if rec.get("source") == "ADD" else (old, rec)
        if not prefer.get("deadline") and other.get("deadline"):
            prefer["deadline"] = other["deadline"]
        if (prefer.get("amount") in ("", "미기재")) and other.get("amount") not in ("", "미기재", None):
            prefer["amount"] = other["amount"]
        dual[key] = prefer
    return kept + list(dual.values())

def drop_dual_display(notices):
    """이력에 ADD와 ICMTC가 같이 남아 있으면 ADD 행만 보여 준다."""
    add_keys = {dual_title_key(n.get("title") or "") for n in notices or [] if n.get("source") == "ADD"}
    out = []
    for rec in notices or []:
        if rec.get("source") == "ICMTC" and dual_title_key(rec.get("title") or "") in add_keys:
            continue
        out.append(rec)
    return out

# ---------- IRIS(범부처통합연구지원시스템) ----------
# IITP 사이트의 사업공고(parse_iris / src_iitp_iris)와는 다른 출처다.
IRIS_HOME = "https://www.iris.go.kr"
IRIS_LIST_VIEW = IRIS_HOME + "/contents/retrieveBsnsAncmBtinSituListView.do"
IRIS_LIST_API = IRIS_HOME + "/contents/retrieveBsnsAncmBtinSituList.do"
IRIS_VIEW = IRIS_HOME + "/contents/retrieveBsnsAncmView.do?ancmId={ancm}&ancmPrg={prg}"
IRIS_PAUSE = 0.35
IRIS_TABS = (("ancmIng", "ancmIng"), ("ancmPre", "ancmPre"))
IRIS_MAX_PAGES = 15
IRIS_OVERLAP_SOURCES = {"IITP", "KEIT", "NIPA", "NIA", "ADD", "ICMTC"}
IRIS_SKIP_TITLE = re.compile(r"^(test|테스트)$", re.I)
# 본문의 부처명·접수 안내. '정보통신'·'시스템'·'전산'이 들어 있어도 ICT 사업으로 보지 않는다.
IRIS_NOISE = (
    "과학기술정보통신부", "정보통신기획평가원", "정보통신산업진흥원",
    "한국지능정보사회진흥원", "방송통신위원회",
    "범부처통합연구지원시스템", "통합연구지원시스템", "연구지원시스템",
    "연구개발비통합관리시스템", "통합정보시스템",
    "전산입력", "전산등록", "전산접수", "전산정보",
    "보안문서", "생성형 AI", "생성형AI", "AI 도구", "AI도구",
    "IRIS 시스템", "IRIS시스템", "홈페이지",
    "국가과학기술지식정보서비스", "전산장애", "전산시스템", "사업관리시스템",
    "보안등급",
)
# 본문 안내에는 '시스템'·'구축'·'전산'이 흔하다. 본문에서는 이 일반 단어를 빼고 본다.
IRIS_BODY_SKIP = {
    "시스템", "구축", "전산", "보안", "홈페이지", "자율", "통신",
    "정보서비스", "유지보수", "유지관리", "통합관제", "정보조사",
}

def iris_view_url(ancm_id, prg="ancmIng"):
    return IRIS_VIEW.format(ancm=ancm_id, prg=prg or "ancmIng")

def iris_day(value):
    return parse_dt(str(value or "").replace(".", "-"))

def iris_strip_noise(text):
    s = text or ""
    for name in IRIS_NOISE:
        s = s.replace(name, " ")
    return s

def defense_match(text):
    return any(k in (text or "") for k in CFG["defense_keywords"])

def iris_relevant(title, body=""):
    """제목의 ICT·국방 키워드, 또는 접수 안내를 뺀 본문의 ICT 키워드가 있으면 남긴다."""
    if excluded(title or ""):
        return False
    title = clean(title or "")
    if IRIS_SKIP_TITLE.match(title):
        return False
    if "통합연구지원시스템" in title and "운영" in title:
        return False
    if ict_match(title) or defense_match(title):
        return True
    text = iris_strip_noise(body or "").upper()
    return any(k.upper() in text for k in CFG["ict_keywords"] if k not in IRIS_BODY_SKIP)

def parse_iris_ancm_json(payload):
    """IRIS 사업공고 목록 JSON에서 공고 행을 뽑는다."""
    if not isinstance(payload, dict):
        raise RuntimeError("IRIS 목록 응답이 JSON 객체가 아님")
    items = payload.get("listBsnsAncmBtinSitu")
    if items is None:
        raise RuntimeError("IRIS 목록 JSON에 listBsnsAncmBtinSitu 가 없음")
    if not isinstance(items, list):
        raise RuntimeError("IRIS 목록 JSON의 listBsnsAncmBtinSitu 형식이 아님")
    rows, seen = [], set()
    for it in items:
        if not isinstance(it, dict):
            continue
        ancm_id = str(it.get("ancmId") or "").strip()
        title = clean(it.get("ancmTl") or "")
        if not ancm_id or not title or ancm_id in seen:
            continue
        seen.add(ancm_id)
        prg = "ancmPre" if (it.get("rcveStt") or "") == "예정" else "ancmIng"
        if (it.get("rcveStt") or "") == "완료":
            prg = "ancmEnd"
        rows.append({
            "ancm_id": ancm_id,
            "title": title,
            "agency": clean(it.get("sorgnNm") or ""),
            "demand": clean(it.get("blngGovdSeNm") or it.get("blngGovdSe") or ""),
            "notice_no": clean(it.get("ancmNo") or ""),
            "posted": iris_day(it.get("ancmDe") or it.get("rcveStrDe")),
            "start": iris_day(it.get("rcveStrDe")),
            "deadline": iris_day(it.get("rcveEndDe")),
            "status": clean(it.get("rcveStt") or ""),
            "prg": prg,
            "url": iris_view_url(ancm_id, prg if prg != "ancmEnd" else "ancmIng"),
        })
    pag = payload.get("paginationInfo") if isinstance(payload.get("paginationInfo"), dict) else {}
    return rows, pag

def parse_iris_ancm_html(html):
    """목록 JSON을 못 받을 때 첫 화면 HTML에서 공고를 읽는다. 마감일은 상세에서 보탠다."""
    rows, seen = [], set()
    for blk in re.findall(r"<li\b[^>]*>.*?</li>", html or "", re.S):
        m = re.search(r"f_bsnsAncmBtinSituListForm_view\('(\d+)'\s*,\s*'([^']+)'\)", blk)
        if not m or m.group(1) in seen:
            continue
        title_m = re.search(r"<a\b[^>]*>(.*?)</a>", blk, re.S)
        title = clean(title_m.group(1) if title_m else "")
        if not title:
            continue
        inst = ""
        im = re.search(r'class="inst_title"[^>]*>(.*?)</span>', blk, re.S)
        if im:
            inst = clean(im.group(1))
        demand, agency = "", inst
        if ">" in inst:
            demand, agency = [clean(x) for x in inst.split(">", 1)]
        notice = ""
        nm = re.search(r"공고번호\s*:</em>\s*([^<]+)", blk)
        if nm:
            notice = clean(nm.group(1))
        posted = ""
        dm = re.search(r"공고일자\s*:</em>\s*([^<]+)", blk)
        if dm:
            posted = iris_day(dm.group(1))
        seen.add(m.group(1))
        prg = m.group(2) or "ancmIng"
        rows.append({
            "ancm_id": m.group(1),
            "title": title,
            "agency": agency,
            "demand": demand,
            "notice_no": notice,
            "posted": posted,
            "start": "",
            "deadline": "",
            "status": "예정" if prg == "ancmPre" else "진행중",
            "prg": prg,
            "url": iris_view_url(m.group(1), prg),
        })
    return rows

def parse_iris_ancm_detail(html):
    """IRIS 사업공고 상세에서 부처·전문기관·접수기간·본문을 읽는다. 메뉴·바닥글은 보지 않는다."""
    def field(name):
        m = re.search(rf"<strong>\s*{name}\s*</strong>\s*<span\b[^>]*>(.*?)</span>", html or "", re.S)
        return clean(m.group(1)) if m else ""
    period = field("접수기간")
    start = end = ""
    pm = re.search(r"(20\d\d[.\-]\d\d[.\-]\d\d)\s*~\s*(20\d\d[.\-]\d\d[.\-]\d\d)", period)
    if pm:
        start, end = iris_day(pm.group(1)), iris_day(pm.group(2))
    body_m = re.search(
        r'class="se-contents"[^>]*>(.*?)(?:<div class="add_file_list"|<!--//tstyle_view-->|$)',
        html or "", re.S,
    )
    body = text_of(body_m.group(1) if body_m else "")
    deadline = end
    clock = re.search(r"(\d{1,2})\s*시\s*까지", body)
    if deadline and clock and int(clock.group(1)) < 24:
        deadline = f"{deadline[:10]} {int(clock.group(1)):02d}:00"
    elif not deadline:
        deadline = range_deadline(body) or find_deadline(body)
    rebid = field("재공고 여부").upper() == "Y" or "재공고" in (field("공고명") or "")
    return {
        "title": field("공고명"),
        "agency": field("전문기관"),
        "demand": field("소관부처"),
        "notice_no": field("공고번호"),
        "posted": iris_day(field("공고일자")),
        "start": start,
        "deadline": deadline,
        "amount": find_amount(body),
        "body": body,
        "rebid": rebid,
    }

def iris_session():
    s = requests.Session()
    r = s.get(IRIS_LIST_VIEW, headers=UA, timeout=TO, verify=False)
    r.raise_for_status()
    return s, r.text

def iris_list_payload(prg, page):
    return {
        "ancmPrg": prg, "pageIndex": str(page), "ancmId": "", "ancmNo": "", "ancmTurn": "",
        "seq": "", "hirkSorgnBsnsCd": "", "bsnsAncmTap": "", "shSorgnYyBsnsCd": "",
        "sorgnIdArr": "", "ancmSttArr": "", "pbofrTpArr": "", "qualCndtArr": "",
        "blngGovdSeArr": "", "techFildArr": "", "shBsnsYy": "", "bsnsTl": "",
    }

def iris_fetch_list_page(session, prg, page):
    headers = {**UA, "Accept": "application/json, text/javascript, */*; q=0.01",
               "X-Requested-With": "XMLHttpRequest", "Referer": IRIS_LIST_VIEW}
    r = session.post(IRIS_LIST_API, data=iris_list_payload(prg, page), headers=headers, timeout=TO, verify=False)
    r.raise_for_status()
    try:
        return r.json()
    except ValueError:
        raise RuntimeError("IRIS 목록 응답이 JSON이 아님")

def iris_fetch_detail(session, url):
    r = session.get(url, headers={**UA, "Referer": IRIS_LIST_VIEW}, timeout=TO, verify=False)
    r.raise_for_status()
    return parse_iris_ancm_detail(r.text)

def src_iris(session=None, pause=None, view_html=None):
    """접수중·접수예정 사업공고를 읽고, 상세는 캐시하며 요청 사이에 짧게 쉰다."""
    pause = IRIS_PAUSE if pause is None else pause
    own = session is None
    if own:
        session, view_html = iris_session()
    rows, seen = [], set()
    json_ok = False
    try:
        for prg, _ in IRIS_TABS:
            page = 1
            while page <= IRIS_MAX_PAGES:
                payload = iris_fetch_list_page(session, prg, page)
                parsed, pag = parse_iris_ancm_json(payload)
                json_ok = True
                fresh = [row for row in parsed if row["ancm_id"] not in seen]
                if not fresh:
                    break
                for row in fresh:
                    seen.add(row["ancm_id"])
                    rows.append(row)
                total_pages = int(pag.get("totalPageCount") or 1)
                if page >= total_pages or not parsed:
                    break
                page += 1
                if pause:
                    time.sleep(pause)
    except Exception:
        if json_ok:
            raise
        html = view_html
        if html is None:
            html = session.get(IRIS_LIST_VIEW, headers=UA, timeout=TO, verify=False).text
        rows = parse_iris_ancm_html(html)
        if not rows:
            raise
    out = []
    for i, row in enumerate(rows):
        title = row["title"]
        if excluded(title) or IRIS_SKIP_TITLE.match(title):
            continue
        if row.get("status") == "완료":
            continue
        if row.get("deadline") and not life.still_open(row["deadline"], NOW_STR):
            continue
        info = {
            "title": title, "body": "", "deadline": row.get("deadline") or "",
            "posted": row.get("posted") or "", "agency": row.get("agency") or "",
            "notice_no": row.get("notice_no") or "", "amount": "",
            "demand": row.get("demand") or "", "rebid": "재공고" in title,
        }
        try:
            if i and pause:
                time.sleep(pause)
            info = _cached_detail("iris-" + row["ancm_id"], lambda u=row["url"]: iris_fetch_detail(session, u))
        except Exception:
            if not (ict_match(title) or defense_match(title)):
                continue
        title = info.get("title") or title
        body = info.get("body") or ""
        deadline = info.get("deadline") or row.get("deadline") or ""
        if deadline and not life.still_open(deadline, NOW_STR):
            continue
        posted = info.get("posted") or row.get("posted") or ""
        agency = info.get("agency") or row.get("agency") or "IRIS"
        demand = info.get("demand") or row.get("demand") or ""
        out.append((
            "IRIS", "기관 사이트", title, row["url"], agency, posted, "iris-" + row["ancm_id"],
            {"deadline": deadline, "amount": info.get("amount") or "",
             "notice_no": info.get("notice_no") or row.get("notice_no") or row["ancm_id"],
             "contract": "", "limits": [], "demand": demand, "body": body,
             "rebid": bool(info.get("rebid"))},
        ))
    return out

def drop_iris_overlap(recs, prev_notices=None):
    """같은 제목이 IITP·KEIT 등 원래 기관 출처에 있으면 IRIS 행을 빼 한 건만 남긴다."""
    keys = {dual_title_key(r.get("title") or "") for r in recs or [] if r.get("source") in IRIS_OVERLAP_SOURCES}
    for rec in prev_notices or []:
        if rec.get("source") in IRIS_OVERLAP_SOURCES and rec.get("title"):
            keys.add(dual_title_key(rec["title"]))
    out = []
    for rec in recs or []:
        if rec.get("source") == "IRIS" and dual_title_key(rec.get("title") or "") in keys:
            continue
        out.append(rec)
    return out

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
    base = "https://apis.data.go.kr/1230000/ad/BidPublicInfoService02"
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

D2B_HOME = "https://www.d2b.go.kr/"
D2B_LIST = "https://www.d2b.go.kr/pcb/bid/bidAnnounceList.do?key=114"  # 입찰공고 목록(상세 주소를 못 만들 때의 대체 링크)
# 공고구분 → 상세 화면 코드. 실제 상세 화면 주소에서 확인한 값: 정상 A, 긴급 B, 정정 H, 취소 J, 재공고 D.
D2B_SE_CODE = (("취소", "J"), ("긴급", "B"), ("정정", "H"), ("재공고", "D"), ("정상", "A"))
D2B_CONT_CODE = (("일반", "A"), ("제한", "C"))  # 계약방법: 일반경쟁 A, 제한경쟁 C

def d2b_field(it, *names):
    for n in names:
        v = it.get(n)
        if v is not None and str(v).strip(): return str(v).strip()
    return ""

def d2b_decision_no(it, code, no):
    """판단번호(물품·용역) 또는 공사번호(시설)를 찾는다. (판단번호, 연도)를 돌려준다.
    응답에 전용 항목이 있으면 그것을 쓰고, 없으면 'G2B 공고번호'(예: 2025UMM001700246-01)나
    '통합참조번호'(예: 2025UMM00246) 모양의 값에서 뽑는다."""
    dcsn = d2b_field(it, "dcsNo", "cntrwkNo", "dcsnNumb", "csrtNumb", "jdgmnNo", "jdgmnNumb")
    if dcsn:
        m = re.match(r"^(\d{4})-", dcsn)
        return dcsn, (m.group(1) if m else d2b_field(it, "demandYear", "pblancYear") or d2b_field(it, "pblancDate")[:4])
    digits = no[len(code):]
    for v in it.values():
        if not isinstance(v, str) or re.search(r"\s", v): continue
        m = re.match(r"^(\d{4})" + re.escape(code) + re.escape(digits) + r"(.+)-\d{2}$", v)  # G2B 공고번호-차수
        if m: return m.group(2), m.group(1)
    for v in it.values():
        if not isinstance(v, str) or re.search(r"\s", v): continue
        m = re.match(r"^(\d{4})" + re.escape(code) + r"(.+)$", v)  # 통합참조번호
        if m and not m.group(2).startswith(digits): return m.group(2), m.group(1)
    return "", ""

def d2b_detail_url(it):
    """국방전자조달 공고 상세 화면 주소. 필요한 값이 하나라도 없으면 빈 문자열을 돌려준다(짐작해서 만들지 않는다).
    판단번호가 숫자만이면 물품·용역 화면(/pdb/), 'YYYY-NNNNN' 꼴(공사번호)이면 시설 화면(/peb/)으로 간다."""
    no = d2b_field(it, "pblancNo")
    odr = d2b_field(it, "pblancOdr")
    code = d2b_field(it, "orntCode", "dprtCode") or (no[:3] if re.match(r"^[A-Z]{3}\d", no) else "")
    se = d2b_field(it, "pblancSeCode") or next((c for k, c in D2B_SE_CODE if k in d2b_field(it, "pblancSe")), "")
    if not (no and odr and code and se): return ""
    dcsn, year = d2b_decision_no(it, code, no)
    year = d2b_field(it, "demandYear", "pblancYear") or year
    if not (dcsn and year): return ""
    date = re.sub(r"\D", "", d2b_field(it, "pblancDate"))[:8]
    cont = next((c for k, c in D2B_CONT_CODE if k in d2b_field(it, "cntrctMth")), "")
    from urllib.parse import urlencode
    p = [("dprt_code", code), ("anmt_divs", se), ("anmt_numb", no), ("rqst_degr", odr), ("dcsn_numb", dcsn)]
    if re.match(r"^\d{4}-", dcsn):  # 시설(공사·용역)
        p += [("rqst_year", year)] + ([("anmt_date", date)] if date else []) + [("csrt_numb", dcsn), ("lv2Divs", "1")]
        p += ([("cont_mthd", cont)] if cont else []) + [("pageDivs", "E1")]
        return "https://www.d2b.go.kr/peb/bid/announceView.do?" + urlencode(p)
    p += [("csrt_numb", dcsn), ("rqst_year", year), ("bsic_stat", "1")] + ([("anmt_date", date)] if date else [])
    p += [("lv2Divs", "1"), ("lv1Divs", "PDB")] + ([("cont_mthd", cont)] if cont else []) + [("pageDivs", "S1")]
    return "https://www.d2b.go.kr/pdb/bid/bidAnnounceView.do?" + urlencode(p)

def src_d2b():
    base = "https://apis.data.go.kr/1690000/BidPblancInfoService/getDmstcCmpetBidPblancList"
    items = api_items(base, {"anmtDateBegin": (NOW - timedelta(days=CFG["lookback_days"])).strftime("%Y%m%d"), "anmtDateEnd": NOW.strftime("%Y%m%d")})
    out = []
    if items: print("[D2B] 응답 필드: " + ", ".join(sorted(items[0].keys())))
    linked = 0
    for it in items:
        title = it.get("bidNm", ""); ornt = it.get("ornt", "")
        tag = tag_agency(ornt) or "국방전자조달"
        if tag in ("IITP", "NIA", "NIPA", "KEIT", "조달청 서울"): tag = "국방전자조달"
        busi = it.get("busiDivs", "") or ""
        kind = kind_of(("재공고 " if "재공고" in it.get("pblancSe", "") else "") + ("정정 " if "정정" in it.get("pblancSe", "") else "") + title, busi)
        dl = parse_dt(it.get("biddocPresentnClosDt") or it.get("bidPartcptRegistClosDt") or "")
        publisher = blank(it.get("pblictInstt")) or blank(ornt)
        se = it.get("pblancSe") or ""

        # 사업명 링크: 상세 화면 주소를 만들 수 있으면 그것을, 못 만들면 입찰공고 목록 화면으로 연결한다.
        detail_url = d2b_detail_url(it) or next((v for v in it.values() if isinstance(v, str) and v.startswith("http")), D2B_LIST)
        row = rec(tag, "국방전자조달 API", title, detail_url, publisher, fmt_amount(it.get("bsicExpt") or 0),
                  dl, parse_dt(it.get("pblancDate", "")), kind, f"d2b-{it.get('pblancNo')}-{it.get('pblancOdr')}",
                  blank(it.get("pblancNo")), blank(it.get("cntrctMth")), d2b_limits(it), blank(ornt))
        row.update(track="api:국방전자조달", base_no=str(it.get("pblancNo") or ""), ord=str(it.get("pblancOdr") or ""),
                   cancel="취소" in se, amend=("정정" in se or "변경" in se),
                   rebid="재공고" in se, spec_ref=blank(it.get("bfSpecRgstNo")), ref_no=blank(it.get("refNo")), bid_refs=[])
        out.append(row)
        linked += bool(d2b_detail_url(it))
    if items: print(f"[D2B] 상세 주소 생성 {linked}/{len(items)}건 (나머지는 목록 화면 링크)")
    return out

# ---------- 실행 ----------
SITE = {"NIA": src_nia, "NIPA": src_nipa, "KEIT": src_keit, "IITP": src_iitp, "IITP_사업공고": src_iitp_iris,
        "ADD": src_add, "ICMTC": src_icmtc, "IRIS": src_iris}
# 해외(박스) 망에서 접속이 막힌 기관 사이트: 연결만 확인하고, 공고는 API(나라장터/국방전자조달)로 받는다
PROBE = {"방위사업청": "https://www.dapa.go.kr/", "국방부": "https://www.mnd.go.kr/",
         "기품원": "https://www.dtaq.re.kr/", "국방전자조달": "https://www.d2b.go.kr/", "나라장터": "https://www.g2b.go.kr/"}
ORDER = ["방위사업청", "국방부", "국방전자조달", "조달청 서울", "나라장터", "ADD", "ICMTC", "군수사", "국기연", "기품원", "IITP", "NIA", "NIPA", "KEIT", "IRIS"]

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
        jobs = {"site:" + KR_SITE: src_iitp, "site:IITP_사업공고": src_iitp_iris, KR_API: src_prespec,
                "site:ADD": src_add, "site:ICMTC": src_icmtc}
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
        def wanted(v):
            if excluded(v[2]): return False
            if name in ("ADD", "ICMTC"):
                info = v[7] if len(v) > 7 else {}
                return ict_notice(v[2], info.get("body") or "") and life.still_open(info.get("deadline"), NOW_STR)
            if name == "IRIS":
                info = v[7] if len(v) > 7 else {}
                return iris_relevant(v[2], info.get("body") or "") and life.still_open(info.get("deadline"), NOW_STR)
            if len(v) > 7:  # IITP 사업공고: IITP가 내는 공고라 ICT 키워드는 따지지 않고, 마감 전인 것만 담는다
                return life.still_open(v[7].get("deadline"), NOW_STR)
            return ict_match(v[2]) and recent(v[5])
        cand = [v for v in val if wanted(v)]
        def build(v):
            src, via, title, url, agency, posted, rid = v[:7]
            key = rid
            if len(v) > 7: info = v[7]
            else: info = detail(key, iitp_detail_text(rid.split("-")[1]) if src == "IITP" else url)
            busi = "사업공고" if len(v) > 7 else ""
            row = rec(src, via, title, url, agency, info.get("amount"), info.get("deadline"), posted, kind_of(title, busi), rid,
                      info.get("notice_no") or "", info.get("contract") or "", info.get("limits") or [], info.get("demand") or "")
            base, odr = life.split_no(row.get("notice_no") or "")
            row.update(track="site:" + name, base_no=base or rid, ord=odr, spec_ref="", ref_no="", bid_refs=[],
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
    recs = merge_dual_records(list(merged.values()), prev.get("notices") or [])
    recs = drop_iris_overlap(recs, prev.get("notices") or [])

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
    for board in KR_BOARDS:
        if results.get("site:" + board, ("error",))[0] != "ok":
            blocked.add("site:" + board)
    if results.get(KR_API, ("error",))[0] != "ok":
        blocked.add(KR_API)
    ok_tracks -= blocked
    today = NOW.strftime("%Y-%m-%d")
    hist = load("history.json", {"items": {}})
    life.hold_tracks(hist, prev.get("notices") or [], blocked)
    hist = life.apply_history(hist, recs, ok_tracks, today, now=NOW_STR)
    life.prune_expired(hist, NOW_STR)
    for k in [k for k, it in hist.get("items", {}).items() if excluded((it.get("latest") or {}).get("title") or "")]:
        del hist["items"][k]  # 제외 단어(예: 선정 결과)가 새로 생기면 이미 쌓인 공고도 함께 뺀다
    keep = drop_iris_overlap(drop_dual_display(life.display_notices(hist, NOW_STR)))

    seen = load("seen.json", {"ids": []}); seen_ids = set(seen.get("ids", []))
    first_run = not seen_ids
    soon_limit = NOW + timedelta(days=CFG["closing_soon_days"])
    prev_notices = prev.get("notices") or load("latest.json", {}).get("notices") or []
    prev_updated = prev.get("updated") or load("latest.json", {}).get("updated") or ""
    first_seen = load_first_seen_map(seen, hist)
    baseline_ids = {str(x) for x in (seen.get("baseline_ids") or []) if x}
    missing = [rid for rid in seen_ids if rid not in first_seen]
    git_dates = {}
    if not first_run and (missing or not baseline_ids):
        snaps = git_seen_snapshots()
        if not baseline_ids:
            baseline_ids = git_baseline_ids(snapshots=snaps)
        git_dates = git_first_seen_dates(snapshots=snaps)
    first_seen = remember_first_seen(
        first_seen, keep, seen_ids, today, first_run=first_run, baseline_ids=baseline_ids,
        prev_notices=prev_notices, prev_updated=prev_updated, git_dates=git_dates,
    )
    apply_is_new(keep, first_seen, today, first_run=first_run, baseline_ids=baseline_ids)
    for r in keep:
        d = dt_obj(r["deadline"]); r["closing_soon"] = bool(d and NOW <= d <= soon_limit)
    keep.sort(key=sort_key)
    stamp_history_first_seen(hist, first_seen)
    save("history.json", hist)
    pending = kakao.detect_new_bids(keep, seen_ids, prev_notices, first_run)
    pending = merge_dual_records(pending, prev_notices)
    pending = drop_iris_overlap(pending, prev_notices)
    kakao.accumulate_pending(pending, NOW_STR, kr_only)
    seen_out = {
        "ids": sorted(seen_ids | {r["id"] for r in keep}),
        "first_seen": dict(sorted(first_seen.items())),
        "updated": NOW.isoformat(),
    }
    if first_run:
        seen_out["baseline_ids"] = sorted(seen_out["ids"])
    elif baseline_ids:
        seen_out["baseline_ids"] = sorted(baseline_ids)
    save("seen.json", seen_out)
    save("detail_cache.json", dict(sorted(DETAIL_CACHE.items())))

    # 기관별 상태
    api_g = results.get("api:나라장터", ("skip", ""))
    api_d = results.get("api:국방전자조달", ("skip", ""))
    api_p = results.get(KR_API, ("skip", ""))
    iitp_wait = overseas_block(results.get("site:" + KR_SITE))
    add_wait = overseas_block(results.get("site:ADD"))
    icmtc_wait = overseas_block(results.get("site:ICMTC"))
    prespec_wait = overseas_block(api_p)
    prev_by = {row.get("source"): row for row in (prev.get("sources") or [])}
    wait_note = domestic_wait_note(prev.get("updated") or "")
    prespec_note = domestic_wait_note(prev.get("updated") or "", "사전규격은 국내 수집 대기")
    G2B_COVER = ("나라장터", "조달청 서울", "ADD", "국기연", "기품원", "국방부", "IITP", "NIA", "NIPA", "KEIT")
    D2B_COVER = ("국방전자조달", "방위사업청", "군수사", "ADD", "국기연", "기품원", "국방부")
    EXTRA = {"국기연": "자체 입찰 게시판 없음(공고는 나라장터·국방전자조달에 게시)",
             "군수사": "국방전자조달 발주기관 '군수사령부'(육·해·공군)로 분류",
             "조달청 서울": "나라장터 공고기관 '서울지방조달청'으로 분류",
             "국방부": "국방부 직할 부대·기관 공고를 기관명으로 분류",
             "ADD": "제안서 공모는 국방과학연구소 공모안내에서 수집",
             "ICMTC": "민군협력진흥원 공지사항(사업공고)에서 수집",
             "IRIS": "범부처통합연구지원시스템 사업공고에서 수집"}
    kr_refresh = {KR_SITE, "ADD", "ICMTC"}
    per = []
    for s in ORDER:
        n = sum(1 for r in keep if r["source"] == s and not r.get("prespec") and r.get("life") not in ("cancelled", "removed"))
        n_pre = sum(1 for r in keep if r["source"] == s and r.get("prespec") and r.get("life") not in ("cancelled", "removed"))
        if kr_only and s not in kr_refresh:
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
        if s == "ICMTC" and icmtc_wait:
            per.append({"source": s, "status": DOMESTIC, "count": n, "prespec": n_pre, "note": wait_note})
            continue
        notes, site_ok = [], False
        if s == "ADD" and add_wait:
            notes.append(wait_note)
        if s in SITE and results.get("site:" + s):
            x = results["site:" + s]
            if x[0] == "ok":
                site_ok = True; notes.append(f"기관 사이트 게시판 확인 (최근 {len(x[1])}건 중 ICT {x[2]}건)")
            else: notes.append("기관 사이트 실패: " + x[1])
        if s == KR_SITE and results.get("site:IITP_사업공고"):
            x = results["site:IITP_사업공고"]
            notes.append(f"사업공고 확인 {len(x[1])}건" if x[0] == "ok" else "사업공고 실패: " + str(x[1]))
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

    counts = summary_counts(keep)
    bids = [r for r in keep if not is_prespec_row(r)]
    specs = [r for r in keep if is_prespec_row(r)]
    out = {"updated": NOW.strftime("%Y-%m-%d %H:%M"), "updated_tz": "KST", "first_run": first_run,
           "total": counts["total"], "prespec": counts["prespec"], "new": counts["new"],
           "closing_soon": counts["closing_soon"],
           "sources": per, "notices": keep}
    blob = json.dumps(out, ensure_ascii=False)
    key = service_key()
    if key and len(key) >= 12 and key in blob:
        raise SystemExit("수집 결과에 API 키가 포함되어 저장을 중단합니다.")
    save("latest.json", out)
    dump(os.path.join(SITE_DIR, "data.json"), out)

    waiting = [p["source"] for p in per if p["status"] == KEY_WAIT]
    failed = [p["source"] for p in per if p["status"] == "error"]
    for name, x in results.items():  # 실패한 수집원의 실제 오류 문장(키는 가림)을 로그에 남긴다
        if x[0] != "ok": print(f"[오류] {name}: {redact(str(x[1]))[:200]}")
    print(f"[{out['updated']} KST] 본공고 {len(bids)}건 · 사전규격 {len(specs)}건 · 신규 {out['new']}건 · 3일 내 마감 {out['closing_soon']}건")
    for p in per:
        print(f"  - {p['source']}: {p['status']} ({p['count']}) {p['note']}")
    print("API 키 대기: " + (", ".join(waiting) if waiting else "없음"))
    print("실패: " + (", ".join(failed) if failed else "없음"))
    print(f"사이트 데이터: {os.path.join(SITE_DIR, 'data.json')}")

if __name__ == "__main__":
    main(kr_only="--kr-only" in sys.argv)
