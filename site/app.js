(function () {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const state = { data: null };

  function safeUrl(raw) {
    try {
      const url = new URL(raw, window.location.href);
      if (url.protocol === "http:" || url.protocol === "https:") return url.href;
    } catch (e) {
      /* 잘못된 주소는 링크를 만들지 않습니다. */
    }
    return "";
  }

  function text(tag, value, className) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    node.textContent = value == null || value === "" ? "" : String(value);
    return node;
  }

  function cell(label, node, className) {
    const td = document.createElement("td");
    td.dataset.label = label;
    if (className) td.className = className;
    td.append(node);
    return td;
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

  function haystack(notice) {
    return [notice["구분"], notice.title, notice.agency, notice.source, notice.amount, notice.deadline, notice.posted]
      .join(" ")
      .toLowerCase();
  }

  function fillFilters(data) {
    const select = $("who");
    const current = select.value;
    select.replaceChildren(new Option("전체", ""));
    const sources = document.createElement("optgroup");
    sources.label = "출처";
    (data.sources || []).forEach((source) => {
      const option = new Option(source.source + " · " + source.count, "s:" + source.source);
      sources.append(option);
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
    const waiting = (data.sources || []).filter((source) => source.status === "API 키 대기").length;
    const items = [
      ["게시 중", data.total || 0, ""],
      ["신규", data.new || 0, "new"],
      ["3일 내 마감", data.closing_soon || 0, "soon"],
      ["API 키 대기", waiting, "wait"]
    ];
    const root = $("stats");
    root.replaceChildren();
    items.forEach(([label, num, cls]) => {
      const card = document.createElement("div");
      card.className = "stat" + (cls ? " " + cls : "");
      card.append(text("div", String(num), "stat-num"), text("div", label, "stat-label"));
      root.append(card);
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
    return (data.notices || [])
      .filter((notice) => {
        if (soon && !notice.closing_soon) return false;
        if (onlyNew && !notice.is_new) return false;
        if (who.startsWith("s:") && notice.source !== who.slice(2)) return false;
        if (who.startsWith("a:") && notice.agency !== who.slice(2)) return false;
        if (terms.length) {
          const hay = haystack(notice);
          if (!terms.every((term) => hay.includes(term))) return false;
        }
        return true;
      })
      .sort((a, b) => deadlineKey(a.deadline).localeCompare(deadlineKey(b.deadline))
        || (a.title || "").localeCompare(b.title || "", "ko"));
  }

  function renderNotices(data) {
    const notices = selectedNotices(data);
    const body = $("notice-body");
    const table = $("notices");
    const empty = $("empty");
    body.replaceChildren();
    const total = (data.notices || []).length;
    $("shown").textContent = total + "건 중 " + notices.length + "건 표시";
    if (!notices.length) {
      table.hidden = true;
      empty.hidden = false;
      empty.textContent = total
        ? "조건에 맞는 공고가 없습니다."
        : "지금 표시할 공고가 없습니다. 아래 수집 상태에서 출처별 결과를 확인해 주세요.";
      return;
    }
    table.hidden = false;
    empty.hidden = true;
    notices.forEach((notice) => {
      const tr = document.createElement("tr");
      const classes = [];
      if (notice.is_new) classes.push("is-new");
      if (notice.closing_soon) classes.push("is-soon");
      if (classes.length) tr.className = classes.join(" ");

      const titleBox = document.createElement("div");
      titleBox.className = "title-block";
      const badges = document.createElement("div");
      badges.className = "badges";
      if (notice.is_new) badges.append(text("span", "신규", "badge new"));
      if (notice.closing_soon) badges.append(text("span", "3일 내 마감", "badge soon"));
      if (badges.childNodes.length) titleBox.append(badges);
      const href = safeUrl(notice.url);
      const title = notice.title || "(제목 없음)";
      if (href) {
        const link = document.createElement("a");
        link.href = href;
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        link.textContent = title;
        titleBox.append(link);
      } else {
        titleBox.append(text("span", title));
      }
      if (notice.posted) titleBox.append(text("div", "게시 " + notice.posted, "posted"));

      const deadline = notice.deadline ? text("span", notice.deadline, "when") : text("span", "미확인", "muted");
      tr.append(
        cell("구분", text("span", notice["구분"] || "—")),
        cell("사업명", titleBox, "title"),
        cell("공고·수요기관", text("span", notice.agency || "—")),
        cell("출처", text("span", notice.source || "—")),
        cell("금액", text("span", notice.amount || "미기재", "num")),
        cell("마감", deadline)
      );
      body.append(tr);
    });
  }

  function renderSources(data) {
    const body = $("source-body");
    body.replaceChildren();
    (data.sources || []).forEach((source) => {
      const tr = document.createElement("tr");
      const pill = text("span", source.status || "error", "pill " + statusClass(source.status));
      tr.append(
        cell("출처", text("span", source.source || "—")),
        cell("상태", pill),
        cell("건수", text("span", String(source.count ?? 0), "num")),
        cell("비고", text("span", source.note || "", "note"), "note")
      );
      body.append(tr);
    });
  }

  function render() {
    const data = state.data;
    if (!data) return;
    const tz = data.updated_tz || "KST";
    $("updated").textContent = data.updated ? "마지막 갱신 " + data.updated + " " + tz : "갱신 시각 없음";
    renderBanner(data);
    renderStats(data);
    renderNotices(data);
    renderSources(data);
  }

  function showError(message) {
    $("updated").textContent = "데이터를 불러오지 못했습니다.";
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
      if (!data || !Array.isArray(data.notices) || !Array.isArray(data.sources)) {
        throw new Error("형식 오류");
      }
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

  init();
})();
