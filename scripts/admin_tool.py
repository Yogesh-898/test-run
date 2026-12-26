#!/usr/bin/env python3
"""Administrator tool (run on the server, never from the app).

  python scripts/admin_tool.py add-user NAME ROLE ask for a password (hidden), print the configuration entry for NAME
                                                  ROLE is one of: proprietor, employee, marketing (no role = no access)
  python scripts/admin_tool.py audit [N]          print the last N audit records (default 50) and check the log's hash chain
  python scripts/admin_tool.py verify-audit       check the audit log's hash chain only (exit code 1 if it was altered)

Where the printed entry goes (the app reads these on the server; none of them is ever sent to a browser):
  * environment variable PUMP_ADMIN_USERS  = {"alice": {"hash": "pbkdf2_sha256$...", "role": "employee"}}
  * or a JSON file named by PUMP_ADMIN_USERS_FILE
  * or a table in .streamlit/secrets.toml          [admin_users.alice]  hash = "pbkdf2_sha256$..."  role = "employee"
"""
import getpass
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import admin_auth  # noqa: E402
import admin_store  # noqa: E402


def add_user(name, role):
    name = admin_auth.normalise(name)
    if not admin_auth._NAME_RE.match(name):
        sys.exit("User name: 1-64 letters, digits and . _ @ - only.")
    role = (role or "").strip().lower()
    if role not in admin_auth.ROLES:
        sys.exit("Role must be one of: " + ", ".join(admin_auth.ROLES) + ".")
    pw = getpass.getpass("Password (at least %d characters): " % admin_auth.MIN_PASSWORD)
    if len(pw) < admin_auth.MIN_PASSWORD:
        sys.exit(f"Password must have at least {admin_auth.MIN_PASSWORD} characters.")
    if getpass.getpass("Repeat password: ") != pw:
        sys.exit("The passwords do not match.")
    stored = admin_auth.hash_password(pw)
    print("\nEnvironment variable (JSON, merge with existing admins):")
    print(f"  PUMP_ADMIN_USERS='{json.dumps({name: {'hash': stored, 'role': role}})}'")
    print("\nOr in .streamlit/secrets.toml:")
    print(f'  [admin_users."{name}"]\n  hash = "{stored}"\n  role = "{role}"')


def show_audit(n):
    ok, count, msg = admin_store.verify_audit()
    print(f"{count} records · chain {msg}")
    for r in reversed(admin_store.read_audit(n)):
        print(f"#{r['seq']:>4}  {r['ts']}  {r['admin'] or '-':<12} {r['event']:<18} {json.dumps(r['details'], ensure_ascii=False)}")
    return ok


def main(argv):
    cmd = argv[1] if len(argv) > 1 else ""
    if cmd == "add-user" and len(argv) == 4:
        add_user(argv[2], argv[3])
    elif cmd == "audit":
        sys.exit(0 if show_audit(int(argv[2]) if len(argv) > 2 else 50) else 1)
    elif cmd == "verify-audit":
        ok, count, msg = admin_store.verify_audit()
        print(f"{count} records · chain {msg}")
        sys.exit(0 if ok else 1)
    else:
        print(__doc__)
        sys.exit(2)


if __name__ == "__main__":
    main(sys.argv)
