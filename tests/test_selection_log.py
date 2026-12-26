"""Every "Select pump" press is saved once."""
import json
import os
import tempfile
import unittest
from unittest import mock

from helpers import HAVE_POPPLER
from test_app_smoke import run_page

import admin_auth
import admin_store as store
import admin_ui


@unittest.skipUnless(HAVE_POPPLER, "poppler (pdftoppm) not installed")
class SelectionLog(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        p = mock.patch.dict(os.environ, {"PUMP_ADMIN_DATA_DIR": self.dir, "SUPABASE_URL": "",
                                         "SUPABASE_SERVICE_KEY": "", "SUPABASE_KEY": ""})
        p.start()
        self.addCleanup(p.stop)

    def rows(self):
        try:
            with open(os.path.join(self.dir, "selections.jsonl"), encoding="utf-8") as f:
                return [json.loads(line) for line in f]
        except FileNotFoundError:
            return []

    def test_visitor_press_is_saved_with_inputs_and_top3(self):
        run_page(flow=10, head=40, sp_gr=1.1)
        (row,) = self.rows()
        self.assertEqual((row["username"], row["role"], row["division"]), ("visitor", "visitor", "Division 3"))
        self.assertEqual((row["flow"], row["flow_unit"], row["head"], row["head_unit"], row["sp_gr"], row["models"]),
                         (10, "m³/hr", 40, "m", 1.1, []))
        self.assertTrue(1 <= len(row["result"]) <= 3)
        self.assertEqual(row["result"][0]["model"], "CE-25-180")
        self.assertTrue(row["created_at"].endswith("Z"))

    def test_reruns_add_nothing(self):
        run_page(submit=False, session={"ran": True})
        run_page(submit=False)
        self.assertEqual(self.rows(), [])

    def test_each_press_adds_one_row_including_no_fit_and_bad_input(self):
        run_page(flow=10, head=4000)
        run_page(flow=0)
        run_page(div=None)
        got = [r["result"] for r in self.rows()]
        self.assertEqual(got[0], "No Fit")
        self.assertEqual(len(got), 3)
        self.assertTrue(all(x.startswith("Not run") for x in got[1:]))

    def test_signed_in_user_and_role(self):
        with mock.patch.object(admin_ui, "gate", lambda st: ("t", "alice")), \
                mock.patch.object(admin_ui, "sidebar"), mock.patch.object(admin_ui, "editor"), \
                mock.patch.object(admin_auth, "role_of", lambda t: "proprietor"):
            run_page()
        self.assertEqual((self.rows()[0]["username"], self.rows()[0]["role"]), ("alice", "proprietor"))

    def test_supabase_gets_the_row_and_no_file_is_written(self):
        sent, projects = [], []

        def request(method, url, json=None, **k):
            table = url.rsplit("/", 1)[1]
            if method == "POST":
                sent.append((table, json))
                if table == "projects":
                    projects.append(json)
            rows = projects if method == "GET" and table == "projects" else []
            return mock.Mock(status_code=201 if method == "POST" else 200, content=b"x" if rows else b"",
                             **{"json.return_value": rows})

        with mock.patch.dict(os.environ, {"SUPABASE_URL": "https://x.supabase.co", "SUPABASE_SERVICE_KEY": "sb_secret_t"}), \
                mock.patch.object(store.requests, "request", request):
            run_page(session={"_my_projects": {}})
        self.assertEqual([t for t, _ in sent], ["projects", "selections"])
        self.assertEqual(sent[1][1]["project"], "Test project")
        self.assertEqual(self.rows(), [])

    def test_supabase_failure_is_an_error_without_a_file(self):
        with mock.patch.dict(os.environ, {"SUPABASE_URL": "https://x.supabase.co", "SUPABASE_SERVICE_KEY": "sb_secret_t"}), \
                mock.patch.object(store.requests, "request", lambda *a, **k: mock.Mock(status_code=500)):
            with self.assertRaises(store.StoreError):
                run_page()
        self.assertEqual(self.rows(), [])


if __name__ == "__main__":
    unittest.main()
