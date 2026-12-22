#!/usr/bin/env python3
"""수집이 끝난 뒤 화면 신규(is_new)이면서 새로 발견한 공고를 카카오톡 '나에게 보내기'로 알립니다.

run.py 가 이전 seen.json · 직전 목록과 비교해 data/pending_kakao.json 을 쓰고,
워크플로는 수집 상태 저장이 성공한 뒤에 이 스크립트를 실행합니다.
시크릿이 없거나 카카오 API가 실패해도 수집·배포는 계속됩니다.
키와 토큰은 로그에 남기지 않습니다.
"""
import json
import os
import re
import sys

import requests

BASE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(BASE, "data")
PENDING = os.path.join(DATA, "pending_kakao.json")
SITE_URL = "https://zl2su.github.io/Bid_monitor/"
TOKEN_URL = "https://kauth.kakao.com/oauth/token"
MEMO_URL = "https://kapi.kakao.com/v2/api/talk/memo/default/send"
TEXT_LIMIT = 200
TIMEOUT = 20
LINK = {"web_url": SITE_URL, "mobile_web_url": SITE_URL}
BUTTONS = [{"title": "입찰공고 보러가기", "link": dict(LINK)}]
DROPPED = {"cancelled", "removed"}


def notice_key(rec):
    """차수가 바뀌어도 같은 공고로 보기 위한 키. 출처 + 공고 원번호."""
    source = (rec.get("source") or "").strip()
    base = (rec.get("base_no") or "").strip()
    if not base:
        notice_no = (rec.get("notice_no") or "").strip()
        m = re.match(r"^(.*?)[-_](\d{1,3})$", notice_no)
        base = m.group(1) if m and m.group(1) else notice_no
    if base:
        return f"{source}|{base}"
    return f"id:{(rec.get('id') or '').strip()}"


def detect_new_bids(current, prev_ids, prev_notices, first_run=False):
    """이전 저장 상태에 없고 화면 신규(is_new)인 공고만 고른다.

    첫 수집·차수 변경·취소·삭제·이미 본 공고는 제외한다.
    is_new는 apply_is_new와 같이 게시일이 한국시간 오늘인 진행 중 공고이며,
    게시일이 없을 때만 최초 발견일을 본다. 예전에 게시된 공고가 이번 수집에서
    처음 보여도 알리지 않는다.
    """
    if first_run:
        return []
    seen_ids = {str(x) for x in (prev_ids or []) if x}
    prev_keys = set()
    for rec in prev_notices or []:
        if rec.get("id"):
            seen_ids.add(str(rec["id"]))
        prev_keys.add(notice_key(rec))
    if not seen_ids and not prev_keys:
        return []
    out, used = [], set()
    for rec in current or []:
        rid = str(rec.get("id") or "")
        key = notice_key(rec)
        if not rid or rid in seen_ids or key in prev_keys or key in used:
            continue
        if (rec.get("life") or "active") in DROPPED:
            continue
        if not rec.get("is_new"):
            continue
        used.add(key)
        out.append(rec)
    return out


def pending_payload(bids, updated="", kr_only=False):
    rows = []
    for rec in bids or []:
        rows.append({
            "id": rec.get("id") or "",
            "source": rec.get("source") or "",
            "agency": rec.get("agency") or "",
            "title": rec.get("title") or "",
            "base_no": rec.get("base_no") or "",
            "notice_no": rec.get("notice_no") or "",
            "prespec": bool(rec.get("prespec")),
            "life": rec.get("life") or "active",
        })
    return {"updated": updated, "kr_only": bool(kr_only), "bids": rows}


def write_pending(bids, updated="", kr_only=False, path=None):
    path = path or PENDING
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(pending_payload(bids, updated, kr_only), f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, path)
    return path


def load_pending(path=None):
    path = path or PENDING
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def agency_of(rec):
    return (rec.get("source") or rec.get("agency") or "기관미상").strip() or "기관미상"


