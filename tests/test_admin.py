"""Admin access: authentication, permissions, overrides, audit log, and how they show in the app and the PDF."""
import io
import json
import os
import re
import stat
import tempfile
import unittest

import pdfplumber
from helpers import HAVE_POPPLER, SCRIPTS

import admin_auth
import admin_overrides as ov
import admin_store as store
import pdf_export
import projects
from test_app_smoke import run_page
from test_pdf_export import pages, three

PW = "correct horse battery"
HASH = admin_auth.hash_password(PW, iterations=1000)
OTHER = admin_auth.hash_password("another long password", iterations=1000)


def accounts(**roles):
    """Server configuration for the given {name: role}; alice and bob use PW and OTHER's password."""
    return json.dumps({n: {"hash": HASH if n != "bob" else OTHER, "role": r} for n, r in roles.items()})


class AdminCase(unittest.TestCase):
    """Fresh data folder, no sessions, no delay, one configured admin (alice)."""

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="admin_t_")
        os.environ["PUMP_ADMIN_DATA_DIR"] = self.dir
        os.environ["PUMP_ADMIN_USERS"] = accounts(Alice="proprietor", bob="marketing")
        admin_auth._SESSIONS.clear()
        admin_auth.configure(None)
        self.clock = [1_000_000.0]
        self._now, admin_auth._now = admin_auth._now, lambda: self.clock[0]
        self._delay, admin_auth.FAIL_DELAY = admin_auth.FAIL_DELAY, 0

    def tearDown(self):
        admin_auth._now = self._now
        admin_auth.FAIL_DELAY = self._delay
        os.environ.pop("PUMP_ADMIN_USERS", None)
        admin_auth._SESSIONS.clear()
        admin_auth.configure(None)

    def sign_in(self, name="alice", pw=PW):
        token, err = admin_auth.login(name, pw)
        self.assertIsNone(err)
        return token


class Passwords(AdminCase):
    def test_hash_is_salted_and_verifies(self):
        self.assertNotEqual(admin_auth.hash_password(PW, 1000), admin_auth.hash_password(PW, 1000))
        self.assertTrue(admin_auth.verify_password(PW, HASH))
        self.assertFalse(admin_auth.verify_password(PW + "x", HASH))
        self.assertNotIn(PW, HASH)

    def test_malformed_hashes_never_verify(self):
        for bad in (None, "", "plain", PW, "pbkdf2_sha256$x$y$z", "pbkdf2_sha256$0$AA==$AA=="):
            self.assertFalse(admin_auth.verify_password(PW, bad))

    def test_only_valid_entries_are_loaded_and_names_are_case_insensitive(self):
        good = {"hash": HASH, "role": "employee"}
        os.environ["PUMP_ADMIN_USERS"] = json.dumps({"Alice": good, "bad name!": good, "carol": {"hash": "not-a-hash", "role": "employee"},
                                                     "dave": 5})
        self.assertEqual(admin_auth.load_admins(), {"alice": good})

    def test_without_configured_admins_sign_in_is_off(self):
        os.environ.pop("PUMP_ADMIN_USERS")
        self.assertEqual(admin_auth.login("alice", PW), (None, admin_auth.NOT_CONFIGURED))
        os.environ["PUMP_ADMIN_USERS"] = "{broken json"
        self.assertFalse(admin_auth.is_configured())


class Login(AdminCase):
    def test_success_and_same_message_for_wrong_name_and_wrong_password(self):
        self.assertTrue(self.sign_in("ALICE "))
        self.assertEqual(admin_auth.login("alice", "nope")[1], admin_auth.INVALID)
        self.assertEqual(admin_auth.login("nobody", PW)[1], admin_auth.INVALID)

    def test_lock_out_after_repeated_failures_then_unlocks(self):
        for _ in range(admin_auth.MAX_FAILS):
            admin_auth.login("alice", "wrong")
        self.assertEqual(admin_auth.login("alice", PW), (None, admin_auth.LOCKED))     # even the right password is refused
        self.assertEqual(admin_auth.login("bob", "another long password")[1], None)    # other accounts are not affected
        self.clock[0] += admin_auth.LOCK_FOR + 1
        self.assertIsNone(admin_auth.login("alice", PW)[1])

    def test_success_clears_earlier_failures(self):
        for _ in range(admin_auth.MAX_FAILS - 1):
            admin_auth.login("alice", "wrong")
        self.sign_in()
        for _ in range(admin_auth.MAX_FAILS - 1):
            admin_auth.login("alice", "wrong")
        self.assertIsNone(admin_auth.login("alice", PW)[1])

    def test_attempts_are_audited_without_passwords(self):
        admin_auth.login("alice", "SECRET-wrong-pw")
        self.sign_in()
        raw = open(os.path.join(self.dir, store.AUDIT_FILE)).read()
        self.assertNotIn("SECRET-wrong-pw", raw)
        self.assertNotIn(PW, raw)
        self.assertEqual([r["event"] for r in reversed(store.read_audit())], ["login_failed", "login"])


