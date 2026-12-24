#!/usr/bin/env python3
"""수집이 끝난 뒤 화면 신규(is_new)이면서 새로 발견한 공고를 카카오톡과 Google Chat으로 알립니다.

run.py 가 이전 seen.json · 직전 목록과 비교해 신규를 찾고, 아직 알리지 않은 공고를
data/pending_notify.json 에 합칩니다. 본 수집(monitor.yml)은 이 대기열만 커밋하고,
국내 한정 수집(kr-fill.yml)이 대기열 전체를 한 통으로 알립니다.
국내 러너가 꺼져 국내 수집이 끝나지 않으면, 본 수집의 대체 알림 작업이
최대 10분을 기다린 뒤 아직 대기열에 남은 공고를 보냅니다.
전송이 성공한 뒤에만 data/notified.json 에 기록하고 대기열에서 빼므로, 전송이
실패하면 다음 국내 수집이나 대체 알림에서 다시 보냅니다. 카카오톡과 Google Chat은
같은 신규 목록을 쓰며, 한쪽 시크릿이 없거나 전송이 실패해도 다른 쪽 알림과
수집·배포는 계속됩니다. 키·토큰·웹훅 URL은 로그에 남기지 않습니다.
"""
import json
import os
import re
import subprocess
import sys
import time

import requests

BASE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(BASE, "data")
PENDING = os.path.join(DATA, "pending_notify.json")
NOTIFIED = os.path.join(DATA, "notified.json")
SITE_URL = "https://zl2su.github.io/Bid_monitor/"
TOKEN_URL = "https://kauth.kakao.com/oauth/token"
MEMO_URL = "https://kapi.kakao.com/v2/api/talk/memo/default/send"
TEXT_LIMIT = 200
GOOGLE_CHAT_TEXT_LIMIT = 4096
TIMEOUT = 20
LINK = {"web_url": SITE_URL, "mobile_web_url": SITE_URL}
BUTTONS = [{"title": "입찰공고 보러가기", "link": dict(LINK)}]
DROPPED = {"cancelled", "removed"}
FALLBACK_WAIT_SECONDS = 600
FALLBACK_POLL_SECONDS = 60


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
            "deadline": rec.get("deadline") or "",
            "url": rec.get("url") or "",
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


def pending_bids(pending):
    rows = pending.get("bids") if isinstance(pending, dict) else None
    return [row for row in (rows or []) if isinstance(row, dict)]


def notified_path_for(pending_path=None, notified_path=None):
    if notified_path:
        return notified_path
    if pending_path:
        return os.path.join(os.path.dirname(os.path.abspath(pending_path)), "notified.json")
    return NOTIFIED


def empty_notified():
    return {"ids": [], "keys": [], "updated": ""}


def load_notified(path=None):
    path = path or NOTIFIED
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            return empty_notified()
        ids = [str(x) for x in (data.get("ids") or []) if x]
        keys = [str(x) for x in (data.get("keys") or []) if x]
        return {"ids": ids, "keys": keys, "updated": data.get("updated") or ""}
    except (OSError, json.JSONDecodeError):
        return empty_notified()


def save_notified(state, path=None):
    path = path or NOTIFIED
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    ids = sorted({str(x) for x in (state.get("ids") or []) if x})
    keys = sorted({str(x) for x in (state.get("keys") or []) if x})
    payload = {"ids": ids, "keys": keys, "updated": state.get("updated") or ""}
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, path)
    return path


def bid_identity(rec):
    rid = str((rec or {}).get("id") or "").strip()
    return rid, notice_key(rec or {})


def already_notified(rec, notified):
    notified = notified or empty_notified()
    ids = {str(x) for x in (notified.get("ids") or []) if x}
    keys = {str(x) for x in (notified.get("keys") or []) if x}
    rid, key = bid_identity(rec)
    return bool((rid and rid in ids) or (key and key in keys))


def merge_pending_bids(*groups, notified=None):
    """대기열을 합치고 ID·공고키 중복과 이미 알린 공고를 뺀다."""
    notified = notified or empty_notified()
    out, seen_ids, seen_keys = [], set(), set()
    for group in groups:
        for rec in group or []:
            if not isinstance(rec, dict):
                continue
            rid, key = bid_identity(rec)
            if not rid and not key:
                continue
            if already_notified(rec, notified):
                continue
            if (rid and rid in seen_ids) or (key and key in seen_keys):
                continue
            if rid:
                seen_ids.add(rid)
            if key:
                seen_keys.add(key)
            out.append(rec)
    return out


