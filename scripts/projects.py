"""Project names. One project per name, ignoring case, spaces, hyphens and underscores; the first spelling is kept (Supabase table "projects", or projects.jsonl when no
keys are set). Callers must show names() to signed-in roles only."""
import json
import os
import re
import unicodedata

import admin_store as store

LOG_FILE = "projects.jsonl"
MAX_LENGTH = 100
TAKEN = "Project name already exists. Please change the name."
IGNORED = re.compile(r"[\s_\-\u2010-\u2015\u2212]+")     # spaces, underscores, hyphens and dashes


def clean(name):
    """The name as stored: single spaces, at most MAX_LENGTH characters; "" when there is none."""
    return " ".join(unicodedata.normalize("NFC", str(name or "")).split())[:MAX_LENGTH].strip()


def key(name):
    return clean(name).casefold()


def match_key(name):
    """What makes two names the same project; "" for a name with nothing else in it."""
    return IGNORED.sub("", key(name))


def names():
    rows = store.read_rows("projects", LOG_FILE, "name_key.asc")
    return sorted((r["name"] for r in rows), key=str.casefold)


@store._shown
def create(name, user, role):
    """Save a new project in one step. False when the name is already taken (also by someone else just now)."""
    if not match_key(name):
        raise ValueError("A project name is required.")
    row = {"name_key": key(name), "name": clean(name), "created_by": user or "visitor", "role": role or "visitor",
           "created_at": store.utc_now()}
    if store._remote():                                  # the database's unique index answers 409 for a duplicate
        return store._request("POST", "projects", body=row, prefer="return=minimal", conflict_ok=True) is not None
    with store._file_lock(LOG_FILE):
        if any(match_key(r.get("name")) == match_key(name) for r in store._file_rows(LOG_FILE)):
            return False
        path = store._path(LOG_FILE, create=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, sort_keys=True) + "\n")
        os.chmod(path, 0o600)
    return True


def ensure(name, user, role):
    """Create the project if it is new; return its stored name (the first spelling)."""
    if create(name, user, role):
        return clean(name)
    return next((n for n in names() if match_key(n) == match_key(name)), clean(name))
