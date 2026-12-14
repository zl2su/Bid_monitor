(function () {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const state = { data: null, sort: "deadline", life: "live" };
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
    if (status === "API 키 대기") return "wait";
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

  function kindLabel(raw) {
    const s = String(raw || "").trim();
    return s ? s.replace(/\s+/g, "·") : "공고";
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
    const parts = String(value).split(" ");
    return { date: parts[0], time: parts[1] || "" };
  }

  function haystack(notice) {
    const limits = Array.isArray(notice.limits) ? notice.limits.join(" ") : "";
    return [notice["구분"], notice.title, notice.agency, notice.demand, notice.source, notice.amount, notice.deadline, notice.posted, notice.notice_no, notice.contract, limits]
      .join(" ").toLowerCase();
  }

  function fillFilters(data) {
    const select = $("who");
    const current = select.value;
    select.replaceChildren(new Option("전체", ""));
    const sources = document.createElement("optgroup");
    sources.label = "출처";
    (data.sources || []).forEach((source) => {
      sources.append(new Option(source.source + " · " + source.count, "s:" + source.source));
    });
    select.append(sources);
    const agencies = [];
    const seen = new Set();
    (data.notices || []).forEach((notice) => {
      const name = (notice.agency || "").trim();
      if (!name || seen.has(name)) return;
      seen.add(name);
      agencies.push(name);
    });
    agencies.sort((a, b) => a.localeCompare(b, "ko"));
    if (agencies.length) {
      const group = document.createElement("optgroup");
      group.label = "공고·수요기관";
      agencies.forEach((name) => group.append(new Option(name, "a:" + name)));
      select.append(group);
    }
    if ([...select.options].some((option) => option.value === current)) select.value = current;
  }

  function renderStats(data) {
    const notices = data.notices || [];
    const bids = notices.filter((notice) => !isPrespec(notice));
    const waiting = (data.sources || []).filter((source) => source.status === "API 키 대기").length;
    const items = [
      ["게시 중", bids.filter((notice) => !isDropped(notice)).length, ""],
      ["정정", bids.filter((notice) => lifeOf(notice) === "corrected").length, "fix"],
      ["취소·삭제", bids.filter((notice) => isDropped(notice)).length, "drop"],
      ["사전규격", notices.filter((notice) => isPrespec(notice)).length, ""],
      ["신규", bids.filter((notice) => notice.is_new && !isDropped(notice)).length, "new"],
      ["3일 내 마감", bids.filter((notice) => within3(ddayOf(notice.deadline)) && !isDropped(notice)).length, "soon"],
      ["API 키 대기", waiting, "wait"]
    ];
    const root = $("stats");
    root.replaceChildren();
    items.forEach(([label, num, cls]) => {
      const chip = document.createElement("span");
      chip.className = "chip" + (cls ? " " + cls : "");
      chip.append(text("span", label), text("b", String(num)));
      root.append(chip);
    });
  }

  function renderBanner(data) {
    const banner = $("banner");
    const notes = [];
    if (data.first_run) {
      notes.push("이번 목록은 기준을 만드는 첫 수집입니다. 다음 수집부터 새로 올라온 공고에 신규 표시가 붙습니다.");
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

  function selectedNotices(data) {
    const q = $("q").value.trim().toLowerCase();
    const terms = q ? q.split(/\s+/).filter(Boolean) : [];
    const who = $("who").value;
    const soon = $("soon").checked;
    const onlyNew = $("only-new").checked;
    const includePre = $("prespec").checked;
    const life = state.life;
    return (data.notices || [])
      .filter((notice) => {
        if (!includePre && isPrespec(notice)) return false;
        if (life === "live" && isDropped(notice)) return false;
        if (life === "corrected" && lifeOf(notice) !== "corrected") return false;
        if (life === "drop" && !isDropped(notice)) return false;
        if (soon && !within3(ddayOf(notice.deadline))) return false;
        if (onlyNew && !notice.is_new) return false;
        if (who.startsWith("s:") && notice.source !== who.slice(2)) return false;
        if (who.startsWith("a:") && notice.agency !== who.slice(2)) return false;
        if (terms.length && !terms.every((term) => haystack(notice).includes(term))) return false;
        return true;
      })
      .sort(compareNotices);
  }

  function lifeOf(notice) {
    return notice.life || "active";
  }

  function isDropped(notice) {
    const life = lifeOf(notice);
    return life === "cancelled" || life === "removed";
  }

  function isClosed(notice) {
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

  function setLife(mode) {
    state.life = mode;
    document.querySelectorAll(".life-segment button").forEach((button) => {
      const on = button.dataset.life === mode;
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

  function detailBox(notice) {
    const box = document.createElement("dl");
    box.className = "facts";
    const wrap = document.createElement("div");
    wrap.append(text("dt", "공고번호"), text("dd", dash(notice.notice_no)));
    box.append(wrap);
    (notice.changes || []).forEach((change) => {
      const row = document.createElement("div");
      const from = change.field === "마감" ? shortWhen(change.from) : (change.from || "-");
      const to = change.field === "마감" ? shortWhen(change.to) : (change.to || "-");
      row.append(text("dt", "변경"), text("dd", change.field + " " + from + " → " + to + " (" + (change.detected || "") + ")"));
      box.append(row);
    });
    if (lifeOf(notice) === "removed") {
      const row = document.createElement("div");
      row.append(text("dt", "삭제"), text("dd", "원본 목록에서 확인되지 않음 · 마지막 수집 " + shortWhen(notice.last_seen || notice.removed_on)));
      box.append(row);
    }
    [["사전규격", notice.spec_url, notice.spec_title], ["본공고", notice.bid_url, notice.bid_title], ["이전 공고", notice.rebid_url, notice.rebid_title]]
      .forEach(([label, url, title]) => {
        const href = safeUrl(url);
        if (!href) return;
        const row = document.createElement("div");
        const dd = document.createElement("dd");
        const link = document.createElement("a");
        link.href = href;
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        link.textContent = title || label;
        dd.append(link);
        row.append(text("dt", label), dd);
        box.append(row);
      });
    return box;
  }

  function allExpanded() {
    const items = [...document.querySelectorAll("#notice-body tr.item")];
    return items.length > 0 && items.every((row) => row.classList.contains("open"));
  }

  function syncExpandAll() {
    const button = $("expand-all");
    if (!button) return;
    const open = allExpanded();
    button.textContent = open ? "전체 접기" : "전체 펼치기";
    button.setAttribute("aria-pressed", open ? "true" : "false");
  }

  function setAllOpen(open) {
    document.querySelectorAll("#notice-body tr.item").forEach((row) => {
      const detail = row.nextElementSibling;
      const button = row.querySelector(".chev button");
      row.classList.toggle("open", open);
      if (detail && detail.classList.contains("detail")) detail.hidden = !open;
      if (button) {
        button.setAttribute("aria-expanded", open ? "true" : "false");
        button.setAttribute("aria-label", open ? "상세 접기" : "상세 열기");
      }
    });
    syncExpandAll();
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
    if (!agency || same) return source || "—";
    return [agency, source].filter(Boolean).join(" · ");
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
    const all = data.notices || [];
    const bidTotal = all.filter((notice) => !isPrespec(notice)).length;
    const specTotal = all.length - bidTotal;
    const shownBids = notices.filter((notice) => !isPrespec(notice)).length;
    const shownSpecs = notices.length - shownBids;
    $("shown").textContent = "본공고 " + bidTotal + "건 중 " + shownBids + "건 · 사전규격 " + specTotal + "건 중 " + shownSpecs + "건";
    if (!notices.length) {
      table.hidden = true;
      empty.hidden = false;
      empty.textContent = all.length
        ? "조건에 맞는 공고가 없습니다."
        : "지금 표시할 공고가 없습니다. 아래 수집 상태에서 출처별 결과를 확인해 주세요.";
      return;
    }
    table.hidden = false;
    empty.hidden = true;
    if (state.sort === "posted") {
      notices.forEach((notice) => body.append(rowPair(notice)));
      syncExpandAll();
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
    syncExpandAll();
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
    kindCell.className = "kind";
    const kinds = document.createElement("div");
    kinds.className = "kind-row";
    kinds.append(text("span", kindLabel(notice["구분"]), kindClass(notice["구분"])));
    if (notice.is_new) kinds.append(text("span", "신규", "badge-new"));
    if (lifeOf(notice) === "corrected") kinds.append(text("span", "정정", "life-badge fix"));
    if (lifeOf(notice) === "cancelled") kinds.append(text("span", "취소", "life-badge cancel"));
    if (lifeOf(notice) === "removed") kinds.append(text("span", "원본 삭제됨", "life-badge gone"));
    if (isPrespec(notice) && safeUrl(notice.bid_url)) kinds.append(text("span", "본공고 게시됨", "life-badge link"));
    if (!isPrespec(notice) && safeUrl(notice.spec_url)) kinds.append(text("span", "사전규격 있음", "life-badge link"));
    kindCell.append(kinds);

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
    block.append(text("div", agencyLine(notice), "agency"));
    const card = document.createElement("div");
    card.className = "card-grid";
    function pair(label, node) {
      card.append(text("span", label, "lab"), node);
    }
    pair("수요기관", text("span", dash(notice.demand)));
    pair("금액", text("span", notice.amount || "미기재", "strong"));
    pair("게시일", text("span", dash(notice.posted)));
    pair("마감", text("span", when.time ? when.date + " " + when.time : when.date));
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
    posted.textContent = dash(notice.posted);

    const due = document.createElement("td");
    due.className = "due desk";
    due.append(document.createTextNode(when.date));
    if (when.time) due.append(text("span", when.time, "time"));

    const method = document.createElement("td");
    method.className = "method desk";
    method.textContent = dash(notice.contract);

    const qual = document.createElement("td");
    qual.className = "qual desk";
    qual.append(qualNode(notice));

    const chev = document.createElement("td");
    chev.className = "chev";
    const button = document.createElement("button");
    button.type = "button";
    button.setAttribute("aria-expanded", "false");
    button.setAttribute("aria-label", "상세 열기");
    button.innerHTML = '<svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true"><path d="M3.5 6.2 8 10.2l4.5-4" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/></svg>';
    chev.append(button);

    const detail = document.createElement("tr");
    detail.className = "detail";
    detail.hidden = true;
    const detailCell = document.createElement("td");
    detailCell.colSpan = 10;
    detailCell.append(detailBox(notice));
    detail.append(detailCell);

    function setOpen(open) {
      tr.classList.toggle("open", open);
      detail.hidden = !open;
      button.setAttribute("aria-expanded", open ? "true" : "false");
      button.setAttribute("aria-label", open ? "상세 접기" : "상세 열기");
      syncExpandAll();
    }
    button.addEventListener("click", (event) => {
      event.stopPropagation();
      setOpen(detail.hidden);
    });
    tr.addEventListener("click", (event) => {
      if (event.target.closest("a, button")) return;
      setOpen(detail.hidden);
    });

    tr.append(ddayCell, kindCell, titleCell, demand, amt, posted, due, method, qual, chev);
    frag.append(tr, detail);
    return frag;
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
        else if (index === 4) td.append(text("span", value, "note"));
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
    renderBanner(data);
    renderStats(data);
    renderNotices(data);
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
      const res = await fetch("data.json", { cache: "no-cache" });
      if (!res.ok) throw new Error("HTTP " + res.status);
      const data = await res.json();
      if (!data || !Array.isArray(data.notices) || !Array.isArray(data.sources)) throw new Error("형식 오류");
      state.data = data;
      fillFilters(data);
      render();
    } catch (err) {
      showError("공고 데이터(data.json)를 읽지 못했습니다. 페이지를 새로고침하거나, 수집 워크플로가 한 번 끝났는지 확인해 주세요.");
    }
  }

  $("filters").addEventListener("input", render);
  $("filters").addEventListener("change", render);
  $("filters").addEventListener("submit", (event) => event.preventDefault());
  $("expand-all").addEventListener("click", () => setAllOpen(!allExpanded()));
  document.querySelectorAll(".sort-segment button").forEach((button) => {
    button.addEventListener("click", () => setSort(button.dataset.sort));
  });
  document.querySelectorAll(".life-segment button").forEach((button) => {
    button.addEventListener("click", () => setLife(button.dataset.life));
  });
  paintClock();
  setInterval(paintClock, 60 * 1000);
  init();
})();