def accumulate_pending(bids, updated="", kr_only=False, path=None, notified_path=None):
    """이번 수집 신규를 기존 대기열에 합친다. 이전 실행에서 아직 알리지 않은 공고는 남긴다."""
    path = path or PENDING
    notified = load_notified(notified_path_for(path, notified_path))
    existing = pending_bids(load_pending(path))
    incoming = pending_payload(bids, updated, kr_only)["bids"]
    merged = merge_pending_bids(existing, incoming, notified=notified)
    write_pending(merged, updated, kr_only, path=path)
    return merged


def mark_notified(bids, updated="", pending_path=None, notified_path=None):
    """전송에 성공한 공고만 알림 완료로 기록하고 대기열에서 뺀다."""
    pending_path = pending_path or PENDING
    notified_path = notified_path_for(pending_path, notified_path)
    state = load_notified(notified_path)
    ids = {str(x) for x in (state.get("ids") or []) if x}
    keys = {str(x) for x in (state.get("keys") or []) if x}
    for rec in bids or []:
        rid, key = bid_identity(rec)
        if rid:
            ids.add(rid)
        if key:
            keys.add(key)
    state = {"ids": sorted(ids), "keys": sorted(keys), "updated": updated or state.get("updated") or ""}
    save_notified(state, notified_path)
    remaining = merge_pending_bids(pending_bids(load_pending(pending_path)), notified=state)
    prev = load_pending(pending_path)
    write_pending(remaining, prev.get("updated") or updated, prev.get("kr_only"), path=pending_path)
    return remaining


def _git_json(ref, relpath, repo=None):
    repo = repo or BASE
    try:
        blob = subprocess.check_output(
            ["git", "-C", repo, "show", f"{ref}:{relpath}"],
            text=True, stderr=subprocess.DEVNULL,
        )
        data = json.loads(blob)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def sync_queue_with_ref(ref, pending_path=None, notified_path=None, repo=None, pending_rel="data/pending_notify.json", notified_rel="data/notified.json"):
    """원격 대기열·알림 완료 상태와 로컬을 합친다. 이미 보낸 공고는 다시 넣지 않는다."""
    pending_path = pending_path or PENDING
    notified_path = notified_path_for(pending_path, notified_path)
    local_pending = load_pending(pending_path)
    remote_pending = _git_json(ref, pending_rel, repo=repo)
    local_notified = load_notified(notified_path)
    remote_notified = load_notified_from_data(_git_json(ref, notified_rel, repo=repo))
    notified = {
        "ids": sorted({*(local_notified.get("ids") or []), *(remote_notified.get("ids") or [])}),
        "keys": sorted({*(local_notified.get("keys") or []), *(remote_notified.get("keys") or [])}),
        "updated": local_notified.get("updated") or remote_notified.get("updated") or "",
    }
    merged = merge_pending_bids(
        pending_bids(local_pending),
        pending_bids(remote_pending),
        notified=notified,
    )
    save_notified(notified, notified_path)
    write_pending(
        merged,
        local_pending.get("updated") or remote_pending.get("updated") or "",
        bool(local_pending.get("kr_only") or remote_pending.get("kr_only")),
        path=pending_path,
    )
    return merged


def load_notified_from_data(data):
    if not isinstance(data, dict):
        return empty_notified()
    ids = [str(x) for x in (data.get("ids") or []) if x]
    keys = [str(x) for x in (data.get("keys") or []) if x]
    return {"ids": ids, "keys": keys, "updated": data.get("updated") or ""}


def unnotified_bids(pending_path=None, notified_path=None):
    pending_path = pending_path or PENDING
    notified_path = notified_path_for(pending_path, notified_path)
    return merge_pending_bids(
        pending_bids(load_pending(pending_path)),
        notified=load_notified(notified_path),
    )


def pending_unnotified_count(pending_path=None, notified_path=None):
    return len(unnotified_bids(pending_path, notified_path))


def parse_tracking_ref(ref):
    text = str(ref or "").strip()
    if not text:
        return "origin", "main"
    if text in {"HEAD", "@"}:
        return "", "HEAD"
    if text.startswith("refs/heads/"):
        return "origin", text[len("refs/heads/"):]
    if "/" in text:
        remote, branch = text.split("/", 1)
        return remote or "origin", branch or "main"
    return "origin", text


