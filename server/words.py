"""The board's one word list (Step 13a): page/words.json holds every screen word in English and
Brazilian Portuguese side by side, {"key": {"en": ..., "pt": ...}}; a plural word holds
{"one": ..., "other": ...} in each language. The server and the page share this one list.

- start_lang(saved, accept): the page's language. A saved choice wins (data/ui-prefs.json "lang");
  nothing saved: the browser's Accept-Language, first tag "pt..." gives "pt", anything else "en".
- words_js(lang): the /words.js script, only the active language (no inline script in the page).
- fill_page(body, lang): index.html's marked elements in the active language, at serve time, so the
  first paint is already right: data-w="key" fills the element's text, data-w-label="key" its
  aria-label and title.
- w(key, lang, **vars): one sentence with its {name} gaps filled (13e words the server's replies).
A missing key gives "[key]", never a quiet English word.

Step 13e, the server's own words:
- server_lang(saved, seen): THE rule for every word the server sends. The saved choice wins; none saved,
  the language of the latest page load (Accept-Language, kept in memory only); neither, English.
- speaking(lang): "with words.speaking(lang):" makes say() in this thread use lang (the board's builds,
  every request, each report run); outside one, say() is English, so a test or a tool reads as before.
- say(key, **vars): w() in the language this thread speaks.
- Said(key, **vars): an error sentence. It IS the English text (a str, so every check and log reads it as
  before) and also carries its key and gaps; coded() puts them in a reply as "code" and "vars", and the
  page says it in its own language (Words.said), else shows "error" as before.
- weekday(d, lang), day_month(d, lang), day_short(d, lang), stamp(t, lang): the date forms of page/lang.js."""

import html
import json
import re
import threading

from . import config

LANGS = ("en", "pt")
HTML_LANG = {"en": "en", "pt": "pt-BR"}
WORDS_PATH = config.ROOT / "page" / "words.json"
_cache = {"mtime": None, "words": {}}
_lock = threading.Lock()


def load():
    """The whole list, read again only when page/words.json changed. A broken or half-written file
    (bad JSON, not an object) never takes the page down: the last good list stays, and the file is
    read again on the next call; with no good list yet the table is empty, so the page shows [key]."""
    with _lock:
        try:
            mtime = WORDS_PATH.stat().st_mtime_ns
        except OSError:
            return _cache["words"]
        if _cache["mtime"] != mtime:
            try:
                with open(WORDS_PATH, "r", encoding="utf-8") as f:
                    d = json.load(f)
            except (OSError, ValueError):
                return _cache["words"]
            if not isinstance(d, dict):
                return _cache["words"]
            _cache["words"] = d
            _cache["mtime"] = mtime
        return _cache["words"]


def start_lang(saved, accept):
    if saved in LANGS:
        return saved
    first = (accept or "").split(",")[0].split(";")[0].strip().lower()
    return "pt" if first.startswith("pt") else "en"


def table(lang):
    """{key: word} for one language; a key without that language is left out (the page shows [key])."""
    out = {}
    for key, both in load().items():
        if isinstance(both, dict) and lang in both:
            out[key] = both[lang]
    return out


def words_js(lang):
    lang = lang if lang in LANGS else "en"
    return ("window.COS_LANG = %s;\nwindow.COS_WORDS = %s;\n"
            % (json.dumps(lang), json.dumps(table(lang), ensure_ascii=True, sort_keys=True))).encode("ascii")


def _gaps(text, vars, lang=None):
    """{name} gaps filled. A gap holding a coded sentence (Kept or Said, Step 13e round 6: a team check
    built from parts) is said in lang, so an English Said holds English parts all through."""
    def one(m):
        if m.group(1) not in vars:
            return m.group(0)
        v = vars[m.group(1)]
        if lang in LANGS and isinstance(v, (Kept, Said)):
            return w(v.code, lang, **v.vars)
        return str(v)
    return re.sub(r"\{([A-Za-z0-9_]+)\}", one, text)


def w(key, lang, /, **vars):
    # key and lang are positional only, so a gap may be named "key" or "lang" (Step 13 round 6)
    both = load().get(key)
    v = both.get(lang) if isinstance(both, dict) else None
    if isinstance(v, dict):
        v = v.get("one" if vars.get("n") == 1 else "other")
    return _gaps(v, vars, lang) if isinstance(v, str) else "[%s]" % key


# ---------------------------------------------------------------- Step 13e: the server's own words

def server_lang(saved, seen=None):
    if saved in LANGS:
        return saved
    return seen if seen in LANGS else "en"


_speech = threading.local()


class speaking:
    """with speaking(lang): every say() in this thread is in lang; the language before comes back after."""

    def __init__(self, lang):
        self.lang = lang if lang in LANGS else "en"

    def __enter__(self):
        self.before = getattr(_speech, "lang", None)
        _speech.lang = self.lang
        return self.lang

    def __exit__(self, *exc):
        _speech.lang = self.before
        return False


