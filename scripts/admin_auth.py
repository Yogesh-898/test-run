"""Admin authentication, entirely server-side.

  * Admin accounts come from server configuration (never from the browser, never hard-coded). Each account has a password
    hash and exactly one role (proprietor, employee or marketing):
      - environment variable PUMP_ADMIN_USERS   = {"name": {"hash": "pbkdf2_sha256$...", "role": "employee"}}   (JSON)
      - or PUMP_ADMIN_USERS_FILE = path of such a JSON file
      - or the [admin_users.NAME] tables (hash, role) of .streamlit/secrets.toml
    Create entries with:  python scripts/admin_tool.py add-user NAME ROLE
    An account without a valid role (including an old entry that is only a hash) has no access at all.
    With no usable accounts configured, admin sign-in is switched off.
  * Passwords are stored only as salted PBKDF2-HMAC-SHA256 hashes and compared in constant time.
  * Repeated failures lock the account name for a while.
  * A signed-in admin is an opaque random token held in server memory (idle and absolute time-outs). The browser only
    ever holds Streamlit's own session; there is no cookie, URL or form field that grants admin rights.
  * require(token, action) is called by every admin action. It raises PermissionError unless the token is a live admin session AND
    the account still has, in the server configuration right now, a role that is allowed to do that action."""
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
from collections.abc import Mapping

import admin_store as store

ITERATIONS = 600_000                     # PBKDF2-HMAC-SHA256 work factor (OWASP guidance)
SESSION_IDLE = 30 * 60                   # seconds without activity
SESSION_MAX = 8 * 60 * 60                # seconds since sign-in
MAX_FAILS = 5                            # failures inside WINDOW lock the account name for LOCK_FOR
WINDOW = 15 * 60
LOCK_FOR = 15 * 60
FAIL_DELAY = 0.5                         # seconds added to every failed attempt
MIN_PASSWORD = 12
ROLES = ("proprietor", "employee", "marketing")
PERMISSIONS = {                          # action -> roles allowed to do it (checked server-side by require())
    "override": frozenset(ROLES),        # change the displayed values of a pump
    "view": frozenset(ROLES),            # see the stored overrides and the audit log
}
NOT_CONFIGURED = "Admin access is not configured on this server."
LOCKED = "Too many failed attempts. Try again later."
INVALID = "Invalid username or password."

_HASH_RE = re.compile(r"^pbkdf2_sha256\$(\d{1,8})\$([A-Za-z0-9_\-=]+)\$([A-Za-z0-9_\-=]+)$")
_NAME_RE = re.compile(r"^[A-Za-z0-9._@-]{1,64}$")


def _now():
    return time.time()


def _b64(b):
    return base64.urlsafe_b64encode(b).decode("ascii")


def _unb64(s):
    return base64.urlsafe_b64decode(s.encode("ascii"))


def hash_password(password, iterations=ITERATIONS):
    salt = os.urandom(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return f"pbkdf2_sha256${iterations}${_b64(salt)}${_b64(dk)}"


def verify_password(password, stored):
    m = _HASH_RE.match(stored or "")
    if not m or not isinstance(password, str):
        return False
    iters, salt, want = int(m.group(1)), m.group(2), m.group(3)
    if iters < 1:
        return False
    try:
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), _unb64(salt), iters)
        return hmac.compare_digest(_b64(dk), want)
    except (ValueError, TypeError):
        return False


_DUMMY = []


def _dummy_hash():
    """Hash checked when the user name is unknown, so a wrong name and a wrong password take equally long."""
    if not _DUMMY:
        _DUMMY.append(hash_password(secrets.token_urlsafe(16)))
    return _DUMMY[0]


def normalise(name):
    return (name or "").strip().lower()[:64]


_EXTRA = []                                            # accounts from st.secrets, registered by the app on every run


def configure(extra):
    """Register the accounts held in the app's secrets (server-side configuration) so every check can see them."""
    _EXTRA[:] = [dict(extra)] if isinstance(extra, Mapping) else []


def _account(value):
    """{"hash", "role"} for a well-formed configuration entry, else None. No valid role = no account."""
    if not isinstance(value, Mapping):
        return None
    stored, role = value.get("hash"), value.get("role")
    role = role.strip().lower() if isinstance(role, str) else None
    if isinstance(stored, str) and _HASH_RE.match(stored) and role in ROLES:
        return {"hash": stored, "role": role}
    return None


