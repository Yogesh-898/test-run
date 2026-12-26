"""Server-side storage for the admin feature: the data folder, file locking, atomic JSON files and the audit log.

Everything stays on the server. With SUPABASE_URL and SUPABASE_SERVICE_KEY (environment or st.secrets) it lives in
Supabase (tables: supabase.sql); a failing Supabase is an error, never a fall back to files. With neither set it lives in
PUMP_ADMIN_DATA_DIR (default: <repository>/admin_data, kept out of version control).

The audit log is append-only JSON lines. Every record carries the hash of the record before it, so an edited, removed or
re-ordered line is detected by verify_audit() (tamper-evident; the log is not a substitute for protecting the folder)."""
import base64
import contextlib
import functools
import hashlib
import json
import os
import tempfile
import threading
import time
import uuid
from datetime import datetime, timezone

import requests

try:                                   # POSIX file locks (the app runs on Linux); other systems fall back to the thread lock
    import fcntl
except ImportError:                    # pragma: no cover
    fcntl = None

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
GENESIS = "0" * 64
_TLOCK = threading.RLock()


def data_dir(create=False):
    d = os.environ.get("PUMP_ADMIN_DATA_DIR") or os.path.join(ROOT, "admin_data")
    if create:
        os.makedirs(d, mode=0o700, exist_ok=True)
    return d


def _path(name, create=False):
    return os.path.join(data_dir(create), name)


def utc_now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# --------------------------------------------------------------------------- Supabase
TIMEOUT = 10                # seconds per request
LEASE_SECONDS = 30          # a lock left behind by a stopped app expires after this
LOCK_WAIT = 15
AUDIT_TRIES = 50
PAGE = 1000
_SEEN = threading.local()   # row versions read by this thread


class StoreError(RuntimeError):
    """The shared storage is misconfigured or did not do what was asked."""


def _show(err):
    """Inside the app: show the message and stop the page. Elsewhere (tools, tests): raise."""
    try:
        import streamlit as st
        from streamlit.runtime.scriptrunner import get_script_run_ctx
        in_app = get_script_run_ctx(suppress_warning=True) is not None
    except ImportError:
        in_app = False
    if in_app:
        st.error(f"Storage error: {err}")
        st.stop()
    raise err


def _shown(fn):
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except StoreError as e:
            _show(e)
    return wrapper


def _setting(name):
    if os.environ.get(name):
        return os.environ[name].strip()
    try:
        import streamlit as st
    except ImportError:
        return ""
    try:
        value = st.secrets.get(name, "")
        return value.strip() if isinstance(value, str) else ""
    except FileNotFoundError as e:                      # no secrets file; a broken one must not mean "use local files"
        if "pars" in str(e).lower():
            raise StoreError("the secrets file cannot be read") from None
        return ""
    except Exception:
        raise StoreError("the secrets file cannot be read") from None


def _public_key(key):
    if key.startswith("sb_publishable_"):
        return True
    try:
        part = key.split(".")[1]
        return json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))).get("role") == "anon"
    except (IndexError, ValueError, AttributeError):
        return False


def _remote():
    """(url, key) when Supabase is configured, None when it is not at all."""
    url = _setting("SUPABASE_URL")
    key = _setting("SUPABASE_SERVICE_KEY") or _setting("SUPABASE_KEY")
    if not url and not key:
        return None
    if not url or not key:
        raise StoreError("set both SUPABASE_URL and SUPABASE_SERVICE_KEY")
    if _public_key(key):
        raise StoreError("the Supabase key is a public key; use the secret (service_role) key")
    return url.rstrip("/"), key


def _request(method, path, params=None, body=None, prefer=None, conflict_ok=False):
    """One REST call. Returns the decoded reply, or None for an accepted conflict (HTTP 409)."""
    url, key = _remote()
    headers = {"apikey": key}
    if key.startswith("eyJ"):                           # legacy JWT keys also go in Authorization
        headers["Authorization"] = f"Bearer {key}"
    if prefer:
        headers["Prefer"] = prefer
    try:
        r = requests.request(method, f"{url}/rest/v1/{path}", params=params, json=body, headers=headers, timeout=TIMEOUT)
        if r.status_code == 409 and conflict_ok:
            return None
        if not 200 <= r.status_code < 300:
            raise StoreError(f"Supabase refused {path} (HTTP {r.status_code})")
        return r.json() if r.content else []
    except (requests.RequestException, ValueError):
        raise StoreError(f"Supabase could not be reached or gave a bad reply ({path})") from None