class Roles(AdminCase):
    """Proprietor, employee and marketing; one role per account, set in server configuration only; no role = no access."""

    def test_the_three_roles_are_the_only_ones(self):
        self.assertEqual(admin_auth.ROLES, ("proprietor", "employee", "marketing"))
        self.assertEqual(set(admin_auth.PERMISSIONS["override"]), set(admin_auth.ROLES))        # all three may override values

    def test_every_role_can_sign_in_and_override_values(self):
        os.environ["PUMP_ADMIN_USERS"] = accounts(alice="proprietor", bob="employee", carol="marketing")
        for name, role in (("alice", "proprietor"), ("bob", "employee"), ("carol", "marketing")):
            pw = "another long password" if name == "bob" else PW
            token = self.sign_in(name, pw) if name != "carol" else admin_auth.login("carol", PW)[0]
            self.assertEqual(admin_auth.role_of(token), role)
            rec = ov.save_override(token, f"k-{name}", META, {"final_power_kw": 5.0}, {}, "reason", {})
            self.assertEqual(rec["updated_by"], name)
            ov.remove_override(token, f"k-{name}", "undo")

    def test_an_account_without_a_valid_role_has_no_access_at_all(self):
        os.environ["PUMP_ADMIN_USERS"] = json.dumps({
            "legacy": HASH,                                                   # the old format: a bare hash
            "norole": {"hash": HASH},
            "empty": {"hash": HASH, "role": ""},
            "boss": {"hash": HASH, "role": "owner"},
            "none": {"hash": HASH, "role": None},
            "num": {"hash": HASH, "role": 5},
            "listed": {"hash": HASH, "role": ["employee"]},
            "ok": {"hash": HASH, "role": " Employee "}})
        self.assertEqual(list(admin_auth.load_admins()), ["ok"])
        self.assertEqual(admin_auth.load_admins()["ok"]["role"], "employee")
        for name in ("legacy", "norole", "empty", "boss", "none", "num", "listed"):
            self.assertEqual(admin_auth.login(name, PW), (None, admin_auth.INVALID), name)    # the right password does not help
        self.assertIsNone(admin_auth.login("ok", PW)[1])

    def test_only_roleless_accounts_means_sign_in_is_off(self):
        os.environ["PUMP_ADMIN_USERS"] = json.dumps({"legacy": HASH, "x": {"hash": HASH, "role": "root"}})
        self.assertFalse(admin_auth.is_configured())
        self.assertEqual(admin_auth.login("legacy", PW), (None, admin_auth.NOT_CONFIGURED))

    def test_the_role_comes_from_the_server_never_from_the_caller(self):
        token = self.sign_in("bob", "another long password")                  # bob is configured as marketing
        self.assertEqual(admin_auth.role_of(token), "marketing")
        for forged in ({"user": "bob", "role": "proprietor"}, "proprietor", "bob:proprietor"):
            with self.assertRaises(PermissionError):
                admin_auth.require(forged)

    def test_login_audit_records_the_role(self):
        self.sign_in()
        rec = [r for r in store.read_audit() if r["event"] == "login"][-1]
        self.assertEqual((rec["admin"], rec["details"]["role"]), ("alice", "proprietor"))

    def test_the_role_is_checked_for_every_action_on_every_call(self):
        os.environ["PUMP_ADMIN_USERS"] = accounts(alice="proprietor", bob="employee")
        t_alice = self.sign_in()
        t_bob = self.sign_in("bob", "another long password")
        ov.save_override(t_alice, KEY, META, {"final_power_kw": 5.0}, {}, "first", {})
        saved = dict(ov.load_overrides())
        real = admin_auth.PERMISSIONS["override"]
        admin_auth.PERMISSIONS["override"] = frozenset({"proprietor"})        # a policy that excludes employees
        try:
            with self.assertRaises(PermissionError):
                ov.save_override(t_bob, KEY, META, {"final_power_kw": 9.0}, {}, "no", {})
            with self.assertRaises(PermissionError):
                ov.remove_override(t_bob, KEY, "no")
            self.assertEqual(ov.load_overrides(), saved)                       # nothing changed
            ov.save_override(t_alice, KEY, META, {"final_power_kw": 6.0}, {}, "still allowed", {})
        finally:
            admin_auth.PERMISSIONS["override"] = real
        denied = [r for r in store.read_audit() if r["event"] == "access_denied"]
        self.assertEqual([(r["admin"], r["details"]["role"], r["details"]["action"]) for r in denied], [("bob", "employee", "override")] * 2)
        ov.save_override(t_bob, KEY, META, {"final_power_kw": 7.0}, {}, "allowed again", {})

    def test_an_unknown_action_is_refused_for_everybody(self):
        t = self.sign_in()
        with self.assertRaises(PermissionError):
            admin_auth.require(t, "delete-everything")

    def test_removing_a_role_or_account_from_the_configuration_ends_access_at_once(self):
        t = self.sign_in()
        os.environ["PUMP_ADMIN_USERS"] = json.dumps({"alice": {"hash": HASH}})            # role removed while signed in
        with self.assertRaises(PermissionError):
            ov.save_override(t, KEY, META, {"final_power_kw": 5.0}, {}, "reason", {})
        self.assertEqual(ov.load_overrides(), {})
        self.assertIsNone(admin_auth.session_user(t))
        self.assertIn("session_revoked", [r["event"] for r in store.read_audit()])
        os.environ["PUMP_ADMIN_USERS"] = accounts(alice="proprietor")                      # restoring it does not revive the session
        with self.assertRaises(PermissionError):
            admin_auth.require(t)

    def test_a_changed_role_takes_effect_on_the_next_action(self):
        t = self.sign_in()
        self.assertEqual(admin_auth.role_of(t), "proprietor")
        os.environ["PUMP_ADMIN_USERS"] = accounts(Alice="marketing")
        self.assertEqual(admin_auth.role_of(t), "marketing")

    def test_accounts_held_in_the_app_secrets_carry_roles_too(self):
        from types import MappingProxyType
        os.environ.pop("PUMP_ADMIN_USERS")
        secrets = MappingProxyType({"dora": MappingProxyType({"hash": HASH, "role": "employee"}),
                                    "ed": MappingProxyType({"hash": HASH})})                   # ed has no role
        admin_auth.configure(secrets)
        self.assertEqual(list(admin_auth.load_admins()), ["dora"])
        token, err = admin_auth.login("dora", PW)
        self.assertIsNone(err)
        self.assertEqual(admin_auth.require(token), "dora")                   # require() sees the same configuration
        self.assertEqual(admin_auth.login("ed", PW), (None, admin_auth.INVALID))
        admin_auth.configure(None)
        with self.assertRaises(PermissionError):
            admin_auth.require(token)                                         # secrets gone: access gone

    def test_the_editor_reports_a_refused_role_and_stores_nothing(self):
        import admin_ui
        t = self.sign_in()
        real = admin_auth.PERMISSIONS["override"]
        admin_auth.PERMISSIONS["override"] = frozenset()
        try:
            ok, msg = admin_ui.submit(t, KEY, META, {"power_graph_kw": 2.0, "efficiency_at_duty_pct": 50, **{k: None for k in ov.FIELD_ORDER}},
                                      10, 40, {"final_power_kw": 5.0}, {}, "reason", "save")
        finally:
            admin_auth.PERMISSIONS["override"] = real
        self.assertFalse(ok)
        self.assertIn("role is not allowed", msg)
        self.assertEqual(ov.load_overrides(), {})