def git_fetch_tracking_ref(ref, repo=None, runner=None):
    repo = repo or BASE
    remote, branch = parse_tracking_ref(ref)
    if not remote or branch == "HEAD":
        return branch or str(ref)
    run = runner or subprocess.check_call
    run(
        ["git", "-C", repo, "fetch", remote, branch],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return f"{remote}/{branch}"


def refresh_queue_from_ref(ref, pending_path=None, notified_path=None, repo=None, fetch=True, fetch_fn=None):
    """원격 브랜치를 받아 대기열·알림 완료 상태를 맞춘 뒤 아직 안 보낸 공고를 돌려준다."""
    pending_path = pending_path or PENDING
    notified_path = notified_path_for(pending_path, notified_path)
    if ref:
        tracking = git_fetch_tracking_ref(ref, repo=repo, runner=fetch_fn) if fetch else str(ref)
        sync_queue_with_ref(
            tracking,
            pending_path=pending_path,
            notified_path=notified_path,
            repo=repo,
        )
    return unnotified_bids(pending_path, notified_path)


def _arg_int(argv, name, default):
    raw = _arg_value(argv, name)
    if raw == "":
        return default
    try:
        return int(raw)
    except (TypeError, ValueError):
        return default


def run_fallback(
    argv=None,
    env=None,
    post=None,
    pending_path=None,
    notified_path=None,
    log=print,
    repo=None,
    sleep_fn=None,
    monotonic_fn=None,
    fetch_fn=None,
    fetch=True,
):
    """국내 수집을 기다렸다가, 아직 대기열에 남은 공고만 보낸다.

    대기열이 비어 있으면 바로 끝낸다. 기다리는 동안 원격에서 이미 알림이
    끝나면 전송 없이 빠진다. 제한 시간이 지난 뒤에도 남아 있으면 원격을
    한 번 더 맞춘 다음 전송한다. 전송이 실패하면 알림 완료로 표시하지 않는다.
    """
    env = os.environ if env is None else env
    argv = list(argv or [])
    pending_path = pending_path or PENDING
    notified_path = notified_path_for(pending_path, notified_path)
    sleep_fn = time.sleep if sleep_fn is None else sleep_fn
    monotonic_fn = time.monotonic if monotonic_fn is None else monotonic_fn
    wait_seconds = max(_arg_int(argv, "--wait-seconds", FALLBACK_WAIT_SECONDS), 0)
    poll_seconds = max(_arg_int(argv, "--poll-seconds", FALLBACK_POLL_SECONDS), 0)
    ref = _arg_value(argv, "--sync-ref") or _arg_value(argv, "--ref")

    def refresh():
        if ref:
            return refresh_queue_from_ref(
                ref,
                pending_path=pending_path,
                notified_path=notified_path,
                repo=repo,
                fetch=fetch,
                fetch_fn=fetch_fn,
            )
        return unnotified_bids(pending_path, notified_path)

    bids = refresh()
    if not bids:
        log("[대체알림] 대기 중인 신규 공고가 없어 기다리지 않습니다.")
        return 0

    if wait_seconds > 0:
        log(f"[대체알림] 미알림 {len(bids)}건, 국내 수집을 최대 {wait_seconds}초 기다립니다.")
        deadline = monotonic_fn() + wait_seconds
        while monotonic_fn() < deadline:
            remaining = deadline - monotonic_fn()
            if remaining <= 0:
                break
            sleep_for = remaining if poll_seconds <= 0 else min(poll_seconds, remaining)
            sleep_fn(sleep_for)
            bids = refresh()
            if not bids:
                log("[대체알림] 국내 수집이 이미 알림을 마쳐 대체 전송을 건너뜁니다.")
                return 0

    bids = refresh()
    if not bids:
        log("[대체알림] 국내 수집이 이미 알림을 마쳐 대체 전송을 건너뜁니다.")
        return 0
    log(f"[대체알림] 국내 수집이 끝나지 않아 미알림 {len(bids)}건을 보냅니다.")
    return main(
        argv=[],
        env=env,
        post=post,
        pending_path=pending_path,
        notified_path=notified_path,
        log=log,
    )


def should_mark_notified(env, chat_sent, kakao_sent):
    """Google Chat이 설정돼 있으면 그쪽 성공만 완료로 본다. 실패하면 대기열을 유지한다."""
    webhooks = parse_google_chat_webhooks(env)
    if webhooks:
        return chat_sent > 0
    key, tokens = kakao_credentials(env)
    if key and tokens:
        return kakao_sent > 0
    return False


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


def deadline_of(rec):
    return re.sub(r"\s+", " ", str(rec.get("deadline") or "")).strip()


def bid_url_of(rec):
    url = str(rec.get("url") or "").strip()
    if url.startswith("http://") or url.startswith("https://"):
        return url
    return ""


def google_chat_bid_block(rec):
    lines = [f"• [{agency_of(rec)}] {title_of(rec)}"]
    deadline = deadline_of(rec)
    if deadline:
        lines.append(f"  마감: {deadline}")
    url = bid_url_of(rec)
    if url:
        lines.append(f"  {url}")
    return "\n".join(lines)


def format_google_chat_message(bids, limit=GOOGLE_CHAT_TEXT_LIMIT):
    """0건이면 빈 문자열. 공고마다 출처·제목·마감·원문 링크를 적고 4096자를 넘기지 않는다."""
    bids = list(bids or [])
    n = len(bids)
    if n == 0:
        return ""
    header = f"[입찰공고 모니터] 신규 공고 {n}건"
    site_url = (SITE_URL or "").strip()
    footer = f"전체 공고 목록 보기: {site_url}" if site_url else ""
    blocks = [google_chat_bid_block(b) for b in bids]

    def build(shown, omitted):
        parts = [header, ""]
        if shown:
            parts.append("\n\n".join(shown))
        if omitted:
            if shown:
                parts.append("")
            parts.append(f"외 {omitted}건")
        if footer:
            parts.extend(["", footer])
        return "\n".join(parts)

    text = build(blocks, 0)
    if len(text) <= limit:
        return text

    shown = []
    for block in blocks:
        candidate_shown = shown + [block]
        omitted = n - len(candidate_shown)
        candidate = build(candidate_shown, omitted)
        if len(candidate) <= limit:
            shown = candidate_shown
        else:
            break

    omitted = n - len(shown)
    if shown:
        text = build(shown, omitted)
        if len(text) <= limit:
            return text

    omitted = max(n - 1, 0)
    prefix = header + "\n\n"
    suffix_parts = []
    if omitted:
        suffix_parts.extend(["", f"외 {omitted}건"])
    if footer:
        suffix_parts.extend(["", footer])
    suffix = "\n".join(suffix_parts)
    budget = limit - len(prefix) - len(suffix)
    clipped = clip(blocks[0], budget) if blocks and budget > 0 else ""
    text = prefix + clipped + suffix
    return text if len(text) <= limit else clip(text, limit)


def parse_google_chat_webhooks(env=None):
    env = os.environ if env is None else env
    raw = (env.get("GOOGLE_CHAT_WEBHOOK_URLS") or "").strip()
    if not raw:
        raw = (env.get("GOOGLE_CHAT_WEBHOOK_URL") or "").strip()
    if not raw:
        return []
    out, seen = [], set()
    for part in re.split(r"[,;\n]+", raw):
        url = part.strip()
        if url and url not in seen:
            seen.add(url)
            out.append(url)
    return out


def _webhook_secret_fragments(value):
    value = str(value or "").strip()
    if not value:
        return []
    out = [value]
    for match in re.finditer(r"(?:[?&])(?:key|token)=([^&\s]+)", value, flags=re.I):
        fragment = match.group(1)
        if fragment:
            out.append(fragment)
    return out


def google_chat_secrets(env=None, extra=None):
    env = os.environ if env is None else env
    secrets = []
    for name in ("GOOGLE_CHAT_WEBHOOK_URLS", "GOOGLE_CHAT_WEBHOOK_URL"):
        secrets.extend(_webhook_secret_fragments(env.get(name)))
    for url in parse_google_chat_webhooks(env):
        secrets.extend(_webhook_secret_fragments(url))
    for item in extra or []:
        secrets.extend(_webhook_secret_fragments(item))
    return secrets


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
    secrets.extend(google_chat_secrets(env, extra=extra))
    secrets.extend(extra or [])
    unique = []
    seen = set()
    for secret in secrets:
        text = str(secret or "")
        if text and text not in seen:
            seen.add(text)
            unique.append(text)
    unique.sort(key=len, reverse=True)
    for secret in unique:
        if len(secret) >= 4:
            msg = msg.replace(secret, "***")
    msg = re.sub(r"(Bearer\s+)\S+", r"\1***", msg, flags=re.I)
    msg = re.sub(r"((?:refresh_token|access_token|client_id)=)[^&\s\"']+", r"\1***", msg, flags=re.I)
    msg = re.sub(r"https://chat\.googleapis\.com/\S+", "***", msg, flags=re.I)
    msg = re.sub(r"(?:[?&])?(?:key|token)=[^&\s\"']+", "***", msg, flags=re.I)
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


def send_google_chat(webhook_url, text, post=None):
    post = post or requests.post
    response = post(
        webhook_url,
        json={"text": text},
        headers={"Content-Type": "application/json; charset=UTF-8"},
        timeout=TIMEOUT,
    )
    if response.status_code < 200 or response.status_code >= 300:
        body = _json_body(response)
        err = ""
        error = body.get("error")
        if isinstance(error, dict):
            err = error.get("message") or ""
        elif error:
            err = str(error)
        err = err or body.get("message") or f"HTTP {response.status_code}"
        raise RuntimeError(redact(f"메시지 전송 실패: {err}", extra=[webhook_url]))
    return _json_body(response)


def notify_google_chat(text, webhooks, post=None, log=print, env=None):
    """웹훅마다 같은 본문을 보낸다. 한 곳이 실패해도 나머지는 계속한다."""
    sent = 0
    for i, url in enumerate(webhooks, 1):
        try:
            send_google_chat(url, text, post=post)
            sent += 1
            log(f"[구글챗] 웹훅 {i}: 전송 완료")
        except Exception as e:
            log(f"[구글챗] 웹훅 {i}: 알림 실패 ({redact(e, env=env, extra=[url])})")
    return sent


def notify_kakao(bids, env, post=None, log=print):
    text = format_message(bids)
    if not text:
        log("[카카오] 신규 공고 없음, 알림을 보내지 않습니다.")
        return 0
    key, tokens = kakao_credentials(env)
    if not key or not tokens:
        log("[카카오] KAKAO_REST_API_KEY 또는 리프레시 토큰이 없어 알림을 건너뜁니다.")
        return 0
    log(f"[카카오] 신규 공고 {len(bids)}건, 수신자 {len(tokens)}명에게 알림을 보냅니다.")
    return notify_recipients(text, key, tokens, post=post, log=log)


def notify_google_chat_if_configured(bids, env, post=None, log=print):
    webhooks = parse_google_chat_webhooks(env)
    if not webhooks:
        return 0
    text = format_google_chat_message(bids)
    if not text:
        return 0
    log(f"[구글챗] 신규 공고 {len(bids)}건, 웹훅 {len(webhooks)}곳으로 알림을 보냅니다.")
    return notify_google_chat(text, webhooks, post=post, log=log, env=env)


def _arg_value(argv, name):
    argv = list(argv or [])
    if name in argv:
        idx = argv.index(name)
        if idx + 1 < len(argv):
            return argv[idx + 1]
    prefix = name + "="
    for item in argv:
        if str(item).startswith(prefix):
            return str(item)[len(prefix):]
    return ""


def main(argv=None, env=None, post=None, pending_path=None, notified_path=None, log=print):
    env = os.environ if env is None else env
    argv = list(argv or [])
    pending_path = pending_path or PENDING
    notified_path = notified_path_for(pending_path, notified_path)
    sync_ref = _arg_value(argv, "--sync-ref")
    reconcile_ref = _arg_value(argv, "--reconcile-ref")
    if "--fallback" in argv:
        return run_fallback(
            argv=argv,
            env=env,
            post=post,
            pending_path=pending_path,
            notified_path=notified_path,
            log=log,
        )
    if "--pending-count" in argv:
        if sync_ref:
            refresh_queue_from_ref(
                sync_ref,
                pending_path=pending_path,
                notified_path=notified_path,
                fetch=True,
            )
        print(pending_unnotified_count(pending_path, notified_path))
        return 0
    if sync_ref:
        sync_queue_with_ref(sync_ref, pending_path=pending_path, notified_path=notified_path)
    if reconcile_ref:
        sync_queue_with_ref(reconcile_ref, pending_path=pending_path, notified_path=notified_path)
        log("[알림] 원격 대기열과 알림 완료 상태를 다시 맞췄습니다.")
        return 0
    pending = load_pending(pending_path)
    notified = load_notified(notified_path)
    bids = merge_pending_bids(pending_bids(pending), notified=notified)
    if not pending:
        log("[카카오] 이번 수집의 신규 목록이 없어 알림을 건너뜁니다.")
        return 0
    if not bids:
        log("[카카오] 신규 공고 없음, 알림을 보내지 않습니다.")
        return 0
    kakao_sent = notify_kakao(bids, env, post=post, log=log)
    chat_sent = notify_google_chat_if_configured(bids, env, post=post, log=log)
    if should_mark_notified(env, chat_sent, kakao_sent):
        mark_notified(bids, updated=pending.get("updated") or "", pending_path=pending_path, notified_path=notified_path)
        log(f"[알림] 신규 공고 {len(bids)}건을 알림 완료로 기록했습니다.")
    else:
        log("[알림] 전송이 끝나지 않아 신규 공고를 대기열에 남겨 둡니다.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