@contextlib.contextmanager
def _lease(name):
    owner, end = uuid.uuid4().hex, time.monotonic() + LOCK_WAIT
    try:
        while _request("POST", "rpc/acquire_lock", body={"p_name": name, "p_owner": owner,
                                                         "p_seconds": LEASE_SECONDS}) is not True:
            if time.monotonic() > end:
                raise StoreError("the data is busy; please try again")
            time.sleep(0.2)
    except StoreError as e:
        _show(e)
    try:
        yield
    finally:
        with contextlib.suppress(StoreError):           # it expires by itself
            _request("DELETE", "locks", params={"name": f"eq.{name}", "owner": f"eq.{owner}"})


@contextlib.contextmanager
def _file_lock(name):
    with _TLOCK:
        fd = os.open(_path(name + ".lock", create=True), os.O_CREAT | os.O_RDWR, 0o600)
        try:
            if fcntl:
                fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            try:
                if fcntl:
                    fcntl.flock(fd, fcntl.LOCK_UN)
            finally:
                os.close(fd)


@contextlib.contextmanager
def locked(name):
    """Exclusive lock for one data item (across threads and processes; with Supabase, across servers)."""
    try:
        remote = _remote()
    except StoreError as e:
        _show(e)
    with (_lease(name) if remote else _file_lock(name)):
        yield


@_shown
def read_json(name, default):
    if _remote():
        rows = _request("GET", "app_state", params={"name": f"eq.{name}", "select": "data,version"})
        _SEEN.__dict__[name] = rows[0]["version"] if rows else 0
        return rows[0]["data"] if rows else default
    try:
        with open(_path(name), encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return default


@_shown
def write_json(name, obj):
    """Atomic replace, so a reader never sees a half-written file. Owner read/write only.
    With Supabase: refused if the item changed since this thread read it."""
    if _remote():
        if name not in _SEEN.__dict__:
            read_json(name, None)
        version = _SEEN.__dict__.pop(name)
        if version:
            done = _request("PATCH", "app_state", params={"name": f"eq.{name}", "version": f"eq.{version}"},
                            body={"data": obj, "version": version + 1}, prefer="return=representation")
        else:
            done = _request("POST", "app_state", body={"name": name, "data": obj, "version": 1},
                            prefer="return=representation", conflict_ok=True)
        if not done:
            raise StoreError("someone else changed this data meanwhile; nothing was saved, please try again")
        return
    d = data_dir(create=True)
    fd, tmp = tempfile.mkstemp(dir=d, prefix=name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(obj, f, indent=2, sort_keys=True)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, _path(name))
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


@_shown
def append_row(table, local_file, row):
    """Add one row to a Supabase table, or one JSON line to a local file when no keys are set."""
    if _remote():
        _request("POST", table, body=row, prefer="return=minimal")
        return
    with _file_lock(local_file):
        path = _path(local_file, create=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, sort_keys=True) + "\n")
        os.chmod(path, 0o600)


def _file_rows(local_file):
    try:
        with open(_path(local_file), encoding="utf-8") as f:
            lines = f.read().splitlines()
    except FileNotFoundError:
        return []
    rows = []
    for line in lines:
        try:
            rows.append(json.loads(line))
        except ValueError:                              # a damaged line must not hide the rest
            continue
    return rows


@_shown
def read_rows(table, local_file, order):
    """Every row of a Supabase table (sorted by `order`), or of the local file when no keys are set."""
    if not _remote():
        return _file_rows(local_file)
    out = []
    while True:                                         # until empty: the server may cap a page
        rows = _request("GET", table, params={"select": "*", "order": order, "offset": len(out), "limit": PAGE})
        if not rows:
            return out
        out += rows


@_shown
def insert_unique(table, local_file, key_field, row):
    """Store `row` unless one with the same `key_field` exists; return the stored row."""
    key = row[key_field]
    if _remote():
        query = {"select": "*", key_field: f"eq.{key}"}
        found = _request("GET", table, params=query)
        if not found:
            _request("POST", table, body=row, prefer="return=minimal", conflict_ok=True)
            found = _request("GET", table, params=query)    # ours, or the one another user just made
        if not found:
            raise StoreError(f"the new row in {table} could not be read back")
        return found[0]
    with _file_lock(local_file):
        for old in _file_rows(local_file):
            if old.get(key_field) == key:
                return old
        path = _path(local_file, create=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, sort_keys=True) + "\n")
        os.chmod(path, 0o600)
    return row