class AdminTool(AdminCase):
    """scripts/admin_tool.py add-user NAME ROLE prints entries that the app accepts."""

    def run_tool(self, *args, password=PW):
        import contextlib
        from unittest import mock
        import admin_tool
        out = io.StringIO()
        with mock.patch("getpass.getpass", return_value=password), contextlib.redirect_stdout(out):
            admin_tool.main(["admin_tool.py", *args])
        return out.getvalue()

    def test_add_user_prints_an_entry_with_the_role_for_every_configuration_route(self):
        import tomllib
        for role in admin_auth.ROLES:
            text = self.run_tool("add-user", "Zed.Smith", role.upper())
            env = json.loads(re.search(r"PUMP_ADMIN_USERS='(.*)'", text).group(1))
            self.assertEqual(env["zed.smith"]["role"], role)
            toml = tomllib.loads(text[text.index("[admin_users"):])
            self.assertEqual(toml["admin_users"]["zed.smith"]["role"], role)
            os.environ["PUMP_ADMIN_USERS"] = json.dumps(env)
            self.assertEqual(admin_auth.load_admins()["zed.smith"]["role"], role)
            self.assertIsNone(admin_auth.login("zed.smith", PW)[1])
            admin_auth.configure(toml["admin_users"])
            os.environ.pop("PUMP_ADMIN_USERS")
            self.assertEqual(admin_auth.load_admins()["zed.smith"]["role"], role)
            admin_auth.configure(None)

    def test_a_role_is_required_and_must_be_one_of_the_three(self):
        for args in (("add-user", "zed"), ("add-user", "zed", "admin"), ("add-user", "zed", ""), ("add-user", "zed", "employee", "x")):
            with self.assertRaises(SystemExit) as cm:
                self.run_tool(*args)
            self.assertNotEqual(cm.exception.code, 0, args)

    def test_the_stored_entry_is_a_hash_never_the_password(self):
        text = self.run_tool("add-user", "zed", "marketing")
        self.assertNotIn(PW, text)
        self.assertIn("pbkdf2_sha256$", text)


class Sessions(AdminCase):
    def test_session_token_grants_access_and_logout_ends_it(self):
        t = self.sign_in()
        self.assertEqual(admin_auth.require(t), "alice")
        admin_auth.logout(t)
        with self.assertRaises(PermissionError):
            admin_auth.require(t)

    def test_forged_or_missing_tokens_are_refused(self):
        self.sign_in()
        for bad in (None, "", "admin", "alice", "x" * 43, 123, {"user": "alice"}):
            with self.assertRaises(PermissionError):
                admin_auth.require(bad)

    def test_idle_and_absolute_timeouts(self):
        t = self.sign_in()
        self.clock[0] += admin_auth.SESSION_IDLE - 5
        self.assertEqual(admin_auth.session_user(t), "alice")                         # activity renews the idle timer
        self.clock[0] += admin_auth.SESSION_IDLE + 5
        self.assertIsNone(admin_auth.session_user(t))
        self.assertIn("session_expired", [r["event"] for r in store.read_audit()])
        t = self.sign_in()
        for _ in range(20):                                                           # active, but past the absolute limit
            self.clock[0] += admin_auth.SESSION_IDLE - 60
            if not admin_auth.session_user(t):
                break
        self.assertIsNone(admin_auth.session_user(t))


