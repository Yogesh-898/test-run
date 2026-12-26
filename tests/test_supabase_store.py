"""Supabase storage, against an in-memory stand-in for the REST API (no network)."""
import json
import os
import tempfile
import threading
import unittest
from unittest import mock

import helpers  # noqa: F401  (puts scripts/ on the path)
import admin_store as store


class Reply:
    def __init__(self, status, body=None):
        self.status_code, self._body = status, body
        self.content = b"" if body is None else b"x"

    def json(self):
        return self._body


class FakeSupabase:
    def __init__(self):
        self.state, self.audit, self.locks = {}, {}, {}
        self.guard = threading.Lock()
        self.down = False

    def request(self, method, url, params=None, json=None, headers=None, timeout=None):
        if self.down:
            return Reply(503, {})
        path, params = url.split("/rest/v1/")[1], params or {}
        eq = {k: v[3:] for k, v in params.items() if str(v).startswith("eq.")}
        with self.guard:
            if path == "rpc/acquire_lock":
                return Reply(200, self.locks.setdefault(json["p_name"], json["p_owner"]) == json["p_owner"])
            if path == "locks":
                if self.locks.get(eq["name"]) == eq["owner"]:
                    del self.locks[eq["name"]]
                return Reply(204)
            if path == "audit_log" and method == "GET":
                rows = [{"seq": k, "record": v} for k, v in sorted(self.audit.items())]
                if params["order"] == "seq.desc":
                    rows.reverse()
                start = params.get("offset", 0)
                return Reply(200, rows[start:start + min(params["limit"], 7)])      # server-side row cap
            if path == "audit_log":
                if json["seq"] in self.audit:
                    return Reply(409, {})
                self.audit[json["seq"]] = json["record"]
                return Reply(201)
            if method == "GET":
                row = self.state.get(eq["name"])
                return Reply(200, [dict(row)] if row else [])
            if method == "POST":
                if json["name"] in self.state:
                    return Reply(409, {})
                self.state[json["name"]] = {"data": json["data"], "version": 1}
                return Reply(201, [json])
            row = self.state.get(eq["name"])
            if not row or str(row["version"]) != eq["version"]:
                return Reply(200, [])
            row.update(json)
            return Reply(200, [row])


class SupabaseStore(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.db = FakeSupabase()
        env = {"SUPABASE_URL": "https://x.supabase.co", "SUPABASE_SERVICE_KEY": "sb_secret_test",
               "PUMP_ADMIN_DATA_DIR": self.dir}
        for p in (mock.patch.dict(os.environ, env), mock.patch.object(store.requests, "request", self.db.request)):
            p.start()
            self.addCleanup(p.stop)
        store._SEEN.__dict__.clear()

    def run_threads(self, fn, n=8):
        errors = []

        def go(i):
            try:
                fn(i)
            except Exception as e:                              # reported by the assertion below
                errors.append(e)
        threads = [threading.Thread(target=go, args=(i,)) for i in range(n)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])

    def test_json_round_trip_writes_no_files(self):
        self.assertEqual(store.read_json("a", {}), {})
        store.write_json("a", {"x": 1})
        self.assertEqual(store.read_json("a", {}), {"x": 1})
        store.audit("e", "alice")
        self.assertEqual(os.listdir(self.dir), [])

    def test_locked_updates_are_not_lost(self):
        def bump(_):
            with store.locked("n"):
                store.write_json("n", {"v": store.read_json("n", {"v": 0})["v"] + 1})
        self.run_threads(bump)
        self.assertEqual(store.read_json("n", None), {"v": 8})
        self.assertEqual(self.db.locks, {})

    def test_stale_write_is_refused(self):
        store.write_json("a", {"v": 1})
        store.read_json("a", {})
        self.db.state["a"] = {"data": {"v": 2}, "version": 9}
        with self.assertRaises(store.StoreError):
            store.write_json("a", {"v": 3})
        self.assertEqual(self.db.state["a"]["data"], {"v": 2})

    def test_concurrent_audit_keeps_chain(self):
        self.run_threads(lambda i: store.audit("e", "alice", n=i, big=1e20))
        self.assertEqual(store.verify_audit(), (True, 8, "intact"))
        self.assertEqual([r["seq"] for r in store.read_audit(3)], [7, 6, 5])

    def test_edited_record_is_detected(self):
        for i in range(3):
            store.audit("e", n=i)
        rec = json.loads(self.db.audit[1])
        rec["details"] = {"n": 99}
        self.db.audit[1] = json.dumps(rec)
        self.assertFalse(store.verify_audit()[0])

    def test_failure_raises_without_file_fallback(self):
        self.db.down = True
        for call in (lambda: store.read_json("a", {}), lambda: store.write_json("a", {}), lambda: store.audit("e"),
                     store.read_audit, store.verify_audit):
            with self.assertRaises(store.StoreError):
                call()
        with self.assertRaises(store.StoreError):
            with store.locked("a"):
                self.fail("lock must not be granted")
        self.assertEqual(os.listdir(self.dir), [])

    def test_half_or_public_keys_are_errors(self):
        for key in ("", "sb_publishable_abc", "eyJh.eyJyb2xlIjoiYW5vbiJ9.sig"):
            with mock.patch.dict(os.environ, {"SUPABASE_SERVICE_KEY": key, "SUPABASE_KEY": ""}):
                with self.assertRaises(store.StoreError):
                    store.read_json("a", {})


if __name__ == "__main__":
    unittest.main()
