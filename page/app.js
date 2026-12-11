/* Crew Board page.
   Renders /api/board, then keeps it current over server-sent events (/events).
   The first page answers three things at a glance: what to do today (four lanes), how far
   each project is (cards), who is awake (a count line). Everything else is one tap away in
   the drawer, one page per project (docs/M7-STEP3E-DESIGN.md: each fact in one place).
   Facts only: the server sends facts; this file only arranges them. All text goes in
   through textContent, never innerHTML. */
(function () {
  "use strict";

  var COS = (window.COS = window.COS || {});
  var state = {
    board: null, lastFocus: null, openerSel: null, link: "connecting", painted: false,
    drawer: null, folds: {}, reportShown: {},
    reportNote: null,
    // M7 Step 5b: the planning records drawn so far (null until the first draw, so a card already
    // there when the page opens does not pop in)
    planSeen: null
  };
  var LANE_WORDS = 30;
  // M7 Step 4b.1 (item J, 2026-11-01): "Do today" is switched off, not removed. Set this
  // to true and the Do today slate is drawn again as before 4b.1 (its tiles, its loading ghost).
  var SHOW_DO_TODAY = false;
  // M7 Step 8 (2026-11-16): "Why it is in this lane" and "To do for Claude" leave the project
  // drawer; switched off, not removed. Set either to true and its block or list is drawn again.
  var SHOW_WHY_BLOCK = false;
  var SHOW_TODO_CLAUDE = false;
  // M7 Step 4b.1 round 4 (item e, 2026-11-02): the time estimate is switched off, not removed.
  // Off, no time left reaches the screen (rows, open rows, history facts, box text and labels, the
  // step line, the card line); a going run reads only its time run ("running 40 min"). Set this to
  // true and every time left is drawn again as before. The server's facts are unchanged either way.
  var SHOW_TIME_LEFT = false;
  // M7 Step 8 round 3 (2026-11-17): the run warnings are hidden for now, not removed. Off, the
  // step mismatch flags ("A chat is running step 3c, but the board is on step 4a.", on the strip, the
  // drawer, the map head, the boxes and the rows) never reach the screen. The server still finds them.
  // Set this to true and they are drawn again as before. The browser checks turn it on for themselves: window.CREW_SHOW_RUN_WARNINGS,
  // set before the page loads (tests/e2e/run_e2e.py).
  var SHOW_RUN_WARNINGS = false;
  if (window.CREW_SHOW_RUN_WARNINGS === true) SHOW_RUN_WARNINGS = true;
  var LANES = [
    { key: "today", title: Words.t("lane.today"), icon: "i-sun" },
    { key: "more", title: Words.t("lane.more"), icon: "i-plus" },
    { key: "wait", title: Words.t("lane.wait"), wide: Words.t("lane.waitWide"), icon: "i-pause" },
    { key: "later", title: Words.t("lane.later"), icon: "i-moon" }
  ];

  // ------------------------------------------------------------ helpers

  function el(tag, attrs, kids) {
    var n = document.createElement(tag);
    if (attrs) {
      Object.keys(attrs).forEach(function (k) {
        var v = attrs[k];
        if (v === null || v === undefined || v === false) return;
        if (k === "text") n.textContent = v;
        else if (k === "cls") n.className = v;
        else if (k.slice(0, 2) === "on") n.addEventListener(k.slice(2), v);
        else n.setAttribute(k, v === true ? "" : v);
      });
    }
    (kids || []).forEach(function (c) {
      if (c === null || c === undefined || c === false) return;
      n.appendChild(typeof c === "string" ? document.createTextNode(c) : c);
    });
    return n;
  }

  // Icons are clones of one SVG drawn by the page (the HTML parser gives it the SVG
  // namespace), pointed at a symbol of the sprite.
  var ICON_PROTO = document.getElementById("icon-proto");
  function icon(name, cls) {
    var s = ICON_PROTO.cloneNode(true);
    s.removeAttribute("id");
    s.removeAttribute("hidden");
    s.setAttribute("class", "icon" + (cls ? " " + cls : ""));
    s.firstElementChild.setAttribute("href", "#" + name);
    return s;
  }

  // Status icons (four states). The word always sits next to the icon, never colour alone.
  // A status icon carries .st-status, so "waiting on you" pulses like "working". mark is for
  // the same shape used as a marker (an OVERDUE tag, a hook problem note): it never pulses.
  function stIcon(kind, mark) {
    var s = ICON_PROTO.cloneNode(true);
    s.removeAttribute("id");
    s.removeAttribute("hidden");
    s.removeAttribute("class");
    s.firstElementChild.setAttribute("href", "#s-" + kind);
    return el("span", { cls: "st st-" + kind + (mark ? " st-mark" : " st-status"), "aria-hidden": "true" }, [s]);
  }

  // A session or agent state as one of the four icons.
  function stateKind(st) {
    if (st === "running") return "work";
    if (st === "waiting" || st === "blocked") return "needs";
    if (st === "ended") return "done";
    return "idle";
  }

  // 4b.2.1 round 2 (build note 12, item 5): the OVERDUE tag is a warning, so it carries the triangle (s-warn),
  // never the bubble: a triangle always means a warning, a bubble always means the owner's move.
  function overdueTag(text) {
    return el("span", { cls: "pill overdue" }, [stIcon("warn", true), text]);
  }

  function fill(id, nodes) {
    var host = document.getElementById(id);
    host.replaceChildren.apply(host, nodes.filter(Boolean));
  }

  function empty(text) { return el("p", { cls: "empty", text: text }); }
  // A sentence from the word list with an element in its {name} gap: [text before, node, text after].
  function holed(text, name, node) {
    var at = text.indexOf("{" + name + "}");
    return at < 0 ? [text, node] : [text.slice(0, at), node, text.slice(at + name.length + 2)];
  }

  function toDate(ts) {
    if (!ts) return null;
    var d = new Date(ts);
    return isNaN(d.getTime()) ? null : d;
  }

  function timeOf(ts) {
    var d = toDate(ts);
    return d ? Words.date(d, "time") : "";
  }

  function ago(ts) {
    var d = toDate(ts);
    if (!d) return Words.t("time.never");
    var s = Math.max(0, (Date.now() - d.getTime()) / 1000);
    if (s < 90) return Words.t("time.justNow");
    if (s < 3600) return Words.t("time.minAgo", { n: Math.round(s / 60) });
    // Hours and days are counted whole, never rounded up (M7 Step 8.1 round 2, skeptic N6): "7 days ago"
    // only after 7 full days, the same count the tray's 7-day age-out uses (fullDays).
    if (s < 86400) return Words.t("time.hAgo", { n: Math.floor(s / 3600) });
    return Words.tn("time.daysAgo", Math.floor(s / 86400));
  }

  function localDate(iso) {
    // iso is a LOCAL date from the server (YYYY-MM-DD). Build it at local noon.
    var p = String(iso || "").split("-");
    return new Date(+p[0], +p[1] - 1, +p[2], 12);
  }

  // Dates go through the word engine (page/lang.js, Step 13a): British English as before, Brazilian in pt.
  // tight (Step 13c): a due label beside a title; the long Brazilian day ("segunda-feira, 30 de novembro") would
  // squeeze the title, so pt takes the short form there ("seg 30 nov"). English keeps the long day everywhere.
  function dayLabel(iso, tight) {
    return Words.date(localDate(iso), tight && Words.lang === "pt" ? "day-short" : "day-long");
  }

  function shortDay(iso) {
    return Words.date(localDate(iso), "weekday");
  }

  // Step 13b round 2b: a day said as "on that day": Portuguese puts "na" before a weekday and "no" before
  // Saturday and Sunday ("na terça-feira", "no sábado"); English keeps the day as it is. dayWords: dayLabel
  // or shortDay.
  function onDay(iso, dayWords) {
    var w = localDate(iso).getDay(), v = { day: dayWords(iso) };
    return w === 0 || w === 6 ? Words.t("day.onWeekend", v) : Words.t("day.on", v);
  }

  function nowHM() {
    return Words.date(new Date(), "time");
  }

  function narrow() { return window.matchMedia("(max-width: 767px)").matches; }

  function token() {
    return (document.querySelector('meta[name="cos-token"]') || {}).content || "";
  }

  function post(url, body) {
    return fetch(url, { method: "POST", headers: { "Content-Type": "application/json", "X-COS-Token": token() },
                        body: JSON.stringify(body || {}) })
      .then(function (r) { return r.json().then(function (d) { return { ok: r.ok, d: d }; }); });
  }

  function hookIsLive(b) {
    var st = ((b.live || {}).hook || {}).state;
    return st === "live" || st === "quiet" || st === "clock_wrong";
  }

  function awakeIds(b) {
    var out = {};
    if (!hookIsLive(b)) return out;
    ((b.live || {}).projects || []).forEach(function (lp) {
      var s4 = project4(lp);
      if (s4) { if (s4.awake) out[lp.id] = s4; }
      else if (lp.awake) out[lp.id] = lp.state;
    });
    return out;
  }

  function projectOf(id) {
    return ((state.board && state.board.projects) || []).filter(function (x) { return x.id === id; })[0];
  }

  // SVG elements need their own namespace (the team map's lines), taken from the page's own
  // icon SVG.
  var SVGNS = ICON_PROTO.namespaceURI;
  function svgEl(tag, attrs) {
    var n = document.createElementNS(SVGNS, tag);
    Object.keys(attrs || {}).forEach(function (k) { n.setAttribute(k, attrs[k]); });
    return n;
  }

  function attrSel(k, v) {
    return "[" + k + "=\"" + String(v).replace(/\\/g, "\\\\").replace(/"/g, "\\\"") + "\"]";
  }

  // A live update redraws parts of the page. The focused element is remembered by a stable
  // key (a data attribute or id) and the same item gets focus back after the redraw, so the
  // keyboard never drops to the top of the page.
  var FOCUS_KEYS = ["data-team-node", "data-team-close", "data-tab", "data-accept",
                    "data-fold-summary", "data-later-toggle", "data-roster", "data-schedule-note",
                    "data-problems-details", "data-theme-set", "data-project",
                    "data-report-refresh", "data-item",        // data-item: a Team or List row (M7 Step 4b.1)
                    // M7 Step 8.1: the tray's Show / Hide, Place and Undo, the panel's Forget and its Undo
                    "data-tray-toggle", "data-place", "data-tray-undo", "data-forget", "data-forget-undo",
                    "data-chart-btn",                          // M7 Step 9b: a step's Chart button
                    // M7 Step 12 (look 6): a needs-you chip, a strip's button, the chosen box's close and "See in
                    // List", a row's files toggle, the List's Agents and Steps tabs, the "N for you" badge
                    "data-need-key", "data-strip-go", "data-pick-close", "data-pick-list", "data-did-toggle",
                    "data-list-tab", "data-for-you-jump",
                    // M7 Step 12 part D: a step of the List's step picker and its "Back to now"
                    "data-step-pick", "data-step-back"];
  function focusKey(n) {
    if (!n || !n.getAttribute) return null;
    for (var i = 0; i < FOCUS_KEYS.length; i++) {
      var v = n.getAttribute(FOCUS_KEYS[i]);
      if (v !== null) return attrSel(FOCUS_KEYS[i], v);
    }
    return n.id ? "#" + n.id : null;
  }

  // fallback(act) names where focus goes when the same item is gone after the redraw.
  function keepFocus(scope, redraw, fallback) {
    var act = document.activeElement;
    var key = scope && act && act !== document.body && scope.contains(act) ? focusKey(act) : null;
    redraw();
    if (!key || act.isConnected) return;
    var back = scope.querySelector(key) || (fallback ? fallback(act) : null);
    if (back && back.focus) back.focus({ preventScroll: true });
  }

  // In the drawer: the agent's node (for the close button of its box), else the first control
  // of the same block (a vanished node in Team goes to the next node or fold there), else the
  // drawer's Close button, so focus never drops to the page.
  function drawerFallback(act) {
    var drawer = document.getElementById("drawer");
    var name = act.getAttribute && act.getAttribute("data-team-close");
    var node = name ? drawer.querySelector("#drawer-project " + attrSel("data-team-node", name)) : null;
    var was = act.closest ? act.closest("section.dblock[data-block]") : null;
    var block = was ? drawer.querySelector("#drawer-project " + attrSel("data-block", was.getAttribute("data-block"))) : null;
    return node || (block ? block.querySelector("button, summary") : null) || document.getElementById("drawer-close");
  }

  // ------------------------------------------------------------ header

  function tickClock() {
    var now = new Date();
    document.getElementById("clock").textContent = Words.date(now, "time");
    document.getElementById("date-line").textContent = Words.date(now, narrow() ? "day-short" : "day-long");
    // M7 Step 12 part B (#15): each working box's "2 min ago", said again from this clock (no request)
    Array.prototype.forEach.call(document.querySelectorAll("[data-did-pulse][data-since]"), function (n) {
      var t = pulseText({ since: n.getAttribute("data-since"), done: +n.getAttribute("data-done") || 0, total: +n.getAttribute("data-total") || 0 });
      if (n.textContent !== t) n.textContent = t;
    });
  }

  // The daily report (M7 Step 3f) is on: its drawer Report. M7 Step 12: the day line that showed its header
  // sentence left the page, and the card's line with the short card (look 6).
  function reportOn(b) { return !!(b && b.report && b.report.enabled); }

  // Two lines are "the same" when they differ only in case and end punctuation.
  function sameLine(a, b) {
    function norm(t) { return String(t || "").trim().replace(/[\s.!?;:,…]+$/, "").toLowerCase(); }
    return norm(a) === norm(b);
  }

  // ------------------------------------------------------------ home: Other projects, needs you, the key

  // Other projects (N): every resting project, then every done project, in board order.
  function laterProjects(b) {
    var ps = b.projects || [];
    return ps.filter(function (p) { return p.stale && !p.done; }).concat(ps.filter(function (p) { return p.done; }));
  }

  function laterOpen() {
    try { return window.localStorage.getItem("cos.later.open") === "1"; } catch (e) { return false; }
  }

  function setLaterOpen(v) {
    try { window.localStorage.setItem("cos.later.open", v ? "1" : "0"); } catch (e) { /* not kept */ }
  }

  // M7 Step 12 (look 6): "Other projects (N)" is the first fold row under the cards (it was the Later lane):
  // one 52 px row with its count and a quiet peek, closed by default and remembered (cos.later.open); its
  // list of compact rows opens below it, so the cards never move.
  function renderLater(b) {
    var items = laterProjects(b);
    var sec = document.querySelector("[data-panel=later]"), head = document.getElementById("later-lane");
    var host = document.getElementById("later-list");
    sec.hidden = !items.length;
    var btn = head.querySelector("[data-later-toggle]");
    if (!btn) {
      btn = el("button", { type: "button", cls: "hfold-row lane-toggle", "aria-controls": "later-list", "data-later-toggle": "1",
        onclick: function (ev) {
          var now = !laterOpen();
          setLaterOpen(now);
          ev.currentTarget.setAttribute("aria-expanded", now ? "true" : "false");
          host.hidden = !now || !host.children.length;
        } });
      head.replaceChildren(btn);
    }
    btn.setAttribute("aria-expanded", laterOpen() ? "true" : "false");
    btn.replaceChildren(icon("i-chevron", "chev"), el("span", { cls: "hfold-title", text: Words.t("home.others") }),
                        el("span", { cls: "hfold-n", text: String(items.length) }),
                        el("span", { cls: "hfold-peek", text: Words.t("home.othersPeek") }));
    fill("later-list", items.map(compactRow));
    host.hidden = !laterOpen() || !items.length;
  }

  // M7 Step 12 (look 6): the needs-you strip on home. One chip per thing that waits on you, newest first: every
  // box of a project's team feed waiting on a permission, a question or your reply; for a project with no such
  // box, its liveliest chat when that waits on you; then each run alarm (a run off the plan, tests dropped).
  // The projects.yaml fix is the last chip (id "problems", its details one click away). Shown only while
  // something waits; it never folds. Each chip opens its project, a box's chip with that box chosen.
  var NEED_WAITS = { permission: function (v) { return Words.t("needs.permission", v); }, question: function (v) { return Words.t("needs.question", v); },
                     reply: function (v) { return Words.t("needs.reply", v); } };
  var NEED_KEYS = { blocked: "permission", question: "question", waiting: "reply" };
  // A box Claude Code stopped (M7 Step 10c): a sign-out waits on you to sign in, a usage limit on you to resume
  // (Step 10d counts a signed-out box among what you do, server/teamlive.py round_summary).
  var NEED_HALTS = { signed_out: function (v) { return Words.t("needs.signedOut", v); }, usage_limit: function (v) { return Words.t("needs.usage", v); } };
  // One project's waits on you (the home strip's chips and the panel's amber strip), newest first. aw: awakeIds.
  function projectNeeds(p, aw) {
    var out = [], tl = p.team && p.team.ok ? p.team_live : null, boxes = (tl && tl.boxes) || {};
    Object.keys(boxes).forEach(function (name) {
      var bx = boxes[name], v = { who: Words.role(name) };
      if (bx.state === "waiting" && NEED_WAITS[bx.wait]) out.push({ p: p, box: name, kind: bx.wait, what: NEED_WAITS[bx.wait](v), at: bx.wait_since || null });
      else if (bx.state === "stopped" && NEED_HALTS[bx.reason]) out.push({ p: p, box: name, kind: bx.reason, what: NEED_HALTS[bx.reason](v), at: null });
    });
    var a4 = aw[p.id], kind = a4 && typeof a4 === "object" ? NEED_KEYS[a4.key] : null;
    if (!out.some(function (x) { return NEED_WAITS[x.kind]; }) && kind) out.push({ p: p, box: null, kind: kind, what: NEED_WAITS[kind]({ who: Words.t("needs.chat") }), at: null });
    return out.sort(function (x, y) { return String(y.at || "").localeCompare(String(x.at || "")); });
  }
  function needItems(b) {
    var out = [], live = hookIsLive(b), aw = awakeIds(b);
    if (!live) return out;
    (b.projects || []).forEach(function (p) { out = out.concat(projectNeeds(p, aw)); });
    out.sort(function (x, y) { return String(y.at || "").localeCompare(String(x.at || "")); });
    liveAlertList(b.projects || [], live).forEach(function (x) {
      if (x.kind === "alarm") out.push({ p: x.p, box: x.target, kind: "alarm", what: x.text, at: null });
    });
    return out;
  }
  function openNeed(x, from) {
    if (x.box) state.splitSel = { pid: x.p.id, id: x.box };
    if (state.drawer && state.drawer.pid === x.p.id && !document.getElementById("drawer").hidden) renderDrawer(true);
    else openProject(x.p.id, from);
  }
  function needChip(x) {
    var when = x.at ? ago(x.at) : "";
    return el("button", { type: "button", cls: "need-item", "data-need": x.kind, "data-need-project": x.p.id,
                          "data-need-key": [x.p.id, x.box || "", x.kind].join("|"), "aria-haspopup": "dialog",
                          "aria-label": Words.t("needs.label", { project: x.p.name, what: x.what }) + (when ? ", " + when : ""),
                          onclick: function (ev) { openNeed(x, ev.currentTarget); } },
      [x.kind === "alarm" ? icon("i-alarm", "lead-ic is-alarm") : NEED_HALTS[x.kind] ? icon(x.kind === "signed_out" ? "i-key" : "i-clock", "lead-ic") : null,
       el("b", { text: x.p.name }), el("span", { cls: "what", text: x.what }),
       when ? el("time", { text: when }) : null, icon("i-chevron", "chev")]);
  }
  // The projects.yaml chip (it replaced the banner above the board): the same words, the list one click away.
  function problemsChip(b) {
    var probs = (b.health && b.health.projects_yaml_error) || [];
    if (!probs.length) return null;
    var file = probs.filter(function (p) { return p.kind === "file"; })[0];
    var first = probs.filter(function (p) { return p.line; })[0];
    var then = file && file.showing_last_good ? Words.t("prob.lastGood") : Words.t("prob.noneYet");
    var text = file
      ? (file.line ? Words.t("prob.fileLine", { line: file.line, then: then }) : Words.t("prob.file", { then: then }))
      : first ? Words.tn("prob.fixesFirst", probs.length, { line: first.line }) : Words.tn("prob.fixes", probs.length);
    return el("button", { type: "button", cls: "need-item is-file", id: "problems", "data-problems-details": "1", "aria-haspopup": "dialog",
                          onclick: function (ev) { openDrawer({ mode: "list", kind: "problems" }, ev.currentTarget); } },
      [icon("i-warning", "lead-ic"), el("b", { text: "projects.yaml" }), el("span", { cls: "what problems-title", text: text }), icon("i-chevron", "chev")]);
  }
  function renderNeeds(b) {
    var host = document.getElementById("needs");
    var items = needItems(b), yaml = problemsChip(b);
    host.hidden = !items.length && !yaml;
    if (host.hidden) { host.replaceChildren(); return; }
    var lead = items.length ? Words.tn("needs.lead", items.length) : Words.t("needs.leadFile");
    host.replaceChildren.apply(host, [el("p", { cls: "need-lead", "data-need-lead": String(items.length) }, [stIcon("needs", true), lead])]
      .concat(items.map(needChip), [yaml]).filter(Boolean));
  }

  // M7 Step 12 (look 6): the key at the bottom of home: every mark the cards use, each with its word.
  function renderKey() {
    var mini = el("span", { cls: "key-bar", "aria-hidden": "true" }, [el("i")]);
    function item(mark, word, k) { return el("span", { cls: "key-item", "data-key": k }, [mark, word]); }
    fill("home-key", [el("span", { cls: "key-lab", text: Words.t("key.title") }),
      item(stIcon("work", true), Words.t("key.work"), "work"), item(stIcon("needs", true), Words.t("key.needs"), "needs"),
      item(stIcon("turn", true), Words.t("key.turn"), "turn"), item(stIcon("done", true), Words.t("key.done"), "done"),
      item(stIcon("stopped", true), Words.t("key.stopped"), "stopped"), item(stIcon("quiet", true), Words.t("key.quiet"), "quiet"),
      item(stIcon("idle", true), Words.t("key.idle"), "idle"), item(stIcon("paused", true), Words.t("key.paused"), "paused"),
      item(mini, Words.t("key.est"), "est")]);
  }
  // ------------------------------------------------------------ schedule strip

  function blockPill(bl) {
    var t = nowHM();
    var now = bl.start <= t && t < bl.end;
    var past = bl.end <= t;
    return el("span", { cls: "block-pill" + (now ? " now" : past ? " past" : ""), "data-block": bl.project,
      title: Words.t("sched.range", { start: bl.start, end: bl.end }) + (bl.note ? ", " + bl.note : "") }, [
      now ? icon("i-sun") : null, el("span", { cls: "block-time", text: bl.start }), " ",
      el("span", { cls: "bname", text: bl.name })
    ]);
  }

  function scheduleProblems(b) { return ((b.health || {}).schedule_error) || []; }

  // "Today's blocks" shows only when there is something to show: a block today, a next block
  // this week, or a schedule.yaml problem. "No blocks yet" stays in the basis line's hint.
  function renderSchedule(b) {
    var s = b.schedule || {};
    var errs = scheduleProblems(b);
    var nodes = [];
    var today = s.today || [];
    document.querySelector("[data-panel=schedule]").hidden = !(today.length || s.next || errs.length);
    // M7 Step 12 (look 6): a folded row, "Today's blocks (N)" and the next block's start as its peek
    var t = nowHM(), coming = today.filter(function (bl) { return bl.start > t; })[0];
    document.getElementById("schedule-n").textContent = String(today.length);
    document.getElementById("schedule-peek").textContent = coming ? Words.t("home.blocksNext", { time: coming.start }) : "";
    if (!s.has_file) {
      nodes.push(el("p", { cls: "strip-empty", text: Words.t("sched.noBlocksYet"),
        title: Words.t("sched.tellHint") }));
    } else if (!today.length) {
      nodes.push(el("p", { cls: "strip-empty", text: s.next
        ? Words.t("sched.noneTodayNext", { day: shortDay(s.next.date), start: s.next.start, name: s.next.name })
        : Words.t("sched.noneWeek") }));
    } else {
      var pills = today.slice(0, 3).map(blockPill);
      if (today.length > 3) pills.push(el("span", { cls: "block-pill more", text: "+" + (today.length - 3),
                                                     title: Words.tn("sched.moreToday", today.length - 3) }));
      nodes.push(el("div", { cls: "pills" }, pills));
    }
    var fileErr = errs.some(function (e) { return e.kind === "file"; });
    var skipped = errs.filter(function (e) { return e.kind === "block"; }).length;
    if (fileErr || skipped) {
      nodes.push(el("button", { type: "button", cls: "warn-note", "data-schedule-note": "1", "aria-haspopup": "dialog",
        text: fileErr ? Words.t("sched.fileFix") : Words.tn("sched.skipped", skipped),
        onclick: function (ev) { openDrawer({ mode: "list", kind: "problems" }, ev.currentTarget); } }, []));
    }
    fill("schedule", nodes);
  }

  // ------------------------------------------------------------ live states (M7 Step 12: Who is awake left home)

  // M7 Step 4b.2.1 round 2 (build note 12b, 2026-11-07): "waiting on you" and "your turn" leave the
  // board. A 4a feed's "waiting" is a chat that ended its turn ("waiting for your reply"), "blocked" a
  // permission prompt ("needs your approval to run a command"); the short forms are the box and chip words.
  function stateText(s) {
    return { running: Words.t("state.working"), waiting: Words.t("state.waiting"), blocked: Words.t("state.blocked"),
             stale: Words.t("state.stale"), ended: Words.t("state.ended"), sleeping: Words.t("state.sleeping"),
             logged: Words.t("state.logged") }[s] || s;
  }

  function shortState(s) {
    return { running: Words.t("state.working"), waiting: Words.t("state.yourReply"), blocked: Words.t("state.needsApproval") }[s] || stateText(s);
  }

  // The three "your move" kinds (build note 12b, final words): the state icon (needs: the filled bubble;
  // turn: the hollow one), the full phrase (count rows, Who is awake, the list), the short box and chip
  // word, and the 4a-like key the counts use. An unknown wait kind reads as a reply.
  var WAIT4 = {
    permission: { st: "needs", word: Words.t("state.blocked"), chip: Words.t("state.needsApproval"), key: "blocked" },
    question: { st: "needs", word: Words.t("state.question"), chip: Words.t("state.questionChip"), key: "question" },
    reply: { st: "turn", word: Words.t("state.waiting"), chip: Words.t("state.yourReply"), key: "waiting" }
  };
  function wait4(wait) { return WAIT4[wait] || WAIT4.reply; }
  // The count row's phrases (one span each, only above 0; build note 12b): Words.waitCount, page/lang.js (Step 13d,
  // one copy for the page and the map).
  var NONE_NEEDS = Words.t("count.none");
  // M7 Step 4b.2 (item G) in the new words: the project's chats that count but no box shows waiting, one
  // span per kind: "1 other chat needs your approval to run a command", "2 other chats are asking you a
  // question", "1 other chat waiting for your reply" (an older feed without the kinds: all replies).
  function otherChats(tl) {
    var k = tl.other_waiting_kinds || { permission: 0, question: 0, reply: tl.other_waiting };
    var out = [];
    ["permission", "question", "reply"].forEach(function (kind) {
      var n = k[kind] || 0;
      if (!n) return;
      var words = kind === "permission" ? Words.tn("other.permission", n)
                : kind === "question" ? Words.tn("other.question", n) : Words.tn("other.reply", n);
      out.push(el("span", { "data-count": "other-waiting", "data-kind": kind }, [stIcon(kind === "reply" ? "turn" : "needs"), words]));
    });
    var frag = document.createDocumentFragment();     // el() takes one node per child: a fragment carries them all
    out.forEach(function (s) { frag.appendChild(s); });
    return frag;
  }

  function currentText(c) {
    if (!c || !c.tool) return null;
    return c.file ? Words.t("live.usingOn", { tool: c.tool, file: c.file }) : Words.t("live.using", { tool: c.tool });
  }

  // M7 Step 4b round 2 (C5, mockup 4b-board): a chat's and a run's state in Who is awake from the
  // 4b facts (the chat's chat_state and wait, the run's status), never the 4a window state; a
  // feed without them keeps the 4a words. {st: the icon, word, key: the 4a-like key the counts
  // use}. A session or a run the window saw end reads finished.
  // M7 Step 4b round 3 (section 16c): waiting on its own background command counts as working;
  // its words name a test run only when the hook could tell it was one.
  // M7 Step 8.7: work started through the run wrapper (tools/bgrun.py) names itself: "waiting: unit tests",
  // its count ("120 of 900 done") beside its since time, and its result for a while after it ended.
  function bgWord(tests, work) {
    if (work && work.state === "running" && work.what) return Words.t("bg.what", { what: work.what });
    return tests || (work && work.state === "running" && work.tests) ? Words.t("bg.tests") : Words.t("bg.command");
  }
  function workCount(w) {
    if (!w || w.done === null || w.done === undefined) return null;
    return w.total ? Words.t("work.countOf", { done: w.done, total: w.total }) : Words.tn("work.count", w.done);
  }
  function bgSince(t, w) {
    var c = w && w.state === "running" ? workCount(w) : null;
    return Words.t("live.since", { time: timeOf(t) }) + (c ? ", " + c : "");
  }
  function workEnd(w) {
    if (!w || w.state === "running") return null;
    var what = w.what || Words.t("work.bg");
    if (w.state === "no_word") return Words.t("work.noWordStarted", { what: what, time: timeOf(w.since) });
    var c = workCount(w), v = { what: what, time: timeOf(w.end), code: w.code };
    var ended = w.code === 0 ? (w.tests ? Words.t("work.endedPassed", v) : Words.t("work.endedDone", v))
      : w.code === null || w.code === undefined ? Words.t("work.ended", v) : Words.t("work.endedErrors", v);
    return ended + (c ? ", " + c : "");
  }
  // The short result for a box's one line: "e2e webkit all passed", "unit tests ended without a word".
  function workShort(w) {
    if (!w || w.state === "running") return null;
    var v = { what: w.what || Words.t("work.bg"), code: w.code };
    if (w.state === "no_word") return Words.t("work.noWord", v);
    return w.code === 0 ? (w.tests ? Words.t("work.allPassed", v) : Words.t("work.done", v))
      : w.code === null || w.code === undefined ? Words.t("work.endedShort", v) : Words.t("work.failed", v);
  }
  // M7 Step 8.7 round 2: wrapper work still running while its run or chat shows another state (finished
  // after it reported back, working in its own turn): "unit tests running since 02:14, 120 of 900 done".
  function workNow(w) {
    if (!w || w.state !== "running") return null;
    var c = workCount(w), what = w.what || (w.tests ? Words.t("work.testRun") : Words.t("work.bg"));
    return Words.t("work.runningSince", { what: what, time: timeOf(w.since) }) + (c ? ", " + c : "");
  }
  function workBar(w) {
    if (!w || w.state !== "running" || !w.total || w.done === null || w.done === undefined) return null;
    return { value: Math.min(99, Math.round(100 * w.done / w.total)), kind: "work", done: w.done, total: w.total, steps: null, usual: null };
  }
  function chat4(s) {
    if (!s || !s.chat_state) return null;
    if (s.state === "ended" || s.chat_state === "finished") return { st: "done", word: Words.t("state.ended"), key: "ended" };
    if (s.chat_state === "working" && s.wait === "bg") return { st: "work", word: bgWord(s.bg_tests, s.bg_work), key: "running", glyph: "bgwait" };
    if (s.chat_state === "working") return { st: "work", word: Words.t("state.working"), key: "running" };
    // The owner's correction (2026-10-31): a quiet chat is not waiting on you, and never counted
    if (s.chat_state === "quiet") return { st: "quiet", word: Words.t("live.idleSince", { time: timeOf(s.quiet_since || s.last_event) }), key: "quiet" };
    if (s.chat_state === "waiting") {
      if (s.wait === "idle") return { st: "quiet", word: Words.t("live.idle"), key: "idle" };
      var w = wait4(s.wait);
      return { st: w.st, word: w.word, chip: w.chip, key: w.key };
    }
    return null;
  }
  function run4(a) {
    if (!a || !a.status) return null;
    var going = a.status === "working" || a.status === "waiting";
    if (a.state === "ended" && going && a.wait !== "bg") return { st: "done", word: Words.t("state.ended"), key: "ended" };
    if (a.status === "working" && a.wait === "bg") return { st: "work", word: bgWord(a.bg_tests, a.bg_work), key: "running", glyph: "bgwait" };
    if (a.status === "working") return { st: "work", word: Words.t("state.working"), key: "running" };
    if (a.status === "waiting") { var w = wait4(a.wait); return { st: w.st, word: w.word, chip: w.chip, key: w.key }; }
    if (a.status === "finished") return { st: "done", word: Words.t("state.ended"), key: "ended" };
    if (a.status === "stopped") return { st: "stopped", word: Words.t("state.stopped"), key: "stopped" };
    return null;
  }
  // A project's live mark (its card and its Who is awake head): its liveliest chat or run, by the
  // 4a order (working, then a permission, then waiting, then idle). An idle chat wakes the card
  // only when it counts (idle_counted: every run of it has its stop line; the owner, 2026-10-31).
  // null when no chat of it has the 4b facts.
  function project4(lp) {
    var all = [], any = false;
    (lp.sessions || []).forEach(function (s) {
      var c = chat4(s);
      if (c) { any = true; all.push(c); }
      (s.agents || []).forEach(function (a) { var r = run4(a); if (r) all.push(r); });
    });
    if (!any) return null;
    var order = { running: 0, blocked: 1, question: 2, waiting: 3, idle: 4 };
    var best = all.filter(function (x) { return x.key in order; }).sort(function (x, y) { return order[x.key] - order[y.key]; })[0];
    return best ? { key: best.key, st: best.st, word: best.word, chip: best.chip || null, awake: true }
                : { key: "quiet", st: "idle", word: Words.t("state.quiet"), awake: false };
  }

  function hookLong(hook) {
    var st = hook.state || "not_installed";
    if (st === "quiet") return Words.t("hook.quiet", { ago: ago(hook.last_seen) });
    if (st === "clock_wrong") return Words.t("hook.clockWrong");
    if (st === "installed_waiting") return Words.t("hook.installedWaiting");
    if (st === "unknown") return Words.t("hook.unknown");
    if (st === "starting") return Words.t("hook.starting");
    if (st === "errors") return Words.t("hook.errors");
    if (st !== "live") return Words.t("hook.notInstalled");
    return "";
  }

  // At most 8 words on the strip; the long sentence is in the title and behind Show all.
  function hookShort(hook) {
    var st = (hook || {}).state || "not_installed";
    if (st === "live") return Words.t("hook.sOn");
    if (st === "quiet") return Words.t("hook.sQuiet", { time: timeOf(hook.last_seen) });
    if (st === "clock_wrong") return Words.t("hook.sClockWrong");
    if (st === "installed_waiting") return Words.t("hook.sInstalledWaiting");
    if (st === "unknown") return Words.t("hook.sUnknown");
    if (st === "starting") return Words.t("hook.sStarting");
    if (st === "errors") return Words.t("hook.sErrors");
    return Words.t("hook.sOff");
  }

  // The engine's name, one form everywhere on screen (M7 Step 3c), as the server writes it
  // (server/model_names.screen_name): "Opus 5.5" for a named engine (weight 600), any other id
  // exactly as recorded (mono, so it reads as an id; it wraps anywhere, so a long one never
  // pushes the page wider), "model not recorded" when there is no id.
  function modelSpan(name, kind, cls) {
    return el("span", { cls: cls || "model-name", "data-model-kind": kind || "none", text: name || Words.t("model.notRecorded") });
  }

  // M7 Step 4b.1 (item A4): "chat started 09:12" (a start not from today carries its day)
  function chatStarted(s) { var t = s.started || s.since; return t ? Words.t("live.chatStarted", { when: dayTime(t) }) : null; }

  // Sessions and the sub-agents still at work, counted by state, for the count line and the
  // drawer's live line.
  // M7 Step 4b round 2 (C5): with the 4b facts, a chat or a run counts by its 4b state (mockup
  // 4b-board: a permission prompt is one of the "waiting on you"; finished and stopped runs do
  // not count). An idle chat counts too (the owner's yes, 2026-10-31), but only when every run of it
  // has its stop line (idle_counted): a run without one may still work or wait on its own
  // background shell, which the log cannot show.
  function liveCounts(lps) {
    // 4b.2.1 round 2 (build note 12b): blocked = needs your approval, question = is asking you a question,
    // waiting = waiting for your reply; each its own count, never inside another
    var n = { running: 0, waiting: 0, blocked: 0, question: 0 };
    function add(k4, k) {
      if (k4) { if (n.hasOwnProperty(k4)) n[k4]++; }
      else if (n.hasOwnProperty(k)) n[k]++;
    }
    lps.forEach(function (lp) {
      (lp.sessions || []).forEach(function (s) {
        var c = chat4(s);
        // The owner's correction (2026-10-31): a quiet chat ("not doing anything") is never counted
        if (c && (c.key === "quiet" || c.key === "idle")) { /* not counted */ }
        else add(c ? c.key : null, c ? null : s.state);
        (s.agents || []).forEach(function (a) { var r = c ? run4(a) : null; add(r ? r.key : null, r ? null : a.state); });
      });
    });
    return n;
  }

  // [icon kind, words] per state that has anyone in it: "2 working", "1 waiting on you".
  // M7 Step 4b round 3 (item 14, the owner's yes): waiting first, as the mockup ("3 waiting on you,
  // 1 working").
  function countParts(n) {
    // 4b.2.1 round 2 (build note 12b, the owner's yes): the three "your move" kinds each only above 0, in
    // this order; "nothing needs you" when all three are 0 (the caller adds it with "working")
    var out = [];
    if (n.blocked) out.push(["needs", Words.waitCount("permission", n.blocked), "permission"]);
    if (n.question) out.push(["needs", Words.waitCount("question", n.question), "question"]);
    if (n.waiting) out.push(["turn", Words.waitCount("reply", n.waiting), "reply"]);
    if (n.running) out.push(["work", Words.t("count.working", { n: n.running })]);
    return out;
  }

  // M7 Step 12: the run warnings of every project with a sound team file and a live feed; the needs-you strip
  // shows the alarms (a run off the plan, tests dropped). It replaced Who is awake's step flags and alert lines.
  function liveAlertList(projects, hookLive) {
    var out = [];
    if (hookLive) (projects || []).forEach(function (p) {
      var tl = p.team && p.team.ok ? p.team_live : null;
      if (tl && tl.warnings) liveAlerts(p, tl, out);
    });
    return out;
  }

  // M7 Step 4b, section 5: a project's warnings, alarms (crimson octagon) and "waiting, but nothing is
  // running"; each names the box it flags (target), or null.
  function liveAlerts(p, tl, out) {
    var w = tl.warnings || {}, cur = p.team.current_step_id || null;
    function first(code) { return Object.keys(tl.boxes || {}).filter(function (k) { return (tl.boxes[k].warn || []).indexOf(code) >= 0; })[0] || null; }
    if ((w.off_plan || []).length) {
      var r = w.off_plan[0].runs[0], run = (tl.runs || []).filter(function (x) { return x.agent === r.agent; })[0] || {};
      out.push({ p: p, kind: "alarm", text: Words.t("alert.offPlan", { name: r.name }),
                 target: run.role || run.node || ((tl.nodes || []).filter(function (n) { return n.agent === r.agent; })[0] || {}).id || null });
    }
    if (w.tests_dropped) out.push({ p: p, kind: "alarm", text: Words.t("alert.testsDropped", { from: w.tests_dropped.from, to: w.tests_dropped.to }),
                                    target: (w.tests_dropped.boxes || [])[0] || null });
    (w.stall || []).forEach(function (x) {
      out.push({ p: p, kind: "warn", text: Words.t("alert.stall", { n: minsSince(x.last_stop), time: timeOf(x.last_stop) }),
                 target: (x.boxes || [])[0] || first("stall") });
    });
  }
  // ------------------------------------------------------------ the gauge

  // One gauge for cards and the drawer (compact false, 32 px) and the Later rows (compact
  // true, 24 px), docs/M7-STEP3E-DESIGN.md section 5. A recessed well; the fill is hatched
  // while the number is an estimate (milestone counts included, the owner's decision for 3a)
  // and solid green with a tick when done; not measured is a dashed empty well. The number
  // (span.bar-num) and the word (span.bar-tag, "estimate" or "est") are drawn twice in
  // span.bar-in: on the well, and inside span.bar-fill in the fill's own ink; the fill clips
  // its copy. The bar's aria-valuetext says it all, so both copies are hidden from screen
  // readers. span.bar carries data-pct, the one hook for placing the number and the word by
  // the percent (the end cap rule of note section 9).
  function bar(p, compact) {
    var s = p.progress_source;
    var unmeasured = s === "unmeasured" || p.progress === null || p.progress === undefined;
    var done = s === "done" && !unmeasured;
    // M7 Step 4b.2 (item E): a sound team file's plan steps ("14 of 22 steps"), counted as milestones are
    var why = p.progress_note || (s === "milestones"
      ? Words.t("bar.whyMilestones", { done: p.milestones_done, total: p.milestones_total })
      : s === "steps" ? Words.t("bar.whySteps", { done: p.steps_done, total: p.steps_total }) : Words.t("bar.whyOther"));
    var attrs = { cls: "bar" + (unmeasured ? " unmeasured" : "") + (done ? " done" : ""),
                  role: "progressbar", "aria-valuemin": "0", "aria-valuemax": "100",
                  "aria-label": Words.t("bar.label", { name: p.name }), "data-state": unmeasured ? "unmeasured" : s,
                  "data-pct": unmeasured ? null : String(p.progress), title: unmeasured || done ? null : why };
    if (unmeasured) attrs["aria-valuetext"] = Words.t("bar.notMeasuredYet");
    else {
      attrs["aria-valuenow"] = String(p.progress);
      attrs["aria-valuetext"] = done ? Words.t("bar.vDone")
        : s === "milestones" ? Words.t("bar.vMilestones", { done: p.milestones_done, total: p.milestones_total })
        : s === "steps" ? Words.t("bar.vSteps", { done: p.steps_done, total: p.steps_total })
        : Words.t("bar.vAbout", { pct: p.progress });
    }
    var tagWord = compact ? Words.t("bar.est") : Words.t("bar.estimate");
    function copy() {
      return el("span", { cls: "bar-in", "aria-hidden": "true" }, [
        el("span", { cls: "bar-num" }, unmeasured ? [Words.t("bar.notMeasured")] : done ? [icon("i-tick"), Words.t("bar.done")] : [p.progress + "%"]),
        unmeasured || done ? null : el("span", { cls: "bar-tag", text: tagWord })
      ]);
    }
    var kids = [copy()];
    if (!unmeasured) {
      var fillBar = el("span", { cls: "bar-fill" }, [copy()]);
      if (state.painted) {
        fillBar.style.width = p.progress + "%";
        fillBar.setAttribute("data-painted", "");
      } else {
        // First paint only: grows once from zero. Live updates never animate again.
        fillBar.style.width = "0";
        fillBar.classList.add("anim");
        fillBar.setAttribute("data-to", String(p.progress));
      }
      kids.push(fillBar);
    }
    // The word again, under the slot: shown only when the cap would cross it (placeGauge).
    var out = unmeasured || done ? null
      : el("span", { cls: "bar-out", "aria-hidden": "true", text: tagWord });
    return el("span", { cls: "progress" + (compact ? " compact" : "") }, [el("span", attrs, kids), out]);
  }

  function paintBars() {
    if (state.painted) return;
    state.painted = true;
    window.requestAnimationFrame(function () {
      window.requestAnimationFrame(function () {
        document.querySelectorAll(".bar > span.bar-fill[data-to]").forEach(function (n) {
          n.style.width = n.getAttribute("data-to") + "%";
          n.removeAttribute("data-to");
          n.setAttribute("data-painted", "");
        });
      });
    });
  }

  // The 3 px end cap never crosses a letter (docs/M7-STEP3E-DESIGN.md section 10). Per gauge:
  // the inner width I, the copy's left padding P, the number's width n and the word's width w;
  // the fill F comes from aria-valuenow (never from the fill, which may still be growing). The
  // number stays in the fill while F >= P + n + 9, else it sits on the well 6 px after the cap.
  // The word stays where it is while it clears the cap on the well, or while the fill covers it
  // with room; else it shows under the slot (span.bar-out). Done, not measured and hidden
  // gauges (I is 0, a closed drawer or Later) are left alone.
  // 6.5, not 6: Chromium snaps the number to whole pixels and measured 5.92 at 20 to 22 percent.
  var CAP_CLEAR = 6.5, CAP_WIDTH = 3, WORD_GAP = 8;

  function placeGauge(progress) {
    var gauge = progress.querySelector(":scope > .bar");
    progress.removeAttribute("data-num");
    progress.removeAttribute("data-tag");
    progress.style.removeProperty("--num-shift");
    if (!gauge || gauge.classList.contains("done") || gauge.classList.contains("unmeasured")) return;
    var inner = gauge.clientWidth;
    if (!inner) return;
    var well = gauge.querySelector(":scope > .bar-in");
    var num = well.querySelector(".bar-num");
    var tag = well.querySelector(".bar-tag");
    var pad = parseFloat(window.getComputedStyle(well).paddingLeft) || 0;
    var f = inner * Number(gauge.getAttribute("aria-valuenow")) / 100;
    var n = num.getBoundingClientRect().width;
    var numX = pad;
    if (f > 0 && f < pad + n + CAP_CLEAR + CAP_WIDTH) {
      numX = Math.max(pad, f + CAP_CLEAR);
      progress.setAttribute("data-num", "out");
      progress.style.setProperty("--num-shift", (numX - pad).toFixed(2) + "px");
    }
    if (!tag) return;
    var w = tag.getBoundingClientRect().width;
    var x = inner - pad - w;
    var onWell = f + CAP_CLEAR <= x && numX + n + WORD_GAP <= x;
    var inFill = f - CAP_WIDTH - CAP_CLEAR >= x + w;
    if (f > 0 && !onWell && !inFill) progress.setAttribute("data-tag", "out");
  }

  // One observer for every gauge on the page: a gauge that gets its size (the drawer or Later
  // opening) or a new one (a resize) is placed again on the next frame. It is emptied and fed
  // again after each render, so live updates never pile up observers.
  var gaugeFrame = null;
  var gaugesDue = [];
  var gaugeObserver = window.ResizeObserver ? new window.ResizeObserver(function (entries) {
    entries.forEach(function (en) { if (gaugesDue.indexOf(en.target) < 0) gaugesDue.push(en.target); });
    if (gaugeFrame) return;
    gaugeFrame = window.requestAnimationFrame(function () {
      var bars = gaugesDue;
      gaugeFrame = null;
      gaugesDue = [];
      bars.forEach(function (b) { if (b.isConnected && b.parentElement) placeGauge(b.parentElement); });
    });
  }) : null;

  function placeGauges() {
    var all = document.querySelectorAll(".progress > .bar");
    if (gaugeObserver) gaugeObserver.disconnect();
    all.forEach(function (b) {
      placeGauge(b.parentElement);
      if (gaugeObserver) gaugeObserver.observe(b);
    });
  }

  // ------------------------------------------------------------ projects

  // "Last move 5 min ago" or "No activity logged": the Later row's title, This week.
  function lastMoveLine(p) {
    return p.last_activity ? Words.t("card.lastMove", { ago: ago(p.last_activity) }) : Words.t("card.noActivity");
  }

  // awake is the live state of an awake project (running, waiting, blocked) or undefined; with
  // the 4b facts, {key, st, word} of its liveliest chat or run (project4).
  // M7 Step 12 (look 6, picture 1): the short card. The name with the state word and its icon at the top right
  // (awake: the live chip in the box's own words, "needs approval", "question for you", "your reply", "working";
  // else the project's state word, the same one the panel shows), the OVERDUE or replanning tag only when set,
  // "Step 3 of 8" right above the bar, the paused line, then the foot. The kind label, "found by folder name",
  // the status line and the reviewers' checks left the card (the panel and the List say them).
  function projectCard(p, awake) {
    var a4 = awake && typeof awake === "object" ? awake : null;
    if (a4) awake = a4.key;
    var kind = pausedKind(p, a4 ? a4.st : awake ? stateKind(awake) : null);
    var b = state.board || {}, marks = teamMarks(p, hookIsLive(b)), pos = stepPos(p.team);
    var chip = awake && kind !== "paused", ps = chip ? null : projectState(p, b);
    var attrs = { type: "button", cls: "card", "data-card": "", "data-project": p.id, "data-state": p.view || "unmeasured",
      "data-warn": p.warning ? "1" : null, "data-awake": awake ? "1" : null, "data-live": kind,
      // M7 Step 12 (look 6): a box or chat of it waits on you: the card's 2 px amber frame
      "data-needs-you": kind === "needs" || kind === "turn" || (ps && ps.st === "needs") ||
                        marks.some(function (m) { return m === "needs" || m === "turn"; }) ? "" : null,
      "aria-haspopup": "dialog",
      onclick: function (ev) { openProject(p.id, ev.currentTarget); } };
    var tags = [p.warning ? overdueTag(Words.t("card.overdue")) : null, replanPill(p)].filter(Boolean);
    var card = el("button", attrs, [
      el("span", { cls: "card-top", "data-card-head": "" }, [
        nameNode(p, "card-name"),
        // 4b.2.1 round 2 (build note 12b): the chip uses the box word ("needs approval", "question for you", "your reply")
        chip ? el("span", { cls: "live" }, [stIcon(kind), a4 ? (a4.chip || a4.word) : shortState(awake)])
             : el("span", { cls: "card-state", "data-card-state": ps.st }, [stIcon(ps.st, true), ps.word])
      ]),
      tags.length ? el("span", { cls: "card-tags" }, tags) : null,
      idWords(p),
      // M7 Step 12 (look 6): "Step 3 of 8" from the team file, right above the bar
      pos ? el("span", { cls: "card-step", "data-card-step": "", text: Words.t("card.stepOf", pos) }) : null,
      bar(p, false),
      cardPaused(p),
      cardStepTime(p),
      // M7 Step 12 (look 6): the foot, one state mark per box of the team (the key at the bottom says each)
      // and the last move
      el("span", { cls: "card-foot", "data-card-foot": "" }, [
        el("span", { cls: "card-team", "data-card-team": marks.join(" "), "aria-label": teamMarksSaid(marks) },
           marks.length ? marks.map(function (m) { return stIcon(m, true); }) : [el("span", { cls: "card-team-none", text: Words.t("card.noTeam") })]),
        el("span", { cls: "card-ago", text: p.last_activity ? ago(p.last_activity) : "" })])
    ]);
    return el("div", { cls: "card-wrap" }, [card]);
  }

  // M7 Step 12: where the team file's current step sits in its plan: {n, total, name} ("Step 3 of 8"), or null
  // with no sound team file or a current step the plan does not list. name: the words after "Step 3: ".
  function stepPos(team) {
    if (!team || !team.ok || !team.current_step) return null;
    var list = team.phases || [], i = list.indexOf(team.current_step);
    if (i < 0) return null;
    var name = String(team.current_step).replace(/^[^:]*:\s*/, "");
    return { n: i + 1, total: list.length, name: name === team.current_step ? "" : name };
  }
  // M7 Step 12: one state mark per box of the team on the card's foot, in the team file's order: the box's live
  // state (working, waiting on you, your reply, finished, stopped, quiet, paused), else not started. A box this
  // step does not use, and an outside helper, has no mark. live: the hook is live (hookIsLive); with the hook off
  // nobody can see a box work or wait now, so those read quiet and nothing says it waits for you.
  var MARK_OF = { working: "work", finished: "done", stopped: "stopped", quiet: "quiet", paused: "paused", idle: "idle" };
  function teamMarks(p, live) {
    var team = p.team;
    if (!team || !team.ok) return [];
    var unused = {};
    (team.unused || []).forEach(function (n) { unused[n] = true; });
    var boxes = ((p.team_live || {}).boxes) || {};
    return (team.agents || []).filter(function (a) { return !unused[a.name] && a.kind !== "helper"; }).map(function (a) {
      var bx = boxes[a.name] || {};
      if (!live && (bx.state === "waiting" || bx.state === "working")) return "quiet";
      if (bx.state === "waiting") return bx.wait === "permission" || bx.wait === "question" ? "needs" : "turn";
      return MARK_OF[bx.state] || "idle";
    });
  }
  var MARK_SAID = { work: function (n) { return Words.tn("mark.work", n); }, needs: function (n) { return Words.tn("mark.needs", n); },
                    turn: function (n) { return Words.tn("mark.turn", n); }, done: function (n) { return Words.tn("mark.done", n); },
                    stopped: function (n) { return Words.tn("mark.stopped", n); }, quiet: function (n) { return Words.tn("mark.quiet", n); },
                    paused: function (n) { return Words.tn("mark.paused", n); }, idle: function (n) { return Words.tn("mark.idle", n); } };
  function teamMarksSaid(marks) {
    var n = {};
    marks.forEach(function (m) { n[m] = (n[m] || 0) + 1; });
    return marks.length ? Words.list(Object.keys(n).map(function (m) { return MARK_SAID[m](n[m]); })) : null;
  }

  // M7 Step 4b.1 (item H, section 7): "About 40 min left in step 4b.1, estimate" under the card's
  // summary; no line with no estimate, none on a quiet project (nothing going in its step).
  function cardStepTime(p) {
    var tl = p.team_live, team = p.team;
    if (!tl || !tl.step_time || !team || !team.ok) return null;
    var c = tl.counts || {};
    if (!(c.working || c.waiting)) return null;
    var w = stepTimeWords(tl.step_time, team.current_step_id || null);
    return w && w.card ? el("span", { cls: "card-time", "data-card-time": "", text: w.card }) : null;
  }

  function quietText(p) {
    if (p.done) return "";
    if (p.days_quiet === null || p.days_quiet === undefined) return Words.t("card.noActivityShort");
    return Words.tn("card.daysQuiet", p.days_quiet);
  }

  // The Later list: resting (14+ quiet days) and finished projects, one compact row each with
  // the 24 px gauge.
  function compactRow(p) {
    return el("button", {
      type: "button", cls: "row" + (p.done ? " is-done" : ""), "data-card": "", "data-compact": "",
      "data-project": p.id, "data-state": p.view || (p.done ? "done" : "resting"), "aria-haspopup": "dialog",
      title: lastMoveLine(p),
      onclick: function (ev) { openProject(p.id, ev.currentTarget); }
    }, [
      rowName(p),
      idWords(p),
      bar(p, true),
      el("span", { cls: "row-when", text: quietText(p) })
    ]);
  }

  // M7 Step 8.1: the quiet line's name carries the id tag, or "found by folder name" after it.
  function rowName(p) {
    var n = nameNode(p, "row-name"), fb = folderNote(p);
    if (fb) n.appendChild(fb);
    return n;
  }

  function renderProjects(b) {
    var aw = awakeIds(b);
    var laneOrder = { today: 0, more: 1, wait: 2, later: 3 };
    var active = b.projects.filter(function (p) { return !p.stale && !p.done; });
    active = active.map(function (p, i) { return [p, i]; }).sort(function (x, y) {
      var a = x[0], c = y[0];
      var la = a.lane in laneOrder ? laneOrder[a.lane] : 9, lc = c.lane in laneOrder ? laneOrder[c.lane] : 9;
      if (la !== lc) return la - lc;
      var ra = a.lane_rank || 999, rc = c.lane_rank || 999;
      return ra !== rc ? ra - rc : x[1] - y[1];
    }).map(function (x) { return x[0]; });
    // M7 Step 5b: a project still planning with the starter is always the first card. A project on the
    // board planned again (9b round 2, B2) stays a normal card in its lane, with the "Replanning" pill.
    var planning = active.filter(newPlanning);
    active = planning.concat(active.filter(function (p) { return !newPlanning(p); }));
    // Resting and done projects have no card: they are the Later list (renderLater).
    var nodes = [];
    if (!b.projects.length) {
      // The header already says "No projects yet."; the card space says what Crew Board does and how
      // to start (M7 Step 5b, design note section 1). The last five words keep data-card-empty.
      nodes.push(el("div", { cls: "welcome", "data-welcome": "" }, [
        el("p", { cls: "welcome-lead", text: Words.t("welcome.lead") }),
        el("p", { cls: "welcome-do" }, holed(Words.t("welcome.start"), "cmd", startCmd())),
        el("p", { cls: "welcome-more" }, holed(Words.t("welcome.already"), "tell",
          el("span", { "data-card-empty": "", text: Words.t("welcome.tell") })))
      ]));
    }
    var seen = state.planSeen, now = {};
    if (active.length) nodes.push(el("div", { cls: "cards" }, active.map(function (p) {
      if (!newPlanning(p)) return projectCard(p, aw[p.id]);
      now[p.planning.key] = true;
      return planningCard(p, aw[p.id], seen !== null && !seen[p.planning.key]);
    })));
    state.planSeen = now;
    // The quiet line: on a board with projects, until a project was started with the starter, and
    // never beside a planning card.
    if (b.projects.length && b.starter && b.starter.hint && !planning.length) {
      nodes.push(el("p", { cls: "starter-hint", "data-starter-hint": "" }, holed(Words.t("welcome.newProject"), "cmd", startCmd())));
    }
    fill("projects", nodes);
  }

  // The command, wherever the board writes it: one click selects all of it (CSS user-select: all).
  function startCmd() { return el("code", { cls: "cmd", text: "/crew-board start" }); }

  // M7 Step 5b (design note section 2): the project card while planning. Same button and size as a
  // card; the bar's slot holds "Planning, stage N of 6" and a six part meter. It
  // pops in once (isNew: a planning record that appeared while the page was open).
  var STAGE_PARTS = 6;
  // 5b round 2 (the owner: "fix it in 5b"): until a planning project has its name, its drawer shows no
  // tip that would read "(no name yet)"; once named, it shows as on any card.
  function unnamedPlanning(p) { return !!(p && p.planning && !p.planning.name); }
  // M7 Step 9b round 2 (B2): a planning card is a NEW project's; a replanned one keeps its normal card.
  function newPlanning(p) { return !!(p && p.planning && !p.planning.replanning); }
  function planPill(pl) { return el("span", { cls: "pill", text: pl.replanning ? Words.t("plan.replanning") : Words.t("plan.newProject") }); }
  function stageWords(pl, stage) {
    var v = { n: stage, total: STAGE_PARTS };
    return pl.replanning ? Words.t("plan.stageReplanning", v) : Words.t("plan.stagePlanning", v);
  }
  // The pill on a replanned project's normal card; its title holds the stage words
  function replanPill(p) {
    if (!p.planning || !p.planning.replanning) return null;
    var pill = planPill(p.planning);
    pill.setAttribute("data-replanning", "");
    pill.title = stageWords(p.planning, Math.max(1, Math.min(STAGE_PARTS, p.planning.stage || 1)));
    return pill;
  }
  function planningCard(p, awake, isNew) {
    var pl = p.planning;
    var a4 = awake && typeof awake === "object" ? awake : null;
    if (a4) awake = a4.key;
    var kind = pausedKind(p, a4 ? a4.st : awake ? stateKind(awake) : null);
    var stage = Math.max(1, Math.min(STAGE_PARTS, pl.stage || 1));
    var parts = [];
    for (var i = 1; i <= STAGE_PARTS; i++) parts.push(el("i", { "data-on": i <= stage ? "" : null }));
    var live = awake && kind !== "paused" ? (a4 ? (a4.chip || a4.word) : shortState(awake)) : "";
    var words = pl.now || live;
    var card = el("button", { type: "button", cls: "card", "data-card": "", "data-planning": "", "data-project": p.id,
      "data-stage": String(stage), "data-awake": awake ? "1" : null, "data-live": kind, "aria-haspopup": "dialog",
      onclick: function (ev) { openProject(p.id, ev.currentTarget); } }, [
      el("span", { cls: "card-top" }, [
        planPill(pl),
        el("span", { cls: "card-age", "data-card-age": "", text: ago(pl.started) })
      ]),
      el("span", { cls: "card-name" + (pl.name ? "" : " is-unnamed"), text: pl.name || Words.t("plan.noName") }),
      el("span", { cls: "stage" }, [
        el("span", { cls: "stage-text", text: stageWords(pl, stage) }),
        el("span", { cls: "stage-track", "aria-hidden": "true" }, parts)
      ]),
      // M7 Step 4b.2.1 (PAUSED): the paused line sits under the stage meter, beside the stage words, never on them
      cardPaused(p),
      el("span", { cls: "status", "data-status": "", "data-status-kind": "planning" },
         [awake && kind !== "paused" ? stIcon(kind) : null, el("b", { text: pl.stage_name }), words ? ", " + words : null])
    ]);
    return el("div", { cls: "card-wrap", "data-new": isNew ? "" : null }, [card]);
  }

  // ------------------------------------------------------------ banners

  function problemItems(b) {
    var probs = (b.health && b.health.projects_yaml_error) || [];
    var items = probs.map(function (p) {
      var where = p.line ? (p.project ? Words.t("prob.lineOf", { line: p.line, project: p.project })
                                      : Words.t("prob.line", { line: p.line })) + ": "
                         : (p.project ? p.project + ": " : "");
      var after = p.kind === "file"
        ? " " + (p.showing_last_good ? Words.t("prob.afterLastWorked") : Words.t("prob.afterNone"))
        : p.hidden ? " " + Words.t("prob.afterHidden") : "";
      return el("li", { text: where + p.problem + "." + after });
    });
    var sched = scheduleProblems(b).map(function (p) {
      return el("li", { "data-schedule-problem": String(p.line || ""),
        text: (p.line ? Words.t("prob.line", { line: p.line }) + ": " : "") + p.problem + "." +
              (p.kind === "file" ? (b.health.schedule_showing_last_good ? " " + Words.t("prob.lastGoodBlocks") : "") : "") });
    });
    var out = [];
    if (items.length) out.push(el("h3", { cls: "group-head", text: "data/projects.yaml" }), el("ul", { cls: "plain" }, items));
    if (sched.length) out.push(el("h3", { cls: "group-head", text: "data/schedule.yaml" }), el("ul", { cls: "plain" }, sched));
    if (!out.length) out.push(empty(Words.t("prob.nothing")));
    return out;
  }

  // A cold start shows the last saved board at once while the fresh one is built.
  function renderUpdating(b) {
    var n = document.getElementById("updating");
    if (b.updating) {
      var saved = b.snapshot_written_at || b.generated_at;
      n.textContent = Words.t("upd.from", { time: timeOf(saved) });
      n.setAttribute("title", saved ? Words.t("upd.titleAt", { when: Words.date(new Date(saved), "stamp") }) : Words.t("upd.titleEarlier"));
      n.hidden = false;
    } else {
      n.hidden = true;
    }
  }

  // ------------------------------------------------------------ health footer

  // What is wrong right now, as [words, title] (docs/M7-STEP3E-DESIGN.md section 3): the
  // hook off, in errors, with a wrong clock or unknown; a log move problem; a start-up note;
  // the planner failed or off; this page reconnecting. A quiet hook or an older plan is fine.
  function wrongFacts(b) {
    var h = b.health || {};
    var hook = (b.live || {}).hook || {};
    var hst = hook.state || "not_installed";
    var pl = b.planner || {};
    var out = [];
    if (hst === "not_installed" || hst === "errors" || hst === "clock_wrong" || hst === "unknown") {
      out.push({ text: hookShort(hook), title: hookLong(hook), key: "hook" });
    } else if (hook.errors) {
      out.push({ text: Words.t("hook.sErrorLogged"), title: Words.t("hook.errorRecent"),
                 key: "hook" });
    }
    if (h.rotation_error) out.push({ text: Words.t("health.logMove"), title: h.rotation_error, key: "log" });
    if (h.warm_error) out.push({ text: Words.t("health.startNote"), title: Words.t("health.startTitle", { error: h.warm_error }), key: "start" });
    // failed: the planner's run failed (data-planner-failed), a state, never read back from the words
    if (pl.last_error) {
      out.push({ text: pl.next_try ? Words.t("health.plannerFailedNext", { when: pl.next_try }) : Words.t("health.plannerFailed"),
                 title: pl.last_error, key: "planner", failed: true });
    } else if (!pl.connected) {
      out.push({ text: Words.t("health.plannerOff"), title: pl.reason || Words.t("plan.notRunYet"), key: "planner" });
    }
    if (state.link !== "live") out.push({ text: Words.t("health.reconnecting"), title: null, key: "page" });
    return out;
  }

  // Calm: one quiet line, "Live, updated 19:19". Wrong: "Needs a look", then only the wrong
  // facts, then the time.
  function renderHealth(b) {
    var wrong = wrongFacts(b);
    var at = timeOf(b.generated_at);
    document.getElementById("health").setAttribute("data-state", wrong.length ? "wrong" : "ok");
    if (!wrong.length) {
      fill("health", [el("span", { cls: "ok", text: Words.t("health.live", { time: at }) })]);
      return;
    }
    fill("health", [el("span", { cls: "needs-look" }, [icon("i-warning"), Words.t("health.needsLook")])]
      .concat(wrong.map(function (w) {
        return el("span", { cls: "warn", "data-wrong": w.key, "data-planner-failed": w.failed ? "1" : null,
                            title: w.title || null, text: w.text });
      }))
      .concat([el("span", { text: Words.t("health.updated", { time: at }) })]));
  }

  // ------------------------------------------------------------ drawer: page mode panels

  function filesNode(e) {
    var files = e.files || [];
    if (!files.length) return null;
    // The file names only, never a count of files (M7 Step 3f).
    var beyond = (e.files_edited || files.length) > files.length;
    return el("p", { cls: "files", text: beyond ? Words.t("panel.filesMore", { files: files.join("  /  ") }) : files.join("  /  ") });
  }

  function activityList(entries, showDates) {
    if (!entries || !entries.length) return null;
    var nodes = [];
    var lastDate = null;
    var ul = null;
    entries.forEach(function (e) {
      if (showDates && e.date !== lastDate) {
        lastDate = e.date;
        nodes.push(el("h4", { cls: "day-head", text: dayLabel(e.date) }));
        ul = null;
      }
      if (!ul) { ul = el("ul", { cls: "plain" }); nodes.push(ul); }
      ul.appendChild(el("li", null, [
        el("div", { cls: "entry-head" }, [
          el("span", { cls: "entry-name", text: e.name }),
          el("span", { cls: "entry-time", text: timeOf(e.last) })
        ]),
        // No counts of prompts, replies, files or agent runs here (M7 Step 3f): who worked on
        // what and when, and the file names.
        filesNode(e)
      ]));
    });
    return nodes;
  }

  function freshLines(b, key) {
    var pl = b.planner || {};
    if (!pl.connected || pl.stale) return [];
    return pl[key] || [];
  }

  function plannerLines(lines, label) {
    if (!lines || !lines.length) return [];
    return [el("p", { cls: "label", text: label }),
            el("ul", { cls: "plain planner-lines" }, lines.map(function (t) { return el("li", { text: t }); }))];
  }

  function renderToday(b) {
    var nodes = plannerLines(freshLines(b, "today"), Words.t("panel.plannerSuggests"));
    var tp = b.today_panel || { due: [], activity: [] };
    if (tp.due.length) {
      nodes.push(el("p", { cls: "label", text: Words.t("panel.dueToday") }));
      nodes.push(el("ul", { cls: "plain" }, tp.due.map(function (d) {
        return el("li", null, [el("span", { cls: "entry-name", text: d.name }), " ", d.title]);
      })));
    }
    var act = activityList(tp.activity, false);
    if (act) {
      nodes.push(el("p", { cls: "label", text: Words.t("panel.doneSoFar") }));
      nodes = nodes.concat(act);
    }
    if (!nodes.length) nodes.push(empty(Words.t("panel.nothingToday")));
    fill("today", nodes);
  }

  function renderTomorrow(b) {
    var nodes = plannerLines(freshLines(b, "tomorrow"), Words.t("panel.plannerSuggests"));
    var tp = b.tomorrow_panel || { due: [], goals: [] };
    if (tp.due.length) {
      nodes.push(el("p", { cls: "label", text: Words.t("panel.dueTomorrow") }));
      nodes.push(el("ul", { cls: "plain" }, tp.due.map(function (d) {
        return el("li", null, [el("span", { cls: "entry-name", text: d.name }), " ", d.title]);
      })));
    }
    if (tp.goals.length) {
      nodes.push(el("p", { cls: "label", text: Words.t("panel.nextMilestone") }));
      nodes.push(el("ul", { cls: "plain" }, tp.goals.map(function (g) {
        return el("li", null, [
          el("div", { cls: "entry-head" }, [
            el("span", { cls: "entry-name", text: g.name }),
            g.overdue ? overdueTag(Words.t("card.overdue"))
                      : g.due ? el("span", { cls: "entry-time", text: Words.t("panel.due", { day: dayLabel(g.due, true) }) }) : null
          ]),
          el("p", { cls: "entry-facts", text: g.title })
        ]);
      })));
    }
    if (!nodes.length) nodes.push(empty(Words.t("panel.nothingTomorrow")));
    fill("tomorrow", nodes);
  }

  function renderWeek(b) {
    var s = b.schedule || {};
    if (!s.has_file) { fill("week", [empty(Words.t("panel.noSchedule"))]); return; }
    fill("week", [el("ul", { cls: "plain week-list" }, (s.week || []).map(function (d) {
      return el("li", { "data-week-day": d.date }, [
        el("span", { cls: "entry-name", text: dayLabel(d.date) }),
        el("p", { cls: "entry-facts", text: d.blocks.length ? d.blocks.map(function (bl) {
          return Words.t("sched.range", { start: bl.start, end: bl.end }) + " " + bl.name + (bl.note ? " (" + bl.note + ")" : "");
        }).join("; ") : Words.t("panel.noBlocks") })
      ]);
    }))]);
  }

  function renderPlannerDetail(b) {
    var pl = b.planner || {};
    var when = !pl.written_at ? Words.t("plan.timeUnknown")
      : pl.written_date && pl.written_date !== b.today ? Words.t("plan.onAt", { day: onDay(pl.written_date, dayLabel), time: timeOf(pl.written_at) })
      : Words.t("plan.at", { time: timeOf(pl.written_at) });
    var text = pl.connected
      ? Words.t("plan.connected", { when: when }) +
        // M7 Step 8.4: stale means written before the latest summary hour, when the day run is due.
        (pl.stale ? " " + (pl.hour ? Words.t("plan.staleHour", { hour: pl.hour }) : Words.t("plan.stale")) : "")
      : Words.t("plan.notConnected", { reason: pl.reason || Words.t("plan.notRunYet") });
    var nodes = [el("p", { cls: "entry-facts", "data-planner-state": pl.connected ? "connected" : "off", text: text })];
    if (pl.last_error) {
      nodes.push(el("p", { cls: "entry-facts warn-text", text: Words.t("plan.lastError", { error: pl.last_error }) +
        (pl.next_try ? " " + Words.t("plan.nextTry", { when: pl.next_try }) : "") }));
    }
    fill("planner-detail", nodes);
  }

  // M7 Step 8.4: the summary the server wrote at the chosen hour (b.summary, server/summary.py), on top of
  // the History page as a dblock: one line per step finished since the summary before, per project. No
  // summary yet (or an older server that sends none): nothing is drawn.
  function renderSummary(b) {
    var s = b.summary;
    if (!s || !s.written_at) { fill("summary", []); return; }
    var stamp = Words.t("summary.written", { when: (s.written_date && s.written_date !== b.today ? shortDate(s.written_date) + " " : "") +
      timeOf(s.written_at) });
    var rows = [];
    (s.lines || []).forEach(function (ln) {
      (ln.steps || []).forEach(function (step) {
        rows.push(el("li", { "data-summary-project": ln.id }, [
          el("span", { cls: "entry-name", text: ln.name + ": " }), Words.t("summary.stepDone", { step: step })]));
      });
    });
    fill("summary", [dblock("summary", "i-tick", Words.t("summary.title"), stamp, [
      rows.length ? el("ul", { cls: "plain" }, rows)
        : s.first ? empty(Words.t("summary.first"))
        : empty(Words.t("summary.nothing"))
    ])]);
  }

  // M7 Step 8.4: one line under the day line, only when the summary of the latest chosen hour has steps
  // (s.current). The day line's own style with the existing link button; the line opens More > History,
  // where the summary block is on top. The row and its button are in index.html (#away-row).
  function renderAwayLine(b) {
    var s = b.summary || {};
    var n = 0;
    (s.current ? s.lines || [] : []).forEach(function (ln) { n += (ln.steps || []).length; });
    document.getElementById("away-row").hidden = !n;
    if (!n) return;
    var words = Words.tn("away.line", n);
    document.getElementById("away-text").textContent = words + " ";
    var btn = document.getElementById("away-button");
    btn.textContent = Words.t("more.history");
    btn.setAttribute("aria-label", Words.t("away.label", { line: words }));
  }

  // M7 Step 8.6: one quiet line under the away line when a project's chat is at 60 percent of its room and
  // its NOW.md is saved (b.room, server/room.py). The day line's own style, text only. An older server sends
  // no b.room: no line.
  function renderRoomLine(b) {
    var list = Array.isArray(b.room) ? b.room : [];
    document.getElementById("room-row").hidden = !list.length;
    if (!list.length) return;
    var names = list.map(function (r) { return r.name; });
    document.getElementById("room-line").textContent = Words.t("room.clear", { names: Words.list(names) });
  }

  function acceptButton(p) {
    var s = p.suggestion;
    if (!s || !s.next_step || s.next_step === p.next_step) return null;
    return el("button", { type: "button", cls: "accept", "data-accept": p.id,
      onclick: function (ev) { accept(p.id, ev.currentTarget); } }, [Words.t("ms.useNext")]);
  }

  function accept(pid, btn) {
    btn.disabled = true;
    btn.textContent = Words.t("ms.saving");
    post("/api/accept", { project: pid, field: "next_step" })
      .then(function (res) {
        btn.textContent = res.ok ? Words.t("ms.saved") : Words.t("ms.notSavedWhy", { error: Words.said(res.d, Words.t("ms.unknown")) });
        if (res.ok) load();
      })
      .catch(function () { btn.textContent = Words.t("ms.notSaved"); btn.disabled = false; });
  }

  function milestoneItem(p) {
    var overdue = p.milestones.filter(function (m) { return m.overdue; });
    return el("li", { "data-milestones-project": p.id }, [
      el("div", { cls: "entry-head" }, [
        el("span", { cls: "entry-name", text: p.name }),
        overdue.length ? overdueTag(Words.tn("ms.overdue", overdue.length)) : null
      ]),
      p.milestones_total ? el("p", { cls: "entry-facts" }, [el("span", { cls: "label", text: Words.t("ms.doneLastWeek") + " " }),
        p.done_last_week.length ? p.done_last_week.join(", ") : Words.t("ms.nothingDone")]) : null,
      el("p", { cls: "entry-facts" }, [el("span", { cls: "label", text: Words.t("ms.weekGoal") + " " }),
        p.this_week_goal || (p.suggestion && p.suggestion.this_week_goal) || Words.t("ms.noneSet")]),
      p.suggestion && p.suggestion.next_step ? el("div", { cls: "suggestion" }, [
        el("p", { cls: "entry-facts" }, [el("span", { cls: "label", text: Words.t("ms.plannerSuggests") + " " }), p.suggestion.next_step]),
        acceptButton(p)
      ]) : null
    ]);
  }

  function renderMilestones(b) {
    var items = b.projects.filter(function (p) {
      return !p.done && (p.milestones_total || p.this_week_goal || p.suggestion);
    });
    if (!items.length) {
      fill("milestones", [empty(Words.t("ms.none"))]);
      return;
    }
    fill("milestones", [el("ul", { cls: "plain" }, items.map(milestoneItem))]);
  }

  function groupHead(title, n) {
    return el("div", { cls: "group-head" }, [el("h4", { text: title }),
      n === null || n === undefined ? null : el("span", { cls: "count", text: String(n) })]);
  }

  function renderRoster(b) {
    var t = b.roster_all || { skills: 0, agents: 0, critics: 0 };
    var seenIds = {};
    var offBoard = (b.projects || []).filter(function (p) {
      var key = "id:" + String(p.id).toLowerCase(), nm = "name:" + String(p.name || "").trim().toLowerCase();
      if (!(p.stale || p.done) || seenIds[key] || seenIds[nm]) return false;
      seenIds[key] = seenIds[nm] = true;
      return true;
    });
    fill("roster", [
      el("div", { cls: "roster-totals" }, [
        el("span", { cls: "stat" }, [el("strong", { text: String(t.skills) }), el("span", { cls: "label", text: Words.t("roster.skills") })]),
        el("span", { cls: "stat" }, [el("strong", { text: String(t.agents) }), el("span", { cls: "label", text: Words.t("roster.agents") })]),
        el("span", { cls: "stat" }, [el("strong", { text: String(t.critics) }), el("span", { cls: "label", text: Words.t("roster.critics") })])
      ]),
      // M7 Step 8 (section 3): only the projects with no card in the main list (Later ones included), each
      // once
      el("p", { cls: "small", "data-roster-note": "", text: offBoard.length ? Words.t("roster.offBoard") : Words.t("roster.allOn") }),
      offBoard.length ? el("div", { cls: "roster-picks" }, offBoard.map(function (p) {
        return el("button", { type: "button", cls: "pick", "data-roster": p.id, "aria-haspopup": "dialog",
                              text: p.name, onclick: function (ev) { openProject(p.id, ev.currentTarget, "team"); } });
      })) : null
    ]);
  }

  // ------------------------------------------------------------ drawer: one project, five blocks

  // A project is one page in five blocks (docs/M7-STEP3E-DESIGN.md section 4): Report, Where it
  // stands, Why it is in this lane, Team, Skills and to do. Each is a section.dblock[data-block]
  // with its group title and, on the right, an optional source stamp. Long parts start folded.
  // reportStamp (the Report block of 3f only): the stamp element is always there, with
  // data-report-stamp, empty while there is no report.
  function dblock(key, iconName, title, stamp, kids, cls, reportStamp) {
    var src = reportStamp !== undefined ? el("span", { cls: "dblock-src", "data-report-stamp": "", text: reportStamp })
      : stamp ? el("span", { cls: "dblock-src", text: stamp }) : null;
    return el("section", { cls: "dblock" + (cls ? " " + cls : ""), "data-block": key, "aria-labelledby": "b-" + key }, [
      el("h3", { cls: "group-title", id: "b-" + key }, [
        el("span", null, [icon(iconName), title]),
        src
      ])
    ].concat(kids.filter(Boolean)));
  }

  // A fold, closed by default. Opened, it stays open across live updates while the drawer
  // shows this project (state.folds, emptied when the drawer opens a project again).
  function fold(key, label, kids, cls) {
    var d = el("details", { cls: "fold" + (cls ? " " + cls : ""), "data-fold": key, open: !!state.folds[key] }, [
      el("summary", { "data-fold-summary": key }, [icon("i-chevron"), label])
    ].concat(kids));
    d.addEventListener("toggle", function () { state.folds[key] = d.open; });
    return d;
  }

  function factRow(label, value, key) {
    if (value === null || value === undefined || value === "") return null;
    return el("div", { cls: "fact", "data-fact": key || null }, [el("span", { cls: "label", text: label }),
      el("span", null, typeof value === "string" ? [value] : value)]);
  }

  // M7 Step 12 part D (round 12, skeptic r11 note 5): withYear adds the year when it is not this year
  function shortDate(iso, withYear) {
    var d = localDate(iso);
    return Words.date(d, withYear && d.getFullYear() !== new Date().getFullYear() ? "day-month-year" : "day-month");
  }

  // The quiet line of a Report whose planner text is held back. Normal, never a warning.
  function heldNote(pl) {
    if (pl.last_error) return Words.t("held.failed");
    if (pl.stale) {
      var v = { day: onDay(pl.written_date, shortDay), time: timeOf(pl.written_at), hour: pl.hour };
      return pl.hour ? Words.t("held.staleHour", v) : Words.t("held.stale", v);
    }
    // A plan written by an older board has no signatures to compare with.
    if (!pl.signatures || !Object.keys(pl.signatures).length) {
      return Words.t("held.unchecked", { time: timeOf(pl.written_at) });
    }
    return Words.t("held.changed", { time: timeOf(pl.written_at) });
  }

  function reportItem(key, label, text) {
    return el("li", { "data-report": key }, [el("span", { cls: "report-key", text: label }),
                                             el("span", { cls: "report-text", text: text })]);
  }

  // 1. Report, while the daily report is off (3e): Now is the team file's status line, or
  // without a team file the planner's one today sentence that names this project; Next is its
  // one tomorrow sentence.
  function plannerReportBlock(p, b) {
    var pl = b.planner || {};
    var team = p.team && p.team.ok && p.team.status_line ? p.team : null;
    var held = !!p.planner_held;
    var now = team ? team.status_line : held ? null : p.planner_today;
    var next = held ? null : p.planner_tomorrow;
    var stamps = [];
    if (team) stamps.push(Words.t("rep.teamFile") + (team.updated ? ", " + shortDate(team.updated) : ""));
    if ((!team && now) || next) stamps.push(Words.t("rep.plannerAt", { time: timeOf(pl.written_at) }));
    var items = [];
    if (now) items.push(reportItem("now", Words.t("rep.now"), now));
    if (next) items.push(reportItem("next", Words.t("rep.next"), next));
    var note = held ? heldNote(pl) : !pl.connected ? Words.t("rep.noPlannerNotes") : null;
    return dblock("report", "i-report", Words.t("rep.title"), stamps.join("; "), [
      items.length ? el("ul", { cls: "plain report-list" }, items) : null,
      note ? el("p", { cls: "dblock-note", "data-planner-held": held ? "" : null, "data-planner-none": held ? null : "",
                       text: note }) : null,
      items.length || note ? null : el("p", { cls: "dblock-note", "data-report-empty": "", text: Words.t("rep.none") })
    ]);
  }

  // A time of the report: its day ("" today, else "26 Oct") and its time; null when there is none.
  function reportParts(ts) {
    var d = toDate(ts);
    if (!d) return null;
    return { day: d.toDateString() === new Date().toDateString() ? "" : Words.date(d, "day-month"), time: timeOf(ts) };
  }
  // "14:05" today, else "26 Oct 14:05".
  function reportWhen(ts) {
    var p = reportParts(ts);
    return !p ? "" : (p.day ? p.day + " " : "") + p.time;
  }
  // Step 13b round 2b: the same moment said as "at" it: "às 14:05" today, "em 24 nov às 14:05" another day
  // in Portuguese; English reads exactly as reportWhen ("14:05", "24 Nov 14:05").
  function reportAt(ts) {
    var p = reportParts(ts);
    return !p ? "" : p.day ? Words.t("rep.atDay", p) : Words.t("rep.atTime", p);
  }

  var REPORT_ROWS = [["done", Words.t("rep.rowDone")], ["now", Words.t("rep.now")], ["next", Words.t("rep.rowNext")], ["you", Words.t("rep.rowYou")]];

  // One row: the key over its points. Markers only with two or more points (data-many); a
  // quiet row (written by the board, not the model) is muted; Next phase may carry a hint.
  // Step 13f (skeptic r5 N6): the hint's "Tell Claude:" head is said in the report's own language (lang, as
  // stored with the report) when that differs from the page's, so head and sentence match; the hint is then
  // marked with that language. Round 8b (skeptic r8 N6): its points carry the same mark.
  function reportRow(key, label, row, lang) {
    var pts = (row && row.points) || [];
    var other = (lang === "en" || lang === "pt") && lang !== Words.lang ? lang : null;
    var mark = other === "pt" ? "pt-BR" : other;
    var head = other === "pt" ? Words.t("tell.inPt") : other === "en" ? Words.t("tell.inEn") : Words.t("tell.label");
    return el("li", { "data-report": key, "data-quiet": row && row.quiet ? "" : null }, [
      el("span", { cls: "report-key", text: label }),
      el("ul", { cls: "report-points", "data-many": pts.length > 1 ? "" : null, lang: mark },
         pts.map(function (t) { return el("li", { text: t }); })),
      row && row.hint ? el("p", { cls: "report-hint", lang: mark }, [el("b", { text: head }), " " + row.hint]) : null
    ]);
  }

  // The one status line under the rows (docs/M7-STEP3F-DESIGN.md section 3, states a to h):
  // running, the daily limit, a failed run, no report yet, or where the report came from.
  function reportStatus(p, rep, r) {
    var note = state.reportNote;
    if (note && note.pid === p.id && note.until > Date.now() && !r.running) return { kind: "blocked", text: note.text };
    if (r.running) {
      return { kind: "running", text: r.at ? Words.t("rep.reading", { when: reportWhen(r.at) }) : Words.t("rep.writingFirst") };
    }
    if (rep.limit) {
      if (rep.sonnet_cap === 0) return { kind: "limit", text: Words.t("rep.capZero") };
      return { kind: "limit", text: Words.tn("rep.capUsed", rep.sonnet_cap) };
    }
    if (r.failed_at && (!r.at || r.failed_at > r.at)) {
      return { kind: "failed", warn: true, text: r.rows
        ? Words.t("rep.failedKept", { when: reportAt(r.failed_at), kept: reportWhen(r.at) })
        : Words.t("rep.failed", { when: reportAt(r.failed_at) }) };
    }
    if (!r.rows) return { kind: "none", text: Words.t("rep.firstAtLogon") };
    return { kind: r.basis || "both", text: r.basis === "log" ? Words.t("rep.fromLog")
      : r.basis === "plan" ? Words.t("rep.fromPlan")
      : r.basis === "activity" ? Words.t("rep.fromActivity") : Words.t("rep.fromBoth") };
  }

  // Refresh report: one project, now. While it runs the button is busy (aria-disabled, so it
  // keeps focus); at the daily limit it is disabled.
  function refreshButton(p, rep, r) {
    var busy = !!r.running;
    return el("button", { type: "button", cls: "small-brief report-refresh", "data-report-refresh": p.id,
      disabled: !busy && rep.limit, "aria-disabled": busy ? "true" : null, "aria-busy": busy ? "true" : null,
      onclick: function (ev) { refreshReport(p.id, ev.currentTarget); } },
      busy ? [stIcon("work"), Words.t("rep.writing")] : [icon("i-refresh"), Words.t("rep.refresh")]);
  }

  // When the server cannot start a run, the status line says why for a minute: another
  // report is being written, or the report is turned off.
  function refreshReport(pid, btn) {
    if (btn.getAttribute("aria-busy") === "true" || btn.disabled) return;
    state.reportNote = null;
    post("/api/report", { project: pid })
      .then(function (res) {
        var d = res.d || {};
        // Step 13e: the server says "report off" by its code
        var off = d.code === "srv.reportOff";
        var text = d.busy ? Words.t("rep.busy") : off ? Words.t("rep.off") : null;
        if (text) state.reportNote = { pid: pid, text: text, until: Date.now() + 60000 };
        return load();
      })
      .catch(function () { return load(); });
  }

  // 1. Report, the daily report (M7 Step 3f, docs/M7-STEP3F-DESIGN.md sections 3 and 4): the
  // source stamp, four rows written by Sonnet 5.5 (rows the board writes itself are quiet),
  // then Refresh report and one status line. Nothing changed since the last report: the Done
  // row says so. No report yet: one line. New rows fade in over the old ones (200 ms).
  function reportBlock(p, b) {
    var rep = b.report || {};
    if (!reportOn(b)) return plannerReportBlock(p, b);
    var r = p.report || {};
    var rows = r.rows;
    var stamp = !(rows && r.at) ? "" : r.basis === "activity" ? Words.t("rep.stampActivity", { when: reportWhen(r.at) })
      : Words.t("rep.stampReport", { when: reportWhen(r.at) });
    // Step 13e: a report written in the other language says so on its stamp until its next normal run rewrites
    // it (no extra run); a server from before 13e sends no lang, and the stamp stays as it was
    if (stamp && (r.lang === "en" || r.lang === "pt") && r.lang !== Words.lang) {
      stamp += r.lang === "pt" ? Words.t("rep.inPt") : Words.t("rep.inEn");
    }
    var kids = [];
    if (rows && r.basis === "activity") {
      kids.push(el("p", { cls: "report-thin", "data-report-thin": "" }, [icon("i-pulse"),
        el("span", { text: Words.t("rep.thin", { name: p.name }) })]));
    }
    if (rows) {
      var done = rows.done;
      if (r.checked_at && r.at && r.checked_at > r.at) {
        done = { points: [Words.t("rep.unchanged", { when: reportWhen(r.at), checked: reportAt(r.checked_at) })],
                 quiet: true, unchanged: true };
      }
      var shown = state.reportShown[p.id];
      var fresh = shown !== undefined && shown !== r.at;
      state.reportShown[p.id] = r.at;
      var list = el("ul", { cls: "plain report-list", "data-fresh": fresh ? "" : null,
                            "data-unchanged": done && done.unchanged ? "" : null },
        REPORT_ROWS.map(function (k) { return reportRow(k[0], k[1], k[0] === "done" ? done : rows[k[0]], r.lang); }));
      if (fresh) {
        window.requestAnimationFrame(function () {
          window.requestAnimationFrame(function () { list.removeAttribute("data-fresh"); });
        });
      }
      kids.push(list);
    } else {
      state.reportShown[p.id] = null;
      kids.push(el("p", { cls: "dblock-note", "data-report-empty": "", text: Words.t("rep.none") }));
    }
    var st = reportStatus(p, rep, r);
    // The drawer is drawn again on every update, so the status line is a new element each
    // time; a change of its words is also said through the drawer's own live region, which
    // stays (#drawer-announce).
    var said = state.reportSaid;
    if (said && said.pid === p.id && said.text !== st.text) {
      document.getElementById("drawer-announce").textContent = st.text;
    }
    state.reportSaid = { pid: p.id, text: st.text };
    kids.push(el("div", { cls: "report-foot" }, [
      refreshButton(p, rep, r),
      el("p", { cls: "report-status", role: "status", "aria-live": "polite", "data-report-status": st.kind },
         st.warn ? [icon("i-warning"), el("span", { text: st.text })] : [st.text])
    ]));
    return dblock("report", "i-report", Words.t("rep.title"), null, kids, null, stamp);
  }

  // "v2, v1 was at about 14%, an estimate" once the plan changed, else null.
  function planWords(p) {
    if (!(p.plan_version > 1)) return null;
    var prev = p.previous_plan;
    if (!prev) return "v" + p.plan_version;
    var v = { v: p.plan_version, prev: prev.version, pct: prev.progress };
    return prev.progress === null || prev.progress === undefined ? Words.t("plan.wasNotMeasured", v) : Words.t("plan.wasAt", v);
  }

  function weekBlocks(p, b) {
    var out = [];
    ((b.schedule || {}).week || []).forEach(function (day) {
      day.blocks.forEach(function (bl) {
        if (bl.project === p.id) out.push(shortDay(day.date) + " " + Words.t("sched.range", { start: bl.start, end: bl.end }));
      });
    });
    return out;
  }

  function milestoneList(p) {
    return el("ul", { cls: "ms-list" }, (p.milestones || []).map(function (m) {
      return el("li", null, [
        stIcon(m.done ? "done" : "idle"), el("span", { cls: "ms-title", text: m.title }),
        m.done ? null : m.overdue ? overdueTag(Words.t("card.overdue"))
          : m.due ? el("span", { cls: "entry-time", text: Words.t("panel.due", { day: dayLabel(m.due, true) }) }) : null
      ]);
    }));
  }

  // 2. Where it stands: milestones with the list folded, this week (the last move only: no counts of
  // prompts, replies, files or agent runs, M7 Step 3f); blocks only when set.
  // "6 of 8 done; plan v2, v1 was at 14%", or null without milestones.
  function milestoneWords(p) {
    if (!p.milestones_total) return null;
    var plan = planWords(p);
    var v = { done: p.milestones_done, total: p.milestones_total, plan: plan };
    return plan ? Words.t("ms.doneOfPlan", v) : Words.t("ms.doneOf", v);
  }

  function standsBlock(p, b) {
    var plan = planWords(p);
    var last = p.last_activity ? Words.t("live.lastMoveAgo", { ago: ago(p.last_activity) }) : null;
    var blocks = weekBlocks(p, b);
    // M7 Step 12 (look 6): the hand-written facts (Phase, Next step, Deadline from data/projects.yaml) left; the
    // panel's top line comes from the team file instead (panelHead). The block is a folded row (projectPage), its
    // peek how long ago the last move was (the words "last move" stay on the This week row only).
    return dblock("stands", "i-calendar", Words.t("stands.title"), p.last_activity ? ago(p.last_activity) : null, [el("div", { cls: "plain" }, [
      p.milestones_total
        ? factRow(Words.t("more.milestones"), [milestoneWords(p),
                                 fold("milestones", Words.t("stands.showThe", { n: p.milestones_total }), [milestoneList(p)], "ms-details")],
                  "milestones")
        : factRow(Words.t("stands.plan"), plan, "plan"),
      factRow(Words.t("stands.week"), p.week && last ? lastMoveLine(p)
        : last ? Words.t("stands.noneThisWeek", { last: last }) : Words.t("card.noActivity"), "week"),
      factRow(Words.t("stands.blocks"), blocks.join("; "), "blocks")
    ].filter(Boolean))]);
  }

  // "Do today: busy this week." and, when recent work decided every lane, the sentence that
  // says so.
  function laneWords(p, b) {
    if (!p.lane) return null;
    // M7 Step 4b.1 round 3 (item 4): the Lane line never names a lane the page does not show. With
    // SHOW_DO_TODAY off, a project in the today lane has no Lane line: a project sits in one lane
    // only, so it has no other true lane to name
    if (p.lane === "today" && !SHOW_DO_TODAY) return null;
    var meta = LANES.filter(function (x) { return x.key === p.lane; })[0];
    var reason = String(p.lane_reason || "").replace(/[.\s]+$/, "");
    var why = p.why || [];
    var s = (meta ? meta.title : p.lane) + (reason ? ": " + reason : "") + ".";
    return (b.lanes || {}).basis === "fallback" && why.length ? s + " " + why[why.length - 1] : s;
  }

  // Under the drawer gauge: the scanner's estimate with its label; any other progress note as
  // written, unless it only says what the Milestones row says.
  function basisLine(p) {
    if (p.progress_source === "scan") {
      return el("span", { cls: "fact-sub", "data-basis": "scan" }, [
        el("span", { cls: "label", text: Words.t("why.scanner") }), p.progress_note || ""]);
    }
    var note = p.progress_note;
    if (!note || sameLine(note, milestoneWords(p))) return null;
    return el("span", { cls: "fact-sub", "data-basis": "note", text: note });
  }

  // 3. Why it is in this lane: the gauge, its basis (the scanner, or the progress note), the
  // lane with its reason, and this week's goal while the planner's text is not held back.
  function whyBlock(p, b) {
    var goal = !p.planner_held && p.suggestion && p.suggestion.this_week_goal;
    return dblock("why", "i-arrow", Words.t("why.title"), null, [el("div", { cls: "plain" }, [
      el("div", { cls: "why-bar" }, [bar(p, false), basisLine(p)]),
      factRow(Words.t("why.lane"), laneWords(p, b), "lane"),
      factRow(Words.t("why.goal"), goal || null, "goal")
    ].filter(Boolean))]);
  }

  function rosterItem(x, critic) {
    if (typeof x === "string") return el("li", null, [el("span", { cls: "who", text: x })]);
    return el("li", null, [
      el("span", { cls: "who" }, [x.name, critic ? el("span", { cls: "role-tag critic-mark", text: Words.t("roster.critic") }) : null]),
      x.description ? el("span", { cls: "why", title: x.description_full || x.description, text: x.description }) : null
    ]);
  }

  // Planned agents by name with their state (the not started ring while asleep), then "all
  // asleep" when nobody is awake.
  function plannedLine(p, b) {
    var list = (p.roster || {}).planned_agents || [];
    if (!list.length) return null;
    var live = hookIsLive(b);
    var seen = {};
    (p.agents_live || []).forEach(function (a) { seen[a.name] = a.state; });
    var awake = false;
    var names = list.map(function (x) {
      var name = typeof x === "string" ? x : x.name;
      var st = live ? seen[name] : null;
      var kind = st && st !== "sleeping" ? stateKind(st) : "idle";
      if (kind !== "idle") awake = true;
      return el("span", { "data-planned": name, title: kind === "idle" ? Words.t("state.sleeping") : stateText(st) }, [stIcon(kind), name]);
    });
    return el("p", { cls: "planned-line", "data-planned-line": "" },
              [el("span", { cls: "label", text: Words.t("team.planned") })].concat(names, awake ? [] : [el("span", { text: Words.t("team.allAsleep") })]));
  }

  // M7 Step 5b round 6 (2026-11-05: "the small map only adds; nothing the person had
  // disappears"): a board project whose small team file the starter wrote keeps the agents the
  // drawer listed before it (the roster's agents and critics, then the planned ones), under the new
  // rows, in the same elements as with no team file.
  function ownAgents(p, b) {
    var r = p.roster || {};
    var people = (r.agents || []).map(function (x) { return rosterItem(x, false); })
      .concat((r.critics || []).map(function (x) { return rosterItem(x, true); }));
    return [people.length ? el("ul", { cls: "plain", "data-roster-agents": "" }, people) : null,
            plannedLine(p, b)].filter(Boolean);
  }

  // The team file did not pass the check: its problems, each with its line, never a map.
  function brokenTeam(team) {
    var errs = team.errors || [];
    return [
      el("section", { cls: "team-card", "data-team-card": "", "data-team-broken": "", "aria-label": Words.t("team.fileProblems") }, [
        el("p", { cls: "team-status team-problems", "data-team-problems": String(errs.length) },
           // 4b.1 round 2 (section 14.6): never "has 0 problems"
           [icon("i-warning"), errs.length ? Words.tn("team.fileHas", errs.length) : Words.t("team.fileFailed")]),
        el("p", { cls: "small", text: Words.t("team.fixIn", { file: team.file }) })
      ]),
      groupHead(Words.t("team.problems"), errs.length),
      el("ul", { cls: "plain team-errors", "data-team-errors": "" }, errs.map(function (e) {
        return el("li", { "data-team-error": String(e.line) }, [
          el("p", { cls: "err-where", text: e.path + ":" + e.line }),
          e.text ? el("code", { cls: "err-line", text: String(e.text).trim() }) : null,
          el("p", { cls: "entry-facts", text: e.reason })
        ]);
      }))
    ];
  }

  // 4. Team. A sound team file: "Preview:" and the counts (Preview stays until Step 4 matches
  // agents to sessions), the legend and the map (on a phone the list, folded), the phases
  // folded, the working rule; the agent box opens from a node. No team file: the roster's
  // agents and critics with what each is for, and the planned agents. No fake map.
  // The runs on the map that light no role (not in the plan, or role not clear), as the map head
  // counts them.
  function offPlanCount(tl) { return ((tl && tl.nodes) || []).filter(function (n) { return n.kind === "run"; }).length; }

  // The feed's step mismatch flags as one note in the Team block, or null.
  function teamFlagNote(tl, team) {
    return stepFlags(tl).length
      ? el("div", { cls: "step-flag is-note", role: "alert", "data-step-flag": "" }, [icon("i-warning"),
          el("span", { text: flagLines(stepFlags(tl), team.current_step_id || null).join(" ") })])
      : null;
  }
  function teamBlock(p, b) {
    var team = p.team;
    var rule = (p.roster || {}).schedule;
    var kids;
    if (!team || !team.ok) state.teamBox = null;
    if (!team) {
      var r = p.roster || {};
      var people = (r.agents || []).map(function (x) { return rosterItem(x, false); })
        .concat((r.critics || []).map(function (x) { return rosterItem(x, true); }));
      kids = [el("p", { cls: "no-team", "data-no-team": "", text: unnamedPlanning(p)
                ? Words.t("team.mapOnceNamed")
                : Words.t("team.noMap", { name: p.name }) }),
              people.length ? el("ul", { cls: "plain", "data-roster-agents": "" }, people) : null,
              plannedLine(p, b)];
    } else if (!team.ok) {
      kids = brokenTeam(team);
    } else if (splitWide()) {
      // M7 Step 12 (look 6, docs/night/12-designer-r3.md): beside the map the Team block is a folded row; its counts,
      // the step's time and the row per role left (the map and the List show every role). What stays: the step flag
      // note, the agents a starter-made team file keeps from before, the working rule. Nothing to show: no row.
      // The agents a starter-made team file keeps from before stay on screen as they were (M7 Step 5b round 6,
      // 2026-11-05: "nothing the person had disappears"), and a step flag note is an alert, so a block
      // holding either is not folded; the working rule alone is a folded row.
      state.teamBox = null;
      var own = team.made_by_starter ? ownAgents(p, b) : [], flag = teamFlagNote(teamLive(p, b), team);
      kids = [flag].concat(own).filter(Boolean);
      if (rule) kids.push(el("p", { cls: "dblock-note", "data-working-rule": "" }, [el("b", { text: Words.t("team.rule") }), " " + rule]));
      if (!kids.length) return null;
      var blk = dblock("team", "i-team", Words.t("team.title"), null, kids, "roster-group");
      return own.length || flag ? blk : foldBlock(blk, "team-block", 0);
    } else {
      // The drawer alone (below the split width, no map beside it): the counts and one row per role, as before.
      // The box of an agent that left the file closes.
      if (state.teamBox && (state.teamBox.pid !== p.id || !agentNamed(team, state.teamBox.name))) state.teamBox = null;
      var phases = team.phases || [];
      var current = currentPhase(team);
      var n = (team.agents || []).length;
      var nUnused = (team.unused || []).length;
      var tl = teamLive(p, b);
      var flagNote = teamFlagNote(tl, team);
      // M7 Step 4b: "Preview" only for a team none of whose roles has ever run; else the live counts.
      var lc = tl && tl.ever_ran && tl.counts ? tl.counts : null;
      // M7 Step 4b.1 (section 8, 4b open item 5): one count rule: "waiting on you" and "working"
      // always, 0 included, in that order; every other count only above 0.
      var cnt = lc ? lc : { waiting: 0, working: 0, finished: 0, stopped: 0, quiet: 0, idle: n - nUnused, unused: nUnused };
      // 4b.2.1 round 2: the waiting boxes by kind (the server's wait_counts; an older feed: every one a reply)
      var wc = lc && tl.wait_counts ? tl.wait_counts : { permission: 0, question: 0, reply: cnt.waiting || 0 };
      var st4t = stepTimeWords(tl && tl.step_time, team.current_step_id || null);
      var model = mapModel(p, b);
      var sel = state.splitSel && state.splitSel.pid === p.id ? state.splitSel.id : "";
      kids = [flagNote, el("div", { cls: "team-tools" }, [
        el("p", { cls: "team-counts team-sum", "data-team-counts": "", "data-live-counts": lc ? "" : null }, [
          lc ? null : el("span", { cls: "preview-word", text: Words.t("team.preview") }),
          // 4b.2.1 round 2 (build note 12b, the owner's yes): the three "your move" kinds each only above 0
          // (needs your approval, is asking you a question, waiting for your reply; the server's wait_counts,
          // a feed without them counts every waiting box as a reply); "nothing needs you" when all are 0
          wc.permission ? el("span", { "data-count": "permission" }, [stIcon("needs"), Words.waitCount("permission", wc.permission)]) : null,
          wc.question ? el("span", { "data-count": "question" }, [stIcon("needs"), Words.waitCount("question", wc.question)]) : null,
          wc.reply ? el("span", { "data-count": "reply" }, [stIcon("turn"), Words.waitCount("reply", wc.reply)]) : null,
          // M7 Step 4b.2 (item G): a chat the card counts that no box shows waiting, by its kind
          lc && tl.other_waiting > 0 ? otherChats(tl) : null,
          !(wc.permission || wc.question || wc.reply || (lc && tl.other_waiting > 0))
            ? el("span", { cls: "none-needs", "data-count": "none" }, [NONE_NEEDS]) : null,
          el("span", null, [stIcon("work"), Words.t("count.working", { n: cnt.working })]),
          cnt.finished ? el("span", null, [stIcon("done"), Words.tn("count.finished", cnt.finished)]) : null,
          cnt.stopped ? el("span", null, [stIcon("stopped"), Words.tn("count.stopped", cnt.stopped)]) : null,
          cnt.quiet ? el("span", null, [stIcon("quiet"), Words.tn("count.quiet", cnt.quiet)]) : null,
          cnt.idle ? el("span", null, [stIcon("idle"), Words.tn("count.notStarted", cnt.idle)]) : null,
          cnt.unused ? el("span", { "data-count": "unused" }, [stIcon("unused", true), Words.t("count.unused", { n: cnt.unused })]) : null,
          // round 3 (item 11): the map head counts a run off the plan in its state ("5 working");
          // the drawer counts roles, so it says the rest
          offPlanCount(tl) ? el("span", { "data-count": "off" }, [Words.t("count.offPlan", { n: offPlanCount(tl) })]) : null
        ])]),
        // M7 Step 4b.1 (item H, section 7): the step's time left, labelled estimate
        st4t ? el("div", { cls: "step-time", "data-step-time": "" }, [el("p", { cls: "st-line1", text: st4t.line1 }),
                                                                    st4t.line2 ? el("p", { cls: "st-line2", text: st4t.line2 }) : null]) : null,
        // M7 Step 4b.1 (item G, section 6): one row per role, the full map's list row; the small map
        // of 3e and its level boxes leave ("one fact, one place")
        model && window.CrewFullMap && window.CrewFullMap.rows
          ? el("div", { cls: "fm fm-embed team-list", "data-team-list": "" }, [window.CrewFullMap.rows(model, {
              sel: sel, onPick: function (id) { pickSplit(p.id, id, "row"); } })]) : null
      ].concat(team.made_by_starter ? ownAgents(p, b) : [], [
        // M7 Step 8: the Phases fold that stood here moved out, right above this block (phasesFold)
      ]);
    }
    if (rule) kids.push(el("p", { cls: "dblock-note", "data-working-rule": "" }, [el("b", { text: Words.t("team.rule") }), " " + rule]));
    return dblock("team", "i-team", Words.t("team.title"), null, kids, "roster-group");
  }

  // A to-do line that starts with the list's "Tell Claude:" gets it in bold (the line is the list's own words).
  function tellItem(t) {
    var head = Words.t("tell.label"), s = String(t);
    return el("li", { cls: "tell" }, s.indexOf(head) === 0 ? [el("b", { text: head }), " " + s.slice(head.length).replace(/^\s+/, "")] : [s]);
  }

  // The project's one live line: who is at work by state, or that no session was seen in
  // the last two hours (the full rows are in Who is awake; the last move is on This week).
  function liveLine(p, b) {
    var lp = ((b.live || {}).projects || []).filter(function (x) { return x.id === p.id; })[0];
    if (!lp) {
      return el("p", { cls: "live-line", "data-live-line": "none" }, [el("span", null, [stIcon("idle"), Words.t("live.noSessionHours")])]);
    }
    var parts = hookIsLive(b) ? countParts(liveCounts([lp])) : [];
    var spans = parts.length
      ? parts.map(function (c, i) { return el("span", null, [stIcon(c[0]), i ? c[1] : Words.t("live.nowPrefix", { what: c[1] })]); })
      : [el("span", null, [stIcon("idle"), Words.t("live.nowNobody")])];
    return el("p", { cls: "live-line", "data-live-line": parts.length ? "awake" : "quiet" }, spans);
  }

  // 5. Skills used in this project (M7 Step 9b, docs/night/9b-design-note.md section 1): grouped by the role
  // box that used each skill (roster.skill_uses: skill, role, run, step, ts; one entry per skill and run), roles
  // by their uses, high first. The first 3 roles show their top 2 skills; the rest fold under "Show all N
  // roles". A use with no role, and a skill known only by name (older data), sit under "not recorded"; a name
  // alone has no meter and no second line. Then the repos, what to tell Claude, and the live line.
  var SKILL_ROLES_SHOWN = 3, SKILLS_PER_ROLE = 2, NOT_RECORDED = "not recorded";
  function skillGroups(r) {
    var by = {}, order = [];
    function group(role) {
      if (!by[role]) { by[role] = { role: role, skills: {}, list: [], total: 0 }; order.push(role); }
      return by[role];
    }
    (r.skill_uses || []).forEach(function (u) {
      if (!u || typeof u.skill !== "string" || !u.skill) return;
      var g = group(typeof u.role === "string" && u.role ? u.role : NOT_RECORDED);
      var s = g.skills[u.skill];
      if (!s) { s = g.skills[u.skill] = { name: u.skill, uses: 0, last: null }; g.list.push(s); }
      s.uses++;
      g.total++;
      if (!s.last || String(u.ts || "") > String(s.last.ts || "")) s.last = u;
    });
    var used = {};
    order.forEach(function (k) { by[k].list.forEach(function (s) { used[s.name] = true; }); });
    (r.skills || []).forEach(function (x) {
      var name = typeof x === "string" ? x : x && x.name;
      if (typeof name !== "string" || !name || used[name]) return;
      used[name] = true;
      var g = group(NOT_RECORDED);
      g.list.push(g.skills[name] = { name: name, uses: 0, last: null, bare: true });
    });
    var groups = order.map(function (k) { return by[k]; });
    groups.forEach(function (g) {
      // most uses first; between equals the newest use first, then by name
      g.list.sort(function (a, b) {
        var ta = String((a.last && a.last.ts) || ""), tb = String((b.last && b.last.ts) || "");
        return b.uses - a.uses || (ta < tb ? 1 : ta > tb ? -1 : 0) || (a.name < b.name ? -1 : a.name > b.name ? 1 : 0);
      });
    });
    // roles by their uses, high first; "not recorded" last among equals
    groups.sort(function (a, b) { return b.total - a.total || (a.role === NOT_RECORDED) - (b.role === NOT_RECORDED); });
    return groups;
  }
  function stepChip(step) { return el("span", { cls: "step-chip", text: String(step) }); }
  function skillRow(s, top) {
    var kids = [el("span", { cls: "sk-name", title: s.name }, [el("span", { cls: "sk-text", text: s.name })])];
    if (!s.bare) {
      var fill = el("i");
      fill.style.width = Math.max(4, Math.round(100 * s.uses / Math.max(1, top))) + "%";
      kids.push(el("span", { cls: "sk-uses" }, [el("span", { cls: "meter", "aria-hidden": "true" }, [fill]),
                                                Words.tn("skills.uses", s.uses)]));
      var step = s.last && s.last.step;
      if (step) kids.push(el("span", { cls: "sk-last", title: Words.t("skills.lastUsedIn", { step: step }) }, [Words.t("skills.lastUsed"), stepChip(step)]));
    }
    return el("li", { cls: "sk" + (s.bare ? " sk-bare" : ""), "data-skill": s.name }, kids);
  }
  function skillRole(g, list, top) {
    var n = g.list.filter(function (s) { return !s.bare; }).length;
    // data-skill-role keeps the group's key (a role name, or NOT_RECORDED); the tag shows it in words
    return el("div", { cls: "sk-role", "data-skill-role": g.role }, [
      el("p", { cls: "sk-role-head" }, [el("span", { cls: "role-tag", text: g.role === NOT_RECORDED ? Words.t("skills.notRecorded") : g.role }),
        el("span", { cls: "sk-role-sum", text: g.total ? Words.tn("skills.count", n) + ", " + Words.tn("skills.uses", g.total)
                                                       : Words.tn("skills.count", g.list.length) })]),
      el("ul", { cls: "plain sk-list" }, list.map(function (s) { return skillRow(s, top); }))
    ]);
  }
  function skillsBlock(p, b) {
    var r = p.roster || {};
    var repos = r.repos || [];
    var groups = skillGroups(r);
    var top = 0, total = 0, names = {};
    groups.forEach(function (g) {
      total += g.total;
      g.list.forEach(function (s) { top = Math.max(top, s.uses); names[s.name] = true; });
    });
    var count = Object.keys(names).length;
    var shown = groups.slice(0, SKILL_ROLES_SHOWN).map(function (g) { return skillRole(g, g.list.slice(0, SKILLS_PER_ROLE), top); });
    var rest = [];
    groups.forEach(function (g, i) {
      var more = i < SKILL_ROLES_SHOWN ? g.list.slice(SKILLS_PER_ROLE) : g.list;
      if (more.length) rest.push(skillRole(g, more, top));
    });
    var todo = unnamedPlanning(p) || !SHOW_TODO_CLAUDE ? [] : (!p.done && !p.next_step ? [Words.t("skills.tellNext", { name: p.name })] : [])
      .concat((p.detail || {}).add || []);
    var stamp = [count ? Words.tn("skills.count", count) : null, total ? Words.tn("skills.uses", total) : null,
                 repos.length ? Words.tn("skills.repos", repos.length) : null].filter(Boolean).join(", ");
    // M7 Step 8 (section 2): "Skills used in this project", folded
    return foldBlock(dblock("skills", "i-gear", SHOW_TODO_CLAUDE ? Words.t("skills.titleTodo") : Words.t("skills.title"), stamp, [
      groups.length ? null : el("p", { cls: "sk-empty", "data-skills-empty": "",
                                       text: Words.t("skills.empty") }),
      groups.length ? el("div", { cls: "sk-groups" }, shown) : null,
      rest.length ? fold("skills", Words.tn("skills.showAllRoles", groups.length), rest, "skills-more") : null,
      repos.length ? el("ul", { cls: "plain compact sk-repos" }, repos.map(function (name) {
        return el("li", null, [el("span", { cls: "who", text: name }), el("span", { cls: "why", text: Words.t("skills.repo") })]);
      })) : null,
      todo.length ? el("p", { cls: "label", text: Words.t("skills.todo") }) : null,
      todo.length ? el("ul", { cls: "plain tight tell-list" }, todo.map(tellItem)) : null,
      liveLine(p, b)
    ], "roster-group"), "skills-block", 0);
  }

  // M7 Step 8 (section 2): a drawer block folded under its own title: only the title row shows (its
  // stamp at the right, and the orange "N for you" badge when n > 0) until it is clicked. Opened, the
  // block's insides are as they were. It stays open across live updates (state.folds), like fold().
  function foldBlock(sec, key, n) {
    var h = sec.querySelector(".group-title");
    if (!h) return sec;
    if (n > 0) {
      h.insertBefore(el("span", { cls: "for-you", "data-for-you": String(n) }, [icon("i-warning"), Words.t("forYou.n", { n: n })]),
                     h.querySelector(".dblock-src"));
    }
    var sum = el("summary", { "data-fold-summary": key }, [icon("i-chevron"), h]);
    var d = el("details", { cls: "fold dfold", "data-fold": key, open: !!state.folds[key] }, [sum]);
    while (sec.firstChild) d.appendChild(sec.firstChild);
    sec.appendChild(d);
    sec.setAttribute("data-folded", "");
    d.addEventListener("toggle", function () { state.folds[key] = d.open; });
    return sec;
  }
  // M7 Step 8 round 2 (section 8.5, N5): the same orange badge after the drawer title, a button (44 px hit
  // area) that opens the Report fold, scrolls it into view (no smooth scroll under reduced motion) and moves
  // the focus to its summary.
  function forYouJump(n, box) {
    return el("button", { type: "button", cls: "for-you-jump", "data-for-you-jump": String(n),
                          "aria-label": Words.t("forYou.jump", { n: n }),
                          onclick: function () {
                            var d = box.querySelector('[data-block="report"] details.dfold');
                            if (!d) return;
                            d.open = true;
                            state.folds["report-block"] = true;
                            var still = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
                            var sum = d.querySelector("summary");
                            try { d.scrollIntoView({ block: "start", behavior: still ? "auto" : "smooth" }); } catch (e) { d.scrollIntoView(); }
                            if (sum) { try { sum.focus({ preventScroll: true }); } catch (e) { sum.focus(); } }
                          } },
              [el("span", { cls: "for-you", "data-for-you": String(n), "aria-hidden": "true" }, [icon("i-warning"), Words.t("forYou.n", { n: n })])]);
  }
  // The number of "You need to" points in the project's report (0 when the board wrote the row).
  function forYouCount(p, b) {
    if (!reportOn(b)) return 0;
    var you = ((p.report || {}).rows || {}).you;
    return you && !you.quiet ? (you.points || []).length : 0;
  }
  // M7 Step 12 (look 6 picture 2): the progress right under the top line, the gauge with its basis line as before;
  // no "Progress" title and no block of its own (it was M7 Step 8's labelled block).
  function progressBlock(p) {
    return el("div", { cls: "p-progress", "data-block": "progress" }, [el("div", { cls: "why-bar" }, [bar(p, false), basisLine(p)])]);
  }
  // M7 Step 9b (design note section 2): the step chart, option A. Each step in the folded Phases list has a
  // Chart button that opens the chart under its row: per round a table (Agent, What it does, Why), then the end
  // (Checklist, Approval, Snapshot, Step done). The rounds come from the server (card.step_charts, built with the
  // starter's own chart_roles, server/stepchart.py); each role's word from its runs of that step and round in the
  // team feed. Approval is the owner's ("yours", yellow) only when the step really waits for them (9b round 2,
  // B1): the last planned round has run for every role in it, each role's newest run of that round finished,
  // nothing of the step is working, the last round's reviewer did not send the work back, and the step is not
  // marked done. Several charts may be open; each stays open across live updates (state.folds "chart-<id>").
  function stepRuns(p, role) {
    var bx = ((p.team_live || {}).boxes || {})[role] || {};
    var rows = (bx.history || []).slice(), seen = {};
    (bx.earlier_steps || []).forEach(function (s) { rows = rows.concat((s && s.rows) || []); });
    return rows.filter(function (h) {
      if (!h || h.kind !== "run" || seen[h.agent]) return false;
      seen[h.agent] = true;
      return true;
    });
  }
  // The runs of one role in one step and round, newest first, matched the way the board matches them
  // (server/teamlive.py): a run with no round counts as round 1; a step with no id takes, while it is the
  // current one, the runs that name no step and started since the step was set (with no time set, only the
  // runs still going).
  function roundRuns(p, sid, role, round, stepNow) {
    var since = (p.team_live || {}).since || "";
    return stepRuns(p, role).filter(function (h) {
      if ((h.round || 1) !== round) return false;
      if (sid) return h.step != null && String(h.step).toLowerCase() === String(sid).toLowerCase();
      if (!stepNow || h.step != null || h.step_unclear) return false;
      return since ? (h.started || "") >= since : h.status === "working" || h.status === "waiting";
    }).sort(function (a, b) { return (b.started || "").localeCompare(a.started || ""); });
  }
  // {word, through, verdict} of one chart row: through when the role's newest run of that round finished;
  // verdict is that run's own verdict. The supervisor is the chat: working while its step is the current one
  // and its chat works, waits on an agent or waits on the owner (box state "working" or "waiting").
  function roleWord(p, sid, row, round, stepDone, stepNow) {
    if (row.kind === "supervisor") {
      var st = (((p.team_live || {}).boxes || {})[row.role] || {}).state;
      return { word: stepDone ? "done" : stepNow && (st === "working" || st === "waiting") ? "working" : "not started" };
    }
    var mine = roundRuns(p, sid, row.role, round, stepNow);
    var newest = mine[0] || null, w;
    if (mine.some(function (h) { return h.status === "working" || h.status === "waiting"; })) w = "working";
    else if (mine.some(function (h) { return h.status === "finished"; })) w = "done";
    else if (mine.length) w = "stopped";
    else w = stepDone ? "done" : "not started";
    return { word: w, through: !!newest && newest.status === "finished", verdict: newest ? newest.verdict : null, run: newest };
  }
  // A done step shows only the roles that really ran in it (9b round 2, S5): a role parked on an old step
  // with no run of it never makes a chart. The supervisor stays when anyone else ran; no one ran: no chart.
  function ranChart(p, ch) {
    var rounds = (ch.rounds || []).map(function (rd) {
      return { n: rd.n, rows: (rd.rows || []).filter(function (row) {
        return row.kind === "supervisor" || roundRuns(p, ch.id, row.role, rd.n, false).length > 0;
      }) };
    });
    var ran = rounds.some(function (rd) { return rd.rows.some(function (row) { return row.kind !== "supervisor"; }); });
    if (!ran) return null;
    return { id: ch.id, carried: ch.carried, rounds: rounds.filter(function (rd) {
      return rd.rows.some(function (row) { return row.kind !== "supervisor"; });
    }) };
  }
  var WORD_KIND = { "done": "done", "working": "work", "not started": "idle", "stopped": "stopped" };
  // The row's word on screen; w stays the state key (data-word, WORD_KIND), never read back from the screen.
  function chartWord(w) {
    return w === "done" ? Words.t("chart.wDone") : w === "working" ? Words.t("state.working")
      : w === "stopped" ? Words.t("state.stopped") : Words.t("chart.wNotStarted");
  }
  // Step 17: the chart lists round 1 only, so a later round the step's roles ran in decides the person's check:
  // the newest such round is through when none of its runs goes, each role's newest run in it finished and none
  // was sent back. {going, through, roles} of that round, or null when no role ran past the chart's last round.
  function laterRound(p, ch, last, stepDone, stepNow) {
    var rows = [], top = 0;
    (ch.rounds || []).forEach(function (rd) {
      (rd.rows || []).forEach(function (row) {
        if (row.kind !== "supervisor" && !rows.some(function (r) { return r.role === row.role; })) rows.push(row);
      });
    });
    rows.forEach(function (row) {
      stepRuns(p, row.role).forEach(function (h) { if ((h.round || 1) > top) top = h.round || 1; });
    });
    for (var n = top; n > (last || 0); n--) {
      var got = { going: false, through: true, roles: 0 };
      rows.forEach(function (row) {
        if (!roundRuns(p, ch.id, row.role, n, stepNow).length) return;
        var info = roleWord(p, ch.id, row, n, stepDone, stepNow);
        got.roles++;
        if (info.word === "working") got.going = true;
        if (!info.through || info.verdict === "sent_back") got.through = false;
      });
      if (got.roles) return got;
    }
    return null;
  }
  function chartPanel(p, title, ch, stepDone, stepNow) {
    var last = (ch.rounds || []).length ? ch.rounds[ch.rounds.length - 1].n : null;
    var going = false, through = true, lastRoles = 0;
    var rounds = (ch.rounds || []).map(function (rd) {
      var rid = null;                     // M7 Step 10: the round's id, from a run of the plain round (never made up)
      var rows = (rd.rows || []).map(function (row) {
        var info = roleWord(p, ch.id, row, rd.n, stepDone, stepNow), w = info.word;
        if (row.kind !== "supervisor") {
          if (w === "working") going = true;
          if (rd.n === last) {
            lastRoles++;
            if (!info.through || info.verdict === "sent_back") through = false;
          }
        }
        var k = WORD_KIND[w] || "idle";
        // M7 Step 10 (today-check item 1): a reviewer's row says its verdict on a third line; none yet, no chip
        var chips = info.run ? verdictChips(info.verdict, info.run.verdict_must, info.run.verdict_notes) : [];
        if (!rid && info.run && info.run.round_id && !roundPart(info.run.round_id)) rid = info.run.round_id;
        // M7 Step 10d (carry-over 4): a verdict of a lettered round ("8b") names its round id beside its chips
        var lettered = chips.length && info.run && roundPart(info.run.round_id) ? info.run.round_id : null;
        return el("tr", { cls: k === "work" ? "is-work" : null, "data-chart-role": row.role, "data-word": w }, [
          el("td", null, [el("span", { cls: "ct-who" }, [stIcon(k, true), el("span", { text: row.role })]),
                          el("span", { cls: "ct-word st-" + k + "-t", text: chartWord(w) }),
                          chips.length ? el("span", { cls: "ct-chip", "data-chart-verdict": info.verdict }, chipsEl(chips).concat(
                            lettered ? [el("span", { cls: "ct-rid", "data-chart-row-rid": "", text: lettered })] : [])) : null]),
          el("td", { text: row.what }), el("td", { text: row.why })
        ]);
      });
      var label = ch.id ? Words.t("chart.labelStep", { step: ch.id, n: rd.n }) : Words.t("chart.label", { title: title, n: rd.n });
      return el("div", { cls: "ct-round", "data-chart-round": String(rd.n) }, [
        el("p", { cls: "round-h" }, [Words.t("chart.round", { n: rd.n }), rid ? el("span", { cls: "ct-rid", "data-chart-rid": "", text: rid }) : null,
                                     el("span", { cls: "dblock-src", text: Words.tn("chart.roles", rows.length) })]),
        el("table", { cls: "ct" }, [
          el("caption", { cls: "sr-only", text: label }),
          el("colgroup", null, [el("col", { cls: "ct-a" }), el("col"), el("col")]),
          el("thead", null, [el("tr", null, [el("th", { scope: "col", text: Words.t("chart.agent") }), el("th", { scope: "col", text: Words.t("chart.what") }),
                                             el("th", { scope: "col", text: Words.t("chart.why") })])]),
          el("tbody", null, rows)
        ])
      ]);
    });
    var later = laterRound(p, ch, last, stepDone, stepNow);
    if (later) {
      going = going || later.going;
      through = later.through;
      lastRoles = later.roles;
    }
    var waiting = !stepDone && !going && through && lastRoles > 0;
    // Step 17: the end is two cells, the person's own check and the done mark. data-end and data-word keep the
    // English keys; the cell shows the list's words. Index 0 is the person's check.
    var endWords = [Words.t("chart.endApproval"), Words.t("chart.endStepDone")];
    var end = ["Approval", "Step done"].map(function (name, i) {
      var yours = waiting && i === 0;
      var w = stepDone ? "done" : yours ? "yours" : "not yet";
      return el("div", { cls: "ct-end-cell" + (yours ? " is-yours" : ""), "data-end": name, "data-word": w }, [
        el("span", { cls: "ct-end-n" }, [yours ? icon("i-warning", "ct-yours-ic") : stIcon(stepDone ? "done" : "idle", true), endWords[i]]),
        el("span", { cls: "ct-end-w", text: stepDone ? Words.t("chart.wDone") : yours ? Words.t("chart.eYours") : Words.t("chart.eNotYet") })
      ]);
    });
    // M7 Step 10d (design section 6): a review loop of this step stopped on purpose (tools/stophere.py): after the last
    // round, the flag chip and the 4-line note (who and when, why, still open, where it went) of the step's newest
    // stop (by its time; the later record on a tie); an older stop of the same step one line under it, never lost
    var stops = ((p.team || {}).stops || []).map(function (s, i) { return { s: s, i: i }; })
      .filter(function (x) { return x.s && ch.id && sameStepId(x.s.step, ch.id); })
      .sort(function (a, b) { var ta = String(a.s.at || ""), tb = String(b.s.at || ""); return ta < tb ? -1 : ta > tb ? 1 : a.i - b.i; })
      .map(function (x) { return x.s; });
    var stopEl = stops.length ? stopNote(stops[stops.length - 1], stops.slice(0, -1).reverse()) : null;
    return el("li", { cls: "chart-panel", "data-chart": ch.id || title }, [
      ch.carried ? el("p", { cls: "ct-note", text: Words.t("chart.carried") }) : null
    ].concat(rounds, [stopEl, el("p", { cls: "round-h", text: Words.t("chart.end") }), el("div", { cls: "ct-end", "data-chart-end": "" }, end)]));
  }
  var STOP_ROLES = /^(supervisor|overseer|critic|skeptic|builder|designer|auditor)$/i;
  function stopNote(s, older) {
    var who = String(s.by || "");
    who = STOP_ROLES.test(who) ? Words.t("stop.byRole", { role: typeWordOf(who) }) : who;
    return el("div", { cls: "ct-stop", "data-stopped-here": String(s.round) }, [
      el("span", { cls: "stop-flag" }, [icon("i-flag"), Words.t("stop.here")]),
      el("dl", { cls: "stop-note", "aria-label": Words.t("stop.hereAfter", { n: s.round }) }, [
        el("dt", { text: Words.t("stop.who") }), el("dd", { "data-stop": "who", text: Words.t("stop.whoLine", { who: who, n: s.round, when: dayTime(s.at) }) }),
        el("dt", { text: Words.t("chart.why") }), el("dd", { "data-stop": "why", text: s.why || "" }),
        el("dt", { text: Words.t("stop.open") }), el("dd", { "data-stop": "open", text: s.open || "" }),
        el("dt", { text: Words.t("stop.went") }), el("dd", { "data-stop": "went", text: s.went || "" })]),
      (older || []).length ? el("ul", { cls: "stop-older", "data-stops-older": String(older.length) }, older.map(function (o) {
        return el("li", { "data-stop-older": String(o.round), text: Words.t("stop.older", { n: o.round, when: dayTime(o.at), why: o.why || "" }) });
      })) : null]);
  }
  // Step 13c: a role TYPE (supervisor, critic, ...) is said in the page's language; a role NAME people chose stays as written.
  // Step 13d: the rule is Words.role (page/lang.js), shared with the map and the design view. The stop note's "by" is
  // a type in any case ("Critic" stopped it), so it is lowered first, as before.
  function typeWordOf(w) { w = String(w).toLowerCase(); return Words.role(w === "overseer" ? "supervisor" : w); }
  // M7 Step 8 (section 2): the folded Phases list, moved from inside Team to right above it.
  function phasesFold(p) {
    var team = p.team;
    if (!team || !team.ok) return null;
    var phases = team.phases || [];
    var current = currentPhase(team);
    var charts = p.step_charts || {};
    var done = {};
    (team.milestones || []).forEach(function (m) { if (m && m.done) done[m.title] = true; });
    var items = [];
    phases.forEach(function (ph) {
      var on = ph === current, ch = charts[ph] && done[ph] ? ranChart(p, charts[ph]) : charts[ph];
      var key = "chart-" + ((ch && ch.id) || ph);
      var kind = done[ph] ? "done" : on ? "work" : "idle";
      var li = el("li", { cls: on ? "is-current" : null, "data-phase": ph, "aria-current": on ? "step" : null }, [
        stIcon(kind, true), el("span", { cls: "ph-name", text: ph }), on ? el("span", { cls: "role-tag", text: Words.t("phases.current") }) : null
      ]);
      items.push(li);
      if (!ch || !(ch.rounds || []).length) {
        li.appendChild(el("span", { cls: "ph-nochart", "data-no-chart": "", text: Words.t("phases.noChart") }));
        return;
      }
      var panel = null;
      var btn = el("button", { type: "button", cls: "chart-btn", "data-chart-btn": ch.id || ph, "aria-expanded": "false",
                               "aria-label": Words.t("phases.chartFor", { phase: ph }) }, [icon("i-report"), Words.t("phases.chart")]);
      function show(open) {
        btn.setAttribute("aria-expanded", open ? "true" : "false");
        if (open && !panel) {
          panel = chartPanel(p, ph, ch, !!done[ph], on);
          li.parentNode.insertBefore(panel, li.nextSibling);
        }
        if (panel) panel.hidden = !open;
      }
      btn.addEventListener("click", function () {
        state.folds[key] = btn.getAttribute("aria-expanded") !== "true";
        show(state.folds[key]);
      });
      li.appendChild(btn);
      if (state.folds[key]) {
        btn.setAttribute("aria-expanded", "true");
        panel = chartPanel(p, ph, ch, !!done[ph], on);
        items.push(panel);
      }
    });
    return el("div", { cls: "dblock dphases", "data-block": "phases" }, [
      fold("phases", Words.t("phases.title", { n: phases.length }), [
        el("ul", { cls: "plain tight team-phases" }, items),
        current ? null : el("p", { cls: "small team-phase-note", "data-phase-unclear": "",
                                   text: Words.t("phases.unclear") })
      ])]);
  }

  // M7 Step 12 part D (Step 11's archived roles): the roles a step change took off the map, as ONE folded row under
  // Phases in look 6's folded-row style, only when the team file holds at least one. Open, each role says its name,
  // role, model, the day it was archived and after which step, and when it last ran and in which step (the team
  // feed's facts from the run history), dimmed like history. Read only: nothing here edits the team file, and an
  // archived role never shows on the live map; bringing one back is a chat action, as the row's last line says.
  function archivedFold(p) {
    var team = p.team && p.team.ok ? p.team : null, base = (team && team.archived) || [];
    if (!base.length) return null;
    // round 12 (critic r11 note 4): until the team feed has come, the last-ran line is not drawn (never a "No run
    // recorded" that may be untrue)
    var fed = {}, phases = team.phases || [], ids = team.phase_ids || [], live = !!p.team_live;
    (((p.team_live || {}).archived) || []).forEach(function (a) { if (a && a.name) fed[a.name] = a; });
    function stepName(sid) {
      for (var i = 0; i < ids.length; i++) if (sameStepId(ids[i], sid)) return phases[i];
      return Words.t("arch.stepId", { id: sid });
    }
    var items = base.map(function (a) {
      var last = (fed[a.name] || {}).last_ran || null, at = last && last.at ? toDate(last.at) : null;
      // round 12 (skeptic r11 note 2): no readable time says so, never an empty end or a trailing comma
      var when = at ? shortDate(at.getFullYear() + "-" + (at.getMonth() + 1) + "-" + at.getDate(), true) : Words.t("arch.noTime");
      var ran = !last ? Words.t("arch.never")
        : last.step != null && last.step !== "" ? Words.t("arch.lastRan", { step: stepName(last.step), date: when })
        : Words.t("arch.lastRanNoStep", { date: when });
      var on = a.archived_on ? shortDate(a.archived_on, true) : "";
      return el("li", { cls: "arch-item", "data-archived": a.name }, [
        el("p", { cls: "arch-name", text: Words.role(a.name) }),
        el("p", { cls: "arch-meta" }, [Words.t("arch.role") + " " + Words.roleOf(a.role), " · ",
                                        Words.t("arch.engine") + " " + (a.model_name || Words.t("model.notRecorded"))]),
        on ? el("p", { cls: "arch-when", "data-archived-on": a.archived_on },
                [a.archived_after ? Words.t("arch.after", { date: on, step: a.archived_after }) : Words.t("arch.on", { date: on })]) : null,
        live ? el("p", { cls: "arch-last", "data-last-ran": last ? (last.step || "") : "none" }, [ran]) : null]);
    });
    return el("div", { cls: "dblock dphases darchived", "data-block": "archived" }, [
      fold("archived", Words.t("arch.title", { n: base.length }), [
        el("ul", { cls: "plain tight arch-list" }, items),
        el("p", { cls: "small arch-how", "data-archived-how": "", text: Words.t("arch.how") })])]);
  }

  // The blocks in order. M7 Step 8 (the owner
  // 2026-11-16): Progress, Where it stands, Phases, Team, Report (folded), Skills used (folded); Why it
  // is in this lane only while SHOW_WHY_BLOCK is on.
  // M7 Step 12 (look 6 picture 2): the panel opens with the top line from the team file and the progress, then the
  // amber and red strips (never folded) and the round's summary card, then the folded rows (Where it stands with
  // the last move as its peek, Team, Phases, Report, Skills used), then the chosen box or its empty state, under
  // the rows, never above them; the chats placed here last.
  function projectPage(p, b) {
    return [panelHead(p), progressBlock(p), panelStrips(p, b), summaryBlock(p, b),
            SHOW_WHY_BLOCK ? whyBlock(p, b) : null,
            foldBlock(standsBlock(p, b), "stands-block", 0), teamBlock(p, b), phasesFold(p), archivedFold(p),
            foldBlock(reportBlock(p, b), "report-block", forYouCount(p, b)),
            skillsBlock(p, b), pickedBlock(p, b), placedBlock(p)].filter(Boolean);
  }

  // M7 Step 12 (look 6, docs/night/12-designer-r2.md "Situation: fed from the team file"): the panel's top line,
  // "Step 3 of 8" as a chip, the step's name and its round, then the status line; both stay true by themselves
  // as step setup writes them. The step's name and the status line are data, shown as saved.
  function panelHead(p) {
    var team = p.team && p.team.ok ? p.team : null, pos = stepPos(team);
    if (!team || (!pos && !team.status_line)) return null;
    var round = pos ? stepRound(p) : null;
    var line = [pos ? pos.name : "", round ? Words.t("panel.round", { n: round }) : ""].filter(Boolean).join(" · ");
    return el("section", { cls: "p-head", "data-block": "head" }, [
      pos ? el("p", { cls: "p-step", "data-panel-step": pos.n + "/" + pos.total }, [
        el("span", { cls: "p-chip", text: Words.t("card.stepOf", pos) }), line ? el("span", { cls: "p-name", text: line }) : null]) : null,
      team.status_line ? el("p", { cls: "p-status", "data-panel-status": "", text: team.status_line }) : null]);
  }
  // The newest round any run of the current step reached, or null.
  function stepRound(p) {
    var tl = p.team_live, cur = p.team && p.team.current_step_id, top = 0;
    Object.keys((tl && tl.boxes) || {}).forEach(function (k) {
      ((tl.boxes[k] || {}).history || []).forEach(function (h) {
        if (h.kind === "run" && typeof h.round === "number" && sameStepId(h.step, cur) && h.round > top) top = h.round;
      });
    });
    return top || null;
  }
  // The state word beside the project's title: waits for you, working, paused, finished, or quiet.
  // The card's word too, when no live chip shows. With the hook off nothing reads as waiting or working (teamMarks,
  // awakeIds); a box Claude Code stopped (a sign-out, a usage limit) reads stopped, its chip is on home.
  function projectState(p, b) {
    var live = hookIsLive(b), marks = teamMarks(p, live), a4 = awakeIds(b)[p.id], k = a4 && typeof a4 === "object" ? a4.key : a4 || null;
    var tl = (p.team && p.team.ok && p.team_live) || {}, boxes = tl.boxes || {};
    if (marks.indexOf("needs") >= 0 || marks.indexOf("turn") >= 0 || NEED_KEYS[k]) return { st: "needs", word: Words.t("key.needs") };
    if (live && Object.keys(boxes).some(function (n) { return boxes[n].state === "stopped" && NEED_HALTS[boxes[n].reason]; })) {
      return { st: "stopped", word: Words.t("key.stopped") };
    }
    if (marks.indexOf("work") >= 0 || k === "running") return { st: "work", word: Words.t("key.work") };
    if ((p.team && p.team.ok && p.team.paused) || (tl.paused && tl.paused.since)) return { st: "paused", word: Words.t("key.paused") };
    if (p.done) return { st: "done", word: Words.t("key.done") };
    return { st: "quiet", word: Words.t("key.quiet") };
  }
  // M7 Step 12 (look 6): the amber strip (what waits for you here: its first item, how long ago, "See" picks that
  // box) and the red strip (the must fix a reviewer sent back in this step, "See in List" opens its line; or a stop
  // made on purpose after a round). Neither folds; each is gone when empty.
  // What waits for you in this project: the amber strip's items (none with the hook off).
  function panelWaits(p, b) { return hookIsLive(b) ? projectNeeds(p, awakeIds(b)) : []; }
  function panelStrips(p, b) {
    var waits = panelWaits(p, b);
    var bad = mustFix(p), stop = stopNow(p), out = [];
    if (waits.length) {
      var w = waits[0], when = w.at ? ago(w.at) : "";
      out.push(strip("need", "s-needs", Words.t("panel.waitsTitle"),
        [w.what, waits.length > 1 ? " " + Words.tn("panel.andMore", waits.length - 1) : "", when ? " · " : "", when ? el("time", { text: when }) : null],
        w.box ? el("button", { type: "button", cls: "go", "data-strip-go": "need", onclick: function () { state.splitView = "chart"; pickSplit(p.id, w.box, "map"); } },
                   [Words.t("panel.see"), icon("i-chevron")]) : null));
    }
    if (bad) {
      out.push(strip("bad", "i-alert", bad.must ? Words.tn("panel.mustTitle", bad.must) : Words.t("panel.sentBack"),
        [Words.t("panel.mustBy", { role: Words.role(bad.role), round: bad.round })],
        el("button", { type: "button", cls: "go", "data-strip-go": "bad", onclick: function () { state.splitView = "list"; pickSplit(p.id, bad.role, "map"); } },
           [Words.t("panel.seeList"), icon("i-chevron")])));
    }
    if (stop) out.push(strip("bad", "s-stopped", Words.t("panel.stopTitle", { n: stop.round }), [stop.why || ""], null));
    return out.length ? el("div", { cls: "p-strips", "data-block": "strips" }, out) : null;
  }
  function strip(kind, ic, title, line, go) {
    var mark = ic.indexOf("s-") === 0 ? stIcon(ic.slice(2), true) : icon(ic);
    return el("div", { cls: "p-strip is-" + kind, "data-strip": kind, role: "status" }, [mark,
      el("div", { cls: "p-strip-words" }, [el("p", { cls: "t1", text: title }), el("p", { cls: "t2" }, line)]), go]);
  }
  // The reviewers' sent back verdicts of the current step: their newest run each; {role, round, must} of the
  // newest sent back, must summed over them (0 when no count was kept), or null when none sent back. A pass by
  // any reviewer of the step that started later supersedes an earlier send back (the skeptic runs in round 1
  // only, so a round 2 critic's pass clears its round 1 send back).
  function mustFix(p) {
    var team = p.team, tl = p.team_live, cur = team && team.ok ? team.current_step_id : null;
    if (!cur || !tl) return null;
    var backs = [], lastPass = null;
    (team.agents || []).filter(function (a) { return (a.reviews || []).length; }).forEach(function (a) {
      var hs = ((((tl.boxes || {})[a.name]) || {}).history || []).filter(function (x) {
        return x.kind === "run" && x.verdict && sameStepId(x.step, cur); });
      hs.forEach(function (x) { if (x.verdict === "pass" && (lastPass === null || String(x.started || "") > lastPass)) lastPass = String(x.started || ""); });
      var h = hs[0];
      if (h && h.verdict === "sent_back") backs.push({ role: a.name, round: h.round || 1, must: typeof h.verdict_must === "number" ? h.verdict_must : 0, at: h.started || "" });
    });
    if (lastPass !== null) backs = backs.filter(function (x) { return String(x.at) > lastPass; });
    if (!backs.length) return null;
    backs.sort(function (x, y) { return String(y.at).localeCompare(String(x.at)); });
    return { role: backs[0].role, round: backs[0].round, must: backs.reduce(function (s, x) { return s + x.must; }, 0) };
  }
  // A review loop of the current step stopped on purpose (tools/stophere.py), the newest, or null.
  function stopNow(p) {
    var team = p.team, cur = team && team.ok ? team.current_step_id : null;
    if (!cur) return null;
    return (team.stops || []).filter(function (s) { return sameStepId(s.step, cur); }).sort(function (x, y) {
      return String(y.at || "").localeCompare(String(x.at || "")); })[0] || null;
  }
  // M7 Step 12 (look 6 picture 2b): the chosen box. A click on a box shows its row here, drawn by the same
  // function as the List's row (CrewFullMap.row), so the map box, this panel and the List say the same; "See in
  // List" opens the List on it. With nothing chosen, from the split view's width, the empty state says how.
  function pickedBlock(p, b) {
    if (!p.team || !p.team.ok || !splitWide()) return null;
    var sel = state.splitSel && state.splitSel.pid === p.id ? state.splitSel.id : "";
    var model = null;
    try { model = sel ? mapModel(p, b) : null; } catch (e) { model = null; }
    var row = model && window.CrewFullMap && window.CrewFullMap.row ? window.CrewFullMap.row(model, sel) : null;
    if (!row) return el("p", { cls: "pick-empty", "data-block": "picked", "data-pick-empty": "" }, [icon("i-team"), Words.t("pick.empty")]);
    return el("section", { cls: "pick-box fm fm-embed", "data-block": "picked", "data-picked": sel, "aria-labelledby": "b-picked" }, [
      el("div", { cls: "pick-head" }, [el("h3", { cls: "pick-title", id: "b-picked", text: Words.t("pick.title") }),
        el("button", { type: "button", cls: "icon-btn pick-x", "data-pick-close": "", "aria-label": Words.t("pick.close"), title: Words.t("pick.close"),
                       onclick: function () { pickSplit(p.id, sel, "row"); } }, [icon("i-close")])]),
      row,
      el("button", { type: "button", cls: "pick-go", "data-pick-list": "", onclick: function () { setSplitView("list"); } },
         [Words.t("panel.seeList"), icon("i-chevron")])]);
  }

  // M7 Step 10d (plan: one summary message per round, when all its agents finish, with what the person needs to do;
  // design section 7). The design draws the card but names no place on the board, so it sits in the drawer right
  // before the Report, the project's other "what happened" block. From the feed's round_summary (the server decides
  // when a round is done): the newest round a message card, "Round 2 of step 10 is done", one line of facts (its
  // runs, its minutes, who checked it), then "What you do" (NOW.md's line, a box asking for your approval or with a
  // question, a signed-out box) or "Nothing needs you"; once a later round has started, or for older rounds, one
  // small line with its facts. The facts count runs (one role run twice is two runs), so they say "runs".
  // Step 12 round 6: while the panel's amber strip shows (a chat waiting for your reply is not an ask, so it is
  // never a "What you do" line), the card leaves "Nothing needs you" out rather than contradict the strip above it.
  function summaryBlock(p, b) {
    var list = (p.team_live || {}).round_summary || [];
    if (!list.length) return null;
    var waits = panelWaits(p, b).length > 0;
    var kids = list.map(function (s, i) {
      var head = Words.t("rs.head", { round: s.round, part: s.part || "", step: s.step });
      var facts = [Words.tn("rs.runs", s.runs)];
      if (typeof s.minutes === "number") facts.push(s.minutes < 1 ? Words.t("rs.underMinute") : minWords(s.minutes));
      if ((s.checked_by || []).length) {
        facts.push(Words.t("rs.checkedBy", { names: Words.list(s.checked_by.map(function (n) { return Words.t("rs.theRole", { role: Words.role(n) }); })) }));
      }
      var key = s.round_id || head;
      if (!(i === 0 && s.current)) {
        return el("article", { cls: "rs-msg is-small", "data-round-summary": key, "data-small": "" }, [
          el("span", { cls: "rs-head", text: head }), el("span", { cls: "rs-facts", text: facts.join(", ") })]);
      }
      var todo = (s.todo || []).map(todoWords).filter(Boolean);
      return el("article", { cls: "rs-msg", "data-round-summary": key }, [
        el("p", { cls: "rs-head", text: head }),
        el("p", { cls: "rs-facts", text: facts.join(", ") }),
        todo.length ? el("div", { cls: "rs-todo", "data-todo": String(todo.length) }, [el("b", { text: Words.t("rs.whatYouDo") }),
                        el("ul", null, todo.map(function (t) { return el("li", { text: t }); }))])
          : waits ? null : el("p", { cls: "rs-none", "data-todo": "0" }, [icon("i-tick"), Words.t("rs.nothingNeedsYou")])]);
    });
    return dblock("round-summary", "i-report", Words.t("rs.title"), null, [el("div", { cls: "rs-list" }, kids)]);
  }
  function minWords(m) {
    var h = Math.floor(m / 60), r = m % 60;
    return m < 60 ? Words.t("time.min", { n: m }) : r ? Words.t("time.hMin", { h: h, m: r }) : Words.t("time.h", { h: h });
  }
  // One "What you do" line from a server fact: NOW.md's own words, or the box that asks you something, in plain
  // words. Only a permission or a question is an ask; a chat waiting for your next message is not.
  function todoWords(t) {
    if (!t) return null;
    if (t.kind === "now") return t.text || null;
    if (t.kind === "signed_out") return Words.t("rs.signedOut", { box: cap(t.box) });
    if (t.kind === "needs" && t.wait === "permission") return Words.t("rs.needsApproval", { box: cap(t.box) });
    if (t.kind === "needs" && t.wait === "question") return Words.t("rs.question", { box: cap(t.box) });
    return null;
  }

  // ------------------------------------------------------------ drawer: the Team block (M7)

  // The project's team file (data/teams/<id>.json), checked by the server: the card, then the
  // map. Preview only: no agent is matched to the hook log yet (Step 4), so every agent shows
  // "not started". A file that fails the check shows its errors and never a map.
  var TOP_NAME = "owner";
  var LEVEL_LABELS = [Words.t("level.top"), Words.t("level.overseer"), Words.t("level.critics"), Words.t("level.builders")];

  function roleOf(a) { return String(a.role || "").toLowerCase(); }

  // The owner at the top, the overseer under them, critics and skeptics in the middle, builders,
  // designers and any other role at the bottom.
  function teamLevel(a) {
    if (a.reports_to === TOP_NAME) return 1;
    return roleOf(a) === "critic" || roleOf(a) === "skeptic" ? 2 : 3;
  }

  // M7 Step 9b: the owner is called by the name the install saved (setup asks it, /api/board "owner"), never a
  // name written here; with none saved, "You".
  function ownerName() { var n = state.board && state.board.owner; return typeof n === "string" && n.trim() ? n.trim() : Words.t("owner.you"); }
  function who(name) { return name === TOP_NAME ? ownerName() : name; }
  COS.ownerName = ownerName;              // 9b round 2 (S6): the full map says the same name (page/fullmap.js)

  // "a", "a and b", "a, b and c"; "nobody" for an empty list.
  function andList(names) {
    var xs = (names || []).map(who);
    return xs.length ? Words.list(xs) : Words.t("team.nobody");
  }

  // "a, b, c"; "nobody" for an empty list.
  function commaList(names) {
    var xs = (names || []).map(who);
    return xs.length ? xs.join(", ") : Words.t("team.nobody");
  }

  function agentNamed(team, name) {
    return (team.agents || []).filter(function (a) { return a.name === name; })[0];
  }

  // The phase most agents are in. A tie marks nothing, and the card says so.
  function currentPhase(team) {
    var n = {};
    (team.agents || []).forEach(function (a) { n[a.phase] = (n[a.phase] || 0) + 1; });
    var best = null, top = 0, tie = false;
    (team.phases || []).forEach(function (ph) {
      var k = n[ph] || 0;
      if (k > top) { best = ph; top = k; tie = false; } else if (k && k === top) tie = true;
    });
    return tie ? null : best;
  }

  function linkWords(a) {
    var bits = [];
    if (a.reviews && a.reviews.length) bits.push(Words.t("team.linkReviews", { names: andList(a.reviews) }));
    if (a.hands_off_to && a.hands_off_to.length) bits.push(Words.t("team.linkHands", { names: andList(a.hands_off_to) }));
    return bits.length ? bits.join(", ") : Words.t("team.noLinks");
  }

  // A role the current step does not use (M7 Step 4a) is a grey node in its place, with the
  // words "not used in this step" in place of the state line.
  function isUnused(team, name) { return (team.unused || []).indexOf(name) >= 0; }

  function teamNode(a, unused, bx, tl, cur) {
    var open = !!(state.teamBox && state.teamBox.name === a.name);
    // M7 Step 4b: the drawer's small map shows the live words once the team has run.
    var s4 = bx && bx.state && !unused ? st4(bx.state, bx.wait) : null;
    // M7 Step 4b round 2 (C6): and its warnings, one line each under the state (mockup 4b-board:
    // "nothing running for 7 min" under the supervisor)
    var fl = s4 && tl && (bx.warn || []).length ? warnFlags(tl, a.name, cur) : [];
    var kind = fl.some(function (f) { return f.kind === "alarm"; }) ? "alarm" : fl.length ? "warn" : null;
    return el("button", { type: "button", cls: "tm-node", "data-team-node": a.name, title: a.name, "data-flag": kind,
      "data-state": unused ? "unused" : null, "aria-label": unused ? Words.t("team.unusedLabel", { name: a.name }) : null,
      "aria-expanded": open ? "true" : "false", "aria-controls": open ? "team-box" : null,
      onclick: function () { toggleTeamBox(a.name); } }, [
      el("span", { cls: "tm-name", text: a.name }),
      unused ? el("span", { cls: "tm-unused", text: UNUSED_WORDS })
             // round 3 (16c): waiting on its own background command, in its own words
             : s4 && s4[0] && bx.state === "working" && bx.wait === "bg"
               ? el("span", { cls: "tm-state", "data-state": s4[0] }, [stIcon("bgwait"), bgWord(bx.bg && bx.bg.tests, bx.work)])
             : s4 && s4[0] ? el("span", { cls: "tm-state", "data-state": s4[0] }, [stIcon(s4[0]), s4[1] || STATE4_WORDS[s4[0]]])
             : el("span", { cls: "tm-state" }, [stIcon("idle"), Words.t("state.notStarted")])
    ].concat(fl.map(function (f) {
      return el("span", { cls: "tm-flag", "data-kind": f.kind }, [icon(f.kind === "alarm" ? "i-alarm" : "i-warning"), el("span", { text: f.node })]);
    })));
  }

  // The four states of an agent: the icon, its word, and the status chip of the box.
  // 4b.2.1 round 2 (build note 12b): needs = the filled bubble (a permission or a question; the box word
  // "needs approval" is the fallback when the wait kind is not known), turn = the hollow bubble ("your reply")
  var STATE_WORDS = { work: Words.t("state.working"), needs: Words.t("state.needsApproval"), turn: Words.t("state.yourReply"), done: Words.t("state.ended"), idle: Words.t("state.notStarted") };
  var STATE4_WORDS = { work: STATE_WORDS.work, needs: STATE_WORDS.needs, turn: STATE_WORDS.turn, done: STATE_WORDS.done,
                       stopped: Words.t("state.stopped"), idle: STATE_WORDS.idle, quiet: Words.t("live.idle") };
  // M7 Step 4a: a role the current step does not use (its box's chip says so).
  var UNUSED_WORDS = Words.t("team.unused");

  function statusChip(kind) {
    return el("span", { cls: "tb-status", "data-state": kind }, [stIcon(kind), kind === "unused" ? UNUSED_WORDS : STATE_WORDS[kind]]);
  }

  // The model chip (M7 Step 3c): the run's model when the live feed has this agent awake,
  // else the team file's planned model, labelled "Planned model". One form: the server's
  // screen name, never the team file's full form (the id with the name in brackets).
  function awakeAgent(p, name) {
    var b = state.board;
    if (!b || !hookIsLive(b)) return null;
    return (p.agents_live || []).filter(function (x) { return x.name === name && x.state !== "sleeping"; })[0] || null;
  }
  function modelChip(p, a) {
    var w = awakeAgent(p, a.name);
    return w ? boxChip("model", Words.t("tb.model"), [modelSpan(w.model_name, w.model_kind, "tb-model-name")])
             : boxChip("model", Words.t("tb.plannedModel"), [modelSpan(a.plan_model_name, a.plan_model_kind, "tb-model-name")]);
  }

  function boxChip(kind, label, value) {
    return el("li", { cls: "tb-chip tb-" + kind, "data-line": kind }, [
      el("span", { cls: "tb-chip-label", text: label }),
      el("span", { cls: "tb-chip-value" }, typeof value === "string" ? [value] : value)
    ]);
  }

  function boxLine(key, label, text) {
    return el("p", { "data-line": key }, [el("span", { cls: "team-line-label", text: label }), " ", String(text || "")]);
  }

  // What an agent is for, from its agent file (.claude/agents/<name>.md, read by the roster):
  // the whole description, or null when the project has no such file.
  function agentAbout(p, name) {
    var r = p.roster || {};
    var hit = (r.agents || []).concat(r.critics || []).filter(function (x) { return x && x.name === name; })[0];
    return hit ? hit.description_full || hit.description || null : null;
  }

  // The agent's detail box, in four tiers (docs/M7-STEP3D-DESIGN.md): the role and the status,
  // then the model, phase and boss as chips, then the sentences (what it is for, from the agent
  // file, then the team file's job and why; M7 Step 3e), then the links, small. The author's
  // words are shown as written (no case or grammar changes). The agent's name shows under the
  // role only when the two differ.
  function teamBox(a, about, p) {
    var named = String(a.name).toLowerCase() !== String(a.role || "").toLowerCase();
    return el("section", { cls: "team-box", id: "team-box", "data-team-box": a.name, role: "region",
                           "aria-label": Words.t("tb.about", { name: a.name }) }, [
      el("div", { cls: "team-box-head", "data-tier": "1" }, [
        el("div", { cls: "team-box-titles" }, [
          el("h4", { cls: "team-box-role", text: String(a.role || "") }),
          statusChip(p && p.team && isUnused(p.team, a.name) ? "unused" : "idle"),
          named ? el("p", { cls: "team-box-name", "data-agent-name": "", text: a.name }) : null
        ]),
        el("button", { type: "button", cls: "icon-btn", "data-team-close": a.name, title: Words.t("drawer.close"),
                       "aria-label": Words.t("tb.closeDetails", { name: a.name }),
                       onclick: function () { closeTeamBox(true); } }, [icon("i-close")])
      ]),
      el("ul", { cls: "tb-chips", "data-tier": "2", "aria-label": Words.t("tb.chips") }, [
        modelChip(p, a),
        boxChip("phase", Words.t("stands.phase"), String(a.phase || "")),
        boxChip("reports", Words.t("tb.reportsTo"), who(a.reports_to))
      ]),
      el("div", { cls: "tb-about", "data-tier": "3" }, [
        about ? boxLine("for", Words.t("tb.for"), about) : null,
        boxLine("purpose", Words.t("tb.job"), a.purpose),
        boxLine("why", Words.t("tb.why"), a.why)
      ]),
      el("div", { cls: "tb-links", "data-tier": "4" }, [
        boxLine("reviews", Words.t("tb.reviews"), commaList(a.reviews)),
        boxLine("hands", Words.t("tb.hands"), commaList(a.hands_off_to))
      ])
    ]);
  }

  function lineSample(kind) {
    var s = svgEl("svg", { "class": "tm-sample", width: "28", height: "8", viewBox: "0 0 28 8",
                           "aria-hidden": "true", focusable: "false" });
    s.appendChild(svgEl("path", { "class": "tm-line " + kind, d: "M1 4H22" }));
    s.appendChild(svgEl("path", { "class": "tm-head", d: "M27 4L20 0.5V7.5Z" }));
    return s;
  }

  // The drawer's own width, which a scrollbar inside it does not change.
  function drawerWidth() {
    return Math.round(document.getElementById("drawer").getBoundingClientRect().width);
  }

  // Wide screens: a wired map, nodes laid out by level and lines drawn in SVG over them.
  // Phone width: a list grouped by level, the same nodes, the links written as words. A wide
  // screen also gets the list when the map cannot be drawn cleanly at this drawer width (a
  // level does not fit on one row, or a line would run behind a node); drawLines measures that
  // and remembers it in state.teamFit, per project and drawer width.
  function teamMap(team, p) {
    var pid = p.id;
    var tl4 = teamLive(p, state.board);
    var fit = state.teamFit;
    var list = narrow() || !!(fit && fit.pid === pid && fit.w === drawerWidth() && fit.list);
    var layout = list ? "list" : "map";
    var open = state.teamBox && state.teamBox.name;
    var rows = [[], [], [], []];
    (team.agents || []).forEach(function (a) { rows[teamLevel(a)].push(a); });
    var levels = rows.map(function (items, i) {
      if (i > 0 && !items.length) return null;
      var lis = i === 0
        ? [el("li", { cls: "tm-item" }, [el("div", { cls: "tm-node tm-top", "data-team-top": "" }, [
            el("span", { cls: "tm-name", text: ownerName() }), el("span", { cls: "tm-meta", text: Words.t("team.owner") })
          ])])]
        : items.map(function (a) {
            var un = isUnused(team, a.name);
            return el("li", { cls: "tm-item", "data-team-item": a.name, "data-open": open === a.name ? "" : null,
                              "data-state": un ? "unused" : null }, [
              teamNode(a, un, tl4 && tl4.ever_ran ? (tl4.boxes || {})[a.name] : null, tl4, team.current_step_id || null),
              el("p", { cls: "tm-links", "data-team-links": a.name, text: linkWords(a) }),
              list && open === a.name ? teamBox(a, agentAbout(p, a.name), p) : null
            ]);
          });
      var others = i === 3 && items.some(function (a) { return roleOf(a) !== "builder" && roleOf(a) !== "designer"; });
      return el("div", { cls: "tm-level", "data-level": String(i) }, [
        el("h4", { cls: "group-head tm-level-label", text: others ? Words.t("level.buildersOthers") : LEVEL_LABELS[i] }),
        el("ul", { cls: "tm-row" }, lis)
      ]);
    });
    var lines = list ? null : svgEl("svg", { "class": "tm-lines", "aria-hidden": "true", focusable: "false" });
    var map = el("div", { cls: "team-map", "data-team-map": "", "data-layout": layout }, [lines].concat(levels));
    map.__team = team;
    map.__pid = pid;
    map.__narrow = narrow();
    var nodes = [];
    if (!list) {
      nodes.push(el("p", { cls: "tm-legend", "data-team-legend": "" }, [
        el("span", null, [lineSample("reviews"), Words.t("team.legendReviews")]),
        el("span", null, [lineSample("hands"), Words.t("team.legendHands")])
      ]));
    }
    // The list on a phone folds under "Show the N agents"; the map and a wide screen's list
    // (no room for the map) stay open.
    var n = (team.agents || []).length;
    nodes.push(map.__narrow ? fold("agents", Words.tn("team.showAgents", n), [map], "team-fold") : map);
    var a = !list && open ? agentNamed(team, open) : null;
    if (a) nodes.push(teamBox(a, agentAbout(p, a.name), p));
    return nodes;
  }

  // The lines of a map, from where the nodes really are. Called after each render and again
  // whenever the map changes size (the drawer opening, a scrollbar, a resize). It never draws
  // a line behind a node: when it cannot avoid one, the map turns into the list.
  function drawLines(map) {
    var team = map.__team;
    if (!team || !map.isConnected || map.__narrow) return;
    var dw = drawerWidth();
    if (!dw) return;                                  // hidden: drawn once it has a size
    var svg = map.querySelector(":scope > .tm-lines");
    if (!svg) {
      // The list on a wide screen: try the map again once the drawer has another width.
      if (!state.teamFit || state.teamFit.pid !== map.__pid || state.teamFit.w !== dw) renderDrawer(true);
      return;
    }
    var box = map.getBoundingClientRect();
    if (!box.width || !box.height) return;
    var W = box.width, H = box.height;
    var at = {};
    map.querySelectorAll(".tm-node").forEach(function (n) {
      var r = n.getBoundingClientRect();
      var k = n.getAttribute("data-team-node") || TOP_NAME;
      at[k] = { l: r.left - box.left, t: r.top - box.top, r: r.right - box.left, b: r.bottom - box.top,
                level: n.closest(".tm-level").getAttribute("data-level") };
      at[k].x = (at[k].l + at[k].r) / 2;
      at[k].y = (at[k].t + at[k].b) / 2;
    });
    var keys = Object.keys(at);
    // Rows by their top edge; each level must sit on one row of its own.
    var tops = [];
    keys.forEach(function (k) {
      if (!tops.some(function (t) { return Math.abs(t - at[k].t) < 4; })) tops.push(at[k].t);
    });
    tops.sort(function (x, y) { return x - y; });
    var bands = tops.map(function () { return { t: Infinity, b: -Infinity }; });
    var rowOfLevel = {};
    var wrapped = false;
    keys.forEach(function (k) {
      var r = at[k];
      r.row = tops.findIndex(function (t) { return Math.abs(t - r.t) < 4; });
      bands[r.row].t = Math.min(bands[r.row].t, r.t);
      bands[r.row].b = Math.max(bands[r.row].b, r.b);
      if (r.level in rowOfLevel && rowOfLevel[r.level] !== r.row) wrapped = true;
      rowOfLevel[r.level] = r.row;
    });
    function useList() {
      state.teamFit = { pid: map.__pid, w: dw, list: true };
      svg.replaceChildren();
      renderDrawer(true);
    }
    if (wrapped) { useList(); return; }
    // Half the space between two rows, less a margin: lines that share a gap stay inside it.
    var gapH = bands.length > 1 ? (bands[1].t - bands[0].b) : 44;
    var lim = Math.max(0, gapH / 2 - 4);
    function clamp(v) { return Math.max(-lim, Math.min(lim, v)); }
    function gapBelow(i) { return i + 1 < bands.length ? (bands[i].b + bands[i + 1].t) / 2 : bands[i].b + gapH / 2; }
    function gapAbove(i) { return i > 0 ? (bands[i - 1].b + bands[i].t) / 2 : bands[i].t - gapH / 2; }
    var edges = [];
    (team.agents || []).forEach(function (a) {
      (a.reviews || []).forEach(function (t) { edges.push({ kind: "reviews", from: a.name, to: t }); });
      (a.hands_off_to || []).forEach(function (t) { edges.push({ kind: "hands_off_to", from: a.name, to: t }); });
    });
    edges = edges.filter(function (e) { return at[e.from] && at[e.to]; });
    // How each line runs, and which side of each node it leaves or enters by.
    var ports = {};
    function port(k, side, e, end, order) {
      var id = k + " " + side;
      (ports[id] = ports[id] || []).push({ e: e, end: end, order: order });
    }
    var gutterN = { left: 0, right: 0 };
    edges.forEach(function (e) {
      var s = at[e.from], t = at[e.to], dr = t.row - s.row;
      if (dr === 0) {
        var lo = Math.min(s.x, t.x), hi = Math.max(s.x, t.x);
        var between = keys.some(function (k) { return at[k].row === s.row && at[k].x > lo + 1 && at[k].x < hi - 1; });
        if (!between) {
          e.how = "beside";
          var right = t.x > s.x;
          port(e.from, right ? "r" : "l", e, "s", t.y);
          port(e.to, right ? "l" : "r", e, "t", s.y);
        } else {
          e.how = "under";                              // under the row, never through it
          port(e.from, "b", e, "s", t.x);
          port(e.to, "b", e, "t", s.x);
        }
      } else {
        var down = dr > 0;
        e.how = Math.abs(dr) === 1 ? "next" : "gutter";
        if (e.how === "gutter") {
          e.side = t.x < W / 2 ? "left" : "right";
          e.g = gutterN[e.side]++;
        }
        var far = e.how === "gutter" ? (e.side === "left" ? -1e6 : 1e6) : null;
        port(e.from, down ? "b" : "t", e, "s", far === null ? t.x : far);
        port(e.to, down ? "t" : "b", e, "t", far === null ? s.x : far);
      }
    });
    // Ends are spread along each node edge, so no two lines share one point.
    Object.keys(ports).forEach(function (id) {
      var k = id.split(" ")[0], side = id.split(" ")[1], r = at[k], list = ports[id];
      list.sort(function (x, y) { return x.order - y.order; });
      list.forEach(function (p, i) {
        var f = (i + 1) / (list.length + 1);
        var pt = side === "b" ? [r.l + f * (r.r - r.l), r.b] : side === "t" ? [r.l + f * (r.r - r.l), r.t]
          : side === "l" ? [r.l, r.t + f * (r.b - r.t)] : [r.r, r.t + f * (r.b - r.t)];
        p.e[p.end === "s" ? "sp" : "tp"] = pt;
      });
    });
    var underN = {};
    var paths = edges.map(function (e) {
      var s = at[e.from], t = at[e.to], sp = e.sp, tp = e.tp;
      if (e.how === "beside" || e.how === "next") return [sp, tp];
      if (e.how === "under") {
        var u = underN[s.row] = (underN[s.row] || 0) + 1;
        var yb = gapBelow(s.row) + clamp((u - 1) * 5);
        return [sp, [sp[0], yb], [tp[0], yb], tp];
      }
      // Over a row: out along the gap, down a gutter beside the rows in between, in along the
      // gap, so the line never runs behind a node of the rows it passes.
      var n = gutterN[e.side];
      var off = clamp((e.g - (n - 1) / 2) * 6);
      var r0 = Math.min(s.row, t.row), r1 = Math.max(s.row, t.row);
      var inner = keys.filter(function (k) { return at[k].row > r0 && at[k].row < r1; });
      var gx = e.side === "left"
        ? Math.min.apply(null, inner.map(function (k) { return at[k].l; })) - 12 - e.g * 6
        : Math.max.apply(null, inner.map(function (k) { return at[k].r; })) + 12 + e.g * 6;
      gx = Math.max(2, Math.min(W - 2, gx));
      var down = t.row > s.row;
      var y1 = (down ? gapBelow(s.row) : gapAbove(s.row)) + off;
      var y2 = (down ? gapAbove(t.row) : gapBelow(t.row)) + off;
      return [sp, [sp[0], y1], [gx, y1], [gx, y2], [tp[0], y2], tp];
    });
    // Last guard: a line that would still run behind a node of another agent means the list.
    function inside(q, r) { return q[0] > r.l + 2 && q[0] < r.r - 2 && q[1] > r.t + 2 && q[1] < r.b - 2; }
    var behind = paths.some(function (pts, i) {
      var e = edges[i];
      for (var j = 1; j < pts.length; j++) {
        var a = pts[j - 1], z = pts[j];
        var steps = Math.max(1, Math.ceil(Math.sqrt(Math.pow(z[0] - a[0], 2) + Math.pow(z[1] - a[1], 2)) / 3));
        for (var st = 0; st <= steps; st++) {
          var q = [a[0] + (z[0] - a[0]) * st / steps, a[1] + (z[1] - a[1]) * st / steps];
          for (var m = 0; m < keys.length; m++) {
            if (keys[m] !== e.from && keys[m] !== e.to && inside(q, at[keys[m]])) return true;
          }
        }
      }
      return false;
    });
    if (behind) { useList(); return; }
    state.teamFit = { pid: map.__pid, w: dw, list: false };
    svg.setAttribute("width", String(W));
    svg.setAttribute("height", String(H));
    svg.setAttribute("viewBox", "0 0 " + W + " " + H);
    function pt(x, y) { return x.toFixed(1) + " " + y.toFixed(1); }
    var groups = paths.map(function (pts, i) {
      var e = edges[i];
      var end = pts[pts.length - 1], prev = pts[pts.length - 2];
      var len = Math.sqrt(Math.pow(end[0] - prev[0], 2) + Math.pow(end[1] - prev[1], 2)) || 1;
      var ux = (end[0] - prev[0]) / len, uy = (end[1] - prev[1]) / len;
      var head = "M" + pt(end[0], end[1]) + " L" + pt(end[0] - ux * 7 - uy * 3.5, end[1] - uy * 7 + ux * 3.5) +
                 " L" + pt(end[0] - ux * 7 + uy * 3.5, end[1] - uy * 7 - ux * 3.5) + " Z";
      var gEl = svgEl("g", { "data-link": e.kind, "data-from": e.from, "data-to": e.to });
      // A line to or from a role the step does not use is faint (M7 Step 4a).
      var un = isUnused(team, e.from) || isUnused(team, e.to) ? " unused" : "";
      gEl.appendChild(svgEl("path", { "class": "tm-line " + (e.kind === "reviews" ? "reviews" : "hands") + un,
                                      d: "M" + pts.map(function (q) { return pt(q[0], q[1]); }).join(" L") }));
      gEl.appendChild(svgEl("path", { "class": "tm-head" + un, d: head }));
      return gEl;
    });
    svg.replaceChildren.apply(svg, groups);
  }

  // A size change redraws on the next frame: drawing inside the observer can change sizes again
  // in the same frame (the map may turn into the list), which WebKit reports as an error.
  var linesFrame = null;
  var mapObserver = window.ResizeObserver ? new window.ResizeObserver(function (entries) {
    var maps = entries.map(function (en) { return en.target; });
    if (linesFrame) window.cancelAnimationFrame(linesFrame);
    linesFrame = window.requestAnimationFrame(function () {
      linesFrame = null;
      maps.forEach(drawLines);
    });
  }) : null;

  function watchMap() {
    if (mapObserver) mapObserver.disconnect();
    var map = document.querySelector("#drawer-project [data-team-map]");
    if (!map || map.__narrow) return;
    if (mapObserver) mapObserver.observe(map);
    drawLines(map);
  }

  // Click, Enter or Space on a node opens its box; the same node again closes it.
  function toggleTeamBox(name) {
    var d = state.drawer;
    if (!d || d.mode !== "project") return;
    if (state.teamBox && state.teamBox.name === name) { closeTeamBox(true); return; }
    state.teamBox = { pid: d.pid, name: name };
    renderDrawer();
    var box = document.getElementById("team-box");
    if (!box) return;
    if (box.scrollIntoView) box.scrollIntoView({ block: "nearest" });
    var close = box.querySelector("[data-team-close]");
    if (close) close.focus({ preventScroll: true });
  }

  function closeTeamBox(focusNode) {
    var tb = state.teamBox;
    if (!tb) return;
    state.teamBox = null;
    renderDrawer();
    var n = focusNode ? document.querySelector("#drawer-project " + attrSel("data-team-node", tb.name)) : null;
    if (n) n.focus();
  }

  // ------------------------------------------------------------ the step mismatch flag (M7 Step 4a)

  // The project's live team map (server/teamlive.py), when the hook is live; else null.
  function teamLive(p, b) {
    return p && p.team && p.team.ok && b && hookIsLive(b) ? p.team_live || null : null;
  }

  // The feed's step mismatch flags the board shows: none while SHOW_RUN_WARNINGS is off.
  function stepFlags(tl) { return SHOW_RUN_WARNINGS && tl ? tl.flags || [] : []; }

  function boardOn(cur) { return cur ? Words.t("flag.boardOn", { step: cur }) : Words.t("flag.boardNone"); }
  // "{head}, but the board is on step 4a." or "{head}, which is not in the plan; the board is on step 4a."
  function offBoard(head, inPlan, cur) {
    var v = { head: head, board: boardOn(cur) };
    return inPlan ? Words.t("flag.sentIn", v) : Words.t("flag.sentOut", v);
  }

  // One sentence per step off the board's step (docs/M7-STEP4A-DESIGN.md section 3), from a
  // flag of the feed: "A chat is running step 3c, but the board is on step 4a." (M7 Step 4b: "on step")
  function flagSentence(f, cur) {
    var n = f.awake ? (f.awake_sessions || []).length : (f.sessions || []).length;
    var head = f.awake ? Words.tn("flag.chatsRunning", n > 1 ? n : 1, { step: f.step })
                       : Words.tn("flag.chatsRan", n > 1 ? n : 1, { step: f.step, time: timeOf(f.until) });
    return offBoard(head, f.in_plan, cur);
  }

  // The banner's lines: at most 3 sentences, then "and N more steps".
  function flagLines(flags, cur) {
    var out = flags.slice(0, 3).map(function (f) { return flagSentence(f, cur); });
    if (flags.length > 3) out.push(Words.tn("flag.moreSteps", flags.length - 3));
    return out;
  }

  function quoteList(names) {
    var q = names.slice(0, 3).map(function (n) { return "\"" + n + "\""; });
    if (names.length > 3) return Words.t("flag.quoteMore", { names: q.join(", "), n: names.length - 3 });
    return q.length ? Words.list(q) : "";
  }

  // A chat as the banner says it: by the supervisor box it lights ("the supervisor's chat"),
  // else by when it started. A chat is never a box of its own (2026-10-29).
  // Round 5: when 2 or more chats light the same box, the chat is also named by when it started
  // ("the supervisor's chat started 18:13"); with one chat, today's words.
  function chatWords(tl, sid) {
    var c = (tl.chats || []).filter(function (x) { return x.session === sid; })[0];
    if (!c) return Words.t("flag.aChat");
    if (!c.box) return Words.t("flag.chatStarted", { time: timeOf(c.since) });
    return chatsLighting(tl, c.box) > 1 ? Words.t("flag.boxChatStarted", { box: c.box, time: timeOf(c.since) })
                                        : Words.t("flag.boxChat", { box: c.box });
  }

  // How many chats light a box.
  function chatsLighting(tl, box) {
    return ((tl && tl.chats) || []).filter(function (x) { return (x.boxes || []).indexOf(box) >= 0; }).length;
  }

  function chatSince(tl, sid) {
    var c = ((tl && tl.chats) || []).filter(function (x) { return x.session === sid; })[0];
    return c ? c.since : null;
  }

  // The banner's detail line: the run names, the chat, and what to do.
  function flagMore(tl, flags) {
    var names = [], sessions = [];
    flags.forEach(function (f) {
      (f.runs || []).forEach(function (n) { if (names.indexOf(n) < 0) names.push(n); });
      (f.sessions || []).forEach(function (x) { if (sessions.indexOf(x) < 0) sessions.push(x); });
    });
    var awake = flags.some(function (f) { return f.awake; });
    var v = { names: quoteList(names), chat: sessions.length > 1 ? Words.tn("flag.nChats", sessions.length) : chatWords(tl, sessions[0]) };
    var s = names.length > 1 ? (awake ? Words.t("flag.runsAre", v) : Words.t("flag.runsWere", v))
                             : (awake ? Words.t("flag.runIs", v) : Words.t("flag.runWas", v));
    if (awake) {
      var f = flags[0], k = sessions.length > 1 ? 2 : 1;
      s += " " + (f.in_plan ? Words.tn("flag.askMove", k, { step: f.step }) : Words.tn("flag.askAdd", k, { step: f.step }));
    }
    return s;
  }

  // "running step 3c" / "ran step 3c"; "this chat is running step 3c (names)" / "this chat ran step 3c (names)"
  function verbHead(awake, step) { return awake ? Words.t("flag.vRunning", { step: step }) : Words.t("flag.vRan", { step: step }); }
  function thisChat(awake, v) { return awake ? Words.t("flag.thisChatRunning", v) : Words.t("flag.thisChatRan", v); }
  // The short tails of a node ("running step 3c, board on step 4a") and of a list row ("..., but the board is on step 4a").
  function nodeTail(head, inPlan, cur) {
    var v = { head: head, step: cur };
    return !inPlan ? Words.t("flag.nodeOff", v) : cur ? Words.t("flag.nodeOn", v) : Words.t("flag.nodeNone", v);
  }
  function rowTail(head, inPlan, cur) {
    var v = { head: head, step: cur };
    return !inPlan ? Words.t("flag.rowOff", v) : cur ? Words.t("flag.rowOn", v) : Words.t("flag.rowNone", v);
  }

  // A supervisor box's own words, from the off-step runs that report to it (each run's boss in
  // the feed): its node, its list row and its agent box. The first off step counts.
  function boxFlag(tl, name, cur) {
    var off = SHOW_RUN_WARNINGS ? ((tl && tl.runs) || []).filter(function (r) { return r.off_step && r.boss === name; }) : [];
    if (!off.length) return null;
    var step = String(off[0].step);
    var mine = off.filter(function (r) { return String(r.step).toLowerCase() === step.toLowerCase(); });
    var f = stepFlags(tl).filter(function (x) { return String(x.step).toLowerCase() === step.toLowerCase(); })[0];
    var inPlan = f ? !!f.in_plan : !!mine[0].in_plan;
    var names = [], sessions = [], awakeSessions = [];
    mine.forEach(function (r) {
      if (names.indexOf(r.name) < 0) names.push(r.name);
      if (sessions.indexOf(r.session) < 0) sessions.push(r.session);
      if (!r.ended && awakeSessions.indexOf(r.session) < 0) awakeSessions.push(r.session);
    });
    var awake = awakeSessions.length > 0;
    var n = awake ? awakeSessions.length : sessions.length;
    var head = verbHead(awake, step);
    // Round 5: with 2 or more chats lighting this box, the one chat is named by when it started.
    var vars = { step: step, names: quoteList(names), n: n };
    var who;
    if (n > 1) who = awake ? Words.t("flag.nChatsRunning", vars) : Words.t("flag.nChatsRan", vars);
    else if (n === 1 && chatsLighting(tl, name) > 1) {
      vars.time = timeOf(chatSince(tl, (awake ? awakeSessions : sessions)[0]));
      who = awake ? Words.t("flag.startedRunning", vars) : Words.t("flag.startedRan", vars);
    } else who = thisChat(awake, vars);
    return { node: nodeTail(head, inPlan, cur), row: rowTail(head, inPlan, cur), box: offBoard(who, inPlan, cur) };
  }

  // M7 Step 9c round 9 (docs/mockups/9c-bars/NOTE.md): the runs of a shared box, one row each on the map: its
  // number (its start order, kept for good), its state in the map's words, its bar from the live feed. A main
  // session's row counts its steps "so far" as its box does. Round 9b (S1): the wait's words ("needs your approval
  // to run a command"), so a run that needs you says so, never by colour alone.
  // M7 Step 10 (today-check item 3): each run's continued count, from its own history row (hist: the box's history)
  function shareRows(list, hist) {
    return (list || []).map(function (x) {
      var s4 = st4(x.status, x.wait);
      var h = x.agent ? (hist || []).filter(function (y) { return y.agent === x.agent; })[0] : null;
      return { n: x.n, st: s4[0] || "work", word: s4[1], steps: x.steps_total || 0, hist: false, main: x.kind === "chat",
               // 10d (carry-over 8): its continued count and rising cost from the share itself, so an off-plan node's
               // run rows carry them too (a node has no history rows)
               cont: x.continued > 0 ? x.continued : 0, up: !!x.cost_rising,
               // 10c round 3b (note 3): a run Claude Code stopped, from its own history row (its icon and words)
               halt: x.status === "stopped" && h ? haltOf(h.reason, h.resets) : null,
               bar4: { value: x.bar, kind: x.bar_kind, done: x.phases_done, total: x.phases_total, steps: x.steps_total, usual: x.usual_steps } };
    });
  }

  // A box's runs going at once, one line each: the run's name, or the main session of a chat
  // lighting a supervisor box, with the chat it is in.
  function nowRunWords(tl, list) {
    return (list || []).map(function (x) {
      var c = ((tl && tl.chats) || []).filter(function (y) { return y.session === x.session; })[0];
      var name = x.kind === "chat" ? Words.t("live.mainSessionLower") : "\"" + x.name + "\"";
      return c && c.since ? Words.t("live.nameChatStarted", { name: name, time: timeOf(c.since) }) : name;
    });
  }

  // M7 Step 4b, section 3: a box's runs going at once, for its "Doing now:" list: the run's name
  // (or the main session), its chat, and its last tool step when the feed has one.
  function nowRunLines(tl, list) {
    return (list || []).map(function (x) {
      var c = ((tl && tl.chats) || []).filter(function (y) { return y.session === x.session; })[0];
      var r = x.kind === "run" ? ((tl && tl.runs) || []).filter(function (y) { return y.agent === x.agent; })[0] : null;
      var d = x.kind === "run" ? (r && r.doing) : (c && c.doing), dv = d ? { text: d.text, time: timeOf(d.ts) } : null;
      return { name: x.kind === "chat" ? Words.t("live.mainSessionLower") : x.name,
               rest: (c && c.since ? Words.t("live.restChatStarted", { time: timeOf(c.since) }) : "") +
                     (d ? (d.last_step ? Words.t("live.restLastStep", dv) : Words.t("live.restDoing", dv)) : "") };
    });
  }

  // A role's runs whose step the board cannot read (round 2, D2): said in its box, and they
  // never count as finished for the current step.
  function stepNote(role, names, cur) {
    var n = names.length === 1 ? 1 : 2, v = { names: quoteList(names), role: role, step: cur || Words.t("flag.stepHole") };
    return cur ? Words.tn("flag.stepNoteFor", n, v) : Words.tn("flag.stepNote", n, v);
  }

  // A run's own words, for its box and its row in Who is awake.
  function runFlag(r, cur) {
    if (!SHOW_RUN_WARNINGS || !r || !r.off_step) return null;
    return {
      sub: nodeTail(Words.t("flag.vStep", { step: r.step }), r.in_plan, cur),
      box: offBoard(r.ended ? Words.t("flag.thisRunWas", { step: r.step }) : Words.t("flag.thisRunIs", { step: r.step }), r.in_plan, cur)
    };
  }

  // Why a run that lights no role is on the map (round 5, the designer's words): an unclear run
  // names the roles it could be, and how to name it; a run whose name is out of view says so; a
  // named run that names no role is not in the team file. The board never guesses.
  function runWhy(n, cur) {
    var could = n.could_be || [];
    var vars = { n: could.length, list: could.join(", "), said: n.said_role, step: n.step || cur || Words.t("flag.stepHole"),
                 round: n.round || 1, type: n.role || Words.t("why.subAgent") };
    if (n.match === "unclear" && n.said_role) {
      vars.name = could[0] || n.said_role;
      return Words.t("why.saysRole", vars);
    }
    if (n.match === "unclear") {
      vars.name = could[0] || n.role || Words.t("why.subAgent");
      return Words.t("why.noRole", vars);
    }
    if (n.role_unclear && n.started === false) return Words.t("why.tooLong");
    // M7 Step 4b (4a open item 2): a nameless run whose start is in view started without a name.
    if (n.role_unclear && n.started === true) return Words.t("why.noName");
    if (n.role_unclear) return Words.t("why.notInView");
    return Words.t("why.notInTeam");
  }

  function runOf(tl, agentId) {
    return tl ? (tl.runs || []).filter(function (r) { return r.agent === agentId; })[0] || null : null;
  }


  // ------------------------------------------------------------ M7 Step 4b: the live words
  //
  // docs/M7-STEP4B-DESIGN.md, from the feed's 4b fields (server/teamlive.py, _alive). Facts only:
  // a state, a wait kind, a tool step, times; never chat text. A feed without them (an older
  // server, a made-up 4a team) keeps the 4a words.

  // paused (M7 Step 4b.2.1): a box not running while the work is paused on purpose (tools/pause.py).
  var ST4 = { working: "work", waiting: "needs", finished: "done", stopped: "stopped", idle: "idle", unused: "unused", quiet: "quiet",
              paused: "paused" };
  // The words of a box while the work is paused (section 7): a run still working, and a box whose open chat
  // ended its turn with nothing running (amber, pulsing like waiting on you; "waiting on you" stays only for a
  // question or a permission).
  // 4b.2.1 round 2 (build note 12b, the owner's final words, 2026-11-07): the full phrases; the map box shortens
  // them (fullmap.js BOX_WORDS: "needs approval", "question for you", "your reply"). A paused "1" box is a
  // chat that ended its turn and is open: the same "your reply" (state turn), data-paused kept.
  // Step 13c: the list's words, the same keys as the full map's short-word table (fullmap.js BOX_WORDS).
  var PAUSED_WORDS = { "after-run": Words.t("state.pausedAfterRun"), "1": Words.t("state.waiting") };
  var WAIT_WORDS = { permission: Words.t("state.blocked"), question: Words.t("state.question"),
                     reply: Words.t("state.waiting"), idle: Words.t("state.waitIdle") };

  function minsSince(ts) {
    var d = toDate(ts);
    return d ? Math.max(0, Math.round((Date.now() - d.getTime()) / 60000)) : 0;
  }

  // "Edit, page/cart/view.js" on a node: paths longer than two parts show the last two.
  function shortDoing(d) {
    if (!d || !d.text) return "";
    if (!d.detail || String(d.detail).split("/").length <= 2) return d.text;
    var parts = String(d.detail).split("/");
    return d.tool + ", \u2026/" + parts.slice(-2).join("/");
  }

  // The 4b state of a box or run, in the map's words: [st, word or null].
  // M7 Step 10c (design section 5): a run Claude Code stopped. word: row 2 of its box; bar: the words in the bar's
  // place (resetWords: "back at 14:20", or "limit reset at 14:20" once passed, when the reset time is known, else none; "sign in to resume", the only needs-you on a
  // box); row: the List's and the history's words. null for any other reason.
  function haltOf(reason, resets) {
    if (reason === "usage_limit") {
      var back = resets ? resetWords(resets) : "";       // round 3b (S2): "back at 14:20" or "limit reset at 14:20"
      return { kind: reason, word: Words.t("halt.usage"), bar: back,
               row: back ? Words.t("halt.usageRowBack", { back: back }) : Words.t("halt.usageRow") };
    }
    if (reason === "signed_out") return { kind: reason, word: Words.t("halt.signedOut"), bar: Words.t("halt.signIn"), row: Words.t("halt.signedOutRow") };
    return null;
  }

  function st4(state, wait) {
    var st = ST4[state] || null;
    // 4b.2.1 round 2: a chat that ended its turn is "turn" (the hollow bubble), never "needs"
    if (state === "waiting" && wait === "reply") st = "turn";
    return [st, state === "waiting" ? (WAIT_WORDS[wait] || null) : null];
  }

  // The chat that lights a box, for the waiting words' time.
  function chatOfBox(tl, name) {
    return ((tl && tl.chats) || []).filter(function (c) { return (c.boxes || []).indexOf(name) >= 0; })[0] || null;
  }

  // The node line, the list's "Now" and the box's "Doing now:" (section 3).
  function liveNow(bx, tl, name) {
    var d = bx.doing, c = chatOfBox(tl, name), since = (c && c.last_event) || bx.last_event || bx.run_since;
    var last = (bx.history && bx.history[0]) || {};
    // M7 Step 8.7: the result of its work through the run wrapper, for a while after it ended; round 2:
    // or that work still running, whatever the state word says
    var wn = workNow(bx.work);
    var we = workEnd(bx.work) || wn, plus = we ? "; " + we : "", ws = workShort(bx.work) || wn, wshort = ws ? "; " + ws : "";
    if (bx.state === "working" && bx.wait === "bg") {
      // round 3 (16c): waiting on its own background command; M7 Step 8.7: named, and counted when it counts
      var bs = (bx.bg && bx.bg.since) || since, wk = bx.work && bx.work.state === "running" ? bx.work : null;
      var what = wk && wk.what ? wk.what : Words.t("live.bgCommand");
      var bl = what + " " + bgSince(bs, wk);
      return { node: bgSince(bs, wk), row: bl, box: bl };
    }
    if (bx.state === "quiet") {
      // The owner's correction (2026-10-31): a quiet chat's box is not doing anything, never waiting on you
      var qs = bx.quiet_since || since, ql = Words.t("live.idleSince", { time: timeOf(qs) }) + plus;
      return { node: Words.t("live.since", { time: timeOf(qs) }) + wshort, row: ql, box: ql };
    }
    if (bx.state === "working") {
      // round 4 (item 2): a working chat whose last line is not a tool step keeps its last step:
      // "last step Bash, at 15:39"; "no tool step yet" only when it truly has none
      // M7 Step 8.7 round 2: in its own turn while its wrapper's work runs, that work shows beside it
      var dv = d ? { text: d.text, time: timeOf(d.ts) } : null;
      var wl = d ? (d.last_step ? Words.t("live.lastStepAt", dv) : Words.t("live.doingAt", dv)) : Words.t("live.noToolStep");
      var wnode = d ? (d.last_step ? Words.t("live.lastStep", { text: shortDoing(d) }) : shortDoing(d)) : Words.t("live.noToolStep");
      return { node: wnode + (wn ? "; " + wn : ""), row: wl + (wn ? "; " + wn : ""),
               box: wl + (wn ? "; " + wn : "") };
    }
    if (bx.state === "waiting") {
      // M7 Step 4b.1 (item B): the newest open wait's time, never an older chat's
      if (bx.wait_since) since = bx.wait_since;
      var t = bx.wait_since || (d && d.ts) || since;
      // 4b.2.1 round 2 (build note 12b): a question has its own words; the Now line never says "waiting for
      // you" (the state word beside it already says "waiting for your reply")
      var wv = { time: timeOf(bx.wait === "permission" || bx.wait === "question" ? t : since), n: minsSince(since) };
      var box = bx.wait === "permission" ? Words.t("wait.boxPermission", wv) : bx.wait === "question" ? Words.t("wait.boxQuestion", wv)
        : bx.wait === "reply" ? Words.t("wait.boxReply", wv) : Words.t("wait.boxOther", wv);
      // M7 Step 4b round 2 (C6): the list's "Now" in the short words of mockups 4b-C and 4b-F
      var row = bx.wait === "permission" ? Words.t("wait.rowPermission", wv) : bx.wait === "question" ? Words.t("wait.rowQuestion", wv)
        : bx.wait === "reply" ? Words.t("wait.rowReply", wv) : Words.t("wait.rowOther", wv);
      var reply = bx.wait === "reply";
      if (reply) { row += plus; box += plus; }
      else if (wn) { row += "; " + wn; box += " " + wn + "."; }   // M7 Step 8.7 round 2: its work still runs
      return { node: Words.t("live.since", { time: wv.time }) + (reply ? wshort : wn ? "; " + wn : ""), row: row, box: box, label: Words.t("wait.yourMove") };
    }
    if (bx.state === "finished") {
      var at = last.stopped_at || last.last;
      var fl = (at ? Words.t("live.finishedAtTime", { time: timeOf(at) }) : Words.t("state.ended")) + plus;
      return { node: ws || "", row: fl, box: fl };
    }
    if (bx.state === "stopped") {
      var hw = haltOf(bx.reason, bx.resets);         // M7 Step 10c: a usage limit or a sign-out, in plain words
      if (hw) return { node: hw.row, row: hw.row, box: hw.row };
      var ls = last.last || bx.last_event;
      // M7 Step 8.7: its wrapper's work had no end line by its time limit
      var w = bx.reason === "no_word" ? Words.t("live.stoppedWhy", { why: we || Words.t("live.bgNoWord") })
        : Words.t("live.stoppedNoSign", { time: timeOf(ls) }) + (wn ? "; " + wn : "");
      return { node: bx.reason === "no_word" ? ws || Words.t("live.noWord") : wn || "", row: w, box: w };
    }
    return null;
  }

  // M7 Step 4b round 3 (sections 15, 16): a time from today reads "10:07"; any other day carries it
  // ("Fri 02:25").
  function dayTime(ts) {
    var d = toDate(ts);
    if (!d) return "";
    return d.toDateString() === new Date().toDateString() ? timeOf(ts) : Words.date(d, "weekday") + " " + timeOf(ts);
  }
  // Step 13c round 3b: the same moment said "at" it: "às 14:05" today, "na sex às 02:25" or "no sáb às 09:00"
  // another day in Portuguese; English reads exactly as dayTime ("14:05", "Fri 02:25").
  function dayTimeAt(ts) {
    var d = toDate(ts);
    if (!d) return "";
    var v = { time: timeOf(ts) };
    if (d.toDateString() === new Date().toDateString()) return Words.t("rep.atTime", v);
    v.day = onDay(d.getFullYear() + "-" + (d.getMonth() + 1) + "-" + d.getDate(), shortDay);
    return Words.t("run.atDay", v);
  }
  // M7 Step 10c round 3b (S2): when a usage limit resets, by the clock now. Still ahead: "back at 14:20" today,
  // "back at Sat 09:00" within 6 days, else "back on 2 Dec". Passed: "limit reset at 14:20" today, "limit reset
  // Sat 09:00" within 6 days, else "limit reset 16 Nov" (a weekday alone would be another week).
  function resetWords(ts) {
    var d = toDate(ts);
    if (!d) return "";
    var past = d.getTime() <= Date.now(), now = new Date();
    var days = Math.round((new Date(d.getFullYear(), d.getMonth(), d.getDate()) - new Date(now.getFullYear(), now.getMonth(), now.getDate())) / 86400000);
    if (days === 0) {
      var v0 = { time: timeOf(ts) };
      return past ? Words.t("reset.atToday", v0) : Words.t("reset.backToday", v0);
    }
    if (Math.abs(days) <= 6) {
      var v6 = { day: Words.date(d, "weekday"), time: timeOf(ts) };
      return past ? Words.t("reset.atWeek", v6) : Words.t("reset.backWeek", v6);
    }
    var vd = { day: Words.date(d, "day-month") };
    return past ? Words.t("reset.atDay", vd) : Words.t("reset.backDay", vd);
  }
  // "ran under a minute", "ran 41 min", "ran 2 h 2 min"
  function ranFor(a, b) {
    var x = toDate(a), y = toDate(b);
    if (!x || !y) return "";
    var m = Math.floor(Math.max(0, y.getTime() - x.getTime()) / 60000);
    if (m < 1) return Words.t("run.ranUnderMinute");
    return Words.t("run.ran", { time: m < 60 ? Words.t("time.min", { n: m }) : Words.t("time.hMin", { h: Math.floor(m / 60), m: m % 60 }) });
  }
  var TRIES = [Words.t("run.try1"), Words.t("run.try2"), Words.t("run.try3")];

  function stepsOf(n) { return Words.tn("run.steps", n); }

  // The box's runs and the list row's lines (sections 4, 15 and 16): the runs of this step, newest
  // first, each labelled by its round from its name ("round 2", an older try of the same round
  // "round 2 (first try)", a run with no round "run started 09:31"), never by its id alone; the
  // engine switch; the earlier steps in one muted line. Also the round row: the label of the run the
  // box shows and one mark per run, oldest first.
  function runsOf(bx, cur) {
    var hist = (bx.history || []).filter(function (h) { return h.kind === "run"; });
    var mine = hist.filter(function (h) { return !cur || (h.step && String(h.step).toLowerCase() === String(cur).toLowerCase()); });
    // M7 Step 8 (keep history across a step change): the newest earlier step's runs stay in the round
    // row, the List's Runs and the box (the server's step_history, never cut by the 20 newest runs)
    var sh = bx.step_history && bx.step_history.step ? bx.step_history : null;
    // round 2 (S2): every earlier step, newest first, each with its own rows and counts from all its runs
    var es = (bx.earlier_steps || []).filter(function (s) { return s && s.step; });
    if (!es.length && sh) es = [sh];
    if (es.length) sh = es[0];
    function stepKey(s) { return String(s).toLowerCase(); }
    var stepRows = {};
    es.forEach(function (s) {
      stepRows[stepKey(s.step)] = (s.rows || []).filter(function (h) { return h.kind === "run" && mine.indexOf(h) < 0; });
    });
    function inSome(h) { return !!(h.step && stepRows[stepKey(h.step)]); }
    var old = sh ? stepRows[stepKey(sh.step)] || [] : [];
    // runs of another step that are no history (a run of another step started after the step was set)
    var other = hist.filter(function (h) { return mine.indexOf(h) < 0 && h.step && !inSome(h); });
    var steps = [];
    other.forEach(function (h) { if (steps.indexOf(h.step) < 0) steps.push(h.step); });
    var sw = bx.engine_switch;
    var switchText = sw ? Words.t("run.switched", { from: sw.from_name, to: sw.to_name, time: timeOf(sw.at) }) : "";
    // the tries of one round, oldest first: the newest keeps "round 2". M7 Step 10d (carry-over 3): a round is its
    // number and its letter, so 8 and 8b are two rounds, each with its own tries ("round 8b")
    function rk(h) { return h.round + roundPart(h.round_id); }
    function triesOf(list) {
      var by = {};
      list.slice().reverse().forEach(function (h) {
        if (h.round === null || h.round === undefined) return;
        (by[rk(h)] = by[rk(h)] || []).push(h);
      });
      return by;
    }
    var byRound = triesOf(mine), oldByRound = triesOf(old), byStep = {};
    Object.keys(stepRows).forEach(function (k) { byStep[k] = triesOf(stepRows[k]); });
    // round 2 (C, F5): a run under its own step's heading says its round only ("round 11")
    function stepLabel(h) { return labelIn(h, byStep[stepKey(h.step)] || oldByRound); }
    // Step 13c: a label is built from its parts (round, note, start), never read back from shown words.
    function labelBits(h, by) {
      if (h.round === null || h.round === undefined) {
        // M7 Step 10d (item 4): a round outside a step says its round and its loop ("round 2 (fix loop)")
        var lp = /^(.+) r(\d+[a-z]?)$/.exec(h.round_id || "");
        return lp ? { round: lp[2], note: lp[1] } : { time: dayTime(h.started) };
      }
      var xs = by[rk(h)] || [h], i = xs.indexOf(h);
      if (i >= xs.length - 1) return { round: rk(h) };
      // 4b.1 round 2 (section 14.3): an older run of the round that finished is no "first try" (4b's
      // word for a stopped or replaced try): "round 1 (earlier run)"
      return { round: rk(h), note: h.status === "finished" ? Words.t("run.earlierRun") : (TRIES[i] || Words.t("run.tryN", { n: i + 1 })) };
    }
    // step: the earlier step the run belongs to ("round 11 (Step 6)"); lower: the spoken form ("(step 6)")
    function labelText(b, step, lower) {
      var v = { round: b.round, note: b.note, time: b.time, step: step };
      if (step === undefined) return b.time !== undefined ? Words.t("run.started", v) : b.note !== undefined ? Words.t("run.roundNote", v) : Words.t("run.round", v);
      if (b.time !== undefined) return lower ? Words.t("run.startedStepLow", v) : Words.t("run.startedStep", v);
      if (b.note !== undefined) return lower ? Words.t("run.roundNoteStepLow", v) : Words.t("run.roundNoteStep", v);
      return lower ? Words.t("run.roundStepLow", v) : Words.t("run.roundStep", v);
    }
    function labelIn(h, by) { return labelText(labelBits(h, by)); }
    function label(h) { return labelIn(h, byRound); }
    // Step 8: an earlier step's run says its step after the round, in its own words: "round 11 (Step 6)"
    function oldLabel(h, lower) { return labelText(labelBits(h, oldByRound), h.step, lower); }
    function going(h) { return h.status === "working" || h.status === "waiting"; }
    // M7 Step 4b.2 (item I, 4): a finished run that marked fewer phases than it named ("2 of 5 phases")
    // is finished, but the board cannot say all its work was done: no "100%" beside its phases
    function shortPhases(h) { return h.status === "finished" && h.bar_kind === "phases" && h.phases_total && (h.phases_done || 0) < h.phases_total; }
    // M7 Step 4b.2 (item C): "383 steps, past the usual 104" for a run not finished past its role's usual
    // step count, else ""
    function pastWords(h) {
      if (h.status === "finished" || h.bar_kind !== "steps" || !bx.usual_steps) return "";
      var u = Math.round(bx.usual_steps), n = h.steps || 0;
      return n > u ? Words.tn("run.pastUsual", n, { u: u }) : "";
    }
    function pct(h) {
      if (shortPhases(h)) return null;
      if (h.status === "finished") return 100;
      return h.bar === null || h.bar === undefined ? null : Math.max(0, Math.min(99, Math.round(+h.bar || 0)));
    }
    function when(h) {
      if (h.status === "working" && h.wait === "bg") {
        var hc = h.bg_work && h.bg_work.state === "running" ? workCount(h.bg_work) : null;
        return Words.t("run.bgSince", { what: bgWord(h.bg_tests, h.bg_work), time: dayTime(h.bg_since || h.last) }) + (hc ? ", " + hc : "");
      }
      if (h.status === "working") return Words.t("run.workingSince", { time: dayTime(h.started) });
      // 4b.2.1 round 2 (build note 12b): a run waits on a permission or a question, never on a reply
      if (h.status === "waiting") {
        var wv = { time: dayTime(h.perm || h.last) };
        return h.wait === "question" ? Words.t("run.askingSince", wv) : Words.t("run.approvalSince", wv);
      }
      // M7 Step 4b.1 (item F, section 5): a round a reviewer sent back says so after its state
      // M7 Step 10d (carry-over 6): the round a reviewer's sent back sends it to, paired by time on the server for
      // every row (review_next), never by an equal round id
      if (h.status === "finished") {
        var ft = dayTimeAt(h.stopped_at || h.last);
        return typeof h.review_next === "number" && newestTry(h) && mine.indexOf(h) >= 0
          ? Words.t("run.finishedSentBack", { time: ft, n: h.review_next }) : Words.t("run.finishedAt", { time: ft });
      }
      if (h.status === "stopped") return Words.t("run.stoppedAt", { time: dayTimeAt(h.stopped_at || h.last) });
      return h.status || "";
    }
    function newestTry(h) { var xs = byRound[rk(h)]; return !xs || xs[xs.length - 1] === h; }
    function mark(h) {
      if (h.status === "finished") return "done";
      if (h.status === "working") return h.wait === "bg" ? "own" : "work";
      if (h.status === "waiting") return "needs";
      return "stopped";
    }
    function facts(h) {
      var out = [], n = h.steps || 0;
      // 4b.2 (item I, 4): a finished run's phases short of its total say they are what it marked
      // Step 13c: the phases line is one sentence per form (marked or not, going or not)
      if (h.bar_kind === "phases" && h.phases_total) {
        var pv = { done: h.phases_done, total: h.phases_total, steps: stepsOf(n) };
        out.push(shortPhases(h) ? (going(h) ? Words.t("run.phasesMarkedSoFar", pv) : Words.t("run.phasesMarked", pv))
                                : (going(h) ? Words.t("run.phasesSoFar", pv) : Words.t("run.phases", pv)));
      }
      else if (going(h) && h.bar_kind === "steps" && bx.usual_steps) {
        // round 4 (item 3): past the usual count never "215 of about 169"; 4b.2 (item C, the owner's yes):
        // "215 steps, past the usual 169"
        var u = Math.round(bx.usual_steps);
        out.push(n > u ? pastWords(h) : Words.t("run.ofAbout", { n: n, u: u }));
      }
      else out.push(going(h) ? Words.tn("run.stepsSoFar", n) : stepsOf(n));
      // M7 Step 4b.1 (item H): the time it has run, and its time left while it goes
      var tw = h.time ? timeWords(h.time, h.status, h.wait, "", h.started, h.stopped_at) : null;
      // 4b.1 round 2 (section 14.2): a woken run's time is only the stretches it worked
      var woke = worked(h.time);
      var started = Words.t("run.startedAt", { time: dayTimeAt(h.started) });
      if (going(h)) out.push(started + (tw && tw.facts ? ", " + tw.facts : ""));
      else if (h.status === "finished") out.push(started + ", " + (woke ? woke : ranFor(h.started, h.stopped_at || h.last)));
      else {
        var ran = woke ? started + ", " + woke : ranFor(h.started, h.stopped_at || h.last);
        if (ran) out.push(ran);
        var set = mine.indexOf(h) >= 0 ? mine : (h.step && stepRows[stepKey(h.step)]) || old;
        var by = h.replaced_by ? set.filter(function (y) { return y.agent === h.replaced_by[0]; })[0] : null;
        if (h.reason === "replaced" && by) {
          out.push(Words.t("run.replacedBy", { label: set === mine ? label(by) : stepLabel(by), time: dayTimeAt(h.replaced_by[1] || by.started) }));
        }
        if (h.reason === "perm_unanswered") out.push(Words.t("run.stoppedAsking"));
        var hw = haltOf(h.reason, h.resets);             // M7 Step 10c
        if (hw) out.push(hw.row);
        // M7 Step 8.7: its wrapper's work had no end line by its time limit
        if (h.reason === "no_word") out.push(workEnd(h.bg_work) || Words.t("live.bgNoWord"));
      }
      return out.join(", ");
    }
    function aria(h, p, lab) {
      var l = lab.replace(/ \((.*)\)$/, ", $1");
      l = l.charAt(0).toUpperCase() + l.slice(1);
      if (h.status === "finished") return Words.t("run.ariaFinished", { label: l });
      // 4b.2 (item C): past its usual count, the count, never a percent
      var av = { label: l, past: pastWords(h) };
      if (av.past) return h.status === "stopped" ? Words.t("run.ariaPastStopped", av) : Words.t("run.ariaPast", av);
      if (h.status === "stopped") return Words.t("run.ariaHeld", { label: l, pct: p });
      return Words.t("run.ariaEst", { label: l, pct: p });
    }
    function item(h, lab) {
      var p = pct(h), st = ST4[h.status] || "idle";
      return { st: st, glyph: h.status === "working" && h.wait === "bg" ? "bgwait" : null, wait: h.status === "working" && h.wait === "bg" ? "own" : null,
               label: lab, pct: p, est: h.status !== "finished", past: pastWords(h) || null,
               when: when(h), aria: p === null ? "" : aria(h, p, lab), facts: facts(h),
               engine: h.model_name, engineKind: h.model_kind, id: String(h.agent || "").slice(0, 8), agent: h.agent };
    }
    var items = mine.map(function (h) { return item(h, label(h)); });
    // round 2 (S2): one group per earlier step, newest first: its heading counts all its runs
    var groups = es.map(function (s) {
      var rs = stepRows[stepKey(s.step)] || [], n = Math.max(s.runs || 0, rs.length);
      return { step: s.step, runs: n, title: Words.t("run.inStep", { step: s.step, n: n }),
               items: rs.map(function (h) { return item(h, stepLabel(h)); }) };
    }).filter(function (g) { return g.items.length; });
    var oldItems = groups.length ? groups[0].items : [];
    // the run the box shows: its round names the row. Step 8: the round row keeps every dot, oldest left,
    // the earlier step's as plain pale marks ("h"); its spoken label adds the step ("round 11 (step 6)").
    // Round 2 (N2): the marks go by their start time, so a board set back to an older step keeps time order.
    var shown = mine.filter(function (h) { return h.agent && h.agent === bx.run_shown; })[0] || mine[0] || null;
    var marks = old.map(function (h) { return { m: mark(h), n: oldLabel(h, true), h: true, t: h.started || "" }; })
      .concat(mine.map(function (h) { return { m: mark(h), n: label(h), t: h.started || "" }; }))
      .sort(function (x, y) { return x.t < y.t ? -1 : x.t > y.t ? 1 : 0; })
      .map(function (x) { var o = { m: x.m, n: x.n }; if (x.h) o.h = true; return o; });
    // round 2 (A): the map box's own marks: this step's runs only, oldest first
    var boxMarks = mine.slice().reverse().map(function (h) { return { m: mark(h), n: label(h) }; });
    var rounds = null;
    if (shown && (marks.length > 1 || (shown.round !== null && shown.round !== undefined))) {
      rounds = { label: label(shown), marks: marks.length > 1 ? marks : [] };
    } else if (!shown && old.length) {
      // nothing ran in this step yet: the row says the earlier step's newest round, with its step
      rounds = { label: oldLabel(old[0]), marks: marks.length > 1 ? marks : [], hist: true };
    }
    var many = items.length >= 2 || oldItems.length > 0;
    function miniOf(r) {
      // round 4 (5b): a stopped try is "est" too; 4b.2 (item C): past the usual, the count, never a percent
      return { label: r.label, rest: (r.past ? r.past + ", " : r.pct === null ? "" : r.pct + "%" + (r.est ? " " + Words.t("bar.est") : "") + ", ") + r.when };
    }
    // round 2 (S2, 2026-11-17): the List's Runs: this step's lines, then each earlier step under its
    // own heading (its count from all its runs); "and N more" counts every run, never only the rows sent
    var mini = many ? items.map(miniOf) : null;
    if (mini) {
      mini.total = items.length;
      mini.steps = groups.map(function (g) { return { title: g.title, lines: g.items.map(miniOf), total: g.runs }; });
    }
    var older = groups.slice(1), olderRuns = 0;
    older.forEach(function (g) { olderRuns += g.runs; });
    // round 2 (8.3, S3): the tab counts runs only; a round is only ever a name ("round 11")
    function tabWords(s) {
      var n = Math.max(s.runs || 0, 1), fin = s.finished || 0, stp = s.stopped || 0, r = s.last_round;
      var said = fin === n ? Words.tn("tab.allFinished", n) : stp === n ? Words.tn("tab.allStopped", n)
        : Words.t("tab.finishedStopped", { fin: fin, stp: stp });
      var again = s.rerun && s.rerun.length ? (s.rerun.length === 1 ? Words.t("tab.againOne", { round: s.rerun[0] })
                                                                     : Words.t("tab.againMany", { rounds: Words.list(s.rerun) })) : "";
      var last = r !== null && r !== undefined ? Words.tn("tab.lastRound", n, { round: r }) : "";
      var lastStop = s.last_status === "stopped" && stp !== n ? (last ? Words.t("tab.stopped") : Words.t("tab.lastStopped")) : "";
      return Words.t("tab.line", { step: s.step, runs: Words.tn("rs.runs", n), said: said, rest: again + last + lastStop });
    }
    var before = older.length ? " " + Words.t("tab.before", { steps: Words.tn("tab.moreSteps", older.length), runs: Words.tn("rs.runs", olderRuns) }) : "";
    return {
      block: many ? { title: items.length ? Words.t("run.inStep", { step: cur || "", n: items.length }) : "", switch: switchText ? cap(switchText) + "." : "",
                      items: items,
                      prev: groups.length ? groups[0] : null,
                      // round 2 (8.2): the older steps fold under "Earlier steps (N)", "M runs" at its right
                      older: older.length ? { title: Words.t("run.earlierSteps", { n: older.length }), runs: Words.tn("rs.runs", olderRuns),
                                              steps: older } : null,
                      // runs of another step that are no history (started after the step was set) keep one muted line
                      earlier: other.length ? Words.t("run.otherSteps", { steps: steps.join(", "), runs: Words.tn("rs.runs", other.length) }) : "" } : null,
      switchLine: switchText,
      rounds: rounds,
      boxMarks: boxMarks,
      mini: mini,
      // the pale tab on the map box: the newest earlier step, its mark and its run count (Step 8, round 2)
      tab: sh ? { step: sh.step, runs: Math.max(sh.runs || 0, old.length), engine: sh.engine || "",
                  mark: sh.last_status === "stopped" ? "stopped" : "done",
                  allFinished: !!sh.all_finished,
                  label: (tabWords(sh) + before).replace(/\.$/, ""),
                  words: tabWords(sh) + before + " " + Words.t("tab.openBox") } : null
    };
  }
  function cap(t) { return t ? t.charAt(0).toUpperCase() + t.slice(1) : ""; }

  function shortTest(id) { var p = String(id).split("."); return p[p.length - 1]; }

  // A box's warnings (section 5): [{kind, code, node, row, box, label}].
  function warnFlags(tl, name, cur) {
    var w = (tl && tl.warnings) || {}, out = [];
    var bx = (tl.boxes || {})[name] || {};
    var codes = bx.warn || [];
    if (codes.indexOf("tests_dropped") >= 0 && w.tests_dropped) {
      var t = w.tests_dropped, miss = t.missing || [];
      var few = miss.slice(0, 3).map(shortTest).join(", ");
      out.push({ kind: "alarm", code: "tests_dropped", node: Words.t("warn.testsNode"),
                 row: miss.length > 3 ? Words.t("warn.testsRowMore", { from: t.from, to: t.to, names: few, n: miss.length - 3 })
                                      : Words.t("warn.testsRow", { from: t.from, to: t.to, names: few }),
                 label: Words.t("warn.testsLabel"), box: Words.t("warn.testsBox", { from: t.from, to: t.to, names: miss.join(", ") }) });
    }
    if (codes.indexOf("off_plan") >= 0) {
      var said = {};
      ((w.off_plan) || []).forEach(function (c) {
        c.runs.forEach(function (r) {
          var run = ((tl.runs) || []).filter(function (x) { return x.agent === r.agent; })[0];
          if (!run || run.role !== name) return;
          // round 3 (item 10): one line per distinct reason
          if (said[r.why]) return;
          said[r.why] = true;
          var ov = { step: cur, name: r.name };
          out.push({ kind: "alarm", code: "off_plan", node: Words.t("warn.offNode", ov), row: Words.t("warn.offRow", ov),
                     label: Words.t("warn.offLabel"), box: Words.t("warn.offBox", ov) });
        });
      });
    }
    if (codes.indexOf("same_file") >= 0) {
      (w.same_file || []).forEach(function (f) {
        if ((f.boxes || []).indexOf(name) < 0) return;
        var others = f.runs.filter(function (r) { return r.box !== name; }), since = (w.same_file_since || {})[f.file];
        var boxes = others.map(function (r) { return r.box || r.name; }), runs = others.map(function (r) { return r.name; });
        var at = since ? Words.t("warn.sinceTail", { time: timeOf(since) }) : "";
        // M7 Step 4b round 2 (C4): mockup 4b-B's words
        out.push({ kind: "warn", code: "same_file", node: Words.t("warn.fileNode"),
                   row: Words.t("warn.fileRow", { names: Words.list(boxes), file: f.file }) + at, label: Words.t("warn.fileLabel"),
                   box: Words.tn("warn.fileBox", runs.length > 1 ? 2 : 1, { names: Words.list(runs) || Words.t("warn.anotherRun"), file: f.file, at: at }) });
      });
    }
    if (codes.indexOf("perm_unanswered") >= 0) {
      (w.perm_unanswered || []).forEach(function (x) {
        if (x.box !== name) return;
        // round 3 (item 12, the owner's yes): never "waiting" forever once the log records its end
        var pt = x.perm ? { time: timeOf(x.perm) } : null;
        out.push({ kind: "warn", code: "perm_unanswered", node: Words.t("warn.permNode"),
                   row: pt ? Words.t("warn.permRowAt", pt) : Words.t("warn.permRow"),
                   label: Words.t("warn.permLabel"),
                   box: pt ? Words.t("warn.permBoxAt", pt) : Words.t("warn.permBox") });
      });
    }
    if (codes.indexOf("stall") >= 0) {
      (w.stall || []).forEach(function (x) {
        if ((x.boxes || []).indexOf(name) < 0) return;
        var m = minsSince(x.last_agent);
        // M7 Step 4b round 2 (C4, C6): mockup 4b-C's words
        var sv = { time: timeOf(x.last_agent), n: m, name: x.last_name, stop: timeOf(x.last_stop) };
        out.push({ kind: "warn", code: "stall", node: Words.t("warn.stallNode"),
                   row: Words.t("warn.stallRow", { n: minsSince(x.last_stop), time: timeOf(x.last_stop) }),
                   label: Words.t("warn.stallLabel"), box: Words.t("warn.stallBox", sv) + (x.last_name
                     ? " " + (x.last_status === "finished" ? Words.t("warn.stallLastFinished", sv) : Words.t("warn.stallLastStopped", sv)) : "") });
      });
    }
    return out;
  }

  // The map head's alerts (section 5), alarms first in fullmap.js: [{kind, code, main, more}].
  function alertsOf(tl, cur) {
    var w = (tl && tl.warnings) || {}, out = [];
    (w.off_plan || []).forEach(function (c) {
      var n = c.runs.length, r = c.runs[0];
      var run = ((tl.runs) || []).filter(function (x) { return x.agent === r.agent; })[0] || {};
      // M7 Step 4b round 2 (C4): "... runs in the supervisor\u2019s chat, and step 4b has no researcher."
      var word = r.why === "not_in_step" ? run.role : (run.said_role || run.agent_type || Words.t("warn.suchRole"));
      out.push({ kind: "alarm", code: "off_plan", main: n > 1 ? Words.t("alert.offMany", { n: n }) : Words.t("alert.offOne"),
                 more: Words.t("alert.offMore", { name: r.name, chat: chatWords(tl, c.session).replace(/'/g, "\u2019"), step: cur,
                                                  role: word || Words.t("warn.suchRole") }) });
    });
    if (w.tests_dropped) {
      var t = w.tests_dropped;
      // M7 Step 4b round 2 (C4): mockup 4b-B's sentence. Who ran the tests is not in the log (a
      // tool step keeps no command), so it says when the full run started.
      var miss = t.missing || [], shown = miss.slice(0, 3).map(shortTest);
      if (miss.length > 3) shown.push(Words.t("names.more", { n: miss.length - 3 }));
      out.push({ kind: "alarm", code: "tests_dropped", main: Words.t("alert.testsMain", { from: t.from, to: t.to }),
                 more: Words.tn("alert.testsMore", miss.length === 1 ? 1 : 2, { names: Words.list(shown), time: timeOf(t.run) }) });
    }
    (w.same_file || []).forEach(function (f) {
      var since = (w.same_file_since || {})[f.file];
      var fv = { names: Words.list(f.runs.map(function (r) { return r.name; })), time: since ? timeOf(since) : "" };
      out.push({ kind: "warn", code: "same_file", main: Words.t("alert.fileMain", { file: f.file }),
                 more: since ? Words.t("alert.fileSince", fv) : Words.t("alert.fileWhile", fv) });
    });
    return out;
  }

  // ------------------------------------------------------------ the full map window (M7 Step 3c)

  // What the full map draws (page/fullmap.js). The team file's agents in their places; with the
  // live feed (M7 Step 4a, server/teamlive.py) each role shows its basic state: working while a
  // run matched to it goes, finished when it stopped, grey "not used in this step" when the
  // current step does not use it, else not started. The map is role boxes only (the owner,
  // 2026-10-29): a run from any chat lands in its role's box, a chat that launches agents lights
  // the supervisor box they report to, a chat that launches none adds nothing, and two runs of
  // one role at once are one box with "2 runs". The runs that match no role are dashed nodes
  // under their parent run, else under the supervisor box their chat lights. A supervisor box
  // whose runs run another step than the board's carries the flag. null when the project has no
  // sound team file.
  function mapModel(p, b) {
    var team = p && p.team;
    if (!team || !team.ok) return null;
    var tl = teamLive(p, b);
    var cur = team.current_step_id || null;
    var unused = {};
    (team.unused || []).forEach(function (n) { unused[n] = true; });
    var boxes = (tl && tl.boxes) || {};
    // A supervisor box carries the flag of the off-step runs that report to it; a role lit by a
    // run of another step says so in its box only (its node stays calm: one amber box per chat).
    function flagged(o, bx) {
      var w = tl ? boxFlag(tl, o.id, cur) : null;
      if (w) { o.flag = w.node; o.flagRow = w.row; o.flagBox = w.box; return o; }
      var rf = bx && bx.run ? runFlag(runOf(tl, bx.run), cur) : null;
      if (rf) o.flagBox = rf.box;
      return o;
    }
    var agents = (team.agents || []).map(function (a) {
      var bx = tl ? boxes[a.name] : null;
      var st = bx ? bx.st : (unused[a.name] ? "unused" : "idle");
      var ran = !!(bx && bx.ran);
      var going = bx ? bx.working || 0 : 0;
      var o = flagged({ id: a.name, name: a.name, role: String(a.role || ""), st: st, up: a.reports_to,
               plan: a.plan_model, planName: a.plan_model_name, planKind: a.plan_model_kind,
               ran: ran, run: ran ? bx.model : null, runName: ran ? bx.model_name : null, runKind: ran ? bx.model_kind : null,
               now: "", does: a.purpose || "", why: a.why || "", phase: a.phase || "",
               last: ran && bx.last_event ? ago(bx.last_event) : "", off: false,
               reviews: (a.reviews || []).slice(), hands: (a.hands_off_to || []).slice(), pct: null,
               steps: ran ? bx.steps || 0 : null, hist: !ran, about: agentAbout(p, a.name), stepId: cur,
               nRuns: going, runList: going > 1 ? nowRunWords(tl, bx.now_runs) : [],
               nowRuns: going > 1 ? nowRunLines(tl, bx.now_runs) : [], share: going > 1 ? shareRows(bx.share, bx.history) : [],
               stepNote: bx && bx.step_unclear && bx.step_unclear.length ? stepNote(a.name, bx.step_unclear, cur) : "" }, bx);
      if (bx && bx.state) live4b(o, bx, tl, cur);
      // M7 Step 9c (C): an outside helper: its own calm box in the Helpers lane ("watching" while a run works)
      if (a.kind === "helper") {
        o.helper = true;
        o.flag = null; o.flagRow = null; o.flagBox = null; o.flags = []; o.boxMarks = [];
        o.glyph = "eye";
        if (o.st === "work") o.word = Words.t("helper.watching");
      }
      roundWait(o, bx);
      swapWords(o);
      o.pulse = pulseOf(bx);              // M7 Step 12 part B (#13, #15): its live line
      // M7 Step 12: what it did (the List, the Team rows and the chosen box); with no run in this step, the step
      // its box's pale tab names, with the same run count
      var dfa = didFacts(bx, cur);
      o.didRun = dfa.run;
      o.didBefore = !dfa.run && o.histTab && o.histTab.step ? { step: String(o.histTab.step), n: o.histTab.runs || 0 } : dfa.before;
      return o;
    });
    ((tl && tl.nodes) || []).forEach(function (n) {
      if (n.kind !== "run") return;
      // running and ended as they are; any other state of the feed (stale) reads "quiet",
      // never "not started" (3c round 2, R4).
      var r = runOf(tl, n.agent), rf = runFlag(r, cur);
      // Round 5: a run whose name is not in view, or an unclear one, reads "role not clear",
      // never "not in the plan"; its box says why, in its own true words.
      var subWord = Words.t("why.subAgent");
      agents.push({ id: n.id, name: n.name || n.role || subWord, role: n.role || subWord, st: n.st, up: n.up,
                    by: n.launched_by === "run" ? n.up : Words.t("live.mainSessionLower"),
                    plan: null, planName: null, planKind: null,
                    ran: true, run: n.model || null, runName: n.model_name, runKind: n.model_kind,
                    now: n.st === "work" ? currentText(n.current) || "" : "",
                    does: n.description || (n.role_unclear ? Words.t("why.notKnown") : ""),
                    why: runWhy(n, cur), phase: "",
                    last: n.last_event ? ago(n.last_event) : "", off: true, unclear: !!n.role_unclear,
                    reviews: [], hands: [], pct: null,
                    steps: n.steps || 0, hist: false, stepId: cur, flagBox: rf ? rf.box : null,
                    // 9c (D): runs of one role share this node: "N runs now" while two or more work
                    nRuns: n.working || 0, runList: (n.working || 0) > 1 ? nowRunWords(tl, n.now_runs) : [],
                    nowRuns: (n.working || 0) > 1 ? nowRunLines(tl, n.now_runs) : [],
                    // 9c round 9: a shared node is named by its role on the map, never after one of its runs
                    share: (n.working || 0) > 1 ? shareRows(n.share, n.history) : [], roleWord: n.said_role || n.role || subWord,
                    // M7 Step 12: what it did, from its own runs (a node off the plan has no earlier step line)
                    didRun: didFacts(n, cur).run, didBefore: null, pulse: pulseOf(n) });
      if (n.status) {
        var x = agents[agents.length - 1], s4 = st4(n.status, n.wait);
        if (s4[0]) x.st = s4[0];
        x.word = s4[1];
        if (n.status === "working" && n.wait === "bg") { x.word = bgWord(n.bg_tests, n.bg_work); x.wait = "own"; x.glyph = "bgwait"; }
        x.steps = n.steps_total || x.steps;
        // M7 Step 8.7 round 2: wrapper work still running shows beside any other state word
        var xwn = workNow(n.bg_work);
        x.now = n.status === "working" && n.wait === "bg" ? bgSince(n.bg_since, n.bg_work)
          : [n.status === "working" ? (n.doing ? shortDoing(n.doing) : Words.t("live.noToolStep")) : "", xwn].filter(Boolean).join("; ");
        x.rowNow = n.status === "working" && n.doing ? Words.t("live.doingAt", { text: n.doing.text, time: timeOf(n.doing.ts) }) : null;
        x.alarmOff = (n.warn || []).indexOf("off_plan") >= 0;
        // M7 Step 10d (carry-over 8): an off-plan run's box carries its continued count, as a role's box does
        x.continued = n.continued || 0;
        x.costRising = !!n.cost_rising;
        // M7 Step 8.7: waiting on wrapper work that counts: the bar is its count
        x.bar4 = (n.wait === "bg" && workBar(n.bg_work)) ||
          { value: n.bar, kind: n.bar_kind, done: n.phases_done, total: n.phases_total, steps: n.steps_total, usual: null };
        // M7 Step 4b.2.1 (PAUSED): a run off the plan still working while the work is paused says so too
        if (tl && tl.paused && x.st === "work" && x.wait !== "own") { x.paused = "after-run"; x.word = PAUSED_WORDS["after-run"]; }
      }
    });
    var flags = stepFlags(tl);
    var paused = tl && tl.paused && tl.paused.since ? { since: tl.paused.since, reason: tl.paused.reason || "", at: timeOf(tl.paused.since) } : null;
    return { pid: p.id, title: p.name, ownId: p.own_id, agents: agents, groups: team.groups || [], live: { hand: [], rev: [] }, stepId: cur,
             newRound: tl && tl.new_round && tl.new_round.waiting && tl.new_round.waiting.length ? tl.new_round : null,
             flag: flags.length ? { lines: flagLines(flags, cur), more: flagMore(tl, flags) } : null,
             alerts: (tl && tl.warnings ? alertsOf(tl, cur) : []).concat(noLineAlerts(team)), paused: paused };
  }

  // M7 Step 9c (E, docs/M7-STEP9-DESIGN.md section 5): a loop box with no run in the new round waits for its
  // turn: the idle ring, "waiting", an empty well with no percent, the PLAN's model as plain text, and its
  // marks: the earlier rounds as they ended plus a hollow ring for the new round. Nothing moves.
  function roundWait(o, bx) {
    if (!bx || !bx.round_wait || o.helper) return;
    o.roundWait = bx.round_wait;
    o.st = "idle"; o.word = Words.t("roundWait.word"); o.wait = null; o.glyph = null; o.paused = null;
    o.ran = false; o.run = null; o.runName = null; o.runKind = null;
    o.bar4 = null; o.review = null; o.now = ""; o.nowBox = null; o.rowNow = null; o.time = null; o.continued = 0;
    o.costRising = false; o.halt = null;
    o.boxMarks = (o.boxMarks || []).concat([{ m: "next", n: Words.t("roundWait.mark", { n: bx.round_wait }) }]);
  }
  // 9c (E): a run on another model than the plan's: "planned Sonnet 5.5, ran Opus 5.5" (the box puts the swap
  // mark before the run's model; the List and the open box say these words)
  function swapWords(o) {
    // Step 13 round 4b (N1): the server's kind "none" ("model not recorded") is said from the list
    var ran = o.runKind === "none" ? Words.t("model.notRecorded") : o.runName;
    o.swap = o.ran && o.planName && o.runName && o.planName !== o.runName ? Words.t("swap.words", { plan: o.planName, ran: ran }) : null;
  }

  // M7 Step 9c (A): a saved map with a box that has no line is still drawn; the map head says so as a warning
  // (the checker, tools/validate_team.py, refuses such a file until the box is linked).
  function noLineAlerts(team) {
    // Step 13 round 4b (N4): the names as the boxes say them (a role type word name in the page's language)
    var ns = (team.no_line || []).map(function (x) { return x.name; }).filter(Boolean).map(Words.role);
    if (!ns.length) return [];
    // round 2 (N4): plain words for the fix, never a field name
    return [{ kind: "warn", code: "no_line", main: Words.tn("noLine.main", ns.length, { names: Words.list(ns) }),
              more: Words.tn("noLine.more", ns.length) }];
  }

  // M7 Step 4b.2.1 (PAUSED, section 7): the card's one line "Paused by you since 22:40" under the bar (or the
  // planning meter), from the team file's pause; null when the work is not paused.
  function cardPaused(p) {
    var tl = p && p.team_live;
    if (!tl || !tl.paused || !tl.paused.since) return null;
    return el("span", { cls: "card-paused", "data-card-paused": "" }, [stIcon("paused"), Words.t("paused.byYou", { time: timeOf(tl.paused.since) })]);
  }
  // The card's live mark while paused: a run still working keeps the blue edge and "working"; anything else
  // reads paused (no coloured edge, no live chip).
  function pausedKind(p, kind) {
    var tl = p && p.team_live;
    if (!tl || !tl.paused || !tl.paused.since || kind === "work") return kind;
    return "paused";
  }

  // ------------------------------------------------------------ M7 Step 4b.1: review and time words

  // Section 7: "under a minute", "18 min", "2 h 2 min", "2 h".
  function durWords(s) {
    if (s === null || s === undefined || isNaN(+s)) return "";
    var m = Math.floor(Math.max(0, +s) / 60);
    return m < 1 ? Words.t("rs.underMinute") : minWords(m);
  }
  // Time left, always an estimate: "a few minutes left"; "about 25 min left" (to 5 min up to an
  // hour); "about 1 h 20 min left" (to 10 min above).
  function leftWords(s) {
    var m = Math.max(0, +s) / 60;
    if (m < 5) return Words.t("left.few");
    if (m <= 60) {
      var r5 = Math.max(5, Math.round(m / 5) * 5);
      return Words.t("left.about", { time: r5 >= 60 ? Words.t("time.h", { h: 1 }) : Words.t("time.min", { n: r5 }) });
    }
    var r10 = Math.round(m / 10) * 10;
    return Words.t("left.about", { time: minWords(r10) });
  }
  function usualWords(t, role) {
    if (!t || t.usual_s === null || t.usual_s === undefined || !t.history) return "";
    return Words.tn("left.usually", t.usual_runs || 0, { time: durWords(t.usual_s), role: role });
  }
  // 4b.1 round 2 (section 14.2): "worked 1 h 12 min in 3 stretches" for a run woken again (2 or more
  // stretches), else "" (one stretch keeps section 7's words).
  function worked(t) {
    if (!t || !(t.stretches >= 2) || t.running_s === null || t.running_s === undefined) return "";
    return Words.t("left.worked", { time: durWords(t.running_s), n: t.stretches });
  }
  // The time facts of a box in each place (section 7). t: the feed's "time"; state and wait: the box's.
  function timeWords(t, state, wait, role, since, stoppedAt) {
    if (!t || t.running_s === null || t.running_s === undefined) return null;
    var run = durWords(t.running_s), going = Words.t("tw.running", { time: run });
    // section 14.4: a main session's time. A chat never finishes, so it has no usual time and no time
    // left, and never says "no history yet"
    if (t.main && (state === "working" || state === "waiting")) {
      // M7 Step 4b.2 (item H): a main session of 2 or more turns is timed by its stretches, as a woken
      // run (section 14.2): "worked 3 h 10 min in 14 stretches", never "running 29 h" across a night
      var mw = worked(t);
      if (mw) return { aria: mw, row: mw, facts: mw,
                       box: Words.t("tw.mainBox", { x: t.stretch_since ? Words.t("tw.thisOne", { x: mw, time: dayTime(t.stretch_since) }) : mw }) };
      return { aria: going, row: going, facts: going,
               box: Words.t("tw.mainBox", { x: since ? Words.t("tw.since", { x: going, time: dayTime(since) }) : going }) };
    }
    var woke = worked(t);
    if (woke) return wokenWords(t, woke, state, role);
    var head = since ? Words.t("tw.since", { x: going, time: timeOf(since) }) : going;
    // round 4 (item e): the time estimate switched off: a working run's time run only (a run waiting
    // on you keeps its words below, which never hold a time left)
    if (!SHOW_TIME_LEFT && state === "working") return timeRunOnly(going, head, t, role);
    var out = runTimeWords(t, state, role, going, head, going);
    if (out !== undefined) return out;
    if (state === "finished") {
      var ran = Words.t("run.ran", { time: run });
      return { aria: null, facts: null, row: ran,
               box: (since && stoppedAt ? Words.t("tw.fromTo", { x: ran, from: timeOf(since), to: timeOf(stoppedAt) }) : ran) + "." + usualTail(t, role) };
    }
    if (state === "stopped") return stoppedTime(Words.t("run.ran", { time: run }));
    return null;
  }
  function usualTail(t, role) { var uw = usualWords(t, role); return uw ? " " + uw : ""; }
  // A working or waiting run's time words, the same for a run of one stretch (x: "running 40 min") and a woken one
  // (x: "worked 1 h 12 min in 3 stretches"); head: x with since when, for the open box; noHist: the no-history box's
  // first part. undefined for any other state.
  function runTimeWords(t, state, role, x, head, noHist) {
    if (state !== "working" && state !== "waiting") return undefined;
    var left = t.left_s !== null && t.left_s !== undefined ? leftWords(t.left_s) : "";
    var out = { aria: x, facts: left && state !== "waiting" ? Words.t("tw.factsLeft", { x: x, left: left }) : x, row: null, box: null };
    if (state === "waiting") {
      out.row = Words.t("tw.held", { x: x });
      out.box = out.row + "." + usualTail(t, role);
    } else if (t.over_usual) {
      out.row = Words.t("tw.more", { x: x });
      out.box = Words.t("tw.moreBox", { x: head }) + usualTail(t, role);
    } else if (left) {
      out.row = Words.t("tw.leftRow", { x: x, left: left });
      out.box = Words.t("tw.leftBox", { x: head, left: cap(left) }) + usualTail(t, role);
    } else if (!t.history) {
      out.row = Words.t("tw.noHist", { x: x });
      out.box = Words.t("tw.noHistBox", { x: noHist, role: role });
    } else {
      out.row = x;
      out.box = head + "." + usualTail(t, role);
    }
    return out;
  }
  function stoppedTime(x) { return { aria: null, facts: null, row: Words.t("tw.stopped", { x: x }), box: Words.t("tw.thenStopped", { x: x }) }; }
  // M7 Step 4b.1 round 4 (item e): with SHOW_TIME_LEFT off, a working run's time words in each place: the
  // time it has run (ran: "running 40 min", or a woken run's "worked 1 h 12 min in 3 stretches") and,
  // in the open box, since when (head) and its role's usual time (a fact of finished runs, never a time
  // left). No time left, no "estimate", no "more work than usual", no "no history yet". The one place
  // a working run's time words are made with the estimate off ("running X" itself is made here and in
  // the main session's words, so a later switch for it has two places to turn).
  function timeRunOnly(ran, head, t, role) {
    var uw = usualWords(t, role);
    return { aria: ran, row: ran, facts: ran, box: head + "." + (uw ? " " + uw : "") };
  }
  // Section 14.2: the time words of a woken run (2 or more stretches) in each place. w: "worked 1 h 12
  // min in 3 stretches".
  function wokenWords(t, w, state, role) {
    // round 4 (item e): the time estimate switched off: a working run's worked time only (a run
    // waiting on you keeps its words below, which never hold a time left)
    var head = t.stretch_since ? Words.t("tw.thisOne", { x: w, time: dayTime(t.stretch_since) }) : w;
    if (!SHOW_TIME_LEFT && state === "working") return timeRunOnly(w, head, t, role);
    var out = runTimeWords(t, state, role, w, head, head);
    if (out !== undefined) return out;
    if (state === "finished") {
      return { aria: null, facts: null, row: w,
               box: (t.worked_from && t.worked_to ? Words.t("tw.fromTo", { x: w, from: dayTime(t.worked_from), to: dayTime(t.worked_to) }) : w) + "." + usualTail(t, role) };
    }
    if (state === "stopped") return stoppedTime(w);
    return null;
  }
  // Section 5: the review line of a finished box: [key word, rest] for the node (row 3) and for the
  // rows and the box. The newest review run decides; "passed" only from the reviewer's verdict.
  function reviewWords(bx) {
    if (!bx || bx.state !== "finished") return null;
    var rs = (bx.review || []).filter(function (r) { return r.state !== "stopped"; });
    if (!rs.length) return null;
    var r = rs.reduce(function (m, x) { return (x.since || "") > (m.since || "") ? x : m; }, rs[0]);
    var who = { name: r.reviewer };
    if (r.state === "in_review") {
      return { state: r.state, node: [Words.t("rev.inReview"), Words.t("rev.restName", who)],
               row: [Words.t("rev.inReview"), Words.t("rev.restSince", { name: r.reviewer, time: timeOf(r.since) })] };
    }
    if (r.state === "pass") {
      return { state: r.state, node: [Words.t("rev.passed"), Words.t("rev.restName", who)],
               row: [Words.t("rev.passed"), Words.t("rev.restAt", { name: r.reviewer, time: timeOf(r.reviewed_at || r.verdict_at) })] };
    }
    // M7 Step 10: with no next round known (a delivery with no round), the reviewer, never "round null"
    if (r.state === "sent_back") {
      var nx = typeof r.next_round === "number" ? Words.t("rev.restNext", { n: r.next_round }) : Words.t("rev.restName", who);
      return { state: r.state, node: [Words.t("rev.sentBack"), nx], row: [Words.t("rev.sentBack"), nx] };
    }
    if (r.state === "reviewed") {
      return { state: r.state, node: [Words.t("rev.reviewedBy"), Words.t("rev.restBy", who)],
               row: [Words.t("rev.reviewedBy"), Words.t("rev.restByAt", { name: r.reviewer, time: timeOf(r.reviewed_at) })] };
    }
    return null;
  }
  // A run's round as a key, lower case: its step, number and letter ("9c r8b"), so 8 and 8b, or round 3 of two
  // steps, never match. (M7 Step 10d: which round a sent back sends a run to now comes from the server, per row,
  // paired by time: the row's review_next.)
  function roundKey(h) { return h && h.round_id ? String(h.round_id).toLowerCase() : null; }

  // ------------------------------------------------------------ M7 Step 10: checks, trend, continued

  // A verdict's chips in the board's review grammar (docs/M7-STEP10-DESIGN.md section 1), from the tool's own
  // counts: [{k, text}]. k: "safe" (faint), "notes" (middle), "must" (strong outline), "back": a sent back saved
  // with no count (today-check item 2), the must-fix outline with the back icon. A count not kept is never made up.
  function verdictChips(verdict, must, notes) {
    var out = [];
    if (verdict !== "pass" && verdict !== "sent_back") return out;
    if (typeof notes === "number" && notes > 0) out.push({ k: "notes", text: Words.t("ck.notes") });
    if (verdict === "pass") return out.length ? out : [{ k: "safe", text: Words.t("ck.safe") }];
    out.push(typeof must === "number" && must > 0 ? { k: "must", text: Words.tn("ck.must", must) } : { k: "back", text: Words.t("ck.back") });
    return out;
  }
  // "round 8b" from a run's round and the letter of its round id; null with no round (never "round null")
  function roundPart(rid) { var m = /r\d+([a-z]?)$/i.exec(rid || ""); return m ? m[1].toLowerCase() : ""; }
  function roundWords(h) { return h && typeof h.round === "number" ? Words.t("run.round", { round: h.round + roundPart(h.round_id) }) : null; }
  function sameStepId(a, b) { return a != null && b != null && String(a).toLowerCase() === String(b).toLowerCase(); }
  // A reviewer role's runs with a verdict, newest first (its history), only step cur's when cur is given.
  function verdictRuns(tl, name, cur) {
    return ((((tl && tl.boxes) || {})[name] || {}).history || []).filter(function (h) {
      return h.kind === "run" && (h.verdict === "pass" || h.verdict === "sent_back") && (!cur || sameStepId(h.step, cur));
    });
  }
  // The round a review run of reviewer name checked, from the reviewed boxes' review facts (paired by time on the
  // server); null when no box shows it: never taken from the review's own round. A reviewer of two roles (critic
  // of builder and auditor) can pair with both deliveries: the one it checked is the delivery that started last
  // before it (the newest work handed over), never the box order. Equal starts: the role name decides, A to Z.
  function buildOf(tl, run, name) {
    var best = null, boxes = (tl && tl.boxes) || {};
    Object.keys(boxes).sort().forEach(function (k) {
      var bx = boxes[k] || {};
      (bx.review || []).forEach(function (r) {
        if (r.run !== run || r.reviewer !== name || typeof r.build !== "number") return;
        var x = (bx.history || []).filter(function (h) { return h.kind === "run" && h.agent === bx.run_shown; })[0];
        var at = (x && x.started) || "";
        if (!best || at > best.at) best = { at: at, build: r.build };
      });
    });
    return best ? best.build : null;
  }
  // The history chip's words for a verdict run: "Round 2: notes, 4 must fix (history)"; null with no round.
  function histWords(h) {
    if (!h || !roundWords(h)) return null;
    var w = verdictChips(h.verdict, h.verdict_must, h.verdict_notes).map(function (c) {
      return c.k === "notes" ? Words.t("ck.histNotes") : c.text.toLowerCase();
    });
    return Words.t("ck.hist", { round: cap(roundWords(h)), words: w.join(", ") });
  }
  // One reviewer's review line: its newest verdict (in step cur, when given). {chips, round, build, rid, step,
  // other: true when its step is not the current one, prev: the round before's words for the faint history chip,
  // going: true when a newer run of it is checking now}. Step 10b round 2b (skeptic SF-1): a run of the reviewer
  // that works or waits with no verdict yet, newer than its newest verdict, is the line (as the Chart says
  // "working" with no chip): "checking round 2", no chips; that older verdict is kept only as the history chip,
  // labelled by its round, when it is the same step and another round.
  function checkOf(tl, name, cur, inStep) {
    var runs = verdictRuns(tl, name, inStep ? cur : null), h = runs[0];
    if (!h) return null;
    var hist = ((((tl && tl.boxes) || {})[name] || {}).history || []), at = hist.indexOf(h);
    var g = hist.filter(function (x, i) {
      return i < at && x.kind === "run" && (x.status === "working" || x.status === "waiting") &&
        x.verdict !== "pass" && x.verdict !== "sent_back" && (!inStep || sameStepId(x.step, cur));
    })[0];
    var s = g || h;
    var out = { chips: g ? [] : verdictChips(h.verdict, h.verdict_must, h.verdict_notes), round: roundWords(s),
                build: buildOf(tl, s.agent, name), rid: s.round_id || null, step: s.step == null ? null : String(s.step),
                other: !!cur && s.step != null && !sameStepId(s.step, cur), prev: null, going: !!g };
    var before = g ? (sameStepId(h.step, g.step) && roundKey(h) !== roundKey(g) ? h : null)
                   : runs.filter(function (x) { return x !== h && sameStepId(x.step, h.step) && roundKey(x) !== roundKey(h); })[0];
    out.prev = histWords(before);
    return out;
  }
  // M7 Step 10d: the map box's row 2 for a finished run with a verdict: {k, text}. "1 must fix" (k "must"), "Sent back"
  // for a sent back saved with no count (k "back"), "Safe" for a pass (with notes or not: the notes are in the List);
  // null with no verdict.
  function boxVerdictOf(h) {
    if (h.verdict === "pass") return { k: "safe", text: Words.t("ck.safe") };
    if (h.verdict !== "sent_back") return null;
    return typeof h.verdict_must === "number" && h.verdict_must > 0 ? { k: "must", text: Words.tn("ck.must", h.verdict_must) }
      : { k: "back", text: Words.t("ck.back") };
  }
  function chipsEl(chips) {
    var mk = window.CrewFullMap && window.CrewFullMap.chip;
    return mk ? chips.map(mk) : [];
  }
  // Section 7, the step: time left for the loop still possible. st: the feed's step_time.
  function stepTimeWords(st, cur) {
    // round 4 (item e): the time estimate switched off: no step line and no card line at all
    if (!SHOW_TIME_LEFT) return null;
    if (!st || !st.loop) return null;
    var step = cur || "";
    if (st.round_left_s === null || st.round_left_s === undefined) {
      var who = (st.no_history || [])[0], over = (st.over_usual || [])[0];
      // 4b.1 round 2 (section 14.1): a going role past its usual time has history: "no time estimate
      // for now", never "has no finished run"; no "If it is sent back" sentence, no card line
      if (over && !who) return { line1: Words.t("stw.noEstNow", { step: step }), line2: Words.t("stw.overNoLeft", { role: over }), card: null };
      if (over) return { line1: Words.t("stw.noEstYet", { step: step }), line2: Words.t("stw.overNoHist", { role: over, who: who }), card: null };
      return { line1: Words.t("stw.noEstYet", { step: step }), line2: who ? Words.t("stw.noHist", { who: who }) : "", card: null };
    }
    var left = st.round_left_s < 300 ? Words.t("left.few") : leftWords(st.round_left_s);
    var line1 = Words.t("stw.line1", { step: step, left: left });
    var going = st.loop.filter(function (x) { return x.status === "going"; })[0];
    var tocome = st.loop.filter(function (x) { return x.status === "to_come"; }).map(function (x) { return x.role; });
    var parts = [];
    var gv = going ? { role: going.role, n: st.round } : null;
    if (going) parts.push(tocome.length ? Words.t("stw.roleRoundNow", gv) : Words.t("stw.roleRound", gv));
    if (tocome.length) {
      parts.push(going ? Words.t("stw.then", { x: tocome.reduce(function (a, b) { return Words.t("stw.andNext", { a: a, b: b }); }) })
        : tocome.map(function (r) { return Words.t("stw.roleRound", { role: r, n: st.round }); })
                .reduce(function (a, b) { return Words.t("stw.thenNext", { a: a, b: b }); }));
    }
    var line2 = parts.join(", ") + (parts.length ? ". " : "");
    // M7 Step 10: no "last of 3 rounds": by the ladder (2026-11-20) rounds past 3 run without anyone's yes
    if (st.rounds_after > 0 && st.all_left_s !== null && st.all_left_s !== undefined) {
      line2 += Words.tn("stw.sentBack", st.rounds_after, { time: durWords(st.all_left_s) });
    }
    return { line1: line1, line2: line2.trim(), card: Words.t("stw.card", { left: cap(left), step: step }) };
  }

  // M7 Step 4b: a role's box from the feed's 4b fields (state, wait, doing, steps, runs, warnings).
  function live4b(o, bx, tl, cur) {
    var s4 = st4(bx.state, bx.wait);
    if (s4[0]) o.st = s4[0];
    o.word = s4[1];
    o.wait = bx.wait || null;
    // round 3 (16c): waiting on its own background command: working, in its own words and glyph
    if (bx.state === "quiet") o.word = Words.t("live.idle");
    if (bx.state === "working" && bx.wait === "bg") {
      o.word = bgWord(bx.bg && bx.bg.tests, bx.work);
      o.wait = "own";
      o.glyph = "bgwait";
    }
    // M7 Step 4b.2.1 (PAUSED, section 7): the paused mark and words; a run waiting on its own command keeps
    // its own words (the mark alone says it pauses after this run)
    o.paused = bx.paused || null;
    if (o.paused && PAUSED_WORDS[o.paused] && o.wait !== "own") o.word = PAUSED_WORDS[o.paused];
    var eng = bx.engine || {};
    if (eng.model && (bx.state !== "idle" && bx.state !== "unused")) {
      o.ran = true; o.run = eng.model; o.runName = eng.model_name; o.runKind = eng.model_kind;
    }
    if (o.ran && bx.steps_total !== undefined) o.steps = Math.max(o.steps || 0, bx.steps_total || 0);
    var n = liveNow(bx, tl, o.id);
    if (n) { o.now = n.node; o.rowNow = n.row; o.nowBox = n.box; }
    var R = runsOf(bx, cur);
    o.runs = R.block;
    o.switchLine = R.switchLine;
    o.runsMini = R.mini;
    o.rounds = R.rounds;
    o.boxMarks = R.boxMarks;
    o.histTab = R.tab;
    o.flags = warnFlags(tl, o.id, cur);
    // M7 Step 8.7: a box waiting on wrapper work that counts (tests done of tests planned): the bar is its count
    o.bar4 = (bx.state === "working" && bx.wait === "bg" && workBar(bx.work)) ||
      { value: bx.bar, kind: bx.bar_kind, done: bx.phases_done, total: bx.phases_total, steps: bx.steps_total, usual: bx.usual_steps };
    // M7 Step 4b.1 (items F and H): the review line under a finished bar, and the time words
    o.review = reviewWords(bx);
    // M7 Step 10: a reviewer's own review line for the List (its newest verdict, any step), and how often the
    // run its box shows was continued (the box's row 4, its label and the List)
    o.check = (o.reviews || []).length ? checkOf(tl, o.id, cur, false) : null;
    // M7 Step 10d (design section 1, last sentence): a finished box whose shown run gave a verdict says it on the map
    var shownRun = (bx.history || []).filter(function (h) { return h.kind === "run" && h.agent === bx.run_shown; })[0];
    o.boxVerdict = bx.state === "finished" && shownRun ? boxVerdictOf(shownRun) : null;
    o.continued = bx.continued || 0;
    // M7 Step 10c: its tokens per stretch keep rising (design section 4), and a stop Claude Code caused (section 5)
    o.costRising = !!bx.cost_rising;
    o.halt = bx.state === "stopped" ? haltOf(bx.reason, bx.resets) : null;
    if (o.halt) o.word = o.halt.word;
    var last = (bx.history || [])[0] || {};
    // 4b.1 round 2 (item 2): the box is called by its name ("supervisor"), never its type word ("overseer")
    var tw = timeWords(bx.time ? dict2(bx.time, { usual_runs: bx.usual_runs }) : null, bx.state, bx.wait, o.name,
                       bx.run_since, last.stopped_at || last.last);
    o.time = tw ? { ranText: tw.aria, row: tw.row, box: tw.box } : null;
    // 4b.1 round 3 (item 5): a box a main session fills (by its kind, never its name): its bar reads
    // "N steps so far", never "no history yet"
    o.main = !!(bx.time && bx.time.main);
  }
  function dict2(a, b) { var o = {}; Object.keys(a || {}).forEach(function (k) { o[k] = a[k]; }); Object.keys(b || {}).forEach(function (k) { o[k] = b[k]; }); return o; }

  var FOLD_KEY = /^[a-z][a-z0-9-]{0,59}:[^\u0000-\u001f\u007f]{1,60}$/;

  // The folded sets, remembered per project the way the theme is (data/ui-prefs.json).
  function saveFolds(pid, keys) {
    keys = (keys || []).filter(function (k) { return FOLD_KEY.test(k); });
    state.prefsFolds = state.prefsFolds || {};
    if (keys.length) state.prefsFolds[pid] = keys; else delete state.prefsFolds[pid];
    if (!/^[A-Za-z0-9][A-Za-z0-9_-]*$/.test(pid)) return;
    var body = { folds: { project: pid, folded: keys } };
    // R10: the map says when the save did not work (a refusal after the retry, or no answer);
    // only the newest save's answer counts.
    var n = state.foldSaves = (state.foldSaves || 0) + 1;
    function said(ok) { if (n === state.foldSaves && window.CrewFullMap) window.CrewFullMap.foldSaved(pid, ok); }
    post("/api/prefs", body)
      .then(function (res) { return res.ok ? res : freshToken().then(function () { return post("/api/prefs", body); }); })
      .then(function (res) { said(!!(res && res.ok)); })
      .catch(function () { said(false); });            // kept for this page only, and said so
  }

  function mapHash() {
    var m = /^#map=([A-Za-z0-9][A-Za-z0-9_-]*)(?:&agent=([A-Za-z0-9][A-Za-z0-9_-]{0,80}))?$/.exec(window.location.hash);
    return m ? m[1] : null;
  }
  // M7 Step 4b, section 6: the agent Who is awake asked the map to select, or null.
  function mapAgent() {
    var m = /&agent=([A-Za-z0-9][A-Za-z0-9_-]{0,80})$/.exec(window.location.hash);
    return m ? m[1] : null;
  }

  function clearMapHash() {
    if (window.location.hash) window.history.replaceState(null, "", window.location.pathname + window.location.search);
  }

  // Closed by its button or Escape: the address goes back to the board (Back did it already
  // when the window was opened from the button).
  function mapClosed(how) {
    if (how === "hash" || how === "replace") return;
    if (state.mapPushed && mapHash()) { state.mapPushed = false; window.history.back(); }
    else clearMapHash();
    state.mapPushed = false;
  }

  function showMap(pid, from) {
    if (!window.CrewFullMap) return;
    var p = projectOf(pid);
    var model = p ? mapModel(p, state.board) : null;
    if (state.board && !model) {           // no such project, or no sound team file
      if (window.CrewFullMap.isOpen()) window.CrewFullMap.close("hash");
      clearMapHash();
      state.mapPushed = false;
      return;
    }
    if (!model) model = { pid: pid, title: pid, loading: true, agents: [], groups: [], live: { hand: [], rev: [] } };
    state.mapFixture = false;
    window.CrewFullMap.open(model, { opener: from || null, openerSel: attrSel("data-fullmap-open", pid),
                                     folded: (state.prefsFolds || {})[pid] || [], onFold: saveFolds, onClose: mapClosed });
    var ag = mapAgent();
    // M7 Step 4b round 2 (C7): on a cold load the board is not there yet, so the box is picked
    // once the map is drawn from the first board (updateMap).
    state.mapAgentPending = ag && model.loading ? { pid: pid, id: ag } : null;
    if (ag && !model.loading) window.CrewFullMap.select(ag);
  }

  // M7 Step 4b, section 6: a Who is awake row opens its project's map with its box selected.
  function openMapAgent(pid, agentId, from) {
    var h = "#map=" + pid + "&agent=" + agentId;
    if (window.location.hash !== h) {
      window.history.pushState({ fullmap: pid }, "", h);
      state.mapPushed = true;
    }
    if (window.CrewFullMap && window.CrewFullMap.isOpen() && window.CrewFullMap.pid() === pid) window.CrewFullMap.select(agentId);
    else showMap(pid, from);
  }

  // The Full map button: the address becomes #map=<id>, so Back closes the window.
  function openMap(pid, from) {
    if (window.location.hash !== "#map=" + pid) {
      window.history.pushState({ fullmap: pid }, "", "#map=" + pid);
      state.mapPushed = true;
    }
    showMap(pid, from);
  }

  function onMapAddress() {
    if (!window.CrewFullMap) return;
    var pid = mapHash();
    if (pid && (!window.CrewFullMap.isOpen() || window.CrewFullMap.pid() !== pid)) showMap(pid, null);
    else if (pid && mapAgent()) window.CrewFullMap.select(mapAgent());
    else if (!pid && window.CrewFullMap.isOpen() && !state.mapFixture) { state.mapPushed = false; window.CrewFullMap.close("hash"); }
  }

  // A live update reaches the open window (drawn again only when its model changed).
  function updateMap(b) {
    if (!window.CrewFullMap || !window.CrewFullMap.isOpen() || state.mapFixture) return;
    var pid = window.CrewFullMap.pid();
    var model = mapModel(projectOf(pid), b);
    if (model) window.CrewFullMap.update(model);
    else showMap(pid, null);
    var want = state.mapAgentPending;
    if (want && model && want.pid === pid && window.CrewFullMap.isOpen()) {
      state.mapAgentPending = null;
      if (mapAgent() === want.id) window.CrewFullMap.select(want.id);
    }
  }

  // The browser check draws the split map's notes with this (4b.1 round 2: "Drawing the map." while
  // the board has not come, the map that could not load); nothing on the board calls it.
  COS.splitDraw = function (pid, board) {
    var p = projectOf(pid);
    if (p && state.drawer && state.drawer.mode === "project" && state.drawer.pid === pid) drawSplit(p, board);
  };
  COS.fullmap = {
    open: function (pid) { openMap(pid, null); },
    // The browser check draws made-up teams (tests/fullmap_fixtures.py) with this; nothing on
    // the board calls it.
    show: function (model) {
      if (!window.CrewFullMap) return;
      state.mapFixture = true;
      window.CrewFullMap.open(model, { folded: (state.prefsFolds || {})[model.pid] || [], onFold: saveFolds,
                                       onClose: function () { state.mapFixture = false; } });
    }
  };

  // ------------------------------------------------------------ drawer

  // Tabs only for the More pages; a project is one page in five blocks (no tabs, M7 Step 3e).
  var PAGE_TABS = [["history", Words.t("more.history")], ["milestones", Words.t("more.milestones")], ["roster", Words.t("more.roster")]];

  // block: the data-block to bring into view ("why" from a lane chip, "team" from the Roster
  // page); none opens at the top.
  function openProject(pid, from, block) {
    if (!projectOf(pid)) return;
    openDrawer({ mode: "project", pid: pid, scroll: block || null }, from);
  }

  function openerSelector(from) {
    if (!from || !from.getAttribute) return null;
    var keys = ["data-need-key", "data-roster", "data-project"];
    for (var i = 0; i < keys.length; i++) {
      var v = from.getAttribute(keys[i]);
      if (v !== null) return attrSel(keys[i], v);
    }
    if (from.id) return "#" + from.id;
    return null;
  }

  // Closing plays a short reverse motion; meanwhile the drawer is already closed for every
  // purpose (no pointer, page not inert, focus back). data-closing marks that moment.
  var closing = null;
  function finishClose() {
    if (closing) { clearTimeout(closing); closing = null; }
    ["drawer", "drawer-backdrop"].forEach(function (id) {
      var n = document.getElementById(id);
      n.hidden = true;
      n.removeAttribute("data-closing");
    });
  }

  function openDrawer(opts, from) {
    if (closing) finishClose();
    var wasOpen = !document.getElementById("drawer").hidden;
    var tb = state.teamBox;
    if (tb && (opts.mode !== "project" || opts.pid !== tb.pid)) state.teamBox = null;
    // M7 Step 12 part D (round 12, skeptic r11 note 1): another project opening drops the List's step pick (now again)
    if (state.stepPick && (opts.mode !== "project" || opts.pid !== state.stepPick.pid)) state.stepPick = null;
    // Every fold starts closed when a project opens; a live update keeps them as they are.
    state.folds = {};
    state.reportSaid = null;
    state.drawer = opts;
    if (!wasOpen) {
      state.lastFocus = from || document.activeElement;
      state.openerSel = openerSelector(state.lastFocus);
    }
    buildTabs();
    renderDrawer();
    var paper = document.querySelector(".paper");
    paper.setAttribute("inert", "");
    paper.setAttribute("aria-hidden", "true");
    document.getElementById("drawer").hidden = false;
    document.getElementById("drawer-backdrop").hidden = false;
    document.getElementById("drawer-body").scrollTop = 0;
    if (opts.scroll) {
      var g = document.querySelector("#drawer-project " + attrSel("data-block", opts.scroll));
      if (g && g.scrollIntoView) g.scrollIntoView({ block: "nearest" });
    }
    if (!wasOpen) document.getElementById("drawer-close").focus();
  }

  function buildTabs() {
    var d = state.drawer;
    var host = document.getElementById("drawer-tabs");
    var tabs = d.mode === "page" ? PAGE_TABS : [];
    host.hidden = !tabs.length;
    host.replaceChildren.apply(host, tabs.map(function (t) {
      var on = t[0] === d.tab;
      return el("button", { type: "button", role: "tab", cls: "tab", id: "tabbtn-" + t[0], "data-tab": t[0],
        "aria-selected": on ? "true" : "false", tabindex: on ? "0" : "-1", "aria-controls": "tab-" + t[0],
        text: t[1], onclick: function () { selectTab(t[0], false); } });
    }));
  }

  function selectTab(name, focus) {
    state.drawer.tab = name;
    document.querySelectorAll("#drawer-tabs [role=tab]").forEach(function (t) {
      var on = t.getAttribute("data-tab") === name;
      t.setAttribute("aria-selected", on ? "true" : "false");
      t.setAttribute("tabindex", on ? "0" : "-1");
      if (on && focus) t.focus();
    });
    renderDrawer();
    document.getElementById("drawer-body").scrollTop = 0;
  }

  // The drawer is drawn again on every live update (live true). The focused item, the open
  // agent box and the scroll position stay as they were.
  function renderDrawer(live) {
    var drawer = document.getElementById("drawer");
    var body = document.getElementById("drawer-body");
    var top = body.scrollTop;
    // M7 Step 12: the split view beside it (the List's tabs, rows and files toggles) is drawn again too, so the
    // focus is kept there as well
    var split = document.getElementById("split-map");
    keepFocus(drawer, split ? function () { keepFocus(split, drawDrawer, splitFallback); } : drawDrawer, drawerFallback);
    if (live && state.drawer) body.scrollTop = top;
    placeGauges();
    var d = state.drawer;
    if (d && d.mode === "project") watchMap();
    else if (mapObserver) mapObserver.disconnect();
  }

  function drawDrawer() {
    var d = state.drawer;
    var b = state.board;
    if (!d || !b) return;
    document.getElementById("drawer").setAttribute("data-mode", d.mode);
    if (d.mode !== "project") hideSplit();
    var pageBox = document.getElementById("drawer-page");
    var projBox = document.getElementById("drawer-project");
    var listBox = document.getElementById("drawer-list");
    pageBox.hidden = d.mode !== "page";
    projBox.hidden = d.mode !== "project";
    listBox.hidden = d.mode !== "list";
    var kicker = document.getElementById("drawer-kicker");
    var title = document.getElementById("drawer-title");
    // M7 Step 8 round 2 (section 8.5, N5): the "N for you" badge after a project's title; drawn again each time
    var titles = title.parentNode, oldJump = titles.querySelector("[data-for-you-jump]");
    if (oldJump) oldJump.remove();
    titles.removeAttribute("data-has-badge");
    // M7 Step 12 (look 6): the project's state word right after its title (an icon and a word, drawn again each time)
    var oldState = titles.querySelector("[data-panel-state]");
    if (oldState) oldState.remove();
    if (d.mode === "page") {
      kicker.textContent = "Crew Board";
      title.textContent = (PAGE_TABS.filter(function (t) { return t[0] === d.tab; })[0] || ["", Words.t("more.word")])[1];
      PAGE_TABS.forEach(function (t) { document.getElementById("tab-" + t[0]).hidden = t[0] !== d.tab; });
    } else if (d.mode === "project") {
      var p = projectOf(d.pid);
      if (!p) { closeDrawer(); return; }
      kicker.textContent = p.tag || Words.t("card.project");
      title.textContent = p.name;
      var pst = projectState(p, b);
      title.insertAdjacentElement("afterend", el("span", { cls: "p-state", "data-panel-state": pst.st }, [stIcon(pst.st, true), pst.word]));
      state.drawerWide = splitWide();
      projBox.replaceChildren.apply(projBox, projectPage(p, b));
      // M7 Step 12 (look 6): the state word says "waits for you" by itself; the report's "N for you" badge only
      // shows beside another state word, never doubling it (the Report row keeps its own badge)
      var nYou = pst.st === "needs" ? 0 : forYouCount(p, b);
      if (nYou > 0 && projBox.querySelector('[data-block="report"] details.dfold')) {
        titles.setAttribute("data-has-badge", "");
        title.insertAdjacentElement("afterend", forYouJump(nYou, projBox));
      }
      drawSplit(p, b);
    } else {
      // M7 Step 12: the list mode holds the data file problems only (a lane's whole list left with the lanes)
      kicker.textContent = Words.t("drawer.needsFix");
      title.textContent = Words.t("drawer.dataFiles");
      listBox.replaceChildren.apply(listBox, problemItems(b));
    }
  }

  function closeDrawer() {
    var drawer = document.getElementById("drawer");
    if (drawer.hidden || drawer.hasAttribute("data-closing")) return;
    state.drawer = null;
    hideSplit();
    state.splitSel = null;
    // round 12 (skeptic r11 note 1): closing the drawer drops the List's step pick; it opens on now again
    state.stepPick = null;
    if (/^#project=/.test(window.location.hash)) clearMapHash();
    state.teamBox = null;
    if (mapObserver) mapObserver.disconnect();
    var paper = document.querySelector(".paper");
    paper.removeAttribute("inert");
    paper.removeAttribute("aria-hidden");
    drawer.setAttribute("data-closing", "");
    document.getElementById("drawer-backdrop").setAttribute("data-closing", "");
    closing = setTimeout(finishClose, 190);
    // Back to the opener. A live update may have redrawn it, so look it up again.
    var opener = state.lastFocus;
    if (!opener || !document.body.contains(opener)) {
      opener = state.openerSel ? document.querySelector(state.openerSel) : null;
    }
    if (opener && opener.focus) opener.focus();
  }

  // ------------------------------------------------------------ M7 Step 4b.1 (item G): split view

  var SPLIT_MIN = 1180;                     // the map beside the sidebar from this width (the owner's pick)
  function splitWide() { return window.matchMedia("(min-width: " + SPLIT_MIN + "px)").matches; }
  function splitEl() {
    var s = document.getElementById("split-map");
    if (s) return s;
    s = el("section", { cls: "split-map", id: "split-map", "aria-label": Words.t("split.liveMap"), hidden: true }, [
      el("div", { cls: "split-head" }, [
        // M7 Step 12 (look 6): the corner says only "Live map"; the help sentence under it left (the panel's
        // empty state says it)
        el("div", { cls: "split-titles" }, [el("p", { cls: "split-kicker", text: Words.t("split.liveMap") })]),
        // M7 Step 8 (section 4): the map comes first, with Chart or List to pick. M7 Step 12: exactly these two;
        // Design is hidden (page/design.js stays, no button opens it)
        el("div", { cls: "fm fm-embed split-view" }, [el("div", { cls: "seg view", role: "group", "aria-label": Words.t("split.showAs"), "data-split-view": "" },
          ["chart", "list"].map(function (v) {
            return el("button", { type: "button", "data-split-view-btn": v, "aria-pressed": v === "chart" ? "true" : "false",
                                  text: v === "chart" ? Words.t("split.chart") : Words.t("split.list"), onclick: function () { setSplitView(v); } });
          }))]),
        // M7 Step 8 (section 5): the folded Map key on the switch's row, right of it; opened, its key lies over
        // the top of the map (a popover), so the map keeps its whole height
        el("div", { cls: "fm fm-embed split-key", id: "split-key" }),
        // M7 Step 8.2 (section 1): Replay, after the Map key; only when this server answers /api/replay
        el("button", { type: "button", cls: "fullmap-open rp-open", id: "split-replay-btn", "data-replay-open": "", hidden: true,
                       "aria-pressed": "false", "aria-controls": "split-replay", onclick: function () { toggleReplay(); } },
           [icon("i-rewind"), Words.t("rp.replay")]),
        el("button", { type: "button", cls: "fullmap-open", "data-fullmap-open": "", "data-split-full": "", "aria-haspopup": "dialog",
                       onclick: function (ev) { openSplitFull(ev.currentTarget); } }, [icon("i-expand", "ic"), Words.t("split.fullMap")])]),
      el("div", { cls: "split-chart fm fm-embed", id: "split-chart" }),
      el("div", { cls: "split-list fm fm-embed", id: "split-list", hidden: true }),
      // M7 Step 8.2: the replay's badge (top left of the map) and its bar (docked at the map's bottom)
      el("p", { cls: "rp-badge", id: "split-replay-badge", hidden: true, "aria-hidden": "true" }),
      el("div", { cls: "rp-bar", id: "split-replay", role: "group", "aria-label": Words.t("rp.replay"), hidden: true })]);
    document.body.appendChild(s);
    return s;
  }
  function stripEl() {
    var s = document.getElementById("map-strip");
    if (s) return s;
    s = el("button", { type: "button", cls: "map-strip", id: "map-strip", "data-map-strip": "", hidden: true, "aria-haspopup": "dialog",
                       onclick: function (ev) { openSplitFull(ev.currentTarget); } }, [
      el("span", { cls: "strip-thumb fm fm-embed", id: "strip-thumb", "aria-hidden": "true", inert: "" }),
      el("span", { cls: "strip-words" }, [el("span", { cls: "strip-title", text: Words.t("split.liveMap") }),
                                          el("span", { cls: "strip-sub", text: Words.t("split.tap") })]),
      icon("i-chevron")]);
    var body = document.getElementById("drawer-body");
    body.parentNode.insertBefore(s, body);
    return s;
  }
  function hideSplit() {
    endReplay();
    leaveDesign();
    var s = document.getElementById("split-map"), t = document.getElementById("map-strip");
    if (s) s.hidden = true;
    if (t) t.hidden = true;
    document.documentElement.removeAttribute("data-split");
  }
  // The map panel (or the strip) of the open project: the full map's engine, fitted and still.
  function drawSplit(p, b) {
    var wide = splitWide(), model = null, failed = false;
    try { model = mapModel(p, b); } catch (e) { failed = true; }
    var team = p.team;
    var s = splitEl(), strip = stripEl();
    var sel = state.splitSel && state.splitSel.pid === p.id ? state.splitSel.id : "";
    s.hidden = !wide;
    strip.hidden = wide;
    document.documentElement.toggleAttribute("data-split", wide);
    var host = wide ? document.getElementById("split-chart") : document.getElementById("strip-thumb");
    // 4b.1 round 2 (section 14.6): a team file that exists but fails the check says so, with the Team
    // block's count; "No team for this project yet" only when there is no team file
    var errs = team && !team.ok ? (team.errors || []).length : 0;
    var broken = team && !team.ok
      ? (errs ? [Words.tn("split.brokenWide", errs), Words.tn("split.brokenNarrow", errs)]
              : [Words.t("split.failedCheckWide"), Words.t("split.failedCheckNarrow")])
      : null;
    var note = !b ? Words.t("split.drawing") : failed ? Words.t("split.couldNotLoad")
      : broken ? broken[wide ? 0 : 1]
      // M7 Step 5b (design note section 2): a project still planning, with no team file yet
      : !team && newPlanning(p) ? Words.t("team.mapOnceNamed")
      : !team || !model ? Words.t("split.noTeam", { name: p.name }) : null;
    // A note (loading, no team, a broken team file, a map that could not load) shows the same way at
    // every width: in the panel from 1180 px, in the strip's words below; the map cannot open then
    function says(note) {
      // the supervisor's add (round 2): a strip disabled with a note says the note, never "Open the live map"
      strip.setAttribute("aria-label", note ? Words.t("split.stripNote", { note: note }) : Words.t("split.stripOpen", { name: p.name }));
      s.querySelector("[data-split-full]").hidden = !!note;
      // the full map's close gives focus back to the opener in view (found by the project id): the split
      // head's button from 1180 px, else the strip; none while the map cannot open
      s.querySelector("[data-split-full]").setAttribute("data-fullmap-open", wide && !note ? p.id : "");
      strip.setAttribute("data-fullmap-open", !wide && !note ? p.id : "");
      strip.disabled = !!note;
      strip.querySelector(".strip-sub").textContent = note && !wide ? note : Words.t("split.tap");
      if (note) {
        if (wide) host.replaceChildren(el("p", { cls: "split-state", text: note }));
        else host.replaceChildren();
        host.__still = null;
      }
    }
    says(note);
    var keyHost = document.getElementById("split-key"), listHost = document.getElementById("split-list");
    var view = state.splitView === "list" ? "list" : "chart";
    s.querySelectorAll("[data-split-view-btn]").forEach(function (bt) {
      bt.setAttribute("aria-pressed", bt.getAttribute("data-split-view-btn") === view ? "true" : "false");
    });
    // M7 Step 12: the switch (Chart and List) shows whenever there is a map; with a note (no team file, a
    // broken one, loading) it hides, as the map cannot draw then
    s.querySelector("[data-split-view]").hidden = !!note;
    // M7 Step 8.2: the Replay button and bar; while a replay shows a moment, the map and the List draw that
    // moment (shown); the Map key keeps the live team's words
    var shown = replayChrome(p, b, note ? null : model, wide);
    if (note) { keyHost.replaceChildren(); listHost.hidden = true; listHost.replaceChildren(); document.getElementById("split-chart").hidden = false; return; }
    if (wide) {
      // the key: drawn again only when its words change, so an open key and its focus stay
      var freshKey = window.CrewFullMap.mapKey(model, !!state.splitKey, function (o) { state.splitKey = o; });
      var oldKey = keyHost.querySelector("[data-map-key]");
      if (!oldKey || oldKey.textContent !== freshKey.textContent) keyHost.replaceChildren(freshKey);
      document.getElementById("split-chart").hidden = view === "list";
      listHost.hidden = view !== "list";
      if (view === "list") {
        // M7 Step 12 (look 6 picture 4): the List opens with Agents or Steps (the plan's step ladder) at its top
        // M7 Step 12 part D: the ladder is the step picker; under it the picked done step's agents and runs, else now's
        var tabs = listTabs(p, shown), steps = state.listTab === "steps" && !!tabs, picked = steps ? pickedStep(p) : null;
        var nowRows = picked ? null : window.CrewFullMap.rows(shown, { sel: sel, onPick: function (id) { pickSplit(p.id, id, "row"); } });
        // round 12 (skeptic r11 must fix 1): the ladder is a box of its own height with its own scroll, so the step view
        // (or now's rows) sits right under it on any plan; a live update keeps the ladder's scroll, a first draw shows
        // the picked step (else now)
        var oldLadder = listHost.querySelector(attrSel("data-steps-ladder", p.id)), ladderTop = oldLadder ? oldLadder.scrollTop : null;
        var ladder = steps ? stepsLadder(p, picked) : null;
        listHost.replaceChildren.apply(listHost, [replayListHead(), tabs, ladder,
          picked ? stepView(p, picked) : nowRows].filter(Boolean));
        if (ladder && ladderTop !== null) ladder.scrollTop = ladderTop;
        else if (ladder) ladderShow(ladder, ladder.querySelector("[data-step-on]"));
      } else {
        listHost.replaceChildren();
      }
    }
    try {
      var key = (wide ? "w:" : "t:") + p.id;
      if (!host.__still || host.__key !== key) {
        host.__key = key;
        host.__still = window.CrewFullMap.still(host, shown, { thumb: !wide, sel: sel,
          onPick: function (id) { pickSplit(p.id, id, "map"); } });
      } else {
        host.__still.update(shown);
        host.__still.select(sel);
      }
    } catch (e) {
      // 4b.1 round 2: below 1180 px too, the strip says it (the words were put in its hidden thumbnail)
      says(Words.t("split.couldNotLoad"));
    }
  }
  // M7 Step 12 (look 6 picture 4): the List's own switch at its top, Agents (N) or Steps (N), kept while the board
  // is open; a replay shows its moment's agents only, so the switch is not drawn then.
  function listTabs(p, model) {
    var phases = (p.team && p.team.phases) || [];
    if (model.replay || !phases.length) return null;
    var on = state.listTab === "steps" ? "steps" : "agents";
    var nAgents = (model.agents || []).filter(function (a) { return a.st !== "unused"; }).length;
    return el("div", { cls: "list-tabs", role: "group", "aria-label": Words.t("list.stepsLabel"), "data-list-tabs": "" },
      [["agents", "i-team", Words.t("list.agents"), nAgents], ["steps", "i-report", Words.t("list.steps"), phases.length]].map(function (t) {
        return el("button", { type: "button", "data-list-tab": t[0], "aria-pressed": on === t[0] ? "true" : "false",
                              onclick: function () {
                                if (state.listTab === t[0] || (!state.listTab && t[0] === "agents")) return;
                                state.listTab = t[0];
                                renderDrawer(true);
                                var bt = document.querySelector("[data-list-tab=\"" + t[0] + "\"]");
                                if (bt) bt.focus();
                              } }, [icon(t[1]), t[2], el("span", { cls: "list-tab-n", text: String(t[3]) })]);
      }));
  }
  // The plan's steps, as the team file lists them (data, shown as saved): done before the current one, the
  // current one now, the rest next. M7 Step 12 part D: the ladder is the step picker. A done step and the current
  // one are buttons (Enter and Space pick; the page's focus ring): a done step shows its own agents and runs under
  // the ladder, the current one is now (the default, marked "now"). Steps still to come are not buttons.
  function stepsLadder(p, picked) {
    var team = p.team, phases = team.phases || [], cur = phases.indexOf(team.current_step);
    return el("ol", { cls: "steps-ladder", "data-steps-ladder": p.id }, phases.map(function (s, i) {
      var k = cur < 0 ? "next" : i < cur ? "done" : i === cur ? "now" : "next";
      var mark = k === "done" ? stIcon("done", true) : k === "now" ? stIcon("work", true) : stIcon("idle", true);
      var word = k === "done" ? Words.t("list.stepDone") : k === "now" ? Words.t("list.stepNow") : Words.t("list.stepNext");
      var kids = [mark, el("span", { cls: "ls-name", text: s }), el("span", { cls: "ls-word", text: word })];
      var on = k === "done" ? picked === s : k === "now" && !picked;
      return el("li", { cls: k === "next" ? null : "has-pick", "data-list-step": k, "aria-current": k === "now" ? "step" : null,
                        "data-step-on": on ? "" : null },
        k === "next" ? kids : [el("button", { type: "button", cls: "ls-pick", "data-step-pick": s, "aria-pressed": on ? "true" : "false",
                                              "aria-label": k === "now" ? Words.t("pickstep.now", { step: s }) : Words.t("pickstep.pick", { step: s }),
                                              onclick: function () { pickStep(p, k === "now" ? null : s); } }, kids)]);
    }));
  }
  // The picked step (its phase name, as the team file holds it), kept in the page state so it survives board updates
  // like the other picks; null for now. A pick whose step is no longer a done step of this project's plan (renamed,
  // removed, or the plan moved back) falls back to now, and the pick is dropped.
  function pickedStep(p) {
    var k = state.stepPick, team = p && p.team;
    if (!k || k.pid !== p.id || !team || !team.ok) return null;
    var phases = team.phases || [], i = phases.indexOf(k.step), cur = phases.indexOf(team.current_step);
    if (i < 0 || cur < 0 || i >= cur) { state.stepPick = null; return null; }
    return k.step;
  }
  // Pick a done step (null: back to now); the List draws again and the focus stays on the step that was picked, or
  // on the current step after "Back to now". The live map is never touched: it always shows now. Round 12 (skeptic r11
  // must fix 1): the focused step is kept in sight inside the ladder's own box, and the step view (or now's rows) under
  // it is scrolled into the List's sight, smoothly unless reduced motion is asked.
  function pickStep(p, step) {
    state.stepPick = step ? { pid: p.id, step: step } : null;
    renderDrawer(true);
    var list = document.getElementById("split-list"), ladder = list.querySelector(attrSel("data-steps-ladder", p.id));
    var cur = p.team && p.team.current_step;
    var bt = list.querySelector(attrSel("data-step-pick", step || cur || ""));
    if (ladder && bt) ladderShow(ladder, bt.closest("li"));
    if (bt) bt.focus({ preventScroll: true });
    var shown = list.querySelector("[data-step-view]") || (ladder && ladder.nextElementSibling);
    if (shown) listShow(list, shown, !reducedMotion());
  }
  // The ladder's own scroll shows the row (nearest edge), never moving the List or the page.
  function ladderShow(ladder, li) {
    if (!li) return;
    var top = li.getBoundingClientRect().top - ladder.getBoundingClientRect().top - ladder.clientTop + ladder.scrollTop;
    var bottom = top + li.offsetHeight;
    if (top < ladder.scrollTop) ladder.scrollTop = top;
    else if (bottom > ladder.scrollTop + ladder.clientHeight) ladder.scrollTop = bottom - ladder.clientHeight;
  }
  // The List's scroll brings the node's top into sight (as much of it as fits), only when it is out of sight.
  function listShow(list, node, smooth) {
    var lr = list.getBoundingClientRect(), nr = node.getBoundingClientRect(), d = 0;
    if (nr.top < lr.top) d = nr.top - lr.top;
    else if (nr.bottom > lr.bottom) d = Math.min(nr.top - lr.top, nr.bottom - lr.bottom);
    if (!d) return;
    if (list.scrollTo) list.scrollTo({ top: list.scrollTop + d, behavior: smooth ? "smooth" : "auto" });
    else list.scrollTop += d;
  }
  // Where focus goes when a step-picker control is gone after a board update (the picked step renamed or removed, so
  // the view fell back to now): the current step's button, never the page body (round 12, critic r11 note 2).
  function splitFallback(act) {
    if (!act.hasAttribute || !(act.hasAttribute("data-step-pick") || act.hasAttribute("data-step-back"))) return null;
    return document.querySelector("#split-list [data-steps-ladder] li[aria-current=\"step\"] [data-step-pick]");
  }
  // The picked step's agents and runs: ALL its runs (round 12, critic r11 must fix 1). First per role of today's team
  // that ran in it (the feed's earlier_steps of its box), then the runs that light no box (the feed's step_others: an
  // archived role's, marked "archived"; runs off the plan and runs whose role is not clear, marked as the map words
  // them). Each: its name, the state of its newest run there, its role and engine, how many runs, then what it did
  // (page/fullmap.js didPart, the same line and files by kind as the List's rows). Its name and "Back to now" on top;
  // "No runs recorded for this step." when nothing ran in it; nothing under the head until the team feed has come.
  function stepView(p, step) {
    var team = p.team, i = (team.phases || []).indexOf(step), sid = (team.phase_ids || [])[i] || null;
    var tl = p.team_live, boxes = (tl || {}).boxes || {}, rows = [];
    function same(s) { return s && sid && sameStepId(s.step, sid) && s.runs; }
    (team.agents || []).forEach(function (a) {
      var es = (((boxes[a.name] || {}).earlier_steps) || []).filter(same)[0];
      if (es) rows.push(stepRow(p, { name: a.name, role: Words.roleOf(a.role), model: a.plan_model_name, kind: null }, es, step));
    });
    (((tl || {}).step_others) || []).filter(same).forEach(function (g) {
      rows.push(stepRow(p, { name: g.name, role: Words.roleOf(g.kind === "archived" ? g.role : (g.role || "sub-agent")),
                             model: null, kind: g.kind }, g, step));
    });
    return el("section", { cls: "step-view", "data-step-view": step, "aria-label": step }, [
      el("div", { cls: "sp-head" }, [
        el("div", { cls: "sp-words" }, [el("p", { cls: "sp-kicker", text: Words.t("pickstep.showing") }),
                                        el("p", { cls: "sp-name", "data-step-name": "", text: step })]),
        el("button", { type: "button", cls: "sp-back", "data-step-back": "", onclick: function () { pickStep(p, null); } },
           [icon("i-rewind"), Words.t("pickstep.back")])]),
      !tl ? null : rows.length ? el("ol", { cls: "team-rows sp-rows" }, rows)
        : el("p", { cls: "sp-none", "data-step-none": "", text: Words.t("pickstep.none") })]);
  }
  // who: {name, role (its words), model (the plan's engine words, else null), kind: null for a role of today's team,
  // else "archived", "off_plan" or "unclear"}; es: its runs of the step (an earlier_steps entry or a step_others group).
  // The mark of a run that lights no box today: "archived", else the map's own words ("not in the plan", "role not clear")
  function stepMark(kind) {
    return kind === "archived" ? Words.t("pickstep.archived") : kind === "off_plan" ? Words.t("fm.notInPlan")
      : kind === "unclear" ? Words.t("fm.roleNotClear") : null;
  }
  function stepRow(p, who, es, step) {
    var runs = (es.rows || []).filter(function (h) { return h && h.kind === "run"; }), h = runs[0] || {}, edits = {};
    runs.forEach(function (r) { (r.edits || []).forEach(function (f) { edits[f] = true; }); });
    var st = ST4[es.last_status] === "done" || ST4[es.last_status] === "quiet" ? ST4[es.last_status] : "stopped";
    var did = { id: who.name, st: st, does: "", didBefore: null, pulse: null,
                didRun: { status: h.status || es.last_status, verdict: h.verdict || null,
                          must: typeof h.verdict_must === "number" ? h.verdict_must : null,
                          round: typeof h.round === "number" ? h.round : null, done: 0, total: 0, edits: Object.keys(edits).sort() } };
    var mark = stepMark(who.kind), kind = mark ? who.kind : null;
    return el("li", { "data-step-row": who.name, "data-step-kind": kind }, [
      el("div", { cls: "item", "data-step-item": who.name }, [
        el("span", { cls: "item-head" }, [el("span", { cls: "item-name", text: Words.role(who.name) }),
          el("span", { cls: "n-st", "data-state": st }, [stIcon(st, false), st === "done" ? Words.t("state.ended") : st === "quiet" ? Words.t("state.quiet") : Words.t("state.stopped")])]),
        el("span", { cls: "item-meta" }, [el("span", { cls: "n-role", text: who.role }), ", ",
                                          el("span", { cls: "n-model", text: es.engine || who.model || Words.t("model.notRecorded") }),
                                          kind ? " · " : null,
                                          kind ? el("span", { cls: "sp-kind", "data-step-mark": kind, text: mark }) : null]),
        el("p", { cls: "sp-runs", text: Words.tn("pickstep.runs", es.runs) })]),
      window.CrewFullMap.didPart(did, "step:" + step, p.id)]);
  }
  // M7 Step 8 (section 4): Chart or List in the split view's map; kept while the board is open.
  function setSplitView(v) {
    if (state.splitView === v || (!state.splitView && v === "chart")) return;
    state.splitView = v;
    renderDrawer(true);
    var bt = document.querySelector("[data-split-view-btn=\"" + v + "\"]");
    if (bt) bt.focus();
  }

  // ------------------------------------------------------------ M7 Step 8.3: the design view

  // docs/M7-STEP8.3-DESIGN.md: the team drawn before anything runs (page/design.js). It covers the window
  // from the split view's width (1180 px) up; the map and the drawer under it are inert while it is open.
  // Push or poll: neither. Save team is one POST on a click, and the saved team comes back on the board's
  // own server-sent events, like any other change of the team file.
  function designInert(on) {
    ["split-map", "drawer"].forEach(function (id) {
      var n = document.getElementById(id);
      if (n) n.toggleAttribute("inert", on);
    });
  }
  // M7 Step 12 (2026-11-29): Design is HIDDEN, never removed: no button and no address opens it now, and
  // page/design.js and the server's design data stay as they are. openDesign stays the one way to open it when a
  // door comes back.
  // M7 Step 8.3.1: a project on the board with no team file at all (not one still planning, not a broken
  // file): its design view opens empty, and its first Save team makes the team file.
  function noTeamFile(p, b) { return !!(b && p && !p.team && !newPlanning(p)); }
  function openDesign() {
    var d = state.drawer, p = d && d.mode === "project" ? projectOf(d.pid) : null, b = state.board;
    if (!p || !b || !b.design || !window.CrewDesign || !splitWide()) return;
    var bare = noTeamFile(p, b);
    if (!bare && (!p.team || !p.team.ok)) return;
    endReplay();
    window.CrewDesign.open({ pid: p.id, title: p.name, team: bare ? { agents: [] } : p.team, models: b.design.models || [], owner: who(TOP_NAME),
                             top: TOP_NAME, post: post, onLeave: leaveDesign,
                             // round 2: how many of this team's agents run right now (working, or waiting on a
                             // person), from the board's own live counts; the view's tag says so
                             running: function () {
                               var q = projectOf(p.id), tl = q ? teamLive(q, state.board) : null, c = tl && tl.counts;
                               return c ? (c.working || 0) + (c.waiting || 0) : 0;
                             } });
    designInert(true);
  }
  // Chart on the design view's own switch: back to the split view's chart. With no view (the drawer closed,
  // or the window grown too narrow) it only closes. The drawing itself is kept either way.
  function leaveDesign(view) {
    if (!window.CrewDesign || !window.CrewDesign.isOpen()) return;
    window.CrewDesign.close();
    designInert(false);
    if (view !== "chart") return;
    state.splitView = view;
    renderDrawer(true);
    var bt = document.querySelector("[data-split-view-btn=\"" + view + "\"]");
    if (bt) bt.focus();
  }

  // ------------------------------------------------------------ M7 Step 8.2: replay a step

  // docs/M7-STEP8.2-DESIGN.md: a tape deck under the split view's map. Push or poll: the history is read once,
  // on demand, when Replay opens (GET /api/replay, read only); the live map keeps the board's server-sent
  // events; the only timer is the playback clock (one moment per RP_HOLD ms) while playing, stopped when
  // paused, when the page is hidden and when the replay closes. A server without the route never says
  // "replay" on the board, and then no Replay button is drawn.
  var RP_HOLD = 1200, RP_GAP_S = 30 * 60, RP_MIN = 24, RP_PAD = 14, RP_SEP = 6, RP_CUE = 48;
  var RP_WORDS = { start: Words.t("rp.wStart"), handoff: Words.t("rp.wHandoff"), done: Words.t("rp.wDone"), failed: Words.t("rp.wFailed"),
                   needs: Words.t("rp.wNeeds"), passed: Words.t("rp.wPassed") };
  // What a moment says after its role's name ("skeptic started, handed over by critic"); v: {role, from}
  var RP_SAY = { start: function (v) { return Words.t("rp.sayStart", v); }, handoff: function (v) { return Words.t("rp.sayHandoff", v); },
                 done: function (v) { return Words.t("rp.sayDone", v); }, failed: function (v) { return Words.t("rp.sayFailed", v); },
                 needs: function (v) { return Words.t("rp.sayNeeds", v); } };
  function rpReduced() { return !!(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches); }
  function rpReady() { var r = state.replay; return r && r.status === "ready" && r.steps[r.si] ? r : null; }
  function rpDay(ts) {
    var d = toDate(ts);
    return d ? Words.date(d, "weekday") + " " + timeOf(ts) : "";
  }
  function rpGapWords(s) {
    var m = Math.round(s / 60);
    return m >= 60 ? Words.t("time.h", { h: Math.floor(m / 60) }) : Words.t("time.min", { n: m });
  }
  function rpSecs(a, b) { var x = toDate(a), y = toDate(b); return x && y ? (y.getTime() - x.getTime()) / 1000 : 0; }
  function redrawSplit() {
    var d = state.drawer, p = d && d.mode === "project" ? projectOf(d.pid) : null;
    if (p && state.board) drawSplit(p, state.board);
  }
  function stopPlay() {
    var r = state.replay;
    if (!r) return;
    r.playing = false;
    if (r.timer) window.clearTimeout(r.timer);
    r.timer = null;
  }
  // the replay ends with no redraw (the drawer closed, or another project's map was drawn)
  function endReplay() {
    stopPlay();
    state.replay = null;
    state.replaySeq = (state.replaySeq || 0) + 1;
  }
  function toggleReplay() {
    var d = state.drawer;
    if (!d || d.mode !== "project") return;
    if (state.replay) { closeReplay(); return; }
    openReplay(d.pid);
  }
  function openReplay(pid) {
    endReplay();
    var seq = state.replaySeq;
    state.replay = { pid: pid, status: "loading", steps: [], si: 0, i: 0, playing: false, timer: null };
    redrawSplit();
    fetch("/api/replay?project=" + encodeURIComponent(pid), { cache: "no-store" })
      .then(function (r) { if (!r.ok) throw new Error("replay " + r.status); return r.json(); })
      .then(function (d) {
        var r = state.replay;
        if (seq !== state.replaySeq || !r || r.pid !== pid) return;
        r.steps = ((d && d.steps) || []).filter(function (s) { return s && s.moments && s.moments.length; });
        r.status = r.steps.length ? "ready" : "empty";
        var c = r.steps.map(function (s) { return !!s.current; }).indexOf(true);
        r.si = c >= 0 ? c : 0;
        r.i = 0;
        redrawSplit();
      })
      .catch(function () {
        var r = state.replay;
        if (seq !== state.replaySeq || !r || r.pid !== pid) return;
        r.status = "error";
        redrawSplit();
      });
  }
  // "Back to live" (and Replay pressed again): the live map, as the board's own refresh keeps it
  function closeReplay() {
    endReplay();
    redrawSplit();
    var bt = document.getElementById("split-replay-btn");
    if (bt && !bt.hidden) bt.focus();
  }
  function setMoment(i, keepPlaying) {
    var r = rpReady();
    if (!r) return;
    if (!keepPlaying) stopPlay();
    r.i = Math.max(0, Math.min(r.steps[r.si].moments.length - 1, i));
    redrawSplit();
  }
  function playTick() {
    var r = rpReady();
    if (!r || !r.playing) return;
    r.timer = window.setTimeout(function () {
      r.timer = null;
      if (state.replay !== r || !r.playing) return;
      var n = r.steps[r.si].moments.length;
      if (r.i >= n - 1) { r.playing = false; redrawSplit(); return; }
      r.i += 1;
      redrawSplit();
      playTick();
    }, RP_HOLD);
  }
  function togglePlay() {
    var r = rpReady();
    if (!r) return;
    if (r.playing) stopPlay();
    else {
      if (r.i >= r.steps[r.si].moments.length - 1) r.i = 0;
      r.playing = true;
      playTick();
    }
    redrawSplit();
  }
  document.addEventListener("visibilitychange", function () {
    if (document.hidden && state.replay && state.replay.playing) { stopPlay(); redrawSplit(); }
  });

  // The state of every role at moment i of a step: {roles: {name: {st, marks}}, cur, hand: [from, to] or null}.
  // Each run keeps its own round mark (m.run: the run's number in the step), so two runs of one role that
  // overlap each close their own mark; the role works while any of its runs is open, else it shows how its
  // last run ended.
  function rpFrame(step, i, team) {
    var roles = {}, ms = step.moments, cur = ms[i] || null;
    for (var k = 0; k <= i && k < ms.length; k++) {
      var m = ms[k];
      if (!m.role) continue;
      var s = roles[m.role] = roles[m.role] || { st: "idle", marks: [], open: {}, ended: "idle" };
      var lab = Words.t("run.round", { round: m.round }), run = String(m.run), mk = s.open[run];
      if (m.kind === "start" || m.kind === "handoff") { mk = { m: "work", n: lab }; s.marks.push(mk); s.open[run] = mk; }
      else if (m.kind === "needs") {
        if (mk) mk.m = "needs"; else { mk = { m: "needs", n: lab }; s.marks.push(mk); s.open[run] = mk; }
      } else if (m.kind === "done" || m.kind === "failed") {
        if (mk) mk.m = m.kind; else s.marks.push({ m: m.kind, n: lab });
        delete s.open[run];
        s.ended = m.kind;
      }
      var open = Object.keys(s.open).map(function (x) { return s.open[x].m; });
      s.st = open.indexOf("needs") >= 0 ? "needs" : open.length ? "work" : s.ended;
    }
    var hand = null;
    if (cur && cur.kind === "handoff" && cur.from) {
      var by = {};
      ((team && team.agents) || []).forEach(function (a) { by[a.name] = a; });
      var from = by[cur.from], to = by[cur.role];
      if (from && (from.hands_off_to || []).indexOf(cur.role) >= 0) hand = [cur.from, cur.role];
      else if (to && by[to.reports_to] && (by[to.reports_to].hands_off_to || []).indexOf(cur.role) >= 0) hand = [to.reports_to, cur.role];
      else hand = [cur.from, cur.role];
    }
    return { roles: roles, cur: cur, hand: hand };
  }
  var RP_CLEAR = { flag: null, flagRow: null, flagBox: null, review: null, time: null, runs: null, runsMini: null, rounds: null,
                   histTab: null, paused: null, wait: null, glyph: null, word: null, now: "", rowNow: null, nowBox: null,
                   stepNote: "", switchLine: "", alarmOff: false, nRuns: 0, unclear: false, bar4: null, rbar: null, main: false,
                   check: null, continued: 0, costRising: false, halt: null };
  // The live model drawn as it was at the moment shown: the team's boxes only (a run off the plan is not in
  // the history's steps), each with its state, its round marks so far and its bar; the moment's box and tag.
  function replayModel(live, p, r) {
    var step = r.steps[r.si], f = rpFrame(step, r.i, p.team), reduced = rpReduced();
    var supFill = {};
    (live.agents || []).forEach(function (a) {
      var t = String(a.role || "").toLowerCase();
      if (!a.off && a.up === "owner" && (t === "overseer" || t === "supervisor") && !f.roles[a.id]) supFill[a.id] = true;
    });
    var agents = (live.agents || []).filter(function (a) { return !a.off; }).map(function (a) {
      var o = {};
      Object.keys(a).forEach(function (k) { o[k] = a[k]; });
      Object.keys(RP_CLEAR).forEach(function (k) { o[k] = RP_CLEAR[k]; });
      o.flags = []; o.runList = []; o.nowRuns = []; o.boxMarks = []; o.share = [];
      var s = f.roles[a.id];
      if (s) {
        o.st = s.st;
        o.boxMarks = s.marks.map(function (x) { return { m: x.m, n: x.n }; });
        o.hist = true;
        if (s.st === "work" || s.st === "needs") o.rbar = Words.t("rp.workingNow");
        if (s.st === "needs") o.word = Words.t("rp.waitingOnYou");
      } else if (supFill[a.id]) {
        // the chat that runs the step (a supervisor has no runs of its own): working the whole step
        o.st = "work"; o.main = true; o.rbar = Words.t("rp.workingNow");
      } else {
        o.st = a.st === "unused" ? "unused" : "idle";
        o.steps = 0;
      }
      return o;
    });
    var cur = f.cur, words = cur ? RP_WORDS[cur.kind] : "";
    var out = {};
    Object.keys(live).forEach(function (k) { out[k] = live[k]; });
    out.agents = agents;
    out.flag = null; out.alerts = []; out.paused = null;
    out.live = { hand: [], rev: [], replay: { hand: f.hand, still: !r.playing || reduced } };
    out.replay = { cur: cur && cur.role ? cur.role : null, kind: cur ? cur.kind : null, words: cur && cur.role ? words : "" };
    return out;
  }
  // What the moment says, for the slider: "moment 6 of 14, 13:52, skeptic started, handed over by critic".
  function rpSaid(step, i) {
    var m = step.moments[i], n = step.moments.length, prev = step.moments[i - 1];
    var what = m.kind === "passed" ? RP_WORDS.passed : RP_SAY[m.kind] ? RP_SAY[m.kind]({ role: m.role, from: m.from }) : m.role;
    var gap = prev && rpSecs(prev.t, m.t) > RP_GAP_S
      ? (prev.round !== m.round ? Words.t("rp.gapRound", { n: m.round, gap: rpGapWords(rpSecs(prev.t, m.t)) })
                                : Words.t("rp.gap", { gap: rpGapWords(rpSecs(prev.t, m.t)) })) : "";
    return Words.t("rp.said", { i: i + 1, n: n, time: timeOf(m.t), what: what }) + gap;
  }
  // The step's title line: "Step 3, 2 rounds, passed Tue 16:40".
  function rpTitle(step) {
    var pm = step.passed ? step.moments[step.moments.length - 1] : null;
    var v = { id: step.id, rounds: Words.tn("rp.rounds", step.rounds), day: pm ? rpDay(pm.t) : "" };
    return pm ? Words.t("rp.titlePassed", v) : Words.t("rp.titleNot", v);
  }
  // The live count of boxes that need you (a permission, a question, your reply), for "Back to live".
  function rpForYou(live) {
    return ((live && live.agents) || []).filter(function (a) { return a.st === "needs" || a.st === "turn"; }).length;
  }

  // The track's slots: one per moment, rounds as segments 6 px apart, a break mark for a gap over 30 min.
  // When glyphs would sit closer than 24 px, every round but the playhead's folds to one glyph of its outcome;
  // when they still would, the track keeps 24 px and scrolls (glyphs never shrink to dots).
  function rpLayout(step, i, W) {
    var ms = step.moments, groups = [];
    ms.forEach(function (m, k) {
      var g = groups[groups.length - 1];
      if (!g || g.round !== m.round) groups.push(g = { round: m.round, from: k, to: k });
      g.to = k;
    });
    var curG = groups.filter(function (g) { return i >= g.from && i <= g.to; })[0];
    function slotsOf(fold) {
      var out = [];
      groups.forEach(function (g, gi) {
        if (gi > 0 && rpSecs(ms[g.from - 1].t, ms[g.from].t) > RP_GAP_S) out.push({ kind: "gap", g: gi, secs: rpSecs(ms[g.from - 1].t, ms[g.from].t) });
        if (fold && g !== curG) {
          var bad = ms.slice(g.from, g.to + 1).some(function (m) { return m.kind === "failed"; });
          out.push({ kind: "fold", g: gi, i: g.from, last: g.to, out: bad ? "failed" : "done" });
          return;
        }
        for (var k = g.from; k <= g.to; k++) {
          if (k > g.from && rpSecs(ms[k - 1].t, ms[k].t) > RP_GAP_S) out.push({ kind: "gap", g: gi, secs: rpSecs(ms[k - 1].t, ms[k].t) });
          out.push({ kind: "m", g: gi, i: k });
        }
      });
      return out;
    }
    function place(slots) {
      var seps = 0;
      slots.forEach(function (s, j) { if (j > 0 && s.g !== slots[j - 1].g) seps += RP_SEP; });
      var span = Math.max(0, W - 2 * RP_PAD - seps), step2 = slots.length > 1 ? span / (slots.length - 1) : 0;
      return { step: step2, seps: seps };
    }
    var slots = slotsOf(false), pl = place(slots), folded = false;
    if (slots.length > 1 && pl.step < RP_MIN && groups.length > 1) { slots = slotsOf(true); pl = place(slots); folded = true; }
    var gapPx = slots.length > 1 ? Math.max(RP_MIN, pl.step) : 0, x = RP_PAD, wide = RP_PAD;
    slots.forEach(function (s, j) {
      if (j > 0) x += gapPx + (s.g !== slots[j - 1].g ? RP_SEP : 0);
      s.x = x;
      wide = x + RP_PAD;
    });
    return { slots: slots, groups: groups, width: Math.max(W, wide), folded: folded };
  }
  function rpGlyphEl(kind, cls) {
    var g = window.CrewFullMap.rpGlyph(kind);
    return el("span", { cls: "rp-glyph" + (cls ? " " + cls : ""), "data-kind": kind, "aria-hidden": "true" }, [g]);
  }
  // The bar, made once per open; its parts are filled again on each draw (the knob kept, so it glides).
  function rpBarParts(bar) {
    if (bar.__parts) return bar.__parts;
    var P = {};
    P.chip = el("button", { type: "button", cls: "rp-chip", "data-rp": "step", "aria-haspopup": "true", "aria-expanded": "false" },
                [el("span", { cls: "rp-chip-in" }, [el("span", { cls: "rp-chip-t" }), icon("i-chevron", "rp-chev")])]);
    P.menu = el("ul", { cls: "rp-menu", role: "menu", "aria-label": Words.t("rp.steps"), hidden: true });
    P.prev = el("button", { type: "button", cls: "rp-btn", "data-rp": "prev", "aria-label": Words.t("rp.back") }, [icon("i-prev")]);
    P.play = el("button", { type: "button", cls: "rp-btn rp-play", "data-rp": "play", "aria-label": Words.t("rp.play") }, [icon("i-play")]);
    P.next = el("button", { type: "button", cls: "rp-btn", "data-rp": "next", "aria-label": Words.t("rp.forward") }, [icon("i-next")]);
    P.track = el("div", { cls: "rp-track", "data-rp": "track" });
    // the cue at a side where the track goes on past its room (it scrolls): a fade and a chevron
    P.moreL = el("span", { cls: "rp-more", "data-side": "left", "aria-hidden": "true", hidden: true }, [icon("i-chevron")]);
    P.moreR = el("span", { cls: "rp-more", "data-side": "right", "aria-hidden": "true", hidden: true }, [icon("i-chevron")]);
    P.msg = el("p", { cls: "rp-msg", "data-rp": "msg", hidden: true });
    P.time = el("span", { cls: "rp-time", "data-rp": "time" });
    P.count = el("span", { cls: "rp-count", "data-rp": "count" });
    P.badge = el("span", { cls: "rp-you", "data-rp": "you", hidden: true });
    P.live = el("button", { type: "button", cls: "rp-live", "data-rp": "live" },
                [el("span", { cls: "rp-live-in" }, [el("span", { cls: "rp-dot", "aria-hidden": "true" }), el("span", { cls: "rp-live-t", text: Words.t("rp.backToLive") }), P.badge])]);
    P.tip = el("div", { cls: "rp-tip", role: "tooltip", id: "rp-tip", hidden: true });
    bar.replaceChildren(
      el("div", { cls: "rp-left" }, [el("div", { cls: "rp-chip-box" }, [P.chip, P.menu]), P.prev, P.play, P.next]),
      el("div", { cls: "rp-mid" }, [P.track, P.moreL, P.moreR, P.msg]),
      el("div", { cls: "rp-right" }, [el("span", { cls: "rp-when" }, [P.time, P.count]), P.live]),
      P.tip);
    P.chip.addEventListener("click", function () { rpMenu(P, P.menu.hidden); });
    P.chip.addEventListener("keydown", function (e) {
      if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); rpMenu(P, true); }
    });
    P.menu.addEventListener("keydown", function (e) {
      var items = Array.prototype.slice.call(P.menu.querySelectorAll("[role=menuitemradio]")), at = items.indexOf(document.activeElement);
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        var n = items[(at + (e.key === "ArrowDown" ? 1 : items.length - 1)) % items.length];
        if (n) n.focus();
      } else if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); rpMenu(P, false); P.chip.focus(); }
      else if (e.key === "Tab") rpMenu(P, false);
    });
    document.addEventListener("pointerdown", function (e) {
      if (!P.menu.hidden && !P.menu.parentNode.contains(e.target)) rpMenu(P, false);
    }, true);
    P.prev.addEventListener("click", function () { var r = rpReady(); if (r) setMoment(r.i - 1); });
    P.next.addEventListener("click", function () { var r = rpReady(); if (r) setMoment(r.i + 1); });
    P.play.addEventListener("click", function () { if (P.play.getAttribute("aria-disabled") !== "true") togglePlay(); });
    P.live.addEventListener("click", function () { closeReplay(); });
    // the lesson's tooltip: on the step chip and on the step passed glyph, 400 ms in, at once out
    function tipOn(target) {
      window.clearTimeout(P.tipT);
      P.tipT = window.setTimeout(function () { rpTip(P, bar, target); }, 400);
    }
    function tipOff() { window.clearTimeout(P.tipT); P.tip.hidden = true; }
    P.chip.addEventListener("mouseenter", function () { tipOn(P.chip); });
    P.chip.addEventListener("focus", function () { tipOn(P.chip); });
    P.chip.addEventListener("mouseleave", tipOff);
    P.chip.addEventListener("blur", tipOff);
    P.chip.addEventListener("click", tipOff);
    P.track.addEventListener("mouseover", function (e) {
      var g = e.target.closest && e.target.closest(".rp-glyph[data-kind=passed]");
      if (g) tipOn(g);
    });
    P.track.addEventListener("mouseout", function (e) {
      if (e.target.closest && e.target.closest(".rp-glyph[data-kind=passed]")) tipOff();
    });
    bar.addEventListener("keydown", function (e) { if (e.key === "Escape" && !P.tip.hidden) tipOff(); });
    // scrubbing: a press on the track jumps to the nearest moment, a drag snaps along (the map jumps, no
    // transitions while dragging)
    P.track.addEventListener("pointerdown", function (e) {
      var r = rpReady();
      if (!r || e.button > 0) return;
      e.preventDefault();
      var split = document.getElementById("split-map");
      P.drag = true;
      split.setAttribute("data-replay-drag", "");
      try { P.track.setPointerCapture(e.pointerId); } catch (x) { /* an engine without capture still scrubs */ }
      rpScrub(P, e.clientX);
      var knob = P.track.querySelector("[role=slider]");
      if (knob) knob.focus({ preventScroll: true });
    });
    P.track.addEventListener("pointermove", function (e) { if (P.drag) rpScrub(P, e.clientX); });
    function dragEnd() {
      if (!P.drag) return;
      P.drag = false;
      document.getElementById("split-map").removeAttribute("data-replay-drag");
    }
    P.track.addEventListener("scroll", function () { rpMore(P); }, { passive: true });
    P.track.addEventListener("pointerup", dragEnd);
    P.track.addEventListener("pointercancel", dragEnd);
    P.track.addEventListener("lostpointercapture", dragEnd);
    P.track.addEventListener("keydown", function (e) {
      if (!e.target || e.target.getAttribute("role") !== "slider") return;
      var r = rpReady();
      if (!r) return;
      var n = r.steps[r.si].moments.length;
      if (e.key === "ArrowRight" || e.key === "ArrowUp") { e.preventDefault(); setMoment(r.i + 1); }
      else if (e.key === "ArrowLeft" || e.key === "ArrowDown") { e.preventDefault(); setMoment(r.i - 1); }
      else if (e.key === "Home") { e.preventDefault(); setMoment(0); }
      else if (e.key === "End") { e.preventDefault(); setMoment(n - 1); }
      else if (e.key === " " || e.key === "Spacebar") { e.preventDefault(); togglePlay(); }
    });
    bar.__parts = P;
    return P;
  }
  function rpScrub(P, clientX) {
    var r = rpReady(), lay = P.lay;
    if (!r || !lay) return;
    var inner = P.track.querySelector(".rp-inner");
    var x = clientX - inner.getBoundingClientRect().left, best = null;
    lay.slots.forEach(function (s) {
      if (s.kind === "gap") return;
      if (!best || Math.abs(s.x - x) < Math.abs(best.x - x)) best = s;
    });
    if (best && best.i !== r.i) setMoment(best.i);
  }
  function rpMenu(P, open) {
    var r = rpReady();
    if (open && r) {
      P.menu.replaceChildren.apply(P.menu, r.steps.map(function (s, k) {
        var b = el("button", { type: "button", role: "menuitemradio", "aria-checked": k === r.si ? "true" : "false", "data-rp-step": s.id },
                   [el("span", { cls: "rp-mi-t", text: Words.t("rp.step", { id: s.id }) }),
                    el("span", { cls: "rp-mi-s", text: s.passed ? Words.t("rp.passed") : Words.tn("rp.rounds", s.rounds) })]);
        b.addEventListener("click", function () {
          var rr = rpReady();
          rpMenu(P, false);
          if (!rr) return;
          stopPlay();
          rr.si = k; rr.i = 0;
          redrawSplit();
          P.chip.focus();
        });
        return el("li", { role: "none" }, [b]);
      }));
      P.menu.hidden = false;
      P.chip.setAttribute("aria-expanded", "true");
      var on = P.menu.querySelector("[aria-checked=true]") || P.menu.querySelector("button");
      if (on) on.focus();
    } else {
      P.menu.hidden = true;
      P.chip.setAttribute("aria-expanded", "false");
    }
  }
  function rpTip(P, bar, target) {
    var step = rpReady() && rpReady().steps[rpReady().si];
    if (!step) return;
    var kids = [el("p", { cls: "rp-tip-h", text: rpTitle(step) })];
    if (step.lesson) kids.push(el("p", { cls: "rp-tip-l" }, [icon("i-flag", "rp-flag"), el("span", { text: step.lesson })]));
    P.tip.replaceChildren.apply(P.tip, kids);
    P.tip.hidden = false;
    var br = bar.getBoundingClientRect(), tr = target.getBoundingClientRect();
    var left = Math.max(0, Math.min(br.width - P.tip.offsetWidth, tr.left - br.left + tr.width / 2 - P.tip.offsetWidth / 2));
    P.tip.style.left = Math.round(left) + "px";
  }
  // The List view in a replay: the step's heading, its lesson (none until its verdict has one), and the moment
  // the rows show. Nothing outside a replay.
  function replayListHead() {
    var r = rpReady();
    if (!r) return null;
    var step = r.steps[r.si], m = step.moments[r.i];
    return el("div", { cls: "rp-lhead", "data-rp-list": "" }, [
      el("p", { cls: "rp-lh-step" }, [el("span", { cls: "rp-lh-t", text: step.title }),
        step.passed ? el("span", { cls: "rp-lh-pass" }, [icon("i-tick"), Words.t("rp.passed")]) : null]),
      step.lesson ? el("p", { cls: "rp-lesson", "data-rp-lesson": "" }, [icon("i-flag", "rp-flag"), el("span", { text: step.lesson })]) : null,
      el("p", { cls: "rp-lh-at" }, [icon("i-rewind"), Words.t("rp.at", { time: timeOf(m.t), n: m.round })])]);
  }

  // The bar closes in 160 ms (its opening move run back), at once under reduced motion. cancel: the bar is
  // wanted again before its close ended.
  function rpClose(bar, cancel) {
    if (cancel) {
      if (bar.__closing) { window.clearTimeout(bar.__closing); bar.__closing = null; bar.classList.remove("rp-out"); }
      return;
    }
    if (bar.hidden || bar.__closing) return;
    if (rpReduced()) { bar.hidden = true; return; }
    bar.classList.remove("rp-in");
    bar.classList.add("rp-out");
    bar.__closing = window.setTimeout(function () {
      bar.__closing = null;
      bar.classList.remove("rp-out");
      bar.hidden = true;
    }, 160);
  }
  // The Replay button, the bar and the badge for this project; returns the model the map and the List draw.
  function replayChrome(p, b, live, wide) {
    var split = document.getElementById("split-map"), btn = document.getElementById("split-replay-btn");
    var bar = document.getElementById("split-replay"), badge = document.getElementById("split-replay-badge");
    var can = !!(b && b.replay === true) && !!live && wide;
    if (state.replay && (state.replay.pid !== p.id || !can)) endReplay();
    btn.hidden = !can;
    var r = state.replay;
    btn.setAttribute("aria-pressed", r ? "true" : "false");
    split.toggleAttribute("data-replay-open", !!r);
    var ready = rpReady();
    split.toggleAttribute("data-replay", !!ready);
    // playing (not paused): the one mark that lets the moment's box wave
    split.toggleAttribute("data-replay-playing", !!(ready && ready.playing));
    if (!r) {
      badge.hidden = true;
      rpClose(bar);
      return live;
    }
    var P = rpBarParts(bar), opening = bar.hidden || !!bar.__closing;
    rpClose(bar, true);
    bar.hidden = false;
    if (opening && !rpReduced()) { bar.classList.remove("rp-in"); void bar.offsetWidth; bar.classList.add("rp-in"); }
    var n4u = rpForYou(live);
    bar.toggleAttribute("data-for-you", n4u > 0);
    P.badge.hidden = n4u <= 0;
    P.badge.textContent = Words.t("forYou.n", { n: n4u });
    P.live.setAttribute("aria-label", n4u > 0 ? Words.t("rp.backToLiveYou", { n: n4u }) : Words.t("rp.backToLive"));
    if (!ready) {
      // loading, empty or error: a plain rail and its words; the map stays live
      var words = r.status === "loading" ? Words.t("rp.reading")
        : r.status === "error" ? Words.t("rp.error")
        : Words.t("rp.empty");
      P.track.replaceChildren(el("span", { cls: "rp-plain", "aria-hidden": "true" }));
      rpMore(P);
      P.lay = null;
      P.msg.hidden = false;
      P.msg.textContent = words;
      P.msg.setAttribute("data-state", r.status);
      P.chip.hidden = true;
      [P.prev, P.play, P.next].forEach(function (x) { x.setAttribute("aria-disabled", "true"); });
      P.play.replaceChildren(icon("i-play"));
      P.play.setAttribute("aria-label", Words.t("rp.play"));
      P.time.textContent = ""; P.count.textContent = "";
      badge.hidden = true;
      return live;
    }
    var step = r.steps[r.si], m = step.moments[r.i], n = step.moments.length;
    P.msg.hidden = true;
    P.chip.hidden = false;
    P.chip.querySelector(".rp-chip-t").textContent = Words.t("rp.step", { id: step.id });
    P.chip.setAttribute("aria-label", Words.t("rp.chipLabel", { id: step.id }));
    P.chip.setAttribute("aria-describedby", "rp-tip");
    P.prev.setAttribute("aria-disabled", r.i <= 0 ? "true" : "false");
    P.next.setAttribute("aria-disabled", r.i >= n - 1 ? "true" : "false");
    P.play.setAttribute("aria-disabled", "false");
    P.play.setAttribute("aria-label", r.playing ? Words.t("rp.pause") : Words.t("rp.play"));
    var want = r.playing ? "i-pause" : "i-play", have = P.play.querySelector("use");
    if (!have || have.getAttribute("href") !== "#" + want) P.play.replaceChildren(icon(want));
    P.time.textContent = timeOf(m.t);
    P.count.textContent = Words.t("rp.count", { i: r.i + 1, n: n });
    // the List has its own "Replay at" line under its heading: the badge is the map's
    badge.hidden = state.splitView === "list";
    badge.replaceChildren(icon("i-rewind"), el("b", { text: Words.t("rp.replay") }), el("span", { cls: "rp-badge-t", text: rpDay(m.t) }));
    var chart = document.getElementById("split-chart");
    badge.style.top = (chart.offsetTop + 12) + "px";
    rpTrack(P, step, r);
    return replayModel(live, p, r);
  }
  // The track: rebuilt when the step, the width or the folding changes; else only its classes and the knob move.
  function rpTrack(P, step, r) {
    var W = P.track.clientWidth || 300, lay = rpLayout(step, r.i, W);
    var key = [state.replay.pid, r.si, step.moments.length, W, lay.folded ? lay.slots.map(function (s) { return s.kind[0] + s.i; }).join(",") : "u"].join("|");
    var inner = P.track.querySelector(".rp-inner"), hadFocus = !!(inner && inner.contains(document.activeElement));
    if (!inner || P.key !== key) {
      P.key = key;
      inner = el("div", { cls: "rp-inner" });
      inner.style.width = lay.width + "px";
      lay.groups.forEach(function (g, gi) {
        var mine = lay.slots.filter(function (s) { return s.g === gi && s.kind !== "gap"; });
        if (!mine.length) return;
        var x0 = mine[0].x, x1 = mine[mine.length - 1].x;
        var seg = el("span", { cls: "rp-seg", "data-g": String(gi) }, [el("span", { cls: "rp-played" })]);
        seg.style.left = (x0 - 9) + "px"; seg.style.width = (x1 - x0 + 18) + "px";
        var lab = el("span", { cls: "rp-rlabel", "data-g": String(gi), text: "R" + g.round, "aria-hidden": "true" });
        inner.appendChild(seg); inner.appendChild(lab);
      });
      lay.slots.forEach(function (s) {
        var e;
        if (s.kind === "gap") {
          e = el("span", { cls: "rp-gap", "aria-hidden": "true" }, [el("span", { cls: "rp-gap-mk", text: "//" }), el("span", { cls: "rp-gap-t", text: rpGapWords(s.secs) })]);
        } else if (s.kind === "fold") {
          e = rpGlyphEl(s.out, "rp-fold");
          e.setAttribute("data-i", String(s.i));
          e.setAttribute("data-last", String(s.last));
        } else {
          var mk = step.moments[s.i].kind;
          e = rpGlyphEl(mk, mk === "passed" ? "rp-big" : "");
          e.setAttribute("data-i", String(s.i));
        }
        e.style.left = s.x + "px";
        inner.appendChild(e);
      });
      var knob = el("span", { cls: "rp-knob-hit", role: "slider", tabindex: "0", "aria-label": Words.t("rp.moment"), "aria-valuemin": "1" },
                    [el("span", { cls: "rp-knob", "aria-hidden": "true" }), el("span", { cls: "rp-stem", "aria-hidden": "true" })]);
      inner.appendChild(knob);
      P.track.replaceChildren(inner);
      if (hadFocus) knob.focus({ preventScroll: true });
    }
    P.lay = lay;
    var curSlot = lay.slots.filter(function (s) { return s.kind === "m" && s.i === r.i; })[0];
    inner.querySelectorAll(".rp-glyph").forEach(function (g) {
      var i = +g.getAttribute("data-i"), last = g.hasAttribute("data-last") ? +g.getAttribute("data-last") : i;
      g.toggleAttribute("data-played", last <= r.i);
      g.toggleAttribute("data-cur", i === r.i && !g.classList.contains("rp-fold"));
    });
    inner.querySelectorAll(".rp-seg").forEach(function (seg) {
      var gi = +seg.getAttribute("data-g"), mine = lay.slots.filter(function (s) { return s.g === gi && s.kind !== "gap"; });
      var x0 = mine[0].x, x1 = mine[mine.length - 1].x, last = mine[mine.length - 1].last !== undefined ? mine[mine.length - 1].last : mine[mine.length - 1].i;
      var w = last <= r.i ? x1 - x0 + 18 : curSlot && curSlot.g === gi ? curSlot.x - x0 + 9 : 0;
      seg.firstChild.style.width = Math.max(0, w) + "px";
    });
    // a round's label sits over its segment's start; when the playhead stands on the round's first moment (the
    // knob would hide the label) it steps just right of the knob, or just left of it when the next round's
    // label is too close on the right
    var labs = Array.prototype.slice.call(inner.querySelectorAll(".rp-rlabel")), starts = labs.map(function (lab) {
      var gi = +lab.getAttribute("data-g");
      return lay.slots.filter(function (s) { return s.g === gi && s.kind !== "gap"; })[0].x;
    });
    labs.forEach(function (lab, j) {
      var x0 = starts[j], gi = +lab.getAttribute("data-g"), left = x0 - 9;
      if (curSlot && curSlot.g === gi && curSlot.x === x0) {
        var lw = lab.offsetWidth || 16, next = j + 1 < starts.length ? starts[j + 1] - 9 : Infinity;
        left = x0 + 13 + lw + 4 <= next || x0 - 13 - lw < 0 ? x0 + 13 : x0 - 13 - lw;
      }
      lab.style.left = left + "px";
    });
    var knobEl = inner.querySelector("[role=slider]");
    knobEl.style.left = (curSlot ? curSlot.x : RP_PAD) + "px";
    knobEl.setAttribute("aria-valuemax", String(step.moments.length));
    knobEl.setAttribute("aria-valuenow", String(r.i + 1));
    knobEl.setAttribute("aria-valuetext", rpSaid(step, r.i));
    // a track wider than its room keeps the playhead in view, clear of the cues at its sides
    if (curSlot && lay.width > W) {
      var sl = P.track.scrollLeft;
      if (curSlot.x < sl + RP_CUE || curSlot.x > sl + W - RP_CUE) P.track.scrollLeft = Math.max(0, curSlot.x - W / 2);
    }
    rpMore(P);
  }
  // The cue shows at a side only while the track goes on past its room there.
  function rpMore(P) {
    var t = P.track, max = t.scrollWidth - t.clientWidth;
    P.moreL.hidden = !(max > 1 && t.scrollLeft > 1);
    P.moreR.hidden = !(max > 1 && t.scrollLeft < max - 1);
  }
  // One selection at a time, kept in the address (#project=<id>&agent=<role>). from: "map" (a box
  // was clicked: the sidebar opens and scrolls to its row) or "row" (a row was clicked: its box
  // takes the selected look).
  function pickSplit(pid, id, from) {
    var cur = state.splitSel && state.splitSel.pid === pid ? state.splitSel.id : "";
    var next = from === "row" && cur === id ? "" : id;
    state.splitSel = next ? { pid: pid, id: next } : null;
    try { window.history.replaceState(null, "", "#project=" + pid + (next ? "&agent=" + next : "")); } catch (e) { /* the address only */ }
    renderDrawer(true);
    var host = document.getElementById("split-chart");
    if (host && host.__still) host.__still.select(next);
    if (from === "map" && next) scrollToRow(next);
  }
  function scrollToRow(id) {
    var body = document.getElementById("drawer-body");
    var smoothPick = !window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    // M7 Step 12 (look 6 picture 2b): from the split view's width the chosen box near the panel's top shows it
    var pick = body.querySelector("#drawer-project [data-picked]");
    if (pick) {
      if (pick.scrollIntoView) pick.scrollIntoView({ block: "nearest", behavior: smoothPick ? "smooth" : "auto" });
      return;
    }
    var row = body.querySelector("[data-team-list] [data-item=\"" + id.replace(/"/g, "") + "\"]");
    var block = body.querySelector("#drawer-project [data-block=team]");
    if (!row || !block) return;
    var br = body.getBoundingClientRect();
    var top = body.scrollTop + block.getBoundingClientRect().top - br.top;
    var rowTop = body.scrollTop + row.getBoundingClientRect().top - br.top;
    if (rowTop - top + row.offsetHeight > body.clientHeight) top = rowTop - 12;
    var smooth = !window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (body.scrollTo) body.scrollTo({ top: top, behavior: smooth ? "smooth" : "auto" });
    else body.scrollTop = top;
  }
  // "Full map" (and the strip): the full map over everything with the same agent selected; its
  // close returns to the split with the same selection.
  function openSplitFull(from) {
    var d = state.drawer;
    if (!d || d.mode !== "project") return;
    var sel = state.splitSel && state.splitSel.pid === d.pid ? state.splitSel.id : "";
    if (sel) openMapAgent(d.pid, sel, from); else openMap(d.pid, from);
  }
  // A cold load of "#project=<id>&agent=<role>" opens that project with the agent picked.
  function onProjectAddress() {
    var m = /^#project=([A-Za-z0-9][A-Za-z0-9_-]*)(?:&agent=([A-Za-z0-9][A-Za-z0-9_-]{0,80}))?$/.exec(window.location.hash);
    if (!m || !state.board || !projectOf(m[1])) return false;
    state.splitSel = m[2] ? { pid: m[1], id: m[2] } : null;
    if (!state.drawer || state.drawer.pid !== m[1]) openProject(m[1], null);
    return true;
  }
  // M7 Step 8.3.1: "#design=<id>" (the link the starter's design command gives). M7 Step 12: Design is hidden,
  // so the link opens that project on its map (Chart) and never the design view. The address goes back to the
  // board's own, so a reload does not open it again.
  function onDesignAddress() {
    var m = /^#design=([A-Za-z0-9][A-Za-z0-9_-]*)$/.exec(window.location.hash);
    if (!m || !state.board || !projectOf(m[1])) return false;
    clearMapHash();
    state.splitView = "chart";
    if (!state.drawer || state.drawer.pid !== m[1] || document.getElementById("drawer").hidden) openProject(m[1], null);
    else renderDrawer(true);
    return true;
  }

  // Keep Tab inside the open drawer (and the split map beside it).
  function trapTab(ev) {
    var drawer = document.getElementById("drawer");
    if (ev.key !== "Tab" || drawer.hidden || drawer.hasAttribute("data-closing")) return;
    var pool = Array.prototype.slice.call(drawer.querySelectorAll("button, a[href], summary, select, [tabindex]"));
    var split = document.getElementById("split-map");
    if (split && !split.hidden) pool = Array.prototype.slice.call(split.querySelectorAll("button, [tabindex]")).concat(pool);
    var items = pool.filter(function (n) {
      // getClientRects, not offsetParent: a fixed element has no offsetParent.
      return !n.disabled && n.getClientRects().length > 0 && !n.closest("[hidden]") &&
        n.getAttribute("tabindex") !== "-1"; });
    if (!items.length) { ev.preventDefault(); return; }
    var first = items[0], last = items[items.length - 1];
    // The scrollable drawer body can take focus itself in Chromium: still inside.
    var act = document.activeElement;
    // M7 Step 4b.1 (item G): the split map comes first in the pool but last in the page, so its
    // last box leads on to the drawer (and the drawer's first control back to it) by hand.
    var mapItems = split && !split.hidden ? items.filter(function (n) { return split.contains(n); }) : [];
    var rest = items.filter(function (n) { return mapItems.indexOf(n) < 0; });
    if (mapItems.length && rest.length) {
      if (!ev.shiftKey && act === mapItems[mapItems.length - 1]) { ev.preventDefault(); rest[0].focus(); return; }
      if (ev.shiftKey && act === rest[0]) { ev.preventDefault(); mapItems[mapItems.length - 1].focus(); return; }
    }
    var inside = items.indexOf(act) >= 0 || drawer.contains(act);
    if (ev.shiftKey && (document.activeElement === first || !inside)) {
      ev.preventDefault(); last.focus();
    } else if (!ev.shiftKey && (document.activeElement === last || !inside)) {
      ev.preventDefault(); first.focus();
    }
  }

  // Arrow keys move between tabs (WAI-ARIA tabs pattern).
  function tabKeys(ev) {
    var t = ev.target;
    if (!t || t.getAttribute("role") !== "tab") return;
    var tabs = Array.prototype.slice.call(document.querySelectorAll("#drawer-tabs [role=tab]"));
    var i = tabs.indexOf(t);
    var j = ev.key === "ArrowRight" ? (i + 1) % tabs.length : ev.key === "ArrowLeft" ? (i - 1 + tabs.length) % tabs.length
      : ev.key === "Home" ? 0 : ev.key === "End" ? tabs.length - 1 : -1;
    if (j < 0) return;
    ev.preventDefault();
    selectTab(tabs[j].getAttribute("data-tab"), true);
  }

  // ------------------------------------------------------------ render all

  function announce(b) {
    var h = b.health || {};
    var now = {
      hook: h.hook_last_seen ? "heard" : "silent",
      link: state.link,
      yaml: ((h.projects_yaml_error || []).length ? "problem" : "ok")
    };
    var prev = state.announced;
    state.announced = now;
    if (!prev) return;
    var msgs = [];
    if (prev.hook !== now.hook) msgs.push(now.hook === "heard" ? Words.t("say.hookOn") : Words.t("say.hookOff"));
    if (prev.link !== now.link) msgs.push(now.link === "live" ? Words.t("say.linkOn") : Words.t("say.linkOff"));
    if (prev.yaml !== now.yaml) msgs.push(now.yaml === "ok" ? Words.t("say.yamlOk") : Words.t("say.yamlBad"));
    if (msgs.length) document.getElementById("announce").textContent = msgs.join(" ");
  }

  // ------------------------------------------------------------ M7 Step 8.1: chats I couldn't place

  // docs/M7-STEP8.1-DESIGN.md sections 1 to 4. The server sends b.unplaced = {chats, error}; a server
  // that sends nothing yet (an older one still running) draws no tray and no error. The tray changes
  // with the board's own server-sent events; the only timers are each Undo's 8 seconds.
  var UNDO_MS = 8000;
  var tray = { open: false, menu: null, menuFrom: null, done: {}, back: {}, sig: null, busy: false, failed: {},
               seen: {}, seenReady: false };
  var forgot = {};          // remembered folders forgotten in the last 8 s: {id: {pid, path, home, timer}}
  var remFailed = {};       // a Forget or its Undo the server refused: {folder id: words}
  // Round 2: the words a screen reader hears and the failure lines, in the page's own language. Step 13a:
  // they come from the word list (page/words.json, tray.*); why a chat was placed alone is tray.why.<reason>.
  var ONLY_WHY = { home: 1, desktop: 1, downloads: 1, root: 1, gone: 1 };

  function reducedMotion() { return window.matchMedia("(prefers-reduced-motion: reduce)").matches; }

  // Round 2, skeptic N4: one polite live region (page/index.html, outside the tray, never redrawn) says
  // what a Place, Leave out, Forget or Undo did, or that it was not saved.
  function said(text) {
    var n = document.getElementById("tray-said");
    if (!n) return;
    n.textContent = "";
    setTimeout(function () { n.textContent = text; }, 30);   // emptied first, so the same words are said again
  }
  function notSaved(d) {
    var why = Words.said(d, Words.t("tray.noAnswer"));
    return Words.t("tray.notSaved", { why: why });
  }
  function placedWords(d) {
    var reason = ONLY_WHY[d.reason] ? d.reason : "gone";
    var why = d.scope === "folder" ? Words.t("tray.folderGoes")
                                   : Words.t("tray.onlyChat", { why: Words.t("tray.why." + reason) });
    return [Words.t("tray.placedOn", { name: d.name }), why];
  }
  function holdsWords(n) {
    return Words.tn("tray.holds", n);
  }

  // An Undo that lives 8 s and waits while the pointer or the focus is inside its row.
  function undoClock(entry, onEnd) {
    entry.left = UNDO_MS;
    entry.paused = false;
    entry.start = Date.now();
    entry.onEnd = onEnd;
    entry.t = setTimeout(onEnd, UNDO_MS);
  }
  function undoPause(entry) {
    if (!entry || entry.paused) return;
    clearTimeout(entry.t);
    entry.left -= Date.now() - entry.start;
    entry.paused = true;
  }
  function undoResume(entry) {
    if (!entry || !entry.paused) return;
    entry.paused = false;
    entry.start = Date.now();
    entry.t = setTimeout(entry.onEnd, Math.max(0, entry.left));
  }
  function undoStop(entry) { if (entry) clearTimeout(entry.t); }
  // The row's pause: pointer or focus inside it.
  function holdWhileInside(row, entry) {
    function check() {
      setTimeout(function () {
        if (!row.isConnected) return;
        if (row.matches(":hover") || row.contains(document.activeElement)) undoPause(entry); else undoResume(entry);
      }, 0);
    }
    row.addEventListener("mouseenter", function () { undoPause(entry); });
    row.addEventListener("mouseleave", check);
    row.addEventListener("focusin", function () { undoPause(entry); });
    row.addEventListener("focusout", check);
    // A row drawn again (a live update) starts from where pointer and focus are now, so a pause taken on
    // the row it replaced never outlives it.
    check();
  }

  // M7 Step 12: the facts the List's "what it did" line is filled from (page/fullmap.js didPart): the role's
  // newest run of the current step, else the last earlier step it worked in and its runs finished there.
  function didFacts(bx, cur) {
    var hist = ((bx && bx.history) || []).filter(function (h) { return h.kind === "run"; });
    var h = hist.filter(function (x) { return sameStepId(x.step, cur); })[0];
    if (h) {
      return { run: { status: h.status, verdict: h.verdict || null, must: typeof h.verdict_must === "number" ? h.verdict_must : null,
                      round: typeof h.round === "number" ? h.round : null, done: h.phases_done || 0, total: h.phases_total || 0,
                      edits: (h.edits || []).slice() }, before: null };
    }
    var prev = hist.filter(function (x) { return x.step != null && x.step !== "" && !sameStepId(x.step, cur); })[0];
    if (!prev) return { run: null, before: null };
    var n = hist.filter(function (x) { return sameStepId(x.step, prev.step) && x.status === "finished"; }).length;
    return { run: null, before: { step: String(prev.step), n: n } };
  }

  // M7 Step 12 part B: a box's live line (the List row and the panel's chosen box, page/fullmap.js didPart). #13:
  // while it waits on a permission prompt, the command it waits on ("waiting for: git push", the server's short
  // line); else #15, while it works: its phase marks and how long ago its last line came ("Working: phase 4 of 6 ·
  // 2 min ago"; before its first mark, "Working · last action 2 min ago"; round 8: one line, it takes the did line's
  // place on a working row). x: a box (state) or a run node (status). null: no line.
  function pulseOf(x) {
    if (!x) return null;
    var st = x.state || x.status;
    if (st === "waiting" && x.wait === "permission") return x.wait_ask ? { ask: String(x.wait_ask) } : null;
    if (st !== "working" || !x.last_seen) return null;
    var total = +x.phases_total || 0, done = Math.min(+x.phases_done || 0, total);
    return { since: String(x.last_seen), done: done > 0 ? done : 0, total: done > 0 ? total : 0 };
  }
  // Push or poll: the facts come with the board's pushed updates (/events); the minutes are said again every second
  // from the page's own clock (tickClock), never by asking the server.
  function pulseText(p) {
    if (!p) return "";
    if (p.ask) return Words.t("pulse.waitingFor", { cmd: p.ask });
    var when = ago(p.since);
    return p.total ? Words.t("pulse.items", { done: p.done, total: p.total, ago: when }) : Words.t("pulse.last", { ago: when });
  }
  COS.pulseText = pulseText;

  // A path as the design writes it: a break chance after each back slash.
  function pathKids(text) {
    var parts = String(text).split("\\"), kids = [];
    parts.forEach(function (part, i) {
      var last = i === parts.length - 1;
      kids.push(last ? part : part + "\\");
      if (!last) kids.push(el("wbr"));
    });
    return kids;
  }
  function pathWords(c) { return c.home ? Words.t("tray.theHome") : (c.path || Words.t("tray.anUnknown")); }
  function pathNode(c, cls) {
    if (c.home) return el("span", { cls: cls + " home", text: Words.t("tray.home") });
    var text = c.path || Words.t("tray.unknown");
    return el("span", { cls: cls, "data-full": text }, pathKids(text));
  }
  // Over two lines: keep the end, starting with "...\" at a back slash.
  function fitPath(node) {
    var full = node.getAttribute("data-full");
    var lh = parseFloat(getComputedStyle(node).lineHeight) || 18;
    if (!full || node.offsetHeight <= 2 * lh + 1) return;
    var parts = full.split("\\");
    for (var k = 1; k < parts.length - 1; k++) {
      node.replaceChildren.apply(node, pathKids(["..."].concat(parts.slice(k)).join("\\")));
      if (node.offsetHeight <= 2 * lh + 1) return;
    }
  }

  function placeName(c) {
    return c.home ? Words.t("tray.placeHome") : c.path ? Words.t("tray.placePath", { path: c.path }) : Words.t("tray.placeUnknown");
  }
  function editedWords(c) {
    var f = (c.files || [])[0];
    if (!f) return Words.t("tray.noEdits");
    return c.more ? Words.t("tray.editedMore", { file: f, n: c.more }) : Words.t("tray.edited", { file: f });
  }

  // The rows shown: the server's list, with a row just placed or left out kept in its place for its
  // 8 s, and a row brought back by Undo kept until the server lists it again.
  // Whole days since ts, never rounded up (the same count ago() writes); round 2, skeptic N6.
  function fullDays(ts) {
    var d = toDate(ts);
    return d ? Math.floor(Math.max(0, Date.now() - d.getTime()) / 86400000) : 0;
  }
  function trayRows(part) {
    var quiet = part.quiet_days || 7;
    var rows = (part.chats || []).filter(function (c) {
      return c && c.session && !tray.done[c.session] && (c.active || fullDays(c.last) < quiet);
    });
    var have = {};
    rows.forEach(function (c) { have[c.session] = true; });
    Object.keys(tray.back).forEach(function (s) {
      var bk = tray.back[s];
      if (have[s] || bk.until < Date.now()) { delete tray.back[s]; return; }
      rows.splice(Math.min(bk.index, rows.length), 0, bk.row);
      have[s] = true;
    });
    Object.keys(tray.done).forEach(function (s) {
      var d = tray.done[s];
      rows.splice(Math.min(d.index, rows.length), 0, d.row);
    });
    return rows;
  }

  function trayHead(n, allPlaced) {
    var kids;
    if (allPlaced) {
      kids = [el("h2", { cls: "t-title t-ok", id: "tray-h" }, [icon("i-tick", "t-ok-icon"), Words.t("tray.allPlaced")])];
    } else {
      kids = [icon("i-folderq", "t-icon"),
        el("h2", { cls: "t-title", id: "tray-h", text: Words.tn("tray.title", n) }),
        el("button", { type: "button", cls: "t-show", "data-tray-toggle": "", "aria-expanded": tray.open ? "true" : "false",
          "aria-controls": "tray-body", "aria-label": tray.open ? Words.t("tray.hideLabel") : Words.tn("tray.showLabel", n),
          onclick: function () {
            tray.open = !tray.open;
            renderTray(state.board, true);
            var t = document.querySelector("#tray [data-tray-toggle]");
            if (t) t.focus({ preventScroll: true });
          } }, [tray.open ? Words.t("tray.hide") : Words.t("tray.show"), icon(tray.open ? "i-fold" : "i-unfold", "t-chev")])];
    }
    return el("div", { cls: "t-head" }, kids);
  }

  function trayRow(c) {
    var d = tray.done[c.session];
    var li;
    if (d) {
      var undo = el("button", { type: "button", cls: "b-text", "data-tray-undo": c.session,
        "aria-label": d.kind === "left" ? Words.t("tray.undoLeftLabel", { path: pathWords(c) }) : Words.t("tray.undoPlaceLabel", { path: pathWords(c) }),
        onclick: function () { trayUndo(c.session); } }, [icon("i-undo", "t-undo-icon"), Words.t("tray.undo")]);
      var pw = d.kind === "left" ? null : placedWords(d);
      var shown = d.kind === "left"
        ? [el("span", { cls: "t-left", text: Words.t("tray.leftOut") })]
        : [el("span", { cls: "ok" }, [icon("i-tick", "t-ok-icon"), pw[0]]), el("span", { cls: "why", text: pw[1] })];
      if (d.failed) shown.push(el("span", { cls: "u-ed t-fail", "data-tray-fail": "", text: d.failed }));
      li = el("li", { cls: "u is-placed", "data-tray-row": c.session },
        [el("div", { cls: "u-txt" }, [pathNode(c, "u-dir")].concat(shown)), undo]);
      holdWhileInside(li, d);
      return li;
    }
    var when = c.active
      ? el("span", { cls: "u-when live" }, [el("i", { "aria-hidden": "true" }), Words.t("tray.activeNow")])
      : el("span", { cls: "u-when", text: Words.t("tray.lastActive", { ago: ago(c.last) }) });
    var lines = c.gone
      ? [pathNode(c, "u-dir"), el("span", { cls: "u-gone" }, [icon("i-folderx", "t-gone-icon"), Words.t("tray.gone")]), when]
      : [pathNode(c, "u-dir"), when, el("span", { cls: "u-ed", text: editedWords(c) })];
    if (tray.failed[c.session]) lines.push(el("span", { cls: "u-ed", role: "status", text: tray.failed[c.session] }));
    var place = el("button", { type: "button", cls: "place", "data-place": c.session, "aria-haspopup": "menu",
      "aria-expanded": tray.menu === c.session ? "true" : "false", "aria-label": placeName(c),
      onclick: function (ev) { openPlaceMenu(c, ev.currentTarget); } }, [Words.t("tray.place"), icon("i-unfold", "t-chev-s")]);
    // A row new since the tray was first read fades and slides in once (200 ms; none under reduced motion).
    var fresh = tray.fresh && tray.fresh[c.session];
    return el("li", { cls: "u" + (c.gone ? " gone" : "") + (fresh ? " t-new" : ""), "data-tray-row": c.session },
      [el("div", { cls: "u-txt" }, lines), place]);
  }

  function renderTray(b, force) {
    var host = document.getElementById("tray");
    if (!host) return;
    var part = b && b.unplaced;
    if (!part || typeof part !== "object" || Array.isArray(part)) {
      host.hidden = true;
      host.replaceChildren();
      tray.sig = null;
      return;
    }
    if (tray.menu || tray.busy) return;          // never redrawn under an open menu or a row leaving
    if (part.error) {
      var esig = "error";
      if (!force && tray.sig === esig) return;
      tray.sig = esig;
      host.hidden = false;
      host.className = "tray";
      host.replaceChildren(el("div", { cls: "t-head t-err" }, [icon("i-alert", "t-err-icon"),
        el("h2", { cls: "t-title t-muted", id: "tray-h", text: Words.t("tray.readFailed") }),
        el("span", { cls: "t-again", text: Words.t("tray.again") })]));
      return;
    }
    var rows = trayRows(part);
    // Rows the tray has not listed before are new once; the first list read is never "new".
    tray.fresh = {};
    rows.forEach(function (c) {
      if (tray.seenReady && !tray.seen[c.session]) tray.fresh[c.session] = true;
      tray.seen[c.session] = true;
    });
    tray.seenReady = true;
    var n = rows.filter(function (c) { return !tray.done[c.session]; }).length;
    if (!rows.length) {
      host.hidden = true;
      host.replaceChildren();
      tray.sig = null;
      tray.open = false;
      return;
    }
    var allPlaced = n === 0;
    var sig = JSON.stringify([tray.open || allPlaced, n, rows.map(function (c) {
      var d = tray.done[c.session];
      return [c.session, c.path, c.home, c.gone, c.active, ago(c.last), c.files, c.more, tray.failed[c.session] || "",
              d ? [d.kind, d.name, d.scope, d.reason] : null];
    })]);
    if (!force && sig === tray.sig) return;
    tray.sig = sig;
    var open = tray.open || allPlaced;
    host.hidden = false;
    host.className = "tray" + (open ? " open" : "");
    var kids = [trayHead(n, allPlaced)];
    if (open) {
      kids.push(el("div", { id: "tray-body" }, [
        allPlaced ? null : el("p", { cls: "t-hint", text: Words.t("tray.hint") }),
        el("ul", { cls: "t-list", "aria-label": Words.t("tray.listLabel") }, rows.map(trayRow))
      ]));
    }
    host.replaceChildren.apply(host, kids.filter(Boolean));
    host.querySelectorAll(".t-list .u-dir[data-full]").forEach(fitPath);
  }

  function rowOf(s) {
    var part = (state.board && state.board.unplaced) || {};
    return trayRows(part).filter(function (c) { return c.session === s; })[0] || null;
  }

  // ---- the Place menu: one column of projects, then "Not a project: leave it out"
  function closePlaceMenu(focusBack) {
    var m = document.getElementById("tray-menu");
    if (m) m.remove();
    var from = tray.menuFrom;
    tray.menu = null;
    tray.menuFrom = null;
    if (from && from.isConnected) from.setAttribute("aria-expanded", "false");
    renderTray(state.board, true);
    if (focusBack) {
      var again = from && from.isConnected ? from : document.querySelector("#tray " + attrSel("data-place", focusBack));
      if (again) again.focus({ preventScroll: true });
    }
  }

  function menuKeys(ev) {
    var items = Array.prototype.slice.call(document.querySelectorAll("#tray-menu [role=menuitem]"));
    var i = items.indexOf(document.activeElement);
    var to = null;
    if (ev.key === "ArrowDown") to = (i + 1) % items.length;
    else if (ev.key === "ArrowUp") to = (i - 1 + items.length) % items.length;
    else if (ev.key === "Home") to = 0;
    else if (ev.key === "End") to = items.length - 1;
    else if (ev.key === "Escape") { ev.preventDefault(); ev.stopPropagation(); closePlaceMenu(tray.menu); return; }
    // Round 2, skeptic N5: Tab and Shift+Tab stay inside the open menu (next and previous item, round).
    else if (ev.key === "Tab") to = ev.shiftKey ? (i <= 0 ? items.length - 1 : i - 1) : (i + 1) % items.length;
    if (to === null || !items.length) return;
    ev.preventDefault();
    items.forEach(function (x, k) { x.setAttribute("tabindex", k === to ? "0" : "-1"); });
    items[to].focus();
  }

  function openPlaceMenu(c, btn) {
    if (tray.menu === c.session) { closePlaceMenu(c.session); return; }
    if (tray.menu) closePlaceMenu(null);
    tray.menu = c.session;
    tray.menuFrom = btn;
    btn.setAttribute("aria-expanded", "true");
    var projects = ((state.board && state.board.projects) || []).filter(function (p) { return p.id && !unnamedPlanning(p); });
    var items = projects.map(function (p, i) {
      return el("button", { type: "button", cls: "pj", role: "menuitem", tabindex: i === 0 ? "0" : "-1", "data-place-pick": p.id,
        onclick: function () { trayPlace(c, p); } }, [p.name]);
    });
    var out = el("button", { type: "button", cls: "b-text m-out", role: "menuitem", tabindex: items.length ? "-1" : "0",
      "data-place-out": "", onclick: function () { trayLeave(c); } }, [icon("i-out", "t-out-icon"), Words.t("tray.leaveOut")]);
    var menu = el("div", { cls: "t-menu", id: "tray-menu" }, [
      el("p", { cls: "m-for", id: "tray-menu-h", text: Words.t("tray.putOn") }),
      c.home ? el("p", { cls: "m-dir home", text: Words.t("tray.home") }) : el("p", { cls: "m-dir" }, pathKids(c.path || Words.t("tray.unknown"))),
      // Round 2, skeptic N1: a folder that holds board projects is remembered, but they keep their chats.
      !c.only_chat && c.holds > 0 ? el("p", { cls: "m-holds", id: "tray-menu-holds", text: holdsWords(c.holds) }) : null,
      el("div", { role: "menu", "aria-labelledby": "tray-menu-h", "aria-describedby": !c.only_chat && c.holds > 0 ? "tray-menu-holds" : null,
        onkeydown: menuKeys }, [
        items.length ? el("div", { cls: "m-list", role: "group", "aria-label": Words.t("card.projects") }, items) : null,
        items.length ? el("div", { cls: "m-sep", role: "separator" }) : null,
        out
      ])
    ]);
    var host = document.getElementById("tray");
    host.appendChild(menu);
    var hr = host.getBoundingClientRect(), br = btn.getBoundingClientRect();
    menu.style.top = Math.round(br.top - hr.top) + "px";
    menu.style.right = Math.round(hr.right - br.left + 8) + "px";
    (items[0] || out).focus();
    // The list moving under the open menu closes it; a scroll that brought the row into view before the
    // menu opened (its event arrives late) does not.
    var list = host.querySelector(".t-list"), top = list ? list.scrollTop : 0;
    if (list) list.addEventListener("scroll", function onScroll() {
      if (Math.abs(list.scrollTop - top) < 2) return;
      list.removeEventListener("scroll", onScroll);
      if (tray.menu) closePlaceMenu(null);
    });
  }

  document.addEventListener("pointerdown", function (ev) {
    if (!tray.menu) return;
    var m = document.getElementById("tray-menu");
    if (m && m.contains(ev.target)) return;
    if (tray.menuFrom && tray.menuFrom.contains(ev.target)) return;
    closePlaceMenu(null);
  }, true);

  function trayAfter(s, entry, c) {
    var part = (state.board && state.board.unplaced) || {};
    entry.row = c;
    entry.index = Math.max(0, (part.chats || []).map(function (x) { return x.session; }).indexOf(s));
    tray.done[s] = entry;
    delete tray.failed[s];
    undoClock(entry, function () { trayExpire(s); });
    var m = document.getElementById("tray-menu");
    if (m) m.remove();
    tray.menu = null;
    tray.menuFrom = null;
    renderTray(state.board, true);
    var u = document.querySelector("#tray " + attrSel("data-tray-undo", s));
    if (u) u.focus({ preventScroll: true });
    said(entry.kind === "left" ? Words.t("tray.leftOut")
                               : placedWords(entry).join(" "));
  }
  function trayFailed(s, d) {
    tray.failed[s] = notSaved(d);
    closePlaceMenu(s);
    said(tray.failed[s]);
  }

  function trayPlace(c, p) {
    var s = c.session;
    post("/api/placements", { action: "place", session: s, project: p.id }).then(function (r) {
      if (!r.ok || !r.d || !r.d.ok) return trayFailed(s, r.d);
      trayAfter(s, { kind: "placed", name: p.name, scope: r.d.scope, reason: r.d.reason }, c);
    }).catch(function () { trayFailed(s, null); });
  }
  function trayLeave(c) {
    var s = c.session;
    post("/api/placements", { action: "leave", session: s }).then(function (r) {
      if (!r.ok || !r.d || !r.d.ok) return trayFailed(s, r.d);
      trayAfter(s, { kind: "left" }, c);
    }).catch(function () { trayFailed(s, null); });
  }
  function trayUndo(s) {
    var d = tray.done[s];
    if (!d) return;
    function failed(rd) {
      // Round 2 (critic 7): a refused Undo says so in its row and out loud; the row keeps its Undo.
      if (!tray.done[s]) return;
      d.failed = notSaved(rd);
      renderTray(state.board, true);
      said(d.failed);
    }
    post("/api/placements", { action: "undo", session: s }).then(function (r) {
      if (!r.ok || !r.d || !r.d.ok) return failed(r.d);
      undoStop(d);
      delete tray.done[s];
      tray.back[s] = { row: d.row, index: d.index, until: Date.now() + 15000 };
      tray.open = true;
      renderTray(state.board, true);
      var again = document.querySelector("#tray " + attrSel("data-place", s));
      if (again) again.focus({ preventScroll: true });
      said(Words.t("tray.undone"));
    }).catch(function () { failed(null); });
  }
  // After its 8 s the row fades (200 ms), then the list closes up (200 ms); reduced motion: it just goes.
  function trayExpire(s) {
    var li = document.querySelector("#tray " + attrSel("data-tray-row", s));
    function gone() { tray.busy = false; delete tray.done[s]; renderTray(state.board, true); }
    if (!li || reducedMotion()) { gone(); return; }
    tray.busy = true;
    li.classList.add("t-fade");
    setTimeout(function () {
      li.style.height = li.offsetHeight + "px";
      void li.offsetHeight;
      li.classList.add("t-close");
      li.style.height = "0px";
    }, 200);
    setTimeout(gone, 420);
  }

  // ---- the project panel: "Chats from these folders also come here", with Forget and its Undo
  function placedDay(ts) {
    var d = toDate(ts);
    return d ? Words.t("tray.placedOnDay", { day: Words.date(d, "day-month") }) : Words.t("tray.placed");
  }
  // Round 2 (critic 7): Forget and its Undo say so in their line and out loud when the server refuses.
  function remFail(id, rd) {
    remFailed[id] = notSaved(rd);
    if (state.drawer) renderDrawer(true);
    said(remFailed[id]);
  }
  function forgetFolder(p, f) {
    post("/api/placements", { action: "forget", id: f.id }).then(function (r) {
      if (!r.ok || !r.d || !r.d.ok) return remFail(f.id, r.d);
      delete remFailed[f.id];
      var entry = { pid: p.id, folder: f };
      forgot[f.id] = entry;
      undoClock(entry, function () { delete forgot[f.id]; delete remFailed[f.id]; if (state.drawer) renderDrawer(true); });
      if (state.drawer) renderDrawer(true);
      var u = document.querySelector("#drawer " + attrSel("data-forget-undo", f.id));
      if (u) u.focus({ preventScroll: true });
      said(Words.t("tray.forgotten", { path: pathWords(f) }));
    }).catch(function () { remFail(f.id, null); });
  }
  function unforget(id) {
    var entry = forgot[id];
    if (!entry) return;
    post("/api/placements", { action: "restore", id: id }).then(function (r) {
      if (!r.ok || !r.d || !r.d.ok) return remFail(id, r.d);
      undoStop(entry);
      delete forgot[id];
      delete remFailed[id];
      if (state.drawer) renderDrawer(true);
      said(Words.t("tray.unforgotten", { path: pathWords(entry.folder) }));
    }).catch(function () { remFail(id, null); });
  }
  function placedBlock(p) {
    var list = Array.isArray(p.placed_folders) ? p.placed_folders.slice() : [];
    var shown = {};
    list.forEach(function (f) { shown[f.id] = true; });
    var gone = Object.keys(forgot).filter(function (id) { return forgot[id].pid === p.id && !shown[id]; });
    if (!list.length && !gone.length) return null;
    function failLine(id) {
      return remFailed[id] ? el("p", { cls: "rem-fail", "data-rem-fail": id, text: remFailed[id] }) : null;
    }
    var rows = [];
    list.forEach(function (f) {
      rows.push(el("div", { cls: "rem" }, [pathNode(f, "u-dir"), el("span", { cls: "when", text: placedDay(f.placed_at) }),
        el("button", { type: "button", cls: "b-text", "data-forget": f.id, "aria-label": Words.t("tray.forgetLabel", { path: pathWords(f) }),
          onclick: function () { forgetFolder(p, f); } }, [Words.t("tray.forget")])]), failLine(f.id));
    });
    gone.forEach(function (id) {
      var entry = forgot[id], f = entry.folder;
      var row = el("div", { cls: "rem is-forgotten" }, [pathNode(f, "u-dir"), el("span", { cls: "when", text: Words.t("tray.forgottenShort") }),
        el("button", { type: "button", cls: "b-text", "data-forget-undo": id, "aria-label": Words.t("tray.undoForgetLabel", { path: pathWords(f) }),
          onclick: function () { unforget(id); } }, [icon("i-undo", "t-undo-icon"), Words.t("tray.undo")])]);
      holdWhileInside(row, entry);
      rows.push(row, failLine(id));
    });
    rows = rows.filter(Boolean);
    return el("section", { cls: "placed-block", "data-block": "placed" }, [
      el("h3", { cls: "rem-h", text: Words.t("tray.alsoHere") })
    ].concat(rows, [el("p", { cls: "rem-note", text: Words.t("tray.forgetNote") })]));
  }

  // ---- the id mark (section 5): a tag after the name's last word, or "found by folder name"
  // The hidden words sit right after the name (out of the layout), so the name's own text stays the name.
  var ID_WORDS = Words.t("id.words");
  // A card first matched by its id while the page is open gets one soft glow on its tag (never on the
  // first draw, never again; none under reduced motion).
  var idSeen = {}, idReady = false;
  function markIds(b) {
    ((b && b.projects) || []).forEach(function (p) { if (p && p.own_id === true) idSeen[p.id] = true; });
    idReady = true;
  }
  function nameNode(p, cls) {
    var name = String(p.name || "");
    if (p.own_id === true) {
      var cut = name.lastIndexOf(" ");
      return el("span", { cls: cls }, [cut >= 0 ? name.slice(0, cut + 1) : "",
        el("span", { cls: "id-tail" + (idReady && !idSeen[p.id] ? " id-new" : "") },
          [cut >= 0 ? name.slice(cut + 1) : name, icon("i-tag", "id-mark")])]);
    }
    return el("span", { cls: cls, text: name });
  }
  function idWords(p) { return p.own_id === true ? el("span", { cls: "sr-only", text: ID_WORDS }) : null; }
  function folderNote(p) {
    return p.own_id === false ? el("span", { cls: "id-fb", "data-id-fb": "" }, [icon("i-folder", "id-fb-icon"), Words.t("id.byFolder")]) : null;
  }

  function render(b) {
    state.board = b;
    b.projects = b.projects || [];
    keepFocus(document.querySelector(".paper"), function () { renderBoard(b); });
    if (state.drawer && !document.getElementById("drawer").hidden) renderDrawer(true);
    updateMap(b);
    // M7 Step 4b.1 (item G): a cold load of "#project=<id>&agent=<role>" opens it, once
    if (!state.projectAddrDone) { state.projectAddrDone = true; if (!onDesignAddress()) onProjectAddress(); }
  }

  function renderBoard(b) {
    renderUpdating(b);
    renderAwayLine(b);
    renderRoomLine(b);
    // M7 Step 12 (look 6): the needs-you strip (with the projects.yaml chip), the cards, the folds, the key
    renderNeeds(b);
    renderLater(b);
    renderSchedule(b);
    renderTray(b);
    renderKey();
    renderProjects(b);
    renderToday(b);
    renderTomorrow(b);
    renderMilestones(b);
    fill("last2days", activityList((b.timeline || {}).last_2_days, true) || [empty(Words.t("hist.nothing2days"))]);
    fill("lastweek", activityList((b.timeline || {}).last_week, true) || [empty(Words.t("hist.nothingWeek"))]);
    renderWeek(b);
    renderPlannerDetail(b);
    renderSummary(b);
    renderRoster(b);
    renderHealth(b);
    announce(b);
    markIds(b);
    paintBars();
    placeGauges();
    var board = document.getElementById("board");
    board.setAttribute("aria-busy", "false");
    // The first-paint rise plays once; after it, live updates never animate.
    if (board.hasAttribute("data-intro") && !state.introTimer) {
      state.introTimer = setTimeout(function () { board.removeAttribute("data-intro"); }, 900);
    }
  }

  COS.render = render;

  // M7 Step 12 part B round 8: the board restarted on new code. The first board this page gets names the code it
  // loaded with; a later one with another code_version reloads the page ONCE for that version (kept in
  // sessionStorage, so a page that comes back to the same version never reloads again: never a loop; no storage,
  // no reload). Push: the version rides the pushed board updates, no timer. True when the page reloads.
  function checkCode(b) {
    var code = b && typeof b.code_version === "string" ? b.code_version : null;
    if (!code || code === state.code) return false;
    if (!state.code) { state.code = code; return false; }
    var done = null;
    try { done = window.sessionStorage.getItem("cos-reloaded-for"); } catch (e) { done = code; }
    state.code = code;
    if (done === code) return false;
    try { window.sessionStorage.setItem("cos-reloaded-for", code); } catch (e) { return false; }
    location.reload();
    return true;
  }

  function load() {
    return fetch("/api/board", { cache: "no-store" })
      .then(function (r) { return r.json(); })
      .then(function (b) { if (!checkCode(b)) render(b); })
      .catch(function () { /* the event stream will retry */ });
  }

  function connect() {
    if (!window.EventSource) return;
    var es = new EventSource("/events");
    var onBoard = function (ev) {
      state.link = "live";
      try {
        var b = JSON.parse(ev.data);
        if (!checkCode(b)) render(b);
      } catch (e) { /* keep the last good board */ }
    };
    es.addEventListener("hello", onBoard);
    es.addEventListener("board", onBoard);
    es.addEventListener("heartbeat", function () { state.link = "live"; });
    es.onerror = function () {
      state.link = "reconnecting";
      if (state.board) { renderHealth(state.board); announce(state.board); }
    };
  }

  // ------------------------------------------------------------ theme switch

  // The server writes a saved choice into <html data-theme>, so the first paint has it. No
  // attribute: the CSS follows the system. A click sets or removes the attribute, then saves.
  var themeMedia = window.matchMedia ? window.matchMedia("(prefers-color-scheme: dark)") : null;
  var themeAnim = null;

  function themeChoice() {
    var t = document.documentElement.getAttribute("data-theme");
    return t === "light" || t === "dark" ? t : "system";
  }

  function markTheme(choice) {
    document.querySelectorAll("#theme-switch [role=radio]").forEach(function (b) {
      var on = b.getAttribute("data-theme-set") === choice;
      b.setAttribute("aria-checked", on ? "true" : "false");
      b.setAttribute("tabindex", on ? "0" : "-1");
    });
  }

  function animateTheme() {
    var root = document.documentElement;
    root.classList.add("theme-anim");
    if (themeAnim) clearTimeout(themeAnim);
    themeAnim = setTimeout(function () { root.classList.remove("theme-anim"); themeAnim = null; }, 260);
  }

  function setTheme(choice) {
    if (choice === themeChoice()) { markTheme(choice); return; }
    animateTheme();
    if (choice === "system") document.documentElement.removeAttribute("data-theme");
    else document.documentElement.setAttribute("data-theme", choice);
    markTheme(choice);
    saveTheme(choice);
  }

  // The token changes when the server restarts; a page left open then gets 403. Read the
  // fresh token from the page once and retry. If it still fails, the choice holds for this
  // page and one quiet line says so (no banner).
  function freshToken() {
    return fetch("/", { cache: "no-store" })
      .then(function (r) { return r.text(); })
      .then(function (html) {
        var doc = new DOMParser().parseFromString(html, "text/html");
        var meta = doc.querySelector('meta[name="cos-token"]');
        var t = meta ? meta.getAttribute("content") : "";
        if (!t) throw new Error("no token");
        document.querySelector('meta[name="cos-token"]').setAttribute("content", t);
      });
  }

  function saveTheme(choice) {
    var note = document.getElementById("theme-note");
    function done(res) {
      if (themeChoice() !== choice) return;            // a newer click took over
      note.hidden = !!(res && res.ok);
    }
    post("/api/prefs", { theme: choice })
      .then(function (res) {
        if (res.ok) return res;
        return freshToken().then(function () { return post("/api/prefs", { theme: choice }); });
      })
      .then(done)
      .catch(function () { done(null); });
  }

  // Arrow keys move the choice inside a switch (the theme's and the language's), as radios do.
  function switchKeys(group, attr, pick) {
    return function (ev) {
      var t = ev.target;
      if (!t || t.getAttribute("role") !== "radio") return;
      var radios = Array.prototype.slice.call(document.querySelectorAll(group + " [role=radio]"));
      var i = radios.indexOf(t);
      var j = ev.key === "ArrowRight" || ev.key === "ArrowDown" ? (i + 1) % radios.length
        : ev.key === "ArrowLeft" || ev.key === "ArrowUp" ? (i - 1 + radios.length) % radios.length : -1;
      if (j < 0) return;
      ev.preventDefault();
      pick(radios[j].getAttribute(attr));
      radios[j].focus();
    };
  }

  markTheme(themeChoice());
  document.querySelectorAll("#theme-switch [role=radio]").forEach(function (b) {
    b.addEventListener("click", function () { setTheme(b.getAttribute("data-theme-set")); });
  });
  document.getElementById("theme-switch").addEventListener("keydown", switchKeys("#theme-switch", "data-theme-set", setTheme));
  if (themeMedia && themeMedia.addEventListener) {
    themeMedia.addEventListener("change", function () {
      if (themeChoice() === "system") { animateTheme(); markTheme("system"); }
    });
  }

  // ------------------------------------------------------------ language switch (Step 13a)

  // The server serves the page and /words.js in one language (saved, else the browser's) and checks its
  // radio. A click marks the new one at once and saves it; saved: the page loads again in that language
  // (every word comes from the new /words.js). Not saved: the radio goes back and one quiet line says so.
  var langWant = Words.lang;
  var langSent = false;          // a save went out from this page: going back to its language saves too

  function markLang(choice) {
    document.querySelectorAll("#lang-switch [role=radio]").forEach(function (b) {
      var on = b.getAttribute("data-lang-set") === choice;
      b.setAttribute("aria-checked", on ? "true" : "false");
      b.setAttribute("tabindex", on ? "0" : "-1");
    });
  }

  function setLang(choice) {
    if (choice !== "en" && choice !== "pt") return;
    langWant = choice;
    markLang(choice);
    document.getElementById("lang-note").hidden = true;
    if (choice === Words.lang && !langSent) return;
    langSent = true;
    function done(res) {
      if (langWant !== choice) return;                 // a newer click took over
      if (res && res.ok) { if (choice !== Words.lang) location.reload(); return; }
      langWant = Words.lang;
      markLang(Words.lang);
      document.getElementById("lang-note").hidden = false;
    }
    post("/api/prefs", { lang: choice })
      .then(function (res) {
        if (res.ok) return res;
        return freshToken().then(function () { return post("/api/prefs", { lang: choice }); });
      })
      .then(done)
      .catch(function () { done(null); });
  }

  markLang(Words.lang);
  document.querySelectorAll("#lang-switch [role=radio]").forEach(function (b) {
    b.addEventListener("click", function () { setLang(b.getAttribute("data-lang-set")); });
  });
  document.getElementById("lang-switch").addEventListener("keydown", switchKeys("#lang-switch", "data-lang-set", setLang));

  // ------------------------------------------------------------ saved prefs (the folded sets)

  function loadPrefs() {
    return fetch("/api/prefs", { cache: "no-store" })
      .then(function (r) { return r.json(); })
      .then(function (p) {
        state.prefsFolds = p.folds || {};
        if (window.CrewFullMap && window.CrewFullMap.isOpen()) {
          window.CrewFullMap.setFolded(state.prefsFolds[window.CrewFullMap.pid()] || []);
        }
      })
      .catch(function () { /* every set stays open */ });
  }

  // M7 Step 8.4: the whole away line opens History (M7 Step 12: the More row left home; this line is History's
  // one way in) (the button inside it gives the keyboard and the name).
  document.getElementById("away-line").addEventListener("click", function () {
    openDrawer({ mode: "page", tab: "history" }, document.getElementById("away-button"));
  });
  document.getElementById("drawer-close").addEventListener("click", closeDrawer);
  document.getElementById("drawer-backdrop").addEventListener("click", closeDrawer);
  document.getElementById("drawer-tabs").addEventListener("keydown", tabKeys);
  document.addEventListener("keydown", function (ev) {
    // The full map window has its own keys (Escape, Tab) while it is open.
    if (window.CrewFullMap && window.CrewFullMap.isOpen()) return;
    // M7 Step 8.3 round 2: so has the design view (Escape in page/design.js). The map and the drawer under
    // it are inert, so the view holds the only controls Tab can reach: the browser's own Tab order is the
    // right one, and the drawer's trap (which sent every Tab to an inert button) stays out of it.
    if (window.CrewDesign && window.CrewDesign.isOpen()) return;
    if (ev.key === "Escape") {
      // An open agent box closes first; the next Escape closes the drawer.
      var drawer = document.getElementById("drawer");
      if (state.teamBox && document.getElementById("team-box") && !drawer.hidden && !drawer.hasAttribute("data-closing")) {
        ev.preventDefault();
        closeTeamBox(true);
        return;
      }
      // M7 Step 12 part D: a done step picked in the List goes back to now first; the next Escape closes the drawer
      var back = !drawer.hidden && !drawer.hasAttribute("data-closing") ? document.querySelector("#split-map:not([hidden]) #split-list:not([hidden]) [data-step-back]") : null;
      if (back) {
        ev.preventDefault();
        back.click();
        return;
      }
      closeDrawer();
    }
    trapTab(ev);
  });
  window.addEventListener("resize", function () {
    tickClock();
    // M7 Step 4b.1 (item G): the split map or the strip, re-fitted
    if (state.drawer && state.drawer.mode === "project" && state.board && !document.getElementById("drawer").hidden) {
      var pp = projectOf(state.drawer.pid);
      if (pp) drawSplit(pp, state.board);
      // M7 Step 12: the panel beside the map and the drawer alone differ (the Team block, the chosen box), so
      // crossing the split width draws the panel again
      if (pp && state.drawerWide !== splitWide()) renderDrawer(true);
    }
    if (window.CrewFullMap) window.CrewFullMap.resize();
    // M7 Step 8.3: the design view is for the split view's width; narrower, it closes and keeps the drawing
    if (window.CrewDesign && window.CrewDesign.isOpen()) { if (splitWide()) window.CrewDesign.resize(); else leaveDesign(); }
    // The team map turns into a list at phone width and back; otherwise drawLines redraws the
    // lines, or tries the map again when the list was only there for lack of room.
    var d = state.drawer;
    var map = document.querySelector("#drawer-project [data-team-map]");
    if (d && d.mode === "project" && map && !document.getElementById("drawer").hidden) {
      if (map.__narrow !== narrow()) renderDrawer(true);
      else drawLines(map);
    }
  });

  tickClock();
  setInterval(tickClock, 1000);
  // The gauge's words are measured: place them again once the page's fonts have loaded.
  if (document.fonts && document.fonts.ready) document.fonts.ready.then(placeGauges);
  loadPrefs();
  window.addEventListener("popstate", onMapAddress);
  window.addEventListener("hashchange", onMapAddress);
  window.addEventListener("hashchange", onDesignAddress);
  if (mapHash()) showMap(mapHash(), null);          // a link to #map=<id> opens the window
  load().then(connect);
})();
