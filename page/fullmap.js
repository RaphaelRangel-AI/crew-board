/* Crew Board: the full map window of one project's team (M7 Step 3c,
   docs/M7-STEP3C-DESIGN.md; the approved look is data/design-refs/m7-organograma/ Style A with
   the side list, the new parts are data/design-refs/m7-step3c/fullmap-3c.html).
   The org chart on the left, laid out automatically; every agent as a list on the right; the
   agent box over the chart (a bottom sheet on a phone). Big teams: folded sets (never folded by
   default), search, zoom and pan, the list filter. Motion is driven by state flags only.
   The page (app.js) builds the model and opens the window: CrewFullMap.open(model, opts).
   All text goes in through textContent, never innerHTML. Model names come from the server
   (server/model_names.screen_name); this file never makes one up. */
(function () {
  "use strict";

  var FM = (window.CrewFullMap = {});
  // quiet (round 2, R4): an agent from the live feed that is neither running nor ended, the
  // word Who is awake uses; grey, a half-filled circle.
  // unused (M7 Step 4a): a role in the team file that the current step does not use; a grey
  // box in its usual place, counted last, never animated (docs/M7-STEP4A-DESIGN.md section 2).
  // stopped (M7 Step 4b): a run that ended with no stop line; the box never says why (that is in its
  // runs). a.word, when the page gives one, is the node's own word ("waiting: permission").
  // paused (M7 Step 4b.2.1, 2026-11-04): a box not running while the work is paused on purpose; grey,
  // the pause glyph, no glow. The page's a.word carries the paused words of the other states ("working,
  // paused after this run", "your turn") and a.paused ("after-run", "1") marks the box.
  // round 2 (build note 12 and 12b, the owner's final words 2026-11-07): "waiting on you" and "your turn" leave
  // the map. needs = the filled bubble (a permission: "needs approval"; a question: "question for you"; the
  // page's a.word says which, the fallback here is the permission word); turn = the hollow bubble, a chat
  // that ended its turn and is open ("your reply"), counted on its own, never inside needs.
  // failed (M7 Step 8.2): only in a replay, a reviewer's run that sent the work back at that moment; the red
  // cross and the word, never a live state.
  // Step 13d: the words are page/words.json's, in the page's language.
  var WORD = { work: Words.t("state.working"), needs: Words.t("state.needsApproval"), turn: Words.t("state.yourReply"),
               done: Words.t("state.ended"), failed: Words.t("rp.wFailed"), stopped: Words.t("state.stopped"),
               paused: Words.t("fm.paused"), quiet: Words.t("state.quiet"), idle: Words.t("state.notStarted"), unused: Words.t("team.unused") };
  var ORDER = ["needs", "turn", "work", "done", "failed", "stopped", "paused", "quiet", "idle", "unused"];
  // "2 finished", "1 needs approval": a state's word with its count, in the page's language (Portuguese agrees
  // the word with the count).
  function stateCount(k, n) {
    if (k === "needs") return Words.tn("fm.cNeeds", n);
    if (k === "turn") return Words.tn("fm.cTurn", n);
    if (k === "work") return Words.t("count.working", { n: n });
    if (k === "done") return Words.tn("count.finished", n);
    if (k === "failed") return Words.tn("fm.cFailed", n);
    if (k === "stopped") return Words.tn("count.stopped", n);
    if (k === "paused") return Words.tn("fm.cPaused", n);
    if (k === "quiet") return Words.tn("count.quiet", n);
    if (k === "idle") return Words.tn("count.notStarted", n);
    return Words.t("count.unused", { n: n });
  }
  // The count row's phrases per kind (12b) are Words.waitCount (page/lang.js); "nothing needs you" when all are 0.
  var NONE_NEEDS = Words.t("count.none");
  var BIG = 12, SETMIN = 4;
  // Chart px at 100% (M7 Step 4b.2.1, docs/M7-STEP4B2-1-BUILD-NOTE.md section 3): the compact box, 140 x 96
  // since M7 Step 8 round 2 (docs/M7-STEP8-DESIGN.md section 8.1: an 18 px marks row under the bar), 20 between columns, 24 between rows
  // (32 until 2026-11-18), 44 between frames, the frame's sides and bottom 16, the frame top
  // to the first box = label height + 18, the gutter under the owner's row 56 (their lines fan out
  // there), at most 15 agents in a frame (a bigger group splits into parts), staff rows of 4.
  var G = { colW: 140, boxH: 96, gap: 20, gGut: 24, blockGap: 44, pad: 24, ownerBoxW: 150, indent: [0, 42, 58, 74],
            gStack: 14, stackGap: 12, side: 16, bottom: 16, labelGap: 18, y0: 8, topGut: 56, groupMax: 15, staffRow: 4,
            helperGap: 32 };              // M7 Step 9c (C): helpers stacked 32 px apart in their lane
  // The router's grid (section 6): 6 px cells, boxes blocked with 5 px clear.
  var CELL = 6, CLEAR = 5;
  // Short words on the map box only (section 1, the owner's yes Q4); the list, the open box and the label
  // keep the full words. Step 13b (S1): each pair is two keys of page/words.json, the full words and their
  // box form, never the shown text, so the box shortens the full words of the language on screen.
  var BOX_WORDS = {};
  [[Words.t("state.pausedAfterRun"), Words.t("box.pausedAfterRun")], [Words.t("bg.tests"), Words.t("box.tests")],
   [Words.t("bg.command"), Words.t("box.command")],
   // round 2 (12b): the three "your move" phrases shorten to the box words (measured: 83, 90, 55 px)
   [Words.t("state.blocked"), Words.t("state.needsApproval")], [Words.t("state.question"), Words.t("state.questionChip")],
   [Words.t("state.waiting"), Words.t("state.yourReply")]].forEach(function (p) { BOX_WORDS[p[0]] = p[1]; });
  // M7 Step 4b.2 round 3 (2026-11-03): on a side of the full map that fits the frame the chart
  // may be dragged as far as you like, but this many px of it (on that side) always stay inside the frame,
  // so it is never lost. The one number to change for a looser or a tighter limit.
  var KEEP_IN = 64;
  // Round 2 (d): the last layout result of every chart (the full map's, the split view's, the strip's), so
  // the line check can run on a regular map too (FM.probeStill); held weakly, so a chart taken off the
  // page keeps nothing alive.
  var RES = typeof window.WeakMap === "function" ? new window.WeakMap() : null;
  var S = null;                 // the open window's state, null when closed
  // M7 Step 4b.2 round 4: pressLive is true while a press on the full map's frame is down (a drag may
  // follow), and no text selection may start anywhere then; viaPointer is true when the last press or
  // wheel was on the frame and no key came after it, so a focus the pointer gave never moves the map.
  var pressLive = false, viaPointer = false, keyTop = null;
  var CTX = null;              // M7 Step 4b.1: the team an embedded map or row list is drawn for

  // ------------------------------------------------------------ helpers

  function el(tag, attrs, kids) {
    var n = document.createElement(tag);
    if (attrs) {
      Object.keys(attrs).forEach(function (k) {
        var v = attrs[k];
        if (v === null || v === undefined || v === false) return;
        if (k === "text") n.textContent = v;
        else if (k === "cls") n.className = v;
        else n.setAttribute(k, v === true ? "" : v);
      });
    }
    (kids || []).forEach(function (c) {
      if (c === null || c === undefined || c === false) return;
      n.appendChild(typeof c === "string" ? document.createTextNode(c) : c);
    });
    return n;
  }
  // The SVG namespace, taken from the page's own sprite (no address written here).
  function svgNS() { return document.querySelector("svg.sprite").namespaceURI; }
  function sv(tag, attrs) {
    var n = document.createElementNS(svgNS(), tag);
    Object.keys(attrs || {}).forEach(function (k) { n.setAttribute(k, attrs[k]); });
    return n;
  }
  // M7 Step 8.1 (docs/M7-STEP8.1-DESIGN.md section 5): under the title, the id tag with its words, or
  // "found by folder name"; nothing when the board does not say (an older server).
  function idLine(model) {
    if (model.ownId === true) return el("p", { cls: "fm-idw" }, [ic("i-tag"), Words.t("fm.ownId")]);
    if (model.ownId === false) return el("p", { cls: "fm-idw" }, [ic("i-folder"), Words.t("id.byFolder")]);
    return null;
  }

  function ic(name) {
    var s = sv("svg", { "class": "ic", viewBox: "0 0 20 20", "aria-hidden": "true", focusable: "false" });
    s.appendChild(sv("use", { href: "#" + name }));
    return s;
  }
  // A status icon. live: the waiting triangle may send its ring (only on chart nodes in view).
  function stIcon(st, live) {
    var s = sv("svg", { viewBox: "0 0 14 14", "aria-hidden": "true", focusable: "false" });
    s.appendChild(sv("use", { href: "#s-" + st }));
    var w = el("span", { cls: "st st-" + st + (live ? " st-live" : ""), "aria-hidden": "true" });
    w.appendChild(s);
    return w;
  }
  // M7 Step 8.2: a replay moment's glyph (start, handoff, done, failed, needs, passed), one sprite symbol each
  function rpGlyph(kind) {
    var s = sv("svg", { "class": "rp-g", viewBox: "0 0 12 12", "aria-hidden": "true", focusable: "false" });
    s.appendChild(sv("use", { href: "#r-" + kind }));
    return s;
  }
  FM.rpGlyph = rpGlyph;
  function stSvg(name) {
    var s = sv("svg", { viewBox: "0 0 14 14", "aria-hidden": "true", focusable: "false" });
    s.appendChild(sv("use", { href: "#s-" + name }));
    return s;
  }
  function phoneWidth() { return window.matchMedia("(max-width: 767px)").matches; }
  // round 2 (touch rule): a touch screen has a coarse pointer; a box must be at least 44 px tall to tap.
  function coarsePointer() { return !!(window.matchMedia && window.matchMedia("(pointer: coarse)").matches); }
  var TAP_MIN = 44;
  // M7 Step 8 round 2 (section 8.1): the touch open zoom keeps its value from the 72 px box (44 / 72), held
  // on its own, never from G.boxH: the taller box opens 59 px tall there
  var OPEN_TAP_Z = 44 / 72;
  // A role said for a count (Step 13d, designer CLASH 3): English adds "s" ("builders"), Portuguese keeps the
  // role and its sentence puts the count in brackets ("construtor (5)"); a type word in the page's language.
  function plural(role, n) { var r = Words.roleOf(role); return /s$/.test(r) ? r : Words.tn("fm.roleMany", n, { role: r }); }
  function q(v) { return String(v).replace(/\\/g, "\\\\").replace(/"/g, "\\\""); }
  // M7 Step 9b round 2 (S6): the owner's name as setup saved it (page/app.js ownerName, the one rule), "You"
  // with none; "owner" stays the data id of the top of the map
  function ownerName() { return window.COS && window.COS.ownerName ? window.COS.ownerName() : Words.t("owner.you"); }
  // A name as shown (Step 13d): a name that is exactly a role type word in the page's language (Words.role)
  function nameOf(id) {
    if (id === "owner") return ownerName();
    var a = (CTX && CTX.by[id]) || (S && S.team.by[id]);
    return a ? Words.role(a.name) : String(id || "");
  }
  function sameModel(a, b) { return JSON.stringify(a) === JSON.stringify(b); }

  // ------------------------------------------------------------ the team, derived

  function derive(model) {
    var t = { agents: (model.agents || []).slice(), by: {}, kids: { owner: [] }, title2: {}, live: model.live || { hand: [], rev: [] },
              helpers: [] };
    t.agents.forEach(function (a) {
      a.reviews = a.reviews || []; a.hands = a.hands || [];
      a.role = typeWord(a.role);             // M7 Step 4b.1 (item D): "overseer" reads "supervisor"
      if (!WORD[a.st]) a.st = "quiet";
      if (a.st === "idle" && +a.steps > 0) a.st = "quiet";     // steps above 0 never read "not started"
      t.by[a.id] = a; t.kids[a.id] = [];
    });
    t.agents.forEach(function (a) {
      var up = t.by[a.up] || a.up === "owner" ? a.up : "owner";
      a.up = up;
      // M7 Step 9c (C): an outside helper is never in the team's tree: it sits in the Helpers lane
      if (a.helper) { t.helpers.push(a.id); return; }
      (t.kids[up] = t.kids[up] || []).push(a.id);
    });
    (model.groups || []).forEach(function (g) { if (g && g.supervisor) t.title2[g.supervisor] = g.title || ""; });
    t.sets = foldSets(t);
    return t;
  }

  function descendants(team, id, out) {
    (team.kids[id] || []).forEach(function (k) { out.push(k); descendants(team, k, out); });
    return out;
  }

  // In a team of more than 12 agents, 4 or more agents with the same role under the same parent
  // form a set; the agents that review it fold with it. Agents under the owner never fold.
  function foldSets(team) {
    var sets = {};
    if (team.agents.length <= BIG) return sets;
    Object.keys(team.kids).forEach(function (p) {
      if (p === "owner") return;
      var byRole = {};
      team.kids[p].forEach(function (id) { var r = team.by[id].role; (byRole[r] = byRole[r] || []).push(id); });
      Object.keys(byRole).forEach(function (role) {
        var ids = byRole[role];
        if (ids.length < SETMIN) return;
        var inSet = {};
        ids.forEach(function (i) { inSet[i] = 1; });
        var revs = team.kids[p].filter(function (id) {
          return !inSet[id] && team.by[id].reviews.some(function (r) { return inSet[r]; });
        });
        var revRole = revs.length && revs.every(function (r) { return team.by[r].role === team.by[revs[0]].role; })
          ? team.by[revs[0]].role : null;
        if (revRole && byRole[revRole] && byRole[revRole].length >= SETMIN && sets[p + ":" + revRole]) return;
        sets[p + ":" + role] = { key: p + ":" + role, parent: p, role: role, ids: ids, revs: revRole ? revs : [], revRole: revRole };
      });
    });
    Object.keys(sets).forEach(function (k) {
      var s = sets[k];
      if (s && s.revRole && sets[s.parent + ":" + s.revRole]) delete sets[s.parent + ":" + s.revRole];
    });
    return sets;
  }

  function setOfAgent(team, id) {
    var key = null;
    Object.keys(team.sets).forEach(function (k) {
      var s = team.sets[k];
      s.ids.concat(s.revs).forEach(function (m) { if (descendants(team, m, [m]).indexOf(id) >= 0) key = k; });
    });
    return key;
  }

  function counts(team, ids) {
    // 4b.2.1: one count per state in ORDER (so a state added there, "paused", is counted too)
    var c = {};
    ORDER.forEach(function (k) { c[k] = 0; });
    ids.forEach(function (id) { var a = team.by[id]; if (a && c.hasOwnProperty(a.st)) c[a.st]++; });
    return c;
  }
  // M7 Step 9c round 5 (S1, S2): what the status counts take, the head's and the List tabs' alike: every box
  // but an outside helper, which counts only while it needs you (needs approval, your reply); a watching
  // helper is never "working"
  function asks(a) { return a.st === "needs" || a.st === "turn"; }
  function countIds(team) {
    return team.agents.filter(function (a) { return !a.helper || asks(a); }).map(function (a) { return a.id; });
  }

  // ------------------------------------------------------------ the small work bar (section 11)

  function steps(n) { return Words.tn("run.steps", n); }

  // M7 Step 4b, section 14a: the bar from the live feed. a.bar4: {value, kind ("phases" or
  // "steps"), done, total, steps, usual}; value null means no number is known (the tally).
  function bar4Info(a) {
    var b4 = a.bar4;
    if (!b4 || b4.value === null || b4.value === undefined || a.st === "idle" || a.st === "unused") return null;
    if (a.st === "done") return { kind: "pct", fill: 100, aria: Words.t("fm.pctFinished") };
    var v = Math.max(0, Math.min(99, Math.round(+b4.value || 0)));
    // M7 Step 8.7: waiting on work that counts its own progress (the run wrapper): "120 of 900 done"
    if (b4.kind === "work" && b4.total) {
      var wc = Words.t("fm.of", { done: b4.done, total: b4.total });
      return { kind: "pct", fill: v, num: wc, long: Words.t("fm.doneTag"), short: "", aria: Words.t("fm.ofDone", { done: b4.done, total: b4.total }) };
    }
    var ph = b4.kind === "phases" && b4.total ? Words.t("fm.ofPhases", { done: b4.done, total: b4.total }) : "";
    // M7 Step 4b.2 (item C, the owner's yes): past its usual step count the bar drops the percent (no stuck
    // "99%") and says the count: "383 steps, past the usual 104"; the fill stays; a stopped run says so too
    var past = pastUsual(b4);
    if (!ph && past) {
      var pu = Math.round(b4.usual), pw = a.st === "stopped" ? Words.t("fm.pastStopped", { past: past }) : past;
      return { kind: "pct", fill: v, num: steps(b4.steps || 0),
               long: a.st === "stopped" ? Words.t("fm.pastTagStopped", { u: pu }) : Words.t("fm.pastTag", { u: pu }), short: "",
               aria: pw };
    }
    var words;
    if (a.st === "stopped") words = ph ? Words.t("fm.stoppedAt", { ph: ph }) : WORD.stopped;
    else if (ph) words = v === 99 && b4.done === b4.total ? Words.t("fm.estPhFinishing", { ph: ph }) : Words.t("fm.estPh", { ph: ph });
    // round 4 (item 3): never "215 of about 169"; past the usual count the bar says so above (4b.2, item C)
    else if (v >= 99) words = Words.t("fm.estMore");
    else words = Words.t("fm.estSteps", { s: b4.steps || 0, u: Math.round(b4.usual || 0) });
    // round 3 (16b): a stopped run's held bar is still an estimate ("1% est")
    return { kind: "pct", fill: v, num: v + "%", long: ", " + words, short: " " + Words.t("bar.est"),
             aria: Words.t("fm.pctWords", { pct: v, words: words }) };
  }

  // M7 Step 4b.2 (item C): "383 steps, past the usual 104" when a run of the steps kind has passed its
  // role's usual step count (the median of its finished runs here), else "". b4: {kind, steps, usual}.
  function pastUsual(b4) {
    if (!b4 || b4.kind === "phases" || !b4.usual) return "";
    var u = Math.round(b4.usual), n = b4.steps || 0;
    return n > u ? Words.tn("run.pastUsual", n, { u: u }) : "";
  }

  function barInfo(a) {
    // M7 Step 8.2: in a replay a box working at that moment has no honest number (the history keeps no
    // past bar), so its bar is empty and says so; a run that sent the work back had finished its run
    if (a.rbar) return { kind: "empty", fill: 0, short: "", long: a.rbar, aria: a.rbar };
    if (a.st === "failed") return { kind: "pct", fill: 100, aria: Words.t("fm.pctSentBack") };
    var b4 = bar4Info(a);
    if (b4) return b4;
    if (a.st === "quiet" || a.st === "stopped") {
      var q = Math.max(0, Math.round(+a.steps || 0));
      return { kind: "steps", fill: 0, short: steps(q), long: steps(q), tag: ", " + WORD[a.st], aria: Words.tn("fm.stepsSoFarSt", q, { st: WORD[a.st] }) };
    }
    // 9c (E): a loop box waiting in a new round: an empty well, no percent
    if (a.roundWait) return { kind: "empty", fill: 0, short: "", long: Words.t("fm.roundNotYet", { n: a.roundWait }), aria: Words.t("fm.roundNotYet", { n: a.roundWait }) };
    if (a.st === "idle") return { kind: "empty", fill: 0, short: "", long: Words.t("fm.noWorkYet"), aria: Words.t("fm.noWorkYet") };
    if (a.st === "done") return { kind: "pct", fill: 100, aria: Words.t("fm.pctFinished") };
    if (!a.hist) {
      var n = Math.max(0, Math.round(+a.steps || 0));
      // M7 Step 4b.1 round 3 (item 5, the owner's yes): a main session never finishes, so it never has a
      // usual total: its bar reads "N steps so far", never "no history yet"
      if (a.main) return { kind: "steps", fill: 0, short: steps(n), long: Words.tn("run.stepsSoFar", n), tag: Words.t("fm.soFarTag"), aria: Words.tn("run.stepsSoFar", n) };
      return { kind: "steps", fill: 0, short: steps(n), long: Words.tn("fm.stepsNoHist", n), tag: Words.t("fm.noHistTag"),
               aria: Words.tn("fm.stepsNoHistAria", n) };
    }
    var p = Math.max(0, Math.min(100, Math.round(+a.pct || 0)));
    return { kind: "pct", fill: p, num: p + "%", aria: Words.t("fm.pctEst", { pct: p }) };
  }

  function bar(a, size) {
    var b = barInfo(a), full = size !== "node";
    var text = null;
    if (b.kind === "pct" && a.st !== "done" && a.st !== "failed") {
      var tag = full ? (b.long || ", " + Words.t("bar.estimate")) : (b.short !== undefined ? b.short : " " + Words.t("bar.est"));
      text = [el("b", { text: b.num }), tag ? el("span", { cls: "wb-tag", text: tag }) : null];
    } else if (b.kind === "pct") {
      text = [el("b", { text: "100%" })];
    } else if (b.kind === "steps") {
      // M7 Step 4b: the count in bold, the tag after it in the list and the box
      text = [el("b", { text: b.short }), full && b.tag ? el("span", { cls: "wb-tag", text: b.tag }) : null];
    } else if (full) {
      text = [b.long];
    }
    var fill = null;
    if (b.fill) { fill = el("i"); fill.style.width = b.fill + "%"; }
    var track = el("span", { cls: "wb-track" }, [fill]);
    // No history (section 8): no track is shown (no finish line is known), a tally instead.
    var tally = b.kind === "steps" ? el("span", { cls: "wb-tally", "aria-hidden": "true" }, [stSvg("steps")]) : null;
    return el("span", { cls: "wb", "data-state": a.st, "data-kind": b.kind, role: "img", "aria-label": Words.t("fm.workDone", { bar: b.aria }) },
              [tally, track, text ? el("span", { cls: "wb-text", "aria-hidden": "true" }, text) : null]);
  }

  // ------------------------------------------------------------ the model name

  // The run's name; before any run, the planned name and the word "planned".
  // Step 13d (designer CLASH 2): "none" says no model was recorded, so no code reads the shown words. Round 4b (B2,
  // N1): the server's own kind "none" ("model not recorded", server/model_names.py) is that case too, said from the list.
  function modelOf(a) {
    if (a.ran) {
      var none = !a.runName || a.runKind === "none";
      return { name: none ? Words.t("model.notRecorded") : a.runName, kind: a.runKind || "none", planned: false, none: none };
    }
    if (a.planName) return { name: a.planName, kind: a.planKind || "named", planned: true, none: false };
    return { name: Words.t("model.notRecorded"), kind: "none", planned: false, none: true };
  }
  function modelWords(a) { var m = modelOf(a); return m.planned ? Words.t("fm.modelPlanned", { model: m.name }) : m.name; }
  // 9c (E): in the List a run on another model than planned reads "planned Sonnet 5.5, ran Opus 5.5" (a.swap)
  function modelSpan(a) {
    var m = modelOf(a);
    if (a.swap) return el("span", { cls: "m-name", "data-swap": "" }, [swapSvg(), el("span", { "data-model-kind": m.kind, text: a.swap })]);
    return el("span", { cls: "m-name" }, [el("span", { "data-model-kind": m.kind, text: m.name }), m.planned ? Words.t("fm.plannedTail") : null]);
  }
  // 9c (E): the 12 px swap mark (--ink-2), drawn from the page's sprite
  function swapSvg() {
    var s = sv("svg", { "class": "swap", width: "12", height: "12", viewBox: "0 0 12 12", "aria-hidden": "true", focusable: "false" });
    s.appendChild(sv("use", { href: "#i-swap" }));
    return s;
  }

  // ------------------------------------------------------------ nodes

  function cap1(t) { return t ? t.charAt(0).toUpperCase() + t.slice(1) : ""; }

  // The step flag's line on a chat's box (M7 Step 4a): the warning icon and the words.
  function flagLine(text, kind) {
    return el("span", { cls: "n-flag", "data-kind": kind || null }, [ic(kind === "alarm" ? "i-alarm" : "i-warning"), el("span", { text: text })]);
  }
  // M7 Step 4b: the node's word ("waiting: permission"), and its flags (warn amber, alarm crimson).
  function stWord(a) { return (a.word || WORD[a.st]) + runsWords(a); }
  function flagKind(a) {
    var f = a.flags || [];
    if (f.length) return f.some(function (x) { return x.kind === "alarm"; }) ? "alarm" : "warn";
    return a.flag ? "step" : null;
  }

  // "working, 2 runs": two runs of one role at once are one box (M7 Step 4a, 2026-10-29).
  function runsWords(a) { return a.nRuns > 1 ? ", " + Words.tn("rs.runs", a.nRuns) : ""; }

  // The dashed tag's words (round 5): "role not clear" for a run whose name is not in view or
  // that fits more than one role; "not in the plan" only for a named run that names no role.
  function offWords(a) { return a.unclear ? Words.t("fm.roleNotClear") : Words.t("fm.notInPlan"); }

  // M7 Step 4b round 3 (docs/M7-STEP4B-DESIGN.md section 16a): the marks of a role's runs in this
  // step, one per run, oldest at the left; from 7 runs the newest 6 and "+N" for the older ones.
  // A mark with its run's label, "round 2 finished" (round 4b, S1: the label is one run, so Portuguese says the
  // one form, "rodada 2 concluída"); next (9c, E): the hollow ring of a new round
  function markWords(m, round) {
    var v = { round: round };
    if (m === "done") return Words.t("fm.mDone", v);
    if (m === "work") return Words.t("fm.mWork", v);
    if (m === "own") return Words.t("fm.mOwn", v);
    if (m === "needs") return Words.t("fm.mNeeds", v);
    if (m === "stopped") return Words.t("fm.mStopped", v);
    if (m === "failed") return Words.t("fm.mFailed", v);
    return Words.t("fm.mNext", v);
  }
  function markSvg(m) {
    var s = sv("svg", { viewBox: "0 0 10 10", "aria-hidden": "true", focusable: "false" });
    s.appendChild(sv("use", { href: "#m-" + m }));
    return s;
  }
  // The round row: "round 2", then the marks (list row and box head; on the node the label sits in
  // the head, M7 Step 4b.1 section 2, and the row holds the marks only). r: {label, marks: [{m, n}]};
  // an off-plan or unclear run shows its tag here instead. 4b.1 (item C): one mark per run up to 10,
  // then "+N" for the older ones and the newest 10.
  var MARKS_MAX = 10;
  function roundsRow(a, node) {
    var r = a.rounds || null;
    if (a.off) return el("span", { cls: "n-rounds" }, [el("span", { cls: "n-off", "data-alarm": a.alarmOff ? true : null, text: offWords(a) })]);
    if (!r || !r.label) return el("span", { cls: "n-rounds", "aria-hidden": "true" });
    var marks = r.marks || [];
    var shown = marks.length > MARKS_MAX ? marks.slice(-MARKS_MAX) : (marks.length > 1 ? marks : []);
    var more = marks.length > MARKS_MAX ? marks.length - MARKS_MAX : 0;
    var list = shown.map(function (m) { return markWords(m.m, m.n); }).join(", ");
    var said = !shown.length ? "" : more ? Words.tn("fm.marksSaidMore", marks.length, { more: more, list: list })
      : Words.tn("fm.marksSaid", marks.length, { list: list });
    return el("span", { cls: "n-rounds" }, [node ? null : el("span", { cls: "n-rlabel", text: r.label }),
      shown.length ? el("span", { cls: "n-marks", role: "img", "aria-label": said },
        [more ? el("span", { cls: "n-more", "aria-hidden": "true", text: "+" + more }) : null].concat(shown.map(function (m) {
          // M7 Step 8: an earlier step's mark is the same shape, plain and pale (data-hist)
          return el("span", { cls: "mk", "data-m": m.m, "data-hist": m.h ? "" : null, "aria-hidden": "true" }, [markSvg(m.m)]);
        }))) : null]);
  }
  // Section 16a: a warning takes the node's detail row: alarms first; two or more read "2 warnings:
  // open the box".
  function nodeWarnings(a) {
    var list = (a.flags || []).map(function (f) { return { kind: f.kind, text: f.node }; });
    if (a.flag) list.push({ kind: null, text: a.flag });
    return list.filter(function (x) { return x.kind === "alarm"; }).concat(list.filter(function (x) { return x.kind !== "alarm"; }));
  }
  function detailRow(a) {
    var w = nodeWarnings(a);
    if (w.length === 1) return flagLine(w[0].text, w[0].kind);
    if (w.length > 1) return flagLine(Words.tn("fm.warnings", w.length), w[0].kind === "alarm" ? "alarm" : "warn");
    // M7 Step 4b.1 (item F): a finished box says what happens to its work next
    if (a.review && a.review.node) return el("span", { cls: "n-line n-review", "data-review": a.review.state }, reviewKids(a.review.node));
    return el("span", { cls: "n-line", text: a.now || "" });
  }
  // [key word, rest]: the key word 600 --ink, the rest 400 --ink-2 (section 5)
  function reviewKids(w) { return [el("b", { cls: "rv-key", text: w[0] }), el("span", { cls: "rv-rest", text: w[1] })]; }
  function reviewLine(a) {
    return a.review && a.review.row ? el("p", { cls: "review", "data-review": a.review.state }, reviewKids(a.review.row)) : null;
  }
  // M7 Step 10 (docs/M7-STEP10-DESIGN.md section 1): a verdict chip, 20 px, an icon and the word (the card and the
  // Chart in app.js use it too). k: safe, notes, must, back (a sent back saved with no count), cost, hist.
  var CHIP_ICON = { safe: "i-tick", notes: "i-report", must: "i-warning", back: "i-undo", cost: "i-loop" };
  function verdictChip(c) {
    // M7 Step 10c (design section 4): a cost chip whose cost keeps rising has the coin before and the up arrow after
    if (c.up) return el("span", { cls: "vchip", "data-chip": c.k, "data-up": "" }, [ic("i-coin"), el("span", { text: c.text }), ic("i-up")]);
    return el("span", { cls: "vchip", "data-chip": c.k }, [CHIP_ICON[c.k] ? ic(CHIP_ICON[c.k]) : null, el("span", { text: c.text })]);
  }
  FM.chip = verdictChip;
  // A reviewer's own review line in the List: its round and the build it checked ("round 3, build 3"; another
  // step's says "step 9c, round 2"), its round id, its chips, and the round before as one faint history chip.
  // Round 2b (skeptic SF-1): a check running now reads "checking round 2, build 2" with no chips, as the card and
  // the Chart say; the older verdict stays only as the history chip, labelled by its round. "build 3" never wraps apart.
  function checkLine(a) {
    var c = a.check;
    if (!c || !c.chips || (!c.chips.length && !c.going)) return null;
    var words = [c.other && c.step ? Words.t("fm.stepX", { step: c.step }) : null, c.round].filter(Boolean).join(", ");
    if (c.going) words = words ? Words.t("ck.checking", { round: words }) : Words.t("ck.checkingNow");
    var meta = words ? [words] : [];
    if (c.build !== null && c.build !== undefined) {
      if (meta.length) meta.push(", ");
      meta.push(el("span", { cls: "ck-nb", text: Words.t("ck.build", { n: c.build }) }));
    }
    return el("span", { cls: "ck-row", "data-check-row": a.id, "data-check-going": c.going ? "" : null }, [
      meta.length ? el("span", { cls: "ck-meta" }, meta) : null,
      c.rid ? el("span", { cls: "ck-rid", text: c.rid }) : null,
      el("span", { cls: "ck-chips" }, c.chips.map(verdictChip).concat(c.prev ? [verdictChip({ k: "hist", text: c.prev })] : []))]);
  }
  // Section 4 with today-check item 4: a run continued 2 or more times, a chip and the plain reason. A shared box:
  // each run so continued, by its number. Step 10c: once the board reads tokens, a run whose tokens per stretch
  // keep rising says "cost rising" in the chip, with the coin and the up arrow (design section 4).
  function contLine(a) {
    if (a.main) return null;           // round 2b (skeptic note 7): a main session is never "continued", as on its box
    var shared = a.nRuns > 1 && (a.share || []).length > 1;
    var said = shared
      ? (a.share || []).filter(function (r) { return r.cont >= 2; }).sort(function (x, y) { return x.n - y.n; })
          .map(function (r) { return { t: r.up ? Words.tn("fm.runContUp", r.cont, { r: r.n }) : Words.tn("fm.runCont", r.cont, { r: r.n }), up: !!r.up }; })
      : (a.continued >= 2 ? [{ t: contWords(a.continued, a.costRising), up: !!a.costRising }] : []);
    if (!said.length) return null;
    return el("span", { cls: "ck-cont", "data-continued": "" }, [
      el("span", { cls: "ck-chips" }, said.map(function (s) { return verdictChip({ k: "cost", text: s.t, up: s.up }); })),
      el("span", { cls: "ck-hot", role: "note" }, [ic("i-coin"),
        el("span", { text: Words.t("fm.restart") })])]);
  }
  // "Continued 3 times", ", cost rising" when its tokens per stretch keep rising
  function contWords(n, up) { return up ? Words.tn("fm.continuedUp", n) : Words.tn("fm.continued", n); }
  function timeLine(a) { return a.time && a.time.row ? el("p", { cls: "time", text: a.time.row }) : null; }

  // M7 Step 4b.1 (item D, section 3): a box is called by its name; the type word comes second and
  // only where it differs ("builder-ui, builder"); "overseer" always reads "supervisor".
  function typeWord(role) { var r = String(role || ""); return r.toLowerCase() === "overseer" ? "supervisor" : r; }
  // round 4b (S2): what is shown is compared ("critic" and "Crítico" both read "crítico" in Portuguese: one word)
  function typeDiffers(a) { return !!a.role && Words.roleOf(a.role).toLowerCase() !== Words.role(a.name).toLowerCase(); }
  // M7 Step 4b.2.1 (build note section 1): the name has 100 px on the box (120 less the glyph and its
  // gap). A wider name is cut with one ellipsis: a tail of "-" plus 1 to 3 characters ("-12", "-a") is
  // kept ("builder-che...-12"), otherwise the end goes. Measured in the box's own font (canvas); when
  // no canvas is there, by character count. The full name stays in the aria-label and the title.
  var nameCtx = null, nameFont = "";
  function nameWidth(s) {
    if (nameCtx === null) {
      try {
        var cv = document.createElement("canvas"), cx = cv.getContext && cv.getContext("2d");
        var fam = window.getComputedStyle(document.documentElement).getPropertyValue("--f-display").trim() || "sans-serif";
        nameFont = "600 14px " + fam;
        nameCtx = cx || false;
      } catch (e) { nameCtx = false; }
    }
    if (!nameCtx) return s.length * 7.2;
    nameCtx.font = nameFont;
    return nameCtx.measureText(s).width;
  }
  function cutName(name, max) {
    var s = String(name || "");
    if (nameWidth(s) <= max) return s;
    var m = /-[A-Za-z0-9]{1,3}$/.exec(s), tail = m ? m[0] : "", head = tail ? s.slice(0, s.length - tail.length) : s;
    var dots = "…";
    while (head.length > 1 && nameWidth(head + dots + tail) > max) head = head.slice(0, -1);
    return head + dots + tail;
  }
  // The state word on the box: the short form of a long word (BOX_WORDS), the run count kept.
  function boxWord(a) { var w = a.word || WORD[a.st]; return (BOX_WORDS[w] || w) + runsWords(a); }
  // The engine on the box (5b, the owner's yes Q1 a): the model's screen name; "planned" only in the list
  // and the label; "model not recorded" puts nothing on the box.
  function engineWord(a) { var m = modelOf(a); return m.none ? "" : m.name; }

  // M7 Step 8 (docs/M7-STEP8-DESIGN.md section 1): the pale tab of an earlier step on a box: the step,
  // one plain pale check, the rounds ("6 check 11"); the words are in its hover text and the box's label.
  // Round 2 (section 8.1, 8.3): the tab is at most 56 px: the step, a plain pale check (a ring when the
  // step's last run of this role stopped), the run count; when the count does not fit it is left out
  // ("4b.2.1 check"), never the step cut first. Measured in the tab's own font (canvas), else by characters.
  var TAB_MAX = 56;
  function tabTextWidth(s) {
    nameWidth("");                                   // makes the canvas once
    if (!nameCtx) return String(s).length * 6.6;
    var fam = window.getComputedStyle(document.documentElement).getPropertyValue("--f-display").trim() || "sans-serif";
    nameCtx.font = "700 11px " + fam;
    return nameCtx.measureText(String(s)).width;
  }
  function tabFits(step, count) {
    // 5 px padding each side, 3 px gaps, the 10 px mark
    return 5 + tabTextWidth(step) + 3 + 10 + 3 + tabTextWidth(count) + 5 <= TAB_MAX;
  }
  function histTab(t) {
    if (!t) return null;
    var m = t.mark || (t.allFinished ? "done" : "stopped"), n = t.runs !== undefined ? t.runs : t.rounds;
    var count = n !== undefined && n !== null && tabFits(t.step, n) ? String(n) : null;
    return el("span", { cls: "n-htab", "data-htab": String(t.step), "data-mark": m, "data-count": count === null ? "cut" : count,
                        title: t.words, "aria-hidden": "true" }, [
      el("span", { cls: "n-htab-step", text: String(t.step) }),
      el("span", { cls: "mk", "data-m": m, "data-hist": "" }, [markSvg(m)]),
      count === null ? null : el("span", { cls: "n-htab-n", text: count })]);
  }
  // Round 2 (section 8.1): the box's marks row, 18 px, its last child (pinned to the bottom): this step's
  // round marks on the left (10 px, live colours, oldest left, at most 4; more: "+N" then the newest 3),
  // the newest earlier step's pale tab on the right. A main session's row stays empty.
  var BOX_MARKS = 4;
  function marksRow(a) {
    var kids = [];
    if (!a.main) {
      var ms = a.boxMarks || [];
      var shown = ms.length > BOX_MARKS ? ms.slice(-(BOX_MARKS - 1)) : ms, more = ms.length - shown.length;
      kids.push(shown.length ? el("span", { cls: "n-bmarks", "aria-hidden": "true", "data-marks": String(ms.length) },
        [more ? el("span", { cls: "n-more", text: "+" + more }) : null].concat(shown.map(function (x) {
          return el("span", { cls: "mk", "data-m": x.m }, [markSvg(x.m)]);
        }))) : null);
      // M7 Step 10 (section 4): row 4 right, the loop icon and how often the run it shows was continued
      // Step 10c: when its tokens per stretch keep rising, the 12 px up arrow in the cost colour after the count
      kids.push(a.continued > 0 ? el("span", { cls: "n-cont", "data-continued": String(a.continued), "data-up": a.costRising ? "" : null },
        [ic("i-loop"), el("span", { text: String(a.continued) }), a.costRising ? ic("i-up") : null]) : null);
      kids.push(histTab(a.histTab));
    }
    return el("span", { cls: "n-mrow", "aria-hidden": "true" }, kids);
  }
  function makeNode(a) {
    var unused = a.st === "unused";
    // M7 Step 8: a role the step dropped that ran in an earlier step keeps its place, pale, with its tab
    var only = unused && !!a.histTab;
    var flags = a.flags || [];
    var rl = !unused && !a.off && a.rounds && !a.rounds.hist && a.rounds.label;
    // M7 Step 9c round 9 (docs/mockups/9c-bars/NOTE.md): two or more runs going at once share the box: a row per
    // run replaces its bar and its marks row, and a run node off the plan is named by its role, never by one run.
    // Round 9b (SF-2): only with 2 or more rows to draw (a feed with no share draws the lone box, never an empty one)
    var shared = !unused && a.nRuns > 1 && (a.share || []).length > 1;
    // Step 13d: a name that is exactly a role type word is said in the page's language (Words.role)
    var nm = Words.role(shared && a.off ? a.roleWord || a.name : a.name);
    // M7 Step 10d: a finished run's verdict is said after its state ("finished, 1 must fix")
    var vdw = !unused && !shared && !a.halt && a.st === "done" && a.boxVerdict ? ", " + a.boxVerdict.text.toLowerCase() : "";
    var wd = unused || shared ? null : a.st === "done" ? Words.t("fm.pctFinished") : barInfo(a).aria;
    var label = [nm + (rl ? ", " + rl : "") + (typeDiffers(a) ? ", " + Words.roleOf(a.role) : "") + ", " + modelWords(a) + ", " + stWord(a) + vdw + (a.off ? ", " + offWords(a) : "") +
                 (only ? ", " + Words.t("fm.stepOnly", { step: a.histTab.step }) : "") +
                 (!unused && a.time && a.time.ranText ? ", " + a.time.ranText : ""),
                 a.now ? Words.t("fm.nowLine", { now: a.now }) : null, a.flag ? cap1(a.flagRow || a.flag) : null]
      .concat(flags.map(function (f) { return cap1(f.row || f.node); }))
      // round 4 (item 5a): a finished round reads "100 percent, finished", never "work done: work done"
      .concat([wd === null ? null : rl ? Words.t("fm.workDoneIn", { round: rl, bar: wd }) : Words.t("fm.workDone", { bar: wd })])
      .concat([!unused && !shared && !a.main && a.continued > 0 ? contWords(a.continued, a.costRising) : null])
      .concat([a.histTab && !a.main ? (a.histTab.label || a.histTab.words.replace(/\.$/, "")) : null])
      .concat([shared ? runsAria(a.share) : null])
      .filter(Boolean).join(". ");
    var shown = cutName(nm, unused ? 120 : 100);
    // M7 Step 4b.1 (section 6): in the strip's thumbnail the boxes are plain elements, not buttons
    if (a.helper) {
      // M7 Step 9c (C, docs/M7-STEP9-DESIGN.md section 4): the outside helper, 140 x 96, a dotted edge, the eye
      // glyph; "watching" while a run works, else today's word; "outside helper"; no bar, no marks; the model
      // only when known. It never waves, glows or moves (style.css [data-helper]).
      var eng0 = engineWord(a);
      // its data-state is always "helper", so no state's edge, sheen, wave or breath ever lands on it; the
      // run's own state stays in data-helper (its word says it). Round 5 (S2): a helper that needs the owner
      // (needs approval, your reply) is never silent: its word takes that state's colour and glows() gives it
      // the needs halo, as any box
      var asking = asks(a);
      var hb = el(PLAIN ? "div" : "button", { cls: "node fx helper", type: PLAIN ? null : "button", "data-node": a.id, "data-state": "helper",
        "data-plan": "in", "data-helper": a.st, "data-wait": asking ? a.wait || null : null,
        "aria-label": [nm + (typeDiffers(a) ? ", " + Words.roleOf(a.role) : "") + ", " + Words.t("fm.outsideHelper"), eng0 || null, boxWord(a)].filter(Boolean).join(", "),
        title: shown !== nm ? nm : null });
      hb.appendChild(el("span", { cls: "n-head" }, [el("span", { cls: "n-name", text: shown }),
        el("span", { cls: "n-glyph", "data-state": "helper" }, [stIcon("eye", false)])]));
      hb.appendChild(el("span", { cls: "n-row2" }, [el("span", { cls: "n-st n-word", "data-state": asking ? a.st : "helper",
                                                                 "data-wait": asking ? a.wait || null : null }, [boxWord(a)]),
        eng0 ? el("span", { cls: "n-eng", "aria-hidden": "true", text: eng0 }) : null]));
      hb.appendChild(el("span", { cls: "n-helper", "aria-hidden": "true", text: Words.t("fm.outsideHelper") }));
      return hb;
    }
    var b = el(PLAIN ? "div" : "button", { cls: "node" + (unused ? "" : " fx"), type: PLAIN ? null : "button", "data-node": a.id, "data-state": a.st, "data-plan": a.off ? "out" : "in",
      "data-flag": flagKind(a), "data-alarm": a.alarmOff ? true : null, "data-wait": a.wait || null, "data-hist": only ? "only" : null,
      "data-runs": a.nRuns > 1 ? String(a.nRuns) : null, "data-shared": shared ? "" : null,
      "data-round-wait": a.roundWait ? String(a.roundWait) : null,
      "aria-label": label, title: shown !== nm ? nm : null });
    if (only) {
      // the name; "step 6 only" and, when the words leave room, the engine it last ran on (style.css wraps it
      // out of the row, round 3 F-1); the tab. No status icon, no bar.
      b.appendChild(el("span", { cls: "n-head" }, [el("span", { cls: "n-name", text: shown })]));
      b.appendChild(el("span", { cls: "n-row2 n-only" }, [el("span", { cls: "n-unused", text: Words.t("fm.stepOnly", { step: a.histTab.step }) }),
        a.histTab.engine ? el("span", { cls: "n-eng", "aria-hidden": "true", text: a.histTab.engine }) : null]));
      // round 2 (section 8.1): its tab bottom right, on a surface pill (style.css)
      b.appendChild(el("span", { cls: "n-mrow", "aria-hidden": "true" }, [histTab(a.histTab)]));
      return b;
    }
    if (unused) {
      // A grey box, 140 x 96 (Step 8 round 2): the name, then the words under it; no status icon, no bar.
      b.appendChild(el("span", { cls: "n-head" }, [el("span", { cls: "n-name", text: shown })]));
      b.appendChild(el("span", { cls: "n-unused", text: WORD.unused }));
      return b;
    }
    // M7 Step 4b.2.1 (build note section 1): the compact box, 140 x 96 since Step 8 round 2, three rows of one line: the name
    // and the state glyph; the state word and, at the right when the word leaves room, the engine (a
    // warning icon takes the engine's place); the bar. The doing-now line, the review line, the round
    // label and its marks live in the list row and the open box.
    // M7 Step 10c (design section 5): a run Claude Code stopped (a usage limit, a sign-out) shows the clock or the
    // key in row 1, its word in row 2, and in the bar's place when it is back or what to do; still, no glow. Round
    // 3b (note 3): a shared box keeps rows 1 and 2 the same; its run rows show each halted run (runRow)
    var halt = a.halt || null;
    if (halt) b.setAttribute("data-halt", halt.kind);
    // M7 Step 10d (design section 1, last sentence): a finished box whose run gave a verdict: the alert icon (must fix,
    // sent back) or the check icon (safe) in row 1, the verdict's words in row 2 in the checks family, never live green
    var vd = !halt && !shared && a.st === "done" ? a.boxVerdict || null : null;
    if (vd) b.setAttribute("data-verdict", vd.k);
    b.appendChild(el("span", { cls: "n-head" }, [el("span", { cls: "n-name", text: shown }),
      halt ? el("span", { cls: "n-glyph", "data-state": a.st, "data-halt": halt.kind }, [ic(halt.kind === "signed_out" ? "i-key" : "i-clock")])
        : vd ? el("span", { cls: "n-glyph", "data-state": a.st, "data-verdict": vd.k }, [ic(vd.k === "safe" ? "i-tick" : "i-alert")])
        : el("span", { cls: "n-glyph", "data-state": a.st }, [stIcon(a.glyph || a.st, true)])]));
    var warn = nodeWarnings(a), eng = engineWord(a);
    b.appendChild(el("span", { cls: "n-row2" }, [
      el("span", { cls: "n-st n-word", "data-state": a.st, "data-wait": a.wait || null, "data-halt": halt ? halt.kind : null,
                   "data-verdict": vd ? vd.k : null }, [vd ? vd.text : boxWord(a)]),
      warn.length ? el("span", { cls: "n-warn", "data-kind": warn[0].kind === "alarm" ? "alarm" : "warn", "aria-hidden": "true" },
                       [ic(warn[0].kind === "alarm" ? "i-alarm" : "i-warning")])
        // 9c (E): a run on another model than planned: the 12 px swap mark before the run's model
        : (eng ? el("span", { cls: "n-eng", "aria-hidden": "true", "data-swap": a.swap ? "" : null, title: a.swap || null },
                    [a.swap ? swapSvg() : null, eng]) : null)]));
    // M7 Step 8 round 2 (section 8.1): the bar row as today, then the marks row (the box is 140 x 96); a shared box
    // (9c round 9): a row per run instead of both (its round marks stay in the open box and the List)
    if (shared) {
      b.appendChild(runRows(a.share));
    } else {
      b.appendChild(halt ? el("span", { cls: "n-halt", "data-halt": halt.kind, "aria-hidden": "true" }, [halt.bar ? el("span", { text: halt.bar }) : null])
        : bar(a, "node"));
      b.appendChild(marksRow(a));
    }
    return b;
  }

  // M7 Step 9c round 9 (docs/mockups/9c-bars/NOTE.md sections 4 to 8): the rows of a shared box. Order: needs you,
  // then working, then stopped or paused, then done; one state by start order (a run's number is its start order
  // and never changes). Up to 3 runs a row each; 4 or more the first 2 rows and "and N more runs".
  var RUN_RANK = { needs: 0, turn: 0, work: 1, quiet: 2, stopped: 2, paused: 2, done: 3 };
  // Round 9b (S1, SF-3): a run that is neither working nor done says its state in words in its row, never by colour
  // alone: the box words of its wait ("needs approval", "question for you", "your reply"), else the state's word
  // ("stopped", "paused", "quiet"). runWord: the row's words; runAriaWord: the full words for a screen reader.
  function runWord(r) {
    if (r.st === "work" || r.st === "done") return null;
    return BOX_WORDS[r.word] || r.word || WORD[r.st] || null;
  }
  function runAriaWord(r) {
    if (r.st === "work" || r.st === "done") return null;
    return r.word || WORD[r.st] || null;
  }
  function runOrder(rows) {
    return (rows || []).slice().sort(function (x, y) {
      var rx = RUN_RANK[x.st] === undefined ? 2 : RUN_RANK[x.st], ry = RUN_RANK[y.st] === undefined ? 2 : RUN_RANK[y.st];
      return rx - ry || x.n - y.n;
    });
  }
  function runRows(share) {
    var rows = runOrder(share), cut = rows.length > 3, shown = cut ? rows.slice(0, 2) : rows;
    var kids = shown.map(runRow);
    if (cut) kids.push(el("span", { cls: "wr-more", text: Words.tn("fm.moreRuns", rows.length - 2) }));
    // round 9b (SF-5): a two-digit run number widens every label of the box alike, so the bars stay in line
    var wide = shown.some(function (r) { return r.n >= 10; });
    return el("span", { cls: "wruns", "aria-hidden": "true", "data-shown": String(shown.length), "data-wide": wide ? "" : null }, kids);
  }
  // One run's row: "run N", its thin bar (a step count with the tally when its role has no history yet), its
  // value in ink ("45% est", "4 steps", "done"). Round 9b (S1, SF-3): a run in another state says it instead of the
  // value ("stopped", "your reply"), beside its bar; a run that needs approval or asks a question (words too long
  // to sit beside a bar, measured) and a step count in another state show the words alone after "run N".
  // M7 Step 10c round 3b (note 3): a run Claude Code stopped shows, after "run N", the clock or the key and its
  // word ("usage limit", "signed out") in its box colours, no bar: "back at 14:20" does not fit the 140 px row, so
  // the reset time is in the box's words and the List.
  function runRow(r) {
    var b = barInfo(r), word = r.halt ? r.halt.word.toLowerCase() : runWord(r), text = null, mid = null;
    var alone = !!word && (!!r.halt || r.st === "needs" || b.kind !== "pct");
    if (word) text = [el("b", { text: word })];
    else if (r.st === "done") text = [el("b", { text: Words.t("fm.runDone") })];
    else if (b.kind === "pct") text = [el("b", { text: b.num }), b.short ? el("span", { cls: "wb-tag", text: b.short }) : null];
    else if (b.kind === "steps") text = [el("b", { text: b.short })];
    if (r.halt) {
      mid = el("span", { cls: "wr-ic", "data-halt": r.halt.kind }, [ic(r.halt.kind === "signed_out" ? "i-key" : "i-clock")]);
    } else if (alone) {
      mid = null;
    } else if (b.kind === "steps") {
      mid = el("span", { cls: "wb-tally", "aria-hidden": "true" }, [stSvg("steps")]);
    } else {
      var fill = null;
      if (b.fill) { fill = el("i"); fill.style.width = b.fill + "%"; }
      mid = el("span", { cls: "wr-track" }, [fill]);
    }
    return el("span", { cls: "wr", "data-state": r.st, "data-kind": b.kind, "data-run": String(r.n), "data-word": word ? "" : null,
                        "data-halt": r.halt ? r.halt.kind : null },
              [el("span", { cls: "wr-lab", text: Words.t("fm.runLab", { n: r.n }) }), mid, text ? el("span", { cls: "wr-text" }, text) : null]);
  }
  // The box's words for a screen reader (section 8): every run in number order, "run 1, 45 percent, estimate;
  // run 2, 4 steps so far"; round 9b (S1): a run in another state says it first ("run 3, needs your approval to
  // run a command, 15 percent, estimate").
  function runsAria(share) {
    return (share || []).slice().sort(function (x, y) { return x.n - y.n; }).map(function (r) {
      var b = barInfo(r), w = runAriaWord(r);
      // a stopped run's bar words already say "stopped" ("45 percent, stopped"): never twice
      if (w && b.kind !== "steps" && String(b.aria || "").indexOf(w) >= 0) w = null;
      // 10c round 3b (note 3): a halted run says why and when it is back ("stopped at the usage limit, back at
      // 14:20"), as its row shows no bar
      var what = r.halt ? r.halt.row : (w ? w + ", " : "") +
        (r.st === "done" ? WORD.done : b.kind === "steps" ? Words.tn("run.stepsSoFar", Math.max(0, Math.round(+r.steps || 0))) : b.aria);
      // M7 Step 10 (today-check item 3): a shared box's count lives only here and in the List row
      var cont = r.cont > 0 ? (r.up ? Words.tn("fm.contTailUp", r.cont) : Words.tn("fm.contTail", r.cont)) : "";
      return Words.t("fm.runAria", { n: r.n, what: what }) + cont;
    }).join("; ");
  }

  var PLAIN = false;                       // true while the strip's thumbnail is laid out (FM.still)
  function makeTop() {
    return el("div", { cls: "node top", "data-node": "owner" },
              [el("span", { cls: "n-name", text: ownerName() }), el("span", { cls: "n-sub", text: Words.t("team.owner") })]);
  }

  function foldParts(c) {
    return ORDER.filter(function (k) { return c[k]; }).map(function (k) { return el("span", null, [stIcon(k, false), stateCount(k, c[k])]); });
  }
  function subWords(n) { return Words.tn("fm.subAgents", n); }

  // M7 Step 4b.2.1 (build note section 2): the folded stack, 140 x 96 (Step 8 round 2): the name, one thin bar per member
  // in team order (3 to a column), then the counts as icon and number (at most four states). The words,
  // and "and N sub-agents", are in the aria-label and the list row.
  function makeFold(f, team) {
    var c = counts(team, f.members.concat(f.subs));
    var state = c.needs ? "needs" : (c.work ? "work" : "idle");
    var n = f.members.length, name = Words.t("fm.setName", { roles: plural(f.role, n), n: n });
    var words = ORDER.filter(function (k) { return c[k]; }).map(function (k) { return stateCount(k, c[k]); }).join(", ");
    var bars = el("span", { cls: "f-bars", "aria-hidden": "true" });
    bars.style.gridTemplateRows = "repeat(" + Math.min(3, n) + ", 4px)";
    f.members.forEach(function (id) {
      var a = team.by[id], fb = el("span", { cls: "fb", "data-state": a.st }), fill = a.st === "unused" ? 0 : barInfo(a).fill;
      if (fill) { var i = el("i"); i.style.width = fill + "%"; fb.appendChild(i); }
      bars.appendChild(fb);
    });
    var tally = ORDER.filter(function (k) { return c[k]; }).slice(0, 4).map(function (k) { return el("span", null, [stIcon(k, false), String(c[k])]); });
    return el(PLAIN ? "div" : "button", { cls: "node fold", type: PLAIN ? null : "button", "data-node": f.id, "data-fold-box": f.set, "data-state": state,
      "aria-expanded": PLAIN ? null : "false",
      "aria-label": f.subs.length ? Words.t("fm.foldAriaSubs", { roles: plural(f.role, n), n: n, subs: subWords(f.subs.length), words: words })
        : Words.t("fm.foldAria", { roles: plural(f.role, n), n: n, words: words }) }, [
      el("span", { cls: "f-head" }, [el("span", { cls: "n-name", text: name }), ic("i-unfold")]),
      bars,
      el("span", { cls: "f-tally", "aria-hidden": "true" }, tally)
    ]);
  }

  function foldWords(s) {
    var n = s.ids.length;
    return s.revs.length ? Words.t("fm.foldSetRevs", { n: n, roles: plural(s.role, n), k: s.revs.length, revRoles: plural(s.revRole, s.revs.length) })
      : Words.t("fm.foldSet", { n: n, roles: plural(s.role, n) });
  }

  // ------------------------------------------------------------ layout (M7 Step 4b.2.1: the map arranges itself)
  // docs/M7-STEP4B2-1-BUILD-NOTE.md sections 3, 5 and 6, ported from the approved picture's engine
  // (data/design-refs/m7-step4b2.1/src-3/engine3.js): planOf (staff beside the owner, groups as frames,
  // units in rows, parts of at most 15), geometryOf (chart px at 100%), sizeOf (no boxes made, no
  // routing), layout (the boxes, the frames, the grid router, the lines).

  // What a node shows, as a key. On a live update a node whose key did not change is kept as it
  // is in the page, so its motion carries on (round 2, R5).
  function nodeKey(id, team, foldBox, w) {
    if (id === "owner") return "owner";
    var f = foldBox[id];
    if (f) {
      return JSON.stringify(["F", w, f.role, f.members.length, f.members.concat(f.subs).map(function (m) { return team.by[m].st; }),
                             f.members.map(function (m) { return barInfo(team.by[m]).fill; })]);
    }
    var a = team.by[id];
    return JSON.stringify([w, a.name, a.role, a.st, a.off, a.now, a.pct, a.steps, a.hist, a.ran, a.runName, a.planName, a.bar4 || null,
                           a.flag || null, a.flagRow || null, a.nRuns || 0, !!a.unclear, a.word || null, a.wait || null,
                           a.flags || null, !!a.alarmOff, a.rounds || null, a.glyph || null, a.review || null, a.time || null, !!a.main,
                           a.paused || null, a.histTab || null, a.boxMarks || null, a.rbar || null,
                           !!a.helper, a.roundWait || null, a.swap || null, a.share || null, a.roleWord || null, a.continued || 0,
                           !!a.costRising, a.halt || null]);
  }

  // M7 Step 4b.1 (item I3): a box taken off the chart is no longer watched for "in view", so the
  // watcher never keeps a box the page dropped (in a browser whose watcher holds its boxes).
  // Measured in Chromium (2000 live updates at 50 agents, after a forced clean-up): 0 dropped
  // buttons kept, before and after; the 3c count of about 390 came from the measuring itself
  // (each DevTools object query that is not released keeps that moment's buttons alive).
  function unwatch(n) { if (S && S.io) S.io.unobserve(n); }

  // Measuring (section 3): frame labels are measured in the page and cached by text and width (Arrange
  // calls the geometry many times); the owner's slab is measured once. Both on a hidden host off screen.
  var measureHost = null, labCache = {}, ownerBoxH = 0;
  function measureChart() {
    if (!measureHost || !measureHost.isConnected) {
      measureHost = el("div", { cls: "fm fm-measure-host", "aria-hidden": "true" });
      measureHost.style.cssText = "position:absolute;left:-9999px;top:0;width:auto;height:auto;inset:auto;display:block;visibility:hidden;overflow:visible;pointer-events:none;z-index:-1";
      measureHost.appendChild(el("div", { cls: "chart" }));
      document.body.appendChild(measureHost);
    }
    return measureHost.firstChild;
  }
  function labelM(text, maxW) {
    var key = text + "|" + Math.round(maxW);
    if (labCache[key]) return labCache[key];
    var c = measureChart(), p = el("p", { cls: "frame-label", text: text });
    p.style.maxWidth = Math.max(80, maxW) + "px"; p.style.position = "static";
    c.appendChild(p);
    var m = { h: p.offsetHeight, w: p.offsetWidth };
    p.remove();
    if (!m.h) return { h: 16, w: Math.min(maxW, text.length * 8) };
    labCache[key] = m;
    return m;
  }
  function ownerBoxHeight() {
    if (ownerBoxH) return ownerBoxH;
    var c = measureChart(), t = makeTop();
    c.appendChild(t);
    var h = t.offsetHeight;
    t.remove();
    if (h > 0) ownerBoxH = h;
    return h || 52;
  }

  // The plan (section 3, engine3's E.plan in its pyramid mode): opts {k (frames a row), N (units a row),
  // folded {set key: true}}. Staff: roles directly under the owner with nobody under them. Each other top
  // is a group: its units (a worker, its sub-agent stack and its reviewers under it) in rows of N, runs
  // of one role kept together; a reviewer of several workers under the last of them whose reviewer
  // place is free, else in a column of its own right after them. A group over groupMax agents splits
  // into parts (a unit never splits). Returns {sets, folded, rep, foldBox, staff, blocks, k, N}.
  function planOf(team, opts) {
    opts = opts || {};
    var sets = team.sets, folded = {}, rep = {}, foldBox = {}, N = opts.N || 4;
    Object.keys(sets).forEach(function (k) { folded[k] = !!(opts.folded && opts.folded[k]); });
    team.agents.forEach(function (a) { rep[a.id] = a.id; });
    Object.keys(sets).forEach(function (k) {
      if (!folded[k]) return;
      var s = sets[k];
      [["w", s.ids, s.role], ["r", s.revs, s.revRole]].forEach(function (h) {
        if (!h[1].length) return;
        var fid = "F:" + k + ":" + h[0], subs = [];
        h[1].forEach(function (id) { descendants(team, id, subs); });
        foldBox[fid] = { id: fid, set: k, role: h[2], members: h[1].slice(), subs: subs };
        h[1].concat(subs).forEach(function (id) { rep[id] = fid; });
      });
    });
    function stackOf(id, depth, out) {
      (team.kids[id] || []).forEach(function (k) { if (rep[k] !== k) return; out.push({ id: k, depth: depth }); stackOf(k, depth + 1, out); });
      return out;
    }
    function agentsIn(id) { return foldBox[id] ? foldBox[id].members.length + foldBox[id].subs.length : 1; }
    var staff = [], blocks = [];
    team.kids.owner.forEach(function (top) {
      var vis = team.kids[top].filter(function (k) { return rep[k] === k || foldBox[rep[k]]; });
      if (!vis.length) { staff.push({ id: top, stack: stackOf(top, 1, []) }); return; }
      var seen = {}, units = [], loc = {};
      function isRev(k) {
        var r = rep[k];
        return foldBox[r] ? /:r$/.test(r) : team.by[k].reviews.some(function (x) { return team.by[x] && team.by[x].up === top && x !== k; });
      }
      team.kids[top].forEach(function (k) {
        var r = rep[k];
        if (seen[r] || isRev(k)) return;
        seen[r] = 1;
        var u = { worker: r, role: foldBox[r] ? foldBox[r].role : team.by[k].role, stack: foldBox[r] ? [] : stackOf(k, 1, []), revs: [], n: 0 };
        u.n = agentsIn(r) + u.stack.length;
        units.push(u);
        loc[r] = { u: u, slot: "w" };
        if (foldBox[r]) foldBox[r].members.forEach(function (m) { loc[m] = loc[r]; });
      });
      var roles = [];
      units.forEach(function (u) { if (roles.indexOf(u.role) < 0) roles.push(u.role); });
      var first = units.slice();
      units.sort(function (a, b) { return roles.indexOf(a.role) - roles.indexOf(b.role) || first.indexOf(a) - first.indexOf(b); });
      if (!units.length) {
        var k0 = team.kids[top][0];
        seen[rep[k0]] = 1;
        units.push({ worker: rep[k0], role: team.by[k0].role, stack: [], revs: [], n: 1 });
        loc[rep[k0]] = { u: units[0], slot: "w" };
      }
      var pend = [];
      team.kids[top].forEach(function (k) { var r = rep[k]; if (!seen[r] && pend.indexOf(r) < 0) pend.push(r); });
      var moved = true;
      while (moved && pend.length) {
        moved = false;
        pend = pend.filter(function (r) {
          var tg = foldBox[r] ? sets[foldBox[r].set].ids : team.by[r].reviews.filter(function (x) { return team.by[x] && team.by[x].up === top; });
          var ls = tg.map(function (x) { return loc[rep[x]] || loc[x]; });
          if (!ls.length || ls.some(function (l) { return !l; })) return true;
          var us = [];
          ls.forEach(function (l) { if (us.indexOf(l.u) < 0) us.push(l.u); });
          var stk = foldBox[r] ? [] : stackOf(r, 1, []);
          var rv = { id: r, stack: stk };
          var allW = ls.every(function (l) { return l.slot === "w"; });
          var freeU = allW ? us.filter(function (u) { return us.length === 1 || !u.revs.length; }) : [];
          var under = freeU.length ? freeU.reduce(function (m, u) { return units.indexOf(u) > units.indexOf(m) ? u : m; }, freeU[0]) : null;
          if (under) {
            under.revs.push(rv); under.n += agentsIn(r) + stk.length; loc[r] = { u: under, slot: "r" };
          } else {
            var last = us.reduce(function (m, u) { return units.indexOf(u) > units.indexOf(m) ? u : m; }, us[0]);
            var g = { worker: null, role: "~" + r, stack: [], revs: [rv], n: agentsIn(r) + stk.length, ghost: true };
            units.splice(units.indexOf(last) + 1, 0, g);
            loc[r] = { u: g, slot: "r" };
          }
          if (foldBox[r]) foldBox[r].members.forEach(function (m) { loc[m] = loc[r]; });
          moved = true;
          return false;
        });
      }
      pend.forEach(function (r) { var stk = foldBox[r] ? [] : stackOf(r, 1, []); units[0].revs.push({ id: r, stack: stk }); units[0].n += agentsIn(r) + stk.length; });
      // parts of at most groupMax agents (the supervisor counts in part 1); a unit and the reviewer
      // columns right after it move together, so a reviewer stays in the part of what it reviews
      var chunks = [];
      units.forEach(function (u) { if (u.ghost && chunks.length) chunks[chunks.length - 1].push(u); else chunks.push([u]); });
      var parts = [[]], cnt = 1;
      chunks.forEach(function (ch) {
        var n = ch.reduce(function (s2, u) { return s2 + u.n; }, 0);
        if (cnt + n > G.groupMax && parts[parts.length - 1].length) { parts.push([]); cnt = 0; }
        parts[parts.length - 1] = parts[parts.length - 1].concat(ch); cnt += n;
      });
      parts.forEach(function (pu, i) {
        var na = (i === 0 ? 1 : 0) + pu.reduce(function (s2, u) { return s2 + u.n; }, 0);
        blocks.push({ type: "group", head: i === 0 ? top : null, sup: top, part: i + 1, parts: parts.length, units: pu, rows: packRows(pu, N), agents: na });
      });
    });
    var k = Math.max(1, Math.min(opts.k || blocks.length || 1, blocks.length || 1));
    return { sets: sets, folded: folded, rep: rep, foldBox: foldBox, staff: staff, blocks: blocks, k: k, N: N };
  }

  // N units a row, a run of one role kept together: a run that fits the room left joins the row,
  // else the row closes and the run fills rows of N (its rest starts the next row).
  function packRows(units, N) {
    var runs = [], rows = [], cur = [];
    units.forEach(function (u) { var r = runs[runs.length - 1]; if (r && r[0].role === u.role) r.push(u); else runs.push([u]); });
    runs.forEach(function (run) {
      if (run.length <= N - cur.length) { cur = cur.concat(run); return; }
      if (cur.length) { rows.push(cur); cur = []; }
      for (var i = 0; i < run.length; i += N) {
        var c = run.slice(i, i + N);
        if (c.length === N) rows.push(c); else cur = c;
      }
    });
    if (cur.length) rows.push(cur);
    return rows;
  }

  // M7 Step 9c (B): the room right of a column for the lines of its sub-agents. Under the box a stack hangs
  // from, only that stack's own launch lines run (the stack zone), so every other line to or from a box in
  // the stack runs in the gap right of the column. That gap gets one LINE_IN lane per line key (source and
  // kind, the router's one trunk) that touches the stack, on top of G.gap; a stack with no such line adds 0.
  function sideLanes(team, rep, u) {
    var inSt = {}, keys = {};
    (u.stack || []).forEach(function (s) { inSt[s.id] = 1; });
    (u.revs || []).forEach(function (r) { (r.stack || []).forEach(function (s) { inSt[s.id] = 1; }); });
    if (!Object.keys(inSt).length) return 0;
    team.agents.forEach(function (a) {
      var ra = rep[a.id] || a.id;
      [["hand", a.hands], ["rev", a.reviews]].forEach(function (h) {
        (h[1] || []).forEach(function (b) {
          var rb = rep[b] || b;
          if (ra !== rb && team.by[b] && (inSt[ra] || inSt[rb])) keys[ra + ":" + h[0]] = 1;
        });
      });
    });
    return Object.keys(keys).length * LINE_IN;
  }
  function stackH(st) { return st.length ? G.gStack + st.length * G.boxH + (st.length - 1) * G.stackGap : 0; }
  function deepest(st) { var d = 0; (st || []).forEach(function (s) { d = Math.max(d, s.depth || 0); }); return d ? G.indent[Math.min(d, 3)] : 0; }
  function unitW(u) { var w = deepest(u.stack); u.revs.forEach(function (r) { w = Math.max(w, deepest(r.stack)); }); return G.colW + w; }
  function frameLabel(team, b) {
    var a = team.by[b.sup];
    return groupWords(Words.role(a ? a.name : b.sup), team.title2[b.sup]) + (b.parts > 1 ? Words.t("fm.part", { p: b.part, n: b.parts }) : "");
  }
  // "builder's group", "builder's group: the title" (Step 13d: the words of the page's language)
  function groupWords(name, title) { return title ? Words.t("fm.groupTitled", { name: name, title: title }) : Words.t("fm.group", { name: name }); }

  // The geometry (section 3, engine3's E.geometry), chart px at 100%: the owner centred at the top with the
  // staff beside them (first half left, rest right, more in staff rows of 4 below); 56 px under that row;
  // the frames k a row in team order, the top row taking the remainder, rows centred, frames top aligned;
  // in a frame the supervisor centred at the top, 24 below it the unit rows, a column 140 plus the
  // deepest indent in it. labelFn(text, maxW) measures a frame label {h, w}; ownerBoxHt is the owner's slab
  // height. Returns {R, frames, fixed, zones, W, H, rows}; every box is 140 x G.boxH (96).
  function geometryOf(team, P, labelFn, ownerBoxHt) {
    var R = {}, frames = [], fixed = [], zones = [];
    function place(id, x, y, w, h, extra) {
      R[id] = { id: id, l: x, t: y, r: x + w, b: y + h, w: w, h: h, cx: x + w / 2, cy: y + h / 2 };
      if (extra) Object.keys(extra).forEach(function (k) { R[id][k] = extra[k]; });
      return R[id];
    }
    P.blocks.forEach(function (b) {
      var cols = 0;
      b.rows.forEach(function (r) { cols = Math.max(cols, r.length); });
      var cw = [];
      var lanes = [];
      for (var j = 0; j < cols; j++) {
        cw[j] = 0; lanes[j] = 0;
        b.rows.forEach(function (r) { if (r[j]) { cw[j] = Math.max(cw[j], unitW(r[j])); lanes[j] = Math.max(lanes[j], sideLanes(team, P.rep, r[j])); } });
      }
      b.cw = cw; b.lanes = lanes;
      b.gridW = cw.reduce(function (s, x) { return s + x; }, 0) + G.gap * (cols - 1) + lanes.reduce(function (s, x) { return s + x; }, 0);
      b.w = Math.max(b.gridW, G.colW) + 2 * G.side;
      b.label = frameLabel(team, b);
      var m = labelFn(b.label, b.w - 50);
      b.labH = m.h; b.labW = m.w;
    });
    var per = P.k, k = P.blocks.length, rowsB = [];
    if (k <= per) rowsB = k ? [P.blocks.slice()] : [];
    else {
      var nr = Math.ceil(k / per), topN = k - per * (nr - 1), i0 = topN;
      rowsB.push(P.blocks.slice(0, topN));
      while (i0 < k) { rowsB.push(P.blocks.slice(i0, i0 + per)); i0 += per; }
    }
    var rowW = rowsB.map(function (rb) { return rb.reduce(function (s, b) { return s + b.w; }, 0) + G.blockGap * (rb.length - 1); });
    var srows = [];
    for (var s = 0; s < P.staff.length; s += G.staffRow) srows.push(P.staff.slice(s, s + G.staffRow));
    function sw(x) { return G.colW + deepest(x.stack); }
    var staffW = srows.map(function (r) {
      var nl = Math.ceil(r.length / 2), L = r.slice(0, nl), Rr = r.slice(nl);
      var lw = L.reduce(function (a, x) { return a + sw(x) + G.gap; }, 0), rw = Rr.reduce(function (a, x) { return a + sw(x) + G.gap; }, 0);
      return G.ownerBoxW + 2 * Math.max(lw, rw);
    });
    var W = Math.max.apply(null, rowW.concat(staffW, [G.ownerBoxW])) + 2 * G.pad;
    var cx = W / 2;
    var y = G.y0, topH = srows.length ? G.boxH : ownerBoxHt;
    place("owner", cx - G.ownerBoxW / 2, y + (topH - ownerBoxHt) / 2, G.ownerBoxW, ownerBoxHt, { band: "top" });
    function placeStack(parent, st) {
      var yy = parent.b + G.gStack, l = parent.col ? parent.col.l : parent.l;
      st.forEach(function (s) {
        var d = Math.min(s.depth, 3);
        place(s.id, l + G.indent[d], yy, G.colW, G.boxH, { depth: s.depth, colL: l, col: parent.col || { l: l, r: l + G.colW }, fk: parent.fk || "" });
        fixed.push({ k: "launch", a: team.by[s.id].up, b: s.id, x: l + G.indent[d] - 12 });
        yy += G.boxH + G.stackGap;
      });
    }
    srows.forEach(function (r, ri) {
      var nl = Math.ceil(r.length / 2), L = r.slice(0, nl), Rr = r.slice(nl);
      var ry = y, xl = cx - G.ownerBoxW / 2 - G.gap, xr = cx + G.ownerBoxW / 2 + G.gap, sh = 0;
      L.slice().reverse().forEach(function (x) {
        xl -= sw(x);
        var b = place(x.id, xl, ry, G.colW, G.boxH, { band: "staff", col: { l: xl, r: xl + sw(x) } });
        placeStack(b, x.stack); sh = Math.max(sh, stackH(x.stack)); xl -= G.gap;
      });
      Rr.forEach(function (x) {
        var b = place(x.id, xr, ry, G.colW, G.boxH, { band: "staff", col: { l: xr, r: xr + sw(x) } });
        placeStack(b, x.stack); sh = Math.max(sh, stackH(x.stack)); xr += sw(x) + G.gap;
      });
      y = ry + G.boxH + sh + (ri < srows.length - 1 ? G.gGut : 0);
    });
    if (!srows.length) y = R.owner.b;
    y += G.topGut;
    rowsB.forEach(function (rb, ri) {
      var labMax = 16;
      rb.forEach(function (b) { labMax = Math.max(labMax, b.labH); });
      var headOff = labMax + G.labelGap, x = cx - rowW[ri] / 2, rowH = 0;
      rb.forEach(function (b) {
        var fl = x, ft = y, il = fl + G.side, cur = ft + headOff;
        if (b.head) {
          place(b.head, fl + (b.w - G.colW) / 2, cur, G.colW, G.boxH, { band: "head", frame: b, fk: b.sup + ":" + b.part, col: { l: fl + (b.w - G.colW) / 2, r: fl + (b.w + G.colW) / 2 } });
          cur += G.boxH + G.gGut;
        }
        var colX = [], xx = il;
        b.cw.forEach(function (w, j) { colX[j] = xx; xx += w + b.lanes[j] + G.gap; });
        b.rows.forEach(function (row, rix) {
          var wb = 0, rbh = 0;
          row.forEach(function (u) { if (u.worker) wb = Math.max(wb, G.boxH + stackH(u.stack)); });
          row.forEach(function (u) {
            var h = 0;
            u.revs.forEach(function (r, i) { h += (i ? G.stackGap : 0) + G.boxH + stackH(r.stack); });
            rbh = Math.max(rbh, h);
          });
          var revY = wb ? cur + wb + G.gGut : cur;
          row.forEach(function (u, j) {
            var col = { l: colX[j], r: colX[j] + b.cw[j] };
            u.col = col;
            if (u.worker) {
              var wbx = place(u.worker, col.l, cur, G.colW, G.boxH, { band: "w", col: col, unit: u, frame: b, fk: b.sup + ":" + b.part });
              placeStack(wbx, u.stack);
              if (u.stack.length) zones.push({ l: col.l, t: wbx.b, r: col.r, b: wbx.b + stackH(u.stack) });
            }
            var yy = revY;
            u.revs.forEach(function (r, i) {
              var rb2 = place(r.id, col.l, yy, G.colW, G.boxH, { band: "r", col: col, unit: u, revIndex: i, frame: b, fk: b.sup + ":" + b.part });
              placeStack(rb2, r.stack);
              if (r.stack.length) zones.push({ l: col.l, t: rb2.b, r: col.r, b: rb2.b + stackH(r.stack) });
              yy += G.boxH + G.stackGap + stackH(r.stack);
              if (i === 0 && u.worker) {
                var st = u.stack.length > 0;
                fixed.push({ k: "col", w: u.worker, r: r.id, xh: st ? col.l + 10 : col.l + G.colW / 2, xr: st ? col.l + 20 : col.l + G.colW / 2 + 16 });
              }
            });
          });
          cur = (rbh ? revY + rbh : cur + wb) + (rix < b.rows.length - 1 ? G.gGut : 0);
        });
        var fr = { l: fl, t: ft, r: fl + b.w, b: cur + G.bottom, label: b.label, labH: b.labH, labW: b.labW, sup: b.sup, part: b.part, parts: b.parts, block: b };
        frames.push(fr);
        b.fr = fr;
        rowH = Math.max(rowH, fr.b - fr.t);
        x += b.w + G.blockGap;
      });
      y += rowH + G.gGut;
    });
    var H = (rowsB.length ? y - G.gGut : y - G.topGut + G.gGut) + 40;
    frames.forEach(function (f) { f.labRect = { l: f.l + 14, t: f.t + 9, r: f.l + 14 + f.labW, b: f.t + 9 + f.labH }; });
    // M7 Step 9c (C): the Helpers lane, G.blockGap (44) right of the team frames (else right of the top row),
    // its "Helpers" label where a frame keeps its label, the helpers under it G.helperGap (32) apart
    var lane = null;
    if (team.helpers && team.helpers.length) {
      var right = 0, top0 = null;
      frames.forEach(function (f) { right = Math.max(right, f.r); top0 = top0 === null ? f.t : Math.min(top0, f.t); });
      if (!frames.length) Object.keys(R).forEach(function (id) { right = Math.max(right, R[id].r); });
      if (top0 === null) top0 = G.y0;
      var lm = labelFn(Words.t("fm.helpers"), G.colW), lx = right + G.blockGap, ly = top0 + lm.h + G.labelGap;
      lane = { l: lx, t: top0, w: G.colW, labH: lm.h, ids: team.helpers.slice() };
      team.helpers.forEach(function (id, i) {
        place(id, lx, ly + i * (G.boxH + G.helperGap), G.colW, G.boxH, { band: "helper" });
      });
      lane.b = ly + team.helpers.length * (G.boxH + G.helperGap) - G.helperGap;
      W = Math.max(W, lx + G.colW + G.pad);
      H = Math.max(H, lane.b + 40);
    }
    return { R: R, frames: frames, fixed: fixed, zones: zones, W: W, H: H, rows: rowsB.length, lane: lane };
  }

  // The chart's size for a plan, no boxes made and no routing (Arrange searches with this).
  // opts {k, N, folded}; returns {W, H}.
  function sizeOf(team, opts) {
    var P = planOf(team, opts || {}), Gm = geometryOf(team, P, labelM, ownerBoxHeight());
    return { W: Gm.W, H: Gm.H };
  }

  // 4b.2.1 round 4 (2026-11-08: "It cannot leave the actual group ... just make the group bigger"):
  // after the router, every frame grows to hold all of its own lines with LINE_IN px to spare on each side.
  // A line is the frame's own when both its ends are boxes inside that frame as the boxes drew it (the owner's
  // lines, the lines between groups and a lead's line to a later part's frame cross frames by nature and are
  // not counted). No line point and no box moves; the map's size grows with the frames. Where another line
  // (not the frame's own) runs along a side that grew, closer than LINE_IN + 6 to the frame's outermost own
  // line, that side stops halfway between the two (the router keeps two different lines 12 px apart, so
  // both stay at least LINE_MIN = 6 px from the edge and no line runs along a frame edge). Each frame keeps
  // its label where the router saw it (f.labAt: the px the label sits right and below the frame's corner,
  // and its width as the router measured it).
  // round 5: FRAME_GAP, the least px between two frames that grew (Arrange draws them 44 px apart)
  var LINE_IN = 12, LINE_MIN = 6, FRAME_GAP = 16;
  function growFrames(Gm, paths) {
    var R = Gm.R, was = Gm.frames.map(function (f) { return { l: f.l, t: f.t, r: f.r, b: f.b }; });
    var ext = was.map(function () { return null; }), ownOf = paths.map(function () { return -1; }), partEnd = {};
    paths.forEach(function (p) { if (String(p.b).indexOf("frame:") === 0) partEnd[p.b] = true; });
    function inside(n, f) { return n && n.l >= f.l && n.r <= f.r && n.t >= f.t && n.b <= f.b; }
    paths.forEach(function (p, pi) {
      if (!p.pts || p.a === "owner" || String(p.b).indexOf("frame:") === 0) return;
      var A = R[p.a], B = R[p.b];
      for (var fi = 0; fi < was.length; fi++) {
        if (!inside(A, was[fi]) || !inside(B, was[fi])) continue;
        ownOf[pi] = fi;
        var e = ext[fi] = ext[fi] || { l: Infinity, t: Infinity, r: -Infinity, b: -Infinity };
        p.pts.forEach(function (q) { e.l = Math.min(e.l, q[0]); e.r = Math.max(e.r, q[0]); e.t = Math.min(e.t, q[1]); e.b = Math.max(e.b, q[1]); });
        break;
      }
    });
    // grown(fi, same): the frame grown for its own lines; same: a later part's frame keeps its centre (the
    // lead's part line ends 40 px right of it, build note section 3), so it grows the same on both sides
    function grown(fi, same) {
      var e = ext[fi], w = was[fi];
      var l = Math.min(w.l, e.l - LINE_IN), r = Math.max(w.r, e.r + LINE_IN), t = Math.min(w.t, e.t - LINE_IN), b = Math.max(w.b, e.b + LINE_IN);
      if (same) { var d = Math.max(w.l - l, r - w.r); l = w.l - d; r = w.r + d; }
      // another line along a side that grew: the side stops halfway between it and the own line
      paths.forEach(function (p, pi) {
        if (ownOf[pi] === fi || !p.pts) return;
        for (var k = 0; k < p.pts.length - 1; k++) {
          var x0 = p.pts[k][0], y0 = p.pts[k][1], x1 = p.pts[k + 1][0], y1 = p.pts[k + 1][1];
          if (x0 === x1 && y0 !== y1 && Math.min(Math.max(y0, y1), b) - Math.max(Math.min(y0, y1), t) > 0) {
            if (l < w.l && x0 > l - LINE_MIN && x0 < e.l) l = Math.max(l, (x0 + e.l) / 2);
            if (r > w.r && x0 < r + LINE_MIN && x0 > e.r) r = Math.min(r, (x0 + e.r) / 2);
          } else if (y0 === y1 && x0 !== x1 && Math.min(Math.max(x0, x1), r) - Math.max(Math.min(x0, x1), l) > 0) {
            if (t < w.t && y0 > t - LINE_MIN && y0 < e.t) t = Math.max(t, (y0 + e.t) / 2);
            if (b > w.b && y0 < b + LINE_MIN && y0 > e.b) b = Math.min(b, (y0 + e.b) / 2);
          }
        }
      });
      // (a frame never gets smaller than its boxes' frame)
      return { l: Math.min(w.l, l), r: Math.max(w.r, r), t: Math.min(w.t, t), b: Math.max(w.b, b) };
    }
    // 4b.2.1 round 5 (skeptic, round 4, N1): every frame as it would grow (want), the same without the growth
    // kept only for the centre (plain), and the least it may be: its own lines LINE_MIN px inside (must)
    var want = [], plain = [], must = [];
    Gm.frames.forEach(function (f, fi) {
      var e = ext[fi], w = was[fi];
      if (!e) { want[fi] = plain[fi] = must[fi] = { l: w.l, t: w.t, r: w.r, b: w.b }; return; }
      plain[fi] = grown(fi, false);
      want[fi] = partEnd["frame:" + f.sup + ":" + f.part] ? grown(fi, true) : { l: plain[fi].l, t: plain[fi].t, r: plain[fi].r, b: plain[fi].b };
      var p = plain[fi];
      must[fi] = { l: Math.max(p.l, Math.min(w.l, e.l - LINE_MIN)), r: Math.min(p.r, Math.max(w.r, e.r + LINE_MIN)),
                   t: Math.max(p.t, Math.min(w.t, e.t - LINE_MIN)), b: Math.min(p.b, Math.max(w.b, e.b + LINE_MIN)) };
    });
    // Two frames stay FRAME_GAP px apart (or as far as Arrange drew them, when that is less). Where growth
    // brings them closer, the facing sides give way: first the growth kept only for a part's centre (that
    // part line may then end a few px off its 40 px mark), then the spare px of LINE_IN down to LINE_MIN,
    // shared by the two sides. Frames whose own lines alone come closer stay so and are listed in
    // Gm.frameClash (no box, line point or route moves).
    function out(R2, s) { return s === "l" || s === "t" ? -R2[s] : R2[s]; }
    function trim(R2, s, x) { if (s === "l" || s === "t") R2[s] += x; else R2[s] -= x; }
    function give(lo, hi, sLo, sHi, need, floor) {
      var a = Math.max(0, out(want[lo], sLo) - out(floor[lo], sLo)), c = Math.max(0, out(want[hi], sHi) - out(floor[hi], sHi));
      var take = Math.min(need, a + c), tLo = Math.min(a, Math.max(take / 2, take - c));
      trim(want[lo], sLo, tLo); trim(want[hi], sHi, take - tLo);
      return need - take;
    }
    Gm.frameClash = [];
    var cx0 = want.map(function (R2) { return (R2.l + R2.r) / 2; });
    for (var i = 0; i < was.length; i++) {
      for (var j = i + 1; j < was.length; j++) {
        var wi = was[i], wj = was[j], A = want[i], B = want[j];
        var sx = Math.max(wi.l - wj.r, wj.l - wi.r), sy = Math.max(wi.t - wj.b, wj.t - wi.b);
        var room = Math.min(FRAME_GAP, Math.max(sx, sy));
        if (Math.max(A.l - B.r, B.l - A.r, A.t - B.b, B.t - A.b) >= room - 0.01) continue;
        var across = sx >= sy, lo = across ? (wi.r <= wj.l ? i : j) : (wi.b <= wj.t ? i : j), hi = lo === i ? j : i;
        var sLo = across ? "r" : "b", sHi = across ? "l" : "t";
        var need = room - (want[hi][sHi] - want[lo][sLo]);
        need = give(lo, hi, sLo, sHi, need, plain);
        if (need > 0.01) need = give(lo, hi, sLo, sHi, need, must);
        if (need > 0.01) Gm.frameClash.push({ a: Gm.frames[lo].sup + ":" + Gm.frames[lo].part, b: Gm.frames[hi].sup + ":" + Gm.frames[hi].part,
                                              gap: Math.round((want[hi][sHi] - want[lo][sLo]) * 10) / 10 });
      }
    }
    // Gm.partShift: the px a later part's centre moved where its side gave way (its part line ends that far off)
    Gm.partShift = [];
    Gm.frames.forEach(function (f, fi) {
      f.l = want[fi].l; f.r = want[fi].r; f.t = want[fi].t; f.b = want[fi].b;
      var sh = (f.l + f.r) / 2 - cx0[fi];
      if (partEnd["frame:" + f.sup + ":" + f.part] && Math.abs(sh) > 0.01) Gm.partShift.push({ f: f.sup + ":" + f.part, px: Math.round(sh * 10) / 10 });
    });
    Gm.frames.forEach(function (f, fi) {
      f.grown = f.l < was[fi].l || f.t < was[fi].t || f.r > was[fi].r || f.b > was[fi].b;
      f.labAt = { x: 14 + was[fi].l - f.l, y: 9 + was[fi].t - f.t, w: Math.max(80, was[fi].r - was[fi].l - 50) };
      Gm.W = Math.max(Gm.W, f.r + G.pad); Gm.H = Math.max(Gm.H, f.b + 40);
    });
  }

  // M7 Step 9c (B): a frame that grew for its own lines past the chart's left or top edge moves the whole
  // drawing (boxes, their columns, lines, frames, stack zones) right or down, so that frame's outer edge
  // sits at G.y0 (8 px); the chart grows by the same px. Nothing moves when every frame is inside.
  function shiftIn(Gm, paths) {
    var dx = 0, dy = 0;
    Gm.frames.forEach(function (f) { if (f.l < 0) dx = Math.max(dx, G.y0 - f.l); if (f.t < 0) dy = Math.max(dy, G.y0 - f.t); });
    if (!dx && !dy) return;
    var cols = [];
    Object.keys(Gm.R).forEach(function (id) {
      var r = Gm.R[id];
      r.l += dx; r.r += dx; r.cx += dx; r.t += dy; r.b += dy; r.cy += dy;
      if (r.col && cols.indexOf(r.col) < 0) cols.push(r.col);
    });
    cols.forEach(function (c) { c.l += dx; c.r += dx; });
    paths.forEach(function (p) { if (p.pts) p.pts = p.pts.map(function (q) { return [q[0] + dx, q[1] + dy]; }); });
    Gm.frames.forEach(function (f) {
      f.l += dx; f.r += dx; f.t += dy; f.b += dy;
      if (f.labRect) { f.labRect.l += dx; f.labRect.r += dx; f.labRect.t += dy; f.labRect.b += dy; }
    });
    (Gm.zones || []).forEach(function (z) { z.l += dx; z.r += dx; z.t += dy; z.b += dy; });
    if (Gm.lane) { Gm.lane.l += dx; Gm.lane.t += dy; Gm.lane.b += dy; }
    Gm.W += dx; Gm.H += dy;
  }

  // The chart: layout(chart, team, opts, cache). opts {k (frames a row), N (units a row), folded {set key:
  // true}}; the folded map alone still works (the call before 4b.2.1). cache: the nodes by id (nodeKey),
  // kept across live updates. Returns the res of before (W, H, R, els, rep, foldBox, lines, segs, frames)
  // plus k, N, and gm and rt for the line check. 9c (F): every box takes the place the plan gives it (kept
  // mode is gone); the same team with the same k, N and folds always gets the same places.
  function layout(chart, team, opts, cache) {
    if (!opts || !("k" in opts || "N" in opts || "folded" in opts)) opts = { folded: opts || {} };
    var folded = opts.folded || {};
    // Everything but the nodes is drawn again; a node kept from the last layout stays in place.
    Array.prototype.slice.call(chart.children).forEach(function (c) { if (!c.hasAttribute("data-node")) c.remove(); });
    var P = planOf(team, { k: opts.k, N: opts.N, folded: folded });
    var rep = P.rep, foldBox = P.foldBox;
    var els = {}, used = {};
    function mk(id) {
      // 4b.2.1 (section 1): every role box is 140 x G.boxH (96 since Step 8 round 2), the boxes that hang in a column under another
      // and the folded stacks included; the owner's slab keeps its own height
      var w = id === "owner" ? G.ownerBoxW : G.colW;
      var key = nodeKey(id, team, foldBox, w), old = cache && cache[id], e;
      if (old && old.key === key && old.el.parentNode === chart) {
        e = old.el;
      } else {
        if (old && old.el.parentNode) old.el.remove();
        if (old) unwatch(old.el);
        if (id === "owner") e = makeTop();
        else if (foldBox[id]) e = makeFold(foldBox[id], team);
        else e = makeNode(team.by[id]);
        e.style.width = w + "px";
        if (id !== "owner") e.style.height = G.boxH + "px";
        chart.appendChild(e);
        if (cache) cache[id] = { key: key, el: e };
      }
      used[id] = true;
      els[id] = { e: e, w: w, h: id === "owner" ? (e.offsetHeight || ownerBoxHeight()) : G.boxH };
      return els[id];
    }
    mk("owner");
    P.staff.forEach(function (s) { mk(s.id); s.stack.forEach(function (x) { mk(x.id); }); });
    P.blocks.forEach(function (b) {
      if (b.head) mk(b.head);
      b.units.forEach(function (u) {
        if (u.worker) mk(u.worker);
        u.stack.forEach(function (x) { mk(x.id); });
        u.revs.forEach(function (r) { mk(r.id); r.stack.forEach(function (x) { mk(x.id); }); });
      });
    });
    (team.helpers || []).forEach(function (id) { mk(id); });          // 9c (C): the Helpers lane
    Array.prototype.slice.call(chart.querySelectorAll(":scope > [data-node]")).forEach(function (n) {
      var id = n.getAttribute("data-node");
      if (!used[id]) { n.remove(); unwatch(n); if (cache) delete cache[id]; }
    });
    var Gm = geometryOf(team, P, labelM, els.owner.h);
    var R = Gm.R;
    var lines = lineSet(team, rep, Gm, buildLines(team, rep));
    var rt = routeGrid(Gm, lines);
    // round 4: the frames grow to hold their own lines, then they and the chart's size are drawn; 9c (B): a
    // frame grown past the left or top edge moves the drawing in first, then every box takes its place
    growFrames(Gm, rt.paths);
    shiftIn(Gm, rt.paths);
    Object.keys(R).forEach(function (id) { els[id].e.style.left = R[id].l + "px"; els[id].e.style.top = R[id].t + "px"; });
    Gm.frames.forEach(function (f) {
      var lab = el("p", { cls: "frame-label", text: f.label });
      lab.style.maxWidth = f.labAt.w + "px";
      if (f.labAt.x !== 14 || f.labAt.y !== 9) { lab.style.left = f.labAt.x + "px"; lab.style.top = f.labAt.y + "px"; }
      var fr = el("div", { cls: "frame", "aria-hidden": "true", "data-frame": f.sup + (f.part > 1 ? ":" + f.part : "") }, [lab]);
      fr.style.left = f.l + "px"; fr.style.top = f.t + "px"; fr.style.width = (f.r - f.l) + "px"; fr.style.height = (f.b - f.t) + "px";
      chart.insertBefore(fr, chart.firstChild);
    });
    // 9c (C): the Helpers lane's label, 12 px --muted, where a frame keeps its label
    if (Gm.lane) {
      var hl = el("p", { cls: "lane-label", "data-lane": "helpers", text: Words.t("fm.helpers") });
      hl.style.left = Gm.lane.l + "px"; hl.style.top = (Gm.lane.t + 9) + "px";
      chart.insertBefore(hl, chart.firstChild);
    }
    chart.style.width = Gm.W + "px";
    chart.style.height = Gm.H + "px";
    var svg = sv("svg", { "class": "lines", width: Gm.W, height: Gm.H, "aria-hidden": "true", focusable: "false" });
    chart.appendChild(svg);
    drawTrees(svg, rt.paths, team);
    glows(chart, svg, team, R);
    var res = { W: Gm.W, H: Gm.H, R: R, els: els, rep: rep, foldBox: foldBox, lines: lines, k: P.k, N: P.N,
                segs: rt.paths.map(function (p) { return { pts: p.pts, k: p.k, a: p.a, b: p.b, key: p.key || "", fixed: !!p.fixed, forced: !!p.forced }; }),
                frames: Gm.frames.map(function (f) { return { l: f.l, t: f.t, r: f.r, b: f.b, sup: f.sup, part: f.part }; }),
                gm: Gm, rt: rt };
    if (RES) RES.set(chart, res);
    return res;
  }

  // 4b.2.1 Arrange section (builder-arrange)
  // ------------------------------------------------------------ Arrange (M7 Step 4b.2.1, build note section 4)
  // Arrange chooses how many frames go in a row (k, 1 to the number of frames) and how many units in a
  // row inside a frame (N, 3 to 6) so the map fills its space with the biggest boxes: the largest Fit
  // wins; within 0.005 the N nearest 4, then the k nearest 3. Everything starts unfolded; while Fit is
  // under FLOOR the largest stack still open folds (its members, reviewers and all their sub-agents
  // counted; ties by team order) and the search runs again, until FLOOR or nothing is left to fold.
  // fixed: {set key: true or false} the stacks the person fixed (never folded or unfolded by Arrange);
  // null for the Arrange button, which starts again from everything unfolded.
  var FLOOR = 0.40, NS = [3, 4, 5, 6];
  // The regular map (split view, phone strip) arranges itself again when its space changes by SPACE_PX or
  // more and settles for SPACE_MS (section 5, rule 4).
  var SPACE_PX = 24, SPACE_MS = 300;

  function fitOf(W, H, fw, fh) { return Math.min(1, (fw - 2) / W, (fh - 2) / H); }

  function arrange(team, fw, fh, fixed) {
    var keys = Object.keys(team.sets), t0 = performance.now();
    var base = planOf(team, {}), nF = Math.max(1, (base.blocks || []).length);
    var order = keys.map(function (k, i) {
      var s = team.sets[k], ids = s.ids.concat(s.revs), sub = [];
      ids.forEach(function (id) { descendants(team, id, sub); });
      return { k: k, n: ids.length + sub.length, i: i };
    }).sort(function (a, b) { return b.n - a.n || a.i - b.i; });
    var folded = {};
    keys.forEach(function (k) { folded[k] = !!(fixed && k in fixed && fixed[k]); });
    order = order.filter(function (x) { return !(fixed && x.k in fixed); });
    function search() {
      var best = null;
      for (var k = 1; k <= nF; k++) {
        NS.forEach(function (N) {
          var sz = sizeOf(team, { k: k, N: N, folded: folded });
          var fit = fitOf(sz.W, sz.H, fw, fh);
          var better = !best || fit > best.fit + 0.005 ||
            (Math.abs(fit - best.fit) <= 0.005 && (Math.abs(N - 4) < Math.abs(best.N - 4) ||
                                                   (N === best.N && Math.abs(k - 3) < Math.abs(best.k - 3))));
          if (better) best = { k: k, N: N, fit: fit, W: sz.W, H: sz.H };
        });
      }
      return best;
    }
    var best = search(), names = [];
    while (best.fit < FLOOR && names.length < order.length) {
      folded[order[names.length].k] = true;
      names.push(order[names.length].k);
      best = search();
    }
    var f = {};
    keys.forEach(function (k) { if (folded[k]) f[k] = true; });
    // round 2 (critic, round 1): nFolded counts EVERY folded stack, the saved folds too, so the note never
    // says "everything unfolded" while a stack is folded; foldedKeys holds only the ones Arrange folded
    return { k: best.k, N: best.N, fit: best.fit, W: best.W, H: best.H, folded: f, nFolded: Object.keys(f).length,
             foldedKeys: names, frames: nF, fw: fw, fh: fh, ms: performance.now() - t0 };
  }

  // The words of the note under the zoom bar (section 4, word for word). how: "open" or "space" (the map
  // was arranged for its space), "button" (the same words, from everything unfolded), "unfold" or "fold"
  // (one stack, by name: "builders (5)"), "all" or "none" (Fold all, Unfold all); 9c (F): "team" (the team
  // changed on a live update).
  function noteWords(arr, how, setWords) {
    if (how === "team") return Words.t("fm.noteTeam");
    if (how === "unfold") return Words.t("fm.noteUnfold", { set: setWords });
    if (how === "fold") return Words.t("fm.noteFold", { set: setWords });
    if (how === "all") return Words.t("fm.noteAll");
    if (how === "none") return Words.t("fm.noteNone");
    if (!arr) return "";
    var readable = arr.fit >= FLOOR;
    if (!arr.nFolded) return readable ? Words.t("fm.noteOpen") : Words.t("fm.noteOpenTight");
    return readable ? Words.tn("fm.noteFolded", arr.nFolded) : Words.tn("fm.noteFoldedTight", arr.nFolded);
  }

  // "builders (5)": a stack by its role word and its member count, for the note.
  function setWordsOf(team, k) {
    var s = team.sets[k];
    if (!s) return k;
    return Words.t("fm.setCount", { roles: plural(s.role, s.ids.length), n: s.ids.length });
  }

  // 9c (F): what makes "the team" for Arrange: every box, its head, its links, whether it is a run outside
  // the plan, the groups and their titles, the stacks, and the step. A change in any of these is a team
  // change; a run starting, a state, the words on a box, a zoom, a drag or a window resize are not.
  function teamSig(team, model) {
    return JSON.stringify([team.agents.map(function (a) { return [a.id, a.up, a.hands, a.reviews, !!a.off, !!a.unclear, a.stepId || ""]; }),
                           Object.keys(team.title2).sort().map(function (k) { return [k, team.title2[k]]; }),
                           Object.keys(team.sets), (model && model.stepId) || ""]);
  }

  // When the full map arranges (section 5: boxes move only then): opts.arrange names the cause ("button",
  // "fold", "unfold", "all", "none", "set"); else the first drawing in a space ("open": the window just
  // opened; "space": it switched between the phone and the desktop); else 9c (F) a team change ("team");
  // else never (live state, a zoom, a drag or a window resize keep every box where it is).
  function arrangeHow(opts, phone) {
    if (opts.arrange) return opts.arrange;
    if (!S.arr) return "open";
    if (S.arrPhone !== phone) return "space";
    if (S.arrSig !== teamSig(S.team, S.model)) return "team";
    return null;
  }

  // Runs Arrange for the frame fw x fh and keeps the result in S: on "open", "space" and "team" the
  // person's own folds are fixed (folded) and the rest is free; on the Arrange button nothing is fixed (the
  // person's folds were cleared); after a fold, an unfold, Fold all, Unfold all or a saved set, every stack is
  // fixed as it is and only the rows are searched again. The note's words follow.
  function runArrange(team, fw, fh, how, opts) {
    var fixed = null;
    S.arrSig = teamSig(team, S.model);
    if (how === "open" || how === "space" || how === "team") {
      // round 3 (skeptic, round 2): only the person's own folds are fixed here, so the folds Arrange made
      // for one screen are never carried to another
      fixed = {};
      Object.keys(S.hand).forEach(function (k) { if (S.hand[k] && team.sets[k]) fixed[k] = true; });
      // the stack of the agent just picked stays open (a fold the person made after the pick wins)
      if (S.pin && team.sets[S.pin] && !S.hand[S.pin]) fixed[S.pin] = false;
    } else if (how !== "button") {
      fixed = {};
      Object.keys(team.sets).forEach(function (k) { fixed[k] = !!S.folded[k]; });
    }
    S.pin = null;
    var arr = arrange(team, fw, fh, fixed);
    S.arr = arr;
    S.arrPhone = S.phone;
    S.folded = {};
    Object.keys(arr.folded).forEach(function (k) { S.folded[k] = true; });
    var words = how === "fold" || how === "unfold" ? setWordsOf(team, opts.set) : "";
    S.noteHow = how === "button" || how === "space" || how === "set" ? "open" : how;
    S.note = noteWords(arr, S.noteHow, words);
    return arr;
  }

  // round 4 (skeptic, round 3): the "Arranged for this space" note counts Arrange's folds that are still folded, so a
  // stack unfolded from the phone's List (no Arrange runs there) is not counted when the Chart is shown again
  function openNoteNow() {
    var n = 0;
    Object.keys(S.arr.folded).forEach(function (k) { if (S.folded[k]) n++; });
    return noteWords({ fit: S.arr.fit, nFolded: n }, "open", "");
  }

  // The layout options of the open window: its rows (k, N) and folds.
  function layoutOpts() {
    return { k: S.arr ? S.arr.k : undefined, N: S.arr ? S.arr.N : undefined, folded: S.folded };
  }

  // 9c (F): after a team change every box glides from where it was (was: {id: {l, t}}, chart px) to its new
  // place, transform 320 ms var(--ease-out) (the .fm-glide rule), a new box fades in over 200 ms (.fm-new),
  // and the lines show again once the boxes are in place. Under reduced motion nothing moves or fades: every
  // box is simply in its new place.
  var GLIDE_MS = 320, FADE_MS = 200;
  function glide(chart, was, R) {
    if (!was || !chart || (window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches)) return;
    var moved = [], fresh = [];
    chart.querySelectorAll(":scope > [data-node]").forEach(function (n) {
      var id = n.getAttribute("data-node"), o = was[id], p = R[id];
      if (!p || n.hasAttribute("data-helper")) return;      // 9c (C): a helper never moves or fades in
      if (!o) { fresh.push(n); return; }
      var dx = o.l - p.l, dy = o.t - p.t;
      if (Math.abs(dx) < 0.5 && Math.abs(dy) < 0.5) return;
      n.classList.remove("fm-glide");
      n.style.transition = "none";
      n.style.transform = "translate(" + dx + "px, " + dy + "px)";
      moved.push(n);
    });
    fresh.forEach(function (n) { n.classList.add("fm-new"); });
    if (!moved.length && !fresh.length) return;
    var svg = moved.length ? chart.querySelector(":scope > svg.lines") : null;
    if (svg) svg.style.visibility = "hidden";
    void chart.offsetWidth;                              // the old places are painted first
    moved.forEach(function (n) { n.style.transition = ""; n.classList.add("fm-glide"); n.style.transform = ""; });
    window.setTimeout(function () {
      moved.forEach(function (n) { n.classList.remove("fm-glide"); });
      if (svg) svg.style.visibility = "";
    }, GLIDE_MS);
    window.setTimeout(function () { fresh.forEach(function (n) { n.classList.remove("fm-new"); }); }, FADE_MS);
  }
  function placesOf(res) {
    var was = {};
    if (res && res.R) Object.keys(res.R).forEach(function (id) { was[id] = { l: res.R[id].l, t: res.R[id].t }; });
    return was;
  }

  // PAUSED (section 7): the paused mark on every box drawn, from the model ("1": your turn, pulsing like
  // waiting on you; "after-run": working, then paused); a node kept from an earlier drawing is marked again.
  function markPaused(chart, team) {
    chart.querySelectorAll(".node[data-node]").forEach(function (n) {
      var a = team.by[n.getAttribute("data-node")];
      if (a && a.paused) n.setAttribute("data-paused", a.paused); else n.removeAttribute("data-paused");
    });
  }

  // ------------------------------------------------------------ lines and the router

  // The hand-off and review lines. M7 Step 4b (2026-10-29): every link the team file lists
  // is drawn, the supervisor's too (3c rule R1 is dropped), so no box is left without a line.
  function buildLines(team, rep) {
    var out = [], seen = {};
    function grey(id) { return !!(team.by[id] && team.by[id].st === "unused"); }
    function add(a, b, k, live) {
      var ra = rep[a], rb = rep[b];
      if (!ra || !rb || ra === rb) return;
      var key = ra + ">" + rb + ">" + k;
      // M7 Step 4a: a line with a grey box at either end is faint and never live.
      var un = grey(ra) || grey(rb);
      if (seen[key]) { if (live && !un) seen[key].live = true; return; }
      seen[key] = { a: ra, b: rb, k: k, live: !!live && !un, unused: un };
      out.push(seen[key]);
    }
    var liveH = {}, liveR = {};
    (team.live.hand || []).forEach(function (p) { liveH[p[0] + ">" + p[1]] = 1; });
    (team.live.rev || []).forEach(function (p) { liveR[p[0] + ">" + p[1]] = 1; });
    team.agents.forEach(function (a) {
      a.hands.forEach(function (b) { add(a.id, b, "hand", liveH[a.id + ">" + b]); });
      a.reviews.forEach(function (b) { add(a.id, b, "rev", liveR[a.id + ">" + b]); });
    });
    return out;
  }

  // Every line the router draws (section 6): the hand-off and review lines (with the fixed column pair
  // of a worker and its first reviewer marked), the owner's thin line to each top, a supervisor's thin
  // line to each later part of its group, and (4b F5, kept) a thin launched-by line from its parent to
  // any box that would have no line at all. A box in a stack has its launch line in Gm.fixed.
  function lineSet(team, rep, Gm, lines) {
    var R = Gm.R, out = lines.slice(), fixedPairs = {};
    Gm.fixed.forEach(function (f) { if (f.k === "col") { fixedPairs[f.w + ">" + f.r + ">hand"] = f; fixedPairs[f.r + ">" + f.w + ">rev"] = f; } });
    out.forEach(function (ln) { ln.fixed = fixedPairs[ln.a + ">" + ln.b + ">" + ln.k] || null; });
    team.kids.owner.slice().reverse().forEach(function (id) { if (R[id]) out.unshift({ a: "owner", b: id, k: "under", live: false }); });
    Gm.frames.forEach(function (f) { if (f.part > 1 && R[f.sup]) out.push({ a: f.sup, b: "frame:" + f.sup + ":" + f.part, k: "under", live: false, frame: f }); });
    var has = {};
    out.forEach(function (ln) { has[ln.a] = 1; has[ln.b] = 1; });
    Gm.fixed.forEach(function (f) { if (f.k === "launch") { has[f.a] = 1; has[f.b] = 1; } });
    Object.keys(R).forEach(function (id) {
      if (has[id] || id === "owner" || R[id].depth) return;
      var a = team.by[id];
      // round 2 (c): F5 is for runs that hang under a head and are not in the plan (or their role is not
      // clear), as 4b section 7 says; a planned role with no link in the plan has no line of its own
      // (mockup-3: its frame and the part line carry it), so a lead never draws a line to every box
      if (!a || !(a.off || a.unclear)) return;
      var p = rep[a.up] || a.up;
      if (p !== id && R[p]) out.push({ a: p, b: id, k: "under", live: false, f5: true });
    });
    // M7 Step 9c (C): an outside helper's dotted line from its supervisor's side, no arrowhead, never lit
    (team.helpers || []).forEach(function (id) {
      var p = rep[team.by[id].up] || team.by[id].up;
      if (R[id] && R[p] && p !== id) out.push({ a: p, b: id, k: "under", live: false, helper: true });
    });
    return out;
  }

  // The grid router (section 6, engine3's E.route): 6 px cells; boxes blocked with 5 px clear, the space
  // where a column's sub-agents hang too; no run within 4 px of a frame edge; frame labels blocked + 3;
  // a lane beside a box + 0.6, a bend 30, a frame not its own + 2, a run on its own track 0.25. Two
  // different lines never share a lane or the lane next to it (12 px apart); one source's lines of one
  // kind (the key is source + kind, never lit, so a line never jumps when a box starts or stops working)
  // share one trunk or keep 12 px apart; crossing is fine. Ports: top and bottom edges at the centre,
  // +-16, +-32; sides at top + 30, 46, 62. Fixed lines: a worker to its first reviewer at column left + 10
  // (hand-off) and + 20 (review) when a stack hangs there, else centre and centre + 16; launch lines at
  // column left + indent - 12 to the child's top + 18. A short step under 16 px at either end is removed.
  // Fallbacks in order, each counted: strict spaced, strict with a + 30 near cost, free.
  function routeGrid(Gm, lines) {
    var tStart = window.performance.now(), tSetup = tStart, pops = 0;
    var R = Gm.R, GW = Math.ceil(Gm.W / CELL) + 1, GH = Math.ceil(Gm.H / CELL) + 1, NC = GW * GH;
    var blocked = new Uint8Array(NC), noH = new Uint8Array(NC), noV = new Uint8Array(NC);
    var occH = new Int32Array(NC).fill(-1), occV = new Int32Array(NC).fill(-1), occX = new Int32Array(NC).fill(-1);
    function ci(x) { return Math.floor(x / CELL); }
    function cc(i) { return i * CELL + CELL / 2; }
    function idx(i, j) { return j * GW + i; }
    function blockRect(l, t, r, b) {
      for (var j = Math.max(0, ci(t - CELL)); j <= Math.min(GH - 1, ci(b + CELL)); j++)
        for (var i = Math.max(0, ci(l - CELL)); i <= Math.min(GW - 1, ci(r + CELL)); i++)
          if (cc(i) > l && cc(i) < r && cc(j) > t && cc(j) < b) blocked[idx(i, j)] = 1;
    }
    Object.keys(R).forEach(function (id) { var n = R[id]; blockRect(n.l - CLEAR, n.t - CLEAR, n.r + CLEAR, n.b + CLEAR); });
    (Gm.zones || []).forEach(function (z) { blockRect(z.l - CLEAR, z.t, z.r + CLEAR, z.b + CLEAR); });
    Gm.frames.forEach(function (f) {
      if (f.labRect) blockRect(f.labRect.l - 3, f.labRect.t - 3, f.labRect.r + 3, f.labRect.b + 3);
      var i0 = Math.max(0, ci(f.l - 10)), i1 = Math.min(GW - 1, ci(f.r + 10)), j0 = Math.max(0, ci(f.t - 10)), j1 = Math.min(GH - 1, ci(f.b + 10));
      for (var i = i0; i <= i1; i++) for (var j = j0; j <= j1; j++) {
        var x = cc(i), y = cc(j), c = idx(i, j);
        if (x >= f.l - 4 && x <= f.r + 4 && (Math.abs(y - f.t) <= 4 || Math.abs(y - f.b) <= 4)) noH[c] = 1;
        if (y >= f.t - 4 && y <= f.b + 4 && (Math.abs(x - f.l) <= 4 || Math.abs(x - f.r) <= 4)) noV[c] = 1;
      }
    });
    var frameAt = new Int16Array(NC);
    Gm.frames.forEach(function (f, fi) {
      for (var j = Math.max(0, ci(f.t)); j <= Math.min(GH - 1, ci(f.b)); j++)
        for (var i = Math.max(0, ci(f.l)); i <= Math.min(GW - 1, ci(f.r)); i++)
          if (cc(i) > f.l && cc(i) < f.r && cc(j) > f.t && cc(j) < f.b) frameAt[idx(i, j)] = fi + 1;
    });
    var hug = new Uint8Array(NC);
    for (var hj = 0; hj < GH; hj++) for (var hi = 0; hi < GW; hi++) {
      var hc = idx(hi, hj);
      if (blocked[hc]) continue;
      for (var dj = -2; dj <= 2 && !hug[hc]; dj++) for (var di = -2; di <= 2; di++) {
        var ii = hi + di, jj = hj + dj;
        if (ii >= 0 && jj >= 0 && ii < GW && jj < GH && blocked[idx(ii, jj)]) { hug[hc] = 1; break; }
      }
    }
    var own = {}, keys = {}, nk = 0, ownCells = [], ownList = [];
    function keyOf(s) { if (!(s in keys)) keys[s] = nk++; return keys[s]; }
    // ownCells[key]: how many cells a key's lines already run on (never fewer), for the search's guess;
    // ownList[key]: those cells, for the track field (round 2, f)
    function ownCell(key, c) { ownCells[key] = (ownCells[key] || 0) + 1; (ownList[key] = ownList[key] || []).push(c); }
    function markSeg(x0, y0, x1, y1, key) {
      if (x0 === x1) { var i = ci(x0); for (var j = ci(Math.min(y0, y1)); j <= ci(Math.max(y0, y1)); j++) if (j >= 0 && j < GH) { occV[idx(i, j)] = key; ownCell(key, idx(i, j)); } }
      else { var jj = ci(y0); for (var ii = ci(Math.min(x0, x1)); ii <= ci(Math.max(x0, x1)); ii++) if (ii >= 0 && ii < GW) { occH[idx(ii, jj)] = key; ownCell(key, idx(ii, jj)); } }
    }
    // Round 2 (f): a tighter guess for a line whose key already has lines on the map (the pipes: a skeptic's
    // twenty reviews). The old bound, 0.25 a cell everywhere once the track is long, made the search
    // explore most of the chart. F[c] is the least a path from cell c can cost when it joins the key's own
    // track: the full-price walk to the nearest track cell plus a quarter a cell from there to the goals'
    // box (an L1 distance field with per-cell offsets, four sweeps over the grid). It is never above the
    // true cost, so the routes are the same as before; only fewer cells are looked at.
    var F = new Float32Array(NC), hasF = false;
    function trackField(key, gi0, gi1, gj0, gj1) {
      var lst = ownList[key];
      hasF = false;
      if (!lst || !lst.length) return;
      F.fill(1e9);
      for (var q = 0; q < lst.length; q++) {
        var c = lst[q], i = c % GW, j = (c - i) / GW;
        var v = 0.25 * (Math.max(0, gi0 - i, i - gi1) + Math.max(0, gj0 - j, j - gj1));
        if (v < F[c]) F[c] = v;
      }
      var ii, jj, base, prev, x, y, c2;
      for (jj = 0; jj < GH; jj++) {
        base = jj * GW; prev = F[base];
        for (ii = 1; ii < GW; ii++) { x = F[base + ii]; y = prev + 1; if (y < x) { F[base + ii] = y; prev = y; } else prev = x; }
        prev = F[base + GW - 1];
        for (ii = GW - 2; ii >= 0; ii--) { x = F[base + ii]; y = prev + 1; if (y < x) { F[base + ii] = y; prev = y; } else prev = x; }
      }
      for (ii = 0; ii < GW; ii++) {
        prev = F[ii];
        for (jj = 1; jj < GH; jj++) { c2 = jj * GW + ii; x = F[c2]; y = prev + 1; if (y < x) { F[c2] = y; prev = y; } else prev = x; }
        prev = F[(GH - 1) * GW + ii];
        for (jj = GH - 2; jj >= 0; jj--) { c2 = jj * GW + ii; x = F[c2]; y = prev + 1; if (y < x) { F[c2] = y; prev = y; } else prev = x; }
      }
      hasF = true;
    }
    // Round 2 (d): the cells of a line's last 12 px into its box, where its arrowhead sits, are a wall no
    // other line may route through (WALL in occX is never free); the cells of a line's exit stub are its
    // own lane. So no line runs through another line's arrowhead, and lanes keep 12 px from a stub.
    var WALL = -2;
    function stub(x, y, vertical, key, isWall) {
      var c;
      if (vertical) {
        var i = ci(x);
        if (i < 0 || i >= GW) return;
        for (var j = Math.max(0, ci(y - 12)); j <= Math.min(GH - 1, ci(y + 12)); j++) {
          c = idx(i, j);
          if (isWall) occX[c] = WALL; else if (occX[c] === -1) occX[c] = key;
          if (occV[c] === -1) { occV[c] = key; ownCell(key, c); }
        }
      } else {
        var jj = ci(y);
        if (jj < 0 || jj >= GH) return;
        for (var ii = Math.max(0, ci(x - 12)); ii <= Math.min(GW - 1, ci(x + 12)); ii++) {
          c = idx(ii, jj);
          if (isWall) occX[c] = WALL; else if (occX[c] === -1) occX[c] = key;
          if (occH[c] === -1) { occH[c] = key; ownCell(key, c); }
        }
      }
    }
    var paths = [];
    Gm.fixed.forEach(function (f) {
      if (f.k === "col") {
        var W = R[f.w], Rv = R[f.r], kh = keyOf("fix:" + f.w + ":h"), kr = keyOf("fix:" + f.r + ":r");
        if (!W || !Rv) return;
        markSeg(f.xh, W.b, f.xh, Rv.t, kh); markSeg(f.xr, Rv.t, f.xr, W.b, kr);
        stub(f.xh, Rv.t, true, kh, true); stub(f.xr, W.b, true, kr, true);
      } else if (f.k === "launch") {
        // 9c (B): one parent's launch lines at one x are one trunk, so they share one key
        var c = R[f.b], p = R[f.a], lk = "launch:" + f.a + ":" + f.x, key = keyOf(lk);
        if (!p || !c) return;
        markSeg(f.x, p.b, f.x, c.t + 18, key); markSeg(f.x, c.t + 18, c.l, c.t + 18, key);
        paths.push({ pts: [[f.x, p.b], [f.x, c.t + 18], [c.l, c.t + 18]], k: "under", a: f.a, b: f.b, key: lk, fixed: true });
      }
    });
    lines.forEach(function (ln) {
      if (!ln.fixed) return;
      var f = ln.fixed, W = R[f.w], Rv = R[f.r];
      if (!W || !Rv) return;
      var pts = ln.k === "hand" ? [[f.xh, W.b], [f.xh, Rv.t]] : [[f.xr, Rv.t], [f.xr, W.b]];
      paths.push({ pts: pts, k: ln.k, a: ln.a, b: ln.b, live: ln.live, unused: ln.unused, key: "fix:" + (ln.k === "hand" ? f.w + ":h" : f.r + ":r"), fixed: true });
    });
    // 9c round 2: a lead's line to a later part of its group has one end cell (above the part's frame, at its
    // centre + 40); it is that line's own lane before any line is routed, so a line routed first (the owner's
    // line to the lead) never runs over it and forces the part line onto its track
    lines.forEach(function (ln) {
      if (ln.frame && !ln.fixed) stub(cc(ci((ln.frame.l + ln.frame.r) / 2 + 40)), ln.frame.t, true, keyOf(ln.a + ":" + ln.k), false);
    });
    // ports: [cell i, j, dir (0 right, 1 down, 2 left, 3 up) leaving the box, edge point x, y, cost]
    var DX = [1, 0, -1, 0], DY = [0, 1, 0, -1];
    function ports(n, which, frameEnd) {
      var out = [];
      if (frameEnd) {
        var fx = ci((frameEnd.l + frameEnd.r) / 2 + 40);
        out.push([fx, ci(frameEnd.t - CELL), 3, cc(fx), frameEnd.t, 0]);
        return out;
      }
      var offs = [0, 16, -16, 32, -32];
      if (which.indexOf("B") >= 0) offs.forEach(function (d, q) { var i = ci(n.cx + d); out.push([i, ci(n.b + CLEAR) + 1, 1, cc(i), n.b, q]); });
      if (which.indexOf("T") >= 0) offs.forEach(function (d, q) { var i = ci(n.cx + d); out.push([i, ci(n.t - CLEAR) - 1, 3, cc(i), n.t, q]); });
      if (which.indexOf("H") >= 0) { var ih = ci(n.r - 18); out.push([ih, ci(n.t - CLEAR) - 1, 3, cc(ih), n.t, 0]); }
      // round 2 (e): the side ports are top + 30, 46, 62 (and 78 on a box tall enough), 10 px clear of the
      // bottom; a box too short for any takes its middle. The seventh field is the port's exact y: the line's
      // last run is moved onto it once routed (exactSides), so a side head sits at + 30, not at the 6 px cell.
      var sides = [30, 46, 62, 78].filter(function (d) { return n.h >= d + 10; });
      if (!sides.length) sides = [n.h / 2];
      sides.forEach(function (d, q) {
        var j = ci(n.t + d);
        if (which.indexOf("R") >= 0) out.push([ci(n.r + CLEAR) + 1, j, 0, n.r, cc(j), 6 + q, n.t + d]);
        if (which.indexOf("L") >= 0) out.push([ci(n.l - CLEAR) - 1, j, 2, n.l, cc(j), 6 + q, n.t + d]);
      });
      return out.filter(function (p) { return p[0] >= 0 && p[1] >= 0 && p[0] < GW && p[1] < GH && !blocked[idx(p[0], p[1])]; });
    }
    var heap = makeHeap();
    // A* over (cell, direction) states (the same routes as a plain shortest-path search: the guess never
    // goes above the true cost); dist, prev and the goal and start marks are reset lazily by generation
    // (no fill of the whole grid per line).
    var dist = new Float64Array(NC * 4), prev = new Int32Array(NC * 4), gen = new Int32Array(NC * 4), curGen = 0;
    var goalGen = new Int32Array(NC * 4), startGen = new Int32Array(NC * 4), ownFrame = new Uint8Array(Gm.frames.length + 1);
    function free(o, key) { return o === -1 || o === key; }
    // Round 2 (d): a port is open to a line only when the cells of its stub (from the box edge to the port
    // cell, where the arrowhead sits) hold no other line, so a line never ends across a line drawn before it
    function portFree(p, key) {
      var c = idx(p[0], p[1]);
      if (!free(occX[c], key)) return false;
      var ver = p[2] % 2 === 1, n = 0;
      if (ver) { for (var j = Math.min(p[1], ci(p[4])); j <= Math.max(p[1], ci(p[4])); j++) { n = idx(p[0], j); if (!free(occX[n], key) || !free(occH[n], key) || !free(occV[n], key)) return false; } }
      else { for (var i = Math.min(p[0], ci(p[3])); i <= Math.max(p[0], ci(p[3])); i++) { n = idx(i, p[1]); if (!free(occX[n], key) || !free(occH[n], key) || !free(occV[n], key)) return false; } }
      return true;
    }
    function search(src, dst, key, strict, spaced, win) {
      curGen++; heap.clear();
      var i0 = win ? win[0] : 0, i1 = win ? win[1] : GW - 1, j0 = win ? win[2] : 0, j1 = win ? win[3] : GH - 1;
      var goal = {}, gi = [], gj = [];
      dst.forEach(function (p) {
        var c = idx(p[0], p[1]);
        if (!strict || portFree(p, key)) { var gs = c * 4 + ((p[2] + 2) % 4); goal[gs] = p; goalGen[gs] = curGen; gi.push(p[0]); gj.push(p[1]); }
      });
      if (!gi.length) return null;
      // never above the true cost: one a cell to the goals' box, less 0.75 for each cell that could be on
      // this key's own track (at most the cells its lines already run on), plus the bends that are sure
      // to come (one when every goal is off this line, two when every goal lies behind), 30 each
      var gi0 = Math.min.apply(null, gi), gi1 = Math.max.apply(null, gi), gj0 = Math.min.apply(null, gj), gj1 = Math.max.apply(null, gj);
      var oc0 = ownCells[key] || 0, useF = hasF;
      function guess(s) {
        var c = s >> 2, dir = s & 3, i = c % GW, j = (c - i) / GW;
        var d = Math.max(0, gi0 - i, i - gi1) + Math.max(0, gj0 - j, j - gj1), off, behind;
        if (dir % 2 === 0) { off = j < gj0 || j > gj1; behind = dir === 0 ? gi1 < i : gi0 > i; }
        else { off = i < gi0 || i > gi1; behind = dir === 1 ? gj1 < j : gj0 > j; }
        var h = d - 0.75 * Math.min(d, oc0);
        // the track field (round 2, f): the larger of two bounds that are both never above the true cost
        if (useF) { var f2 = F[c]; if (f2 > d) f2 = d; if (f2 > h) h = f2; }
        return h + 30 * ((off ? 1 : 0) + (behind ? (off ? 1 : 2) : 0));
      }
      src.forEach(function (p) {
        var c = idx(p[0], p[1]), s = c * 4 + p[2];
        startGen[s] = curGen;
        if (strict && !portFree(p, key)) return;
        if (gen[s] !== curGen || p[5] < dist[s]) { dist[s] = p[5]; prev[s] = -1; gen[s] = curGen; heap.push(s, p[5] + guess(s), p[5]); }
      });
      while (heap.size()) {
        var sg = heap.peekG(), s = heap.pop(), d0 = dist[s];
        pops++;
        if (sg > d0 + 1e-9) continue;                    // a stale entry: a shorter way was found since
        if (goalGen[s] === curGen) return { end: s, port: goal[s] };
        var c = s >> 2, dir = s & 3, i = c % GW, j = (c - i) / GW;
        var noBend = startGen[s] === curGen || (strict && !(free(occH[c], key) && free(occV[c], key) && free(occX[c], key)));
        for (var nd = 0; nd < 4; nd++) {
          if (nd === (dir + 2) % 4) continue;
          var bend = nd % 2 !== dir % 2;
          if (bend && noBend) continue;
          var ni = i + DX[nd], nj = j + DY[nd];
          if (ni < i0 || nj < j0 || ni > i1 || nj > j1) continue;
          var n = idx(ni, nj);
          if (blocked[n]) continue;
          var hor = nd % 2 === 0;
          if (hor ? noH[n] : noV[n]) continue;
          var oc = hor ? occH[n] : occV[n];
          if (strict && (!free(oc, key) || !free(occX[n], key))) continue;
          var near = false;
          if (strict) {
            var nb1 = hor ? (nj > 0 ? occH[n - GW] : -1) : (ni > 0 ? occV[n - 1] : -1);
            var nb2 = hor ? (nj < GH - 1 ? occH[n + GW] : -1) : (ni < GW - 1 ? occV[n + 1] : -1);
            near = !free(nb1, key) || !free(nb2, key) || (oc !== key && (nb1 === key || nb2 === key));
            if (near && spaced) continue;
          }
          var step = oc === key ? 0.25 : 1;
          if (strict && !spaced && near) step += 30;
          if (frameAt[n] && !ownFrame[frameAt[n]]) step += 2;
          if (hug[n]) step += 0.6;
          var ns = n * 4 + nd, nd2 = d0 + step + (bend ? 30 : 0);
          if (goalGen[ns] === curGen) nd2 += goal[ns][5];
          if (gen[ns] !== curGen || nd2 < dist[ns]) { dist[ns] = nd2; prev[ns] = s; gen[ns] = curGen; heap.push(ns, nd2 + guess(ns), nd2); }
        }
      }
      return null;
    }
    function trace(res) {
      var cells = [], s = res.end;
      while (s !== -1) { cells.push(s); s = prev[s]; }
      cells.reverse();
      return cells;
    }
    function clearRun(p0, p1, ends) {
      var l = Math.min(p0[0], p1[0]), r = Math.max(p0[0], p1[0]), t = Math.min(p0[1], p1[1]), bb = Math.max(p0[1], p1[1]);
      return !Object.keys(R).some(function (id) { if (ends.indexOf(id) >= 0) return false; var n = R[id]; return r > n.l - 3 && l < n.r + 3 && bb > n.t - 3 && t < n.b + 3; });
    }
    function jog(p, q, r2, s2) {
      var v = p[0] === q[0] && r2[0] === s2[0] && q[1] === r2[1], h = p[1] === q[1] && r2[1] === s2[1] && q[0] === r2[0];
      var len = Math.abs(r2[0] - q[0]) + Math.abs(r2[1] - q[1]);
      return len < 16 && (v || h) ? (v ? "v" : "h") : null;
    }
    // a short step just before a line's end (or just after its start) goes: the line drops straight into
    // its box on the lane it came in on, when that point is on the box's edge 12 px clear of the corners
    // and the straight run meets no other box
    function dejog(q, A, B, kid) {
      var n = q.length, ends = [A ? A.id : "", B ? B.id : ""];
      if (B && n >= 4) {
        var a = q[n - 4], b = q[n - 3], c = q[n - 2], e = q[n - 1], k = jog(a, b, c, e), ne = null;
        if (k === "v" && b[0] > B.l + 12 && b[0] < B.r - 12) ne = [b[0], e[1]];
        if (k === "h" && b[1] > B.t + 12 && b[1] < B.b - 12) ne = [e[0], b[1]];
        if (ne && clearRun(b, ne, ends)) q = q.slice(0, n - 3).concat([ne]);
      }
      n = q.length;
      if (A && n >= 4) {
        var s0 = q[0], s1 = q[1], s2 = q[2], s3 = q[3], k2 = jog(s0, s1, s2, s3), ns = null;
        if (k2 === "v" && s2[0] > A.l + 12 && s2[0] < A.r - 12) ns = [s2[0], s0[1]];
        if (k2 === "h" && s2[1] > A.t + 12 && s2[1] < A.b - 12) ns = [s0[0], s2[1]];
        if (ns && clearRun(ns, s2, ends)) q = [ns].concat(q.slice(2));
      }
      // a short step mid-line between two runs going the same way (a zigzag): the shorter run moves onto
      // the other's line, when the moved run keeps its way, stays clear of boxes and takes no lane another
      // line runs on or beside
      q = simplify(q);
      var changed = true, guard = 0;
      while (changed && guard++ < 8) {
        changed = false; n = q.length;
        for (var i = 1; i + 2 < n && !changed; i++) {
          var k3 = jog(q[i - 1], q[i], q[i + 1], q[i + 2]);
          if (!k3) continue;
          var len1 = Math.abs(q[i][0] - q[i - 1][0]) + Math.abs(q[i][1] - q[i - 1][1]);
          var len2 = Math.abs(q[i + 2][0] - q[i + 1][0]) + Math.abs(q[i + 2][1] - q[i + 1][1]);
          if (len1 <= len2 && i >= 2) {
            var p0 = q[i - 2], a2 = k3 === "v" ? [q[i + 1][0], q[i - 1][1]] : [q[i - 1][0], q[i + 1][1]];
            var same1 = k3 === "v" ? Math.sign(a2[0] - p0[0]) === Math.sign(q[i - 1][0] - p0[0]) : Math.sign(a2[1] - p0[1]) === Math.sign(q[i - 1][1] - p0[1]);
            if (same1 && clearRun(p0, a2, ends) && clearRun(a2, q[i + 1], ends) && laneFree(p0, a2, kid) && laneFree(a2, q[i + 1], kid)) { q.splice(i - 1, 3, a2); changed = true; }
          } else if (len1 > len2 && i + 3 < n) {
            var p3 = q[i + 3], e2 = k3 === "v" ? [q[i][0], q[i + 2][1]] : [q[i + 2][0], q[i][1]];
            var same2 = k3 === "v" ? Math.sign(p3[0] - e2[0]) === Math.sign(p3[0] - q[i + 2][0]) : Math.sign(p3[1] - e2[1]) === Math.sign(p3[1] - q[i + 2][1]);
            if (same2 && clearRun(q[i], e2, ends) && clearRun(e2, p3, ends) && laneFree(q[i], e2, kid) && laneFree(e2, p3, kid)) { q.splice(i + 1, 2, e2); changed = true; }
          }
        }
        if (changed) q = simplify(q);
      }
      return q;
    }
    // Round 2 (d): a line that would end in a zigzag (a step under 16 px just before its last run, both runs
    // going the same way) takes another free port on the same side of its box, the nearest one at least
    // 16 px from that step, when the new step and the new last run stay clear of boxes and other lines
    function endPort(q, ep, dst, A, B, kid) {
      var n = q.length;
      if (n < 4 || !ep) return null;
      var a = q[n - 4], b = q[n - 3], c = q[n - 2], e = q[n - 1], k = jog(a, b, c, e);
      if (!k) return null;
      var side = ep[2] % 2 === 0;
      if ((k === "h") !== side) return null;
      var w = side ? 0 : 1;
      if (Math.sign(b[w] - a[w]) !== Math.sign(e[w] - c[w])) return null;
      var ends = [A.id, B.id], best = null;
      dst.forEach(function (p) {
        if (p === ep || p[2] !== ep[2] || (side ? p[0] !== ep[0] : p[1] !== ep[1]) || !portFree(p, kid)) return;
        var v = side ? (p[6] !== undefined ? p[6] : p[4]) : p[3], d = Math.abs(v - (side ? b[1] : b[0]));
        if (d < 16) return;
        var m = side ? [b[0], v] : [v, b[1]], z = side ? [p[3], v] : [v, p[4]];
        if (!clearRun(b, m, ends) || !clearRun(m, z, ends) || !laneFree(b, m, kid) || !laneFree(m, z, kid)) return;
        if (!best || d < best.d) best = { d: d, pts: q.slice(0, n - 2).concat([m, z]), port: p };
      });
      return best;
    }
    // Round 2 (e): a line that leaves or enters a box side runs its first or last run at the port's exact
    // height (top + 30, 46, 62, 78), moved at most 3 px from the 6 px cell's centre it was routed on, inside
    // that same cell. Returns the runs it moved ({i: the run's first point, y0: the cell centre}) for
    // keepPipes below.
    function exactSides(q, sp, ep) {
      var n = q.length, moved = [];
      if (n < 2) return moved;
      var se = sp && sp[2] % 2 === 0 && sp[6] !== undefined, ee = ep && ep[2] % 2 === 0 && ep[6] !== undefined;
      function flat(i) { return Math.abs(q[i][1] - q[i + 1][1]) < 0.01; }
      function snap(i, y) { moved.push({ i: i, y0: q[i][1] }); q[i] = [q[i][0], y]; q[i + 1] = [q[i + 1][0], y]; }
      if (n === 2) {
        if (se && ee && Math.abs(sp[6] - ep[6]) < 0.01 && flat(0)) snap(0, sp[6]);
        return moved;
      }
      if (ee && flat(n - 2) && Math.abs(q[n - 1][0] - ep[3]) < 0.01) snap(n - 2, ep[6]);
      if (se && flat(0) && Math.abs(q[0][0] - sp[3]) < 0.01) snap(0, sp[6]);
      return moved;
    }
    // M7 Step 8 round 2: lines of one key (one box's hand-offs, or its reviews) share one track, a pipe.
    // When exactSides moved one of them off the cell centre that another line of the same key still runs
    // on (over more than 8 px), the two would be drawn 1 to 3 px apart, a doubled line (the 96 px boxes
    // brought it out: one project's split view, the 30 team at 320). That run goes back to the cell
    // centre, so the pipe stays one line; its end stays on the same box side, in the same cell.
    // 9c round 2 (N3): it goes back too when the move brought it under 10 px from another line's parallel
    // run that was 10 px or more from the cell centre (one big team's shape: 12 px lanes drawn 9 px apart).
    function keepPipes(paths) {
      paths.forEach(function (p) {
        (p.snaps || []).forEach(function (m) {
          var a = p.pts[m.i], b = p.pts[m.i + 1], l = Math.min(a[0], b[0]), r = Math.max(a[0], b[0]), y = a[1];
          var shared = paths.some(function (o) {
            if (o === p) return false;
            for (var k = 0; k < o.pts.length - 1; k++) {
              var c = o.pts[k], d = o.pts[k + 1];
              if (Math.abs(c[1] - d[1]) >= 0.01 || Math.min(r, Math.max(c[0], d[0])) - Math.max(l, Math.min(c[0], d[0])) <= 8) continue;
              if (o.key === p.key ? Math.abs(c[1] - m.y0) < 0.01 : Math.abs(c[1] - y) < 10 && Math.abs(c[1] - m.y0) >= 10) return true;
            }
            return false;
          });
          if (shared) { p.pts[m.i] = [a[0], m.y0]; p.pts[m.i + 1] = [b[0], m.y0]; }
        });
        delete p.snaps;
      });
    }
    // the cells of a run, and the lanes beside them, hold no other line
    function laneFree(p0, p1, kid) {
      var ver = Math.abs(p0[0] - p1[0]) < 0.01;
      if (ver) {
        var i = ci(p0[0]);
        for (var j = ci(Math.min(p0[1], p1[1])); j <= ci(Math.max(p0[1], p1[1])); j++) {
          if (j < 0 || j >= GH) continue;
          for (var di = -1; di <= 1; di++) { var ii = i + di; if (ii >= 0 && ii < GW && !free(occV[idx(ii, j)], kid)) return false; }
        }
      } else {
        var jj = ci(p0[1]);
        for (var i2 = ci(Math.min(p0[0], p1[0])); i2 <= ci(Math.max(p0[0], p1[0])); i2++) {
          if (i2 < 0 || i2 >= GW) continue;
          for (var dj = -1; dj <= 1; dj++) { var j2 = jj + dj; if (j2 >= 0 && j2 < GH && !free(occH[idx(i2, j2)], kid)) return false; }
        }
      }
      return true;
    }
    var used = {}, exitOf = {}, forced = 0, crowded = 0, winFail = 0, slow = [];
    tSetup = window.performance.now();
    lines.forEach(function (ln) {
      if (ln.fixed) return;
      var A = R[ln.a], B = ln.frame ? null : R[ln.b];
      if (!A || (!B && !ln.frame)) return;
      // 9c (C): a helper's dotted line keeps its own trunk, never shared with a thin line of its source
      var key = ln.a + ":" + (ln.helper ? "helper" : ln.k), kid = keyOf(key);
      var tgt = ln.frame ? { t: ln.frame.t, b: ln.frame.t, cy: ln.frame.t } : B;
      var down = tgt.t > A.b, up = tgt.b < A.t;
      var sw = ln.a === "owner" ? "BLR" : (down ? "BLR" : up ? "TLR" : "LRBT");
      var tw = ln.frame ? "" : (B.band === "head" && ln.k === "under" ? "HLR" : (down ? "TLR" : up ? "BLR" : "LRTB"));
      var src = ports(A, sw);
      if (exitOf[key]) src = [exitOf[key]].concat(src.map(function (p) { var q = p.slice(); q[5] += 30; return q; }));
      var dst = ports(B, tw, ln.frame).filter(function (p) { return !used[ln.b + ":" + p[0] + ":" + p[1]]; });
      ownFrame.fill(0);
      Gm.frames.forEach(function (f, fi) {
        [A, B || ln.frame].forEach(function (n) { if (n && n.l >= f.l && n.r <= f.r && n.t >= f.t && n.b <= f.b) ownFrame[fi + 1] = 1; });
      });
      // the search runs first in a window 150 px around the two ends (most lines are short), then over
      // the whole chart, then with the two fallbacks
      var bx = ln.frame ? ln.frame : B, m = 150 / CELL;
      var win = [Math.max(0, Math.floor(Math.min(A.l, bx.l) / CELL) - m), Math.min(GW - 1, Math.ceil(Math.max(A.r, bx.r) / CELL) + m),
                 Math.max(0, Math.floor(Math.min(A.t, bx.t) / CELL) - m), Math.min(GH - 1, Math.ceil(Math.max(A.b, bx.b) / CELL) + m)];
      // the track field for this line's guess, over every port of its box (the widest goal set, so the
      // field is never above the cost of any of the searches below)
      var all = ports(B, tw, ln.frame), fi0 = Infinity, fi1 = -Infinity, fj0 = Infinity, fj1 = -Infinity;
      all.forEach(function (p) { fi0 = Math.min(fi0, p[0]); fi1 = Math.max(fi1, p[0]); fj0 = Math.min(fj0, p[1]); fj1 = Math.max(fj1, p[1]); });
      if (all.length) trackField(kid, fi0, fi1, fj0, fj1); else hasF = false;
      var pops0 = pops, stage = "win";
      var res = search(src, dst, kid, true, true, win), strict = true;
      if (!res) { res = search(src, dst, kid, true, true, null); stage = "full"; winFail++; }
      if (!res) { res = search(src, dst, kid, true, false, null); crowded++; stage = "crowded"; }
      if (!res) { res = search(src, dst, kid, false, false, null); strict = false; forced++; stage = "forced"; }
      slow.push([pops - pops0, stage, key, ln.b]);
      if (!res) {
        // no route at all (every port cell blocked): the line is still drawn, as one elbow from the first
        // port (or the box's bottom centre) to the target's first port (or its top centre), counted as forced
        var sp0 = src[0] || [0, 0, 1, A.cx, A.b, 0], dst0 = ports(B, tw, ln.frame), ep0 = dst0[0] || (B ? [0, 0, 3, B.cx, B.t, 0] : [0, 0, 3, (ln.frame.l + ln.frame.r) / 2 + 40, ln.frame.t, 0]);
        if (!src.length) forced++;
        paths.push({ pts: simplify([[sp0[3], sp0[4]], [sp0[3], ep0[4]], [ep0[3], ep0[4]]]), k: ln.k, a: ln.a, b: ln.b, live: ln.live, unused: ln.unused,
                     key: key, forced: true, toFrame: !!ln.frame, f5: !!ln.f5, helper: !!ln.helper });
        return;
      }
      var cells = trace(res);
      var c0 = cells[0] >> 2, sp = src.filter(function (p) { return idx(p[0], p[1]) === c0 && p[2] === (cells[0] & 3); })[0] || src[0];
      if (!exitOf[key]) exitOf[key] = sp;
      var pts = [[sp[3], sp[4]]];
      cells.forEach(function (s) { var c = s >> 2, i = c % GW, j = (c - i) / GW; pts.push([cc(i), cc(j)]); });
      var ep = res.port;
      pts.push([ep[3], ep[4]]);
      var fresh = 0;
      for (var q = 0; q < cells.length; q++) {
        var c = cells[q] >> 2, d = cells[q] & 3;
        if (q > 0) {
          var pc = cells[q - 1] >> 2;
          if (d % 2 === 0) { if (occH[c] !== kid) { fresh++; ownCell(kid, c); } if (occH[pc] !== kid) { fresh++; ownCell(kid, pc); } occH[c] = kid; occH[pc] = kid; }
          else { if (occV[c] !== kid) { fresh++; ownCell(kid, c); } if (occV[pc] !== kid) { fresh++; ownCell(kid, pc); } occV[c] = kid; occV[pc] = kid; }
        }
        if (q > 0 && (cells[q - 1] & 3) % 2 !== d % 2) occX[cells[q - 1] >> 2] = kid;
      }
      occX[cells[0] >> 2] = kid; occX[cells[cells.length - 1] >> 2] = kid;
      var fin = dejog(simplify(pts), A, B, kid);
      if (B) { var alt = endPort(fin, ep, dst, A, B, kid); if (alt) { fin = alt.pts; ep = alt.port; } }
      var snaps = exactSides(fin, sp, ep);
      // the route as drawn (a short step may have moved onto its lane) holds its cells; its exit stub is its
      // own lane and its arrowhead's cells are a wall (round 2, d)
      for (var fi = 0; fi < fin.length - 1; fi++) markSeg(fin[fi][0], fin[fi][1], fin[fi + 1][0], fin[fi + 1][1], kid);
      if (fin.length > 1) {
        var e0 = fin[0], e1 = fin[1], en = fin[fin.length - 1], em = fin[fin.length - 2];
        stub(e0[0], e0[1], Math.abs(e1[0] - e0[0]) < 0.01, kid, false);
        if (!ln.frame) stub(en[0], en[1], Math.abs(em[0] - en[0]) < 0.01, kid, ln.k !== "under");
      }
      used[ln.b + ":" + ep[0] + ":" + ep[1]] = 1;
      paths.push({ pts: fin, k: ln.k, a: ln.a, b: ln.b, live: ln.live, unused: ln.unused, key: key, forced: !strict, toFrame: !!ln.frame, f5: !!ln.f5,
                   snaps: snaps, helper: !!ln.helper });
    });
    keepPipes(paths);
    slow.sort(function (x, y) { return y[0] - x[0]; });
    return { paths: paths, forced: forced, crowded: crowded,
             stats: { pops: pops, setupMs: +(tSetup - tStart).toFixed(1), searchMs: +(window.performance.now() - tSetup).toFixed(1), cells: NC,
                      winFail: winFail, slow: slow.slice(0, 6) } };
  }

  function simplify(pts) {
    var out = [pts[0]];
    for (var i = 1; i < pts.length; i++) {
      var p = pts[i], q = out[out.length - 1];
      if (Math.abs(p[0] - q[0]) < 0.01 && Math.abs(p[1] - q[1]) < 0.01) continue;
      if (out.length >= 2) {
        var r = out[out.length - 2];
        if ((Math.abs(r[0] - q[0]) < 0.01 && Math.abs(q[0] - p[0]) < 0.01) || (Math.abs(r[1] - q[1]) < 0.01 && Math.abs(q[1] - p[1]) < 0.01)) { out[out.length - 1] = p; continue; }
      }
      out.push(p);
    }
    // the stub from a port cell to the box edge can leave a 1 to 3 px jog: square it off
    for (var k = 1; k < out.length; k++) {
      var a = out[k - 1], b = out[k];
      if (a[0] !== b[0] && a[1] !== b[1]) {
        if (Math.abs(a[0] - b[0]) < 4) b[0] = a[0]; else if (Math.abs(a[1] - b[1]) < 4) b[1] = a[1];
      }
    }
    return out;
  }

  // The search's queue of (key, value to order by, the cost so far g) entries, popped lowest value first.
  // Round 2 (f): a bucket queue (Dial's) in place of the binary heap, O(1) a push and a pop. Every cost
  // the router adds is a multiple of 0.05 (a cell 1 or 0.25, beside a box 0.6, a frame 2, a bend 30, a
  // port 0 to 9), so a value's bucket is round(value x 20) and entries in one bucket have the same value.
  // The cursor steps back when a push lands below it (the guess is not always consistent), so the order
  // popped is the same lowest-first order as the heap's. Its arrays are kept across searches.
  var Q = null;
  function makeHeap() {
    if (Q) return Q;
    var cap = 1 << 16, nb = 1 << 15;
    var eK = new Int32Array(cap), eG = new Float64Array(cap), eN = new Int32Array(cap);
    var head = new Int32Array(nb).fill(-1), n = 0, live = 0, cur = 0, hi = -1;
    function growE() {
      var c2 = cap * 2, k2 = new Int32Array(c2), g2 = new Float64Array(c2), n2 = new Int32Array(c2);
      k2.set(eK); g2.set(eG); n2.set(eN); eK = k2; eG = g2; eN = n2; cap = c2;
    }
    function growB(b) {
      var nb2 = nb;
      while (nb2 <= b) nb2 *= 2;
      var h2 = new Int32Array(nb2).fill(-1);
      h2.set(head); head = h2; nb = nb2;
    }
    function settle() { while (cur <= hi && head[cur] === -1) cur++; }
    Q = {
      clear: function () { for (var b = 0; b <= hi && b < nb; b++) head[b] = -1; n = 0; live = 0; cur = 0; hi = -1; },
      size: function () { return live; },
      peekG: function () { settle(); return eG[head[cur]]; },
      push: function (key, val, cost) {
        var b = Math.round(val * 20);
        if (b < 0) b = 0;
        if (b >= nb) growB(b);
        if (n >= cap) growE();
        eK[n] = key; eG[n] = cost; eN[n] = head[b]; head[b] = n; n++; live++;
        if (b < cur) cur = b;
        if (b > hi) hi = b;
      },
      pop: function () {
        settle();
        var e = head[cur];
        head[cur] = eN[e]; live--;
        return eK[e];
      }
    };
    return Q;
  }

  // The line check (section 6, engine3's E.check), on FM.probe().check: boxes on boxes, lines through a
  // box, shared tracks, lit beside unlit, runs along a frame edge, forced routes, zigzags, ends off
  // their box (within 1 px), the smallest gap between two different parallel runs (chart px and on
  // screen at zoom z), the most agents in a frame. z: the zoom the gap is seen at.
  function lineCheck(Gm, rt, z) {
    z = z || 1;
    var R = Gm.R, ids = Object.keys(R);
    var out = { maxPerFrame: Math.max.apply(null, [0].concat(Gm.frames.map(function (f) { return f.block && f.block.agents || 0; }))),
                boxOnBox: 0, lineThroughBox: 0, sharedTrack: 0, litBesideUnlit: 0, alongFrame: 0, forced: rt.forced, crowded: rt.crowded || 0,
                inGroupReviewMax: 0, crossReviewMax: 0, segs: 0, lines: rt.paths.length, minGapChart: 99, minGapScreen: 0, under4px: 0,
                zigzags: 0, endsOff: 0, bad: [] };
    for (var i = 0; i < ids.length; i++) for (var j = i + 1; j < ids.length; j++) {
      var a = R[ids[i]], b = R[ids[j]];
      if (a.l < b.r - 0.5 && b.l < a.r - 0.5 && a.t < b.b - 0.5 && b.t < a.b - 0.5) { out.boxOnBox++; out.bad.push("box " + ids[i] + " on " + ids[j]); }
    }
    var segs = [];
    rt.paths.forEach(function (p, pi) {
      for (var k = 0; k < p.pts.length - 1; k++) segs.push({ p: p, pi: pi, x0: p.pts[k][0], y0: p.pts[k][1], x1: p.pts[k + 1][0], y1: p.pts[k + 1][1] });
      var len = 0;
      for (var q = 0; q < p.pts.length - 1; q++) len += Math.abs(p.pts[q + 1][0] - p.pts[q][0]) + Math.abs(p.pts[q + 1][1] - p.pts[q][1]);
      p.len = len;
      if (p.k === "rev") {
        var fa = R[p.a] && R[p.a].frame, fb = R[p.b] && R[p.b].frame;
        if (fa && fa === fb) out.inGroupReviewMax = Math.max(out.inGroupReviewMax, Math.round(len));
        else out.crossReviewMax = Math.max(out.crossReviewMax, Math.round(len));
      }
    });
    out.segs = segs.length;
    segs.forEach(function (s) {
      var l = Math.min(s.x0, s.x1), r = Math.max(s.x0, s.x1), t = Math.min(s.y0, s.y1), b = Math.max(s.y0, s.y1);
      ids.forEach(function (id) {
        if (id === s.p.a || id === s.p.b) return;
        var n = R[id], through = false;
        if (l === r) through = l > n.l + 1 && l < n.r - 1 && t < n.b - 1 && b > n.t + 1;
        else if (t === b) through = t > n.t + 1 && t < n.b - 1 && l < n.r - 1 && r > n.l + 1;
        else through = l < n.r - 1 && n.l + 1 < r && t < n.b - 1 && n.t + 1 < b;
        if (through) { out.lineThroughBox++; out.bad.push("line " + s.p.a + ">" + s.p.b + " through " + id); }
      });
      Gm.frames.forEach(function (f) {
        if (s.x0 === s.x1) { if ((Math.abs(s.x0 - f.l) < 4 || Math.abs(s.x0 - f.r) < 4) && Math.min(b, f.b) - Math.max(t, f.t) > 8) out.alongFrame++; }
        else if ((Math.abs(s.y0 - f.t) < 4 || Math.abs(s.y0 - f.b) < 4) && Math.min(r, f.r) - Math.max(l, f.l) > 8) out.alongFrame++;
      });
    });
    for (var u = 0; u < segs.length; u++) for (var w = u + 1; w < segs.length; w++) {
      var A = segs[u], B = segs[w], d = null, ov = 0;
      if (A.x0 === A.x1 && B.x0 === B.x1) { d = Math.abs(A.x0 - B.x0); ov = Math.min(Math.max(A.y0, A.y1), Math.max(B.y0, B.y1)) - Math.max(Math.min(A.y0, A.y1), Math.min(B.y0, B.y1)); }
      else if (A.y0 === A.y1 && B.y0 === B.y1) { d = Math.abs(A.y0 - B.y0); ov = Math.min(Math.max(A.x0, A.x1), Math.max(B.x0, B.x1)) - Math.max(Math.min(A.x0, A.x1), Math.min(B.x0, B.x1)); }
      if (d === null || ov <= 8) continue;
      if (A.p.key === B.p.key) {
        if (d > 0.5 && d < 40) { if (d < out.minGapChart) out.minGapChart = d; if (d * z < 4) out.under4px++; }
        continue;
      }
      if (d < 3) {
        out.sharedTrack++; out.bad.push("shared " + A.p.a + ">" + A.p.b + " and " + B.p.a + ">" + B.p.b);
        if (!!A.p.live !== !!B.p.live) out.litBesideUnlit++;
      }
      if (d < 40) { if (d < out.minGapChart) out.minGapChart = d; if (d * z < 4) out.under4px++; }
    }
    out.minGapScreen = +(out.minGapChart * z).toFixed(1);
    // round 2 (d): no line runs through another line's arrowhead (7.5 px long, 4.2 px each side of the tip)
    out.throughHead = 0;
    rt.paths.forEach(function (p, pi) {
      if (p.k === "under" || p.toFrame || p.pts.length < 2) return;
      var tip = p.pts[p.pts.length - 1], pre = p.pts[p.pts.length - 2], ver = Math.abs(tip[0] - pre[0]) < 0.01;
      var hl = ver ? tip[0] - 4.2 : Math.min(tip[0], pre[0] > tip[0] ? tip[0] + 7.5 : tip[0] - 7.5);
      var hr = ver ? tip[0] + 4.2 : Math.max(tip[0], pre[0] > tip[0] ? tip[0] + 7.5 : tip[0] - 7.5);
      var ht = ver ? Math.min(tip[1], pre[1] > tip[1] ? tip[1] + 7.5 : tip[1] - 7.5) : tip[1] - 4.2;
      var hb = ver ? Math.max(tip[1], pre[1] > tip[1] ? tip[1] + 7.5 : tip[1] - 7.5) : tip[1] + 4.2;
      segs.forEach(function (s) {
        if (s.pi === pi) return;
        var l = Math.min(s.x0, s.x1), r = Math.max(s.x0, s.x1), t = Math.min(s.y0, s.y1), b = Math.max(s.y0, s.y1);
        var cross = Math.min(r, hr) - Math.max(l, hl) > 0.5 && Math.min(b, hb) - Math.max(t, ht) > 0.5;
        if (l === r) cross = l > hl + 0.5 && l < hr - 0.5 && Math.min(b, hb) - Math.max(t, ht) > 0.5;
        else if (t === b) cross = t > ht + 0.5 && t < hb - 0.5 && Math.min(r, hr) - Math.max(l, hl) > 0.5;
        if (cross) { out.throughHead++; out.bad.push("line " + s.p.a + ">" + s.p.b + " through the head of " + p.a + ">" + p.b); }
      });
    });
    rt.paths.forEach(function (p) {
      var q = p.pts;
      for (var k = 1; k < q.length - 2; k++) {
        var a = q[k - 1], b = q[k], c = q[k + 1], e = q[k + 2], len = Math.abs(c[0] - b[0]) + Math.abs(c[1] - b[1]);
        var d1 = [Math.sign(b[0] - a[0]), Math.sign(b[1] - a[1])], d3 = [Math.sign(e[0] - c[0]), Math.sign(e[1] - c[1])];
        if (len < 16 && d1[0] === d3[0] && d1[1] === d3[1]) { out.zigzags++; out.bad.push("zigzag " + p.a + ">" + p.b); }
      }
      function onEdge(pt, n) {
        if (!n) return true;
        var inX = pt[0] >= n.l - 1 && pt[0] <= n.r + 1, inY = pt[1] >= n.t - 1 && pt[1] <= n.b + 1;
        return (inX && (Math.abs(pt[1] - n.t) <= 1 || Math.abs(pt[1] - n.b) <= 1)) || (inY && (Math.abs(pt[0] - n.l) <= 1 || Math.abs(pt[0] - n.r) <= 1));
      }
      if (!p.toFrame && !onEdge(q[q.length - 1], R[p.b])) { out.endsOff++; out.bad.push("end off " + p.a + ">" + p.b); }
      if (!onEdge(q[0], R[p.a])) { out.endsOff++; out.bad.push("start off " + p.a + ">" + p.b); }
    });
    return out;
  }

  // M7 Step 4b, one line that splits (docs/M7-STEP4B-DESIGN.md section 7): the lines of one source
  // and one kind form a tree. The router already gives them one exit and shares its lanes with
  // them, so they run on one track until they part. The shared stretch is stroked once (the
  // trunk) and each line only from where it leaves it (8 px back, so its corner rounds off the
  // trunk), with its own arrowhead: one line leaves the box and splits on its way. A tree of one
  // line is drawn as before. Reviews keep their dashes, offset by the distance from the exit.
  function treeLen(p, q) { return Math.hypot(q[0] - p[0], q[1] - p[1]); }
  function treeWalk(pts) {
    var out = [];
    for (var i = 0; i < pts.length - 1; i++) {
      var p = pts[i], q2 = pts[i + 1], n = Math.max(1, Math.round(treeLen(p, q2)));
      for (var j = 0; j < n; j++) out.push([p[0] + (q2[0] - p[0]) * j / n, p[1] + (q2[1] - p[1]) * j / n]);
    }
    out.push(pts[pts.length - 1]);
    return out;
  }
  function treeCommon(w1, w2) {
    var k = 0;
    while (k < w1.length && k < w2.length && Math.abs(w1[k][0] - w2[k][0]) < 0.6 && Math.abs(w1[k][1] - w2[k][1]) < 0.6) k++;
    return k;
  }
  function treeSub(pts, a0, a1) {
    var out = [], acc = 0;
    for (var i = 0; i < pts.length - 1; i++) {
      var p = pts[i], q2 = pts[i + 1], L = treeLen(p, q2), s0 = acc, s1 = acc + L;
      var at = function (sx) { return [p[0] + (q2[0] - p[0]) * (sx - s0) / (L || 1), p[1] + (q2[1] - p[1]) * (sx - s0) / (L || 1)]; };
      if (s1 >= a0 && s0 <= a1) {
        if (!out.length) out.push(at(Math.max(a0, s0)));
        if (s1 <= a1) out.push(q2); else { out.push(at(a1)); break; }
      }
      acc = s1;
    }
    return out.filter(function (p, i) { return i === 0 || treeLen(p, out[i - 1]) > 0.01; });
  }
  // In use (section 14b): a hand-off while the box it points to works, a review while the reviewer
  // works: lit and moving. The box at its end waiting on you: lit and still. Grey ends never.
  // M7 Step 4b.1 (item E, section 4): a link is lit only while the boxes at BOTH its ends are busy
  // (working, or waiting on their own command), and glows only while both really work. Any other
  // pair (an end finished, stopped, quiet, not started, not used, or waiting on you) is plain: a
  // review line is never lit while its reviewer waits on the owner (4b open item 6).
  // M7 Step 4b.1 round 3 (item 3, rule E refined, the owner's yes): a REVIEW line (p.a reviews p.b) also
  // glows while the reviewer works on a box that is finished or in review (its work is what is being
  // reviewed); with the reviewer waiting on its own command it is lit and still. Hand-off lines keep
  // "both ends working".
  function busyEnd(x) { return !!x && x.st === "work"; }
  function workingEnd(x) { return busyEnd(x) && x.wait !== "own"; }
  function reviewedEnd(x) { return !!x && x.st === "done"; }
  function litOf(team, p) {
    if (p.unused || !team || (p.k !== "hand" && p.k !== "rev")) return null;
    // M7 Step 8.2: in a replay only the hand-off of the moment shown is lit (team.live.replay: {hand: [from,
    // to], still}); it relays while playing, and is lit and still when paused or under reduced motion
    var rp = team.live && team.live.replay;
    if (rp) return rp.hand && p.k === "hand" && p.a === rp.hand[0] && p.b === rp.hand[1] ? (rp.still ? "still" : "move") : null;
    var a = team.by[p.a], b = team.by[p.b], done = p.k === "rev" && reviewedEnd(b);
    if (workingEnd(a) && (workingEnd(b) || done)) return "move";
    if (busyEnd(a) && (busyEnd(b) || done)) return "still";
    return null;
  }

  // The lit route of each line in use: its whole route from the tree's exit to its arrowhead
  // base, over the trunk; a still halo under every line; and for a moving one the glow, two
  // paths over everything that travel at 200 px/s. One rhythm per tree: every glow of a tree
  // has the period T = max(2.4 s, (longest lit branch + 22) / 200 + 0.6 s), to 0.1 s, and runs
  // from 22 px to minus that length, so the glows leave the exit as one and split with the line.
  function lightTree(svg, key, br, team) {
    var on = br.filter(function (x) { return x.lit; });
    if (!on.length) return;
    var glows = [], Lmax = 0;
    on.forEach(function (x) {
      var dd = rounded(shortTip(x.p.pts), 7);
      svg.insertBefore(sv("path", { "class": "halo", d: dd, "data-a": x.p.a, "data-b": x.p.b }), svg.firstChild);
      var k = x.p.k;
      var lit = sv("path", { "class": "ln lit " + k, d: dd, "data-a": x.p.a, "data-b": x.p.b, "data-tree": key, "data-lit": x.lit });
      svg.appendChild(lit);
      svg.querySelectorAll("path.ah[data-a=\"" + q(x.p.a) + "\"][data-b=\"" + q(x.p.b) + "\"]").forEach(function (h) {
        h.classList.add("lit");
        svg.appendChild(h);
      });
      if (x.lit !== "move") return;
      // the length of the route as drawn (chart px), so the glow runs at 200 px/s to its end
      var L = 0;
      try { L = lit.getTotalLength(); } catch (e) { L = x.total; }
      Lmax = Math.max(Lmax, L);
      glows.push(dd);
      glows[glows.length - 1] = { dd: dd, a: x.p.a, b: x.p.b, L: L, rev: k === "rev" };
    });
    var T = Math.max(2.4, Math.round(((Lmax + 22) / 200 + 0.6) * 10) / 10);
    // M7 Step 8 (glow A, docs/M7-STEP8-DESIGN.md sections 6 and 7, 2026-11-16): the light on a
    // line is a train of three beads (the lead "pulse", then "b2" and "b3" 15 and 30 px behind it) over a
    // soft glow ("pulse-halo") with a bright core; each a 0.1 px round dash moved by stroke-dashoffset, so
    // it runs the same in every browser. Review lights leave half a period after the hand-off lights.
    var delay = function (gl) { return gl.rev ? -(T / 2) : 0; };
    glows.forEach(function (gl) {
      ["pulse-halo", "pulse", "bead b2", "bead b3", "bead core"].forEach(function (c) {
        var g = sv("path", { "class": c, d: gl.dd, "data-a": gl.a, "data-b": gl.b, "data-tree": key });
        g.style.setProperty("--to", (-Math.round(Lmax * 10) / 10) + "px");
        g.style.animationDuration = T + "s";
        if (gl.rev) g.style.animationDelay = delay(gl) + "s";
        svg.appendChild(g);
      });
      // the receiving box answers once a period, when the lead bead reaches the arrowhead
      // (at (L + 22) / (Lmax + 22) of the period, the glow's own travel)
      (svg.__lands = svg.__lands || []).push({ b: gl.b, a: gl.a, T: T,
        at: (((gl.L + 22) / (Lmax + 22)) * T - delay(gl)) % T });
    });
  }

  function drawTrees(svg, paths, team) {
    var trees = {}, order = [];
    paths.forEach(function (p) {
      if (p.k === "under") { path(svg, p.pts, p.k, p.live, p); return; }
      var key = p.a + ":" + p.k;
      if (!trees[key]) { trees[key] = []; order.push(key); }
      trees[key].push(p);
    });
    order.forEach(function (key) {
      var list = trees[key];
      var br = list.map(function (p) {
        var total = 0;
        for (var i = 0; i < p.pts.length - 1; i++) total += treeLen(p.pts[i], p.pts[i + 1]);
        return { p: p, w: list.length > 1 ? treeWalk(p.pts) : null, total: total, s: 0, lit: litOf(team, p) };
      });
      if (list.length < 2) {
        path(svg, list[0].pts, list[0].k, false, list[0], key);
        lightTree(svg, key, br, team);
        return;
      }
      br.forEach(function (x, i) {
        br.forEach(function (y, j) { if (i !== j) x.s = Math.max(x.s, treeCommon(x.w, y.w) - 1); });
      });
      var k = list[0].k, a = list[0].a, allGrey = list.every(function (p) { return p.unused; });
      var drawn = {}, kp = function (pt) { return Math.round(pt[0]) + "," + Math.round(pt[1]); };
      br.slice().sort(function (x, y) { return y.s - x.s; }).forEach(function (x) {
        if (x.s <= 0) return;
        var f = 0;
        while (f <= x.s && drawn[kp(x.w[f])]) f++;
        if (f <= x.s) {
          var a0 = Math.max(0, f - 8), part = treeSub(x.p.pts, a0, x.s);
          if (part.length > 1) {
            var t = sv("path", { "class": "ln trunk " + k + (allGrey ? " unused" : ""), d: rounded(part, 7), "data-a": a, "data-tree": key });
            if (k === "rev") t.style.strokeDashoffset = String(a0 % 9);
            svg.appendChild(t);
          }
        }
        for (var m = 0; m <= x.s; m++) drawn[kp(x.w[m])] = 1;
      });
      br.forEach(function (x) {
        var a0 = x.s > 0 ? Math.max(0, x.s - 8) : 0;
        // M7 Step 4b.1 (section 4): an unlit branch shows only from its fork with a lit one outwards
        if (!x.lit) br.forEach(function (y) { if (y.lit && y !== x) a0 = Math.max(a0, treeCommon(x.w, y.w) - 1); });
        var part = treeSub(x.p.pts, a0, x.total);
        if (part.length < 2) part = x.p.pts;
        path(svg, part, k, false, x.p, key, a0);
      });
      lightTree(svg, key, br, team);
    });
  }

  function rounded(pts, r) {
    var d = "M" + pts[0][0].toFixed(1) + " " + pts[0][1].toFixed(1);
    for (var i = 1; i < pts.length; i++) {
      var p = pts[i];
      if (i < pts.length - 1 && r > 0) {
        var a = pts[i - 1], c = pts[i + 1];
        var d1 = Math.hypot(p[0] - a[0], p[1] - a[1]), d2 = Math.hypot(c[0] - p[0], c[1] - p[1]);
        var rr = Math.min(r, d1 / 2, d2 / 2);
        if (rr < 0.5) { d += " L" + p[0].toFixed(1) + " " + p[1].toFixed(1); continue; }
        var p1 = [p[0] + (a[0] - p[0]) * rr / d1, p[1] + (a[1] - p[1]) * rr / d1];
        var p2 = [p[0] + (c[0] - p[0]) * rr / d2, p[1] + (c[1] - p[1]) * rr / d2];
        d += " L" + p1[0].toFixed(1) + " " + p1[1].toFixed(1) + " Q" + p[0].toFixed(1) + " " + p[1].toFixed(1) + " " +
             p2[0].toFixed(1) + " " + p2[1].toFixed(1);
      } else {
        d += " L" + p[0].toFixed(1) + " " + p[1].toFixed(1);
      }
    }
    return d;
  }

  function arrowHead(from, tip) {
    var a = Math.atan2(tip[1] - from[1], tip[0] - from[0]), L = 7.5, Wd = 4.2;
    var bx = tip[0] - L * Math.cos(a), by = tip[1] - L * Math.sin(a);
    return "M" + tip[0].toFixed(1) + " " + tip[1].toFixed(1) + " L" + (bx + Wd * Math.sin(a)).toFixed(1) + " " +
           (by - Wd * Math.cos(a)).toFixed(1) + " L" + (bx - Wd * Math.sin(a)).toFixed(1) + " " + (by + Wd * Math.cos(a)).toFixed(1) + "Z";
  }

  // The route drawn to 6 px short of its tip, so the arrowhead sits on its end.
  function shortTip(pts) {
    var draw = pts.map(function (p) { return p.slice(); });
    var n = draw.length, tip = draw[n - 1], pre = draw[n - 2], d = Math.hypot(tip[0] - pre[0], tip[1] - pre[1]) || 1;
    draw[n - 1] = [tip[0] - (tip[0] - pre[0]) * 6 / d, tip[1] - (tip[1] - pre[1]) * 6 / d];
    return draw;
  }

  // One line. M7 Step 4b (section 14b): no 3c comet or march any more; a line in use is lit by
  // drawTrees on top of it.
  function path(svg, pts, k, live, ln, tree, dash0) {
    var dd = rounded(k !== "under" ? shortTip(pts) : pts, 7);
    var un = !!(ln && ln.unused);
    // 9c (C): a helper's line is dotted (.ln.helper), drawn like a thin line: no arrowhead, never lit
    var p = sv("path", { "class": "ln " + (tree ? "branch " : "") + k + (un ? " unused" : "") + (ln && ln.helper ? " helper" : ""), d: dd });
    if (ln && ln.helper) p.setAttribute("data-helper-line", ln.b);
    if (k !== "under") { p.setAttribute("data-a", ln.a); p.setAttribute("data-b", ln.b); }
    // round 3 (B2): a thin line names the two boxes it joins, for the check that it touches both
    else if (ln) { p.setAttribute("data-from", ln.a); p.setAttribute("data-to", ln.b); }
    if (tree) p.setAttribute("data-tree", tree);
    if (tree && k === "rev" && dash0) p.style.strokeDashoffset = String(dash0 % 9);
    svg.appendChild(p);
    if (k !== "under") {
      svg.appendChild(sv("path", { "class": "ah" + (un ? " unused" : ""), d: arrowHead(pts[pts.length - 2], pts[pts.length - 1]),
                                   "data-a": ln.a, "data-b": ln.b }));
    }
  }

  // ------------------------------------------------------------ the agent box (section 10)

  function chip(cls, label, value) {
    return el("li", { cls: "fm-chip " + cls, "data-line": cls }, [el("span", { cls: "chip-label", text: label }),
      typeof value === "string" ? el("span", { cls: "chip-value", text: value }) : value]);
  }
  function line(key, label, text) {
    return el("p", { "data-line": key }, [el("span", { cls: "lbl", text: label + " " }), String(text)]);
  }

  function makeBox(a, sheet) {
    // M7 Step 4b.1 (item D): the title is the name; the type line under it only when it differs
    var named = typeDiffers(a);
    var unused = a.st === "unused", step = a.stepId || (S && S.model.stepId) || "";
    var said = Words.role(a.name);           // Step 13d: a type word name in the page's language
    var titles = [el("h3", { cls: "box-role", text: said }),
      el("span", { cls: "fm-chip st-chip", "data-state": a.helper && !asks(a) ? "helper" : a.st, "data-wait": a.wait || null },
         [stIcon(a.glyph || a.st, false), a.word || WORD[a.st]])];
    if (a.off) titles.push(el("span", { cls: "fm-chip off" }, [el("span", { cls: "chip-label", text: offWords(a) })]));
    // 9c round 5 (N6): the helper's open box says what it is, as its box does; no bar and no round row, as its box
    if (a.helper) titles.push(el("span", { cls: "fm-chip", "data-chip": "helper" }, [el("span", { cls: "chip-label", text: Words.t("fm.outsideHelper") })]));
    if (named) titles.push(el("p", { cls: "box-name box-type", text: Words.roleOf(a.role) }));
    if (!unused && !a.helper) titles.push(bar(a, "box"));
    if (!unused) titles.push(reviewLine(a));
    // round 3 (16a): the same round row right under the bar (the dashed tag is in its own chip here)
    // M7 Step 8: a dropped role keeps its earlier rounds' row
    if ((!unused || a.histTab) && !a.off && !a.helper && a.rounds && a.rounds.label) titles.push(roundsRow(a));
    var close = el("button", { cls: "box-close", type: "button", "data-box-close": a.id, "aria-label": Words.t("fm.closeDetails", { name: said }) }, [ic("i-close")]);
    close.addEventListener("click", function () { closeBox(true); });
    var m = modelOf(a);
    var modelChip = chip("model", a.ran ? Words.t("tb.model") : Words.t("tb.plannedModel"),
                         el("span", { cls: "chip-value", "data-model-kind": m.kind, text: a.swap || m.name }));
    var chips = [modelChip, a.phase ? chip("phase", Words.t("stands.phase"), a.phase) : null,
                 chip("reports", a.off ? Words.t("fm.launchedBy") : Words.t("dz.reportsTo"), a.off ? (a.by ? nameOf(a.by) : nameOf(a.up)) : nameOf(a.up))];
    var revs = a.reviews.map(nameOf), hands = a.hands.map(nameOf);
    // Step 13d: a planned model differs from the run's, never compared with the shown "model not recorded"
    var planDiffers = a.ran && a.planName && a.planName !== a.runName;
    return el("section", { cls: "box" + (sheet ? " sheet" : ""), id: "fm-box", role: "region", "aria-label": Words.t("fm.about", { name: said }), "data-box": a.id }, [
      sheet ? el("div", { cls: "fm-grabber", "aria-hidden": "true" }) : null,
      el("div", { cls: "box-head", "data-tier": "1" }, [el("div", { cls: "box-titles" }, titles), close]),
      el("ul", { cls: "fm-chips", "data-tier": "2", "aria-label": Words.t("fm.chips") }, chips),
      el("div", { cls: "about", "data-tier": "3" }, (a.flags || []).map(function (f) {
        return el("p", { "data-line": f.kind }, [el("span", { cls: "lbl", text: f.label + " " }), String(f.box || f.row || f.node)]);
      }).concat([
        a.flagBox ? line("flag", Words.t("fm.offStep"), a.flagBox) : null,
        a.stepNote ? line("step", Words.t("fm.stepNotClear"), a.stepNote) : null,
        unused ? line("unused", Words.t("fm.inStep", { step: step }), Words.t("fm.unusedWords"))
               : a.nRuns > 1 && a.nowRuns && a.nowRuns.length ? nowRunsLine(a)
               : line("now", a.st === "needs" || a.st === "turn" ? Words.t("fm.yourMove") : Words.t("fm.doingNow"), a.nowBox || a.now || Words.t("live.noToolStep")),
        !unused && a.time && a.time.box ? line("time", Words.t("fm.time"), a.time.box) : null,
        runsSection(a),
        a.about ? line("for", Words.t("fm.whatFor"), a.about) : null,
        line("purpose", Words.t("fm.job"), a.does || ""),
        line("why", a.off ? Words.t("fm.whyThere") : Words.t("fm.whyAssigned"), a.why || "")
      ])),
      el("div", { cls: "links", "data-tier": "4" }, [
        line("reviews", Words.t("fm.reviewsColon"), revs.length ? revs.join(", ") : Words.t("team.nobody")),
        line("hands", Words.t("fm.handsColon"), hands.length ? hands.join(", ") : Words.t("team.nobody")),
        !a.off && a.ran ? line("launched", Words.t("fm.launchedByColon"), nameOf(a.up)) : null,
        line("last", Words.t("fm.lastMove"), unused ? Words.t("fm.noneInStep", { step: step }) : (a.last || Words.t("fm.noneYet"))),
        planDiffers ? line("planned", Words.t("fm.plannedModelColon"), a.planName) : null
      ])
    ]);
  }

  // M7 Step 4b, section 4: the role's runs in this step, newest first, told apart by id; the
  // engine switch line when the engines differ; a muted line for the runs of earlier steps.
  // a.runs: {title, switch, items: [{st, name, id, state, facts}], earlier}.
  // M7 Step 4b, section 3: two or more runs going: "Doing now:" then one line per run, its name in
  // bold, its chat and its last tool step. a.nowRuns: [{name, rest}].
  function nowRunsLine(a) {
    return el("div", { "data-line": "now" }, [el("p", null, [el("span", { cls: "lbl", text: Words.t("fm.doingNow") })]),
      el("ul", { cls: "now-runs" }, a.nowRuns.map(function (r) { return el("li", null, [el("b", { text: r.name }), r.rest]); }))]);
  }

  // M7 Step 4b round 3 (section 16d): the history, one item per run, newest first: line 1 "round 2:
  // 45% est, waiting: its own test run, since 10:37", a full bar of that run, then its facts, its
  // engine and its id as small text. r: {st, glyph, wait, label, pct, est, when, aria, facts,
  // engine, id, agent}.
  function runsSection(a) {
    var R = a.runs;
    var has = R && R.items && R.items.length, prev = R && R.prev && R.prev.items && R.prev.items.length ? R.prev : null;
    if (!has && !prev) return null;
    // M7 Step 8: this step's runs under today's heading, then the earlier step's under its own heading
    // in the same style. Round 2 (section 8.2): the older steps fold under "Earlier steps (N)" ("M runs" at
    // its right); opened, each step's heading and rows, newest first. A muted line keeps the runs of
    // another step that are no history.
    var older = R && R.older && R.older.steps && R.older.steps.length ? R.older : null;
    return el("section", { cls: "runs hist", "aria-label": has ? R.title : prev.title }, [has ? el("h4", { text: R.title }) : null,
      R.switch ? el("p", { cls: "switch", text: R.switch }) : null,
      has ? runList(R.items) : null,
      prev ? el("h4", { cls: "runs-prev", "data-runs-step": String(prev.step), text: prev.title }) : null,
      prev ? runList(prev.items) : null,
      older ? olderFold(a.id, "box", older, function (g) {
        return [el("h4", { cls: "runs-prev", "data-runs-step": String(g.step), text: g.title }), runList(g.items)];
      }) : null,
      R.earlier ? el("p", { cls: "earlier", text: R.earlier }) : null]);
  }
  // Round 2 (section 8.2): the board's fold for the older steps. Its open state is kept per role and place
  // ("box" or "list") across live updates while the page is open.
  var olderOpen = {};
  function olderFold(id, where, older, body) {
    var key = where + ":" + id;
    var d = el("details", { cls: "fold runs-older", "data-runs-older": where, open: !!olderOpen[key] }, [
      el("summary", null, [ic("i-chevron"), el("span", { cls: "runs-older-title", text: older.title }),
                           el("span", { cls: "runs-older-n", text: older.runs })])]
      .concat([el("div", { cls: "runs-older-body" }, older.steps.reduce(function (acc, g) {
        return acc.concat([el("div", { cls: "runs-older-step", "data-runs-step": String(g.step) }, body(g))]);
      }, []))]));
    d.addEventListener("toggle", function () { olderOpen[key] = d.open; });
    return d;
  }
  function runList(items) {
    return el("ol", null, items.map(function (r) {
        var line1 = [el("b", { cls: "run-round", text: r.label }), ": "];
        // M7 Step 4b.2 (item C): past its usual step count a run's line drops the percent; its bar and its
        // facts ("383 steps, past the usual 104") stay
        if (r.pct !== null && r.pct !== undefined && !r.past) {
          line1.push(el("b", { cls: "run-pct", text: r.pct + "%" }));
          if (r.est) line1.push(el("span", { cls: "wb-tag", text: " " + Words.t("bar.est") }));
          line1.push(", ");
        }
        line1.push(el("span", { cls: "run-when", text: r.when }));
        var fill = null;
        if (r.pct) { fill = el("i"); fill.style.width = r.pct + "%"; }
        return el("li", { cls: "run", "data-state": r.st, "data-wait": r.wait || null, "data-run-id": r.agent || null }, [
          stIcon(r.glyph || r.st, false),
          el("span", { cls: "run-line" }, line1),
          r.pct !== null && r.pct !== undefined
            ? el("span", { cls: "wb run-bar", "data-state": r.st, "data-kind": "pct", role: "img", "aria-label": r.aria },
                 [el("span", { cls: "wb-track" }, [fill])]) : null,
          el("span", { cls: "run-facts" }, [r.facts ? r.facts + ", " : "", el("span", { cls: "run-engine", text: r.engine && r.engineKind !== "none" ? r.engine : Words.t("model.notRecorded") }),
                                            // M7 Step 4b.2 (item D): the short code is named "run ID a4d6c08f"
                                            " ", el("span", { cls: "run-id", text: Words.t("fm.runId", { id: r.id }) })])]);
    }));
  }

  // ------------------------------------------------------------ the side list (section 9)

  // compact (M7 Step 4b.1, the sidebar's Team block): head, meta, bar, review, round row and time
  // only; sel: the selected id there (the full map's own selection otherwise).
  function listItem(a, sel, compact) {
    var unused = a.st === "unused", step = a.stepId || (S && S.model.stepId) || "";
    var many = a.nRuns > 1 && a.runList && a.runList.length;
    var mini = !many && a.runsMini && (a.runsMini.length || (a.runsMini.steps && a.runsMini.steps.length)) ? a.runsMini : null;
    var cur = sel !== undefined ? sel : (S && S.sel);
    // M7 Step 8 (section 1, List fold): the row's long part (Does, Now, Runs, Why, Reports to) opens on a
    // click of the row, with the board's fold chevron before the name; folded by default, the selected
    // row open. The phone keeps every row open as today (style.css scopes the fold to 768 px and up).
    var open = cur === a.id && !(S && S.rowFold && S.rowFold[a.id] && sel === undefined);
    return el("button", { cls: "item", type: "button", "data-item": a.id, "aria-current": cur === a.id ? "true" : "false",
                          "aria-expanded": compact ? null : (open ? "true" : "false"),
                          // the sidebar's rows leave the step flag out: its box and the Team block's note say it
                          // (2026-11-01); the feed's warnings stay
                          "data-state": unused ? "unused" : null, "data-flag": compact && !(a.flags || []).length ? null : flagKind(a),
                          "data-runs": many ? String(a.nRuns) : null }, [
      el("span", { cls: "item-head" }, [compact ? null : el("span", { cls: "item-chev", "aria-hidden": "true" }, [ic("i-chevron")]),
        el("span", { cls: "item-name", text: Words.role(a.name) }),
        // 9c round 5 (S1): a watching helper's row word is calm, never the working colour; needing you, it is
        el("span", { cls: "n-st", "data-state": a.helper && !asks(a) ? "helper" : a.st, "data-wait": a.wait || null },
           [stIcon(a.glyph || a.st, false), stWord(a)])]),
      el("span", { cls: "item-meta" }, [el("span", { cls: "n-role", text: Words.roleOf(a.role) }), ", ", modelSpan(a)]),
      a.switchLine ? el("span", { cls: "switch-line", text: a.switchLine }) : null,
      a.off ? el("span", { cls: "n-off off-tag", "data-alarm": a.alarmOff ? true : null, text: offWords(a) }) : null,
      a.flag && !compact ? flagLine(a.flagRow || a.flag) : null,
    ].concat((a.flags || []).map(function (f) { return flagLine(f.row || f.node, f.kind); }), [
      unused || a.helper ? null : bar(a, "list"),          // 9c round 5 (S1): a helper has no bar, as its box
      // M7 Step 4b.2.1 (section 1): the sidebar's compact rows add one doing-now line under the bar (the
      // map box no longer shows it); the full map's rows keep their "Now" fact below
      compact && !unused && a.now ? el("p", { cls: "item-now", text: a.now }) : null,
      unused ? null : reviewLine(a),
      unused ? null : checkLine(a),
      unused ? null : contLine(a),
      // round 3 (16a): the round row right under the bar
      // M7 Step 8: a dropped role keeps its earlier rounds' row
      (!unused || a.histTab) && !a.off && !a.helper && a.rounds && a.rounds.label ? roundsRow(a) : null,
      unused ? null : timeLine(a),
      compact ? null : el("dl", null, [
        el("dt", { text: Words.t("fm.does") }), el("dd", { text: a.does || "" }),
        // M7 Step 4b round 2 (C6): a role with no run says "not started" (mockup 4b-F list)
        el("dt", { text: Words.t("rep.now") }), el("dd", { text: unused ? Words.t("fm.notUsedInStep", { step: step })
                                                : (a.rowNow || a.now || (a.st === "idle" ? WORD.idle : Words.t("live.noToolStep"))) }),
        many ? el("dt", { text: Words.t("fm.runs") }) : null,
        many ? el("dd", null, [el("ul", { cls: "runs-mini" }, a.runList.map(function (t) { return el("li", { text: t }); }))]) : null,
        mini ? el("dt", { text: Words.t("fm.runs") }) : null,
        // round 3 (section 15): one line per run, newest first, "<b>round 2</b>: 45% est, working since 10:07"
        mini ? el("dd", null, miniRuns(a, mini)) : null,
        el("dt", { text: Words.t("chart.why") }), el("dd", { text: a.why || "" }),
        el("dt", { text: a.off ? Words.t("fm.launchedBy") : Words.t("dz.reportsTo") }), el("dd", { text: a.off ? nameOf(a.by || a.up) : nameOf(a.up) })
      ])
    ]));
  }

  // The List row's Runs (round 3, section 15): one line per run, newest first, "<b>round 2</b>: 45% est,
  // working since 10:07", at most 3, then "and N more: open the box". M7 Step 8 round 2 (section 8.2): then
  // each earlier step under its own heading ("Runs in step 6 (9)", counts from all its runs), the newest
  // open, the older ones in the "Earlier steps (N)" fold; lines under a heading carry no "(Step N)".
  function miniLines(lines, total) {
    return el("ul", { cls: "runs-mini" }, lines.slice(0, 3).map(function (t) {
      return typeof t === "string" ? el("li", { text: t }) : el("li", null, [el("b", { text: t.label }), ": " + t.rest]);
    }).concat(total > 3 ? [el("li", { text: Words.tn("fm.moreOpenBox", total - 3) })] : []));
  }
  function miniStep(g) {
    return [el("span", { cls: "runs-mini-head", "data-runs-step": String(g.title), text: g.title }), miniLines(g.lines, Math.max(g.total || 0, g.lines.length))];
  }
  function miniRuns(a, mini) {
    var out = [];
    if (mini.length) out.push(miniLines(mini, Math.max(mini.total || 0, mini.length)));
    var steps = mini.steps || [];
    if (steps.length) out = out.concat(miniStep(steps[0]));
    if (steps.length > 1) {
      // a fold inside the row's button: a span the row's click handler toggles (wireSide); its state is kept
      var older = steps.slice(1), runs = 0, key = "list:" + a.id;
      older.forEach(function (g) { runs += Math.max(g.total || 0, g.lines.length); });
      var open = !!olderOpen[key];
      out.push(el("span", { cls: "runs-fold", "data-runs-fold": a.id, "data-open": open ? "true" : "false" }, [
        el("span", { cls: "runs-fold-sum", "data-runs-fold-sum": a.id }, [ic("i-chevron"),
          el("span", { cls: "runs-older-title", text: Words.t("run.earlierSteps", { n: older.length }) }),
          el("span", { cls: "runs-older-n", text: Words.tn("rs.runs", runs) })]),
        el("span", { cls: "runs-fold-body" }, older.reduce(function (acc, g) { return acc.concat(miniStep(g)); }, []))]));
    }
    return out;
  }

  function groupLabel(team, top) {
    return groupWords(nameOf(top), team.title2[top]);
  }

  function makeSide(team, res) {
    var aside = el("aside", { cls: "fm-side", "aria-label": Words.t("fm.sideLabel") });
    var n = team.agents.length;
    var c = counts(team, countIds(team));           // 9c round 5 (S1): the head's counts, never a watching helper
    var seg = el("div", { cls: "seg", role: "group", "aria-label": Words.t("fm.showInList") });
    // round 2 (12b): the "Needs you" filter holds both bubbles (needs and turn)
    [["all", Words.t("fm.fAll", { n: n })], ["work", Words.t("fm.fWorking", { n: c.work })], ["needs", Words.t("fm.fNeeds", { n: c.needs + c.turn })]].forEach(function (f) {
      var b = el("button", { type: "button", "aria-pressed": S.f === f[0] ? "true" : "false", "data-filter": f[0], text: f[1] });
      b.addEventListener("click", function () { S.f = f[0]; render({ focus: "[data-filter=\"" + f[0] + "\"]" }); });
      seg.appendChild(b);
    });
    aside.appendChild(el("div", { cls: "side-head" }, [el("h2", { text: Words.t("fm.everyAgent", { n: n }) }),
      // 4b.2.1 12f: a phone opens on the List, before the chart was seen, so its sentence does not compare
      el("p", { text: S.phone ? Words.t("fm.tapOne") : Words.t("fm.sameFacts") }), seg]));
    var groups = [], direct = [];
    team.kids.owner.forEach(function (top) {
      var ids = [top];
      descendants(team, top, ids);
      if (team.kids[top].length) groups.push({ label: groupLabel(team, top), ids: ids });
      else direct = direct.concat(ids);
    });
    if (direct.length) groups.unshift({ label: Words.t("fm.directlyUnder", { name: ownerName() }), ids: direct });
    var any = false;
    groups.forEach(function (g) {
      var ol = el("ol"), shownFold = {};
      g.ids.forEach(function (id) {
        var a = team.by[id];
        if (S.f !== "all") {
          if (a.st === S.f || (S.f === "needs" && a.st === "turn")) ol.appendChild(el("li", null, [listItem(a)]));
          return;
        }
        var r = res.rep[id];
        if (r !== id) {
          if (shownFold[r] || !res.foldBox[r]) return;
          shownFold[r] = 1;
          var f = res.foldBox[r], fc = counts(team, f.members.concat(f.subs)), m = f.members.length;
          ol.appendChild(el("li", null, [el("button", { cls: "item fold-item", type: "button", "data-fold-row": f.set, "data-fold-half": r,
            "aria-expanded": "false" }, [
            el("span", { cls: "f-head" }, [el("span", { cls: "item-name", text: Words.t("fm.setName", { roles: plural(f.role, m), n: m }) }), ic("i-unfold")]),
            el("span", { cls: "f-counts" }, foldParts(fc)),
            f.subs.length ? el("span", { cls: "f-more", text: subWords(f.subs.length) }) : null
          ])]));
          return;
        }
        var s = team.sets[a.up + ":" + a.role];
        if (s && !S.folded[s.key] && s.ids[0] === id) {
          ol.appendChild(el("li", { cls: "list-fold" }, [el("button", { cls: "set-fold", type: "button", "data-fold": s.key,
            "aria-expanded": "true" }, [ic("i-fold"), foldWords(s)])]));
        }
        ol.appendChild(el("li", null, [listItem(a)]));
      });
      if (!ol.children.length) return;
      any = true;
      aside.appendChild(el("h3", { cls: "grp", text: g.label }));
      aside.appendChild(ol);
    });
    // 9c round 5 (S1): the outside helpers after the team's rows, under their own heading; in "Working" never
    // (watching is not working), in "Needs you" while one needs you (S2)
    var hol = el("ol");
    (team.helpers || []).forEach(function (id) {
      var a = team.by[id];
      if (!a || (S.f === "work") || (S.f === "needs" && !asks(a))) return;
      hol.appendChild(el("li", null, [listItem(a)]));
    });
    if (hol.children.length) {
      any = true;
      aside.appendChild(el("h3", { cls: "grp", "data-grp": "helpers", text: Words.t("fm.helpers") }));
      aside.appendChild(hol);
    }
    if (!any) {
      aside.appendChild(el("p", { cls: "empty-note", text: S.f === "needs" ? Words.t("fm.nothingNeeds")
                                                                                : Words.t("fm.nobodyWorking") }));
    }
    return aside;
  }

  // ------------------------------------------------------------ head, tools and legend

  // The head's sub line: "10 agents, 1 not in the plan, 2 role not clear" (round 5: a run whose
  // role is not clear is counted on its own, only when there is one).
  // M7 Step 9c (C): an outside helper is counted on its own, "1 helper", after the other counts; never as an
  // agent of the team, never as "not in the plan".
  function subLine(team) {
    var off = team.agents.filter(function (a) { return a.off && !a.unclear; }).length;
    var unclear = team.agents.filter(function (a) { return a.off && a.unclear; }).length;
    var helpers = team.agents.filter(function (a) { return a.helper; }).length;
    // M7 Step 4b (item 8): "0 not in the plan" is hidden.
    // M7 Step 4b.2.1 (section 7): ", paused by you since 22:40" while the work is paused.
    var paused = S && S.model && S.model.paused && S.model.paused.at ? Words.t("fm.pausedSince", { at: S.model.paused.at }) : "";
    return Words.tn("fm.agentsN", team.agents.length - helpers) + (off ? Words.tn("fm.subOff", off) : "") + (unclear ? Words.tn("fm.subUnclear", unclear) : "") +
      (helpers ? Words.tn("fm.subHelpers", helpers) : "") + paused;
  }
  // M7 Step 9c (E): "Round 2 starting: 4 boxes waiting" (13 px --ink-2) while any loop box waits; null otherwise.
  function roundLine(model) {
    var nr = model && model.newRound, n = nr && nr.waiting ? nr.waiting.length : 0;
    if (!n) return null;
    return el("p", { cls: "fm-round", "data-round": String(nr.round), text: Words.tn("fm.roundStarting", n, { round: nr.round }) });
  }

  // round 2 (12b): the needs boxes by what they wait for (a.wait "question", else a permission).
  function needsKinds(team, ids) {
    var k = { permission: 0, question: 0 };
    ids.forEach(function (id) { var a = team.by[id]; if (a && a.st === "needs") k[a.wait === "question" ? "question" : "permission"]++; });
    return k;
  }
  function countsEl(team) {
    // 9c (C): an outside helper is calm: never in the status counts (the sub line counts it), save while it
    // needs you (round 5, S2: countIds)
    var ids = countIds(team), c = counts(team, ids), nk = needsKinds(team, ids);
    // M7 Step 4b.1 (section 8): "working" always; round 2 (12b, the owner's yes): each "your move" kind only above 0,
    // in its own words, and "nothing needs you" (plain words, no icon) when all three are 0
    var items = [];
    if (nk.permission) items.push(el("li", { "data-count": "permission" }, [stIcon("needs", false), Words.waitCount("permission", nk.permission)]));
    if (nk.question) items.push(el("li", { "data-count": "question" }, [stIcon("needs", false), Words.waitCount("question", nk.question)]));
    if (c.turn) items.push(el("li", { "data-count": "reply" }, [stIcon("turn", false), Words.waitCount("reply", c.turn)]));
    if (!items.length) items.push(el("li", { cls: "none-needs", "data-count": "none", text: NONE_NEEDS }));
    ORDER.filter(function (k) { return k !== "needs" && k !== "turn" && (k === "work" || c[k] > 0); })
         .forEach(function (k) { items.push(el("li", null, [stIcon(k, false), stateCount(k, c[k])])); });
    return el("ul", { cls: "counts", "aria-label": Words.t("fm.statusCounts") }, items);
  }

  function legend(team) {
    function sample(kind) {
      var s = sv("svg", { width: "30", height: "12", viewBox: "0 0 30 12", "aria-hidden": "true", focusable: "false" });
      if (kind === "hand" || kind === "rev") {
        s.appendChild(sv("path", { "class": "ln " + kind, d: "M1 6H22" }));
        s.appendChild(sv("path", { "class": "ah", d: arrowHead([20, 6], [28, 6]) }));
      } else if (kind === "under") {
        s.appendChild(sv("path", { "class": "ln under", d: "M1 6H29" }));
      } else if (kind === "frame") {
        s.appendChild(sv("rect", { "class": "lg-frame", x: "1", y: "1", width: "28", height: "10", rx: "4" }));
      } else if (kind === "off") {
        s.appendChild(sv("rect", { "class": "lg-off", x: "1", y: "1", width: "28", height: "10", rx: "3" }));
      } else if (kind === "fold") {
        s.appendChild(sv("rect", { "class": "lg-fold-back", x: "5", y: "4", width: "24", height: "8", rx: "2" }));
        s.appendChild(sv("rect", { "class": "lg-fold-front", x: "1", y: "0", width: "24", height: "8", rx: "2" }));
      } else if (kind === "unused") {
        s.appendChild(sv("rect", { "class": "lg-unused", x: "1", y: "1", width: "28", height: "10", rx: "3" }));
      } else if (kind === "tally") {
        s.appendChild(sv("path", { "class": "lg-tally-path", d: "M3 2.5v7M7 2.5v7M11 2.5v7" }));
      } else if (kind === "bar") {
        s.appendChild(sv("rect", { "class": "lg-bar-well", x: "1", y: "3", width: "28", height: "6", rx: "3" }));
        s.appendChild(sv("rect", { "class": "lg-bar-fill", x: "1.5", y: "3.5", width: "12", height: "5" }));
      }
      return s;
    }
    var items = [["hand", Words.t("team.legendHands")], ["rev", Words.t("team.legendReviews")], ["under", Words.t("fm.lgUnder")],
                 ["frame", Words.t("fm.lgFrame")], ["off", Words.t("fm.lgOff")],
                 ["fold", Words.t("fm.lgFold")], ["bar", Words.t("fm.lgBar")]];
    // M7 Step 4a: only when the team has a role the current step does not use.
    if (team && team.agents.some(function (a) { return a.st === "unused"; })) items.push(["unused", Words.t("fm.lgUnused")]);
    if (team && team.agents.some(function (a) { return a.st !== "unused" && barInfo(a).kind === "steps"; })) {
      items.push(["tally", tallyWords(team)]);
    }
    // M7 Step 8 (section 5): the pale tab and the pale box, when the map shows them
    if (team && team.agents.some(function (a) { return !!a.histTab; })) items.push(["htab", Words.t("fm.lgHtab")]);
    if (team && team.agents.some(function (a) { return a.st === "unused" && !!a.histTab; })) items.push(["only", Words.t("fm.lgOnly")]);
    return el("ul", { cls: "legend", "aria-label": Words.t("fm.howToRead") },
              items.map(function (i) {
                var s = i[0] === "htab" ? histTab({ step: "6", runs: 9, mark: "done", words: "" })
                  : i[0] === "only" ? el("span", { cls: "lg-only", "aria-hidden": "true" }) : sample(i[0]);
                if (i[0] === "htab") { s.removeAttribute("title"); s.setAttribute("data-htab", "key"); }
                return el("li", { "data-key": i[0] === "htab" || i[0] === "only" ? i[0] : null }, [s, i[1]]);
              }));
  }
  // M7 Step 8 (section 5): the Map key on top of the map, folded under one title (the board's fold); it
  // stays open or closed across live updates while the map is open. Opened, its key is a popover laid over
  // the map under the toggle; the toggle, Escape and a click outside close it (wireMapKeys).
  function mapKey(team) {
    var d = el("details", { cls: "fold map-key", "data-map-key": "", open: !!(S && S.keyOpen) }, [
      el("summary", { "data-map-key-summary": "" }, [ic("i-chevron"), Words.t("fm.mapKey")]), legend(team)]);
    wireKey(d, function (o) { if (S) S.keyOpen = o; });
    return d;
  }
  // M7 Step 8 round 2 (F2, F3, N7): the open key's popover stays inside its space: the split map in the split
  // view, the window with an 8 px gutter on the full map (moved left, then narrowed, then scrolled inside when it
  // is taller than the room under its toggle). Focus leaving the key and its toggle closes it, like Escape.
  var KEY_GUTTER = 8, KEY_MIN_W = 240;
  function placeKey(d) {
    var lg = d && d.querySelector(".legend");
    if (!lg) return;
    lg.style.left = ""; lg.style.maxWidth = ""; lg.style.maxHeight = ""; lg.style.overflowY = "";
    if (!d.open) return;
    var de = document.documentElement, vw = de.clientWidth || window.innerWidth, vh = de.clientHeight || window.innerHeight;
    var b = { l: KEY_GUTTER, t: KEY_GUTTER, r: vw - KEY_GUTTER, b: vh - KEY_GUTTER };
    var host = d.closest(".split-map");
    if (host) {
      var h = host.getBoundingClientRect();
      b = { l: Math.max(b.l, h.left + KEY_GUTTER), t: Math.max(b.t, h.top + KEY_GUTTER),
            r: Math.min(b.r, h.right - KEY_GUTTER), b: Math.min(b.b, h.bottom - KEY_GUTTER) };
    }
    // first narrower, so it stays right under its toggle; moved left only when less than KEY_MIN_W is left
    var r = lg.getBoundingClientRect(), dx = 0;
    if (r.right > b.r) {
      var room = b.r - r.left;
      if (room >= KEY_MIN_W) lg.style.maxWidth = "min(640px, 80vw, " + Math.floor(room) + "px)";
      else {
        lg.style.maxWidth = "min(640px, 80vw, " + Math.floor(Math.max(KEY_MIN_W, b.r - b.l)) + "px)";
        r = lg.getBoundingClientRect();
        if (r.right > b.r) dx = b.r - r.right;
        if (r.left + dx < b.l) dx = b.l - r.left;
        if (dx) lg.style.left = Math.round(dx) + "px";
      }
      r = lg.getBoundingClientRect();
    }
    var tall = b.b - r.top;
    if (r.height > tall) { lg.style.maxHeight = Math.max(80, Math.floor(tall)) + "px"; lg.style.overflowY = "auto"; }
  }
  function wireKey(d, onToggle) {
    d.addEventListener("toggle", function () { placeKey(d); if (onToggle) onToggle(d.open); });
    d.addEventListener("focusout", function (e) {
      var to = e.relatedTarget;
      if (d.open && to && !d.contains(to)) d.open = false;
    });
    if (d.open) requestAnimationFrame(function () { placeKey(d); });
  }
  // An open Map key closes on Escape (before any other Escape, so the map or the drawer stays open) and on a
  // pointer press outside it; Escape gives the focus back to its toggle. Wired once for the page.
  function wireMapKeys() {
    if (wireMapKeys.done) return;
    wireMapKeys.done = true;
    function openKeys() { return Array.prototype.slice.call(document.querySelectorAll("details[data-map-key][open]")); }
    window.addEventListener("keydown", function (e) {
      if (e.key !== "Escape") return;
      var open = openKeys();
      if (!open.length) return;
      e.preventDefault();
      e.stopImmediatePropagation();
      open.forEach(function (d) { d.open = false; });
      var sum = open[0].querySelector("summary");
      if (sum) sum.focus();
    }, true);
    window.addEventListener("pointerdown", function (e) {
      openKeys().forEach(function (d) { if (!d.contains(e.target)) d.open = false; });
    }, true);
    // round 2 (F2, F3): an open key follows a window that changes size
    window.addEventListener("resize", function () { openKeys().forEach(placeKey); });
  }
  wireMapKeys();
  // The folded Map key of the split view's map (app.js): the same key, its open state kept by the caller.
  FM.mapKey = function (model, open, onToggle) {
    var team = derive(model), prev = CTX;
    CTX = team;
    try {
      var d = el("details", { cls: "fold map-key", "data-map-key": "split", open: !!open }, [
        el("summary", { "data-map-key-summary": "" }, [ic("i-chevron"), Words.t("fm.mapKey")]), legend(team)]);
      wireKey(d, onToggle);
      return d;
    } finally { CTX = prev; }
  };

  // M7 Step 4b.1 round 4 (item c, design section 15): the tally item's words, by which tallies the map
  // shows. A main session tally: a box a main session fills (by its kind, never its name), not quiet or
  // stopped; a role tally: any other tally box, not quiet or stopped. A quiet or stopped tally counts as
  // neither kind; with neither kind on the map the item reads "tally: steps so far".
  function tallyWords(team) {
    var main = false, role = false;
    team.agents.forEach(function (a) {
      if (a.st === "unused" || a.st === "quiet" || a.st === "stopped" || barInfo(a).kind !== "steps") return;
      if (a.main) main = true; else role = true;
    });
    if (main && role) return Words.t("fm.tallyBoth");
    if (main) return Words.t("fm.tallyMain");
    if (role) return Words.t("fm.tallyRole");
    return Words.t("fm.tally");
  }

  // ------------------------------------------------------------ the step flag banner (M7 Step 4a)

  // A run whose step is not the board's step: the amber banner, the head's last child, under the
  // counts (docs/M7-STEP4A-DESIGN.md section 3). f: {lines: [sentences], more: detail line}.
  function flagEl(f) {
    var b = el("div", { cls: "fm-flag", role: "alert", "data-step-flag": "" }, flagKids(f));
    b.__key = JSON.stringify(f);
    return b;
  }
  // M7 Step 4b, section 5: the warnings of the feed, in the map head. One: the 4a banner look.
  // Two or more: one panel, one row each, alarms first; at most 3 rows, then a line.
  // 4b.2.1 12e (4): on a phone the first line is a button and the second sentence opens under it on a tap;
  // the open rows are kept in S.alertOpen so a live update keeps them open. Desktop shows both lines.
  var alertSeq = 0;
  function alertRow(x, alone) {
    var main, more = null;
    if (S && S.phone && x.more) {
      var key = (x.code || "") + "|" + x.main, open = !!S.alertOpen[key], id = "fm-flag-more-" + (++alertSeq);
      var chev = ic("i-unfold");
      chev.setAttribute("class", "ic chev");
      var tog = el("button", { cls: "fm-flag-toggle", type: "button", "aria-expanded": open ? "true" : "false", "aria-controls": id },
                   [x.main, chev]);
      more = el("p", { cls: "fm-flag-more", id: id, hidden: !open, text: x.more });
      tog.addEventListener("click", function () {
        var now = tog.getAttribute("aria-expanded") !== "true";
        tog.setAttribute("aria-expanded", now ? "true" : "false");
        more.hidden = !now;
        if (S) { if (now) S.alertOpen[key] = true; else delete S.alertOpen[key]; }
      });
      main = el("p", { cls: "fm-flag-main" }, [tog]);
    } else {
      main = el("p", { cls: "fm-flag-main", text: x.main });
      more = x.more ? el("p", { cls: "fm-flag-more", text: x.more }) : null;
    }
    return el("div", { cls: "fm-flag", role: alone ? "alert" : null, "data-kind": x.kind, "data-alert": x.code || "" },
              [ic(x.kind === "alarm" ? "i-alarm" : "i-warning"), main, more]);
  }
  function alertsEl(list) {
    if (!list || !list.length) return [];
    var sorted = list.filter(function (x) { return x.kind === "alarm"; }).concat(list.filter(function (x) { return x.kind !== "alarm"; }));
    var shown = sorted.slice(0, 3);
    var out = shown.length === 1 ? [alertRow(shown[0], true)]
      : [el("div", { cls: "fm-alerts", role: "alert", "data-alerts": "" }, shown.map(function (x) { return alertRow(x, false); }))];
    if (sorted.length > 3) out.push(el("p", { cls: "fm-flag-rest", text: Words.tn("fm.moreFlagged", sorted.length - 3) }));
    out.forEach(function (e) { e.setAttribute("data-alerts-part", ""); });
    return out;
  }
  function syncAlerts(head, list) {
    var k = JSON.stringify(list || []);
    if (head.__alerts === k) return;
    head.__alerts = k;
    head.querySelectorAll(":scope > [data-alerts-part]").forEach(function (e) { e.remove(); });
    alertsEl(list).forEach(function (e) { head.appendChild(e); });
  }
  function flagKids(f) {
    return [ic("i-warning")].concat((f.lines || []).map(function (t) { return el("p", { cls: "fm-flag-main", text: t }); }),
                                    f.more ? [el("p", { cls: "fm-flag-more", text: f.more })] : []);
  }
  // A live update keeps the banner element (a screen reader hears it once); only its words change.
  function syncFlag(head, f) {
    var old = head.querySelector(":scope > .fm-flag");
    if (!f) { if (old) old.remove(); return; }
    if (!old) { head.appendChild(flagEl(f)); return; }
    var k = JSON.stringify(f);
    if (old.__key === k) return;
    old.__key = k;
    old.replaceChildren.apply(old, flagKids(f));
  }

  // ------------------------------------------------------------ search (section 7)

  function matches(team, text) {
    var t = text.trim().toLowerCase();
    if (!t) return [];
    // Step 13d: the name as shown counts too (a type word name in the page's language, Words.role)
    function has(a) {
      return a.name.toLowerCase().indexOf(t) >= 0 || Words.role(a.name).toLowerCase().indexOf(t) >= 0 ||
        String(a.role || "").toLowerCase().indexOf(t) >= 0 || Words.roleOf(a.role || "").toLowerCase().indexOf(t) >= 0;
    }
    function first(a) { return a.name.toLowerCase().indexOf(t) === 0 || Words.role(a.name).toLowerCase().indexOf(t) === 0; }
    var hit = team.agents.filter(has);
    var order = {};
    team.agents.forEach(function (a, i) { order[a.id] = i; });
    hit.sort(function (x, y) {
      var sx = first(x) ? 0 : 1, sy = first(y) ? 0 : 1;
      return sx - sy || order[x.id] - order[y.id];
    });
    return hit;
  }

  function groupOf(team, id) {
    var a = team.by[id];
    while (a && a.up !== "owner") a = team.by[a.up];
    return a ? (team.kids[a.id].length ? groupWords(nameOf(a.id)) : Words.t("fm.directlyUnder", { name: ownerName() })) : "";
  }

  function closeResults() {
    var r = S && S.root.querySelector("#fm-results");
    var inp = S && S.root.querySelector("#fm-q");
    if (r) r.remove();
    if (inp) { inp.setAttribute("aria-expanded", "false"); inp.removeAttribute("aria-activedescendant"); }
    return !!r;
  }

  function showResults(text) {
    var inp = S.root.querySelector("#fm-q");
    if (!inp) return;
    var box = inp.parentNode;
    closeResults();
    if (!text.trim()) return;
    var t = text.trim(), tl = t.toLowerCase();
    var hit = matches(S.team, text);
    var ul = el("ul", { cls: "results", id: "fm-results", role: "listbox", "aria-label": Words.t("fm.matchLabel") });
    if (!hit.length) ul.appendChild(el("li", { cls: "r-none", role: "presentation", text: Words.t("fm.noMatch", { text: t }) }));
    hit.slice(0, 8).forEach(function (a, i) {
      var said = Words.role(a.name), at = said.toLowerCase().indexOf(tl);
      var name = at >= 0 ? [said.slice(0, at), el("mark", { text: said.slice(at, at + t.length) }), said.slice(at + t.length)] : [said];
      var li = el("li", { role: "option", id: "fm-opt-" + i, "data-pick": a.id, "aria-selected": i === 0 ? "true" : "false" }, [
        stIcon(a.st, false), el("span", { cls: "r-name" }, name),
        el("span", { cls: "r-meta", text: Words.roleOf(a.role) + ", " + WORD[a.st] + ", " + groupOf(S.team, a.id) })]);
      li.addEventListener("mousedown", function (e) { e.preventDefault(); });
      li.addEventListener("click", function () { pick(a.id); });
      ul.appendChild(li);
    });
    if (hit.length > 8) ul.appendChild(el("li", { cls: "r-none", role: "presentation", text: Words.tn("fm.typeMore", hit.length - 8) }));
    box.appendChild(ul);
    inp.setAttribute("aria-expanded", "true");
    if (hit.length) inp.setAttribute("aria-activedescendant", "fm-opt-0");
  }

  function wireSearch() {
    var inp = S.root.querySelector("#fm-q");
    if (!inp) return;
    var timer = null;
    inp.addEventListener("input", function () {
      S.q = inp.value;
      clearTimeout(timer);
      timer = setTimeout(function () { if (S) showResults(inp.value); }, 120);
    });
    inp.addEventListener("keydown", function (e) {
      var opts = Array.prototype.slice.call(S.root.querySelectorAll("#fm-results [role=option]"));
      var i = opts.findIndex(function (o) { return o.getAttribute("aria-selected") === "true"; });
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        if (!opts.length) { if (inp.value.trim()) showResults(inp.value); return; }
        opts[i].setAttribute("aria-selected", "false");
        i = (i + (e.key === "ArrowDown" ? 1 : opts.length - 1)) % opts.length;
        opts[i].setAttribute("aria-selected", "true");
        inp.setAttribute("aria-activedescendant", opts[i].id);
        if (opts[i].scrollIntoView) opts[i].scrollIntoView({ block: "nearest" });
      } else if (e.key === "Enter" && opts[i]) {
        e.preventDefault();
        pick(opts[i].getAttribute("data-pick"));
      }
    });
  }

  // A pick: unfold the set that holds the agent, select it, zoom to at least 100%, centre it,
  // open its box, scroll the list to its row. On a phone the Chart view first.
  function pick(id) {
    if (!S || !S.team.by[id]) return;
    S.q = "";
    closeResults();
    var sk = setOfAgent(S.team, id);
    if (sk && S.folded[sk]) {
      delete S.folded[sk];
      if (S.hand[sk]) { delete S.hand[sk]; saveFolds(); }
    }
    // 12f: a pick from the List draws the first Chart, which Arrange lays out then; the picked agent's stack is
    // kept open in that arrangement (S.pin), or Arrange could fold it again and the box would not show
    S.pin = sk && !S.arr ? sk : null;
    if (S.phone) S.pv = "chart";
    S.sel = id;
    render({ centre: id, zoomAtLeast: 1, focusNode: id });
  }

  // ------------------------------------------------------------ folding

  // R10: a fold that could not be saved says so, in the head, until the next good save or
  // until the window closes.
  // M7 Step 4b.1 (section 8): one p.fm-warn[role=status], made once when the map opens and kept
  // through every redraw; only its text is set or emptied, so a screen reader hears each change once.
  var FOLD_NOTE = Words.t("fm.foldNotSaved");
  function foldWarnEl() {
    if (!S.warnEl) S.warnEl = el("p", { cls: "fm-warn", role: "status", "data-fold-warn": "" });
    S.warnEl.textContent = S.foldWarn ? FOLD_NOTE : "";
    S.warnEl.hidden = !S.foldWarn;
    return S.warnEl;
  }

  // round 3 (skeptic, round 2): only the folds the person made by hand (S.hand) are saved; the folds
  // Arrange made for this screen (in S.folded only) are never saved
  function saveFolds() {
    if (S && S.onFold) S.onFold(S.pid, Object.keys(S.hand).filter(function (k) { return S.hand[k] && S.team.sets[k]; }));
  }

  function toggleSet(k, opening) {
    if (!S.team.sets[k]) return;
    var s = S.team.sets[k];
    if (S.folded[k]) { delete S.folded[k]; delete S.hand[k]; } else { S.folded[k] = true; S.hand[k] = true; }
    saveFolds();
    // M7 Step 4b.2.1 (section 4): the person's folds are fixed, the rows are searched again, then Fit
    if (S.folded[k]) {
      if (S.sel && setOfAgent(S.team, S.sel) === k) S.sel = "";
      render({ focus: "[data-fold-box=\"" + q(k) + "\"]", arrange: "fold", set: k });
    } else {
      render({ focus: opening === "list" ? "[data-item=\"" + q(s.ids[0]) + "\"]" : "[data-node=\"" + q(s.ids[0]) + "\"]", arrange: "unfold", set: k });
    }
  }

  // ------------------------------------------------------------ the window

  // M7 Step 4b.2 round 4: the whole full window takes no text selection while a map drag is live.
  function noSel(on) { if (S && S.root) S.root.classList.toggle("fm-nosel", !!on); }
  // M7 Step 4b.2 round 5: a release anywhere off the frame ends the press AND the drag (a fast press that
  // left the frame before its first 6 px were heard has no capture, so the frame never hears its release;
  // the drag it left behind followed the mouse with no button held). The frame's own release ends it in
  // endDrag.
  function offFrameRelease(e) {
    if (S && S.pan && S.pan.contains(e.target)) return;
    if (S && S.dropPress && S.dropPress(e)) return;     // endDrag set pressLive and the window's class
    if (!pressLive) return;
    pressLive = false;
    noSel(false);
  }

  function root() {
    var r = document.getElementById("fullmap");
    if (!r) {
      r = el("section", { cls: "fm", id: "fullmap", role: "dialog", "aria-modal": "true", "aria-labelledby": "fm-title" });
      r.addEventListener("keydown", onKey);
      document.body.appendChild(r);
      // Safari does not focus a button it taps, so focus can sit on the page body: the
      // window's keys (Escape, Tab) still reach it from there.
      document.addEventListener("keydown", function (e) { if (S && !S.root.contains(e.target)) onKey(e); });
      // M7 Step 4b.2 round 4: while a press on the frame is down, no text selection starts anywhere
      // (WebKit anchors one in the window's head or the legend, outside the frame); a release off the
      // frame ends it (a drag's own release on the frame ends it in endDrag); any key after a press
      // lets a focus move the map again.
      document.addEventListener("selectstart", function (e) { if (pressLive && S) e.preventDefault(); }, true);
      window.addEventListener("pointerup", offFrameRelease, true);
      window.addEventListener("pointercancel", offFrameRelease, true);
      // round 5: a mouse (or pen) move with no button down always ends a press or drag still held for it,
      // whether pressLive is still set or not
      window.addEventListener("pointermove", function (e) {
        if (e.pointerType === "touch" || e.buttons) return;
        if (S && S.dropPress && S.dropPress(e)) return;
        if (!pressLive) return;
        pressLive = false;
        noSel(false);
      }, true);
      document.addEventListener("keydown", function () {
        viaPointer = false;
        // the window's own scroll before this key moved the focus (some engines scroll it toward a box
        // before the box hears its focus); kept only while this key's own focus move runs
        keyTop = S && S.root ? S.root.scrollTop : null;
        window.setTimeout(function () { keyTop = null; }, 0);
      }, true);
    }
    return r;
  }

  function onKey(e) {
    if (!S) return;
    if (e.key === "Escape") {
      e.preventDefault();
      e.stopPropagation();
      if (closeResults()) { var inp = S.root.querySelector("#fm-q"); if (inp) inp.focus(); return; }
      if (S.sel) { closeBox(true); return; }
      FM.close("escape");
      return;
    }
    if (e.key === "Tab") trap(e);
  }

  function trap(e) {
    var items = Array.prototype.slice.call(S.root.querySelectorAll("button, input, a[href], [tabindex]")).filter(function (n) {
      return !n.disabled && n.getAttribute("tabindex") !== "-1" && n.getClientRects().length > 0 && !n.closest("[hidden]");
    });
    if (!items.length) { e.preventDefault(); return; }
    var first = items[0], last = items[items.length - 1], act = document.activeElement;
    var inside = S.root.contains(act);
    if (e.shiftKey && (act === first || !inside)) { e.preventDefault(); last.focus(); }
    else if (!e.shiftKey && (act === last || !inside)) { e.preventDefault(); first.focus(); }
  }

  function closeBox(focusBack) {
    var id = S.sel;
    S.sel = "";
    S.root.querySelectorAll(".box").forEach(function (b) { b.remove(); });
    S.root.querySelectorAll("button.node[data-sel]").forEach(function (n) {
      n.removeAttribute("data-sel"); n.setAttribute("aria-expanded", "false"); n.removeAttribute("aria-controls");
    });
    S.root.querySelectorAll(".item[aria-current=\"true\"]").forEach(function (n) { n.setAttribute("aria-current", "false"); });
    if (focusBack && id) {
      var n = S.root.querySelector("button.node[data-node=\"" + q(id) + "\"]") || S.root.querySelector(".item[data-item=\"" + q(id) + "\"]");
      if (n) n.focus({ preventScroll: true });
    }
  }

  function keyOf(n) {
    if (!n || !S || !S.root.contains(n)) return null;
    var keys = ["data-node", "data-item", "data-fold", "data-fold-row", "data-filter", "data-zoom", "data-view", "data-fold-all"];
    for (var i = 0; i < keys.length; i++) {
      if (n.hasAttribute(keys[i])) return "[" + keys[i] + "=\"" + q(n.getAttribute(keys[i])) + "\"]";
    }
    // round 4 (skeptic, round 3): a warning's toggle on a phone, known by its warning's code, so a live update that
    // draws the warnings again gives focus back to the same warning's toggle
    var flag = n.classList.contains("fm-flag-toggle") && n.closest(".fm-flag[data-alert]");
    if (flag) return ".fm-flag[data-alert=\"" + q(flag.getAttribute("data-alert")) + "\"] .fm-flag-toggle";
    if (n.id) return "#" + n.id;
    if (n.classList.contains("pan")) return ".pan";
    return null;
  }

  // Draws the whole window from S. opts: focus (a selector), focusNode (an id), centre (an
  // id), zoomAtLeast, keepView (keep zoom and scroll), first (the window just opened).
  function render(opts) {
    opts = opts || {};
    var r = S.root;
    var oldPan = r.querySelector(".pan");
    var oldSide = r.querySelector(".fm-side");
    var view = oldPan ? { sl: oldPan.scrollLeft, st: oldPan.scrollTop, z: S.z, ox: S.off ? S.off.x : 0, oy: S.off ? S.off.y : 0 } : null;
    S.off = { x: 0, y: 0 };
    var sideTop = oldSide ? oldSide.scrollTop : 0;
    var rootTop = r.scrollTop;
    var focusSel = opts.focus || (opts.focusNode ? null : keyOf(document.activeElement));
    if (S.io) { S.io.disconnect(); S.io = null; }
    S.phone = phoneWidth();
    var team = S.team, phone = S.phone, model = S.model;
    r.toggleAttribute("data-phone", phone);
    pressLive = false;                                  // a drag on the old frame ends with it
    r.classList.remove("fm-nosel");
    r.replaceChildren();
    var close = el("button", { cls: "fm-close", type: "button", "aria-label": Words.t("fm.closeMap") }, [ic("i-close")]);
    close.addEventListener("click", function () { FM.close("button"); });
    r.appendChild(el("header", { cls: "fm-head" }, [
      el("div", { cls: "fm-titles" }, [el("p", { cls: "fm-kicker", text: Words.t("fm.teamMap") }),
        el("h1", { cls: "fm-title", id: "fm-title", text: model.title || model.pid }),
        idLine(model),
        model.loading ? null : el("p", { cls: "fm-sub", text: subLine(team) }),
        model.loading ? null : roundLine(model),
        model.loading ? null : countsEl(team), foldWarnEl()]),
      el("div", { cls: "fm-right" }, [close]),
      model.loading || !model.flag ? null : flagEl(model.flag)
    ].concat(model.loading ? [] : alertsEl(model.alerts))));
    r.querySelector(".fm-head").__alerts = JSON.stringify(model.alerts || []);
    if (model.loading) {
      r.appendChild(el("div"));
      r.appendChild(el("div"));
      r.appendChild(el("div", { cls: "fm-body fm-loading-body" }, [el("div", { cls: "pan-wrap" }, [
        el("div", { cls: "pan" }, [el("p", { cls: "fm-loading", text: Words.t("fm.reading") })])])]));
      if (opts.first) close.focus();
      return;
    }
    // tools
    var search = el("div", { cls: "search" }, [
      el("label", { "for": "fm-q", text: Words.t("fm.findLabel") }), ic("i-search"),
      el("input", { id: "fm-q", type: "search", placeholder: Words.t("fm.find"), autocomplete: "off", spellcheck: "false",
                    role: "combobox", "aria-expanded": "false", "aria-controls": "fm-results", "aria-autocomplete": "list" })]);
    search.querySelector("input").value = S.q || "";
    var zv = el("span", { cls: "zoom-val", "aria-live": "polite" });
    var zminus = el("button", { cls: "zbtn icon-only", type: "button", "aria-label": Words.t("fm.zoomOut"), "data-zoom": "out" }, [ic("i-minus")]);
    var zplus = el("button", { cls: "zbtn icon-only", type: "button", "aria-label": Words.t("fm.zoomIn"), "data-zoom": "in" }, [ic("i-add")]);
    var zfit = el("button", { cls: "zbtn", type: "button", "data-zoom": "fit", text: Words.t("fm.fit") });
    var zone = el("button", { cls: "zbtn", type: "button", "data-zoom": "100", text: "100%" });
    var setKeys = Object.keys(team.sets);
    var allFolded = setKeys.length > 0 && setKeys.every(function (k) { return S.folded[k]; });
    var zfold = setKeys.length ? el("button", { cls: "zbtn", type: "button", "data-fold-all": allFolded ? "unfold" : "fold" },
                                    [ic(allFolded ? "i-unfold" : "i-fold"), allFolded ? Words.t("fm.unfoldAll") : Words.t("fm.foldAll")]) : null;
    // M7 Step 4b.2.1 (section 4): Arrange starts again from everything unfolded (the saved folds cleared),
    // then Fit; the note under the bar says what it did
    var zarr = el("button", { cls: "zbtn arrange", type: "button", "data-arrange": "" }, [ic("i-arrange"), Words.t("fm.arrange")]);
    zarr.addEventListener("click", function () {
      S.folded = {};
      S.hand = {};
      saveFolds();
      render({ arrange: "button", focus: "[data-arrange]" });
    });
    var note = el("p", { cls: "arrange-note", "aria-live": "polite", "data-arrange-note": "" });
    var view2 = phone ? (S.pv === "list" ? "list" : "chart") : "both";
    if (phone) {
      var seg = el("div", { cls: "seg view", role: "group", "aria-label": Words.t("split.showAs") });
      ["chart", "list"].forEach(function (v) {
        var b = el("button", { type: "button", "data-view": v, "aria-pressed": view2 === v ? "true" : "false", text: v === "chart" ? Words.t("split.chart") : Words.t("split.list") });
        b.addEventListener("click", function () { if (S.pv !== v) { S.pv = v; render({ focus: "[data-view=\"" + v + "\"]" }); } });
        seg.appendChild(b);
      });
    }
    // 4b.2.1 12e (2, 3): on a phone Chart / List and the search share one row, and the Arrange note sits under
    // the map frame (placed once the frame is in the body); the desktop tools line is unchanged
    var zbar = view2 === "list" ? null : el("div", { cls: "zoom-bar", role: "group", "aria-label": Words.t("fm.zoom") }, [zminus, zv, zplus, zfit, zone, zarr, zfold]);
    var tools = phone ? el("div", { cls: "fm-tools" }, [el("div", { cls: "fm-find" }, [seg, search]), zbar])
      : view2 === "list" ? el("div", { cls: "fm-tools" }, [search])
      // M7 Step 8 (section 5): on a desktop the folded Map key sits on the tools row; opened, it lies over the
      // top of the map, so the map keeps its whole height
      : el("div", { cls: "fm-tools" }, [search, zbar, mapKey(team), note]);
    r.appendChild(tools);
    // M7 Step 8: the key's row is empty on a desktop too (the folded key is on the tools row); the phone keeps
    // its key under the map, as before
    r.appendChild(el("div"));
    var body = el("div", { cls: "fm-body" });
    r.appendChild(body);
    var chart = el("div", { cls: "chart", role: "group", "aria-label": Words.t("fm.chartOf", { name: model.title || model.pid }) });
    var zoomer = el("div", { cls: "zoomer" }, [chart]);
    var pan = el("div", { cls: "pan", tabindex: "0", "aria-label": Words.t("fm.panLabel") }, [zoomer]);
    var wrap = el("div", { cls: "pan-wrap" }, [pan]);
    var res, how = null;
    S.nodeEls = {};
    S.view = view2;
    if (view2 !== "list") {
      body.appendChild(wrap);
      if (phone) wrap.after(note);                       // 12e (3): between the frame and the drag hint
      // M7 Step 4b.2.1 (sections 4 and 5): the map is arranged for this frame when it is first drawn in it,
      // on the Arrange button, after a fold or an unfold and (9c, F) after a team change; any other drawing
      // gives every box the same place again
      how = arrangeHow(opts, phone);
      if (how) runArrange(team, pan.clientWidth, pan.clientHeight, how, opts);
      else if (S.noteHow === "open" && S.arr) S.note = openNoteNow();
      res = layout(chart, team, layoutOpts(), S.nodeEls);
      markPaused(chart, team);
    } else {
      res = measure(team);
    }
    S.res = res;
    note.textContent = S.note || "";
    // 4b.2.1: Arrange may have folded stacks on open, so the Fold all button is made again from the folds now
    // (foldAllButton wires its own click)
    if (zfold) { var nfold = foldAllButton(); if (nfold) { zfold.replaceWith(nfold); zfold = nfold; } }
    var side = null;
    if (view2 !== "chart") { side = makeSide(team, res); body.appendChild(side); }
    if (phone && view2 === "chart") {
      r.appendChild(el("p", { cls: "fm-hint", text: Words.t("fm.phoneHint") }));
      r.appendChild(legend(team));
    }
    if (phone && view2 === "list") r.appendChild(legend(team));

    // folding
    wireFolds(chart);
    if (zfold && !zfold.__wired) { zfold.__wired = true; wireFoldAll(zfold); }
    wireSearch();
    if (side) {
      wireSide(side);
      side.scrollTop = sideTop;
    }
    if (view2 === "list") {
      r.scrollTop = rootTop;
      restoreFocus(focusSel, opts, close);
      return;
    }

    // zoom and pan (section 8). The chart's size is read from S.res, so a live update that
    // changes it keeps the zoom and the place (R5).
    function fitZ() { return Math.min(1, (pan.clientWidth - 2) / S.res.W, (pan.clientHeight - 2) / S.res.H); }
    var zmax = 1.5;
    // Minus stops at 20% (or 50% / Fit when they are higher), and goes further only as far as
    // Fit; Fit always shows the whole chart (2026-10-28).
    function lowest() { var fit = fitZ(); return Math.min(Math.max(0.2, Math.min(fit, 0.5)), fit); }
    var z = 1;
    // M7 Step 4b.2 round 3 (docs/M7-STEP4B2-ROUND3-DESIGN.md, the owner's limit of 2026-11-03): each side
    // on its own is "scrolling" (the chart at this zoom is wider, or taller, than the frame: it moves by
    // the frame's own scroll, as before) or "fitting" (as wide or as tall as the frame, or smaller: it moves
    // by an offset of the chart inside the frame, its scroll stays 0). On a fitting side the zoomer takes
    // the frame's size and clips, so the offset never gives the frame scroll room. ox and oy: the chart's
    // left and top edges in the frame on a fitting side (0 on a scrolling side).
    var ox = 0, oy = 0, fx = false, fy = false;
    function sizeZoomer() {
      var cw = S.res.W * z, chh = S.res.H * z;
      for (var i = 0; i < 3; i++) {                     // a scrollbar on one side can turn the other one
        var nx = cw <= pan.clientWidth, ny = chh <= pan.clientHeight;
        if (i && nx === fx && ny === fy) break;
        fx = nx; fy = ny;
        zoomer.style.width = fx ? "100%" : cw + "px";
        zoomer.style.height = fy ? "100%" : chh + "px";
        zoomer.style.overflowX = fx ? "clip" : "";
        zoomer.style.overflowY = fy ? "clip" : "";
      }
      if (!fx) ox = 0;
      if (!fy) oy = 0;
      paintOff();
      zv.textContent = Math.round(z * 100) + "%";
    }
    function paintOff() {
      chart.style.transform = "translate(" + ox + "px, " + oy + "px) scale(" + z + ")";
      S.off = { x: ox, y: oy };
    }
    // Where a fitting side's edge may go. whole: the whole chart in the frame (0 to F - C, after a zoom,
    // Fit and "Find an agent"); else as far as you like, with KEEP_IN px of the chart left inside.
    function room(F, C, whole) {
      if (whole) return [0, Math.max(0, F - C)];
      var keep = Math.min(KEEP_IN, C, F);
      return [keep - C, F - keep];
    }
    // The chart's left and top edges in the frame, whatever the kind of side.
    function edgeL() { return ox - pan.scrollLeft; }
    function edgeT() { return oy - pan.scrollTop; }
    // Puts the chart's left and top edges at x and y (null: that side stays): a fitting side by the
    // offset, held to its room; a scrolling side by the scroll, held by its range as before.
    function goTo(x, y, whole) {
      var ox0 = ox, oy0 = oy;
      if (x !== null && fx) { var bx = room(pan.clientWidth, S.res.W * z, whole); ox = Math.max(bx[0], Math.min(bx[1], x)); }
      if (y !== null && fy) { var by = room(pan.clientHeight, S.res.H * z, whole); oy = Math.max(by[0], Math.min(by[1], y)); }
      paintOff();
      if (x !== null) pan.scrollLeft = fx ? 0 : -x;
      if (y !== null) pan.scrollTop = fy ? 0 : -y;
      if (ox !== ox0 || oy !== oy0) window.requestAnimationFrame(placeBox);
    }
    S.goTo = goTo;
    // After a live update, a fold or a resize: the same zoom, a fitting side keeps its offset (held to
    // its room for the new size), a scrolling side keeps its scroll.
    function hold(sl, st, x0, y0) { goTo(fx ? x0 : -sl, fy ? y0 : -st, false); }
    function applyZoom(nz, ax, ay) {
      nz = Math.max(lowest(), Math.min(zmax, nz));
      if (ax === undefined) { ax = pan.clientWidth / 2; ay = pan.clientHeight / 2; }
      var cx = (pan.scrollLeft + ax - ox) / z, cy = (pan.scrollTop + ay - oy) / z;
      z = nz;
      S.z = z;
      sizeZoomer();
      goTo(ax - cx * z, ay - cy * z, true);
      placeBox();
    }
    S.applyZoom = applyZoom;
    // After a live update: the same zoom and the same place in the chart.
    S.keepZoom = function () {
      var sl = pan.scrollLeft, st = pan.scrollTop, x0 = ox, y0 = oy;
      sizeZoomer();
      hold(sl, st, x0, y0);
    };
    zminus.addEventListener("click", function () { applyZoom(z / 1.25); });
    zplus.addEventListener("click", function () { applyZoom(z * 1.25); });
    S.fitNow = function () { applyZoom(fitZ()); goTo(0, 0, true); placeBox(); };
    zfit.addEventListener("click", S.fitNow);
    zone.addEventListener("click", function () { applyZoom(1); });
    // M7 Step 4b.2 (item B, design note 2.3): a plain wheel zooms toward the pointer, x1.1 per notch
    // (1.1 ^ (-dy / 100), each event's |dy| capped at 100; lines and pages turned into px); Ctrl or Cmd
    // + wheel and a trackpad pinch do the same. A sideways wheel or swipe pans sideways as before, and
    // Shift + wheel pans sideways too. The page never scrolls from inside the frame.
    pan.addEventListener("wheel", function (e) {
      viaPointer = true;
      var dy = e.deltaY, dx = e.deltaX;
      if (e.deltaMode === 1) { dy *= 100 / 3; dx *= 100 / 3; }
      else if (e.deltaMode === 2) { dy *= pan.clientHeight; dx *= pan.clientWidth; }
      if (!e.ctrlKey && !e.metaKey) {
        if (Math.abs(dx) > Math.abs(dy)) return;                 // sideways: the frame's own scroll
        if (e.shiftKey) { e.preventDefault(); pan.scrollLeft += dy; return; }
      }
      e.preventDefault();
      if (!dy) return;
      dy = Math.max(-100, Math.min(100, dy));
      var pr = pan.getBoundingClientRect();
      applyZoom(z * Math.pow(1.1, -dy / 100), e.clientX - pr.left, e.clientY - pr.top);
    }, { passive: false });
    pan.addEventListener("keydown", function (e) {
      if (e.target !== pan) return;
      if (e.key === "+" || e.key === "=") { e.preventDefault(); applyZoom(z * 1.25); }
      else if (e.key === "-") { e.preventDefault(); applyZoom(z / 1.25); }
      else if (e.key === "0") { e.preventDefault(); applyZoom(1); }
      // round 3 (design 3.5): on a fitting side an arrow moves the chart 40 px; a scrolling side as before
      else if ((e.key === "ArrowLeft" || e.key === "ArrowRight") && fx) {
        e.preventDefault(); goTo(edgeL() + (e.key === "ArrowLeft" ? 40 : -40), null, false);
      } else if ((e.key === "ArrowUp" || e.key === "ArrowDown") && fy) {
        e.preventDefault(); goTo(null, edgeT() + (e.key === "ArrowUp" ? 40 : -40), false);
      }
    });
    // M7 Step 4b.2 (item B, design note 2.1 to 2.4): grab and drag from anywhere in the frame, boxes,
    // the owner's slab and the fold buttons included (never inside the open agent box). Under the move
    // threshold (6 px for a mouse or a pen, 10 px for a finger, from the press point) the press is a click
    // as before; past it the map follows 1:1 from the press point and the click is cancelled. One finger
    // drags and glides on after release; two fingers pinch the map only, around their midpoint; when one
    // lifts, the other drags on with no jump; a third finger is ignored.
    var drag = null, pinch = null, ptrs = {}, swallow = false, glide = null;
    function nPtrs() { return Object.keys(ptrs).length; }
    function stopGlide() { if (glide) { window.cancelAnimationFrame(glide.raf); glide = null; } }
    function startDrag(id, x, y, type, moved) {
      drag = { x: x, y: y, el: edgeL(), et: edgeT(), moved: !!moved, id: id, type: type, trail: [] };
    }
    function startPinch() {
      var ids = Object.keys(ptrs), a = ptrs[ids[0]], b = ptrs[ids[1]], pr = pan.getBoundingClientRect();
      var mx = (a.x + b.x) / 2 - pr.left, my = (a.y + b.y) / 2 - pr.top;
      pinch = { d0: Math.max(1, Math.hypot(b.x - a.x, b.y - a.y)), z0: z, cx: (pan.scrollLeft + mx - ox) / z, cy: (pan.scrollTop + my - oy) / z };
      if (drag) drag.moved = true;                      // the second finger cancels the first one's tap
      live(true);
    }
    // round 4: a live drag (or pinch) marks the frame "dragging" and the whole window "fm-nosel" (no text
    // selection anywhere in it); a selection already painted is cleared when the map starts to move
    function live(on) {
      pan.classList.toggle("dragging", on);
      noSel(on);
    }
    function clearSel() {
      var s = window.getSelection && window.getSelection();
      if (s && s.rangeCount && String(s).length) s.removeAllRanges();
    }
    pan.addEventListener("pointerdown", function (e) {
      viaPointer = true;
      if (e.target.closest(".box")) return;
      if (e.pointerType === "mouse" && e.button !== 0) return;
      stopGlide();
      if (nPtrs() >= 2) return;                         // a third finger is ignored
      pressLive = true;
      ptrs[e.pointerId] = { x: e.clientX, y: e.clientY };
      if (nPtrs() === 1) startDrag(e.pointerId, e.clientX, e.clientY, e.pointerType, false);
      else if (e.pointerType === "touch") startPinch();
    });
    pan.addEventListener("pointermove", function (e) {
      if (!ptrs[e.pointerId]) return;
      ptrs[e.pointerId] = { x: e.clientX, y: e.clientY };
      if (pinch && nPtrs() === 2) {
        var ids = Object.keys(ptrs), a = ptrs[ids[0]], b = ptrs[ids[1]], pr = pan.getBoundingClientRect();
        var mx = (a.x + b.x) / 2 - pr.left, my = (a.y + b.y) / 2 - pr.top;
        applyZoom(pinch.z0 * Math.hypot(b.x - a.x, b.y - a.y) / pinch.d0, mx, my);
        goTo(mx - pinch.cx * z, my - pinch.cy * z, true);
        placeBox();
        return;
      }
      if (!drag || drag.id !== e.pointerId) return;
      var dx = e.clientX - drag.x, dy = e.clientY - drag.y;
      if (!drag.moved && Math.hypot(dx, dy) < (drag.type === "touch" ? 10 : 6)) return;
      if (!drag.moved) { drag.moved = true; try { pan.setPointerCapture(drag.id); } catch (err) { /* gone */ } clearSel(); }
      live(true);
      goTo(drag.el + dx, drag.et + dy, false);
      var now = performance.now();
      drag.trail.push({ t: now, x: e.clientX, y: e.clientY });
      while (drag.trail.length > 2 && now - drag.trail[0].t > 80) drag.trail.shift();
    });
    function endDrag(e) {
      if (!ptrs[e.pointerId]) return;
      delete ptrs[e.pointerId];
      pressLive = nPtrs() > 0;
      if (pinch) {
        pinch = null;
        var left = Object.keys(ptrs)[0];
        // the finger still down drags on from where it is, with no jump
        if (left !== undefined) { startDrag(+left, ptrs[left].x, ptrs[left].y, "touch", true); return; }
      }
      var d = drag;
      drag = null;
      live(false);
      if (d && d.moved) {
        swallow = true;                                 // the click this release makes opens nothing
        window.setTimeout(function () { swallow = false; }, 0);
        if (d.type === "touch" && e.type === "pointerup") glideOn(d.trail);
      }
    }
    // the glide after a one finger drag: at the finger's speed over its last 80 ms, slowing at 0.998 per ms,
    // stopping under 0.02 px per ms or at the chart's edge (a fitting side: at its KEEP_IN limit); none with
    // reduced motion
    function glideOn(trail) {
      if (trail.length < 2 || (window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches)) return;
      var a = trail[0], b = trail[trail.length - 1], dt = b.t - a.t;
      if (dt <= 0) return;
      var vx = (b.x - a.x) / dt, vy = (b.y - a.y) / dt, last = performance.now();
      if (Math.hypot(vx, vy) < 0.02) return;
      glide = { raf: 0 };
      function step(t) {
        if (!glide) return;
        var ms = Math.max(0, t - last); last = t;
        var l0 = edgeL(), t0 = edgeT();
        goTo(l0 + vx * ms, t0 + vy * ms, false);
        var k = Math.pow(0.998, ms);
        vx *= k; vy *= k;
        if (Math.hypot(vx, vy) < 0.02 || (edgeL() === l0 && edgeT() === t0 && ms > 0)) { glide = null; return; }
        glide.raf = window.requestAnimationFrame(step);
      }
      glide.raf = window.requestAnimationFrame(step);
    }
    pan.addEventListener("click", function (e) {
      if (swallow) { swallow = false; e.stopPropagation(); e.preventDefault(); }
    }, true);
    pan.addEventListener("pointerup", endDrag);
    pan.addEventListener("pointercancel", endDrag);
    // round 4: a mouse release the frame never heard (let go outside the browser window) ends the drag at
    // the next mouse move with no button down, so the window never stays unselectable. Round 5: the same for
    // a release off the frame inside the window; it ends that pointer's own press, of any kind (true when it
    // had one), and a pinch's other finger drags on as in endDrag (this replaces round 4's dropMouse)
    S.dropPress = function (e) {
      if (!ptrs[e.pointerId]) return false;
      endDrag(e);
      return true;
    };
    pan.addEventListener("scroll", function () { window.requestAnimationFrame(placeBox); });
    // M7 Step 4b.2 round 4: a box (or any control on the chart) that takes focus from the keyboard while
    // not fully inside the frame brings the map back, as "Find an agent" does: centred, a fitting side
    // held so the whole chart shows, the zoom kept. A focus the pointer gave moves nothing.
    pan.addEventListener("focusin", function (e) {
      var t = e.target;
      if (viaPointer || t === pan || !chart.contains(t)) return;
      var pr = pan.getBoundingClientRect(), er = t.getBoundingClientRect();
      var l = er.left - pr.left - pan.clientLeft, tp = er.top - pr.top - pan.clientTop;
      var F = pan.clientWidth, H = pan.clientHeight;
      if (l >= -0.5 && tp >= -0.5 && l + er.width <= F + 0.5 && tp + er.height <= H + 0.5) return;
      stopGlide();
      // the window does not jump toward where the box was: its scroll from before the key comes back,
      // and it moves only as far as needed to show the box in its new place
      if (keyTop !== null && r.scrollTop !== keyTop) r.scrollTop = keyTop;
      goTo(edgeL() + F / 2 - (l + er.width / 2), edgeT() + H / 2 - (tp + er.height / 2), true);
      placeBox();
      var nr = t.getBoundingClientRect();
      if ((nr.top < 0 || nr.bottom > window.innerHeight) && t.scrollIntoView) t.scrollIntoView({ block: "nearest", inline: "nearest" });
    });

    // opening zoom (M7 Step 4b.2.1, the owner's Q5): the desktop opens at Fit after Arrange, top left; a
    // phone opens at 100% with the owner centred at the top. The Arrange button, a fold or an unfold go
    // to Fit on both (section 4); a drawing that arranged nothing keeps the zoom and the place.
    if (view && opts.keepView && !how) {
      z = view.z || 1;
      applyZoom(view.z || 1, 0, 0);
      hold(view.sl, view.st, view.ox, view.oy);
    } else if (opts.exactZoom) {
      applyZoom(opts.exactZoom, 0, 0);
    } else if (!phone || (how && how !== "open" && how !== "space")) {
      // round 2 (touch rule, the owner's yes 2026-11-07): on a touch screen (a coarse pointer) the full map
      // OPENS at the zoom where every box is at least 44 px tall (44 / 72, OPEN_TAP_Z), never below; with a mouse it
      // opens at Fit as approved (Q5). The Arrange button, a fold or an unfold still go to Fit.
      var z0 = fitZ();
      if (how === "open" || how === "space") z0 = Math.max(z0, Math.min(1, coarsePointer() ? OPEN_TAP_Z : 0));
      applyZoom(z0, 0, 0);
      goTo(0, 0, true);
      pan.scrollLeft = 0;
      pan.scrollTop = 0;
    } else {
      applyZoom(1, 0, 0);
      if (res.R.owner) { pan.scrollLeft = res.R.owner.cx - pan.clientWidth / 2; pan.scrollTop = 0; }
    }

    // only boxes in view animate (section 12)
    if (window.IntersectionObserver) {
      S.io = new IntersectionObserver(function (ents) {
        ents.forEach(function (en) { if (en.isIntersecting) en.target.setAttribute("data-inview", ""); else en.target.removeAttribute("data-inview"); });
        runLines();
      }, { root: pan, threshold: 0 });
    }
    S.pan = pan; S.chart = chart; S.wrap = wrap;
    wireNodes(chart);
    watchSizes();
    S.zoom = function () { return z; };

    if (opts.centre && res.R[opts.centre]) {
      if (opts.zoomAtLeast && z < opts.zoomAtLeast) applyZoom(opts.zoomAtLeast);
      centreOn(opts.centre);
    }
    if (S.sel && team.by[S.sel] && res.R[S.sel]) select(S.sel, opts.centre ? "pick" : "keep");
    else if (S.sel && !(team.by[S.sel] && res.R[S.sel])) S.sel = "";
    r.scrollTop = rootTop;
    restoreFocus(focusSel, opts, close);
  }

  // M7 Step 4b round 3 (B2, 2026-10-31): every line touches both boxes it joins. The lines
  // are routed from the boxes' measured sizes; when a box's size changes after that (the fonts
  // arrive), the chart is laid out and routed again, so no line stops short of its box.
  function sizesMoved() {
    if (!S || !S.chart || !S.res || !S.res.R) return false;
    var R = S.res.R;
    return Array.prototype.some.call(S.chart.querySelectorAll(":scope > [data-node]"), function (n) {
      var r = R[n.getAttribute("data-node")];
      return r && (Math.abs(n.offsetHeight - r.h) > 0.5 || Math.abs(n.offsetWidth - r.w) > 0.5);
    });
  }
  function relayout() {
    if (!sizesMoved()) return;
    S.res = layout(S.chart, S.team, layoutOpts(), S.nodeEls);          // 4b.2.1: the same rows
    markPaused(S.chart, S.team);
    wireFolds(S.chart);
    wireNodes(S.chart);
    if (S.keepZoom) S.keepZoom();
    placeBox();
  }
  function watchSizes() {
    var chart = S.chart;
    window.requestAnimationFrame(function () { if (S && S.chart === chart) relayout(); });
    if (document.fonts && document.fonts.status !== "loaded" && document.fonts.ready) {
      document.fonts.ready.then(function () { if (S && S.chart === chart) relayout(); });
    }
  }

  // A line in use moves while one of its ends is in view.
  function runLines() {
    if (!S || !S.chart) return;
    var chart = S.chart;
    // M7 Step 4b (section 14b): a glow runs only while one of its two boxes is in view.
    chart.querySelectorAll(".pulse, .pulse-halo, .bead").forEach(function (ln) {
      var a = chart.querySelector("[data-node=\"" + q(ln.getAttribute("data-a")) + "\"]");
      var b = chart.querySelector("[data-node=\"" + q(ln.getAttribute("data-b")) + "\"]");
      if ((a && a.hasAttribute("data-inview")) || (b && b.hasAttribute("data-inview"))) ln.setAttribute("data-run", "");
      else ln.removeAttribute("data-run");
    });
    // M7 Step 8 (glow A): a box's glow, ring and arrival flash run only while the box is in view
    chart.querySelectorAll(".gx[data-gx-box]").forEach(function (g) { runGlow(g, boxInView(chart, g.getAttribute("data-gx-box"))); });
  }
  function boxInView(chart, id) {
    var n = chart.querySelector("[data-node=\"" + q(id) + "\"]");
    return !!(n && n.hasAttribute("data-inview"));
  }
  function runGlow(g, on) {
    if (on) g.setAttribute("data-run", ""); else g.removeAttribute("data-run");
  }

  // M7 Step 8 (glow A, docs/M7-STEP8-DESIGN.md section 7): the glows of the lit map, plain divs in the chart
  // at each box's rectangle, under the lines; the amber ring sits above the box. A working box breathes a
  // blue halo; needs approval breathes a stronger amber halo and sends one ring a beat (the loudest thing
  // on the map); a box a moving light reaches flashes once a period. Finished, idle, not started, dropped,
  // your reply and the owner stay still. None in the strip's thumbnail. Reduced motion: the halos show at
  // rest, no ring and no flash (style.css; the flash is never made). The colours are the theme's tokens.
  // The arrival flash is a CSS animation (never a Web Animation: a running one is kept by the page's timeline
  // and, with it, a map that left the page; step4b1's map watcher caught it). Its keyframes depend on the
  // tree's period T (the flash takes 120 ms up and 520 ms down in every period), so one @keyframes rule per
  // period is added once to the page's own style sheet through the CSSOM (no inline style element, which
  // the page's CSP refuses). Returns the rule's name, or null when no sheet takes it.
  var LAND_RULES = {};
  function landRule(T) {
    var name = "gx-land-" + Math.round(T * 10);
    if (LAND_RULES[name]) return name;
    var sheet = null;
    for (var i = 0; i < document.styleSheets.length && !sheet; i++) {
      var sh = document.styleSheets[i];
      if (sh.href && /\/style\.css(\?|$)/.test(sh.href)) sheet = sh;
    }
    if (!sheet) return null;
    var up = (120 / (T * 1000) * 100).toFixed(3), down = (640 / (T * 1000) * 100).toFixed(3);
    try {
      sheet.insertRule("@keyframes " + name + " { 0% { opacity: 0; transform: scale(1); animation-timing-function: ease-out; } " +
                       up + "% { opacity: 1; transform: scale(1.02); animation-timing-function: ease-out; } " +
                       down + "% { opacity: 0; transform: scale(1.035); } 100% { opacity: 0; transform: scale(1); } }", sheet.cssRules.length);
    } catch (e) { return null; }
    LAND_RULES[name] = true;
    return name;
  }
  function glows(chart, svg, team, R) {
    chart.querySelectorAll(".gx").forEach(function (g) { g.remove(); });
    // none in the strip's thumbnail, and none on the phone's full map (phone frozen: today's light only)
    if (PLAIN || (S && S.phone && !chart.closest(".fm-embed"))) return;
    var still = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    function box(id, cls, pad) {
      var r = R[id];
      if (!r) return null;
      var d = el("div", { cls: "gx " + cls, "aria-hidden": "true", "data-gx-box": id });
      d.style.left = (r.l - pad) + "px"; d.style.top = (r.t - pad) + "px";
      d.style.width = (G.colW + 2 * pad) + "px"; d.style.height = (G.boxH + 2 * pad) + "px";
      chart.insertBefore(d, svg);
      // a box kept from the last layout keeps its data-inview, and no new in-view pass comes for it
      if (boxInView(chart, id)) d.setAttribute("data-run", "");
      return d;
    }
    team.agents.forEach(function (a) {
      if (!R[a.id]) return;                          // a folded member has no box of its own
      // 9c (C): an outside helper never glows while it works; round 5 (S2): needing the owner is never silent
      if (a.st === "work" && a.wait !== "own" && !a.helper) box(a.id, "work-halo", 0);
      if (a.st === "needs") { box(a.id, "needs-halo", 0); if (!still) box(a.id, "needs-ring", 3); }
    });
    if (still) return;
    (svg.__lands || []).forEach(function (ld) {
      var a = team.by[ld.b];
      if (!a || a.st === "needs") return;            // needs you never gets a blue light
      var name = landRule(ld.T);
      if (!name) return;
      var d = box(ld.b, "land", 0);
      if (!d) return;
      // the period's own keyframes, its period, and its place in the period (a negative delay, so every
      // light of a tree keeps one rhythm); style.css runs it only while the box is in view ([data-run])
      d.style.setProperty("--land", name);
      d.style.setProperty("--land-t", ld.T + "s");
      d.style.setProperty("--land-at", (((ld.at % ld.T) + ld.T) % ld.T - ld.T).toFixed(3) + "s");
    });
  }

  // Click, Enter or Space on a node. A node kept from the last layout is wired once. From the
  // keyboard (Enter, Space: no pointer, detail 0) focus moves into the box (N6).
  function wireNodes(chart) {
    chart.querySelectorAll("button.node:not(.fold)").forEach(function (n) {
      if (n.__wired) return;
      n.__wired = true;
      n.addEventListener("click", function (ev) {
        var id = n.getAttribute("data-node");
        if (S.sel === id) { closeBox(false); return; }
        select(id, "node");
        if (ev.detail === 0) {
          var c = S.root.querySelector("#fm-box .box-close");
          if (c) c.focus({ preventScroll: true });
        }
      });
    });
    if (S.io) chart.querySelectorAll(".node[data-node]").forEach(function (n) { if (!n.__seen) { n.__seen = true; S.io.observe(n); } });
    runLines();
  }

  function wireFolds(scope) {
    scope.querySelectorAll("[data-fold-box]").forEach(function (b) {
      if (b.__wired) return;
      b.__wired = true;
      b.addEventListener("click", function () { toggleSet(b.getAttribute("data-fold-box"), "chart"); });
    });
    scope.querySelectorAll("[data-fold-row]").forEach(function (b) {
      b.addEventListener("click", function () { toggleSet(b.getAttribute("data-fold-row"), "list"); });
    });
    scope.querySelectorAll("[data-fold]").forEach(function (b) {
      b.addEventListener("click", function () { toggleSet(b.getAttribute("data-fold"), "chart"); });
    });
  }

  function foldAllButton() {
    var setKeys = Object.keys(S.team.sets);
    if (!setKeys.length) return null;
    var allFolded = setKeys.every(function (k) { return S.folded[k]; });
    var b = el("button", { cls: "zbtn", type: "button", "data-fold-all": allFolded ? "unfold" : "fold" },
               [ic(allFolded ? "i-unfold" : "i-fold"), allFolded ? Words.t("fm.unfoldAll") : Words.t("fm.foldAll")]);
    wireFoldAll(b);
    b.__wired = true;
    return b;
  }

  function wireFoldAll(b) {
    b.addEventListener("click", function () {
      var setKeys = Object.keys(S.team.sets);
      var allFolded = setKeys.every(function (k) { return S.folded[k]; });
      S.folded = {};
      if (!allFolded) setKeys.forEach(function (k) { S.folded[k] = true; });
      S.hand = Object.assign({}, S.folded);       // Fold all and Unfold all are the person's own folds
      var sk = S.sel && setOfAgent(S.team, S.sel);
      if (sk && S.folded[sk]) S.sel = "";
      saveFolds();
      // M7 Step 4b.2.1 (section 4): every stack fixed as it now is, the rows searched again, then Fit
      render({ focus: "[data-fold-all]", arrange: allFolded ? "none" : "all" });
    });
  }

  function wireSide(side) {
    wireFolds(side);
    side.querySelectorAll(".item[data-item]").forEach(function (it) {
      it.addEventListener("click", function (e) {
        var id = it.getAttribute("data-item");
        var t = e && e.target && e.target.closest ? e.target : null;
        // M7 Step 8 round 2 (section 8.2): the "Earlier steps" fold inside the open row opens and closes on its own
        var sum = t && t.closest("[data-runs-fold-sum]");
        if (sum && it.contains(sum)) {
          var f = sum.closest("[data-runs-fold]"), on = f.getAttribute("data-open") !== "true";
          f.setAttribute("data-open", on ? "true" : "false");
          olderOpen["list:" + id] = on;
          return;
        }
        // round 2 (section 8.4, S4): on the desktop List, the selected row's head folds and opens it; it stays
        // selected (its box stays found on the chart); a click inside its long part never folds it
        if (!S.phone && S.view !== "list" && S.sel === id && it.hasAttribute("aria-expanded")) {
          var dl = it.querySelector("dl");
          if (t && dl && dl.contains(t) && it.getAttribute("aria-expanded") === "true") return;
          var open = it.getAttribute("aria-expanded") !== "true";
          S.rowFold[id] = !open;
          it.setAttribute("aria-expanded", open ? "true" : "false");
          takeFocus(it);
          return;
        }
        if (S.rowFold) delete S.rowFold[id];
        // 12f: the first Chart after the List is arranged then; the row's own stack is kept open (S.pin)
        if (S.view === "list") { S.sel = id; S.pv = "chart"; S.pin = !S.arr ? setOfAgent(S.team, id) || null : null; render({ centre: id, zoomAtLeast: 1, exactZoom: 1, focusNode: id }); return; }
        if (S.sel === id) { closeBox(false); return; }
        select(id, "list");
        var rr = S.res.R[id];
        if (rr && !inView(rr)) centreOn(id);
        placeBox();
      });
    });
  }

  // The list view on a phone has no chart; the folds still come from a layout, measured on a
  // hidden chart.
  function measure(team) {
    var tmp = el("div", { cls: "chart fm-measure" });
    S.root.appendChild(tmp);
    var res = layout(tmp, team, layoutOpts(), null);
    tmp.remove();
    return res;
  }

  // A live update (round 2, R5): the window keeps the person's place. The nodes whose content
  // did not change stay in the page (their motion carries on); open search results keep their
  // highlight; the box and the sheet are filled again in place (no slide-in) with their
  // scroll; the chart keeps its zoom, its place and a drag in progress; the list keeps its
  // scroll and its filter.
  function refresh() {
    var r = S.root, team = S.team, model = S.model;
    if (S.phone !== phoneWidth() || !r.querySelector(".fm-tools")) { render({ keepView: true }); return; }
    var act = document.activeElement, focusSel = keyOf(act);
    // round 4 (skeptic, round 3): a focused warning toggle's place among the toggles, for when its warning is gone
    var flagAt = act && act.classList && act.classList.contains("fm-flag-toggle") && r.contains(act)
      ? Array.prototype.indexOf.call(r.querySelectorAll(".fm-flag-toggle"), act) : -1;
    var title = r.querySelector("#fm-title");
    if (title) title.textContent = model.title || model.pid;
    var oldId = r.querySelector(".fm-idw"), freshId = idLine(model);
    if (oldId && freshId) oldId.replaceWith(freshId);
    else if (oldId) oldId.remove();
    else if (freshId && title) title.insertAdjacentElement("afterend", freshId);
    var sub = r.querySelector(".fm-sub");
    if (sub) sub.textContent = subLine(team);
    // 9c (E): the new round's head line comes, changes and goes with the live update
    var oldRound = r.querySelector(".fm-round"), freshRound = roundLine(model);
    if (oldRound && freshRound) oldRound.replaceWith(freshRound);
    else if (oldRound) oldRound.remove();
    else if (freshRound && sub) sub.insertAdjacentElement("afterend", freshRound);
    var counts = r.querySelector(".fm-head .counts");
    if (counts) counts.replaceWith(countsEl(team));
    var head = r.querySelector(".fm-head");
    if (head) { syncFlag(head, model.flag || null); syncAlerts(head, model.alerts || []); }
    var oldLegend = r.querySelector(".legend"), freshLegend = legend(team);
    // 4b.1 round 4 (item c): its words follow too (the tally item's words change with the tallies the
    // map shows, the number of items alone does not)
    if (oldLegend && (oldLegend.children.length !== freshLegend.children.length ||
                      oldLegend.textContent !== freshLegend.textContent)) oldLegend.replaceWith(freshLegend);
    // 9c (F): a team change on the drawn map is arranged again for this space (the person's own folds kept),
    // before the Fold all button is made from the folds
    var onMap = !!(S.chart && r.contains(S.chart) && S.pan && r.contains(S.pan));
    var changed = onMap && arrangeHow({}, S.phone) === "team";
    var was = changed ? placesOf(S.res) : null;
    if (changed) runArrange(team, S.pan.clientWidth, S.pan.clientHeight, "team", {});
    var bar = r.querySelector(".zoom-bar");
    if (bar) {
      var oldAll = bar.querySelector("[data-fold-all]"), nb = foldAllButton();
      if (oldAll && nb) {
        if (oldAll.getAttribute("data-fold-all") !== nb.getAttribute("data-fold-all")) oldAll.replaceWith(nb);
      } else if (oldAll) oldAll.remove();
      else if (nb) bar.appendChild(nb);
    }
    if (onMap) {
      // M7 Step 4b.2.1 (section 5): live state never moves a box (the same team gets the same places); 9c (F):
      // a team change was arranged above: the boxes glide to their new places, then Fit, and the note says so
      S.res = layout(S.chart, team, layoutOpts(), S.nodeEls);
      markPaused(S.chart, team);
      wireFolds(S.chart);
      wireNodes(S.chart);
      if (changed) {
        glide(S.chart, was, S.res.R);
        var note = r.querySelector("[data-arrange-note]");
        if (note) note.textContent = S.note || "";
        if (S.fitNow) S.fitNow();
      } else if (S.keepZoom) S.keepZoom();
    } else {
      S.res = measure(team);
    }
    var side = r.querySelector(".fm-side");
    if (side) {
      var top = side.scrollTop, ns = makeSide(team, S.res);
      wireSide(ns);
      side.replaceWith(ns);
      ns.scrollTop = top;
    }
    if (S.sel && !(team.by[S.sel] && (S.view === "list" || S.res.R[S.sel]))) closeBox(false);
    else if (S.sel) {
      markSel(S.sel);
      var box = r.querySelector(".box");
      if (box) {
        var keep = box.scrollTop, fresh = makeBox(team.by[S.sel], box.classList.contains("sheet"));
        box.replaceChildren.apply(box, Array.prototype.slice.call(fresh.childNodes));
        box.setAttribute("aria-label", fresh.getAttribute("aria-label"));
        if (box.classList.contains("sheet")) wireSheet(box);
        box.scrollTop = keep;
        placeBox();
      }
    }
    var results = r.querySelector("#fm-results"), inp = r.querySelector("#fm-q");
    if (results && inp) {
      var on = results.querySelector("[aria-selected=\"true\"]"), pickId = on ? on.getAttribute("data-pick") : null;
      showResults(inp.value);
      var opts = Array.prototype.slice.call(r.querySelectorAll("#fm-results [role=option]"));
      var hit = opts.filter(function (o) { return o.getAttribute("data-pick") === pickId; })[0];
      if (hit) {
        opts.forEach(function (o) { o.setAttribute("aria-selected", o === hit ? "true" : "false"); });
        inp.setAttribute("aria-activedescendant", hit.id);
      }
    }
    if (act && act !== document.body && !r.contains(act)) {
      // The focused item was drawn again: the same item, else the chart frame, never the page.
      // round 4 (skeptic, round 3): a warning toggle whose warning is gone gives focus to the toggle now in its place
      // (or the last one), else to the control after the warnings (the pressed Chart / List button, else the
      // search), never to Close (the next Enter would close the map)
      var flagNext = null;
      if (flagAt >= 0 && !(focusSel && r.querySelector(focusSel))) {
        var togs = r.querySelectorAll(".fm-flag-toggle");
        flagNext = togs[Math.min(flagAt, togs.length - 1)] || r.querySelector(".fm-tools [data-view][aria-pressed=\"true\"]") ||
                   r.querySelector("#fm-q");
      }
      var back = (focusSel && r.querySelector(focusSel)) || flagNext || r.querySelector(".pan") || r.querySelector(".fm-close");
      if (back) back.focus({ preventScroll: true });
    }
  }

  function restoreFocus(sel, opts, close) {
    var r = S.root;
    var target = null;
    if (opts.focusNode) target = r.querySelector("button.node[data-node=\"" + q(opts.focusNode) + "\"]") || r.querySelector(".item[data-item=\"" + q(opts.focusNode) + "\"]");
    if (!target && sel) target = r.querySelector(sel);
    if (!target && opts.first) target = close;
    if (target && target.focus) target.focus({ preventScroll: true });
  }

  function inView(rr) {
    var z = S.z || 1, pan = S.pan;
    var off = S.off || { x: 0, y: 0 };
    var x = rr.l * z + off.x - pan.scrollLeft, y = rr.t * z + off.y - pan.scrollTop;
    return x >= 0 && y >= 0 && x + rr.w * z <= pan.clientWidth && y + rr.h * z <= pan.clientHeight;
  }

  function centreOn(id) {
    var rr = S.res.R[id], pan = S.pan, z = S.z || 1;
    if (!rr || !pan) return;
    // round 3 (design 3.4): a fitting side centres it as far as the whole chart stays in the frame
    if (S.goTo) S.goTo(pan.clientWidth / 2 - rr.cx * z, pan.clientHeight / 2 - rr.cy * z, true);
    placeBox();
  }

  // The box floats over the chart frame: 12 px right of the node, else 12 px left, else against
  // the frame's right edge; its top level with the node, kept 8 px inside the frame.
  function placeBox() {
    if (!S || !S.wrap) return;
    var box = S.wrap.querySelector(".box");
    if (!box || !S.sel) return;
    var node = S.chart.querySelector("[data-node=\"" + q(S.sel) + "\"]");
    if (!node) return;
    var wr = S.wrap.getBoundingClientRect(), nr = node.getBoundingClientRect();
    var bw = Math.min(372, wr.width - 16), x = nr.right - wr.left + 12;
    if (x + bw > wr.width - 8) x = nr.left - wr.left - 12 - bw;
    if (x < 8) x = wr.width - bw - 8;
    box.style.maxHeight = Math.max(80, wr.height - 16) + "px";
    var y = Math.max(8, Math.min(nr.top - wr.top, wr.height - box.offsetHeight - 8));
    box.style.left = x + "px";
    box.style.top = y + "px";
  }

  // The ring on the node (aria-expanded, aria-controls the box: N6) and the mark on its row.
  function markSel(id) {
    var r = S.root;
    r.querySelectorAll("button.node[data-node]").forEach(function (n) {
      var on = n.getAttribute("data-node") === id;
      if (on) n.setAttribute("data-sel", ""); else n.removeAttribute("data-sel");
      if (!n.classList.contains("fold")) {
        n.setAttribute("aria-expanded", on ? "true" : "false");
        if (on) n.setAttribute("aria-controls", "fm-box"); else n.removeAttribute("aria-controls");
      }
    });
    r.querySelectorAll(".item[data-item]").forEach(function (it) {
      var on = it.getAttribute("data-item") === id;
      it.setAttribute("aria-current", on ? "true" : "false");
      // M7 Step 8: the List fold follows the selection (the compact rows have no fold); round 2 (8.4): a selected
      // row its head folded stays folded
      if (it.hasAttribute("aria-expanded")) it.setAttribute("aria-expanded", on && !(S.rowFold && S.rowFold[id]) ? "true" : "false");
    });
  }

  function select(id, from) {
    S.sel = id;
    var r = S.root;
    markSel(id);
    r.querySelectorAll(".box").forEach(function (b) { b.remove(); });
    var a = S.team.by[id];
    if (!a) return;
    var it = r.querySelector(".item[data-item=\"" + q(id) + "\"]"), pane = r.querySelector(".fm-side");
    if (it && pane && !S.phone && from !== "list") {
      var pr = pane.getBoundingClientRect(), ir = it.getBoundingClientRect();
      if (pane.scrollHeight > pane.clientHeight) pane.scrollTop += (ir.top - pr.top) - 140;
      else if (it.scrollIntoView && from === "pick") it.scrollIntoView({ block: "nearest" });
    }
    var box = makeBox(a, S.phone);
    if (S.phone) {
      r.appendChild(box);
      wireSheet(box);
      return;
    }
    S.wrap.appendChild(box);
    placeBox();
  }

  // The bottom sheet closes with its close button, Escape, or a swipe down on its top.
  function wireSheet(box) {
    var start = null;
    var grip = box.querySelector(".fm-grabber");
    [grip, box.querySelector(".box-head")].forEach(function (h) {
      if (!h) return;
      h.addEventListener("pointerdown", function (e) { start = { y: e.clientY, id: e.pointerId }; });
      h.addEventListener("pointermove", function (e) {
        if (!start) return;
        var dy = e.clientY - start.y;
        if (dy > 0 && box.scrollTop <= 0) box.style.transform = "translateY(" + dy + "px)";
      });
      function end(e) {
        if (!start) return;
        var dy = e.clientY - start.y;
        start = null;
        box.style.transform = "";
        if (dy > 60) closeBox(true);
      }
      h.addEventListener("pointerup", end);
      h.addEventListener("pointercancel", function () { start = null; box.style.transform = ""; });
    });
  }

  // ------------------------------------------------------------ public

  var inertKept = [];

  // model: {pid, title, agents, groups, live, loading}. opts: {opener, folded (set keys),
  // onFold(pid, keys), onClose(how)}.
  FM.open = function (model, opts) {
    opts = opts || {};
    if (S) FM.close("replace");
    var r = root();
    // 4b.2.1 12f: pv "list": a phone opens on the List every time (a Chart pick lasts until the window closes;
    // the desktop ignores pv)
    S = { model: model, pid: model.pid, team: derive(model), folded: {}, sel: "", f: "all", pv: "list", q: "", rowFold: {},
          z: null, root: r, opener: opts.opener || null, openerSel: opts.openerSel || null, onFold: opts.onFold, onClose: opts.onClose,
          // M7 Step 4b.2.1: the arrangement (k, N, fit, folds) of the open window, the space it was made for,
          // and the note's words
          arr: null, arrPhone: null, note: "",
          // round 3: the person's own folds (saved), apart from Arrange's (S.folded holds both)
          hand: {},
          // 4b.2.1 12e: the phone's opened warning rows ("code|main"), kept through live updates, emptied on close
          alertOpen: {} };
    (opts.folded || []).forEach(function (k) { if (S.team.sets[k]) { S.folded[k] = true; S.hand[k] = true; } });
    S.lastJson = JSON.stringify(model);
    // Everything behind the window is out of reach while it is open.
    inertKept = [];
    document.querySelectorAll("body > .paper, body > .drawer, body > .drawer-backdrop").forEach(function (n) {
      inertKept.push([n, n.hasAttribute("inert"), n.getAttribute("aria-hidden")]);
      n.setAttribute("inert", "");
      n.setAttribute("aria-hidden", "true");
    });
    document.documentElement.setAttribute("data-fullmap", "");
    r.hidden = false;
    render({ first: true });
  };

  // A new model for the open window (a live update): drawn again only when it changed; the
  // view, the folds, the filter and the open box stay.
  FM.update = function (model) {
    if (!S || model.pid !== S.pid) return;
    var j = JSON.stringify(model);
    if (j === S.lastJson) return;
    var wasLoading = S.model.loading;
    S.lastJson = j;
    S.model = model;
    S.team = derive(model);
    if (wasLoading) { render({ first: true }); return; }
    refresh();
  };

  FM.setFolded = function (keys) {
    if (!S) return;
    var want = {};
    (keys || []).forEach(function (k) { if (S.team.sets[k]) want[k] = true; });
    // round 3: the folds set here are the person's own (the saved ones), so they become S.hand too; the map
    // shows exactly these, as before
    S.hand = Object.assign({}, want);
    if (sameModel(Object.keys(want).sort(), Object.keys(S.folded).sort())) return;
    S.folded = want;
    render({ arrange: "set" });                 // 4b.2.1: the saved folds fixed, the rows searched again
  };

  FM.close = function (how) {
    if (!S) return;
    var s = S;
    if (s.io) s.io.disconnect();
    S = null;
    pressLive = false;
    s.root.classList.remove("fm-nosel");
    s.root.replaceChildren();
    s.root.hidden = true;
    inertKept.forEach(function (x) {
      if (!x[1]) x[0].removeAttribute("inert");
      if (x[2] === null) x[0].removeAttribute("aria-hidden"); else x[0].setAttribute("aria-hidden", x[2]);
    });
    inertKept = [];
    document.documentElement.removeAttribute("data-fullmap");
    var opener = s.opener;
    if (!opener || !document.body.contains(opener)) opener = s.openerSel ? document.querySelector(s.openerSel) : null;
    if (opener && opener.focus && how !== "replace") opener.focus();
    if (s.onClose) s.onClose(how);
  };

  // The page says whether the last fold save worked (R10).
  FM.foldSaved = function (pid, ok) {
    if (!S || S.pid !== pid || !!S.foldWarn === !ok) return;
    S.foldWarn = !ok;
    var titles = S.root.querySelector(".fm-titles"), w = foldWarnEl();
    if (titles && w.parentNode !== titles) titles.appendChild(w);
  };

  // M7 Step 4b, section 6: Who is awake opens the map with an agent selected: unfold its set,
  // zoom to at least 100%, centre it, open its box (the 3c search pick).
  FM.select = function (id) {
    if (!S || !S.team.by[id]) return false;
    pick(id);
    return true;
  };

  // ------------------------------------------------------------ M7 Step 4b.1 (item G): embedded maps

  // ------------------------------------------------------------ M7 Step 12: what it did, and its files by kind

  // docs/night/12-designer-r4.md ("Where what it did comes from"): the line is a fixed sentence filled from the
  // recorded facts, never a model's words. a.didRun (app.js mapModel): the role's newest run of the current
  // step, {status, verdict, must, round, done, total, edits}; a.didBefore: {step, n}, the last step it worked in
  // and its runs finished there, when it has no run in this step. A file's kind comes from its path, in this
  // order: Test (tests/ or test_), Image, Mockup (.html in docs/mockups), Plan (*PLAN*.md), Report (other
  // .md), Data (.json .yaml .csv in data/), Code (any other file).
  var KIND_ORDER = ["images", "mockups", "code", "tests", "data", "plans", "reports"];
  var KIND_N = { images: function (n) { return Words.tn("kind.images", n); }, mockups: function (n) { return Words.tn("kind.mockups", n); },
                 code: function (n) { return Words.tn("kind.code", n); }, tests: function (n) { return Words.tn("kind.tests", n); },
                 data: function (n) { return Words.tn("kind.data", n); }, plans: function (n) { return Words.tn("kind.plans", n); },
                 reports: function (n) { return Words.tn("kind.reports", n); } };
  var KIND_H = { images: Words.t("kindh.images"), mockups: Words.t("kindh.mockups"), code: Words.t("kindh.code"), tests: Words.t("kindh.tests"),
                 data: Words.t("kindh.data"), plans: Words.t("kindh.plans"), reports: Words.t("kindh.reports") };
  // the verbs, in the order the line says them (images and mockups are both "drew")
  var DID_VERBS = [["drew", ["images", "mockups"], function () { return Words.t("did.drew"); }],
                   ["code", ["code"], function () { return Words.t("did.code"); }],
                   ["tests", ["tests"], function () { return Words.t("did.tests"); }],
                   ["data", ["data"], function () { return Words.t("did.data"); }],
                   ["plans", ["plans"], function () { return Words.t("did.plan"); }],
                   ["reports", ["reports"], function () { return Words.t("did.report"); }]];
  function fileKind(path) {
    var f = String(path).replace(/\\/g, "/"), low = f.toLowerCase(), base = f.split("/").pop(), lowBase = base.toLowerCase();
    if (/(^|\/)tests?\//.test(low) || /^test_/.test(lowBase)) return "tests";
    if (/\.(png|jpe?g|svg|webp)$/.test(lowBase)) return "images";
    if (/\.html?$/.test(lowBase) && /(^|\/)docs\/mockups\//.test(low)) return "mockups";
    if (/\.md$/.test(lowBase)) return /PLAN/.test(base) ? "plans" : "reports";
    if (/\.(json|ya?ml|csv)$/.test(lowBase) && /(^|\/)data\//.test(low)) return "data";
    return "code";
  }
  // [{kind, files}], the biggest kind first; a tie keeps KIND_ORDER
  function fileKinds(files) {
    var by = {};
    (files || []).forEach(function (f) { var k = fileKind(f); (by[k] = by[k] || []).push(f); });
    return KIND_ORDER.filter(function (k) { return by[k]; }).map(function (k) { return { kind: k, files: by[k] }; })
      .sort(function (x, y) { return y.files.length - x.files.length || KIND_ORDER.indexOf(x.kind) - KIND_ORDER.indexOf(y.kind); });
  }
  function didLine(a) {
    var h = a.didRun;
    if (!h) return a.does || "";
    var r = typeof h.round === "number" ? h.round : null;
    if (h.status === "working") return h.total ? Words.t("did.working", { done: h.done || 0, total: h.total }) : Words.t("did.workingPlain");
    if (h.verdict === "pass") return Words.t("did.passed", { round: r || 1 });
    if (h.verdict === "sent_back") return h.must > 0 ? Words.tn("did.back", h.must, { round: r || 1 }) : Words.t("did.backPlain", { round: r || 1 });
    var have = {};
    fileKinds(h.edits).forEach(function (k) { have[k.kind] = true; });
    var parts = DID_VERBS.filter(function (v) { return v[1].some(function (k) { return have[k]; }); }).map(function (v) { return v[2](); });
    if (!parts.length) return h.status === "finished" ? Words.t("did.nothing") : "";
    var what = Words.list(parts);
    what = what.charAt(0).toUpperCase() + what.slice(1);
    return r ? Words.t("did.line", { what: what, round: r }) : Words.t("did.lineNoRound", { what: what });
  }
  // The row's second part (the List, the Team block's rows and the panel's chosen box draw it the same way): the
  // did line, the earlier step's line, and the files as "8 images · 1 mockup · 1 report" that unfolds to each
  // kind's short names (the full path on hover). where: "list" or "pick", so each place keeps its own fold open;
  // pid: the project, so an open fold stays with its own project's role, never the same role of another project.
  var filesOpen = {};
  function didPart(a, where, pid) {
    if (a.st === "unused") return null;
    var line = didLine(a);
    var before = !a.didRun && a.didBefore ? Words.tn("did.before", a.didBefore.n, { step: a.didBefore.step }) : "";
    var kinds = fileKinds(a.didRun ? a.didRun.edits : []);
    // M7 Step 12 part B (#13, #15): its live line, "waiting for: <command>" while it waits on a permission, else
    // "Working: phase 4 of 6 · 2 min ago" while it works (page/app.js pulseOf; its minutes said again by tickClock
    // from data-since). Round 8: a working row says it on ONE line: the work line takes the did line's place
    var p = a.pulse || null, pulse = p && window.COS && window.COS.pulseText ? window.COS.pulseText(p) : "";
    var oneLine = !!(pulse && !p.ask && a.didRun && a.didRun.status === "working");
    if (oneLine) line = "";
    if (!line && !pulse && !before && !kinds.length) return null;
    var key = (pid || "") + "|" + where + "|" + a.id, list = null, toggle = null;
    if (kinds.length) {
      list = el("div", { cls: "did-files", "data-did-files": "", hidden: !filesOpen[key] }, kinds.map(function (k) {
        return el("div", { cls: "did-kind", "data-kind": k.kind }, [el("span", { cls: "did-kh", text: KIND_H[k.kind] }),
          el("span", { cls: "did-names" }, k.files.map(function (f) {
            return el("span", { cls: "did-name", title: f, text: String(f).replace(/\\/g, "/").split("/").pop() }); }))]);
      }));
      toggle = el("button", { type: "button", cls: "did-toggle", "data-did-toggle": a.id, "aria-expanded": filesOpen[key] ? "true" : "false" },
                  [ic("i-chevron"), el("span", { text: kinds.map(function (k) { return KIND_N[k.kind](k.files.length); }).join(" · ") })]);
      toggle.addEventListener("click", function (ev) {
        ev.stopPropagation();
        filesOpen[key] = !filesOpen[key];
        toggle.setAttribute("aria-expanded", filesOpen[key] ? "true" : "false");
        list.hidden = !filesOpen[key];
      });
    }
    return el("div", { cls: "did", "data-did": a.id }, [
      line ? el("p", { cls: "did-line", "data-did-line": "", text: line }) : null,
      pulse ? el("p", { cls: oneLine ? "did-line" : "did-pulse", "data-did-line": oneLine ? "" : null,
                        "data-did-pulse": p.ask ? "ask" : "work", "data-since": p.ask ? null : p.since,
                        "data-done": p.ask ? null : String(p.done), "data-total": p.ask ? null : String(p.total), text: pulse }) : null,
      before ? el("p", { cls: "did-before", "data-did-before": "", text: before }) : null,
      toggle, list]);
  }
  FM.fileKinds = fileKinds;
  // M7 Step 12 part D: the List's step picker draws a picked step's rows with the same did line and files by kind
  FM.didPart = didPart;

  // The rows of the sidebar's Team block (section 6): one row per role, the full map's list row,
  // in the full map's list order; the open row adds what the box held. Grey roles are one line.
  // M7 Step 12: every row carries what it did (didPart) under it.
  // opts: {sel, onPick(id)}. Returns an <ol>.
  function rowMore(a) {
    var box = makeBox(a, false);
    var more = el("div", { cls: "row-more", "data-row-more": a.id });
    ["about", "links"].forEach(function (c) {
      var part = box.querySelector(":scope > ." + c);
      if (part) more.appendChild(part);
    });
    // section 6: "Reports to" after "Hands off to" (the box's boss chip, as a line here)
    var hands = more.querySelector(".links [data-line=hands]");
    var boss = line("reports", a.off ? Words.t("fm.launchedByColon") : Words.t("fm.reportsToColon"), a.off ? (a.by ? nameOf(a.by) : nameOf(a.up)) : nameOf(a.up));
    if (hands) hands.parentNode.insertBefore(boss, hands.nextSibling); else more.appendChild(boss);
    var m = modelOf(a);
    more.appendChild(line("model", a.ran ? Words.t("fm.modelColon") : Words.t("fm.plannedModelColon"), m.name));
    // The owner (2026-11-01): the Phase fact stays on the open row, as the box's chip says it (the
    // team file's phase for this role)
    if (a.phase) more.appendChild(line("phase", Words.t("fm.phaseColon"), a.phase));
    return more;
  }
  function takeFocus(n) {
    if (document.activeElement === n || !n.focus) return;
    try { n.focus({ preventScroll: true }); } catch (e) { n.focus(); }
  }
  FM.rows = function (model, opts) {
    opts = opts || {};
    var team = derive(model), prev = CTX;
    CTX = team;
    try {
      var ol = el("ol", { cls: "team-rows", "aria-label": Words.t("fm.everyRole") });
      var order = [];
      team.kids.owner.forEach(function (top) { order.push(top); descendants(team, top, order); });
      order.forEach(function (id) {
        var a = team.by[id];
        if (a.st === "unused") {
          ol.appendChild(el("li", { cls: "row-grey" }, [el("p", { cls: "grey-line", "data-item": id, text: Words.t("team.unusedLabel", { name: Words.role(a.name) }) })]));
          return;
        }
        var b = listItem(a, opts.sel || "", true);
        // M7 Step 8.2: in a replay the row of the moment's box is marked, as its box is on the map
        if (model.replay && model.replay.cur === id) b.setAttribute("data-replay-cur", model.replay.kind || "");
        // 4b.1 round 2 (item 6): the row takes the focus on a click, as the old small map's box did
        // (WebKit leaves a clicked button unfocused, on the page body)
        b.addEventListener("click", function () { takeFocus(b); if (opts.onPick) opts.onPick(id); });
        ol.appendChild(el("li", null, [b, didPart(a, "list", model.pid), opts.sel === id ? rowMore(a) : null]));
      });
      return ol;
    } finally {
      CTX = prev;
    }
  };
  // M7 Step 12 (look 6 picture 2b, "One agent, three places"): one role's row for the panel's chosen box, drawn by
  // the same listItem and didPart as the List, so the box, the panel and the List say the same. null when the
  // model has no such role, or it is grey in this step. The row is not a control here (nothing to open: the box is
  // already chosen), so it is drawn as a plain block with the List row's own parts and classes.
  FM.row = function (model, id) {
    var team = derive(model), prev = CTX;
    CTX = team;
    try {
      var a = team.by[id];
      if (!a || a.st === "unused") return null;
      var btn = listItem(a, "", true), b = el("div", null);
      Array.prototype.forEach.call(btn.attributes, function (at) {
        if (at.name !== "type" && at.name !== "aria-current" && at.name !== "aria-expanded") b.setAttribute(at.name, at.value);
      });
      while (btn.firstChild) b.appendChild(btn.firstChild);
      return el("div", { cls: "team-rows pick-row", "data-pick-row": id }, [b, didPart(a, "pick", model.pid)]);
    } finally {
      CTX = prev;
    }
  };

  // A still map fitted into host (the split view's chart, or the phone strip's thumbnail): the same
  // chart as the full map, scaled to fit width and height, never above 100%, centred across, top
  // aligned; no pan, zoom, legend, search or box panel. opts: {thumb, sel, onPick(id)}.
  // Returns {update(model), select(id), refit(), scale()}.
  FM.still = function (host, model, opts) {
    opts = opts || {};
    // M7 Step 4b.2.1 (section 5): arr, the arrangement for the host's space (made when the map first draws
    // in it and again when the space changes by SPACE_PX or more and settles for SPACE_MS); aw and ah, the
    // space it was made for. 9c (F): a team change arranges it again too (sig, the team it was made for)
    // and its boxes glide there; live state gives every box the same place again.
    var st = { model: model, cache: {}, sel: opts.sel || "", z: 1, arr: null, aw: 0, ah: 0, res: null, timer: null, sig: null };
    var zoomer = el("div", { cls: "zoomer still-zoomer" }), chart = el("div", { cls: "chart still-chart" });
    zoomer.appendChild(chart);
    host.replaceChildren(zoomer);
    function mark() {
      chart.querySelectorAll("button.node[data-node]").forEach(function (n) {
        if (n.getAttribute("data-node") === st.sel) n.setAttribute("data-sel", ""); else n.removeAttribute("data-sel");
      });
    }
    function fit() {
      if (!st.res) return;
      var aw = host.clientWidth, ah = host.clientHeight;
      var z = Math.min(1, aw > 0 ? aw / st.res.W : 1, ah > 0 ? ah / st.res.H : 1);
      if (!(z > 0)) z = 1;
      st.z = z;
      chart.style.transform = "scale(" + z + ")";
      zoomer.style.width = (st.res.W * z) + "px";
      zoomer.style.height = (st.res.H * z) + "px";
      host.setAttribute("data-scale", z.toFixed(3));
    }
    // A host with no size yet (the sidebar still closed, or its strip hidden) would measure every
    // box as 0 px tall: the drawing waits until the host has a size (the observer below).
    function shown() { return host.getClientRects().length > 0 && host.clientWidth > 0; }
    function draw(again) {
      if (!shown()) { st.pending = true; return; }
      st.pending = false;
      var team = derive(st.model), prev = CTX;
      CTX = team;
      PLAIN = !!opts.thumb;
      try {
        // 4b.2.1: the same Arrange as the full map, for this space (a host with no height yet fits by width)
        var aw = host.clientWidth, ah = host.clientHeight, sig = teamSig(team, st.model);
        var was = st.arr && !again && sig !== st.sig && !opts.thumb ? placesOf(st.res) : null;
        if (!st.arr || again || sig !== st.sig) {
          st.arr = arrange(team, aw, ah > 0 ? ah : 1e9, null);
          st.aw = aw; st.ah = ah; st.sig = sig;
        }
        st.res = layout(chart, team, { k: st.arr.k, N: st.arr.N, folded: st.arr.folded }, st.cache);
        markPaused(chart, team);
        glide(chart, was, st.res.R);
      } finally { CTX = prev; PLAIN = false; }
      chart.querySelectorAll(".node[data-node]").forEach(function (n) {
        if (!opts.thumb) n.setAttribute("data-inview", "");
        if (opts.thumb || n.__still || n.tagName !== "BUTTON" || n.classList.contains("fold")) return;
        n.__still = true;
        n.addEventListener("click", function () { takeFocus(n); if (opts.onPick) opts.onPick(n.getAttribute("data-node")); });
      });
      // every box is in view here, so a lit glow runs (none in the thumbnail, none under reduced motion
      // by the page's own rule)
      if (!opts.thumb) chart.querySelectorAll(".pulse, .pulse-halo, .bead").forEach(function (ln) { ln.setAttribute("data-run", ""); });
      // M7 Step 8 (glow A): the glows too
      if (!opts.thumb) chart.querySelectorAll(".gx").forEach(function (g) { runGlow(g, true); });
      mark();
      replayMarks();
      fit();
    }
    // M7 Step 8.2: a replay's moment (model.replay: {cur, kind, words}): the split map around the host says
    // it (the hatch, the calm boxes), the current box is ringed in its state colour, and its event tag sits
    // on its top edge (on the chart beside the box, which clips what overflows it). Cleared again when the
    // replay ends.
    function replayMarks() {
      var rp = opts.thumb ? null : st.model && st.model.replay;
      chart.querySelectorAll(":scope > .rp-tag").forEach(function (t) { t.remove(); });
      chart.querySelectorAll("[data-replay-cur]").forEach(function (n) { n.removeAttribute("data-replay-cur"); });
      if (!rp || !rp.cur) return;
      var n = chart.querySelector(".node[data-node=\"" + q(rp.cur) + "\"]");
      if (!n) return;
      n.setAttribute("data-replay-cur", rp.kind || "");
      if (!rp.words) return;
      var tag = el("span", { cls: "rp-tag", "data-kind": rp.kind || null, "data-tag-for": rp.cur, "aria-hidden": "true" },
                   [rpGlyph(rp.kind), rp.words]);
      tag.style.left = ((parseFloat(n.style.left) || n.offsetLeft) + n.offsetWidth / 2) + "px";
      tag.style.top = (parseFloat(n.style.top) || n.offsetTop) + "px";
      chart.appendChild(tag);
    }
    // Re-fitted when its space changes size; drawn then when it waited for a size. An observer whose
    // chart was replaced (a new still map in the same host) stops.
    var ro = window.ResizeObserver ? new window.ResizeObserver(function () {
      if (!zoomer.isConnected) { ro.disconnect(); if (st.timer) { window.clearTimeout(st.timer); st.timer = null; } return; }
      if (st.pending) { draw(); return; }
      // 4b.2.1 (section 5, rule 4): the regular map arranges itself again when its space changes by SPACE_PX
      // or more and has settled for SPACE_MS (it has no Arrange button); a smaller change only re-fits
      var aw = host.clientWidth, ah = host.clientHeight;
      if (Math.abs(aw - st.aw) >= SPACE_PX || Math.abs(ah - st.ah) >= SPACE_PX) {
        if (st.timer) window.clearTimeout(st.timer);
        st.timer = window.setTimeout(function () {
          st.timer = null;
          if (!zoomer.isConnected) return;
          var w2 = host.clientWidth, h2 = host.clientHeight;
          if (Math.abs(w2 - st.aw) >= SPACE_PX || Math.abs(h2 - st.ah) >= SPACE_PX) draw(true); else fit();
        }, SPACE_MS);
      }
      fit();
    }) : null;
    if (ro) ro.observe(host);
    draw();
    return {
      update: function (m) { st.model = m; draw(); },
      select: function (id) { st.sel = id || ""; mark(); },
      refit: fit,
      scale: function () { return st.z; },
      arranged: function () { return st.arr; }
    };
  };

  FM.isOpen = function () { return !!S; };
  FM.pid = function () { return S ? S.pid : null; };
  // M7 Step 4b.2.1, for the browser check: the open window's arrangement (k, N, fit, folded, nFolded, ms,
  // the frame it was made for) and the note's words.
  FM.arranged = function () { return S && S.arr ? { arr: S.arr, note: S.note || "" } : null; };
  FM.resize = function () {
    if (!S) return;
    if (S.phone !== phoneWidth()) render({ keepView: false });
    else {
      // round 3 (design 3.6): a new frame size keeps the zoom and the offset, held for the new size
      if (S.keepZoom && S.pan && S.root.contains(S.pan)) S.keepZoom();
      placeBox();
    }
  };

  // For the browser check (tests/e2e): where everything is, in chart px. M7 Step 4b.2.1: plus the line
  // check (lineCheck at the map's zoom), k and N. opts (the check only): timing: sizeOf and layout timed on
  // the open map's team (the budgets of section 8).
  FM.probe = function (opts) {
    if (!S || !S.res) return null;
    var R = S.res.R, out = { nodes: {}, segs: S.res.segs, folds: [], z: S.z, W: S.res.W, H: S.res.H, frames: S.res.frames,
                             k: S.res.k, N: S.res.N,
                             frameClash: S.res.gm && S.res.gm.frameClash ? S.res.gm.frameClash : [],
                             partShift: S.res.gm && S.res.gm.partShift ? S.res.gm.partShift : [] };
    Object.keys(R).forEach(function (id) { out.nodes[id] = { l: R[id].l, t: R[id].t, r: R[id].r, b: R[id].b, depth: R[id].depth || 0 }; });
    out.check = S.res.gm && S.res.rt ? lineCheck(S.res.gm, S.res.rt, S.z || 1) : null;
    if (opts && opts.timing) {
      var n1 = 20, n2 = 5, kk = opts.k || S.res.k, nn = opts.N || S.res.N, t0 = window.performance.now();
      for (var i = 0; i < n1; i++) sizeOf(S.team, { k: kk, N: nn, folded: S.folded });
      var t1 = window.performance.now(), tmp2 = el("div", { cls: "chart fm-measure" });
      S.root.appendChild(tmp2);
      var r3 = layout(tmp2, S.team, { k: kk, N: nn, folded: S.folded }, null), cache = {}, tc = window.performance.now();
      layout(tmp2, S.team, { k: kk, N: nn, folded: S.folded }, cache);
      var t1b = window.performance.now();
      for (var j = 0; j < n2; j++) r3 = layout(tmp2, S.team, { k: kk, N: nn, folded: S.folded }, cache);
      var t2 = window.performance.now();
      tmp2.remove();
      // layoutMs: boxes kept from the last layout (a live update); layoutFreshMs: every box made anew
      out.timing = { sizeOfMs: +((t1 - t0) / n1).toFixed(3), layoutMs: +((t2 - t1b) / n2).toFixed(1), layoutFreshMs: +(tc - t1).toFixed(1),
                     agents: S.team.agents.length, k: kk, N: nn, W: r3.W, H: r3.H, check: lineCheck(r3.gm, r3.rt, 1), route: r3.rt.stats || null };
    }
    if (S.chart) {
      S.chart.querySelectorAll(".set-fold").forEach(function (b) {
        var l = parseFloat(b.style.left), t = parseFloat(b.style.top);
        out.folds.push({ key: b.getAttribute("data-fold"), l: l, t: t, r: l + b.offsetWidth, b: t + b.offsetHeight });
      });
    }
    out.sets = Object.keys(S.team.sets);
    out.group = {};                               // agent id: the head of its group (R1 checks)
    S.team.kids.owner.forEach(function (top) {
      if (S.team.kids[top].length) descendants(S.team, top, []).forEach(function (id) { out.group[id] = top; });
    });
    out.folded = Object.keys(S.folded).filter(function (k) { return S.team.sets[k]; });
    out.sel = S.sel;
    // M7 Step 4b: every link the model lists, and where each end is drawn (its set when folded)
    out.links = [];
    S.team.agents.forEach(function (a) {
      a.hands.forEach(function (b) { out.links.push([a.id, b, "hand"]); });
      a.reviews.forEach(function (b) { out.links.push([a.id, b, "rev"]); });
    });
    out.rep = S.res.rep || {};
    return out;
  };

  // Round 2 (d), for the browser check: the line check on a regular map (the split view's chart or the
  // strip's thumbnail, by its selector or element), at the scale the map is shown at (the host's data-scale).
  FM.probeStill = function (sel) {
    var chart = typeof sel === "string" ? document.querySelector(sel) : sel;
    var res = chart && RES ? RES.get(chart) : null;
    if (!res) return null;
    var host = chart.parentElement ? chart.parentElement.parentElement : null;
    var z = host && host.getAttribute ? parseFloat(host.getAttribute("data-scale") || "1") : 1;
    if (!(z > 0)) z = 1;
    var out = { nodes: {}, segs: res.segs, W: res.W, H: res.H, z: z, frames: res.frames, k: res.k, N: res.N,
                check: res.gm && res.rt ? lineCheck(res.gm, res.rt, z) : null };
    Object.keys(res.R).forEach(function (id) { out.nodes[id] = { l: res.R[id].l, t: res.R[id].t, r: res.R[id].r, b: res.R[id].b, depth: res.R[id].depth || 0 }; });
    return out;
  };
})();
