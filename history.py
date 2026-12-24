"""공고 이력. 출처가 더 이상 목록에 없어도 지우지 않고, 취소·정정·삭제를 누적한다."""
import re

CHANGE_FIELDS = (
    ("deadline", "마감"),
    ("amount", "금액"),
    ("limits", "참가자격"),
    ("contract", "계약방법"),
)

def split_no(notice_no):
    no = (notice_no or "").strip()
    m = re.match(r"^(.*?)[-_](\d{1,3})$", no)
    if m and m.group(1):
        return m.group(1), m.group(2)
    return no, ""

def ord_num(value):
    try:
        return int(str(value or "0").strip() or 0)
    except ValueError:
        return 0

def norm_title(title):
    return re.sub(r"[^0-9A-Za-z가-힣]", "", title or "").lower()

def compact(value):
    return re.sub(r"\s+", "", value or "")

def limits_text(value):
    if isinstance(value, list):
        return ", ".join(x for x in value if x)
    return str(value or "")

def date_only(value):
    return (value or "")[:10]

def still_open(deadline, now):
    """마감 전이면 True. now 가 'YYYY-MM-DD HH:MM' 이고 마감에 시각이 있으면 시각까지 비교한다.
    날짜만 있는 마감은 그날 끝까지, now 가 날짜뿐이면 날짜만 비교한다."""
    d = (deadline or "").strip()
    if not d:
        return True
    if len(d) > 10 and len(now or "") > 10:
        return d[:16] >= now[:16]
    return d[:10] >= (now or "")[:10]

def item_key(rec):
    base = rec.get("base_no") or split_no(rec.get("notice_no") or "")[0]
    source = rec.get("source") or ""
    if base:
        return f"{source}|{base}"
    return f"{source}|id:{rec.get('id') or ''}"

def empty_history():
    return {"items": {}}

def notice_track(rec):
    track = rec.get("track") or ""
    if track:
        return track
    kind = str(rec.get("구분") or "")
    if rec.get("prespec") or kind.startswith("사전규격"):
        return "api:사전규격"
    if rec.get("source") == "IITP":
        return "site:IITP"
    if rec.get("source") == "ADD":
        return "site:ADD"
    if rec.get("source") == "ICMTC":
        return "site:ICMTC"
    if rec.get("source") == "IRIS":
        return "site:IRIS"
    return ""

def hold_tracks(history, notices, tracks):
    """접속에 실패한 출처의 지난 공고를 이력에 남긴다. 이미 있는 항목은 바꾸지 않는다."""
    items = history.setdefault("items", {})
    for rec in notices or []:
        track = notice_track(rec)
        if track not in tracks:
            continue
        key = item_key(rec)
        if key in items:
            continue
        life = rec.get("life") or "active"
        if life not in ("active", "corrected", "cancelled", "removed"):
            life = "active"
        items[key] = {
            "key": key, "track": track, "status": life, "miss": 0,
            "last_seen": (rec.get("last_seen") or "")[:10],
            "first_seen": (rec.get("first_seen") or "")[:10],
            "removed_on": rec.get("removed_on") or "",
            "changes": list(rec.get("changes") or []),
            "ord": ord_num(rec.get("ord")),
            "latest": dict(_copy_latest(rec), track=track),
        }
    return history

def _copy_latest(rec):
    keep = ("id", "source", "via", "구분", "title", "url", "agency", "amount", "deadline",
            "posted", "notice_no", "contract", "limits", "demand", "prespec", "base_no",
            "ord", "spec_ref", "ref_no", "bid_refs", "rebid", "track")
    out = {k: rec.get(k) for k in keep}
    out["limits"] = list(rec.get("limits") or [])
    out["bid_refs"] = list(rec.get("bid_refs") or [])
    out["prespec"] = bool(rec.get("prespec"))
    return out

def _field_changes(old, new, today):
    changes = []
    for key, label in CHANGE_FIELDS:
        before = limits_text(old.get(key)) if key == "limits" else (old.get(key) or "")
        after = limits_text(new.get(key)) if key == "limits" else (new.get(key) or "")
        if before != after and (before or after):
            changes.append({"field": label, "from": before or "-", "to": after or "-", "detected": today})
    if ord_num(new.get("ord")) > ord_num(old.get("ord")):
        changes.append({"field": "차수", "from": str(old.get("ord") or "-"), "to": str(new.get("ord") or "-"), "detected": today})
    return changes