class Audit(AdminCase):
    def test_chain_is_intact_and_detects_changes(self):
        for i in range(4):
            store.audit("test", "alice", n=i)
        self.assertEqual(store.verify_audit(), (True, 4, "intact"))
        path = os.path.join(self.dir, store.AUDIT_FILE)
        lines = open(path).read().splitlines()
        open(path, "w").write("\n".join([lines[0], lines[1].replace('"n": 1', '"n": 9').replace('"n":1', '"n":9'), *lines[2:]]) + "\n")
        self.assertFalse(store.verify_audit()[0])                                     # edited record
        open(path, "w").write("\n".join([lines[0], lines[2], lines[3]]) + "\n")
        self.assertFalse(store.verify_audit()[0])                                     # removed record
        open(path, "w").write("\n".join(lines[:3]) + "\n")
        self.assertTrue(store.verify_audit()[0])                                      # a shorter log is still a valid chain

    def test_files_are_private_to_the_owner(self):
        store.audit("test")
        t = self.sign_in()
        ov.save_override(t, "k", META, {"final_power_kw": 5.0}, {}, "because", {})
        for name in (store.AUDIT_FILE, ov.OVERRIDES_FILE):
            self.assertEqual(stat.S_IMODE(os.stat(os.path.join(self.dir, name)).st_mode), 0o600, name)


META = {"project": "Test project", "division": "Division 3", "flow": 10.0, "head": 40.0, "graph": "CE-25-180 @ 2900 rpm"}
KEY = ov.override_key("Division 3", 10.0, 40.0, META["graph"], META["project"])


class Validation(unittest.TestCase):
    def test_accepts_good_values_and_ignores_blanks(self):
        f, p = ov.validate_override({"final_power_kw": 5, "model": " CE-25-180 B ", "rpm": None, "pump_size": ""},
                                    {"power": {"x": 12, "y": None}, "head": {}})
        self.assertEqual(f, {"final_power_kw": 5.0, "model": "CE-25-180 B"})
        self.assertEqual(p, {"power": {"x": 12.0}})

    def test_rejects_bad_numbers(self):
        for k, v in (("final_power_kw", 0), ("final_power_kw", -1), ("rpm", float("nan")), ("rpm", float("inf")),
                     ("efficiency_at_duty_pct", 100.5), ("impeller_mm", "175"), ("rpm", True), ("head_available_m", 1e9)):
            with self.assertRaises(ValueError, msg=(k, v)):
                ov.validate_override({k: v}, {})
        for g, ax, v in (("eff", "y", 101), ("head", "x", -1), ("power", "y", float("nan")), ("nope", "x", 1), ("head", "z", 1)):
            with self.assertRaises(ValueError, msg=(g, ax, v)):
                ov.validate_override({}, {g: {ax: v}})
        with self.assertRaises(ValueError):
            ov.validate_override({"unknown_field": 1}, {})

    def test_text_cannot_carry_markup(self):
        for bad in ("<script>alert(1)</script>", 'a"b', "a&b", "x" * 61, "a<b>", "line\nbreak", "`x`"):
            with self.assertRaises(ValueError, msg=bad):
                ov.validate_override({"model": bad}, {})
        self.assertEqual(ov.validate_override({"pump_size": "32 mm × 25 mm"}, {})[0], {"pump_size": "32 mm × 25 mm"})


