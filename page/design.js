/* Crew Board: the design view, "the drafting table" (M7 Step 8.3, docs/M7-STEP8.3-DESIGN.md).

   A person draws the team before anything runs: boxes at the live map's own size (140 x 96) on
   dot-grid paper, a solid line for "hands work to", a dashed line with a check disc for "checks",
   amber gap marks with their sentence, Undo, and Save team, which writes the project's team file
   through the server (POST /api/design, checked there with the validator's rules). No bars, no
   state words, no glow: nothing here is live.

   app.js opens it from the split view's Chart / Design / List switch with window.CrewDesign.open.
   Push or poll: neither. This view asks the server for nothing while it is open; Save is one POST
   on a click, and the live map hears about the new team through the board's own server-sent
   events, as before. Desktop only (the phone is frozen): it opens only where the split view shows.
   The drawing of each project is kept while the page is open, so leaving Design loses nothing.

   Keep it on the map (2026-11-21): a role the drawing leaves out is never taken off in
   silence. The server answers Save with what happens to each ("ask": it stays on the map as past
   work, or it never ran and is archived, or an archived role comes back); the page shows that list and
   saves only on a yes. A box is "saved" when its name is in the drawing's base (the team as the server
   last gave it), never by a mark kept in the box, so Undo cannot unlock a saved name.

   The owner's decisions of 2026-11-21: who a box reports to is picked per box in the editor (a new box
   reports to the owner) and drawn as a dotted link over the boxes; "nobody checks it" marks every
   working box no box checks (never a checker, never the supervisor); a hint left with "Leave it" is
   set aside, counted on the chip in grey and saved with the team; a name is shown with a capital
   (display only: the stored name and every id stay as they are); the editor has Delete box. */
