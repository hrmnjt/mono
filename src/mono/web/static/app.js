// mono: one page, three places.
// Keyboard-first UX, live one-line parsing, scroll-driven lighting, instant local
// feedback, and a sequential write queue so a key press never waits for the server.
(function () {
  "use strict";

  document.documentElement.classList.remove("no-js");

  // ------------------------------------------------------------------ line parser

  const DAYS = ["sunday", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday"];
  const MONTHS = [
    "january", "february", "march", "april", "may", "june",
    "july", "august", "september", "october", "november", "december",
  ];
  const TAG = /^#\p{L}[\p{L}\p{N}_-]*$/u;

  const pad = (n) => String(n).padStart(2, "0");
  const utc = (y, m, d) => new Date(Date.UTC(y, m, d));
  const parts = (day) => day.split("-").map(Number);
  const dateOf = (day) => { const [y, m, d] = parts(day); return utc(y, m - 1, d); };
  const iso = (dt) => dt.toISOString().slice(0, 10);
  const cap = (s) => s[0].toUpperCase() + s.slice(1);
  const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;

  function addDays(day, n) {
    const dt = dateOf(day);
    dt.setUTCDate(dt.getUTCDate() + n);
    return iso(dt);
  }

  function addMonths(day, n) {
    const [y, m, d] = parts(day);
    const last = utc(y, m + n, 0).getUTCDate();
    return iso(utc(y, m - 1 + n, Math.min(d, last)));
  }

  function diffDays(a, b) { return Math.round((dateOf(a) - dateOf(b)) / 86400000); }
  function weekdayOf(day) { return dateOf(day).getUTCDay(); }

  function real(y, m, d) {
    const dt = utc(y, m, d);
    return dt.getUTCMonth() === m && dt.getUTCDate() === d ? iso(dt) : null;
  }

  function named(names, word) {
    return word.length < 3 ? -1 : names.findIndex((name) => name.startsWith(word));
  }

  function readDay(words, now) {
    const s = words.trim().toLowerCase().replace(/\s+/g, " ");
    if (!s) return null;
    if (s === "today" || s === "tod" || s === "now") return now;
    if (s === "tomorrow" || s === "tom" || s === "tmr") return addDays(now, 1);

    let m = /^(\+)?(\d{1,3}) ?(d|w|m|y|days?|weeks?|months?|years?)?$/.exec(s);
    if (m && (m[1] || m[3])) {
      const n = Number(m[2]);
      const unit = (m[3] || "d")[0];
      if (unit === "d") return addDays(now, n);
      if (unit === "w") return addDays(now, 7 * n);
      return addMonths(now, unit === "m" ? n : 12 * n);
    }

    const [y, mo] = parts(now);
    const wdNow = weekdayOf(now);
    if (s === "next week") return addDays(now, (8 - wdNow) % 7 || 7);
    if (s === "weekend") return addDays(now, (6 - wdNow + 7) % 7 || 7);
    if (s === "next month") return iso(utc(y, mo, 1));
    if (s === "next year") return `${y + 1}-01-01`;
    if (s === "eom" || s === "end of month") return iso(utc(y, mo, 0));

    m = /^(\d{4})-(\d{1,2})-(\d{1,2})$/.exec(s) || /^(\d{4})(\d{2})(\d{2})$/.exec(s);
    if (m) return real(Number(m[1]), Number(m[2]) - 1, Number(m[3]));

    const wd = named(DAYS, s);
    if (wd >= 0) return addDays(now, (wd - wdNow + 7) % 7 || 7);

    const month = named(MONTHS, s);
    if (month >= 0) return `${month + 1 > mo ? y : y + 1}-${pad(month + 1)}-01`;

    let d, name, year;
    if ((m = /^(\d{1,2})(?:st|nd|rd|th)? ?([a-z]{3,9})(?: (\d{4}))?$/.exec(s))) [, d, name, year] = m;
    else if ((m = /^([a-z]{3,9}) ?(\d{1,2})(?:st|nd|rd|th)?(?:,? (\d{4}))?$/.exec(s))) [, name, d, year] = m;
    if (m) {
      const k = named(MONTHS, name);
      if (k < 0) return null;
      if (year) return real(Number(year), k, Number(d));
      const thisYear = real(y, k, Number(d));
      return thisYear && thisYear >= now ? thisYear : real(y + 1, k, Number(d));
    }

    m = /^(\d{1,2})(?:st|nd|rd|th)?$/.exec(s);
    if (m) {
      for (let k = 0; k < 12; k++) {
        const day = real(y + Math.floor((mo - 1 + k) / 12), (mo - 1 + k) % 12, Number(m[1]));
        if (day && day >= now) return day;
      }
    }
    return null;
  }

  function readEvery(words) {
    const s = words.trim().toLowerCase().replace(/\s+/g, " ");
    let m = /^(?:(\d{1,2}) )?(day|week|month|year)s?$/.exec(s);
    if (m) return { n: Number(m[1] || 1) || 1, unit: m[2] };
    m = /^week on ([a-z]{3,9})$/.exec(s);
    if (m) {
      const wd = named(DAYS, m[1]);
      return wd >= 0 ? { n: 1, unit: "week", weekday: wd } : null;
    }
    m = /^month on the (\d{1,2})(?:st|nd|rd|th)$/.exec(s);
    if (m && Number(m[1]) >= 1 && Number(m[1]) <= 31) return { n: 1, unit: "month" };
    const wd = named(DAYS, s);
    return wd >= 0 ? { n: 1, unit: "week", weekday: wd } : null;
  }

  function readWhen(words, now) {
    const s = words.trim().replace(/\s+/g, " ");
    if (!s) return null;
    if (/^(maybe|someday|\?)$/i.test(s)) return { day: null, every: null, maybe: true, inToday: false, clear: false };
    if (/^(clear|none|no date|-)$/i.test(s)) return { day: null, every: null, maybe: false, inToday: false, clear: true };
    if (/^(today|tod|now)$/i.test(s)) return { day: null, every: null, maybe: false, inToday: true, clear: false };
    const m = /^(.*?) ?\bevery (.+)$/i.exec(s);
    if (!m) {
      const day = readDay(s, now);
      return day ? { day, every: null, maybe: false, inToday: false, clear: false } : null;
    }
    const rule = readEvery(m[2]);
    if (!rule) return null;
    let day = now;
    if (m[1]) day = readDay(m[1], now);
    else if (rule.weekday != null && rule.weekday !== weekdayOf(now)) day = readDay(DAYS[rule.weekday], now);
    return day ? { day, every: { n: rule.n, unit: rule.unit }, maybe: false, inToday: false, clear: false } : null;
  }

  function readLine(line, now) {
    const words = line.trim().split(/\s+/).filter(Boolean);
    const out = { text: "", deadline: null, every: null, tags: [], inToday: false, maybe: false, unread: [] };
    const text = [];
    const isSign = (w) => w[0] === ">" || w[0] === "!" || w[0] === "#";

    for (let i = 0; i < words.length; i++) {
      const w = words[i];
      if (TAG.test(w)) {
        const tag = w.slice(1).toLowerCase();
        if (!out.tags.includes(tag)) out.tags.push(tag);
        continue;
      }
      const sign = w[0] === ">" || w[0] === "!" ? w[0] : "";
      const own = w.length > 1;
      if (sign && (own || (words[i + 1] && !isSign(words[i + 1])))) {
        const run = own ? [w.slice(1)] : [];
        for (let j = i + 1; j < words.length && run.length < 6 && !isSign(words[j]); j++) run.push(words[j]);
        let got = null;
        let took = 0;
        for (let n = run.length; n > 0 && !got; n--) {
          let s = run.slice(0, n).join(" ");
          if (s.endsWith("!")) s = s.slice(0, -1);
          if (sign === "!") {
            const day = readDay(s, now);
            got = day ? { day, every: null, maybe: false, inToday: false, clear: false } : null;
          } else {
            got = readWhen(s, now);
          }
          took = n;
        }
        if (got) {
          if (got.inToday) { out.inToday = true; out.maybe = false; }
          else if (got.maybe) { out.maybe = true; out.inToday = false; }
          else if (got.clear) { out.deadline = null; out.every = null; }
          else {
            out.deadline = got.day;
            if (got.every) out.every = got.every;
          }
          i += took - (own ? 1 : 0);
          continue;
        }
        if (sign === ">" && own) out.unread.push(w);
      }
      text.push(w);
    }
    out.text = text.join(" ");
    return out;
  }

  function sayDate(day) {
    const [, m, d] = parts(day);
    return `${cap(DAYS[weekdayOf(day)].slice(0, 3))} ${d} ${cap(MONTHS[m - 1].slice(0, 3))}`;
  }

  function sayLong(day) {
    const [, m, d] = parts(day);
    return `${cap(DAYS[weekdayOf(day)])} ${d} ${cap(MONTHS[m - 1])}`;
  }

  function sayDay(day, now) {
    const n = diffDays(day, now);
    if (n === 0) return "today";
    if (n === 1) return "tomorrow";
    if (n === -1) return "yesterday";
    return Math.abs(n) > 300 ? `${sayDate(day)} ${parts(day)[0]}` : sayDate(day);
  }

  function sayIn(day, now) {
    const n = diffDays(day, now);
    const a = Math.abs(n);
    if (a === 0) return "today";
    const much = a < 14 ? plural(a, "day") : a < 60 ? `${Math.round(a / 7)} weeks` : `${Math.round(a / 30)} months`;
    return n > 0 ? `in ${much}` : `${much} ago`;
  }

  function sayEvery(every) { return `every ${every.n === 1 ? every.unit : `${every.n} ${every.unit}s`}`; }

  // ------------------------------------------------------------------ DOM helpers

  const $ = (id) => document.getElementById(id);
  function el(tag, props, ...kids) {
    const node = document.createElement(tag);
    for (const [name, value] of Object.entries(props || {})) {
      if (value == null || value === false) continue;
      if (name === "class") node.className = value;
      else if (name === "text") node.textContent = value;
      else node.setAttribute(name, value);
    }
    node.append(...kids.flat(Infinity).filter(Boolean));
    return node;
  }
  function fill(node, ...kids) {
    if (node) node.replaceChildren(...kids.flat(Infinity).filter(Boolean));
  }

  // ------------------------------------------------------------------ server swap notice

  const pageBoot = document.documentElement.dataset.boot || "";
  const swappedBox = $("swapped");
  let bootCheckedAt = 0;
  let bootRetryTimer = 0;
  let serverSwapped = false;

  if (swappedBox) {
    const keyHint = swappedBox.querySelector("[data-reload-key]");
    if (keyHint && !/Mac|iPhone|iPad|iPod/i.test(navigator.platform || navigator.userAgent || "")) {
      keyHint.textContent = "Ctrl+R";
    }
    const btn = swappedBox.querySelector("[data-reload]");
    if (btn) btn.addEventListener("click", () => location.reload());
  }

  function noteBoot(resp) {
    if (!pageBoot || !resp || serverSwapped) return;
    const live = resp.headers && resp.headers.get("x-mono-boot");
    if (live && live !== pageBoot) {
      serverSwapped = true;
      clearTimeout(bootRetryTimer);
      if (swappedBox) swappedBox.hidden = false;
      const bad = $("unanswered");
      if (bad) bad.hidden = true;
    }
  }

  async function checkBoot(force, allowRetry = true) {
    if (!pageBoot || serverSwapped) return;
    const now = Date.now();
    if (!force && now - bootCheckedAt < 5000) return;
    bootCheckedAt = now;
    try {
      const resp = await fetch("/boot", { cache: "no-store", signal: AbortSignal.timeout(4000) });
      noteBoot(resp);
    } catch {
      if (allowRetry) {
        clearTimeout(bootRetryTimer);
        bootRetryTimer = setTimeout(() => checkBoot(true, false), 1500);
      }
    }
  }

  if (pageBoot && swappedBox) {
    window.addEventListener("focus", () => checkBoot(false));
    document.addEventListener("visibilitychange", () => {
      if (document.visibilityState === "visible") checkBoot(false);
    });
  }

  // ------------------------------------------------------------------ subpages (/log, /edit)

  if (!document.body.classList.contains("app-page")) {
    let idx = 0;
    const subRows = () => Array.from(document.querySelectorAll("[data-row]"));
    function paintSub() {
      const list = subRows();
      idx = Math.max(0, Math.min(idx, list.length - 1));
      list.forEach((r, i) => r.classList.toggle("focus", i === idx));
      if (list[idx]) list[idx].scrollIntoView({ block: "nearest" });
    }
    function postHidden(action, next) {
      const f = document.createElement("form");
      f.method = "post";
      f.action = action;
      const inp = document.createElement("input");
      inp.type = "hidden";
      inp.name = "next";
      inp.value = next;
      f.append(inp);
      document.body.append(f);
      f.submit();
    }
    document.addEventListener("keydown", (e) => {
      if (e.ctrlKey || e.metaKey || e.altKey) return;
      const on = e.target instanceof Element ? e.target : null;
      if (e.key === "Escape") {
        const cancel = document.querySelector("[data-cancel]");
        if (cancel) cancel.click();
        else if (location.pathname === "/log") location.assign("/");
        return;
      }
      if (on && on.closest("input, textarea, select")) return;
      const next = location.pathname === "/log" ? "log" : "";
      if (e.key === "j" || e.key === "ArrowDown") { e.preventDefault(); idx++; paintSub(); }
      else if (e.key === "k" || e.key === "ArrowUp") { e.preventDefault(); idx--; paintSub(); }
      else if (e.key === "u" && next) { e.preventDefault(); postHidden("/undo", next); }
      else if (e.key === "U" && next) { e.preventDefault(); postHidden("/redo", next); }
      else if (e.key === "g") { e.preventDefault(); location.assign("/"); }
    });
    paintSub();
    return;
  }

  // ------------------------------------------------------------------ main page state

  const sayBar = $("say");
  const sayBox = $("say-box");
  const sayPanel = $("say-panel");
  const sayHead = $("say-head");
  const sayReads = $("say-reads");
  const sayLiveHints = $("say-live-hints");
  const saySyntax = $("say-syntax");
  const sayForm = $("say-form");
  const unansweredBox = $("unanswered");

  const PATIENCE = 20000;
  const IDLE = "Find or add a task…";
  const TITLE = { edit: "Edit", due: "Deadline", step: "A step of" };
  const PLACEHOLDER = {
    new: "Goes to Maybe, or: Book flights >12 mar #travel",
    find: "words, #tags, * for golden tickets, or > for commands",
    keys: "> search shortcuts & actions (Enter runs)",
    edit: "The line",
    due: "fri, +3, 12 jan, 20260315, maybe, clear",
    step: "A step",
  };
  const HINT = {
    due: "Set deadline: fri, +3, 12 jan, 20260315, sat every week. Type maybe to unplan, clear to remove deadline.",
    step: "Enter adds the step and waits for the next. Esc leaves.",
    stepEdit: "Enter saves. An empty line removes the step.",
  };

  const COMMANDS = [
    { id: "done", group: "Decide", keys: ["d"], title: "Done / reopen / tick step", detail: "toggle focused line or step", terms: "complete finish check tick close reopen toggle" },
    { id: "today", group: "Decide", keys: ["t"], title: "Pull to Today / still today", detail: "plan for Today or reset age", terms: "plan focus fresh reset age unpark restore bubble" },
    { id: "park", group: "Decide", keys: ["M"], title: "Send back to Maybe", detail: "unplan from Today (keeps deadline)", terms: "maybe park unplan defer postpone later" },
    { id: "due", group: "Decide", keys: ["p"], title: "Set or clear deadline", detail: "date, repeat, clear, or maybe", terms: "deadline date schedule reschedule defer postpone maybe clear" },
    { id: "golden", group: "Decide", keys: ["T"], title: "Toggle Golden Ticket", detail: "highlight gold & float to top", terms: "golden ticket star pin priority focus top highlight" },
    { id: "new", group: "Write", keys: ["n"], title: "New line", detail: "add to Maybe (or >today)", terms: "add create task insert" },
    { id: "step", group: "Write", keys: ["s"], title: "Add a step", detail: "checklist step on focused task", terms: "subtask checklist child item todo" },
    { id: "edit", group: "Write", keys: ["i"], title: "Edit or remove line", detail: "empty line removes", terms: "delete remove rename change update drop" },
    { id: "undo", group: "Write", keys: ["u"], title: "Undo", detail: "reverse last task change", terms: "revert back cancel" },
    { id: "redo", group: "Write", keys: ["U"], title: "Redo", detail: "reapply undone change", terms: "again forward" },
    { id: "down", group: "Move", keys: ["j", "↓"], title: "Move down", detail: "next row", terms: "next cursor" },
    { id: "up", group: "Move", keys: ["k", "↑"], title: "Move up", detail: "previous row", terms: "prev previous cursor" },
    { id: "home", group: "Move", keys: ["g"], title: "Go to Today", detail: "jump to Today or leave day view", terms: "top start today home" },
    { id: "maybe", group: "Move", keys: ["m"], title: "Go to Maybe", detail: "jump to Maybe pool", terms: "someday backlog later" },
    { id: "back", group: "Move", keys: ["["], title: "Previous place or day", detail: "previous section or day", terms: "prev section calendar" },
    { id: "on", group: "Move", keys: ["]"], title: "Next place or day", detail: "next section or day", terms: "next section calendar" },
    { id: "open", group: "Move", keys: ["l", "→"], title: "Open steps", detail: "expand focused task's steps", terms: "expand unfold subtask checklist" },
    { id: "shut", group: "Move", keys: ["h", "←"], title: "Close steps", detail: "collapse focused task's steps", terms: "collapse fold subtask checklist" },
    { id: "find", group: "See", keys: ["/"], title: "Find", detail: "words, #tags, * golden, or task number", terms: "search filter tag lookup golden" },
    { id: "settings", group: "See", keys: ["."], title: "Settings", detail: "dials and palette (Nord / Gruvbox)", terms: "preferences theme palette nord gruvbox dial days" },
    { id: "log", group: "See", keys: ["L"], title: "Audit log", detail: "full change history", terms: "history changes audit activity" },
  ];

  const SYNTAX_PARTS = [
    { id: "text", token: "Renew the passport", role: "task", cls: "syn-text" },
    { id: "tag", token: "#personal", role: "tag", cls: "syn-tag" },
    { id: "hard", token: ">12 mar", role: "deadline", cls: "syn-hard" },
    { id: "every", token: "every year", role: "repeat", cls: "syn-every" },
  ];

  const SYNTAX_NOTES = [
    { id: "prefix", head: "PREFIX", body: "- text adds a step · x text logs done today", onlyNew: true },
    { id: "place", head: "PLACE", body: "default is Maybe · add >today to put straight into Today" },
    { id: "days", head: "DATES", body: "today · tomorrow · fri · +3 · 2w · 12 jan · 20260315 · eom" },
    { id: "repeat", head: "REPEAT", body: "every day · every week · every 2 weeks · every fri · every month on the 15th · every year" },
  ];

  let cursor = null;       // 't:<taskId>' or 's:<taskId>:<stepId>'
  let mode = null;         // { kind, key, taskId, stepId, label, was, span }
  let cmdIdx = -1;         // selected command index in `>` keys mode
  let find = "";           // active search text
  let pick = "";           // selected calendar ISO day or ''
  let span = 0;            // calendar week offset
  let ghost = null;        // half-typed due ISO date on calendar
  let lastAdded = null;    // most recently added task id (for '- step')
  let findTimer = 0;
  let toastTimer = 0;
  const openSteps = new Set();

  // Sequential write queue so keypresses never wait for the server
  const queue = [];
  let working = false;

  function desk() { return $("desk"); }
  function stream() { return $("stream"); }
  function cal() { return $("cal"); }
  function toast() { return $("toast"); }

  function meta() {
    const d = desk();
    return {
      today: d.dataset.today,
      life: Number(d.dataset.life || 7),
      soon: Number(d.dataset.soon || 7),
      full: Number(d.dataset.full || 5),
      tags: (d.dataset.tags || "").split(/\s+/).filter(Boolean),
    };
  }

  function rows() {
    const s = stream();
    if (!s) return [];
    return Array.from(s.querySelectorAll("[data-key]")).filter((r) => {
      if (r.closest("[hidden]")) return false;
      if (r.hidden) return false;
      return true;
    });
  }

  function rowOf(key) {
    if (!key) return null;
    const s = stream();
    const r = s && s.querySelector(`[data-key="${CSS.escape(key)}"]`);
    if (!r || r.hidden || r.closest("[hidden]")) return null;
    return r;
  }

  function current() {
    const r = rowOf(cursor);
    if (!r) return null;
    const key = r.dataset.key;
    if (key.startsWith("s:")) {
      const taskRow = stream().querySelector(`[data-key="t:${CSS.escape(r.dataset.taskId)}"]`);
      return {
        row: r,
        taskRow,
        taskId: r.dataset.taskId,
        stepId: r.dataset.stepId,
        isStep: true,
        isDone: r.dataset.done === "1",
        text: r.dataset.text || "",
        num: taskRow ? taskRow.dataset.num : "",
        taskText: taskRow ? taskRow.dataset.text : "",
      };
    }
    return {
      row: r,
      taskRow: r,
      taskId: r.dataset.id,
      stepId: null,
      isStep: false,
      isDone: r.dataset.done === "1",
      text: r.dataset.text || "",
      line: r.dataset.line || "",
      num: r.dataset.num || "",
      taskText: r.dataset.text || "",
      place: r.dataset.place || "",
      age: Number(r.dataset.age || 0),
    };
  }

  // ------------------------------------------------------------------ lighting & calendar fill

  let lighting = 0;
  function light() {
    lighting = 0;
    const st = stream();
    if (!st) return;
    const pageScroll = getComputedStyle(st).overflowY === "visible";
    const box = pageScroll ? document.scrollingElement : st;
    const high = pageScroll ? window.innerHeight : st.clientHeight;
    const at = box.scrollTop;
    const most = box.scrollHeight - high;
    const edge = pageScroll ? 0 : st.getBoundingClientRect().top;
    for (const place of st.querySelectorAll(".daybook > .place:not(.place-today)")) {
      const top = place.getBoundingClientRect().top - edge + at;
      const from = Math.max(0, top - 0.85 * high);
      const to = Math.min(Math.max(top - 0.3 * high, from + 0.25 * high), most);
      const lit = to <= from ? 1 : Math.min(Math.max((at - from) / (to - from), 0), 1);
      place.style.setProperty("--lit", lit.toFixed(3));
    }
  }
  function lightSoon() { if (!lighting) lighting = requestAnimationFrame(light); }

  function paintCal() {
    const c = cal();
    if (c) {
      for (const bar of c.querySelectorAll(".fill i[data-grow]")) {
        bar.style.flexGrow = bar.dataset.grow || "0";
      }
      markCal();
    }
    for (const fillEl of document.querySelectorAll(".mini-progress > span[data-pct]")) {
      fillEl.style.width = `${fillEl.dataset.pct || 0}%`;
    }
  }

  function markCal() {
    const c = cal();
    if (!c) return;
    for (const cell of c.querySelectorAll("[data-pick]")) {
      cell.classList.toggle("ghost", Boolean(ghost && cell.dataset.pick === ghost));
    }
  }

  function applyOpenSteps() {
    const st = stream();
    if (!st) return;
    for (const li of st.querySelectorAll("li.task")) {
      const id = li.dataset.taskId;
      const ol = li.querySelector("ol.steps");
      if (!ol) continue;
      const hero = li.classList.contains("first");
      const show = hero || openSteps.has(id);
      ol.hidden = !show;
      const fold = li.querySelector(".fold");
      if (fold) fold.setAttribute("aria-expanded", String(show));
    }
  }

  // ------------------------------------------------------------------ cursor & movement

  function syncMobileDock() {
    const dock = $("mobile-dock");
    if (!dock) return;
    const c = current();
    const openTask = Boolean(c && !c.isStep && !c.isDone);
    const placeBtn = dock.querySelector("[data-dock-place]");
    if (placeBtn) {
      const inToday = Boolean(openTask && c.place === "today");
      placeBtn.dataset.do = inToday ? "park" : "today";
      placeBtn.textContent = inToday ? "Maybe" : "Today";
      placeBtn.disabled = !openTask;
    }
    const goldBtn = dock.querySelector("[data-dock-golden]");
    if (goldBtn) {
      const isGold = Boolean(openTask && c.row.dataset.golden === "1");
      goldBtn.classList.toggle("is-active", isGold);
      goldBtn.disabled = !openTask;
    }
    for (const btn of dock.querySelectorAll('[data-do="due"], [data-do="step"]')) {
      btn.disabled = !openTask;
    }
    const editBtn = dock.querySelector('[data-do="edit"]');
    if (editBtn) editBtn.disabled = !c;
  }

  function setCursor(key, scroll) {
    cursor = key;
    const st = stream();
    if (st) {
      for (const r of st.querySelectorAll(".focus")) r.classList.remove("focus");
    }
    const r = rowOf(key);
    if (r) {
      r.classList.add("focus");
      if (scroll) r.scrollIntoView({ block: "nearest" });
    }
    syncMobileDock();
  }

  function ensureCursor(preferredIndex, scroll) {
    const all = rows();
    if (cursor && rowOf(cursor)) {
      setCursor(cursor, scroll);
      return;
    }
    if (typeof preferredIndex === "number" && preferredIndex >= 0 && all.length) {
      const clamped = Math.min(preferredIndex, all.length - 1);
      setCursor(all[clamped].dataset.key, scroll);
      return;
    }
    setCursor(all.length ? all[0].dataset.key : null, scroll);
  }

  function go(delta) {
    const all = rows();
    if (!all.length) return;
    const i = all.findIndex((r) => r.dataset.key === cursor);
    const next = i < 0 ? 0 : Math.min(Math.max(i + delta, 0), all.length - 1);
    setCursor(all[next].dataset.key, true);
  }

  function hop(dir) {
    const st = stream();
    const sections = Array.from(st.querySelectorAll("section")).filter((s) =>
      Array.from(s.querySelectorAll("[data-key]")).some((r) => !r.hidden && !r.closest("[hidden]"))
    );
    if (!sections.length) return;
    const here = sections.findIndex((s) => s.querySelector(".focus"));
    const idx = here < 0 ? 0 : Math.min(Math.max(here + dir, 0), sections.length - 1);
    const target = sections[idx];
    const first = Array.from(target.querySelectorAll("[data-key]")).find(
      (r) => !r.hidden && !r.closest("[hidden]")
    );
    if (first) setCursor(first.dataset.key, false);
    target.scrollIntoView({ block: "start" });
  }

  function goToSection(id) {
    const section = $(id);
    const first = section && Array.from(section.querySelectorAll("[data-key]")).find(
      (r) => !r.hidden && !r.closest("[hidden]")
    );
    if (!first) return showToast(id === "maybe" ? "Nothing in maybe." : "Nothing there.");
    setCursor(first.dataset.key, false);
    section.scrollIntoView({ block: "start" });
  }

  function jumpTo(key) {
    if (pick && !rowOf(key)) {
      pick = "";
      refreshDesk({ jump: key });
      return;
    }
    const r = rowOf(key);
    if (!r) return;
    setCursor(key, false);
    r.scrollIntoView({ block: "center" });
  }

  // ------------------------------------------------------------------ toast

  function showToast(text, canUndo) {
    const box = toast();
    if (!box) return;
    if (!text) {
      box.hidden = true;
      return;
    }
    const undoBtn = canUndo
      ? el(
          "button",
          { type: "button", class: "btn", "data-variant": "ghost", "data-size": "xs", "data-do": "undo" },
          el("kbd", { class: "kbd", text: "u" }),
          " undo"
        )
      : null;
    fill(box, el("span", { text }), undoBtn);
    box.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { box.hidden = true; }, 7000);
  }

  function syncToastFromSeed() {
    const seed = $("toast-seed");
    const item = seed && seed.querySelector("[data-msg]");
    if (item && item.dataset.msg) {
      showToast(item.dataset.msg, item.dataset.undo === "1");
    }
  }

  // ------------------------------------------------------------------ server sync & write queue

  function contextParams(extra) {
    const p = new URLSearchParams(extra || {});
    if (pick) p.set("pick", pick);
    if (span) p.set("span", String(span));
    if (find) p.set("q", find);
    return p;
  }

  function swapDesk(html, opts) {
    const st = stream();
    const prevScroll = st ? st.scrollTop : 0;
    const prevRows = rows();
    const prevIdx = prevRows.findIndex((r) => r.dataset.key === cursor);

    const parsed = new DOMParser().parseFromString(html, "text/html");
    const freshDesk = parsed.getElementById("desk");
    if (!freshDesk) {
      // Full error page or unexpected HTML: show it whole.
      document.body.innerHTML = parsed.body.innerHTML;
      return;
    }
    const curDesk = desk();
    curDesk.replaceWith(freshDesk);

    const freshToast = parsed.getElementById("toast");
    if (freshToast && toast()) {
      const seed = freshDesk.querySelector("#toast-seed [data-msg]");
      if (seed && seed.dataset.msg) showToast(seed.dataset.msg, seed.dataset.undo === "1");
    }

    pick = freshDesk.dataset.pick || "";
    span = Number(freshDesk.dataset.span || 0);
    if (freshDesk.dataset.palette) {
      applyPalette(freshDesk.dataset.palette);
    }
    applyOpenSteps();
    paintCal();
    if (find && !opts?.serverFiltered) applyLocalFilter(find);

    const newStream = stream();
    if (newStream) {
      newStream.addEventListener("scroll", lightSoon, { passive: true });
      newStream.addEventListener("dblclick", onStreamDblClick);
      if (opts?.resetScroll) newStream.scrollTop = 0;
      else newStream.scrollTop = prevScroll;
    }

    if (opts?.jump) {
      const target = rowOf(opts.jump);
      if (target) {
        setCursor(opts.jump, false);
        target.scrollIntoView({ block: "center" });
      } else {
        ensureCursor(0, false);
      }
    } else if (opts?.stay) {
      ensureCursor(prevIdx >= 0 ? prevIdx : 0, false);
    } else {
      ensureCursor(prevIdx >= 0 ? prevIdx : 0, false);
    }

    if (mode && mode.kind === "find") {
      drawSay(findReading());
    }
    light();
    if (unansweredBox) unansweredBox.hidden = true;
  }

  async function refreshDesk(opts) {
    try {
      const body = contextParams();
      const resp = await fetch("/find", {
        method: "POST",
        body,
        headers: { Prefer: "return=representation" },
        signal: AbortSignal.timeout(PATIENCE),
      });
      noteBoot(resp);
      if (!resp.ok) throw new Error("status " + resp.status);
      swapDesk(await resp.text(), { ...(opts || {}), serverFiltered: true });
    } catch {
      if (unansweredBox) unansweredBox.hidden = false;
      clearTimeout(bootRetryTimer);
      bootRetryTimer = setTimeout(() => checkBoot(true, false), 1500);
    }
  }

  function enqueue(url, params, opts) {
    const body = contextParams(params);
    queue.push({ url, body, opts: opts || {} });
    document.documentElement.classList.add("sending");
    drain();
  }

  async function drain() {
    if (working) return;
    working = true;
    try {
      while (queue.length) {
        const item = queue[0];
        const prefer = queue.length > 1 ? "return=minimal" : "return=representation";
        const resp = await fetch(item.url, {
          method: "POST",
          body: item.body,
          headers: { Prefer: prefer },
          keepalive: true,
          signal: AbortSignal.timeout(PATIENCE),
        });
        noteBoot(resp);
        if (resp.status !== 204 && !resp.ok) {
          const text = await resp.text();
          queue.length = 0;
          const parsed = new DOMParser().parseFromString(text, "text/html");
          document.body.innerHTML = parsed.body.innerHTML;
          break;
        }
        queue.shift();
        if (resp.status === 200) {
          const html = await resp.text();
          if (!queue.length) {
            swapDesk(html, { ...item.opts, serverFiltered: true });
            if (item.opts.afterAdd) {
              // Capture newly added task id if server created one
              const allTaskRows = Array.from(stream().querySelectorAll("[data-row]"));
              let newest = null;
              let maxNum = -1;
              for (const r of allTaskRows) {
                const n = Number(r.dataset.num || 0);
                if (n > maxNum) { maxNum = n; newest = r.dataset.id; }
              }
              if (newest) lastAdded = newest;
            }
          }
        }
      }
    } catch {
      queue.length = 0;
      if (unansweredBox) unansweredBox.hidden = false;
      clearTimeout(bootRetryTimer);
      bootRetryTimer = setTimeout(() => checkBoot(true, false), 1500);
      // Restore server truth if possible on next reload; unhide any optimistically hidden rows
      for (const r of document.querySelectorAll("[data-key][hidden]")) r.hidden = false;
    } finally {
      working = false;
      document.documentElement.classList.toggle("sending", queue.length > 0);
    }
  }

  window.addEventListener("beforeunload", (e) => {
    if (queue.length) e.preventDefault();
  });

  // ------------------------------------------------------------------ live search

  function readFind(value) {
    const out = { words: [], tags: [], golden: false };
    for (const w of value.toLowerCase().split(/\s+/).filter(Boolean)) {
      if (w === "*" || w === "golden") out.golden = true;
      else if (w[0] !== "#") out.words.push(w);
      else if (w.length > 1) out.tags.push(w.slice(1));
    }
    return out;
  }

  function matchesNode(node, ask) {
    if (ask.golden && node.dataset.golden !== "1") return false;
    const tags = (node.dataset.tags || "").split(/\s+/).filter(Boolean);
    const num = node.dataset.num || "";
    const hay = node.dataset.search || "";
    if (!ask.tags.every((part) => tags.some((t) => t.startsWith(part)))) return false;
    return ask.words.every((w) => hay.includes(w) || num === w);
  }

  function applyLocalFilter(value) {
    const ask = readFind(value);
    const st = stream();
    if (!st) return 0;
    const active = Boolean(ask.words.length || ask.tags.length || ask.golden);
    const sheetEl = st.querySelector(".daybook");
    if (sheetEl) sheetEl.classList.toggle("finding", active);
    let shown = 0;
    for (const li of st.querySelectorAll("li.task")) {
      const ok = !active || matchesNode(li, ask);
      li.hidden = !ok;
      if (ok) shown++;
    }
    for (const b of document.querySelectorAll(".up-item")) {
      const li = b.closest("li");
      if (li) li.hidden = active && !matchesNode(b, ask);
    }
    ensureCursor(0, false);
    light();
    return shown;
  }

  function findTagsFromQuery() {
    const ask = readFind(find);
    const all = meta().tags;
    const out = [];
    for (const part of ask.tags) {
      const fits = all.includes(part) ? [part] : all.filter((t) => t.startsWith(part));
      if (fits.length === 1 && !out.includes(fits[0])) out.push(fits[0]);
    }
    return out;
  }

  function findReading() {
    const ask = readFind(find);
    const all = meta().tags;
    if (!ask.tags.length && !ask.words.length && !ask.golden) {
      return [
        ["Words, #tags, * for golden tickets, or a task number:", "quiet"],
        ["* golden", "chip"],
        ...all.map((t) => ["#" + t, "chip"]),
      ];
    }
    const out = [];
    if (ask.golden) out.push(["★ golden tickets", "chip"]);
    for (const part of ask.tags) {
      const fits = all.filter((t) => t.startsWith(part));
      out.push(fits.length ? [fits.map((t) => "#" + t).join(" or "), "chip"] : [`No tag starts with #${part}.`, "bad"]);
    }
    for (const w of ask.words) out.push([`\u201c${w}\u201d`, "chip"]);
    const visible = Array.from(stream().querySelectorAll("li.task")).filter((li) => !li.hidden).length;
    out.push([plural(visible, "line"), "quiet"], ["Enter keeps it. Esc goes back.", "quiet"]);
    return out;
  }

  function narrow(value, immediateServer) {
    find = value.trim();
    applyLocalFilter(find);
    if (mode && mode.kind === "find") drawSay(findReading());
    clearTimeout(findTimer);
    if (immediateServer) {
      refreshDesk();
    } else {
      findTimer = setTimeout(() => { refreshDesk(); }, 180);
    }
  }

  function toggleTagFilter(tag) {
    const words = find.split(/\s+/).filter(Boolean);
    const mine = "#" + tag;
    const next = words.includes(mine) ? words.filter((w) => w !== mine) : [...words, mine];
    const q = next.join(" ");
    if (!mode) sayBox.value = q;
    narrow(q, true);
  }

  // ------------------------------------------------------------------ the centred bar

  function readingOf(value, isNew) {
    const v = value.trim();
    const now = meta().today;
    ghost = null;
    if (!v) {
      return isNew
        ? [["Goes to Maybe. Add >today for Today, or >date for a deadline.", "quiet"]]
        : [["An empty line removes the task.", "bad"]];
    }
    if (isNew && /^-\s+\S/.test(v)) {
      const targetRow = (lastAdded && stream().querySelector(`[data-key="t:${CSS.escape(lastAdded)}"]`))
        || (current() && current().taskRow);
      return targetRow
        ? [["a step of", "quiet"], [`${targetRow.dataset.num} ${targetRow.dataset.text}`, "chip"]]
        : [["There is no task to give a step to.", "bad"]];
    }
    const logged = isNew && /^x\s+\S/i.test(v);
    const r = readLine(logged ? v.replace(/^x\s+/i, "") : v, now);
    if (!logged && r.deadline) ghost = r.deadline;
    const arrived = Boolean(r.deadline && r.deadline <= now);
    const inToday = !logged && (r.inToday || arrived);
    const placeChip = logged ? "done today" : inToday ? "today" : "maybe";
    const shownTags = r.tags.length ? r.tags : isNew ? findTagsFromQuery() : [];
    const dlLabel = r.deadline
      ? (diffDays(r.deadline, now) < 0
        ? `deadline passed ${sayIn(r.deadline, now)}`
        : `deadline ${sayDay(r.deadline, now)}`)
      : null;
    return [
      r.text ? [placeChip, "chip"] : [isNew ? "A line needs some words." : "An empty line removes the task.", "bad"],
      dlLabel ? [dlLabel, diffDays(r.deadline, now) <= meta().soon ? "chip red" : "chip"] : null,
      r.every ? [sayEvery(r.every), "chip"] : null,
      ...shownTags.map((tag) => ["#" + tag, "chip"]),
      ...r.unread.map((u) => [`did not read ${u}`, "bad"]),
    ].filter(Boolean);
  }

  function drawLiveHints() {
    if (!sayLiveHints) return;
    const isTaskLine = mode && (mode.kind === "new" || (mode.kind === "edit" && !mode.stepId));
    if (!isTaskLine) {
      sayLiveHints.hidden = true;
      return;
    }
    const isNew = mode.kind === "new";
    const raw = sayBox.value;
    const trimmed = raw.trim();
    const now = meta().today;

    const chip = (insert, label, replace) =>
      el("button", {
        type: "button",
        class: "hint-chip",
        "data-insert": insert,
        "data-replace": replace || null,
        text: label || insert,
      });

    // Contextual hints while actively typing a token before the cursor
    const pos = document.activeElement === sayBox && sayBox.selectionStart != null ? sayBox.selectionStart : raw.length;
    const before = raw.slice(0, pos);
    let m;
    if ((m = /(?:^|\s)[>!]([^\s]*)$/.exec(before)) && !readWhen(m[1], now)) {
      const prefix = `${before.slice(before.length - m[1].length - 1)}`;
      fill(
        sayLiveHints,
        el("span", { text: "date / place:" }),
        ...["today", "tomorrow", "fri", "+3", "2w", "12 jan", "eom", "maybe"].map((d) =>
          chip(`>${d}`, d, prefix)
        )
      );
      sayLiveHints.hidden = false;
      return;
    }
    if ((m = /(?:^|\s)#([\p{L}\p{N}_-]*)$/u.exec(before))) {
      const part = m[1].toLowerCase();
      const exact = part && meta().tags.some((t) => t.toLowerCase() === part);
      const matches = exact ? [] : meta().tags.filter((t) => !part || t.toLowerCase().startsWith(part));
      if (matches.length) {
        const prefix = `#${m[1]}`;
        fill(
          sayLiveHints,
          el("span", { text: "tags:" }),
          ...matches.slice(0, 8).map((t) => chip(`#${t}`, `#${t}`, prefix))
        );
        sayLiveHints.hidden = false;
        return;
      }
    }
    if (/(?:^|\s)every(?:\s+[^\s>!]*)?$/i.test(before)) {
      const rCheck = readLine(trimmed, now);
      if (!rCheck.every) {
        const prefix = /(?:^|\s)(every(?:\s+[^\s>!]*)?)$/i.exec(before)[1];
        fill(
          sayLiveHints,
          el("span", { text: "repeat:" }),
          ...["every day", "every week", "every 2 weeks", "every fri", "every month on the 15th", "every year"].map((p) =>
            chip(p, p, prefix)
          )
        );
        sayLiveHints.hidden = false;
        return;
      }
    }

    if (isNew && /^-\s/.test(trimmed)) {
      sayLiveHints.hidden = true;
      return;
    }

    const r = trimmed
      ? readLine(isNew ? trimmed.replace(/^x\s+/i, "") : trimmed, now)
      : { deadline: null, inToday: false, maybe: false, every: null, tags: [] };
    const chips = [];
    if (!r.inToday && !(r.deadline && r.deadline <= now)) chips.push(chip(">today"));
    if (!r.deadline) chips.push(chip(">fri"));
    if (!r.every) chips.push(chip("every week"));
    const unusedTags = meta().tags.filter((t) => !r.tags.includes(t));
    if (unusedTags.length) {
      for (const t of unusedTags.slice(0, 3)) chips.push(chip(`#${t}`));
    } else {
      chips.push(chip("#tag"));
    }
    if (isNew && !trimmed) {
      chips.push(chip("- ", "- step"), chip("x ", "x done"));
    }

    const tail = isNew ? "Enter adds" : "Enter saves \u00b7 empty removes";
    fill(
      sayLiveHints,
      el("span", { text: isNew && !trimmed ? "Try:" : "Add:" }),
      ...chips,
      el("span", { class: "hint-gap" }),
      el("span", { text: tail })
    );
    sayLiveHints.hidden = false;
  }

  function insertHintToken(token, replacePrefix) {
    if (!mode) return;
    const raw = sayBox.value;
    const pos = document.activeElement === sayBox && sayBox.selectionStart != null ? sayBox.selectionStart : raw.length;
    const before = raw.slice(0, pos);
    const after = raw.slice(pos);
    let next;
    let nextPos;
    if (replacePrefix && before.endsWith(replacePrefix)) {
      const head = before.slice(0, before.length - replacePrefix.length) + token;
      const pad = token.endsWith(" ") || after.startsWith(" ") ? "" : " ";
      next = head + pad + after;
      nextPos = head.length + pad.length;
    } else if (!raw.trim()) {
      const pad = token.endsWith(" ") ? "" : " ";
      next = token + pad;
      nextPos = next.length;
    } else {
      const pad = token.endsWith(" ") ? "" : " ";
      next = raw.replace(/\s+$/, "") + " " + token + pad;
      nextPos = next.length;
    }
    sayBox.value = next;
    sayBox.focus();
    sayBox.setSelectionRange(nextPos, nextPos);
    drawSay(readNow());
    markCal();
  }

  function readDue(value) {
    const now = meta().today;
    let v = value.trim();
    if (v.endsWith("!")) v = v.slice(0, -1).trim();
    let when = null;
    if (/^(today|tod|now)$/i.test(v)) when = { day: now, every: null, maybe: false, clear: false };
    else if (v) when = readWhen(v, now);
    ghost = when ? when.day : null;
    if (!v) return [[HINT.due, "quiet"]];
    if (!when) return [[`Not a day yet: ${v}`, "quiet"]];
    if (when.maybe) return [["maybe", "chip"], ["moves out of Today (keeps any deadline).", "quiet"]];
    if (when.clear) return [["no deadline", "chip"], ["removes the deadline from this task.", "quiet"]];
    const there = Array.from(stream().querySelectorAll('[data-row][data-done="0"]'))
      .filter((r) => r.dataset.due === when.day && r.dataset.id !== mode?.taskId).length;
    return [
      [`deadline ${sayLong(when.day)}`, diffDays(when.day, now) <= meta().soon ? "chip red" : "chip"],
      [sayIn(when.day, now), "quiet"],
      [there ? `${there} already due then` : "nothing else due then", "quiet"],
      when.every ? [sayEvery(when.every), "chip"] : null,
    ].filter(Boolean);
  }

  function cmdQuery() {
    return sayBox.value.replace(/^>\s*/, "").trim();
  }

  function matchCommands(raw) {
    const q = raw.trim();
    const low = q.toLowerCase();
    const tokens = low.split(/\s+/).filter(Boolean);
    if (!tokens.length) return COMMANDS;
    const scored = [];
    for (let i = 0; i < COMMANDS.length; i++) {
      const cmd = COMMANDS[i];
      const exactKey = q.length === 1 && cmd.keys.includes(q);
      const hay = `${cmd.title} ${cmd.detail} ${cmd.group} ${cmd.terms} ${cmd.keys.join(" ")}`.toLowerCase();
      if (!exactKey && !tokens.every((t) => hay.includes(t))) continue;
      let score = 20;
      if (exactKey) score = 100;
      else if (cmd.title.toLowerCase().startsWith(low)) score = 80;
      else if (cmd.title.toLowerCase().includes(low)) score = 60;
      else if (cmd.keys.some((k) => k.toLowerCase() === low)) score = 50;
      scored.push({ cmd, score, i });
    }
    scored.sort((a, b) => b.score - a.score || a.i - b.i);
    return scored.map((s) => s.cmd);
  }

  function activeSyntaxFocus() {
    if (!mode) return null;
    const isNew = mode.kind === "new";
    const raw = sayBox.value;
    const trimmed = raw.trim();
    const now = meta().today;
    const pos = document.activeElement === sayBox && sayBox.selectionStart != null ? sayBox.selectionStart : raw.length;
    const before = raw.slice(0, pos);
    let m;
    if ((m = /(?:^|\s)[>!]([^\s]*)$/.exec(before)) && !readWhen(m[1], now)) return { part: "hard", note: "days" };
    if ((m = /(?:^|\s)#([\p{L}\p{N}_-]*)$/u.exec(before))) {
      const part = m[1].toLowerCase();
      if (!part || !meta().tags.some((t) => t.toLowerCase() === part)) return { part: "tag", note: null };
    }
    if (/(?:^|\s)every(?:\s+[^\s>!]*)?$/i.test(before) && !readLine(trimmed, now).every) {
      return { part: "every", note: "repeat" };
    }
    if (isNew && /^(?:-\s|x\s)/i.test(trimmed)) return { part: null, note: "prefix" };
    return null;
  }

  function drawSyntaxBox() {
    if (!saySyntax) return;
    const isTaskLine = mode && (mode.kind === "new" || (mode.kind === "edit" && !mode.stepId));
    if (!isTaskLine) {
      saySyntax.hidden = true;
      return;
    }
    const isNew = mode.kind === "new";
    const focus = activeSyntaxFocus();
    const lineNodes = SYNTAX_PARTS.map((p) => {
      const cls = ["syn-part", p.cls];
      if (focus) cls.push(focus.part === p.id ? "match" : "dim");
      return el(
        "div",
        { class: cls.join(" ") },
        el("span", { class: "syn-tok", text: p.token }),
        el("span", { class: "syn-role", text: p.role })
      );
    });
    const visibleNotes = SYNTAX_NOTES.filter((n) => isNew || !n.onlyNew);
    const noteNodes = visibleNotes.map((n) => {
      const cls = ["syn-note"];
      if (focus) cls.push(focus.note === n.id ? "match" : "dim");
      return el(
        "div",
        { class: cls.join(" ") },
        el("span", { class: "syn-label", text: n.head }),
        el("span", { text: n.body })
      );
    });
    const synopsis = isNew
      ? "[x | -] <text> [#tag ...] [>date | >today] [every <rule>]"
      : "<text> [#tag ...] [>date | >today] [every <rule>]";

    fill(
      saySyntax,
      el(
        "div",
        { class: "syn-box", "data-syntax": "1" },
        el(
          "div",
          { class: "syn-synopsis" },
          el("span", { class: "syn-label", text: "LINE SYNTAX" }),
          el("code", { text: synopsis })
        ),
        el("div", { class: "syn-line" }, ...lineNodes),
        el("div", { class: "syn-notes" }, ...noteNodes)
      )
    );
    saySyntax.hidden = false;
  }

  function runCommand(cmd) {
    if (!cmd) return;
    const fn = act[cmd.id];
    leaveBar();
    if (fn) fn();
  }

  function drawKeysPanel() {
    const raw = cmdQuery();
    const list = matchCommands(raw);
    if (cmdIdx >= list.length) cmdIdx = list.length ? list.length - 1 : -1;
    const filtering = raw.length > 0;

    const listEl = list.length
      ? el(
          "div",
          { class: filtering ? "cmd-list" : "cmd-list two-col", role: "listbox", "aria-label": "Shortcuts and commands" },
          ...list.map((cmd, idx) => {
            const active = idx === cmdIdx;
            return el(
              "button",
              {
                type: "button",
                class: active ? "cmd-row active" : "cmd-row",
                role: "option",
                "aria-selected": String(active),
                "data-cmd": cmd.id,
              },
              el(
                "span",
                { class: "cmd-main" },
                el("span", { class: "cmd-title", text: cmd.title }),
                el("span", { class: "cmd-detail", text: cmd.detail })
              ),
              el(
                "span",
                { class: "cmd-keys" },
                ...cmd.keys.map((k) => el("kbd", { class: "kbd", text: k })),
                active ? el("span", { class: "cmd-run", text: "Enter \u21b5" }) : null
              )
            );
          })
        )
      : el("div", { class: "cmd-empty", text: `No shortcut matches \u201c${raw}\u201d.` });

    sayReads.classList.add("cmd-view");
    fill(sayReads, listEl);
    const activeRow = sayReads.querySelector(".cmd-row.active");
    if (activeRow) activeRow.scrollIntoView({ block: "nearest" });
  }

  function readNow() {
    if (!mode) return [];
    const v = sayBox.value;
    if (mode.kind === "keys") return [];
    if (mode.kind === "new") return readingOf(v, true);
    if (mode.kind === "find") return findReading();
    if (mode.kind === "due") return readDue(v);
    if (mode.kind === "step") return [[HINT.step, "quiet"]];
    return mode.stepId ? [[HINT.stepEdit, "quiet"]] : readingOf(v, false);
  }

  function drawSay(reading) {
    if (!mode) return;
    const tab = (kind, key, word) =>
      el(
        "button",
        {
          type: "button",
          class: "btn",
          "data-variant": mode.kind === kind ? "primary" : "ghost",
          "data-size": "xs",
          "data-say": kind,
          "aria-pressed": String(mode.kind === kind),
        },
        el("kbd", { class: "kbd", text: key }),
        " " + word
      );
    const tail =
      mode.kind === "keys"
        ? [
            el("span", { class: "badge", "data-variant": "secondary", text: "> commands" }),
            el("span", { class: "quiet", text: "\u2191\u2193 pick \u00b7 Enter runs" }),
          ]
        : [el("span", { class: "quiet", text: "Tab switches \u00b7 > commands" })];
    fill(
      sayHead,
      mode.taskId
        ? el("span", { class: "about", text: `${mode.stepId ? "Edit a step of" : TITLE[mode.kind]} \u00b7 ${mode.label}` })
        : [tab("new", "n", "new line"), tab("find", "/", "find"), ...tail],
      el("span", { class: "gap" }),
      el(
        "button",
        {
          type: "button",
          class: "btn",
          "data-variant": "ghost",
          "data-size": "sm",
          "data-say-close": "1",
        },
        el("kbd", { class: "kbd", text: "Esc" }),
        " close"
      )
    );
    if (mode.kind === "keys") {
      if (sayLiveHints) sayLiveHints.hidden = true;
      if (saySyntax) saySyntax.hidden = true;
      drawKeysPanel();
      return;
    }
    sayReads.classList.remove("cmd-view");
    fill(
      sayReads,
      (reading || []).map(([text, kind]) => {
        if (kind === "chip red") return el("span", { class: "badge", "data-variant": "destructive", text });
        if (kind === "chip") return el("span", { class: "badge", "data-variant": "secondary", text });
        return el("span", { class: kind || "quiet", text });
      })
    );
    drawLiveHints();
    drawSyntaxBox();
  }

  function startBar(kind, value) {
    const own = kind === "new" || kind === "find" || kind === "keys";
    const c = current();
    if (!own) {
      if (!c) return;
      if (kind !== "edit" && c.isStep) {
        return showToast(kind === "due" ? "A step has no day of its own. Its task has." : "A step has no steps of its own.");
      }
      if (kind !== "edit" && c.isDone) return showToast("That one is done. d reopens it.");
    }
    mode = {
      kind,
      key: own ? null : cursor,
      taskId: own ? null : c.taskId,
      stepId: own ? null : kind === "edit" ? c.stepId : null,
      label: own ? "" : `${c.num} ${c.taskText}`,
      was: find,
      span,
    };
    ghost = null;
    cmdIdx = -1;
    if (kind === "step") {
      openSteps.add(c.taskId);
      applyOpenSteps();
    }
    sayBox.value =
      value !== undefined
        ? value
        : kind === "find"
          ? find
          : kind === "keys"
            ? ">"
            : kind === "edit"
              ? c.isStep ? c.text : c.line
              : "";
    if (kind === "keys" && cmdQuery()) cmdIdx = 0;
    sayBox.placeholder = PLACEHOLDER[kind];
    sayPanel.hidden = false;
    sayBar.classList.add("on");
    sayBox.focus();
    const end = kind === "edit" && !c.isStep ? c.text.length : sayBox.value.length;
    sayBox.setSelectionRange(kind === "find" ? 0 : end, end);
    drawSay(readNow());
    if (kind === "due" || kind === "new" || kind === "edit") markCal();
  }

  function swapBar(kind) {
    if (!mode || mode.taskId || mode.kind === kind) return sayBox.focus();
    const words = mode.kind === "keys" ? sayBox.value.replace(/^>\s*/, "") : sayBox.value;
    if (mode.kind === "find") {
      const was = mode.was;
      mode = null;
      narrow(was, true);
    }
    startBar(kind, words);
    if (kind === "find") narrow(words, false);
  }

  function leaveBar() {
    mode = null;
    ghost = null;
    cmdIdx = -1;
    markCal();
    sayReads.classList.remove("cmd-view");
    if (sayLiveHints) sayLiveHints.hidden = true;
    if (saySyntax) saySyntax.hidden = true;
    sayPanel.hidden = true;
    sayBar.classList.remove("on");
    sayBox.placeholder = IDLE;
    sayBox.value = find;
    sayBox.blur();
  }

  function shutBar() {
    if (!mode) return;
    const { kind, was } = mode;
    leaveBar();
    if (kind === "find" && find !== was) narrow(was, true);
  }

  function submitBar() {
    if (!mode) return;
    const v = sayBox.value;
    if (mode.kind === "keys") {
      const list = matchCommands(cmdQuery());
      if (cmdIdx >= 0 && list[cmdIdx]) runCommand(list[cmdIdx]);
      return;
    }
    if (mode.kind === "find") {
      clearTimeout(findTimer);
      const q = v.trim();
      find = q;
      leaveBar();
      refreshDesk();
      return;
    }
    if (mode.kind === "new") {
      const trimmed = v.trim();
      if (!trimmed) return;
      const ctxId = (lastAdded && stream().querySelector(`[data-key="t:${CSS.escape(lastAdded)}"]`))
        ? lastAdded
        : (current() && current().taskId) || "";
      if (/^-\s+\S/.test(trimmed) && !ctxId) {
        return drawSay([["There is no task to give a step to.", "bad"]]);
      }
      if (/^-\s+\S/.test(trimmed) && ctxId) {
        openSteps.add(ctxId);
      }
      const params = { line: trimmed, default_tags: findTagsFromQuery().join(" ") };
      if (ctxId) params.context_task_id = ctxId;
      sayBox.value = "";
      drawSay([["Saved. Enter adds the next, Esc leaves.", "quiet"]]);
      enqueue("/tasks", params, { afterAdd: !/^-\s+\S/.test(trimmed) });
      return;
    }
    if (mode.kind === "due") {
      const trimmed = v.trim();
      if (!trimmed) return leaveBar();
      const now = meta().today;
      const clean = trimmed.endsWith("!") ? trimmed.slice(0, -1).trim() : trimmed;
      const ok = /^(today|tod|now)$/i.test(clean) || Boolean(readWhen(clean, now));
      if (!ok) {
        return drawSay([[`Did not read \u201c${trimmed}\u201d. Try fri, +3, 12 jan, 20260315, clear or maybe.`, "bad"]]);
      }
      const taskId = mode.taskId;
      leaveBar();
      enqueue(`/tasks/${taskId}/act`, { action: "due", when: trimmed }, { stay: true });
      return;
    }
    if (mode.kind === "step") {
      const trimmed = v.trim();
      if (!trimmed) return leaveBar();
      const taskId = mode.taskId;
      openSteps.add(taskId);
      sayBox.value = "";
      drawSay([[`Step added \u00b7 ${trimmed}. Enter adds the next, Esc leaves.`, "quiet"]]);
      enqueue(`/tasks/${taskId}/steps`, { text: trimmed }, { stay: false });
      return;
    }
    if (mode.kind === "edit") {
      const taskId = mode.taskId;
      const stepId = mode.stepId;
      leaveBar();
      if (stepId) {
        enqueue(`/tasks/${taskId}/steps/${stepId}/edit`, { text: v.trim() }, { stay: true });
      } else {
        enqueue(`/tasks/${taskId}/edit`, { line: v.trim() }, { stay: true });
      }
    }
  }

  // ------------------------------------------------------------------ actions

  const act = {
    down: () => go(1),
    up: () => go(-1),
    back: () => (pick ? pickDay(addDays(pick, -1)) : hop(-1)),
    on: () => (pick ? pickDay(addDays(pick, 1)) : hop(1)),

    home() {
      const changed = Boolean(pick || span !== 0);
      pick = "";
      span = 0;
      if (changed) {
        refreshDesk({ resetScroll: true });
      } else {
        goToSection("today");
      }
    },

    maybe() {
      if (pick) {
        pick = "";
        refreshDesk({ jump: null });
        setTimeout(() => goToSection("maybe"), 50);
      } else {
        goToSection("maybe");
      }
    },

    earlier() { span--; refreshDesk(); },
    later() { span++; refreshDesk(); },

    done() {
      const c = current();
      if (!c) return;
      if (c.isStep) {
        // Optimistic tick on step
        const nextDone = !c.isDone;
        c.row.dataset.done = nextDone ? "1" : "0";
        c.row.classList.toggle("done", nextDone);
        const tickBtn = c.row.querySelector(".tick");
        if (tickBtn) tickBtn.setAttribute("aria-pressed", String(nextDone));
        enqueue(`/tasks/${c.taskId}/steps/${c.stepId}/toggle`, {}, { stay: false });
        return;
      }
      // Optimistic hide/advance on task so rapid keypresses act on the next row immediately
      const idx = rows().findIndex((r) => r.dataset.key === cursor);
      const taskLi = c.row.closest("li.task");
      if (taskLi) taskLi.hidden = true;
      ensureCursor(idx, false);
      enqueue(`/tasks/${c.taskId}/act`, { action: c.isDone ? "reopen" : "done" }, { stay: true });
    },

    reopen() {
      const c = current();
      if (c && !c.isStep && c.isDone) act.done();
    },

    today() {
      const c = current();
      if (!c || c.isStep) return;
      if (c.isDone) return showToast("That one is done. d reopens it.");
      const idx = rows().findIndex((r) => r.dataset.key === cursor);
      if (c.place !== "today") {
        const taskLi = c.row.closest("li.task");
        if (taskLi) taskLi.hidden = true;
        ensureCursor(idx, false);
      }
      enqueue(`/tasks/${c.taskId}/act`, { action: "today" }, { stay: true });
    },

    park() {
      const c = current();
      if (!c || c.isStep) return;
      if (c.isDone) return showToast("That one is done. d reopens it.");
      enqueue(`/tasks/${c.taskId}/act`, { action: "maybe" }, { stay: true });
    },

    golden() {
      const c = current();
      if (!c || c.isStep) return;
      if (c.isDone) return showToast("That one is done. d reopens it.");
      enqueue(`/tasks/${c.taskId}/act`, { action: "golden" }, { stay: false });
    },

    new: () => startBar("new"),
    find: () => startBar("find"),
    due: () => startBar("due"),
    step: () => startBar("step"),
    edit: () => startBar("edit"),
    clear: () => { sayBox.value = ""; narrow("", true); },

    fold() {
      const c = current();
      if (!c) return;
      if (openSteps.has(c.taskId)) openSteps.delete(c.taskId);
      else openSteps.add(c.taskId);
      if (c.isStep) setCursor(`t:${c.taskId}`, false);
      applyOpenSteps();
    },

    open() {
      const c = current();
      if (!c || c.isStep) return;
      const li = c.row.closest("li.task");
      const firstStep = li && li.querySelector("ol.steps > li[data-key]");
      if (!firstStep) return showToast("No steps yet. s adds one.");
      if (!firstStep.closest("[hidden]")) return setCursor(firstStep.dataset.key, true);
      openSteps.add(c.taskId);
      applyOpenSteps();
    },

    shut() {
      const c = current();
      if (!c) return;
      if (c.isStep) setCursor(`t:${c.taskId}`, false);
      openSteps.delete(c.taskId);
      applyOpenSteps();
    },

    undo() { enqueue("/undo", {}, { stay: true }); },
    redo() { enqueue("/redo", {}, { stay: true }); },
    keys() {
      if (mode && mode.kind === "keys") shutBar();
      else startBar("keys", ">");
    },
    settings() { $("settings").showModal(); },
    log() { location.assign("/log"); },
    defaults() {
      enqueue("/settings", { reset: "1" }, { stay: true });
      setTimeout(() => {
        // Sync dialog inputs to defaults from data-* once refreshed
        location.reload();
      }, 200);
    },
  };

  function pickDay(isoDay) {
    const today = meta().today;
    pick = isoDay === today ? "" : isoDay;
    refreshDesk({ resetScroll: true });
  }

  const KEYS = {
    j: "down", ArrowDown: "down",
    k: "up", ArrowUp: "up",
    "[": "back", "]": "on",
    g: "home", m: "maybe", M: "park",
    l: "open", ArrowRight: "open",
    h: "shut", ArrowLeft: "shut",
    t: "today", T: "golden", p: "due",
    d: "done", " ": "done", r: "reopen",
    n: "new", s: "step", i: "edit", Enter: "edit",
    u: "undo", U: "redo",
    "/": "find", "?": "keys", ">": "keys", ".": "settings", L: "log",
  };

  // ------------------------------------------------------------------ listeners

  document.addEventListener("keydown", (e) => {
    if (e.metaKey || e.ctrlKey || e.altKey) return;
    const dialog = document.querySelector("dialog[open]");
    if (dialog) {
      if (e.key === "." && dialog.id === "settings") { e.preventDefault(); dialog.close(); }
      return;
    }
    const on = e.target instanceof Element ? e.target : null;
    if (on && on.closest("input, textarea, select")) return;
    if (on && on.closest("button, a") && (e.key === " " || e.key === "Enter")) return;
    if (e.key === "Escape") {
      if (pick) act.home();
      else if (find) act.clear();
      return;
    }
    if (e.repeat && e.key !== "j" && e.key !== "k" && e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
    const name = KEYS[e.key];
    if (!name) return;
    e.preventDefault();
    act[name]();
  });

  document.addEventListener("click", (e) => {
    const on = e.target instanceof Element ? e.target : null;
    if (!on) return;
    const row = on.closest("[data-key]");
    if (row && row.dataset.key !== cursor) setCursor(row.dataset.key, false);

    const doer = on.closest("[data-do]");
    if (doer) {
      e.preventDefault();
      if (e.detail > 1 && doer.dataset.do === "done") return;
      const fn = act[doer.dataset.do];
      if (fn) fn();
      return;
    }
    const jump = on.closest("[data-jump]");
    if (jump) { e.preventDefault(); jumpTo(jump.dataset.jump); return; }

    const pickEl = on.closest("[data-pick]");
    if (pickEl) { e.preventDefault(); pickDay(pickEl.dataset.pick); return; }

    const tagEl = on.closest("[data-tag]");
    if (tagEl) { e.preventDefault(); toggleTagFilter(tagEl.dataset.tag); return; }

    const sayEl = on.closest("[data-say]");
    if (sayEl) { e.preventDefault(); swapBar(sayEl.dataset.say); return; }

    const closeSayEl = on.closest("[data-say-close]");
    if (closeSayEl) { e.preventDefault(); shutBar(); return; }

    const cmdEl = on.closest("[data-cmd]");
    if (cmdEl) {
      e.preventDefault();
      const cmd = COMMANDS.find((c) => c.id === cmdEl.dataset.cmd);
      if (cmd) runCommand(cmd);
      return;
    }

    const hintEl = on.closest("[data-insert]");
    if (hintEl) {
      e.preventDefault();
      insertHintToken(hintEl.dataset.insert, hintEl.dataset.replace || "");
      return;
    }

    const closeEl = on.closest("[data-close]");
    if (closeEl) { closeEl.closest("dialog").close(); return; }

    if (on instanceof HTMLDialogElement) on.close();
  });

  function onStreamDblClick(e) {
    if (e.target instanceof Element && e.target.closest(".text") && e.target.closest("[data-key]")) {
      act.edit();
    }
  }

  function applyPalette(name) {
    const palette = name === "gruvbox" ? "gruvbox" : "nord";
    document.documentElement.setAttribute("data-palette", palette);
    const meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute("content", palette === "gruvbox" ? "#282828" : "#2e3440");
  }

  function setDialValue(key, rawValue) {
    const val = Number(rawValue);
    if (key === "palette") {
      const name = ["nord", "gruvbox"][val] || "nord";
      applyPalette(name);
      for (const btn of $("settings").querySelectorAll('[data-set="palette"]')) {
        const active = Number(btn.dataset.val) === val;
        btn.classList.toggle("active", active);
        btn.setAttribute("aria-checked", String(active));
      }
      enqueue("/settings", { key, value: String(val) }, { stay: true });
      return;
    }
    const card = $("settings").querySelector(`[data-dial="${CSS.escape(key)}"]`);
    if (card) {
      const stops = (card.dataset.stops || "").split(",").map(Number);
      const shortUnit = card.dataset.short || "";
      const idx = Math.max(0, stops.indexOf(val));
      card.dataset.idx = String(idx);
      const readout = card.querySelector(".dial-value");
      if (readout) readout.textContent = `${val}${shortUnit}`;
      const face = card.querySelector(".dial-face");
      if (face) {
        const label = card.querySelector(".dial-name")?.textContent || key;
        face.setAttribute("aria-label", `${label}: ${val}${shortUnit}. Click to turn dial.`);
      }
      for (const btn of card.querySelectorAll(".dial-stop")) {
        const active = Number(btn.dataset.val) === val;
        btn.classList.toggle("active", active);
        btn.setAttribute("aria-checked", String(active));
      }
    }
    enqueue("/settings", { key, value: String(val) }, { stay: true });
  }

  $("settings").addEventListener("click", (e) => {
    const on = e.target instanceof Element ? e.target : null;
    if (!on) return;
    const stopBtn = on.closest("[data-set][data-val]");
    if (stopBtn) {
      e.preventDefault();
      setDialValue(stopBtn.dataset.set, stopBtn.dataset.val);
      return;
    }
    const faceBtn = on.closest("[data-dial-step]");
    if (faceBtn) {
      e.preventDefault();
      const key = faceBtn.dataset.dialStep;
      const card = faceBtn.closest("[data-dial]");
      const stops = (card?.dataset.stops || "").split(",").map(Number);
      if (!stops.length) return;
      const cur = Number(card.dataset.idx || 0);
      const next = (cur + 1) % stops.length;
      setDialValue(key, stops[next]);
    }
  });

  $("settings").addEventListener("keydown", (e) => {
    if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
    const card = e.target instanceof Element ? e.target.closest("[data-dial]") : null;
    if (!card) return;
    e.preventDefault();
    const stops = (card.dataset.stops || "").split(",").map(Number);
    const cur = Number(card.dataset.idx || 0);
    const step = e.key === "ArrowRight" ? 1 : -1;
    const next = Math.max(0, Math.min(stops.length - 1, cur + step));
    if (next !== cur) setDialValue(card.dataset.dial, stops[next]);
  });

  sayForm.addEventListener("submit", (e) => { e.preventDefault(); submitBar(); });
  sayBox.addEventListener("focus", () => { if (!mode) startBar("find"); });
  sayBox.addEventListener("input", () => {
    if (!mode) return;
    if (mode.kind === "find") {
      if (sayBox.value.startsWith(">")) {
        clearTimeout(findTimer);
        if (find !== mode.was) {
          find = mode.was;
          applyLocalFilter(find);
        }
        mode.kind = "keys";
        cmdIdx = cmdQuery() ? 0 : -1;
        sayBox.placeholder = PLACEHOLDER.keys;
        drawSay();
        return;
      }
      narrow(sayBox.value, false);
      return;
    }
    if (mode.kind === "keys") {
      if (!sayBox.value.startsWith(">")) {
        mode.kind = "find";
        cmdIdx = -1;
        sayBox.placeholder = PLACEHOLDER.find;
        narrow(sayBox.value, false);
        drawSay(findReading());
        return;
      }
      cmdIdx = cmdQuery() ? 0 : -1;
      drawSay();
      return;
    }
    drawSay(readNow());
    if (mode.kind === "due" || mode.kind === "new" || mode.kind === "edit") markCal();
  });
  sayPanel.addEventListener("mousedown", (e) => {
    if (!(e.target instanceof Element && e.target.closest("button"))) e.preventDefault();
  });
  sayBox.addEventListener("keydown", (e) => {
    if (mode && mode.kind === "keys" && (e.key === "ArrowDown" || e.key === "ArrowUp")) {
      e.preventDefault();
      const list = matchCommands(cmdQuery());
      if (!list.length) return;
      if (e.key === "ArrowDown") {
        cmdIdx = cmdIdx < list.length - 1 ? cmdIdx + 1 : 0;
      } else {
        cmdIdx = cmdIdx > 0 ? cmdIdx - 1 : (cmdQuery() ? list.length - 1 : -1);
      }
      drawKeysPanel();
      return;
    }
    if (e.key === "Enter") { e.preventDefault(); submitBar(); }
    else if (e.key === "Escape") {
      e.preventDefault();
      if (mode && mode.kind === "keys" && sayBox.value.length > 1) {
        sayBox.value = ">";
        cmdIdx = -1;
        drawSay();
      } else {
        shutBar();
      }
    } else if (e.key === "Tab") {
      e.preventDefault();
      if (mode && !mode.taskId) swapBar(mode.kind === "new" ? "find" : "new");
    }
  });
  document.addEventListener("pointerdown", (e) => {
    if (!mode || !(e.target instanceof Element)) return;
    if (sayBar.contains(e.target)) return;
    if (mode.kind === "keys" && e.target.closest('[data-do="keys"]')) return;
    shutBar();
  });

  // ------------------------------------------------------------------ init

  function init() {
    const d = desk();
    if (!d) return;
    pick = d.dataset.pick || "";
    span = Number(d.dataset.span || 0);
    find = d.dataset.query || "";
    applyOpenSteps();
    paintCal();
    ensureCursor(0, false);
    syncToastFromSeed();
    const st = stream();
    if (st) {
      st.addEventListener("scroll", lightSoon, { passive: true });
      st.addEventListener("dblclick", onStreamDblClick);
    }
    window.addEventListener("scroll", lightSoon, { passive: true });
    window.addEventListener("resize", lightSoon);
    light();
  }

  init();
})();