def spoken():
    """The language this thread speaks: the one set by speaking(), else English."""
    lang = getattr(_speech, "lang", None)
    return lang if lang in LANGS else "en"


def say(key, /, **vars):
    return w(key, spoken(), **vars)


def _plain(v):
    """A gap as kept: a number as it is, a coded sentence (Kept, Said) as it is, so it can be said again in
    another language; anything else as its text."""
    if isinstance(v, (Kept, Said)):
        return v
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else str(v)


class Said(str):
    """An error sentence: the English text itself, with its word list key (code) and gaps (vars)."""

    def __new__(cls, key, /, **vars):
        vars = {k: _plain(v) for k, v in vars.items()}
        s = super().__new__(cls, w(key, "en", **vars))
        s.code = key
        s.vars = vars
        return s


class Kept(str):
    """A word kept in memory (a status note, a last error, an exception's sentence): the text of say(), in
    the language spoken when it was made, with its key (code) and gaps (vars), so now() says it again in
    the language of the moment."""

    def __new__(cls, key, /, **vars):
        vars = {k: _plain(v) for k, v in vars.items()}
        s = super().__new__(cls, say(key, **vars))
        s.code = key
        s.vars = vars
        return s


def now(s):
    """A kept word (Kept or Said) said again in the language this thread speaks; any other value as it is."""
    if isinstance(s, (Kept, Said)):
        return w(s.code, spoken(), **s.vars)
    return s


def text_of(exc):
    """An exception's sentence as raised: a Said or a Kept keeps its code (str(exc) would drop it)."""
    first = exc.args[0] if getattr(exc, "args", None) else None
    return first if isinstance(first, (Said, Kept)) else str(exc)


def coded(reply):
    """A reply dict with "code" and "vars" added when its "error" is a Said (the page words it by code)."""
    if isinstance(reply, dict) and isinstance(reply.get("error"), Said) and "code" not in reply:
        err = reply["error"]
        return dict(reply, code=err.code, vars=err.vars)
    return reply


# The date forms of page/lang.js: English as the board's British forms, Portuguese without the dots.
_WD = {"en": ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"),
       "pt": ("seg", "ter", "qua", "qui", "sex", "sáb", "dom")}
_MON = {"en": ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"),
        "pt": ("jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez")}


def _lang(lang):
    return lang if lang in LANGS else "en"


def weekday(d, lang):
    """ "Wed" / "qua"."""
    return _WD[_lang(lang)][d.weekday()]


def day_month(d, lang):
    """ "25 Nov" / "25 nov"."""
    return "%d %s" % (d.day, _MON[_lang(lang)][d.month - 1])


def day_short(d, lang):
    """ "Wed 25 Nov" / "qua 25 nov"."""
    return "%s %s" % (weekday(d, lang), day_month(d, lang))


def stamp(t, lang):
    """ "25/11/2026, 14:05:09" in both languages, as lang.js writes it."""
    return t.strftime("%d/%m/%Y, %H:%M:%S")


# An element marked data-w: its start tag, an optional icon (svg) and then its text up to the next tag.
_TEXT = re.compile(r'(<[a-z0-9]+\b[^>]*\sdata-w="([A-Za-z0-9_.]+)"[^>]*>(?:<svg\b[^>]*>.*?</svg>)?)([^<]*)(?=<)', re.S)
_LABEL_TAG = re.compile(r'<[a-z0-9]+\b[^>]*\sdata-w-label="([A-Za-z0-9_.]+)"[^>]*>')
_ATTR = re.compile(r'\s(aria-label|title)="[^"]*"')


def fill_page(body, lang):
    """index.html (bytes) with every data-w text and data-w-label label in lang; <html lang> too."""
    words = table(lang)
    text = body.decode("utf-8")

    def word(key):
        v = words.get(key)
        return v if isinstance(v, str) else "[%s]" % key

    text = _TEXT.sub(lambda m: m.group(1) + html.escape(word(m.group(2)), quote=False), text)

    def label(m):
        value = html.escape(word(m.group(1)), quote=True).replace("&#x27;", "'")
        return _ATTR.sub(lambda a: ' %s="%s"' % (a.group(1), value), m.group(0))

    text = _LABEL_TAG.sub(label, text)
    text = text.replace('<html lang="en">', html_tag(lang), 1)
    return text.encode("utf-8")


def html_tag(lang, theme=None):
    """The page's <html> start tag: its language, and a saved theme when there is one."""
    extra = ' data-theme="%s"' % theme if theme else ""
    return '<html lang="%s"%s>' % (HTML_LANG.get(lang, "en"), extra)