class Overrides(AdminCase):
    def test_saving_and_removing_need_a_live_admin_session_and_change_nothing_otherwise(self):
        for bad in (None, "", "forged-token"):
            with self.assertRaises(PermissionError):
                ov.save_override(bad, KEY, META, {"final_power_kw": 5.0}, {}, "reason", {})
            with self.assertRaises(PermissionError):
                ov.remove_override(bad, KEY, "reason")
        self.assertEqual(ov.load_overrides(), {})
        self.assertFalse(os.path.exists(os.path.join(self.dir, ov.OVERRIDES_FILE)))
        self.assertIn("access_denied", [r["event"] for r in store.read_audit()])

    def test_a_signed_out_admin_loses_the_right_immediately(self):
        t = self.sign_in()
        admin_auth.logout(t)
        with self.assertRaises(PermissionError):
            ov.save_override(t, KEY, META, {"final_power_kw": 5.0}, {}, "reason", {})

    def test_create_update_remove_are_stored_and_audited_with_before_and_after(self):
        t = self.sign_in()
        ov.save_override(t, KEY, META, {"final_power_kw": 5.0}, {"power": {"x": 11}}, "customer quote", {"final_power_kw": 4.07})
        self.assertEqual(ov.get_override(KEY)["fields"], {"final_power_kw": 5.0})
        ov.save_override(t, KEY, META, {"final_power_kw": 6.0, "model": "CE-25-180 X"}, {}, "revised", {})
        rec = ov.get_override(KEY)
        self.assertEqual((rec["created_by"], rec["updated_by"], rec["reason"]), ("alice", "alice", "revised"))
        ov.remove_override(t, KEY, "withdrawn")
        self.assertEqual(ov.load_overrides(), {})
        log = list(reversed(store.read_audit()))
        self.assertEqual([r["event"] for r in log][-3:], ["override_created", "override_updated", "override_removed"])
        created, updated, removed = log[-3:]
        self.assertEqual(created["admin"], "alice")
        self.assertEqual(created["details"]["after"]["fields"], {"final_power_kw": 5.0})
        self.assertEqual(created["details"]["calculated"], {"final_power_kw": 4.07})
        self.assertEqual(updated["details"]["before"]["fields"], {"final_power_kw": 5.0})
        self.assertEqual(updated["details"]["after"]["fields"]["final_power_kw"], 6.0)
        self.assertEqual(removed["details"]["before"]["fields"]["final_power_kw"], 6.0)
        self.assertEqual(removed["details"]["reason"], "withdrawn")
        self.assertTrue(store.verify_audit()[0])

    def test_a_reason_and_at_least_one_value_are_required_and_bad_input_is_not_stored(self):
        t = self.sign_in()
        for fields, reason in (({"final_power_kw": 5.0}, ""), ({"final_power_kw": 5.0}, "ab"), ({}, "reason"),
                               ({"final_power_kw": -5.0}, "reason")):
            with self.assertRaises(ValueError):
                ov.save_override(t, KEY, META, fields, {}, reason, {})
        with self.assertRaises(ValueError):
            ov.remove_override(t, KEY, "reason")                                       # nothing to remove
        self.assertEqual(ov.load_overrides(), {})

    def test_key_is_division_flow_head_and_pump(self):
        self.assertEqual(ov.override_key("Division 3", 10, 40, "P", "Job"), ov.override_key("Division 3", 10.00001, 40.0, "P", "Job"))
        self.assertNotEqual(ov.override_key("Division 3", 10, 40, "P", "Job"), ov.override_key("Division 3", 10, 41, "P", "Job"))
        self.assertNotEqual(ov.override_key("Division 3", 10, 40, "P", "Job"), ov.override_key("Division 4", 10, 40, "P", "Job"))
        self.assertNotEqual(ov.override_key("Division 3", 10, 40, "P", "Job"), ov.override_key("Division 3", 10, 40, "Q", "Job"))


class Apply(unittest.TestCase):
    R = {"graph": "G", "model": "CE-25-180", "pump_size": "32 mm x 25 mm", "rpm": 2900, "impeller_mm": 175,
         "head_available_m": 42.18, "head_margin_m": 2.18, "power_graph_kw": 3.26, "final_power_kw": 4.07,
         "final_power_hp": 5.46, "efficiency_at_duty_pct": 35.1}

    def test_no_override_returns_the_same_object(self):
        self.assertIs(ov.apply_override(self.R, None, 10, 40), self.R)
        self.assertIs(ov.apply_override(self.R, {"fields": {}, "points": {}}, 10, 40), self.R)

    def test_overrides_are_applied_to_a_copy_and_the_original_is_unchanged(self):
        before = dict(self.R)
        e = ov.apply_override(self.R, {"fields": {"efficiency_at_duty_pct": 60.0, "model": "X-1"}, "points": {}, "updated_at": "2026-12-21T10:00:00Z"}, 10, 40)
        self.assertEqual(self.R, before)
        self.assertEqual((e["efficiency_at_duty_pct"], e["model"], e["final_power_kw"]), (60.0, "X-1", 4.07))
        self.assertEqual(e["admin_adjusted"]["fields"], ["model", "efficiency_at_duty_pct"])
        self.assertEqual(e["admin_adjusted"]["date"], "2026-12-21")

    def test_dependent_values_follow_so_the_figures_add_up(self):
        e = ov.apply_override(self.R, {"fields": {"power_graph_kw": 4.0}, "points": {}}, 10, 40)
        self.assertEqual((e["final_power_kw"], e["final_power_hp"]), (5.0, round(5.0 / 0.746, 2)))
        self.assertEqual(e["admin_adjusted"]["derived"], ["final_power_kw", "final_power_hp"])
        e = ov.apply_override(self.R, {"fields": {"power_graph_kw": 4.0, "final_power_kw": 9.0}, "points": {}}, 10, 40)
        self.assertEqual(e["final_power_kw"], 9.0)                                    # a value set directly wins
        e = ov.apply_override(self.R, {"fields": {"head_available_m": 45.0}, "points": {}}, 10, 40)
        self.assertEqual(e["head_margin_m"], 5.0)

    def test_duty_point_markers_follow_the_values_and_can_be_moved_per_graph(self):
        e = ov.apply_override(self.R, {"fields": {"power_graph_kw": 4.0, "efficiency_at_duty_pct": 50.0},
                                       "points": {"head": {"x": 11.0, "y": 41.0}, "power": {"x": 12.0}}}, 10, 40)
        self.assertEqual(e["duty_points"], {"head": (11.0, 41.0), "power": (12.0, 4.0), "eff": (10, 50.0)})
        self.assertEqual(e["admin_adjusted"]["points"], ["head", "power", "eff"])
        e = ov.apply_override(self.R, {"fields": {"model": "X-1"}, "points": {}}, 10, 40)
        self.assertEqual(e["admin_adjusted"]["points"], [])                           # a text change moves no marker
        self.assertEqual(e["duty_points"]["head"], (10, 40))

    def test_the_requested_flow_and_head_are_never_part_of_an_override(self):
        with self.assertRaises(ValueError):
            ov.validate_override({"flow": 12, "head": 50}, {})