def title_of(rec):
    return re.sub(r"\s+", " ", rec.get("title") or "").strip() or "(제목 없음)"


def clip(text, limit):
    text = text or ""
    if limit <= 0:
        return ""
    if len(text) <= limit:
        return text
    if limit == 1:
        return "…"
    return text[: limit - 1] + "…"


def _fit_lines(header, lines, limit=TEXT_LIMIT):
    text = header + "\n" + "\n".join(lines)
    if len(text) <= limit:
        return text
    overhead = len(header) + len(lines)  # header 뒤·줄 사이 줄바꿈
    remain = max(limit - overhead, 0)
    n = len(lines) or 1
    base, extra = divmod(remain, n)
    fitted = []
    for i, line in enumerate(lines):
        cap = base + (1 if i < extra else 0)
        fitted.append(clip(line, cap) if cap else "")
    text = header + "\n" + "\n".join(fitted)
    return text if len(text) <= limit else clip(text, limit)


def format_message(bids, limit=TEXT_LIMIT):
    """0건이면 빈 문자열. 1–3건은 전체 목록, 4건 이상은 기관 요약. 200자를 넘기면 … 로 줄인다."""
    bids = list(bids or [])
    n = len(bids)
    if n == 0:
        return ""
    header = f"[입찰공고 모니터] 신규 공고 {n}건"
    if n <= 3:
        lines = [f"• [{agency_of(b)}] {title_of(b)}" for b in bids]
        return _fit_lines(header, lines, limit)
    counts = {}
    for b in bids:
        name = agency_of(b)
        counts[name] = counts.get(name, 0) + 1
    agency_bits = [f"{name} {cnt}건" for name, cnt in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))]
    agency_line = "기관: " + ", ".join(agency_bits)
    tail = f" 외 {n - 1}건"
    title_line = f"• {title_of(bids[0])}{tail}"
    text = f"{header}\n{agency_line}\n{title_line}"
    if len(text) <= limit:
        return text
    # 기관 줄을 먼저 줄이고, 그래도 넘치면 대표 공고명을 줄인다.
    budget_agency = limit - len(header) - 1 - 1 - len(f"• …{tail}")
    if budget_agency < len("기관: …"):
        agency_line = clip(agency_line, max(limit - len(header) - 2 - len(title_line), 1))
    else:
        agency_line = clip(agency_line, budget_agency)
    title_budget = limit - len(header) - 1 - len(agency_line) - 1 - len("• ") - len(tail)
    title_line = "• " + clip(title_of(bids[0]), max(title_budget, 1)) + tail
    text = f"{header}\n{agency_line}\n{title_line}"
    return text if len(text) <= limit else clip(text, limit)


def template_object(text):
    return {
        "object_type": "text",
        "text": text,
        "link": dict(LINK),
        "buttons": [{"title": b["title"], "link": dict(b["link"])} for b in BUTTONS],
    }


def parse_refresh_tokens(env=None):
    env = os.environ if env is None else env
    raw = (env.get("KAKAO_REFRESH_TOKENS") or "").strip()
    if not raw:
        raw = (env.get("KAKAO_REFRESH_TOKEN") or "").strip()
    if not raw:
        return []
    out, seen = [], set()
    for part in re.split(r"[,;\n]+", raw):
        token = part.strip()
        if token and token not in seen:
            seen.add(token)
            out.append(token)
    return out


def kakao_credentials(env=None):
    env = os.environ if env is None else env
    key = (env.get("KAKAO_REST_API_KEY") or "").strip()
    tokens = parse_refresh_tokens(env)
    return key, tokens


