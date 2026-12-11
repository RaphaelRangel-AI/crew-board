"""The code version: a short hash of the server, hook and page files. The launcher compares
it with the running server's /api/version, so an older server is not reused after an
update. COS_VERSION_OVERRIDE (tests only) makes a server pretend to be another version."""

import hashlib
import os

from . import config

_FILES = None


def code_version():
    override = os.environ.get("COS_VERSION_OVERRIDE")
    if override:
        return override
    h = hashlib.sha1()
    root = config.ROOT
    paths = sorted(list((root / "server").glob("*.py")) + list((root / "page").glob("*"))
                   + [root / "hooks" / "cos_hook.py"])
    for p in paths:
        if p.is_file():
            h.update(p.relative_to(root).as_posix().encode("utf-8"))
            h.update(p.read_bytes())
    return h.hexdigest()[:12]