@unittest.skipUnless(HAVE_POPPLER, "poppler (pdftoppm) not installed")
class InTheApp(AdminCase):
    def setUp(self):
        super().setUp()
        os.environ["PUMP_ADMIN_USERS"] = accounts(alice="proprietor")

    def admin_session(self):
        return {"_admin_token": self.sign_in()}

    def test_normal_users_see_nothing_of_the_admin_feature(self):
        text, o = run_page(flow=10, head=40)
        for word in ("Admin", "admin", "Sign out", "Audit log", "override", "Override"):
            self.assertNotIn(word, text, word)
        self.assertNotIn("Admin", " ".join(o.get("expanders", [])))

    def test_admin_url_shows_only_the_sign_in_page_to_a_normal_user(self):
        text, o = run_page(query={"admin": ""})
        self.assertIn("ADMIN SIGN IN", text)
        self.assertNotIn("PUMP SELECTION", text)                                     # none of the application behind it
        self.assertNotIn("Selected pump", text)
        self.assertNotIn("Audit log", text)
        self.assertNotIn("_admin_token", o["_session"])

    def test_sign_in_page_says_so_when_no_admin_is_configured(self):
        os.environ.pop("PUMP_ADMIN_USERS")
        text, _ = run_page(query={"admin": ""})
        self.assertIn(admin_auth.NOT_CONFIGURED, text)

    def test_wrong_password_shows_a_generic_error_and_grants_nothing(self):
        text, o = run_page(query={"admin": ""}, texts={"Username": "alice", "Password": "wrong"}, clicks={"Sign in": True})
        self.assertIn("ERROR:" + admin_auth.INVALID, text)
        self.assertNotIn("_admin_token", o["_session"])

    def test_correct_password_signs_in_and_a_forged_session_does_not(self):
        text, o = run_page(query={"admin": ""}, texts={"Username": "alice", "Password": PW}, clicks={"Sign in": True})
        token = o["_session"]["_admin_token"]
        self.assertEqual(admin_auth.session_user(token), "alice")
        text, o = run_page(session={"_admin_token": "forged"})
        self.assertNotIn("Audit log", text)
        self.assertNotIn("_admin_token", o["_session"])                              # a bad token is thrown away
        text, o = run_page(session={"_admin_token": "forged"}, query={"admin": ""})
        self.assertIn("ADMIN SIGN IN", text)

    def test_signed_in_admin_sees_the_admin_controls_and_the_audit_log(self):
        text, o = run_page(session=self.admin_session())
        self.assertIn("Signed in as alice · proprietor", text)
        self.assertIn("Admin · adjust outputs for this pump", o["expanders"])
        self.assertIn("Audit log", o["expanders"])
        self.assertIn("Stored overrides", o["expanders"])

    def test_admin_saves_an_override_that_all_users_then_see_unmarked_and_the_user_inputs_stay(self):
        session = self.admin_session()
        run_page(session=session, clicks={"Save override": True}, texts={"Reason (kept in the audit log)": "negotiated"},
                 admin_inputs={"Final power (kW)": 5.5, "Efficiency at duty point (%)": 60.0,
                               "Power graph · value": 3.5, "Efficiency graph · flow (m³/hr)": 11.0})
        self.assertEqual(len(ov.load_overrides()), 1)
        text, _ = run_page(flow=10, head=40)                                          # a NORMAL user
        self.assertRegex(text, r'Final power</div><div class="v">5\.5<')
        self.assertRegex(text, r'Efficiency at duty point</div><div class="v">60<')
        self.assertRegex(text, r'Horse Power \(HP\)</div><div class="v">7\.37<')   # follows final kW
        self.assertIn("Selected pump</div>", text)
        for gone in ("dmin adjusted", "ADMIN ADJUSTED", "adjtag", "adjnote", "set by an administrator", "marker moved on"):
            self.assertNotIn(gone, text, gone)
        self.assertRegex(text, r'Head</div><div class="v">40<span class="u">m</span>')   # the entered head is untouched
        self.assertIn("Duty point · 10 m³/hr · 40 m", text)                           # ... and the entered flow
        self.assertNotIn("negotiated", text)                                          # audit details stay with admins
        self.assertNotIn("alice", text)

    def test_the_graph_markers_use_the_overridden_positions(self):
        session = self.admin_session()
        run_page(session=session, clicks={"Save override": True}, texts={"Reason (kept in the audit log)": "quote"},
                 admin_inputs={"Efficiency at duty point (%)": 60.0, "Power graph · value": 3.5, "Efficiency graph · flow (m³/hr)": 11.0})
        _, o = run_page(flow=10, head=40)                                             # a normal user's page
        go = o["go"]
        markers = [c.kwargs for c in go.Scatter.call_args_list if c.kwargs.get("mode") == "markers"]
        self.assertEqual([(m["x"], m["y"], m["name"]) for m in markers],
                         [([10], [40], "Duty point"), ([10], [3.5], "Duty point"), ([11.0], [60.0], "Duty point")])
        lines = [c.kwargs["x"] for c in go.Figure.return_value.add_vline.call_args_list]
        self.assertEqual(lines, [10, 10, 11.0])                                       # the flow line follows each marker
        _, o = run_page(flow=10, head=30)                                             # unadjusted pump: markers as before
        markers = [c.kwargs for c in o["go"].Scatter.call_args_list if c.kwargs.get("mode") == "markers"]
        self.assertEqual([m["name"] for m in markers], ["Duty point"] * 3)

    def test_original_and_adjusted_traces_for_each_author_and_viewer(self):
        sees = {"marketing": {"proprietor", "employee"}, "employee": {"proprietor"}, "proprietor": {"proprietor"}}
        os.environ["PUMP_ADMIN_USERS"] = accounts(alice="proprietor", erin="employee", mark="marketing")
        user = {"proprietor": "alice", "employee": "erin", "marketing": "mark"}
        for author, allowed in sees.items():
            os.environ["PUMP_ADMIN_DATA_DIR"] = tempfile.mkdtemp(prefix="admin_t_")
            run_page(session={"_admin_token": self.sign_in(user[author])}, clicks={"Save override": True},
                     texts={"Reason (kept in the audit log)": "quote"},
                     admin_inputs={"Head graph · value": 42.0, "Power graph · value": 3.5,
                                   "Efficiency graph · flow (m³/hr)": 12.5})
            for viewer in ("proprietor", "employee", "marketing", None):
                with self.subTest(author=author, viewer=viewer):
                    session = {"_admin_token": self.sign_in(user[viewer])} if viewer else {}
                    _, o = run_page(session=session)
                    traces = [c.kwargs for c in o["go"].Scatter.call_args_list]
                    names = [t["name"] for t in traces if t["mode"] == "markers"]
                    joins = [t for t in traces if t.get("line", {}).get("dash") == "dash"]
                    if viewer in allowed:
                        self.assertEqual(names, ["Original", f"Adjusted by {author.capitalize()}"] * 3)
                        self.assertEqual(len(joins), 3)
                        self.assertEqual((joins[0]["x"], joins[0]["y"]), ([10, 10], [40, 42.0]))
                    else:
                        self.assertEqual((names, joins), (["Duty point"] * 3, []))
                        self.assertTrue(all(len(t["x"]) == 1 for t in traces if t["mode"] == "markers"))
                        self.assertEqual(len(traces), 6)          # 3 curves, 3 current points

    def test_other_flow_head_pairs_and_other_pumps_are_not_affected(self):
        t = self.sign_in()
        ov.save_override(t, KEY, META, {"final_power_kw": 5.5}, {}, "reason", {})
        text, _ = run_page(flow=10, head=40)
        self.assertRegex(text, r'Final power</div><div class="v">5\.5<')           # the adjusted value shows ...
        self.assertNotIn("dmin adjusted", text)                                       # ... without any mark
        text, _ = run_page(flow=10, head=30)
        self.assertNotRegex(text, r'Final power</div><div class="v">5\.5<')
        self.assertNotIn("dmin adjusted", text)

    def test_removing_the_override_restores_the_calculated_values(self):
        t = self.sign_in()
        ov.save_override(t, KEY, META, {"final_power_kw": 5.5}, {}, "reason", {})
        run_page(session={"_admin_token": t}, clicks={"Remove override": True}, texts={"Reason (kept in the audit log)": "withdrawn"})
        text, _ = run_page(flow=10, head=40)
        self.assertIn('<div class="v">4.07<', text)