def apply_history(history, records, ok_tracks, today, now=None):
    """이번 수집을 이력에 반영한다. ok_tracks 에 없는 출처는 삭제 판정을 하지 않는다."""
    items = history.setdefault("items", {})
    stamp = now or today
    seen = {track: set() for track in ok_tracks}
    for rec in records:
        track = rec.get("track") or ""
        key = item_key(rec)
        if track in seen:
            seen[track].add(key)
        latest = _copy_latest(rec)
        prev = items.get(key)
        if prev is None:
            if not rec.get("cancel") and not still_open(rec.get("deadline"), stamp):
                continue
            items[key] = {
                "key": key, "track": track, "status": "cancelled" if rec.get("cancel") else "active",
                "miss": 0, "last_seen": today, "first_seen": (rec.get("first_seen") or "")[:10],
                "removed_on": "", "changes": [],
                "ord": ord_num(rec.get("ord")), "latest": latest,
            }
            continue
        changes = _field_changes(prev.get("latest") or {}, latest, today)
        prev["changes"] = list(prev.get("changes") or []) + changes
        prev["latest"] = latest
        prev["track"] = track or prev.get("track") or ""
        prev["ord"] = ord_num(rec.get("ord"))
        prev["miss"] = 0
        prev["last_seen"] = today
        if not prev.get("first_seen") and rec.get("first_seen"):
            prev["first_seen"] = (rec.get("first_seen") or "")[:10]
        prev["removed_on"] = ""
        if rec.get("cancel"):
            prev["status"] = "cancelled"
        elif changes or rec.get("amend"):
            prev["status"] = "corrected"
        else:
            prev["status"] = "active"
    for key, item in items.items():
        track = item.get("track") or ""
        if track not in ok_tracks:
            continue
        if key in seen.get(track, ()):
            continue
        if item.get("status") == "cancelled":
            continue
        latest = item.get("latest") or {}
        if not still_open(latest.get("deadline"), stamp):
            continue
        item["miss"] = int(item.get("miss") or 0) + 1
        if item["miss"] >= 2:
            item["status"] = "removed"
            if not item.get("removed_on"):
                item["removed_on"] = today
    _link(items)
    return history

def _link(items):
    by_base = {}
    for key, item in items.items():
        latest = item.get("latest") or {}
        base = latest.get("base_no") or split_no(latest.get("notice_no") or "")[0]
        if base:
            by_base.setdefault(base, []).append(key)
        item["spec_key"] = ""
        item["bid_key"] = ""
        item["rebid_key"] = ""
    for key, item in items.items():
        latest = item.get("latest") or {}
        spec_ref = latest.get("spec_ref") or ""
        if spec_ref and not latest.get("prespec"):
            for other in by_base.get(spec_ref, []):
                if other != key and (items[other].get("latest") or {}).get("prespec"):
                    item["spec_key"] = other
                    items[other]["bid_key"] = key
                    break
        if latest.get("prespec"):
            for ref in latest.get("bid_refs") or []:
                base = split_no(ref)[0]
                for other in by_base.get(base, []):
                    if other != key and not (items[other].get("latest") or {}).get("prespec"):
                        item["bid_key"] = other
                        items[other]["spec_key"] = key
                        break
    pres = [k for k, it in items.items() if (it.get("latest") or {}).get("prespec")]
    bids = [k for k, it in items.items() if not (it.get("latest") or {}).get("prespec")]
    for pk in pres:
        if items[pk].get("bid_key"):
            continue
        pl = items[pk].get("latest") or {}
        pt, pd = norm_title(pl.get("title")), compact(pl.get("demand"))
        if not pt or not pd:
            continue
        for bk in bids:
            if items[bk].get("spec_key"):
                continue
            bl = items[bk].get("latest") or {}
            if norm_title(bl.get("title")) == pt and compact(bl.get("demand")) == pd:
                items[pk]["bid_key"] = bk
                items[bk]["spec_key"] = pk
                break
    for key, item in items.items():
        latest = item.get("latest") or {}
        if "재공고" not in (latest.get("구분") or "") and not latest.get("rebid"):
            continue
        ref = latest.get("ref_no") or ""
        for other, oitem in items.items():
            if other == key:
                continue
            base = (oitem.get("latest") or {}).get("base_no") or ""
            if base and base in ref:
                item["rebid_key"] = other
                break
        if item.get("rebid_key"):
            continue
        stripped = norm_title((latest.get("title") or "").replace("재공고", ""))
        for other, oitem in items.items():
            if other == key or not stripped:
                continue
            if norm_title((oitem.get("latest") or {}).get("title")) == stripped:
                item["rebid_key"] = other
                break

def _url_of(items, key):
    if not key or key not in items:
        return "", ""
    latest = items[key].get("latest") or {}
    return latest.get("url") or "", latest.get("title") or ""

def prune_expired(history, now):
    """마감이 지난 공고를 이력에서 지운다(마감 시각까지 비교). 마감이 없는 공고는 남긴다."""
    items = history.get("items") or {}
    for key in [k for k, it in items.items() if not still_open((it.get("latest") or {}).get("deadline"), now)]:
        del items[key]
    return history

def display_notices(history, now=None):
    items = history.get("items") or {}
    out = []
    for item in items.values():
        latest = dict(item.get("latest") or {})
        if now and not still_open(latest.get("deadline"), now):
            continue
        status = item.get("status") or "active"
        latest["life"] = status
        latest["changes"] = list(item.get("changes") or [])
        latest["removed_on"] = item.get("removed_on") or ""
        latest["last_seen"] = item.get("last_seen") or ""
        latest["first_seen"] = (item.get("first_seen") or "")[:10]
        spec_url, spec_title = _url_of(items, item.get("spec_key"))
        bid_url, bid_title = _url_of(items, item.get("bid_key"))
        re_url, re_title = _url_of(items, item.get("rebid_key"))
        latest["spec_url"] = spec_url
        latest["spec_title"] = spec_title
        latest["bid_url"] = bid_url
        latest["bid_title"] = bid_title
        latest["rebid_url"] = re_url
        latest["rebid_title"] = re_title
        out.append(latest)
    return out