(function () {
  "use strict";
  var DZ = (window.CrewDesign = {});
  var NS = "http://www.w3.org/2000/svg";
  // The live map's box and the owner's slab (docs/mockups/BOX-SLOT-MAP.md), and the mockup's spacing:
  // 72 px between boxes, 52 px from the slab to the first box, a checker 204 px under the box it checks.
  var BW = 140, BH = 96, OW = 160, OH = 52, COL_GAP = 72, OWNER_GAP = 52, UNDER = 204, STACK = 120;
  var NAME_MIN = 2, NAME_MAX = 60, ROLE_MAX = 60, UNDO_MAX = 60, SAVED_HOLD_MS = 2000;
  // The box editor is docked at the right of the paper in view: its own 312 px, 20 px to the edge (clear
  // of a scroll bar) and 8 px of air. A gap hint's popover: 288 px wide, and 208 px of room for its height.
  var DOCK = 340, POP_W = 288, POP_H = 208;
  var drafts = {};                          // one drawing per project id
  var S = null;                             // the open view
  var seq = 0;

  // ---------------------------------------------------------------- small helpers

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
  function fill(node, kids) {
    kids.forEach(function (c) { if (c) node.appendChild(c); });
    return node;
  }
  function sv(tag, attrs, kids) {
    var n = document.createElementNS(NS, tag);
    Object.keys(attrs || {}).forEach(function (k) { n.setAttribute(k, attrs[k]); });
    (kids || []).forEach(function (c) { if (c) n.appendChild(c); });
    return n;
  }
  // The view's own glyphs, drawn here (24 x 24, stroked with the text colour).
  var ICONS = {
    eyeoff: [["path", { d: "M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z" }], ["circle", { cx: 12, cy: 12, r: 3 }], ["path", { d: "M3 3l18 18" }]],
    same: [["rect", { x: 9, y: 9, width: 11, height: 11, rx: 2 }], ["path", { d: "M15 9V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v7a2 2 0 0 0 2 2h3" }]],
    cut: [["path", { d: "M10 8H7a4 4 0 0 0 0 8h3" }], ["path", { d: "M14 8h3a4 4 0 0 1 0 8h-3" }], ["path", { d: "M12 4v3M12 17v3" }]],
    pencil: [["path", { d: "M4 20h4L19 9l-4-4L4 16v4z" }], ["path", { d: "M13.5 6.5l4 4" }]],
    list: [["path", { d: "M9 6h11M9 12h11M9 18h11" }], ["circle", { cx: 4.5, cy: 6, r: 1 }], ["circle", { cx: 4.5, cy: 12, r: 1 }], ["circle", { cx: 4.5, cy: 18, r: 1 }]],
    live: [["circle", { cx: 12, cy: 12, r: 3 }], ["path", { d: "M5.6 5.6a9 9 0 0 0 0 12.8M18.4 5.6a9 9 0 0 1 0 12.8" }]],
    plus: [["path", { d: "M12 5v14M5 12h14" }]],
    undo: [["path", { d: "M9 14L4 9l5-5" }], ["path", { d: "M4 9h10a6 6 0 0 1 0 12h-3" }]],
    save: [["path", { d: "M5 4h11l3 3v13H5z" }], ["path", { d: "M8 4v5h7V4M8 20v-6h8v6" }]],
    info: [["circle", { cx: 12, cy: 12, r: 9 }], ["path", { d: "M12 11v6" }], ["circle", { cx: 12, cy: 7.6, r: 0.6 }]],
    check: [["path", { d: "M5 12.5l4.5 4.5L19 7.5" }]]
  };
  function ico(name) {
    return sv("svg", { "class": "dz-ico", viewBox: "0 0 24 24", "aria-hidden": "true", focusable: "false" },
              ICONS[name].map(function (p) { return sv(p[0], p[1]); }));
  }
  // The small line samples of the rail, the key and the footer (the mockup's own drawings).
  function sample(kind, w, h) {
    var kids = kind === "hand" ? [sv("path", { "class": "dz-s-line", d: w === 22 ? "M1 6h14" : "M2 7h20" }),
                                  sv("path", { "class": "dz-s-fill", d: w === 22 ? "M14 2l7 4-7 4z" : "M21 2.5L28 7l-7 4.5z" })]
      : kind === "check" ? [sv("path", { "class": "dz-s-line dz-s-dash", d: w === 22 ? "M1 6h20" : "M2 7h26" })]
      : kind === "checkdisc" ? [sv("path", { "class": "dz-s-line dz-s-dash", d: "M2 7h26" }), sv("circle", { "class": "dz-s-fill", cx: 15, cy: 7, r: 6 }),
                                sv("path", { "class": "dz-s-tick", d: "M12 7.2l2.2 2.2L18.2 5" })]
      : kind === "gap" ? [sv("circle", { "class": "dz-s-gap", cx: 15, cy: 7, r: 6.5 })]
      : kind === "up" ? [sv("path", { "class": "dz-s-up", d: "M2 7h26" })]
      : [sv("rect", { "class": "dz-s-box", x: 5, y: 1, width: 12, height: 10, rx: 2.5 })];
    return sv("svg", { "class": "dz-sample", viewBox: "0 0 " + w + " " + h, width: w, height: h, "aria-hidden": "true", focusable: "false" }, kids);
  }
  // A name as it is shown: with a capital. Display only; the stored name is never changed by it. Step 13d: a name
  // that is exactly a role type word says the type in the page's language (Words.role, the map's rule too).
  function cap(name) { var s = Words.role(String(name || "")); return s.charAt(0).toUpperCase() + s.slice(1); }
  function oneLine(v) { return String(v || "").replace(/\s+/g, " ").trim(); }
  function reduced() { return !!(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches); }
  // Step 13d (skeptic r1 N6): the time of a save, "14:05", through the word engine
  function clock() { return Words.date(new Date(), "time"); }
  // The name a box gets on the board: the team file's slug (server/teams.py, NAME).
  function slugify(v) {
    var s = String(v || "");
    if (s.normalize) s = s.normalize("NFD").replace(/[\u0300-\u036f]/g, "");
    s = s.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "");
    if (s && !/^[a-z]/.test(s)) s = "agent-" + s;
    s = s.slice(0, NAME_MAX).replace(/-+$/, "");
    return s.length >= NAME_MIN ? s : "";
  }

  // ---------------------------------------------------------------- the drawing

  // The facts of one agent as the server compares them (server/design.py, facts).
  function baseOf(team) {
    return (team.agents || []).map(function (a) {
      return { name: a.name, model: a.model || null, why: a.why, up: a.reports_to,
               hands: (a.hands_off_to || []).slice(), checks: (a.reviews || []).slice() };
    });
  }
  // The boxes of a team, one per agent; ids: the id a box of that name already has in the drawing.
  // "first" is the model a new box started with (its template's or its fix's); a box holds no "saved"
  // mark, see isSaved.
  function boxesOf(team, top, ids) {
    function id(n) { return n === top ? top : (ids && ids[n]) || "s:" + n; }
    // M7 Step 9c round 5 (B1, S4): an outside helper's box is marked "helper": it is never a boss, a checker
    // or a hand-off, and gets no gap hint (its only line is the dotted line from its head).
    return (team.agents || []).map(function (a) {
      var b = { id: id(a.name), name: a.name, role: String(a.role || a.name), model: a.model || "", first: "",
                why: String(a.why || ""), up: id(a.reports_to),
                hands: (a.hands_off_to || []).map(id), checks: (a.reviews || []).map(id) };
      if (a.kind === "helper") b.helper = true;
      return b;
    });
  }
  // The hints left aside as the team file holds them ([{box: a name, kind}]) and as the drawing holds
  // them ({"kind:box id": true}).
  function hiddenOf(left, boxes) {
    var out = {};
    (left || []).forEach(function (x) {
      var b = boxes.filter(function (o) { return o.name === x.box; })[0];
      if (b) out[x.kind + ":" + b.id] = true;
    });
    return out;
  }
  function leftOf(d) {
    return Object.keys(d.hidden).map(function (k) {
      var i = k.indexOf(":"), b = boxOf(d, k.slice(i + 1));
      return b ? { box: b.name, kind: k.slice(0, i) } : null;
    }).filter(Boolean).sort(function (a, b) { return (a.box + " " + a.kind) < (b.box + " " + b.kind) ? -1 : 1; });
  }
  function leftKey(left) {
    return JSON.stringify((left || []).map(function (x) { return x.box + " " + x.kind; }).sort());
  }
  function fromTeam(team, top) {
    var boxes = boxesOf(team, top);
    return { base: baseOf(team), baseLeft: leftKey(team.set_aside), hidden: hiddenOf(team.set_aside, boxes), undo: [], dirty: false,
             stale: "", teamNow: null, leftNow: null, savedAt: "", savedMs: 0, boxes: boxes };
  }
  // The server's facts of a team ([{name, role, model, why, up, hands, checks}], its answer to a save)
  // in the shape the board gives a team.
  function teamOf(rows) {
    return { agents: rows.map(function (a) {
      var t = { name: a.name, role: a.role, model: a.model, why: a.why, reports_to: a.up, hands_off_to: a.hands, reviews: a.checks };
      if (a.kind === "helper") t.kind = "helper";
      return t;
    }) };
  }
  // A box is saved when its name is in the base: the team as the server last gave it. Nothing in the
  // box says so, so Undo (which brings old boxes back) can never unlock a saved name.
  function inBase(d, name) { return d.base.filter(function (a) { return a.name === name; })[0] || null; }
  function isSaved(d, b) { return !!inBase(d, b.name); }
  // The model a box started with: the saved one, else the one its template or its fix gave it.
  function startModel(d, b) { var a = inBase(d, b.name); return a ? a.model || "" : b.first || ""; }
  function boxOf(d, id) { return d.boxes.filter(function (b) { return b.id === id; })[0] || null; }
  function modelName(mid) {
    if (!mid) return "";
    var m = S.models.filter(function (x) { return x.id === mid; })[0];
    return m ? m.name : mid;
  }
  function modelLike(word) {
    var m = S.models.filter(function (x) { return x.name.toLowerCase().indexOf(word) === 0; })[0];
    return m ? m.id : "";
  }
  function freeName(d, want, but) {
    var taken = {};
    taken[S.top] = true;
    d.boxes.forEach(function (b) { if (b.id !== but) taken[b.name] = true; });
    if (!taken[want]) return want;
    for (var i = 2; i < 999; i++) {
      var tail = "-" + i, n = want.slice(0, NAME_MAX - tail.length) + tail;
      if (!taken[n]) return n;
    }
    return want;
  }
  // The box that runs the team for the owner (its chat): never marked "nobody checks it".
  function isSup(b) { return /^(overseer|supervisor)$/i.test(oneLine(b.role)) || b.name === "supervisor"; }
  // A box whose job is to check: it checks a box, or its name or role says so.
  function isChecker(b) { return b.checks.length > 0 || /critic|skeptic|check|review|audit/i.test(b.role + " " + b.name); }
  // The boxes under a box, at any depth (a box cannot report to one of them: that would be a circle).
  function underOf(d, id) {
    var out = {}, grew = true;
    while (grew) {
      grew = false;
      d.boxes.forEach(function (b) { if (!out[b.id] && (b.up === id || out[b.up])) { out[b.id] = true; grew = true; } });
    }
    return out;
  }
  // The drawing as the team file would hold it: the same facts, in the same order, as its base.
  function factsOf(d) {
    function nm(id) { var b = boxOf(d, id); return id === S.top ? S.top : b ? b.name : ""; }
    return d.boxes.map(function (b) {
      return { name: b.name, model: b.model || null, why: b.why, up: nm(b.up),
               hands: b.hands.map(nm).filter(Boolean), checks: b.checks.map(nm).filter(Boolean) };
    });
  }
  function snapshot(d) { return JSON.stringify({ boxes: d.boxes, hidden: d.hidden }); }
  function remember(d) {
    d.undo.push(snapshot(d));
    if (d.undo.length > UNDO_MAX) d.undo.shift();
  }
  // A drawing is a draft only while it differs from the saved team (Undo back to it is no draft).
  function touched(d) {
    d.dirty = JSON.stringify(factsOf(d)) !== JSON.stringify(d.base) || leftKey(leftOf(d)) !== d.baseLeft;
    S.err = "";
    S.ask = null;                           // a changed drawing is asked about again when it is saved
    if (S.save !== "saving") S.save = "idle";
  }
  function change(fn) {
    var d = S.draft;
    remember(d);
    fn(d);
    touched(d);
  }

  // ---------------------------------------------------------------- gap hints

  // One hint per box at most, in this order: nobody checks it (any working box no box checks; never a
  // box whose job is to check, never the supervisor), two boxes do the same job (the same role), a box
  // with no line. A hint the person left ("Leave it") is set aside: not shown, but counted on the chip
  // and saved with the team. Gaps never stop a save. aside: give the set-aside hints instead.
  function gapsOf(d, aside) {
    var by = {}, handIn = {}, handOut = {}, checkedBy = {}, jobs = {}, out = [], left = [];
    d.boxes.forEach(function (b) { by[b.id] = b; handIn[b.id] = []; handOut[b.id] = []; checkedBy[b.id] = []; });
    d.boxes.forEach(function (b) {
      b.hands.forEach(function (t) { if (by[t]) { handOut[b.id].push(t); handIn[t].push(b.id); } });
      b.checks.forEach(function (t) { if (by[t]) checkedBy[t].push(b.id); });
    });
    d.boxes.forEach(function (b) {
      var found = [], job = oneLine(b.role).toLowerCase(), checks = b.checks.filter(function (t) { return by[t]; });
      if (!checkedBy[b.id].length && !isChecker(b) && !isSup(b) && !b.helper) {
        found.push({ kind: "nocheck", glyph: "eyeoff", title: Words.t("dz.noCheckTitle", { name: cap(b.name) }),
                     words: handOut[b.id].length ? Words.t("dz.noCheckTo", { name: cap(b.name), to: cap(by[handOut[b.id][0]].name) })
                                                 : Words.t("dz.noCheckOut", { name: cap(b.name) }),
                     fix: Words.t("dz.addChecker") });
      }
      if (job && jobs[job]) {
        found.push({ kind: "same", glyph: "same", title: Words.t("dz.sameTitle", { a: cap(jobs[job].name), b: cap(b.name) }),
                     words: Words.t("dz.sameWords", { role: Words.roleOf(oneLine(b.role)) }),
                     fix: isSaved(d, b) ? "" : Words.t("dz.rename"), other: jobs[job].id });
      } else if (job) {
        jobs[job] = b;
      }
      if (!handIn[b.id].length && !handOut[b.id].length && !checkedBy[b.id].length && !checks.length && b.up !== S.top && !b.helper) {
        found.push({ kind: "noline", glyph: "cut", title: Words.t("dz.noLineTitle", { name: cap(b.name) }),
                     words: Words.t("dz.noLineWords", { name: cap(b.name) }),
                     fix: Words.t("dz.addLine") });
      }
      found.forEach(function (g) { g.box = b.id; g.key = g.kind + ":" + b.id; });
      left = left.concat(found.filter(function (g) { return d.hidden[g.key]; }));
      found = found.filter(function (g) { return !d.hidden[g.key]; });
      if (found.length) out.push(found[0]);
    });
    return aside ? left : out;
  }
  // The owner's own arrow: to a box under the owner that starts the work (no box hands it work, and it
  // is not a box that only checks). Every other box's boss is drawn as a dotted reports-to link.
  function ownerStarts(d, b) {
    if (b.up !== S.top) return false;
    var fed = d.boxes.some(function (o) { return o.hands.indexOf(b.id) >= 0; });
    return !fed && !(b.checks.length && !b.hands.length);
  }
  function counts(d) {
    var by = {}, hands = 0, checks = 0;
    d.boxes.forEach(function (b) { by[b.id] = true; });
    d.boxes.forEach(function (b) {
      if (ownerStarts(d, b)) hands++;                    // the owner's own arrow to a box that starts the work
      hands += b.hands.filter(function (t) { return by[t]; }).length;
      checks += b.checks.filter(function (t) { return by[t]; }).length;
    });
    return { boxes: d.boxes.length, hands: hands, checks: checks };
  }

  // ---------------------------------------------------------------- layout

  // Left to right: a box sits one column right of the box that hands it work. A box that only checks
  // sits under the box it checks when that box is in a chain (the line runs straight up), else beside
  // it in the row (the line curves under the row). Each column is a stack from the top.
  function layout(d, W, H) {
    var by = {}, inChain = {}, flow = {}, under = {}, ids = d.boxes.map(function (b) { return b.id; });
    d.boxes.forEach(function (b) { by[b.id] = b; flow[b.id] = []; });
    d.boxes.forEach(function (b) {
      b.hands.forEach(function (t) { if (by[t] && t !== b.id) { inChain[b.id] = inChain[t] = true; flow[b.id].push(t); } });
    });
    d.boxes.forEach(function (b) {
      if (inChain[b.id]) return;
      var t = b.checks.filter(function (x) { return by[x] && x !== b.id; })[0];
      if (!t) return;
      if (inChain[t]) under[b.id] = t; else flow[t].push(b.id);
    });
    // columns: the longest way there, a line that runs back (a loop) left out
    var mark = {}, dag = {}, col = {};
    function visit(a) {
      mark[a] = 1;
      dag[a] = [];
      flow[a].forEach(function (b) {
        if (mark[b] === 1) return;
        dag[a].push(b);
        if (!mark[b]) visit(b);
      });
      mark[a] = 2;
    }
    ids.forEach(function (a) { if (!mark[a]) visit(a); });
    ids.forEach(function (a) { col[a] = 0; });
    for (var round = 0, moved = true; moved && round <= ids.length; round++) {
      moved = false;
      ids.forEach(function (a) {
        dag[a].forEach(function (b) { if (col[b] < col[a] + 1) { col[b] = col[a] + 1; moved = true; } });
      });
    }
    ids.forEach(function (a) { if (under[a]) col[a] = col[under[a]]; });
    var maxCol = -1, stacks = {};
    ids.forEach(function (a) {
      if (col[a] > maxCol) maxCol = col[a];
      (stacks[col[a]] = stacks[col[a]] || []).push(a);
    });
    var contentW = OW + OWNER_GAP + (maxCol + 1) * BW + Math.max(0, maxCol) * COL_GAP;
    var pos = {}, contentH = 0, c;
    for (c = 0; c <= maxCol; c++) {
      var list = stacks[c] || [], order = [], seen = {};
      var place = function (a) {
        if (seen[a]) return;
        seen[a] = true;
        order.push(a);
        list.forEach(function (x) { if (under[x] === a) place(x); });
        list.forEach(function (x) { if (!under[x] && !seen[x] && by[x].checks.indexOf(a) >= 0) place(x); });
      };
      list.forEach(function (a) {
        var follows = under[a] || by[a].checks.filter(function (t) { return t !== a && col[t] === c && by[t]; })[0];
        if (!follows) place(a);
      });
      list.forEach(place);
      var y = 0;
      order.forEach(function (a, i) {
        if (i) y += (by[a].checks.indexOf(order[i - 1]) >= 0 ? UNDER : STACK);
        pos[a] = { col: c, y: y };
      });
      if (order.length && y + BH > contentH) contentH = y + BH;
    }
    var x0 = Math.max(24, Math.round((W - contentW) / 2) - 10);
    var y0 = Math.max(56, Math.min(Math.round(H * 0.392 / 8) * 8, H - contentH - 24));
    ids.forEach(function (a) {
      pos[a] = { x: x0 + OW + OWNER_GAP + pos[a].col * (BW + COL_GAP), y: y0 + pos[a].y, w: BW, h: BH, col: pos[a].col };
    });
    return { pos: pos, owner: { x: x0, y: y0 + (BH - OH) / 2, w: OW, h: OH, col: -1 }, right: x0 + contentW,
             W: Math.max(W, x0 + contentW + 24), H: Math.max(H, y0 + contentH + 24) };
  }

  // A hand-off: out of the right side, into the left side; straight in a row, an elbow with 16 px
  // bends between rows, an arc over the row when it skips a column or runs back.
  function handPath(a, b) {
    var ay = a.y + a.h / 2, by = b.y + b.h / 2, ax = a.x + a.w, bx = b.x - 4;
    if (b.col === a.col + 1 || (a.col < 0 && b.col === 0)) {
      if (Math.abs(ay - by) < 1) return "M" + ax + " " + ay + " H " + bx;
      var mx = ax + Math.round((b.x - ax) / 2), r = Math.min(16, Math.abs(by - ay) / 2), s = by > ay ? 1 : -1;
      return "M" + ax + " " + ay + " H " + (mx - r) + " Q " + mx + " " + ay + " " + mx + " " + (ay + s * r) +
             " V " + (by - s * r) + " Q " + mx + " " + by + " " + (mx + r) + " " + by + " H " + bx;
    }
    if (b.col === a.col) {
      return "M" + a.x + " " + ay + " C " + (a.x - 40) + " " + ay + ", " + (b.x - 44) + " " + by + ", " + bx + " " + by;
    }
    var acx = a.x + a.w / 2, bcx = b.x + b.w / 2, top = Math.min(a.y, b.y) - 44;
    return "M" + acx + " " + a.y + " C " + acx + " " + top + ", " + bcx + " " + top + ", " + bcx + " " + (b.y - 4);
  }
  // A check, from the checker to the box it checks: straight when the checker sits right under it,
  // curved under the row when beside it. Gives the path and the middle, where the check disc sits.
  function checkPath(c, t) {
    var cx = c.x + c.w / 2, tx = t.x + t.w / 2, p;
    if (c.col === t.col && c.y - t.y === UNDER) {
      return { d: "M" + cx + " " + (c.y - 2) + " V " + (t.y + t.h + 4), mx: cx, my: (c.y - 2 + t.y + t.h + 4) / 2 };
    }
    if (Math.abs(c.y - t.y) < 1) {
      var y = c.y + c.h, dip = y + 46;
      p = [[cx, y + 2], [cx, dip], [tx, dip], [tx, y + 4]];
    } else if (c.col === t.col) {
      var rx = c.x + c.w, cy = c.y + c.h / 2, ty = t.y + t.h / 2 + 16;
      p = [[rx, cy], [rx + 44, cy], [rx + 44, ty], [rx + 4, ty]];
    } else if (c.y > t.y) {
      var m1 = (c.y + t.y + t.h) / 2;
      p = [[cx, c.y - 2], [cx, m1], [tx, m1], [tx, t.y + t.h + 4]];
    } else {
      var m2 = (c.y + c.h + t.y) / 2;
      p = [[cx, c.y + c.h + 2], [cx, m2], [tx, m2], [tx, t.y - 4]];
    }
    return { d: "M" + p[0][0] + " " + p[0][1] + " C " + p[1][0] + " " + p[1][1] + ", " + p[2][0] + " " + p[2][1] + ", " + p[3][0] + " " + p[3][1],
             mx: (p[0][0] + 3 * p[1][0] + 3 * p[2][0] + p[3][0]) / 8, my: (p[0][1] + 3 * p[1][1] + 3 * p[2][1] + p[3][1]) / 8 };
  }
  function checkMarks(cp, extra) {
    return [sv("path", { "class": "dz-ln dz-check" + (extra || ""), d: cp.d, "marker-end": "url(#dz-arr)" }),
            sv("circle", { "class": "dz-disc", cx: cp.mx, cy: cp.my, r: 10 }),
            sv("path", { "class": "dz-disc-tick", d: "M" + (cp.mx - 4.5) + " " + (cp.my + 0.4) + "l3 3L" + (cp.mx + 5) + " " + (cp.my - 3) })];
  }

  // ---------------------------------------------------------------- templates

  // Each box says who it reports to ("owner", or the number of another box of the template). Step 13d: the words
  // come from the list; a name that is a role type word (builder, critic, skeptic, planner) stays that word, which
  // every view says in the page's language (Words.role); the other names are the language's own.
  // Round 4b (B1): a role the server reads (builder, critic, skeptic, planner) is stored as the English type word,
  // in every language, exactly as English saved it before ("Builder"); only the screen says it in the page's
  // language (Words.roleOf). The server reads that word to match a run to its box.
  function typeRole(w) { return w.charAt(0).toUpperCase() + w.slice(1); }
  var TEMPLATES = [
    { name: Words.t("dz.tpl1Name"), sub: Words.t("dz.tpl1Sub"),
      why: Words.t("dz.tpl1Why"),
      boxes: [{ up: "owner", name: Words.t("dz.researcherName"), role: Words.t("dz.researcher"), model: "sonnet", why: Words.t("dz.researcherWhy"), hands: [1] },
              { up: "owner", name: Words.t("dz.writerName"), role: Words.t("dz.writer"), model: "opus", why: Words.t("dz.writerWhy") },
              { up: "owner", name: Words.t("dz.checkerName"), role: Words.t("dz.checker"), model: "sonnet", why: Words.t("dz.checkerWhy"), checks: [1] }],
      art: [["rect", 2, 6], ["rect", 29, 6], ["rect", 29, 32], ["hand", "M20 12h7"], ["check", "M38 32v-12"]] },
    { name: Words.t("dz.tpl2Name"), sub: Words.t("dz.tpl2Sub"),
      why: Words.t("dz.tpl2Why"),
      boxes: [{ up: "owner", name: "builder", role: typeRole("builder"), model: "opus", why: Words.t("dz.builderWhy") },
              { up: "owner", name: "critic", role: typeRole("critic"), model: "opus", why: Words.t("dz.criticWhy"), checks: [0] },
              { up: "owner", name: "skeptic", role: typeRole("skeptic"), model: "opus", why: Words.t("dz.skepticWhy"), checks: [1] }],
      art: [["rect", 2, 6], ["rect", 29, 6], ["rect", 56, 6], ["check", "M20 12h9M47 12h9"]] },
    { name: Words.t("dz.tpl3Name"), sub: Words.t("dz.tpl3Sub"),
      why: Words.t("dz.tpl3Why"),
      boxes: [{ up: "owner", name: "planner", role: typeRole("planner"), model: "haiku", why: Words.t("dz.plannerWhy"), hands: [1] },
              { up: "owner", name: Words.t("dz.doerName"), role: Words.t("dz.doer"), model: "opus", why: Words.t("dz.doerWhy") },
              { up: "owner", name: Words.t("dz.watcherName"), role: Words.t("dz.watcher"), model: "haiku", why: Words.t("dz.watcherWhy"), checks: [1] }],
      art: [["rect", 2, 6], ["rect", 29, 6], ["rect", 29, 32], ["hand", "M20 12h7"], ["check", "M38 32v-12"],
            ["loop", "M62 16a7 7 0 1 1 -2 -5"], ["loop", "M61 6.5v5h-5"]] }
  ];
  function templateArt(t) {
    return sv("svg", { "class": "dz-tpl-art", viewBox: "0 0 76 48", width: 76, height: 48, "aria-hidden": "true", focusable: "false" },
              t.art.map(function (a) {
                return a[0] === "rect" ? sv("rect", { "class": "dz-s-box", x: a[1], y: a[2], width: 18, height: 12, rx: 3 })
                  : sv("path", { "class": a[0] === "check" ? "dz-s-thin dz-s-dash3" : "dz-s-thin", d: a[1] });
              }));
  }
  function useTemplate(t) {
    change(function (d) {
      var ids = t.boxes.map(function () { return "n:" + (++seq); });
      d.boxes = t.boxes.map(function (b, i) {
        var mid = modelLike(b.model);
        return { id: ids[i], name: b.name, role: b.role, model: mid, first: mid, why: b.why,
                 up: b.up === "owner" ? S.top : ids[b.up], hands: (b.hands || []).map(function (j) { return ids[j]; }),
                 checks: (b.checks || []).map(function (j) { return ids[j]; }) };
      });
      d.hidden = {};
    });
    closeFloats();
    S.sel = null;
    render();
  }

  // ---------------------------------------------------------------- actions

  function addBox() {
    toDrawing();
    var id = "n:" + (++seq);
    change(function (d) {
      d.boxes.push({ id: id, name: freeName(d, Words.t("dz.newBoxName"), id), role: Words.t("dz.newBox"), model: "", first: "", why: "",
                     up: S.top, hands: [], checks: [] });
    });
    closeFloats();
    S.sel = id;
    S.fresh = { key: id, until: Date.now() + 250 };
    render();
    openEditor(id, true);
  }
  function addLine(from, to, kind) {
    var d = S.draft, a = boxOf(d, from), b = boxOf(d, to);
    if (!a || !b || from === to || a.helper || b.helper) return false;     // 9c round 5 (S4): never a helper
    var list = kind === "checks" ? a.checks : a.hands;
    if (list.indexOf(to) >= 0) return false;
    change(function () { list.push(to); });
    S.fresh = { key: kind + ":" + from + ":" + to, until: Date.now() + 250 };
    return true;
  }
  function addChecker(target) {
    var id = "n:" + (++seq);
    change(function (d) {
      var t = boxOf(d, target), mid = modelLike("sonnet");
      d.boxes.push({ id: id, name: freeName(d, Words.t("dz.checkerName"), id), role: Words.t("dz.checker"), model: mid, first: mid,
                     why: Words.t("dz.checksWork", { name: cap(t.name) }), up: S.top, hands: [], checks: [target] });
    });
    S.fresh = { key: id, until: Date.now() + 250 };
    S.sel = id;
  }
  // Delete box: the box leaves the drawing with its lines; a box that reported to it reports to its
  // boss. Undo brings it back. A saved box is not gone by this: Save names what happens to it first (it
  // stays on the map when it has run, else it is archived).
  function removeBox(id) {
    change(function (d) {
      var gone = boxOf(d, id);
      d.boxes = d.boxes.filter(function (o) { return o.id !== id; });
      d.boxes.forEach(function (o) {
        if (o.up === id) o.up = gone.up;
        o.hands = o.hands.filter(function (x) { return x !== id; });
        o.checks = o.checks.filter(function (x) { return x !== id; });
      });
    });
    closeFloats();
    S.sel = null;
    render();
    focusKey("undo");
  }
  // What was just made comes in with its short motion; a later drawing of the canvas shows it still.
  function isFresh(key) { return !!S.fresh && S.fresh.key === key && Date.now() < S.fresh.until; }
  function undo() {
    var d = S.draft;
    if (!d.undo.length) return;
    var was = JSON.parse(d.undo.pop());
    d.boxes = was.boxes;
    d.hidden = was.hidden;
    touched(d);
    closeFloats();
    if (S.sel && !boxOf(d, S.sel)) S.sel = null;
    render();
    focusKey("undo");
  }
  function setTool(kind) {
    toDrawing();
    S.tool = S.tool === kind ? null : kind;
    S.from = null;
    renderRail();
    renderCanvas();
  }

  // Save team: one POST. The server checks the drawing with the validator's rules and writes the
  // team file; the answer's words go on the alarm row when it says no. When a role leaves the drawing
  // (or an archived one comes back) the server first answers what happens to each ("ask") and writes
  // nothing: the page shows that list, and the yes sends the drawing again with the same list
  // ("agreed"). When somebody else changed the team the answer says "stale" and gives the team as it
  // is now: the alarm row then has one way on, reload.
  function payload(d) {
    d.boxes.forEach(function (b) { b.why = oneLine(b.why); });
    return factsOf(d).map(function (f, i) {
      f.role = oneLine(d.boxes[i].role).slice(0, ROLE_MAX);
      f.model = f.model || "";
      return f;
    });
  }
  // The team as the server saved it is the drawing now: the base of the next save, and a box for every
  // role on the map (a role that left the drawing but stays on the map is drawn again).
  function synced(d, rows, top, left) {
    var ids = {}, team = teamOf(rows);
    d.boxes.forEach(function (b) { ids[b.name] = b.id; });
    d.base = baseOf(team);
    d.boxes = boxesOf(team, top, ids);
    d.baseLeft = leftKey(left);
    d.hidden = hiddenOf(left, d.boxes);
    d.dirty = false;
  }
  function save(agreed) {
    var d = S.draft, view = S;
    if (view.save === "saving" || d.stale || (!d.dirty && !view.err)) return;
    toDrawing();
    var boxes = payload(d);
    view.save = "saving";
    view.err = "";
    closeFloats();
    renderBar();
    renderCanvas();
    function show(key) {
      if (S !== view) return;
      renderBar();
      renderFoot();
      renderCanvas();
      if (key) focusKey(key);
    }
    function failed(words) {
      view.save = "idle";
      view.err = words || Words.t("dz.noAnswer");
      show("retry");
    }
    view.post("/api/design", { project: view.pid, boxes: boxes, base: d.base, left: leftOf(d), agreed: agreed || null }).then(function (r) {
      var a = r.d || {};
      if (!a.ok && a.ask && a.ask.length) {
        // nothing was written yet: the roles that leave the drawing or come back, and what happens to each
        view.save = "idle";
        view.ask = a.ask;
        return show("ask-no");
      }
      if (!a.ok && a.stale) {
        // somebody else changed the team: this drawing is out of date until the team is loaded again
        view.save = "idle";
        d.stale = String(Words.said(a, Words.t("dz.staleTeam")));
        d.teamNow = a.team || null;
        d.leftNow = a.left || [];
        return show("reload");
      }
      if (!r.ok || !a.ok) {
        var all = a.errors || [], more = all.length > 1 ? Words.tn("dz.andMore", all.length - 1) : "";
        return failed(Words.said(a, "") + more);
      }
      synced(d, a.team, view.top, a.left);
      d.savedAt = clock();
      d.savedMs = Date.now();
      view.save = "saved";
      show();
      clearTimeout(view.savedT);
      view.savedT = setTimeout(function () {
        if (view.save === "saved") { view.save = "idle"; if (S === view) renderBar(); }
      }, SAVED_HOLD_MS);
    }, function () { failed(""); });
  }
  // The way on from "the team changed": the drawing starts again from the team as it is now (the
  // server sent it with its refusal). The person's own boxes are not lost: they are one Undo away.
  function reload() {
    var d = S.draft;
    if (!d.teamNow) {
      d.stale = Words.t("dz.cannotLoad");
      renderBar();
      focusKey("reload");
      return;
    }
    var team = teamOf(d.teamNow);
    remember(d);
    d.base = baseOf(team);
    d.boxes = boxesOf(team, S.top);
    d.baseLeft = leftKey(d.leftNow);
    d.hidden = hiddenOf(d.leftNow, d.boxes);
    d.stale = "";
    d.teamNow = null;
    closeFloats();
    S.sel = null;
    touched(d);
    render();
    focusKey("undo");
  }

  // ---------------------------------------------------------------- the floating parts

  function closeFloats() {
    if (!S) return;
    S.pop = null;
    S.popHover = false;
    S.menu = null;
    S.confirm = null;
    S.ask = null;
    S.aside = false;
    showGhost(null);
    if (S.editor) { S.float.replaceChildren(); S.editor = null; S.edSnap = false; }
  }
  function focusKey(key) {
    if (!S) return;
    var n = S.root.querySelector("[data-dz-key=\"" + key + "\"]");
    if (n && n.focus) n.focus();
  }
  function place(node, x, y) { node.style.left = Math.round(x) + "px"; node.style.top = Math.round(y) + "px"; }

  // The fix's preview: a dashed ghost box 204 px under the box, the word "Preview", and its check line.
  function showGhost(target) {
    if (!S) return;
    if ((S.ghost || null) === (target || null)) return;
    S.ghost = target || null;
    S.ghostLayer.replaceChildren();
    S.ghostLines.replaceChildren();
    var p = target && S.lay.pos[target];
    if (!p) return;
    var g = { x: p.x, y: p.y + UNDER, w: BW, h: BH, col: p.col };
    var node = el("div", { cls: "dz-ghost", "aria-hidden": "true" }, [
      el("span", { cls: "dz-b-name", text: cap(freeName(S.draft, Words.t("dz.checkerName"), "")) }),
      el("span", { cls: "dz-b-word" }, [el("span", { cls: "w" }), el("span", { cls: "m", text: modelName(modelLike("sonnet")) })]),
      el("span", { cls: "dz-pv", text: Words.t("dz.preview") })]);
    place(node, g.x, g.y);
    S.ghostLayer.appendChild(node);
    checkMarks(checkPath(g, p), " dz-ghost-line").forEach(function (n) { S.ghostLines.appendChild(n); });
  }

  function openPop(key, pinned) {
    clearTimeout(S.popT);
    if (S.pop && S.pop.key === key) { if (pinned) S.pop.pinned = true; return; }
    S.menu = null;
    S.pop = { key: key, pinned: !!pinned };
    showGhost(null);
    renderCanvas();
  }
  function closePopSoon() {
    clearTimeout(S.popT);
    var view = S;
    S.popT = setTimeout(function () {
      if (S !== view || !view.pop || view.pop.pinned || view.popHover) return;
      var a = document.activeElement;
      if (a && a.closest && a.closest(".dz-pop, .dz-badge")) return;
      view.pop = null;
      showGhost(null);
      renderCanvas();
    }, 180);
  }
  function popEl(g, p) {
    function hover(on) { return function () { S.popHover = on; if (!on) closePopSoon(); }; }
    var fix = g.fix ? el("button", { type: "button", cls: "dz-fix", "data-dz-key": "fix", "data-dz-fix": g.kind },
                         [g.kind === "nocheck" ? ico("plus") : null, g.fix]) : null;
    if (fix && g.kind === "nocheck") {
      ["mouseenter", "focus"].forEach(function (ev) { fix.addEventListener(ev, function () { showGhost(g.box); }); });
      ["mouseleave", "blur"].forEach(function (ev) { fix.addEventListener(ev, function () { showGhost(null); }); });
    }
    if (fix) {
      fix.addEventListener("click", function () {
        S.pop = null;
        S.popHover = false;
        showGhost(null);
        if (g.kind === "nocheck") { addChecker(g.box); render(); focusKey("box:" + S.sel); }
        else { S.sel = g.box; renderCanvas(); openEditor(g.box, g.kind === "same"); }
      });
    }
    var leave = el("button", { type: "button", cls: "dz-leave", "data-dz-key": "leave", text: Words.t("dz.leaveIt"), onclick: function () {
      change(function (d) { d.hidden[g.key] = true; });
      S.pop = null;
      S.popHover = false;
      showGhost(null);
      render();
      focusKey("box:" + g.box);
    } });
    // Over the box when there is room. Under it, or beside it, when it would not fit there or would lie
    // over the other box a "same job" hint talks about (two boxes stacked in one column).
    var cv = S.canvas, left = Math.max(8, Math.min(p.x - 8, S.lay.W - POP_W - 8));
    var up = p.y - 15 - POP_H, down = p.y + BH + 15, sideX = p.x + BW + 27;
    var sideY = Math.max(cv.scrollTop + 8, Math.min(p.y - 40, cv.scrollTop + cv.clientHeight - POP_H - 8));
    function over(x, y) {
      var o = g.other && S.lay.pos[g.other];
      return !!o && x < o.x + BW && x + POP_W > o.x && y < o.y + BH && y + POP_H > o.y;
    }
    var how = up >= 0 && !over(left, up) ? "over"
      : down + POP_H <= cv.scrollTop + cv.clientHeight && !over(left, down) ? "below"
      : sideX + POP_W <= S.lay.W && !over(sideX, sideY) ? "side"
      : up >= 0 ? "over" : "below";
    var node = el("div", { cls: "dz-pop" + (how === "over" ? "" : " " + how), role: "dialog", "aria-label": Words.t("dz.gapLabel", { title: g.title }),
                           "data-dz-pop": how, onmouseenter: hover(true), onmouseleave: hover(false) }, [
      el("h3", null, [el("span", { cls: "dz-disc-s" }, [ico(g.glyph)]), g.title]),
      el("p", { text: g.words }),
      el("div", { cls: "dz-row" }, [fix, leave])]);
    if (how === "side") {
      place(node, sideX, sideY);
    } else {
      node.style.left = left + "px";
      if (how === "below") node.style.top = down + "px";
      else node.style.bottom = "calc(100% - " + (p.y - 15) + "px)";
      node.style.setProperty("--dz-arrow", Math.round(p.x + BW + 8 - 11 - left - 6) + "px");
    }
    node.addEventListener("focusout", closePopSoon);
    return node;
  }

  // The model menu: rows of 44 px, the board's model chip, the reason under the current model. The arrow
  // keys walk its rows (round at both ends), Home and End go to the first and the last.
  function menuEl(b, p) {
    var node = el("div", { cls: "dz-menu", role: "menu", "aria-label": Words.t("dz.modelOf", { name: cap(b.name) }) });
    node.addEventListener("keydown", function (e) {
      var rows = [].slice.call(node.querySelectorAll(".dz-menu-row")), n = rows.length, i = rows.indexOf(document.activeElement);
      var to = e.key === "ArrowDown" ? (i + 1) % n : e.key === "ArrowUp" ? (i < 1 ? n - 1 : i - 1)
        : e.key === "Home" ? 0 : e.key === "End" ? n - 1 : -1;
      if (!n || to < 0) return;
      e.preventDefault();
      rows[to].focus();
    });
    S.models.forEach(function (m) {
      var on = m.id === b.model;
      node.appendChild(el("button", { type: "button", cls: "dz-menu-row", role: "menuitemradio", "aria-checked": on ? "true" : "false",
                                      "data-dz-key": "pick:" + m.id, "data-dz-pick": m.id, onclick: function () {
        if (b.model !== m.id) change(function () { b.model = m.id; });
        S.menu = null;
        render();
        focusKey("model:" + b.id);
      } }, [el("span", { cls: "dz-chip-model", text: m.name }), on ? ico("check") : null,
            on && b.why ? el("span", { cls: "dz-menu-why", text: b.why }) : null]));
    });
    place(node, Math.max(8, Math.min(p.x + BW - 232, S.lay.W - 240)), p.y + 42);
    return node;
  }

  // The box editor is open: the paper is scrolled so the drawing's right end is clear of it, but never
  // so far that the box being edited leaves the view.
  function clearOf(id) {
    var p = S.lay.pos[id], cv = S.canvas;
    if (p) cv.scrollLeft = Math.max(0, Math.min(S.lay.right + 12 - (cv.clientWidth - DOCK), p.x - 16));
  }
  // The box editor (Enter or a double click): the name, the reason on two lines, and the three pickers,
  // so no line needs a drag. It is docked at the right of the paper in view and stays put while the
  // person types; the drawing is laid out in the room left of it (renderCanvas), so it covers no box of
  // a drawing that fits there, and a wider drawing can be scrolled clear of it.
  function openEditor(id, selectName) {
    var d = S.draft, b = boxOf(d, id);
    if (!b) return;
    closeFloats();
    S.editor = id;
    S.edSnap = false;
    function edit(fn) {
      if (!S.edSnap) { remember(d); S.edSnap = true; }
      fn();
      touched(d);
      renderBar();
      renderCanvas();
      renderFoot();
    }
    var hint = el("p", { cls: "dz-hint", id: "dz-ed-hint" }), locked = isSaved(d, b);
    function says() {
      hint.textContent = isSaved(d, b) ? Words.t("dz.savedKeeps")
        : Words.t("dz.boardShows", { name: cap(b.name) });
    }
    var name = el("input", { type: "text", id: "dz-ed-name", cls: "dz-in", maxlength: String(NAME_MAX), autocomplete: "off", spellcheck: "false",
                             "aria-describedby": "dz-ed-hint", "data-dz-key": "ed:name", disabled: locked });
    // round 4b (B1): a stored English type word role ("Builder") shows in the page's language; a typed one is the role
    var shownRole = Words.roleOf(b.role);
    name.value = locked ? b.name : shownRole === b.role ? b.role : shownRole.charAt(0).toUpperCase() + shownRole.slice(1);
    name.addEventListener("input", function () {
      var s = slugify(name.value);
      if (!s) { hint.textContent = Words.t("dz.nameNeeds", { min: NAME_MIN, max: NAME_MAX }); return; }
      edit(function () { b.name = freeName(d, s, b.id); b.role = oneLine(name.value).slice(0, ROLE_MAX); });
      says();
    });
    var why = el("textarea", { id: "dz-ed-why", cls: "dz-in", rows: "2", maxlength: "300", "data-dz-key": "ed:why" });
    why.value = b.why;
    why.addEventListener("input", function () { edit(function () { b.why = why.value; }); });
    function picker(label, key, has, flip) {
      var others = d.boxes.filter(function (o) { return o.id !== b.id && !o.helper; });
      return el("div", { cls: "dz-pick", role: "group", "aria-label": label }, [
        el("p", { cls: "dz-lab", text: label }),
        others.length ? el("div", { cls: "dz-picks" }, others.map(function (o) {
          var bt = el("button", { type: "button", cls: "dz-pickbtn", "aria-pressed": has(o) ? "true" : "false", "data-dz-key": key + ":" + o.id,
                                  "data-dz-link": key, "data-name": o.name }, [ico("check"), cap(o.name)]);
          bt.addEventListener("click", function () {
            edit(function () { flip(o); });
            bt.setAttribute("aria-pressed", has(o) ? "true" : "false");
          });
          return bt;
        })) : el("p", { cls: "dz-hint", text: Words.t("dz.noOther") })]);
    }
    function toggle(list, v) { var i = list.indexOf(v); if (i >= 0) list.splice(i, 1); else list.push(v); }
    // Reports to: one of the owner or another box (never a box under this one: that would be a circle).
    // 9c round 5 (B1): an outside helper is never a boss, and a helper itself sits under a box of the
    // team, never under the owner.
    function bossPicker() {
      var below = underOf(d, b.id);
      var who = (b.helper ? [] : [{ id: S.top, name: "owner", word: Words.t("dz.ownerTag", { name: S.owner }) }]).concat(d.boxes.filter(function (o) {
        return o.id !== b.id && !below[o.id] && !o.helper; })
        .map(function (o) { return { id: o.id, name: o.name, word: cap(o.name) }; }));
      var row = el("div", { cls: "dz-picks" }, who.map(function (o) {
        var bt = el("button", { type: "button", cls: "dz-pickbtn", "aria-pressed": b.up === o.id ? "true" : "false", "data-dz-key": "up:" + o.id,
                                "data-dz-link": "up", "data-name": o.name }, [ico("check"), o.word]);
        bt.addEventListener("click", function () {
          if (b.up !== o.id) edit(function () { b.up = o.id; });
          row.querySelectorAll("button").forEach(function (x) { x.setAttribute("aria-pressed", x === bt ? "true" : "false"); });
        });
        return bt;
      }));
      return el("div", { cls: "dz-pick", role: "group", "aria-label": Words.t("dz.reportsTo") }, [el("p", { cls: "dz-lab", text: Words.t("dz.reportsTo") }), row]);
    }
    var done = el("button", { type: "button", cls: "dz-btn", "data-dz-key": "ed:done", text: Words.t("dz.done"), onclick: function () {
      closeFloats();
      renderCanvas();
      focusKey("box:" + id);
    } });
    var del = el("button", { type: "button", cls: "dz-btn dz-del", "data-dz-key": "ed:delete", "data-dz-delete": "", text: Words.t("dz.deleteBox"),
                             title: locked ? Words.t("dz.deleteSaved") : Words.t("dz.deleteNew"),
                             onclick: function () { removeBox(id); } });
    var node = el("div", { cls: "dz-editor", role: "dialog", "aria-label": Words.t("dz.boxLabel", { name: cap(b.name) }) }, [
      el("label", { cls: "dz-lab", "for": "dz-ed-name", text: Words.t("dz.name") }), name, hint,
      el("label", { cls: "dz-lab", "for": "dz-ed-why", text: Words.t("dz.whyBox") }), why,
      bossPicker(),
      // 9c round 5 (S4): a helper's box offers no hand-off and no checker (its only line is from its head)
      b.helper ? null : picker(Words.t("dz.handsWorkTo"), "hand", function (o) { return b.hands.indexOf(o.id) >= 0; }, function (o) { toggle(b.hands, o.id); }),
      b.helper ? null : picker(Words.t("dz.checkedBy"), "chk", function (o) { return o.checks.indexOf(b.id) >= 0; }, function (o) { toggle(o.checks, b.id); }),
      el("div", { cls: "dz-ed-row" }, [del, done])]);
    says();
    // never taller than the paper in view (it scrolls inside when it is): its last row cannot run under
    // the footer, however long the hint under the name gets
    node.style.maxHeight = Math.max(160, S.canvas.clientHeight - 16) + "px";
    S.float.replaceChildren(node);
    renderCanvas();
    clearOf(id);
    if (locked) why.focus(); else { name.focus(); if (selectName) name.select(); }
  }

  // ---------------------------------------------------------------- drawing a line

  // With a line tool pressed: click a box, then the box it points at; or drag from one box to the
  // other. A port can be dragged at any time (a solid line unless Checks is pressed). The line
  // follows the pointer; let go over a box and it is made.
  function startDrag(ev, from) {
    if (ev.button) return;
    var kind = S.tool || "hands", a = S.lay.pos[from], view = S;
    var rubber = sv("path", { "class": "dz-ln dz-rubber" + (kind === "checks" ? " dz-check" : "") });
    var moved = false, sx = ev.clientX, sy = ev.clientY;
    function at(e) {
      var r = view.stage.getBoundingClientRect();
      return { x: e.clientX - r.left, y: e.clientY - r.top };
    }
    function move(e) {
      if (!moved && Math.abs(e.clientX - sx) + Math.abs(e.clientY - sy) < 5) return;
      if (!moved) { moved = true; view.lines.appendChild(rubber); view.root.setAttribute("data-dz-drawing", ""); }
      var q = at(e);
      rubber.setAttribute("d", "M" + (a.x + a.w / 2) + " " + (a.y + a.h / 2) + " L " + q.x + " " + q.y);
    }
    function up(e) {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
      window.removeEventListener("pointercancel", up);
      if (rubber.parentNode) rubber.parentNode.removeChild(rubber);
      view.root.removeAttribute("data-dz-drawing");
      if (S !== view || !moved) return;
      var hit = document.elementFromPoint(e.clientX, e.clientY);
      var box = hit && hit.closest ? hit.closest("[data-dz-box]") : null;
      view.skipClick = true;
      setTimeout(function () { view.skipClick = false; }, 0);
      view.from = null;
      if (box && addLine(from, box.getAttribute("data-dz-box"), kind)) { render(); focusKey("box:" + from); }
    }
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
    window.addEventListener("pointercancel", up);
  }
  function boxClick(id) {
    if (S.skipClick) return;
    if (S.tool) {
      if (!S.from || S.from === id) { S.from = S.from === id ? null : id; S.sel = id; }
      else if (addLine(S.from, id, S.tool)) { S.sel = S.from; S.from = null; render(); focusKey("box:" + id); return; }
      else { S.from = null; }
    } else {
      S.sel = id;
    }
    if (S.editor && S.editor !== id) closeFloats();
    S.pop = null;
    S.menu = null;
    renderCanvas();
    focusKey("box:" + id);
  }

  // ---------------------------------------------------------------- render

  function boxEl(b, p, gap) {
    // "your pick": the person changed the model the box started with (the saved one, a template's or a
    // fix's). A box drawn by hand started with none, so its first model is not a changed one.
    var model = modelName(b.model), start = startModel(S.draft, b), pick = !!b.model && !!start && b.model !== start;
    var why = oneLine(b.why) || Words.t("dz.noReasonYet");  // a reason that ends its own sentence gets no second full stop
    var sv1 = { name: cap(b.name), model: model || Words.t("dz.noModelYet"), why: why + (/[.!?]$/.test(why) ? "" : ".") };
    var says = pick ? Words.t("dz.boxSaysPick", sv1) : Words.t("dz.boxSays", sv1);
    var node = el("div", { cls: "dz-box" + (gap ? " gap" : "") + (S.sel === b.id ? " sel" : "") + (S.from === b.id ? " from" : "") +
                                (isFresh(b.id) ? " dz-new" : ""), "data-dz-box": b.id, "data-name": b.name });
    place(node, p.x, p.y);
    var main = el("button", { type: "button", cls: "dz-box-main", "data-dz-key": "box:" + b.id, "aria-label": says, title: says,
                              "aria-pressed": S.sel === b.id ? "true" : "false" });
    main.addEventListener("click", function () { boxClick(b.id); });
    main.addEventListener("dblclick", function () { S.sel = b.id; renderCanvas(); openEditor(b.id, false); });
    main.addEventListener("keydown", function (e) {
      if (e.key === "Enter" && !S.tool) { e.preventDefault(); S.sel = b.id; renderCanvas(); openEditor(b.id, false); }
    });
    main.addEventListener("pointerdown", function (e) { if (S.tool) startDrag(e, b.id); });
    node.appendChild(main);
    node.appendChild(el("span", { cls: "dz-b-name", text: cap(b.name) }));
    var mbtn = el("button", { type: "button", cls: "dz-model m", "data-dz-key": "model:" + b.id, "data-dz-model": b.id, "aria-haspopup": "menu",
                              "aria-expanded": S.menu === b.id ? "true" : "false",
                              "aria-label": Words.t("dz.modelBtn", { name: cap(b.name), model: model || Words.t("dz.noneYet") }) },
                  [el("span", { cls: "dz-model-t", text: model || Words.t("dz.noModel") })]);
    mbtn.addEventListener("click", function () {
      S.pop = null;
      S.menu = S.menu === b.id ? null : b.id;
      S.sel = b.id;
      renderCanvas();
      focusKey(S.menu ? "pick:" + (b.model || (S.models[0] || {}).id) : "model:" + b.id);
    });
    node.appendChild(el("span", { cls: "dz-b-word" }, [el("span", { cls: "w", text: pick ? Words.t("dz.yourPick") : "" }), mbtn]));
    node.appendChild(el("span", { cls: "dz-why" }, [ico("info"), Words.t("dz.why")]));
    ["l", "r"].forEach(function (side) {
      var port = el("span", { cls: "dz-port " + side, "aria-hidden": "true" });
      port.addEventListener("pointerdown", function (e) { e.preventDefault(); startDrag(e, b.id); });
      node.appendChild(port);
    });
    if (gap) {
      var badge = el("button", { type: "button", cls: "dz-badge", "data-dz-key": "gap:" + b.id, "data-dz-gap": gap.kind, "aria-haspopup": "dialog",
                                 "aria-expanded": S.pop && S.pop.key === gap.key ? "true" : "false", "aria-label": Words.t("dz.gapLabel", { title: gap.title }) },
                     [el("span", { cls: "dz-disc-b" }, [ico(gap.glyph)])]);
      badge.addEventListener("mouseenter", function () { S.popHover = true; openPop(gap.key, false); });
      badge.addEventListener("mouseleave", function () { S.popHover = false; closePopSoon(); });
      badge.addEventListener("focus", function () { openPop(gap.key, false); });
      badge.addEventListener("blur", closePopSoon);
      badge.addEventListener("click", function () { openPop(gap.key, true); focusKey("gap:" + b.id); });
      node.appendChild(badge);
    }
    return node;
  }

  function renderCanvas() {
    if (!S || S.list) return;
    var d = S.draft, cv = S.canvas, active = document.activeElement;
    var key = active && S.boxes.contains(active) ? active.getAttribute("data-dz-key") : null;
    var W = cv.clientWidth, lay = layout(d, W, cv.clientHeight);
    // while the box editor is open (docked at the right), a drawing that would run under it is laid out
    // in the room left of it, and the paper grows so every box can be scrolled clear of it
    if (S.editor && lay.right > W - DOCK) {
      lay = layout(d, W - DOCK, cv.clientHeight);
      lay.W = Math.max(W, lay.right + 24 + DOCK);
    }
    S.lay = lay;
    var gaps = gapsOf(d), gapBy = {};
    gaps.forEach(function (g) { gapBy[g.box] = g; });
    S.stage.style.width = lay.W + "px";
    S.stage.style.height = lay.H + "px";
    S.root.toggleAttribute("data-dz-tool", !!S.tool);
    S.root.toggleAttribute("data-dz-empty", !d.boxes.length);
    // lines
    var kids = [sv("defs", null, [sv("marker", { id: "dz-arr", viewBox: "0 0 10 10", refX: 9, refY: 5, markerWidth: 8, markerHeight: 8,
                                                 markerUnits: "userSpaceOnUse", orient: "auto" },
                                     [sv("path", { "class": "dz-arrow", d: "M0 0L10 5L0 10z" })])])];
    // who reports to whom: a dotted link over the top of the two boxes (the owner's arrow stands for it
    // where the owner hands a box its work)
    d.boxes.forEach(function (b) {
      var p = lay.pos[b.id], boss = b.up === S.top ? lay.owner : lay.pos[b.up];
      if (!boss || ownerStarts(d, b)) return;
      var ax = boss.x + boss.w / 2, bx = p.x + p.w / 2, top = Math.min(boss.y, p.y) - 22;
      kids.push(sv("path", { "class": "dz-ln dz-up", "data-dz-up": (b.up === S.top ? "owner" : boxOf(d, b.up).name) + ">" + b.name,
                             d: "M" + ax + " " + boss.y + " V " + top + " H " + bx + " V " + (p.y - 2) }));
    });
    d.boxes.forEach(function (b) {
      var p = lay.pos[b.id];
      if (ownerStarts(d, b)) kids.push(sv("path", { "class": "dz-ln dz-hand", "data-dz-line": "owner>" + b.name, d: handPath(lay.owner, p), "marker-end": "url(#dz-arr)" }));
      b.hands.forEach(function (t) {
        if (!lay.pos[t]) return;
        kids.push(sv("path", { "class": "dz-ln dz-hand" + (isFresh("hands:" + b.id + ":" + t) ? " dz-new" : ""),
                               "data-dz-line": b.name + ">" + boxOf(d, t).name, d: handPath(p, lay.pos[t]), "marker-end": "url(#dz-arr)" }));
      });
    });
    d.boxes.forEach(function (b) {
      b.checks.forEach(function (t) {
        if (!lay.pos[t]) return;
        var marks = checkMarks(checkPath(lay.pos[b.id], lay.pos[t]), isFresh("checks:" + b.id + ":" + t) ? " dz-new" : "");
        marks[0].setAttribute("data-dz-line", b.name + "?" + boxOf(d, t).name);
        kids = kids.concat(marks);
      });
    });
    S.lines.replaceChildren.apply(S.lines, kids.concat([S.ghostLines]));
    // the owner, the boxes left to right (the Tab order), then what floats over them
    var nodes = [];
    if (d.boxes.length) {
      var owner = el("div", { cls: "dz-owner", "data-dz-owner": "" }, [el("b", { text: S.owner }), el("span", { text: Words.t("team.owner") })]);
      place(owner, lay.owner.x, lay.owner.y);
      nodes.push(owner);
    } else {
      nodes.push(el("button", { type: "button", cls: "dz-empty", "data-dz-key": "empty", "data-dz-empty-box": "", onclick: addBox },
                    [ico("plus"), Words.t("dz.startEmpty")]));
    }
    d.boxes.slice().sort(function (a, b) { return lay.pos[a.id].x - lay.pos[b.id].x || lay.pos[a.id].y - lay.pos[b.id].y; })
      .forEach(function (b) { nodes.push(boxEl(b, lay.pos[b.id], gapBy[b.id])); });
    if (S.pop) {
      var g = gaps.filter(function (x) { return x.key === S.pop.key; })[0];
      if (g) nodes.push(popEl(g, lay.pos[g.box])); else S.pop = null;
    }
    if (S.menu && boxOf(d, S.menu)) nodes.push(menuEl(boxOf(d, S.menu), lay.pos[S.menu]));
    if (S.confirm) nodes.push(confirmEl());
    if (S.ask) nodes.push(askEl());
    if (S.aside) nodes.push(asideEl());
    S.boxes.replaceChildren.apply(S.boxes, nodes);
    // a long name takes two lines. One that still does not fit breaks where the line ends, to show the
    // most of it; one that is longer than that ends in dots (its whole name is in the hover words)
    S.boxes.querySelectorAll(".dz-box .dz-b-name").forEach(function (n) {
      if (n.scrollHeight <= n.clientHeight + 1) return;
      n.classList.add("tight");
      if (n.scrollHeight > n.clientHeight + 1) n.classList.add("cut");
    });
    if (S.ghost) { var gt = S.ghost; S.ghost = null; showGhost(lay.pos[gt] ? gt : null); }
    if (key) focusKey(key);
  }
  function confirmEl() {
    var t = S.confirm;
    return el("div", { cls: "dz-confirm", role: "alertdialog", "aria-label": Words.t("dz.replaceQ") }, [
      el("h3", { text: Words.t("dz.replaceQ") }),
      el("p", { text: Words.t("dz.replaceWords", { name: t.name }) }),
      el("div", { cls: "dz-row" }, [
        el("button", { type: "button", cls: "dz-fix", "data-dz-key": "replace", text: Words.t("dz.replace"), onclick: function () { useTemplate(t); focusKey("undo"); } }),
        el("button", { type: "button", cls: "dz-leave", "data-dz-key": "keep", text: Words.t("dz.keepMine"), onclick: function () {
          S.confirm = null;
          renderCanvas();
          focusKey("tpl:" + TEMPLATES.indexOf(t));
        } })])]);
  }

  // Before a save that takes a role out of the drawing or brings an archived one back: each role by
  // name and what happens to it, as the server will do it. Nothing is written until the yes.
  function askLine(h) {
    var words = h.what === "stays"
      ? (h.because === "group" ? (h.group ? Words.t("dz.staysGroup", { group: h.group }) : Words.t("dz.staysItsGroup"))
                               : Words.t("dz.staysWork"))
      : h.what === "back" ? (h.since ? Words.t("dz.backSince", { since: h.since }) : Words.t("dz.back"))
      : Words.t("dz.archived");
    return el("p", { "data-dz-ask": h.what, "data-name": h.name }, [el("b", { text: cap(h.name) }), words]);
  }
  function askEl() {
    var list = S.ask;
    return el("div", { cls: "dz-confirm dz-ask", role: "alertdialog", "aria-label": Words.t("dz.beforeSave") }, [
      el("h3", { text: Words.t("dz.beforeSave") }),
      el("div", { cls: "dz-ask-list" }, list.map(askLine)),
      el("div", { cls: "dz-row" }, [
        el("button", { type: "button", cls: "dz-fix", "data-dz-key": "ask-yes", text: Words.t("dz.saveTeam"), onclick: function () { save(list); } }),
        el("button", { type: "button", cls: "dz-leave", "data-dz-key": "ask-no", text: Words.t("dz.keepDrawing"), onclick: function () {
          S.ask = null;
          renderCanvas();
          focusKey("save");
        } })])]);
  }
  // The hints a person left aside ("Leave it"), listed from the chip: they are saved with the team.
  function asideEl() {
    var list = gapsOf(S.draft, true);
    return el("div", { cls: "dz-confirm dz-ask", role: "dialog", "aria-label": Words.t("dz.leftAside") }, [
      el("h3", { text: Words.t("dz.leftAside") }),
      el("div", { cls: "dz-ask-list" }, list.map(function (g) { return el("p", { "data-dz-aside": g.kind, text: g.title }); })),
      el("div", { cls: "dz-row" }, [
        el("button", { type: "button", cls: "dz-leave", "data-dz-key": "aside-close", text: Words.t("drawer.close"), onclick: function () {
          S.aside = false;
          renderCanvas();
          focusKey("chip");
        } })])]);
  }
  // The canvas tag: a plan, nothing runs; or how many of this team's agents run right now (their runs
  // stay on the map whatever is drawn).
  function tagWords() {
    var n = S.running ? S.running() : 0;
    return n ? Words.tn("dz.running", n) : Words.t("dz.nothingRuns");
  }

  function renderBar() {
    if (!S) return;
    var d = S.draft, gaps = gapsOf(d), n = gaps.length, left = gapsOf(d, true).length;
    var chip = n ? el("button", { type: "button", cls: "dz-chip", "data-dz-key": "chip", "data-dz-chip": String(n),
                                  "aria-label": Words.tn("dz.gapsLabel", n, { title: gaps[0].title }), onclick: function () {
                                    toDrawing();
                                    openPop(gaps[0].key, true);
                                    focusKey("gap:" + gaps[0].box);
                                  } },
                          [el("span", { cls: "dz-pill" }, [el("span", { cls: "dz-disc-c" }, [ico(gaps[0].glyph)]), Words.tn("dz.gaps", n)])])
      // no open gap, but some were left aside: said in grey, with no tick; the chip lists them
      : left ? el("button", { type: "button", cls: "dz-chip", "data-dz-key": "chip", "data-dz-chip": "0", "data-dz-aside": String(left),
                              "aria-label": Words.tn("dz.asideShow", left), "aria-haspopup": "dialog", onclick: function () {
                                toDrawing();
                                closeFloats();
                                S.aside = true;
                                renderCanvas();
                                focusKey("aside-close");
                              } }, [el("span", { cls: "dz-pill aside" }, [Words.tn("dz.asideN", left)])])
      : el("span", { cls: "dz-chip", "data-dz-chip": "0" }, [el("span", { cls: "dz-pill ok" }, [ico("check"), Words.t("dz.noGaps")])]);
    S.chipHost.replaceChildren(chip);
    var st = S.save, idle = st === "idle", busy = st === "saving";
    // while a save is on its way nothing of the drawing takes a click or a key: what was sent is what
    // the answer is about
    [S.rail, S.canvas].forEach(function (part) { part.toggleAttribute("inert", busy); });
    S.undoBtn.disabled = !d.undo.length || busy;
    S.tag.textContent = tagWords();
    var off = busy || !!d.stale || (idle && !d.dirty && !S.err) || st === "saved";
    S.saveBtn.className = "dz-save" + (idle && !off && n ? " quiet" : "") + (st === "saved" ? " saved" : "") + (st === "saving" ? " busy" : "");
    S.saveBtn.setAttribute("data-dz-state", st === "idle" ? (off ? "rest" : n ? "outline" : "solid") : st);
    S.saveBtn.disabled = off;
    S.saveBtn.replaceChildren.apply(S.saveBtn, st === "saving" ? [el("i", { cls: "dz-spin", "aria-hidden": "true" }), Words.t("dz.saving")]
      : st === "saved" ? [ico("check"), Words.t("dz.saved")] : [ico("save"), Words.t("dz.saveTeam")]);
    // the alarm row: why nothing was saved. A team somebody else changed has one way on, the team as it
    // is now; "Try again" is not offered for it (the same drawing would be refused again)
    var words = d.stale || S.err;
    S.alarm.hidden = !words;
    S.alarm.replaceChildren.apply(S.alarm, words ? [ico("info"), el("span", { cls: "dz-alarm-words", title: words, text: words }),
      d.stale ? el("button", { type: "button", cls: "dz-retry", "data-dz-key": "reload", "data-dz-reload": "", text: Words.t("dz.reload"), onclick: reload })
              : el("button", { type: "button", cls: "dz-retry", "data-dz-key": "retry", text: Words.t("dz.tryAgain"), onclick: function () { save(); } })] : []);
    S.status.textContent = st === "saving" ? Words.t("dz.savingTeam") : st === "saved" ? Words.t("dz.savedDot") : "";
  }
  function renderFoot() {
    if (!S) return;
    var d = S.draft, c = counts(d), n = gapsOf(d).length, left = gapsOf(d, true).length;
    var right = d.dirty ? el("span", { cls: "dz-draft", "data-dz-draft": "draft" }, [el("i", { "aria-hidden": "true" }), Words.t("dz.draft")])
      : d.savedAt ? el("span", { cls: "dz-draft", "data-dz-draft": "saved" }, [ico("check"), Words.t("dz.savedAt", { time: d.savedAt })]) : null;
    S.foot.replaceChildren.apply(S.foot, [
      el("span", { title: Words.t("dz.boxes"), "data-dz-count": "boxes" }, [sample("box", 22, 12), Words.tn("dz.nBoxes", c.boxes)]),
      el("span", { title: Words.t("dz.handOffs"), "data-dz-count": "hands" }, [sample("hand", 22, 12), Words.tn("dz.nHands", c.hands)]),
      el("span", { title: Words.t("dz.checksTitle"), "data-dz-count": "checks" }, [sample("check", 22, 12), Words.tn("dz.nChecks", c.checks)]),
      el("span", { cls: n ? "g" : "", title: Words.t("dz.gapsTitle"), "data-dz-count": "gaps" }, [el("i", { cls: "d", "aria-hidden": "true" }), Words.tn("dz.gaps", n)]),
      left ? el("span", { title: Words.t("dz.leftAside"), "data-dz-count": "aside", text: Words.tn("dz.asideN", left) }) : null,
      right].filter(Boolean));
  }
  function renderRail() {
    if (!S) return;
    S.root.querySelectorAll("[data-dz-tool-btn]").forEach(function (b) {
      b.setAttribute("aria-pressed", b.getAttribute("data-dz-tool-btn") === S.tool ? "true" : "false");
    });
  }
  // ---------------------------------------------------------------- the List (M7 Step 8.3.1)

  // The same drawing as words, in the canvas' place: each box with its model and its reason, the hints
  // left aside with "Leave it" (the List keeps them), and each template with why it is shaped that way.
  // Read only: what changes the team (add, a template, a gap, Save) goes back to the drawing first.
  function renderList() {
    if (!S) return;
    var on = !!S.list;
    S.canvas.hidden = on;
    S.listHost.hidden = !on;
    S.root.querySelectorAll("[data-dz-view]").forEach(function (b) {
      var v = b.getAttribute("data-dz-view");
      if (v !== "chart") b.setAttribute("aria-pressed", v === (on ? "list" : "design") ? "true" : "false");
    });
    if (!on) { S.listHost.replaceChildren(); return; }
    var d = S.draft, aside = gapsOf(d, true);
    function sect(title, key, items, none) {
      return el("section", { cls: "dz-l-sect", "data-dz-list-part": key }, [el("h3", { text: title }),
        items.length ? el("ul", null, items) : el("p", { cls: "dz-l-none", text: none })]);
    }
    S.listHost.replaceChildren(
      sect(Words.t("dz.boxes"), "boxes", d.boxes.map(function (b) {
        var model = modelName(b.model);
        return el("li", { "data-dz-list-box": b.name }, [el("b", { text: cap(b.name) }),
          el("span", { cls: "dz-l-meta", text: Words.roleOf(oneLine(b.role)) + ", " + (model || Words.t("dz.noModelYet")) }),
          el("span", { cls: "dz-l-why", text: Words.t("dz.whyLine", { why: oneLine(b.why) || Words.t("dz.noReasonDot") }) })]);
      }), Words.t("dz.noBoxes")),
      sect(Words.t("dz.leftAside"), "aside", aside.map(function (g) {
        return el("li", { "data-dz-list-aside": g.kind, "data-name": boxOf(d, g.box) ? boxOf(d, g.box).name : "" },
                  [el("b", { text: g.title }), el("span", { cls: "dz-l-why", text: g.words })]);
      }), Words.t("dz.nothingAside")),
      sect(Words.t("dz.templates"), "templates", TEMPLATES.map(function (t, i) {
        return el("li", { "data-dz-list-tpl": String(i) }, [el("b", { text: t.name }), el("span", { cls: "dz-l-meta", text: t.sub }),
          el("span", { cls: "dz-l-why", text: t.why })]);
      }), ""));
  }
  function showList(on) {
    if (!S) return;
    if (!!S.list !== on) {
      closeFloats();
      S.sel = null;
      S.from = null;
      S.tool = null;
      S.list = on;
      render();
    }
    focusKey("view:" + (on ? "list" : "design"));
  }
  // Back to the drawing before something that changes it or shows over it.
  function toDrawing() {
    if (S && S.list) { S.list = false; renderList(); }
  }

  function render() { renderRail(); renderBar(); renderList(); renderCanvas(); renderFoot(); }

  function build(opts) {
    // the brand mark as the board's own header draws it (page/index.html): its own fills, no stroke
    var mark = sv("svg", { "class": "brand-mark", "aria-hidden": "true", focusable: "false" }, [sv("use", { href: "#crew-mark" })]);
    // Chart leaves for the live map; Design and List are this view's own: the drawing, or the same team as a
    // list (M7 Step 8.3.1)
    function viewBtn(v, word, glyph) {
      return el("button", { type: "button", "data-dz-view": v, "data-dz-key": "view:" + v, "aria-pressed": v === "design" ? "true" : "false",
                            onclick: function () { if (v === "chart") opts.onLeave(v); else showList(v === "list"); } }, [ico(glyph), word]);
    }
    function tool(kind, word, tip, art) {
      return el("button", { type: "button", cls: "dz-tool", "data-dz-tool-btn": kind, "data-dz-key": "tool:" + kind, "aria-pressed": "false", title: tip,
                            onclick: function () { setTool(kind); focusKey("tool:" + kind); } }, [sample(art, 30, 14), word]);
    }
    var chipHost = el("span", { cls: "dz-chip-host" });
    var undoBtn = el("button", { type: "button", cls: "dz-iconbtn", "data-dz-key": "undo", "data-dz-undo": "", "aria-label": Words.t("tray.undo"), onclick: undo }, [ico("undo")]);
    var saveBtn = el("button", { type: "button", cls: "dz-save", "data-dz-key": "save", "data-dz-save": "", onclick: function () { save(); } });
    var alarm = el("div", { cls: "dz-alarm", role: "alert", "data-dz-alarm": "", hidden: true });
    var lines = sv("svg", { "class": "dz-lines", "aria-hidden": "true", focusable: "false" });
    var ghostLines = sv("g", { "class": "dz-ghost-lines" });
    // float: where the box editor is docked, over the right of the paper (not inside it, so it does not
    // scroll away with the drawing)
    var boxes = el("div", { cls: "dz-boxes" }), ghostLayer = el("div", { cls: "dz-ghosts" }), float = el("div", { cls: "dz-dock" });
    var stage = el("div", { cls: "dz-stage" }, [lines, boxes, ghostLayer]);
    var tag = el("span", { "data-dz-tag": "" });
    var canvas = el("div", { cls: "dz-canvas", "data-dz-canvas": "" }, [el("span", { cls: "dz-tag" }, [ico("pencil"), tag]), stage]);
    // a click on the bare paper lets go of the box, the line being drawn and anything open
    canvas.addEventListener("click", function (e) {
      if (e.target !== canvas && e.target !== stage) return;
      S.sel = null;
      S.from = null;
      S.pop = null;
      S.menu = null;
      showGhost(null);
      renderCanvas();
    });
    var rail = el("aside", { cls: "dz-rail", "aria-label": Words.t("dz.tools") });
    var foot = el("div", { cls: "dz-foot", "data-dz-foot": "" });
    var list = el("div", { cls: "dz-list", "data-dz-list": "", hidden: true });
    var status = el("p", { cls: "sr-only", "aria-live": "polite", "data-dz-status": "" });
    var root = el("section", { cls: "dz", id: "design-view", "aria-label": Words.t("dz.designOf", { name: opts.title }) }, [
      el("header", { cls: "dz-top" }, [mark, el("span", { cls: "dz-brand", text: "Crew Board" }),
        el("span", { cls: "dz-crumb" }, [opts.title + " \u00a0/\u00a0 ", el("b", { text: Words.t("team.title") })])]),
      el("div", { cls: "dz-main" }, [
        fill(rail, [
          el("div", { cls: "dz-lab", text: Words.t("dz.add") }),
          el("button", { type: "button", cls: "dz-btn wide", "data-dz-key": "add", "data-dz-add": "", onclick: addBox }, [ico("plus"), Words.t("dz.addBox")]),
          el("div", { cls: "dz-tools" }, [
            tool("hands", Words.t("dz.handsTo"), Words.t("dz.handsTip"), "hand"),
            tool("checks", Words.t("dz.checks"), Words.t("dz.checksTip"), "checkdisc")]),
          el("div", { cls: "dz-lab", text: Words.t("dz.templates") })].concat(TEMPLATES.map(function (t, i) {
            return el("button", { type: "button", cls: "dz-tpl", "data-dz-tpl": String(i), "data-dz-key": "tpl:" + i, title: t.why, onclick: function () {
              toDrawing();
              if (!S.draft.boxes.length) { useTemplate(t); return; }
              closeFloats();
              S.confirm = t;
              renderCanvas();
              focusKey("keep");
            } }, [templateArt(t), el("div", null, [el("b", { text: t.name }), el("span", { text: t.sub })])]);
          })).concat([
          el("div", { cls: "dz-key", "aria-label": Words.t("dz.key") }, [
            el("div", null, [sample("hand", 30, 14), Words.t("dz.keyHands")]),
            el("div", null, [sample("check", 30, 14), Words.t("dz.keyChecks")]),
            el("div", null, [sample("up", 30, 14), Words.t("dz.keyReports")]),
            el("div", null, [sample("gap", 30, 14), Words.t("dz.keyGap")])])])),
        el("section", { cls: "dz-panel", "aria-label": Words.t("dz.panel") }, [
          el("div", { cls: "dz-bar" }, [
            el("div", { cls: "dz-seg", role: "group", "aria-label": Words.t("dz.view") }, [viewBtn("chart", Words.t("dz.viewChart"), "live"),
              viewBtn("design", Words.t("split.design"), "pencil"), viewBtn("list", Words.t("split.list"), "list")]),
            el("div", { cls: "dz-spacer" }), chipHost, undoBtn, saveBtn]),
          alarm, canvas, list, float, foot, status])])]);
    return { root: root, chipHost: chipHost, undoBtn: undoBtn, saveBtn: saveBtn, alarm: alarm, lines: lines, ghostLines: ghostLines, boxes: boxes,
             ghostLayer: ghostLayer, float: float, stage: stage, canvas: canvas, listHost: list, foot: foot, status: status, tag: tag, rail: rail };
  }

  function onKey(e) {
    if (!S || e.key !== "Escape") return;
    e.stopPropagation();
    e.preventDefault();
    if (S.editor) { var id = S.editor; closeFloats(); renderCanvas(); focusKey("box:" + id); return; }
    if (S.ask) { S.ask = null; renderCanvas(); focusKey("save"); return; }
    if (S.aside) { S.aside = false; renderCanvas(); focusKey("chip"); return; }
    if (S.confirm) { var i = TEMPLATES.indexOf(S.confirm); S.confirm = null; renderCanvas(); focusKey("tpl:" + i); return; }
    if (S.menu) { var m = S.menu; S.menu = null; renderCanvas(); focusKey("model:" + m); return; }
    if (S.pop) { var b = S.pop.key.split(":").slice(1).join(":"); S.pop = null; showGhost(null); renderCanvas(); focusKey("gap:" + b); return; }
    if (S.tool) { var t = S.tool; setTool(t); focusKey("tool:" + t); }
  }

  // ---------------------------------------------------------------- what app.js calls

  // opts: pid, title (the project's name), team (the board's team of the project), models ([{id, name}],
  // from the server), owner (the owner's name as the map writes it), top (the owner's id in the team
  // file), post (app.js's POST with the token), onLeave("chart") for the Chart button, running()
  // (how many of this team's agents run right now, for the canvas tag).
  DZ.open = function (opts) {
    if (S) DZ.close();
    var d = drafts[opts.pid], now = fromTeam(opts.team, opts.top);
    var same = d && JSON.stringify(d.base) === JSON.stringify(now.base);
    if (!d || (!d.dirty && !same && Date.now() - d.savedMs > 5000)) d = drafts[opts.pid] = now;
    var parts = build(opts);
    S = { pid: opts.pid, owner: opts.owner, top: opts.top, models: opts.models || [], post: opts.post, running: opts.running, draft: d,
          tool: null, from: null, sel: null, pop: null, menu: null, editor: null, confirm: null, ask: null, aside: false, ghost: null, fresh: null, list: false,
          save: "idle", err: "", lay: null };
    Object.keys(parts).forEach(function (k) { S[k] = parts[k]; });
    document.body.appendChild(S.root);
    document.addEventListener("keydown", onKey, true);
    render();
    focusKey("view:design");
  };
  DZ.close = function () {
    if (!S) return;
    clearTimeout(S.popT);
    clearTimeout(S.savedT);
    document.removeEventListener("keydown", onKey, true);
    if (S.root.parentNode) S.root.parentNode.removeChild(S.root);
    S = null;
  };
  DZ.isOpen = function () { return !!S; };
  DZ.pid = function () { return S ? S.pid : null; };
  DZ.resize = function () { if (S) { if (S.editor) closeFloats(); renderCanvas(); } };
  // For the browser checks: what is drawn now, in numbers and names.
  DZ.probe = function () {
    if (!S) return null;
    var d = S.draft, c = counts(d), lay = S.lay;
    return { boxes: d.boxes.map(function (b) { return { name: b.name, model: b.model, x: lay.pos[b.id].x, y: lay.pos[b.id].y, saved: isSaved(d, b) }; }),
             counts: c, gaps: gapsOf(d).map(function (g) { return { kind: g.kind, box: boxOf(d, g.box).name, title: g.title }; }),
             aside: gapsOf(d, true).map(function (g) { return { kind: g.kind, box: boxOf(d, g.box).name, title: g.title }; }),
             ups: d.boxes.map(function (b) { return [b.name, b.up === S.top ? "owner" : (boxOf(d, b.up) || {}).name]; }),
             dirty: d.dirty, undo: d.undo.length, save: S.save, err: S.err, stale: d.stale, ask: S.ask, reduced: reduced() };
  };
})();