class ProjectScope(AdminCase):
    """An override belongs to one project only."""
    FINAL = r'Final power</div><div class="v">5\.5<'

    def key(self, project):
        return ov.override_key("Division 3", 10, 40, META["graph"], project)

    def save(self, project, token=None):
        return ov.save_override(token or self.sign_in(), self.key(project), {**META, "project": project},
                                {"final_power_kw": 5.5}, {"power": {"y": 3.5}}, "reason", {})

    def test_key_ignores_case_and_spaces_and_differs_by_project(self):
        self.assertEqual(self.key("Job  A"), self.key(" job a "))
        self.assertNotEqual(self.key("Job A"), self.key("Job B"))

    def test_saving_and_removing_in_one_project_leaves_the_other_alone(self):
        t = self.sign_in()
        self.save("Job A", t)
        self.save("Job B", t)
        ov.remove_override(t, self.key("Job A"), "undo")
        self.assertEqual(list(ov.load_overrides()), [self.key("Job B")])

    def test_a_project_is_required_and_audited(self):
        t = self.sign_in()
        with self.assertRaises(ValueError):
            self.save("  ", t)
        self.save("Job A", t)
        ov.remove_override(t, self.key("Job A"), "undo")
        got = {r["event"]: r["details"].get("project") for r in store.read_audit()}
        self.assertEqual((got["override_created"], got["override_removed"]), ("Job A", "Job A"))

    @unittest.skipUnless(HAVE_POPPLER, "poppler (pdftoppm) not installed")
    def test_new_projects_and_old_global_overrides_show_calculated_values(self):
        old = f"Division 3|10.0000|40.0000|{META['graph']}"
        store.write_json(ov.OVERRIDES_FILE, {"items": {old: {"fields": {"final_power_kw": 5.5}, "points": {}}}})
        self.save("Job A")
        self.assertRegex(run_page(project="job a")[0], self.FINAL)
        text, _ = run_page(project="Job B")
        self.assertNotRegex(text, self.FINAL)
        self.assertIn('<div class="v">4.07<', text)
        self.assertIn(old, ov.load_overrides())                              # kept, just not applied

    @unittest.skipUnless(HAVE_POPPLER, "poppler (pdftoppm) not installed")
    def test_changing_project_clears_results_and_editor_fields(self):
        text, o = run_page(submit=False, project="Job B",
                           session={"ran": True, "_project_key": "job a", "adm_rpm_1_x": 5, "adm_signout": False})
        self.assertNotIn("Selected pump", text)
        self.assertEqual(sorted(k for k in o["_session"] if k.startswith("adm_")), ["adm_signout"])
        self.assertNotIn("ran", o["_session"])

    @unittest.skipUnless(HAVE_POPPLER, "poppler (pdftoppm) not installed")
    def test_real_streamlit_switch_shows_the_project_and_an_empty_form(self):
        from streamlit.testing.v1 import AppTest
        projects.ensure("Job A", None, None)
        projects.ensure("Job B", None, None)
        self.save("Job A")
        at = AppTest.from_file(os.path.join(SCRIPTS, "pump_app.py"), default_timeout=120)
        at.session_state["_admin_token"] = self.sign_in()
        at.run()

        def choose(project):
            at.selectbox(key="project_pick").select(project)
            at.run()

        def press():
            next(b for b in at.button if b.label == "Select pump").click()
            at.run()

        def boxes():
            return [n.value for n in at.number_input if n.label == "Final power (kW)"]

        choose("Job A")
        next(s for s in at.selectbox if s.label == "Division").select("Division 3")
        press()
        self.assertEqual(boxes(), [5.5])
        choose("Job B")
        self.assertEqual(boxes(), [])                                        # old results are gone
        press()
        self.assertEqual(boxes(), [None])
        self.assertTrue(any("Project: <b>Job B</b>" in m.value for m in at.markdown))
        self.assertEqual(list(at.exception), [])