# --------------------------------------------------------------------------- audit log
AUDIT_FILE = "admin_audit.jsonl"


def _clean(v, depth=0):
    """JSON-safe, bounded copy of a value for the log."""
    if isinstance(v, str):
        return v[:500]
    if isinstance(v, bool) or v is None or isinstance(v, (int, float)):
        return v
    if depth < 4 and isinstance(v, dict):
        return {str(k)[:80]: _clean(x, depth + 1) for k, x in list(v.items())[:60]}
    if depth < 4 and isinstance(v, (list, tuple)):
        return [_clean(x, depth + 1) for x in list(v)[:60]]
    return str(v)[:500]


def _digest(rec):
    body = {k: rec[k] for k in ("seq", "ts", "event", "admin", "details", "prev")}
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def _lines():
    if _remote():
        out = []
        while True:                                     # until empty: the server may cap a page below PAGE
            rows = _request("GET", "audit_log",
                            params={"select": "record", "order": "seq.asc", "offset": len(out), "limit": PAGE})
            if not rows:
                return out
            out += [r["record"] for r in rows]
    try:
        with open(_path(AUDIT_FILE), encoding="utf-8") as f:
            return [ln for ln in f.read().splitlines() if ln.strip()]
    except FileNotFoundError:
        return []


def _record(last, count, event, admin, details):
    """The record that follows `last` (the newest stored line, or None)."""
    prev, seq = GENESIS, 0
    if last is not None:
        try:
            tail = json.loads(last)
            prev, seq = tail["hash"], tail["seq"] + 1
        except (ValueError, KeyError, TypeError):           # damaged tail: keep the chain linked to what is there
            prev, seq = hashlib.sha256(last.encode("utf-8")).hexdigest(), count
    rec = {"seq": seq, "ts": utc_now(), "event": str(event)[:60], "admin": None if admin is None else str(admin)[:64],
           "details": _clean(details), "prev": prev}
    rec["hash"] = _digest(rec)
    return rec


@_shown
def audit(event, admin=None, **details):
    """Append one record (who, what, when) and return it. Never put passwords or tokens in `details`."""
    if _remote():
        # seq is the primary key: if another writer took it, re-read the tail and chain onto theirs
        for attempt in range(AUDIT_TRIES):
            rows = _request("GET", "audit_log", params={"select": "seq,record", "order": "seq.desc", "limit": 1})
            last = rows[0] if rows else None
            rec = _record(last and last["record"], last["seq"] + 1 if last else 0, event, admin, details)
            row = {"seq": rec["seq"], "record": json.dumps(rec, sort_keys=True)}   # text, so the hashed bytes survive
            if _request("POST", "audit_log", body=row, conflict_ok=True) is not None:
                return rec
            time.sleep(min(0.01 * attempt, 0.2))
        raise StoreError("the audit log is busy; the event was not recorded")
    with _file_lock("audit"):
        lines = _lines()
        rec = _record(lines[-1] if lines else None, len(lines), event, admin, details)
        path = _path(AUDIT_FILE, create=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, sort_keys=True) + "\n")
            f.flush()
            os.fsync(f.fileno())
        os.chmod(path, 0o600)
    return rec


@_shown
def read_audit(limit=None):
    """Records, newest first."""
    out = []
    for ln in _lines():
        try:
            out.append(json.loads(ln))
        except ValueError:
            out.append({"seq": None, "ts": "", "event": "unreadable line", "admin": None, "details": {}})
    out.reverse()
    return out[:limit] if limit else out


@_shown
def verify_audit():
    """(ok, number of records, message). Walks the whole chain."""
    prev, n = GENESIS, 0
    for i, ln in enumerate(_lines()):
        try:
            rec = json.loads(ln)
            if rec["seq"] != i or rec["prev"] != prev or rec["hash"] != _digest(rec):
                return False, n, f"record {i} does not match the chain"
            prev = rec["hash"]
        except (ValueError, KeyError, TypeError):
            return False, n, f"record {i} is damaged"
        n += 1
    return True, n, "intact"
