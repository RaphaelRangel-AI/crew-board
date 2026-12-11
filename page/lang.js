/* Crew Board: the word engine (Step 13a). /words.js, served before this file, holds the active
   language's words (window.COS_WORDS, from page/words.json) and its code (window.COS_LANG, "en" or
   "pt"); the server picks the language before the page opens, so there is no flash.
   Words.t(key, vars)      a whole sentence with {name} gaps; never glue two translated pieces
   Words.tn(key, n, vars)  the "one" form when n is 1, else "other"; {n} is the count
   Words.list(names)       "a, b and c" / "a, b e c" (Intl.ListFormat)
   Words.date(d, style)    time, day-long, day-short, weekday, day-month, stamp
   Words.num(n)            Intl.NumberFormat in the active language
   A missing key shows "[key]": no quiet fall back to English, so a gap is seen and tested.
   English dates are the board's British forms, character for character as before. */
(function () {
  "use strict";

  var LANG = window.COS_LANG === "pt" ? "pt" : "en";
  var WORDS = window.COS_WORDS && typeof window.COS_WORDS === "object" ? window.COS_WORDS : {};
  var LOCALE = LANG === "pt" ? "pt-BR" : "en-GB";
  var HAS = Object.prototype.hasOwnProperty;

  function gaps(text, vars) {
    return text.replace(/\{([A-Za-z0-9_]+)\}/g, function (whole, name) {
      return vars && HAS.call(vars, name) ? String(vars[name]) : whole;
    });
  }

  function t(key, vars) {
    var v = HAS.call(WORDS, key) ? WORDS[key] : null;
    return typeof v === "string" ? gaps(v, vars) : "[" + key + "]";
  }

  function tn(key, n, vars) {
    var v = HAS.call(WORDS, key) ? WORDS[key] : null;
    var form = v && typeof v === "object" ? v[n === 1 ? "one" : "other"] : null;
    if (typeof form !== "string") return "[" + key + "]";
    var all = { n: n };
    Object.keys(vars || {}).forEach(function (k) { all[k] = vars[k]; });
    return gaps(form, all);
  }

  function list(names) {
    return new Intl.ListFormat(LOCALE, { style: "long", type: "conjunction" }).format(names.map(String));
  }

  function num(n) { return new Intl.NumberFormat(LOCALE).format(n); }

  // English: the exact calls the board made before Step 13, so every English date stays the same.
  var EN = {
    "time": function (d) { return d.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" }); },
    "day-long": function (d) { return d.toLocaleDateString("en-GB", { weekday: "long", day: "numeric", month: "long" }); },
    "day-short": function (d) { return d.toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short" }); },
    "weekday": function (d) { return d.toLocaleDateString("en-GB", { weekday: "short" }); },
    "day-month": function (d) { return d.toLocaleDateString("en-GB", { day: "numeric", month: "short" }); },
    // M7 Step 12 part D (round 12): a day of another year carries its year ("15 Nov 2025")
    "day-month-year": function (d) { return d.toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" }); },
    "stamp": function (d) { return d.toLocaleString("en-GB"); }
  };

  // Brazilian: the short forms drop the dots and " de " ("qua 25 nov", not "qua., 25 de nov."), so
  // the masthead date fits at 320 px; the long day is the full Brazilian form.
  function ptParts(d, opts) {
    var out = {};
    new Intl.DateTimeFormat("pt-BR", opts).formatToParts(d).forEach(function (p) {
      if (p.type !== "literal") out[p.type] = p.value.replace(/\.$/, "");
    });
    return out;
  }
  var PT = {
    "time": function (d) { return d.toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" }); },
    "day-long": function (d) { return d.toLocaleDateString("pt-BR", { weekday: "long", day: "numeric", month: "long" }); },
    "day-short": function (d) {
      var p = ptParts(d, { weekday: "short", day: "numeric", month: "short" });
      return p.weekday + " " + p.day + " " + p.month;
    },
    "weekday": function (d) { return ptParts(d, { weekday: "short" }).weekday; },
    "day-month": function (d) {
      var p = ptParts(d, { day: "numeric", month: "short" });
      return p.day + " " + p.month;
    },
    "day-month-year": function (d) {
      var p = ptParts(d, { day: "numeric", month: "short", year: "numeric" });
      return p.day + " " + p.month + " " + p.year;
    },
    // With seconds, as the English stamp has them ("25/11/2026, 14:05:09").
    "stamp": function (d) {
      var p = ptParts(d, { day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit", second: "2-digit",
                           hourCycle: "h23" });
      return p.day + "/" + p.month + "/" + p.year + ", " + p.hour + ":" + p.minute + ":" + p.second;
    }
  };

  function date(d, style) {
    var f = (LANG === "pt" ? PT : EN)[style];
    if (!f) return "[date." + style + "]";
    return f(d);
  }

  // Step 13d: the two helpers app.js, fullmap.js and design.js share, one copy here (this file loads before
  // all three). Words.role(name): a role name that is exactly a role type word, in lowercase, says the type in
  // the page's language ("critic" in Portuguese too); any other name ("Critic", "builder-2") stays as written.
  var ROLE_KEYS = { supervisor: "roleType.supervisor", designer: "roleType.designer", builder: "roleType.builder",
                    critic: "roleType.critic", skeptic: "roleType.skeptic", auditor: "roleType.auditor",
                    planner: "roleType.planner", monitor: "roleType.monitor" };
  function role(name) {
    var s = name === null || name === undefined ? "" : String(name);
    return HAS.call(ROLE_KEYS, s) ? t(ROLE_KEYS[s]) : s;
  }
  // Step 13 round 4b (S2): a ROLE as shown (never a name). Portuguese says a role type word in any case ("Builder",
  // as an English template saved it, reads "construtor"); English shows the role as Words.role does, as before.
  function roleOf(r) {
    var s = r === null || r === undefined ? "" : String(r);
    if (LANG !== "pt") return role(s);
    var low = s.trim().toLowerCase();
    return HAS.call(ROLE_KEYS, low) ? t(ROLE_KEYS[low]) : s;
  }
  // Words.waitCount(kind, n): the count row's phrase per kind: "1 needs your approval to run a command",
  // "2 are asking you a question", "1 waiting for your reply".
  function waitCount(kind, n) {
    if (kind === "permission") return tn("count.permission", n);
    if (kind === "question") return tn("count.question", n);
    return tn("count.reply", n);
  }

  // Step 13e: Words.said(reply, fallback): a server reply's error in the page's language, by its "code" (and
  // "vars") when the list has that word; else the server's own "error" text as before (an older server sends
  // no code); else fallback.
  function said(d, fallback) {
    var code = d && typeof d.code === "string" ? d.code : null;
    if (code && HAS.call(WORDS, code) && typeof WORDS[code] === "string") return t(code, d.vars || {});
    return (d && d.error) || fallback || "";
  }

  window.Words = { lang: LANG, locale: LOCALE, t: t, tn: tn, list: list, num: num, date: date, role: role, roleOf: roleOf,
                   waitCount: waitCount, said: said };
})();