@unittest.skipUnless(HAVE_POPPLER, "poppler (pdftoppm) not installed")
class InThePdf(unittest.TestCase):
    def entries(self, adjusted):
        es = three()
        if adjusted:
            r = es[0][1]
            es[0] = (es[0][0], ov.apply_override(r, {"fields": {"final_power_kw": 9.9, "model": "ZZ-1"},
                                                     "points": {"power": {"x": 11.0, "y": 3.0}}, "updated_at": "2026-12-21T10:00:00Z"}, 10, 40))
        return es

    def test_plain_export_is_unchanged_by_the_admin_feature(self):
        pgs = pages(pdf_export.make_pdf(self.entries(False), 10, 40))
        self.assertEqual(len(pgs), 4)
        self.assertFalse(any("dmin" in t for t, *_ in pgs))

    def test_adjusted_export_shows_the_values_with_no_marks_and_stays_four_pages(self):
        pgs = pages(pdf_export.make_pdf(self.entries(True), 10, 40))
        self.assertEqual(len(pgs), 4)
        first, second, comparison = pgs[0][0], pgs[1][0], pgs[3][0]
        flat = " ".join(first.split())
        self.assertIn("Final power 9.9 kW", flat)                                     # adjusted values are there ...
        self.assertIn("ZZ-1", flat)
        for t, *_ in pgs:                                                             # ... on every page, with no mark of any kind
            for gone in ("dmin", "ADMIN", "adjusted", "administrator", "(*)", " *"):
                self.assertNotIn(gone, t, gone)
        flat = " ".join(comparison.split())
        self.assertIn("ZZ-1", flat)
        self.assertIn("9.9", flat)
        self.assertEqual(sum(1 for line in comparison.splitlines() if line.startswith("Parameter")), 1)
        self.assertNotIn("Yes", flat)                                                 # no extra "adjusted" row

    def test_the_graphs_of_an_adjusted_pump_label_the_duty_point_plainly(self):
        legends = []
        real = pdf_export.plt.subplots

        def spy(*a, **k):
            fig, ax = real(*a, **k)
            legends.append(ax)
            return fig, ax
        pdf_export.plt.subplots = spy
        try:
            pdf_export.make_pdf(self.entries(True)[:1], 10, 40)
        finally:
            pdf_export.plt.subplots = real
        labels = [t.get_text() for ax in legends for t in ax.get_legend().get_texts()]
        self.assertTrue(labels and all("dmin" not in x for x in labels), labels)
        self.assertEqual(labels.count("Duty point"), 3)

    def test_the_adjusted_pump_page_still_fits_a_single_a4_page(self):
        with pdfplumber.open(io.BytesIO(pdf_export.make_pdf(self.entries(True), 10, 40))) as pdf:
            for page in pdf.pages:
                self.assertAlmostEqual(page.width, 595.28, delta=1)
                for im in page.images:
                    self.assertLessEqual(im["bottom"], page.height)


if __name__ == "__main__":
    unittest.main()
