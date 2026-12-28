(function () {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const state = { data: null, sort: "deadline", set: "live", onlyNew: false, soon: false, source: "", category: "" };
  const CATEGORIES = ["용역", "물품", "사업공고"];
  const GROUPS = [
    ["this", "이번 주 마감"],
    ["next", "다음 주 마감"],
    ["later", "그 이후"]
  ];

  function safeUrl(raw) {
    if (!raw) return "";
    try {
      const url = new URL(raw, window.location.href);
      if (url.protocol === "http:" || url.protocol === "https:") return url.href;
    } catch (e) { /* 잘못된 주소는 링크로 만들지 않습니다. */ }
    return "";
  }

  function text(tag, value, className) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    node.textContent = value == null || value === "" ? "" : String(value);
    return node;
  }

  function deadlineKey(value) {
    if (!value) return "9999-99-99 99:99";
    return value.length === 10 ? value + " 23:59" : value;
  }

  function statusClass(status) {
    if (status === "ok") return "ok";
    if (status === "API 키 대기" || status === "국내 대기") return "wait";
    return "err";
  }

  function parseUpdated(value) {
    const m = /^(\d{4})-(\d{2})-(\d{2}) (\d{2}):(\d{2})$/.exec(value || "");
    if (!m) return null;
    return Date.UTC(+m[1], +m[2] - 1, +m[3], +m[4] - 9, +m[5]);
  }

  function isPrespec(notice) {
    return notice.prespec === true || String(notice["구분"] || "").indexOf("사전규격") === 0;
  }

  function kstToday() {
    return new Intl.DateTimeFormat("en-CA", {
      timeZone: "Asia/Seoul", year: "numeric", month: "2-digit", day: "2-digit"
    }).format(new Date());
  }

  function utcDay(ymd) {
    const [y, m, d] = ymd.split("-").map(Number);
    return Date.UTC(y, m - 1, d);
  }

  function ddayOf(deadline) {
    if (!deadline) return null;
    const due = String(deadline).slice(0, 10);
    if (!/^\d{4}-\d{2}-\d{2}$/.test(due)) return null;
    return Math.round((utcDay(due) - utcDay(kstToday())) / 86400000);
  }

  function ddayText(n) {
    if (n == null) return "-";
    if (n === 0) return "D-day";
    return n > 0 ? "D-" + n : "D+" + (-n);
  }

  function ddayTone(n) {
    if (n != null && n <= 3) return "hot";
    if (n != null && n <= 7) return "mid";
    return "late";
  }

  function within3(n) {
    return n != null && n >= 0 && n <= 3;
  }

  function dash(value) {
    const s = value == null ? "" : String(value).trim();
    return s ? s : "-";
  }

  function splitKind(raw) {
    const s = String(raw || "").trim().replace(/\s+/g, " ");
    if (!s) return { kind: "공고", cat: "" };
    const space = s.indexOf(" ");
    let kind = space === -1 ? s : s.slice(0, space);
    const cat = space === -1 ? "" : s.slice(space + 1);
    if (/^(정정|긴급|취소)공고$/.test(kind)) kind = kind.slice(0, -2);
    return { kind: kind, cat: cat };
  }

  function noticeCat(notice) {
    return splitKind(notice["구분"]).cat;
  }

  function kindBadge(raw) {
    return text("span", splitKind(raw).kind, kindClass(raw));
  }

  function kindClass(raw) {
    const s = String(raw || "");
    if (s.indexOf("사전규격") === 0) return "kind pre";
    if (s.indexOf("긴급") === 0) return "kind urgent";
    if (s.indexOf("재공고") === 0) return "kind re";
    return "kind";
  }

  function weekBucket(deadline) {
    const today = utcDay(kstToday());
    const dow = new Date(today).getUTCDay();
    const monday = today + (dow === 0 ? -6 : 1 - dow) * 86400000;
    const next = monday + 7 * 86400000;
    const after = monday + 14 * 86400000;
    if (!deadline || !/^\d{4}-\d{2}-\d{2}/.test(deadline)) return "later";
    const due = utcDay(String(deadline).slice(0, 10));
    if (due < next) return "this";
    if (due < after) return "next";
    return "later";
  }

  function splitDeadline(value) {
    if (!value) return { date: "미확인", time: "" };
    const parts = String(value).trim().split(/\s+/);
    return { date: parts[0], time: parts[1] || "" };
  }

  function fillWhenCell(cell, value, emptyText) {
    const when = splitDeadline(value);
    const date = value ? when.date : emptyText;
    cell.append(document.createTextNode(date));
    if (value && when.time) cell.append(text("span", when.time, "time"));
  }

  function haystack(notice) {
    const limits = Array.isArray(notice.limits) ? notice.limits.join(" ") : "";
    return [notice["구분"], notice.title, notice.agency, notice.demand, notice.source, notice.amount, notice.deadline, notice.posted, notice.notice_no, notice.contract, limits]
      .join(" ").toLowerCase();
  }

  function renderStats(data) {
    const notices = data.notices || [];
    const bids = notices.filter((notice) => !isPrespec(notice) && !isClosed(notice));
    const open = notices.filter((notice) => !isClosed(notice) && !isDropped(notice));
    const waiting = (data.sources || []).filter((source) => source.status === "API 키 대기").length;
    const items = [
      ["게시 중", open.length, "live"],
      ["정정", bids.filter((notice) => lifeOf(notice) === "corrected").length, "corrected"],
      ["취소·삭제", bids.filter((notice) => isDropped(notice)).length, "drop"],
      ["사전규격", notices.filter((notice) => isPrespec(notice) && !isClosed(notice)).length, "prespec"],
      ["신규", open.filter((notice) => notice.is_new).length, "new"],
      ["3일 내 마감", open.filter((notice) => within3(ddayOf(notice.deadline))).length, "soon"]
    ];
    const root = $("stats");
    root.replaceChildren();
    items.forEach(([label, num, key]) => {
      const on = key === "new" ? state.onlyNew : key === "soon" ? state.soon : state.set === key;
      const chip = document.createElement("button");
      chip.type = "button";
      chip.className = "chip" + (on ? " on" : "") + (num === 0 && !on ? " zero" : "");
      chip.setAttribute("aria-pressed", on ? "true" : "false");
      chip.append(text("span", label), text("b", String(num)));
      chip.addEventListener("click", () => applyChip(key));
      root.append(chip);
    });
    const counted = (data.notices || []).filter((notice) => matchesNotice(notice, true));
    const cats = $("cats");
    cats.replaceChildren();
    CATEGORIES.forEach((cat) => {
      const num = counted.filter((notice) => noticeCat(notice) === cat).length;
      const on = state.category === cat;
      const chip = document.createElement("button");
      chip.type = "button";
      chip.className = "chip" + (on ? " on" : "") + (num === 0 && !on ? " zero" : "");
      chip.setAttribute("aria-pressed", on ? "true" : "false");
      chip.append(text("span", cat), text("b", String(num)));
      chip.addEventListener("click", () => applyCategory(cat));
      cats.append(chip);
    });
    if (state.source) {
      const chip = document.createElement("button");
      chip.type = "button";
      chip.className = "chip on source-chip";
      chip.setAttribute("aria-label", state.source + " 필터 해제");
      chip.append(text("span", state.source + " ✕"));
      chip.addEventListener("click", () => {
        state.source = "";
        render();
      });
      root.append(chip);
    }
    if (waiting > 0) {
      const chip = document.createElement("span");
      chip.className = "chip wait";
      chip.append(text("span", "API 키 대기"), text("b", String(waiting)));
      root.append(chip);
    }
  }

  function applyChip(key) {
    if (key === "live") {
      state.set = "live";
      state.onlyNew = false;
      state.soon = false;
      state.source = "";
      state.category = "";
    } else if (key === "new") {
      state.onlyNew = !state.onlyNew;
    } else if (key === "soon") {
      state.soon = !state.soon;
    } else {
      state.set = key;
    }
    render();
  }

  function applyCategory(cat) {
    state.category = state.category === cat ? "" : cat;
    render();
  }

  function renderBanner(data) {
    const banner = $("banner");
    const notes = [];
    if (data.first_run) {
      notes.push("이번 목록은 기준을 만드는 첫 수집입니다. Google Chat 알림은 다음 수집부터 보냅니다. 신규 표시는 게시일이 오늘(한국시간)인 공고에 붙습니다.");
    }
    const updated = parseUpdated(data.updated);
    if (updated && Date.now() - updated > 3 * 24 * 60 * 60 * 1000) {
      notes.push("마지막 수집이 3일을 넘었습니다. Actions에서 ‘입찰공고 수집 및 배포’ 실행 기록을 확인해 주세요.");
    }
    banner.replaceChildren();
    if (!notes.length) {
      banner.hidden = true;
      return;
    }
    notes.forEach((note) => banner.append(text("p", note)));
    banner.hidden = false;
  }

  function matchesNotice(notice, ignoreCategory) {
    const q = $("q").value.trim().toLowerCase();
    const terms = q ? q.split(/\s+/).filter(Boolean) : [];
    if (isClosed(notice)) return false; // 마감일이 지난 공고는 숨긴다
    if (state.set === "prespec") {
      if (!isPrespec(notice)) return false;
    } else if (state.set === "corrected") {
      if (isPrespec(notice) || lifeOf(notice) !== "corrected") return false;
    } else if (state.set === "drop") {
      if (isPrespec(notice) || !isDropped(notice)) return false;
    } else if (isDropped(notice)) {
      return false;
    }
    if (state.soon && !within3(ddayOf(notice.deadline))) return false;
    if (state.onlyNew && !notice.is_new) return false;
    if (state.source && notice.source !== state.source) return false;
    if (!ignoreCategory && state.category && noticeCat(notice) !== state.category) return false;
    if (terms.length && !terms.every((term) => haystack(notice).includes(term))) return false;
    return true;
  }

  function selectedNotices(data) {
    return (data.notices || [])
      .filter((notice) => matchesNotice(notice, false))
      .sort(compareNotices);
  }

  function lifeOf(notice) {
    return notice.life || "active";
  }

  function isDropped(notice) {
    const life = lifeOf(notice);
    return life === "cancelled" || life === "removed";
  }

  function kstNow() {
    const p = Object.fromEntries(new Intl.DateTimeFormat("en-CA", {
      timeZone: "Asia/Seoul", year: "numeric", month: "2-digit", day: "2-digit",
      hour: "2-digit", minute: "2-digit", hourCycle: "h23"
    }).formatToParts(new Date()).map((x) => [x.type, x.value]));
    return p.year + "-" + p.month + "-" + p.day + " " + p.hour + ":" + p.minute;
  }

  // 마감 시각이 있으면 시각까지 비교하고, 날짜만 있으면 그날이 끝날 때까지 남긴다.
  function isClosed(notice) {
    const due = String(notice.deadline || "");
    if (due.length > 10 && /^\d{4}-\d{2}-\d{2} \d{2}:\d{2}/.test(due)) return due.slice(0, 16) < kstNow();
    const days = ddayOf(notice.deadline);
    return days != null && days < 0;
  }

  function bottomRank(notice) {
    if (lifeOf(notice) === "removed") return 3;
    if (lifeOf(notice) === "cancelled") return 2;
    if (isClosed(notice)) return 1;
    return 0;
  }

  function postedRank(notice) {
    const posted = String(notice.posted || "");
    return /^\d{4}-\d{2}-\d{2}/.test(posted) ? posted : "";
  }

  function compareNotices(a, b) {
    const title = (a.title || "").localeCompare(b.title || "", "ko");
    if (state.sort === "posted") {
      const posted = postedRank(b).localeCompare(postedRank(a));
      if (posted) return posted;
      return deadlineKey(a.deadline).localeCompare(deadlineKey(b.deadline)) || title;
    }
    const closed = bottomRank(a) - bottomRank(b);
    if (closed) return closed;
    return deadlineKey(a.deadline).localeCompare(deadlineKey(b.deadline)) || title;
  }

  function setSort(mode) {
    state.sort = mode;
    document.querySelectorAll(".sort-segment button").forEach((button) => {
      const on = button.dataset.sort === mode;
      button.classList.toggle("on", on);
      button.setAttribute("aria-pressed", on ? "true" : "false");
    });
    render();
  }

  function shortWhen(value) {
    const raw = String(value || "");
    const m = /^(\d{4})-(\d{2})-(\d{2})(.*)$/.exec(raw);
    if (!m) return raw || "-";
    return Number(m[2]) + "-" + Number(m[3]) + (m[4] || "");
  }

  function extraBlock(notice) {
    const box = document.createElement("div");
    box.className = "row-extra";
    (notice.changes || []).forEach((change) => {
      const from = change.field === "마감" ? shortWhen(change.from) : (change.from || "-");
      const to = change.field === "마감" ? shortWhen(change.to) : (change.to || "-");
      box.append(text("div", change.field + " " + from + " → " + to + " (" + (change.detected || "") + ")"));
    });
    if (lifeOf(notice) === "removed") {
      box.append(text("div", "원본 목록에서 확인되지 않음 · 마지막 수집 " + shortWhen(notice.last_seen || notice.removed_on)));
    }
    [["사전규격", notice.spec_url, notice.spec_title], ["본공고", notice.bid_url, notice.bid_title], ["이전 공고", notice.rebid_url, notice.rebid_title]]
      .forEach(([label, url, title]) => {
        const href = safeUrl(url);
        if (!href) return;
        const line = document.createElement("div");
        const link = document.createElement("a");
        link.href = href;
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        link.textContent = title || label;
        line.append(document.createTextNode(label + " "), link);
        box.append(line);
      });
    return box.childNodes.length ? box : null;
  }

  const WEEK = ["일", "월", "화", "수", "목", "금", "토"];

  function kstParts(now) {
    const kst = new Date((now || new Date()).getTime() + 9 * 60 * 60 * 1000);
    return {
      m: kst.getUTCMonth() + 1,
      d: kst.getUTCDate(),
      dow: kst.getUTCDay(),
      hh: kst.getUTCHours(),
      mm: kst.getUTCMinutes()
    };
  }

  function compactName(value) {
    return String(value || "").replace(/\s+/g, "");
  }

  function agencyLine(notice) {
    const source = notice.source || "";
    const agency = String(notice.agency || "").trim();
    const demand = String(notice.demand || "").trim();
    const same = compactName(agency) && compactName(agency) === compactName(demand);
    const head = (!agency || same) ? (source || "—") : [agency, source].filter(Boolean).join(" · ");
    const no = String(notice.notice_no || "").trim();
    return no ? head + " · " + no : head;
  }

  function paintClock() {
    const p = kstParts();
    const week = WEEK[p.dow];
    $("now").textContent = p.m + "월 " + p.d + "일(" + week + ") " + String(p.hh).padStart(2, "0") + ":" + String(p.mm).padStart(2, "0");
  }

  function collectedLine(updated, tz) {
    const m = /^(\d{4})-(\d{2})-(\d{2})(?:\s+(\d{2}:\d{2}))?/.exec(updated || "");
    if (!m) return "마지막 수집: 없음";
    return "마지막 수집: " + Number(m[2]) + "-" + Number(m[3]) + (m[4] ? " " + m[4] : "") + " " + (tz || "KST");
  }

  function qualNode(notice) {
    const limits = (Array.isArray(notice.limits) ? notice.limits : [])
      .map((tag) => String(tag || "").trim())
      .filter((tag) => tag && tag !== "-");
    if (!limits.length) return text("span", "-", "muted");
    const box = document.createElement("div");
    box.className = "tags";
    limits.forEach((tag) => box.append(text("span", tag, "tag")));
    return box;
  }

  function renderNotices(data) {
    const notices = selectedNotices(data);
    const body = $("notice-body");
    const table = $("notices");
    const empty = $("empty");
    body.replaceChildren();
    const narrowing = state.set !== "live" || state.onlyNew || state.soon || $("q").value.trim() || state.source || state.category;
    $("shown").textContent = narrowing ? notices.length + "건 표시 중" : "";
    if (!notices.length) {
      table.hidden = true;
      empty.hidden = false;
      empty.textContent = (data.notices || []).length
        ? "조건에 맞는 공고가 없습니다."
        : "지금 표시할 공고가 없습니다. 아래 수집 상태에서 출처별 결과를 확인해 주세요.";
      return;
    }
    table.hidden = false;
    empty.hidden = true;
    if (state.sort === "posted") {
      notices.forEach((notice) => body.append(rowPair(notice)));
      return;
    }
    const open = notices.filter((notice) => bottomRank(notice) === 0);
    const closed = notices.filter((notice) => bottomRank(notice) === 1);
    const dropped = notices.filter((notice) => bottomRank(notice) >= 2);
    const buckets = { this: [], next: [], later: [] };
    open.forEach((notice) => buckets[weekBucket(notice.deadline)].push(notice));
    GROUPS.forEach(([key, label]) => appendGroup(label, buckets[key]));
    appendGroup("마감됨", closed);
    appendGroup("취소·삭제", dropped);
  }

  function appendGroup(label, rows) {
    if (!rows.length) return;
    const head = document.createElement("tr");
    head.className = "group";
    const th = document.createElement("th");
    th.colSpan = 10;
    th.scope = "colgroup";
    th.append(document.createTextNode(label), text("span", String(rows.length), "gcount"));
    head.append(th);
    $("notice-body").append(head);
    rows.forEach((notice) => $("notice-body").append(rowPair(notice)));
  }

  function rowPair(notice) {
    const frag = document.createDocumentFragment();
    const tr = document.createElement("tr");
    tr.className = "item" + (lifeOf(notice) === "cancelled" ? " cancelled" : "") + (lifeOf(notice) === "removed" ? " removed" : "");
    const days = ddayOf(notice.deadline);
    const when = splitDeadline(notice.deadline);

    const ddayCell = document.createElement("td");
    ddayCell.className = "dday";
    ddayCell.append(text("span", ddayText(days), "dday-badge " + ddayTone(days)));

    const kindCell = document.createElement("td");
    kindCell.className = "notice";
    kindCell.append(kindBadge(notice["구분"]));

    const catCell = document.createElement("td");
    catCell.className = "cat";
    catCell.textContent = splitKind(notice["구분"]).cat || "-";

    const titleCell = document.createElement("td");
    titleCell.className = "title";
    const block = document.createElement("div");
    block.className = "title-block";
    const href = safeUrl(notice.url);
    const title = notice.title || "(제목 없음)";
    if (href) {
      const link = document.createElement("a");
      link.className = "name";
      link.href = href;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.textContent = title;
      block.append(link);
    } else {
      block.append(text("span", title, "name"));
    }
    const marks = document.createElement("div");
    marks.className = "marks";
    if (notice.is_new) marks.append(text("span", "신규", "badge-new"));
    if (lifeOf(notice) === "corrected") marks.append(text("span", "정정", "life-badge fix"));
    if (lifeOf(notice) === "cancelled") marks.append(text("span", "취소", "life-badge cancel"));
    if (lifeOf(notice) === "removed") marks.append(text("span", "원본 삭제됨", "life-badge gone"));
    if (isPrespec(notice) && safeUrl(notice.bid_url)) marks.append(text("span", "본공고 게시됨", "life-badge link"));
    if (!isPrespec(notice) && safeUrl(notice.spec_url)) marks.append(text("span", "사전규격 있음", "life-badge link"));
    if (marks.childNodes.length) block.append(marks);
    block.append(text("div", agencyLine(notice), "agency"));
    const extra = extraBlock(notice);
    if (extra) block.append(extra);
    const card = document.createElement("div");
    card.className = "card-grid";
    function pair(label, node) {
      card.append(text("span", label, "lab"), node);
    }
    pair("수요기관", text("span", dash(notice.demand)));
    pair("금액", text("span", notice.amount || "미기재", "strong"));
    const postedLine = document.createElement("div");
    postedLine.className = "full date-line";
    postedLine.append(text("span", "게시일", "lab"), text("span", dash(notice.posted), "dt"));
    card.append(postedLine);
    const dueLine = document.createElement("div");
    dueLine.className = "full date-line";
    dueLine.append(text("span", "마감", "lab"), text("span", when.time ? when.date + " " + when.time : when.date, "dt"));
    card.append(dueLine);
    const methodRow = document.createElement("div");
    methodRow.className = "full";
    methodRow.append(text("span", "계약방법", "lab"), text("span", dash(notice.contract)));
    card.append(methodRow);
    const full = document.createElement("div");
    full.className = "full";
    full.append(text("span", "참가자격", "lab"), qualNode(notice));
    card.append(full);
    block.append(card);
    titleCell.append(block);

    const demand = document.createElement("td");
    demand.className = "demand desk";
    demand.textContent = dash(notice.demand);

    const amt = document.createElement("td");
    amt.className = "amt desk";
    amt.textContent = notice.amount || "미기재";

    const posted = document.createElement("td");
    posted.className = "posted desk";
    fillWhenCell(posted, notice.posted, "-");

    const due = document.createElement("td");
    due.className = "due desk";
    fillWhenCell(due, notice.deadline, "미확인");

    const method = document.createElement("td");
    method.className = "method desk";
    method.textContent = dash(notice.contract);

    const qual = document.createElement("td");
    qual.className = "qual desk";
    qual.append(qualNode(notice));

    tr.append(ddayCell, kindCell, catCell, titleCell, demand, amt, posted, due, method, qual);
    frag.append(tr);
    return frag;
  }

  function keyError(note) {
    return /API 키|키 오류|키 필요|키 승인|SERVICE_KEY/.test(note || "");
  }

  function g2bKeyDown(sources) {
    const g2b = sources.find((source) => source.source === "나라장터");
    if (!g2b) return false;
    return keyError(g2b.note) || g2b.status !== "ok";
  }

  function linked(source) {
    if (source.status === "국내 대기") return true;
    if (source.source === "나라장터" && keyError(source.note)) return false;
    return source.status === "ok";
  }

  function cleanNote(note) {
    return String(note || "").split(" · ").map((part) => part.trim()).filter((part) => part && !/[{}]|OpenAPI|SERVICE_|API 오류|API 키 오류/.test(part)).join(" · ");
  }

  function sourceRemark(source, keyDown) {
    const note = cleanNote(source.note || "");
    const domestic = note.split(" · ").filter((part) => part.indexOf("국내 수집 대기") !== -1);
    const name = source.source;
    if (name === "방위사업청" || name === "군수사" || name === "국방부") return "국방전자조달로 수집";
    if (name === "국기연") return "자체 게시판 없음(나라장터·국방전자조달)";
    if ((name === "조달청 서울" || name === "기품원") && keyDown) return "나라장터 입찰공고는 키 승인 후 반영";
    if (name === "조달청 서울") return "서울지방조달청 공고는 나라장터로 수집";
    if (name === "ADD") {
      const board = source.status === "국내 대기" || domestic.length ? (domestic[0] || "공모 게시판 국내 수집 대기") : (note.indexOf("게시판 확인") !== -1 ? "공모 게시판 정상" : "공모 게시판");
      return board + " · 입찰은 나라장터·국방전자조달";
    }
    if (name === "기품원") return "나라장터·국방전자조달로 수집";
    function withDomestic(base) {
      const extra = domestic.filter((part) => base.indexOf(part) === -1);
      return extra.concat([base]).filter(Boolean).join(" · ");
    }
    if (name === "나라장터" && keyDown) return withDomestic("나라장터 키 승인 대기");
    if (name === "나라장터") return withDomestic("나라장터 정상");
    if (name === "국방전자조달") return source.status === "ok" ? "국방전자조달 정상" : "국방전자조달 오류";
    let base;
    if (name === "IITP" || name === "NIA" || name === "NIPA" || name === "KEIT" || name === "ICMTC" || name === "IRIS") {
      base = source.status === "국내 대기" ? (domestic[0] || "국내 수집 대기") : (source.status === "ok" ? "게시판 정상" : "게시판 접속 실패");
    } else {
      base = source.status === "ok" ? "정상" : "오류";
    }
    const extra = domestic.filter((part) => base.indexOf(part) === -1);
    return extra.concat([base]).filter(Boolean).join(" · ");
  }

  function countLabel(source) {
    const count = source.count ?? 0;
    const prespec = source.prespec || 0;
    return prespec > 0 ? count + " · 사전규격 " + prespec : String(count);
  }

  function renderOrg(data) {
    const body = $("org-body");
    if (!body) return;
    const sources = data.sources || [];
    const keyDown = g2bKeyDown(sources);
    body.replaceChildren();
    sources.forEach((source) => {
      const ok = linked(source);
      const tr = document.createElement("tr");
      if (state.source === source.source) tr.className = "picked";
      const name = document.createElement("td");
      name.textContent = source.source || "—";
      const link = document.createElement("td");
      link.append(text("span", ok ? "O" : "X", "link-mark " + (ok ? "yes" : "no")));
      const count = document.createElement("td");
      count.textContent = countLabel(source);
      const note = document.createElement("td");
      note.textContent = sourceRemark(source, keyDown);
      tr.append(name, link, count, note);
      tr.addEventListener("click", () => {
        state.source = state.source === source.source ? "" : source.source;
        render();
      });
      body.append(tr);
    });
  }

  function renderSources(data) {
    const body = $("source-body");
    body.replaceChildren();
    const sources = data.sources || [];
    let ok = 0; let err = 0; let wait = 0;
    sources.forEach((source) => {
      if (source.status === "ok") ok += 1;
      else if (source.status === "API 키 대기") wait += 1;
      else err += 1;
      const tr = document.createElement("tr");
      [["출처", source.source || "—"], ["상태", null], ["건수", String(source.count ?? 0)], ["사전규격", String(source.prespec ?? 0)], ["비고", source.note || ""]].forEach(([label, value], index) => {
        const td = document.createElement("td");
        td.dataset.label = label;
        if (index === 1) td.append(text("span", source.status || "error", "pill " + statusClass(source.status)));
        else if (index === 4) td.append(text("span", cleanNote(value) || "—", "note"));
        else td.textContent = value;
        tr.append(td);
      });
      body.append(tr);
    });
    $("status-sum").textContent = "정상 " + ok + " · 키 대기 " + wait + (err ? " · 오류 " + err : "");
  }

  function render() {
    const data = state.data;
    if (!data) return;
    $("collected").textContent = collectedLine(data.updated, data.updated_tz);
    const footerUpdated = $("footer-updated");
    if (footerUpdated) {
      footerUpdated.textContent = data.updated
        ? "최근 업데이트: " + data.updated + " " + (data.updated_tz || "KST")
        : "최근 업데이트: 없음";
    }
    renderBanner(data);
    renderStats(data);
    renderNotices(data);
    renderOrg(data);
    renderSources(data);
  }

  function showError(message) {
    $("shown").textContent = "";
    $("empty").hidden = false;
    $("empty").textContent = message;
    $("notices").hidden = true;
  }

  async function init() {
    try {
      const res = await fetch("data.json?v=" + Date.now(), { cache: "no-cache" });
      if (!res.ok) throw new Error("HTTP " + res.status);
      const data = await res.json();
      if (!data || !Array.isArray(data.notices) || !Array.isArray(data.sources)) throw new Error("형식 오류");
      state.data = data;
      render();
    } catch (err) {
      showError("공고 데이터(data.json)를 읽지 못했습니다. 페이지를 새로고침하거나, 수집 워크플로가 한 번 끝났는지 확인해 주세요.");
    }
  }

  function crc32(bytes) {
    let c = ~0;
    for (let i = 0; i < bytes.length; i++) {
      c ^= bytes[i];
      for (let k = 0; k < 8; k++) c = (c >>> 1) ^ (0xedb88320 & -(c & 1));
    }
    return ~c >>> 0;
  }

  function u16(n) { return [n & 255, (n >> 8) & 255]; }
  function u32(n) { return [n & 255, (n >> 8) & 255, (n >> 16) & 255, (n >> 24) & 255]; }

  function zipStore(files) {
    const enc = new TextEncoder();
    const locals = [];
    const central = [];
    let offset = 0;
    files.forEach((file) => {
      const name = enc.encode(file.name);
      const data = enc.encode(file.text);
      const crc = crc32(data);
      const local = new Uint8Array([
        ...u32(0x04034b50), ...u16(20), ...u16(0), ...u16(0), ...u16(0), ...u16(0),
        ...u32(crc), ...u32(data.length), ...u32(data.length), ...u16(name.length), ...u16(0)
      ]);
      locals.push(local, name, data);
      central.push(new Uint8Array([
        ...u32(0x02014b50), ...u16(20), ...u16(20), ...u16(0), ...u16(0), ...u16(0), ...u16(0),
        ...u32(crc), ...u32(data.length), ...u32(data.length), ...u16(name.length), ...u16(0),
        ...u16(0), ...u16(0), ...u16(0), ...u32(0), ...u32(offset)
      ]), name);
      offset += local.length + name.length + data.length;
    });
    let centralSize = 0;
    central.forEach((part) => { centralSize += part.length; });
    const end = new Uint8Array([
      ...u32(0x06054b50), ...u16(0), ...u16(0), ...u16(files.length), ...u16(files.length),
      ...u32(centralSize), ...u32(offset), ...u16(0)
    ]);
    return new Blob(locals.concat(central, [end]), {
      type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    });
  }

  function xmlEscape(value) {
    return String(value == null ? "" : value).replace(/[&<>]/g, (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;" }[ch]));
  }

  function colRef(index) {
    let n = index + 1;
    let name = "";
    while (n) {
      const rem = (n - 1) % 26;
      name = String.fromCharCode(65 + rem) + name;
      n = Math.floor((n - 1) / 26);
    }
    return name;
  }

  function sheetXml(rows, widths) {
    const cols = widths.map((width, i) => `<col min="${i + 1}" max="${i + 1}" width="${width}" customWidth="1"/>`).join("");
    const body = rows.map((row, r) => {
      const cells = row.map((value, c) => `<c r="${colRef(c)}${r + 1}" t="inlineStr"><is><t xml:space="preserve">${xmlEscape(value)}</t></is></c>`).join("");
      return `<row r="${r + 1}">${cells}</row>`;
    }).join("");
    return `<?xml version="1.0" encoding="UTF-8" standalone="yes"?>` +
      `<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><cols>${cols}</cols><sheetData>${body}</sheetData></worksheet>`;
  }

  function xlsxBlob(rows, widths) {
    const sheet = sheetXml(rows, widths);
    const files = [
      { name: "[Content_Types].xml", text: `<?xml version="1.0" encoding="UTF-8" standalone="yes"?>` +
        `<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">` +
        `<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>` +
        `<Default Extension="xml" ContentType="application/xml"/>` +
        `<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>` +
        `<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>` +
        `</Types>` },
      { name: "_rels/.rels", text: `<?xml version="1.0" encoding="UTF-8" standalone="yes"?>` +
        `<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">` +
        `<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>` +
        `</Relationships>` },
      { name: "xl/workbook.xml", text: `<?xml version="1.0" encoding="UTF-8" standalone="yes"?>` +
        `<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">` +
        `<sheets><sheet name="입찰공고" sheetId="1" r:id="rId1"/></sheets></workbook>` },
      { name: "xl/_rels/workbook.xml.rels", text: `<?xml version="1.0" encoding="UTF-8" standalone="yes"?>` +
        `<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">` +
        `<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>` +
        `</Relationships>` },
      { name: "xl/worksheets/sheet1.xml", text: sheet }
    ];
    return zipStore(files);
  }

  function noticeExportRow(notice) {
    const kind = splitKind(notice["구분"]);
    const limits = (Array.isArray(notice.limits) ? notice.limits : []).map((tag) => String(tag || "").trim()).filter((tag) => tag && tag !== "-");
    return [
      ddayText(ddayOf(notice.deadline)),
      kind.kind,
      kind.cat,
      notice.source || "",
      notice.demand || "",
      notice.title || "",
      notice.notice_no || "",
      notice.amount || "",
      notice.posted || "",
      notice.deadline || "",
      notice.contract || "",
      limits.join(", "),
      safeUrl(notice.url)
    ];
  }

  function downloadXlsx() {
    if (!state.data) return;
    const rows = [["D-day", "공고", "분류", "출처", "수요기관", "사업명", "공고번호", "금액", "게시일", "마감", "계약방법", "참가자격", "링크"]];
    selectedNotices(state.data).forEach((notice) => rows.push(noticeExportRow(notice)));
    const blob = xlsxBlob(rows, [12, 12, 10, 16, 24, 46, 22, 14, 14, 20, 18, 28, 42]);
    const link = document.createElement("a");
    link.href = URL.createObjectURL(blob);
    link.download = "입찰공고_" + kstToday() + ".xlsx";
    link.click();
    URL.revokeObjectURL(link.href);
  }

  $("filters").addEventListener("input", render);
  $("filters").addEventListener("change", render);
  $("filters").addEventListener("submit", (event) => event.preventDefault());
  $("org-toggle").addEventListener("click", () => {
    const panel = $("org-panel");
    const open = panel.hidden;
    panel.hidden = !open;
    $("org-toggle").setAttribute("aria-expanded", open ? "true" : "false");
    $("org-toggle").classList.toggle("on", open);
  });
  $("xlsx").addEventListener("click", downloadXlsx);
  document.querySelectorAll(".sort-segment button").forEach((button) => {
    button.addEventListener("click", () => setSort(button.dataset.sort));
  });
  paintClock();
  setInterval(paintClock, 60 * 1000);
  init();
})();