def redact(msg, env=None, extra=None):
    msg = str(msg or "")
    env = os.environ if env is None else env
    secrets = []
    key = (env.get("KAKAO_REST_API_KEY") or "").strip()
    if key:
        secrets.append(key)
    secrets.extend(parse_refresh_tokens(env))
    access = (env.get("KAKAO_ACCESS_TOKEN") or "").strip()
    if access:
        secrets.append(access)
    secrets.extend(extra or [])
    for secret in secrets:
        if secret and len(str(secret)) >= 4:
            msg = msg.replace(str(secret), "***")
    msg = re.sub(r"(Bearer\s+)\S+", r"\1***", msg, flags=re.I)
    msg = re.sub(r"((?:refresh_token|access_token|client_id)=)[^&\s\"']+", r"\1***", msg, flags=re.I)
    return msg


def _json_body(response):
    try:
        data = response.json()
        return data if isinstance(data, dict) else {}
    except ValueError:
        return {}


def refresh_access_token(rest_api_key, refresh_token, post=None):
    post = post or requests.post
    response = post(
        TOKEN_URL,
        data={
            "grant_type": "refresh_token",
            "client_id": rest_api_key,
            "refresh_token": refresh_token,
        },
        timeout=TIMEOUT,
    )
    body = _json_body(response)
    if response.status_code != 200 or not body.get("access_token"):
        err = body.get("error_description") or body.get("error") or body.get("msg") or f"HTTP {response.status_code}"
        raise RuntimeError(redact(f"토큰 갱신 실패: {err}"))
    return body


def send_memo(access_token, text, post=None):
    post = post or requests.post
    payload = template_object(text)
    response = post(
        MEMO_URL,
        headers={
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/x-www-form-urlencoded;charset=utf-8",
        },
        data={"template_object": json.dumps(payload, ensure_ascii=False)},
        timeout=TIMEOUT,
    )
    body = _json_body(response)
    if response.status_code != 200 or body.get("result_code") != 0:
        err = body.get("msg") or body.get("error_description") or f"HTTP {response.status_code}"
        raise RuntimeError(redact(f"메시지 전송 실패: {err}"))
    return body


def notify_recipients(text, rest_api_key, refresh_tokens, post=None, log=print):
    """수신자마다 토큰을 갱신하고 메시지 1통을 보낸다. 한 명이 실패해도 나머지는 계속한다."""
    sent = 0
    for i, refresh in enumerate(refresh_tokens, 1):
        try:
            token_body = refresh_access_token(rest_api_key, refresh, post=post)
            access = token_body["access_token"]
            if token_body.get("refresh_token") and token_body.get("refresh_token") != refresh:
                log(f"[카카오] 수신자 {i}: 리프레시 토큰이 갱신되었습니다. GitHub Secret을 새 값으로 바꿔 주세요.")
            send_memo(access, text, post=post)
            sent += 1
            log(f"[카카오] 수신자 {i}: 나에게 보내기 완료")
        except Exception as e:
            log(f"[카카오] 수신자 {i}: 알림 실패 ({redact(e, extra=[rest_api_key, refresh])})")
    return sent


def main(argv=None, env=None, post=None, pending_path=None, log=print):
    env = os.environ if env is None else env
    pending = load_pending(pending_path)
    bids = pending.get("bids") if isinstance(pending.get("bids"), list) else []
    if not pending:
        log("[카카오] 이번 수집의 신규 목록이 없어 알림을 건너뜁니다.")
        return 0
    if not bids:
        log("[카카오] 신규 공고 없음, 알림을 보내지 않습니다.")
        return 0
    text = format_message(bids)
    if not text:
        log("[카카오] 신규 공고 없음, 알림을 보내지 않습니다.")
        return 0
    key, tokens = kakao_credentials(env)
    if not key or not tokens:
        log("[카카오] KAKAO_REST_API_KEY 또는 리프레시 토큰이 없어 알림을 건너뜁니다.")
        return 0
    log(f"[카카오] 신규 공고 {len(bids)}건, 수신자 {len(tokens)}명에게 알림을 보냅니다.")
    notify_recipients(text, key, tokens, post=post, log=log)
    return 0


if __name__ == "__main__":
    sys.exit(main())