def load_admins(extra=None):
    """{lower-case name: {"hash", "role"}} from the server configuration. Entries that are malformed or have no valid role are ignored."""
    merged = {}
    sources = []
    if isinstance(extra, Mapping):
        sources.append(dict(extra))
    elif extra is None and _EXTRA:
        sources.append(_EXTRA[0])
    path = os.environ.get("PUMP_ADMIN_USERS_FILE")
    if path:
        try:
            with open(path, encoding="utf-8") as f:
                sources.append(json.load(f))
        except (OSError, ValueError):
            pass
    raw = os.environ.get("PUMP_ADMIN_USERS")
    if raw:
        try:
            sources.append(json.loads(raw))
        except ValueError:
            pass
    for src in sources:                                    # later sources (environment) win
        if isinstance(src, dict):
            for name, value in src.items():
                acct = _account(value)
                if isinstance(name, str) and _NAME_RE.match(name.strip()) and acct:
                    merged[name.strip().lower()] = acct
    return merged


def is_configured(extra=None):
    return bool(load_admins(extra))


# --------------------------------------------------------------------------- lock-out after repeated failures
THROTTLE_FILE = "admin_login_attempts.json"


def _locked_until(name):
    entry = store.read_json(THROTTLE_FILE, {}).get(name)
    return entry.get("locked_until", 0) if entry else 0


def _register_failure(name):
    with store.locked("throttle"):
        data, now = store.read_json(THROTTLE_FILE, {}), _now()
        for k in [k for k, v in data.items() if now - v.get("last", 0) > WINDOW and v.get("locked_until", 0) < now]:
            del data[k]                                    # forget old entries so the file stays small
        e = data.setdefault(name, {"fails": [], "locked_until": 0, "last": now})
        e["fails"] = [t for t in e["fails"] if now - t <= WINDOW] + [now]
        e["last"] = now
        if len(e["fails"]) >= MAX_FAILS:
            e["locked_until"] = now + LOCK_FOR
        if len(data) > 1000:                               # bound the file even under a flood of made-up names
            for k in sorted(data, key=lambda k: data[k].get("last", 0))[:len(data) - 1000]:
                del data[k]
        store.write_json(THROTTLE_FILE, data)


def _clear_failures(name):
    with store.locked("throttle"):
        data = store.read_json(THROTTLE_FILE, {})
        if name in data:
            del data[name]
            store.write_json(THROTTLE_FILE, data)


# --------------------------------------------------------------------------- sessions (server memory only)
_SESSIONS = {}
_SLOCK = threading.Lock()


def _sid(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_session(user):
    token = secrets.token_urlsafe(32)
    now = _now()
    with _SLOCK:
        _SESSIONS[_sid(token)] = {"user": user, "created": now, "last": now}
    return token


def session_user(token):
    """The admin name for a live session token, else None (and the session is dropped if it has timed out)."""
    if not token or not isinstance(token, str):
        return None
    now, expired, revoked = _now(), None, None
    with _SLOCK:
        s = _SESSIONS.get(_sid(token))
        if not s:
            return None
        if now - s["last"] > SESSION_IDLE or now - s["created"] > SESSION_MAX:
            expired = _SESSIONS.pop(_sid(token))["user"]
        elif s["user"] not in load_admins():               # account or role removed from the configuration: no access
            revoked = _SESSIONS.pop(_sid(token))["user"]
        else:
            s["last"] = now
            return s["user"]
    if expired:
        store.audit("session_expired", expired)
    else:
        store.audit("session_revoked", revoked, reason="account or role no longer configured")
    return None


def role_of(token):
    """The role of the signed-in account as configured right now, else None."""
    user = session_user(token)
    return load_admins()[user]["role"] if user else None


def logout(token):
    with _SLOCK:
        s = _SESSIONS.pop(_sid(token), None) if isinstance(token, str) else None
    if s:
        store.audit("logout", s["user"])


def require(token, action="override"):
    """Every admin action starts here. Returns the admin name, or raises PermissionError when there is no live admin session or the
    account's role (read from the server configuration at this moment) may not do `action`."""
    user = session_user(token)
    if not user:
        store.audit("access_denied", None, reason="no valid admin session", action=action)
        raise PermissionError("Admin sign-in required.")
    role = load_admins().get(user, {}).get("role")
    if role not in PERMISSIONS.get(action, ()):
        store.audit("access_denied", user, reason="role not allowed", role=role, action=action)
        raise PermissionError("Your role is not allowed to do this.")
    return user


def login(username, password, extra=None):
    """(token, None) on success, else (None, message to show). Wrong name and wrong password give the same message."""
    users = load_admins(extra)
    if not users:
        return None, NOT_CONFIGURED
    name = normalise(username)
    if _locked_until(name) > _now():
        store.audit("login_blocked", None, username=name)
        return None, LOCKED
    acct = users.get(name)
    stored = acct["hash"] if acct else None
    ok = verify_password(password or "", stored or _dummy_hash()) and stored is not None
    if not ok:
        _register_failure(name)
        store.audit("login_failed", None, username=name)
        time.sleep(FAIL_DELAY)
        return None, LOCKED if _locked_until(name) > _now() else INVALID
    _clear_failures(name)
    token = create_session(name)
    store.audit("login", name, role=acct["role"])
    return token, None
