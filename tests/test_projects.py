"""Project is compulsory, matched ignoring case and spaces, saved with its creator and put on every selection."""
import json
import os
import unittest
from unittest.mock import patch

from helpers import HAVE_POPPLER, SCRIPTS
from test_admin import HASH, AdminCase
from test_app_smoke import run_page

import projects
import selection_log


class Projects(AdminCase):
    def setUp(self):
        super().setUp()
        p = patch.dict(os.environ, {"PUMP_ADMIN_USERS": json.dumps({"alice": {"hash": HASH, "role": "employee"}}),
                                    "SUPABASE_URL": "", "SUPABASE_SERVICE_KEY": "", "SUPABASE_KEY": ""})
        p.start()
        self.addCleanup(p.stop)

    def saved(self):
        return selection_log.read_page(size=50)[0]

    def test_names_ignore_case_spaces_hyphens_underscores_and_keep_the_first_spelling(self):
        self.assertEqual(projects.ensure("  Water   Pump ", None, None), "Water Pump")
        for other in ("WaterPump", "water-pump", "WATER_PUMP", "water – pump"):
            self.assertFalse(projects.create(other, "alice", "employee"), other)
            self.assertEqual(projects.ensure(other, "alice", "employee"), "Water Pump")
        self.assertEqual(projects.names(), ["Water Pump"])
        (row,) = projects.store.read_rows("projects", projects.LOG_FILE, "name_key.asc")
        self.assertEqual((row["created_by"], row["role"]), ("visitor", "visitor"))
        for empty in ("   ", " -_ "):
            with self.assertRaises(ValueError):
                projects.create(empty, None, None)

    def test_a_database_conflict_means_taken(self):
        with patch.object(projects.store, "_remote", lambda: ("u", "k")):
            for reply, made in ((None, False), ([], True)):              # None = HTTP 409
                with patch.object(projects.store, "_request", return_value=reply):
                    self.assertIs(projects.create("a b", None, None), made)

    def blocked(self, text):
        self.assertIn("ERROR:" + projects.TAKEN, text)
        self.assertNotIn("Selected pump", text)

    @unittest.skipUnless(HAVE_POPPLER, "poppler (pdftoppm) not installed")
    def test_visitor_cannot_use_an_existing_name_but_its_creator_can(self):
        text, first = run_page(project="Water Pump", session={"_my_projects": {}})
        self.assertIn("Selected pump", text)
        text, _ = run_page(project="water-pump", session=dict(first["_session"]))      # same session
        self.assertIn("Selected pump", text)
        self.assertEqual(self.saved()[0]["project"], "Water Pump")
        for submit in (True, False):                                                    # another visitor
            self.blocked(run_page(project="WaterPump", submit=submit, session={"_my_projects": {}, "ran": True})[0])
        self.assertIsNone(self.saved()[0]["project"])
        self.assertEqual(projects.names(), ["Water Pump"])

    @unittest.skipUnless(HAVE_POPPLER, "poppler (pdftoppm) not installed")
    def test_name_taken_between_the_check_and_the_press(self):
        with patch.object(projects, "create", return_value=False):
            self.blocked(run_page(project="Fresh", session={"_my_projects": {}})[0])

    @unittest.skipUnless(HAVE_POPPLER, "poppler (pdftoppm) not installed")
    def test_signed_in_picks_from_the_list_and_a_typed_duplicate_is_refused(self):
        projects.ensure("Water Pump", None, None)
        session = {"_admin_token": self.sign_in()}
        text, o = run_page(project="Water Pump", session=dict(session))
        self.assertIn("Selected pump", text)
        self.assertEqual(o["project_options"], ["Water Pump"])
        self.blocked(run_page(project="water_pump", session=dict(session))[0])

    @unittest.skipUnless(HAVE_POPPLER, "poppler (pdftoppm) not installed")
    def test_no_project_no_selection(self):
        for kwargs in ({"project": "  "}, {"project": "", "session": {"ran": True}, "submit": False}):
            text, _ = run_page(**kwargs)
            self.assertNotIn("Selected pump", text)
            self.assertIn("Enter a <b>project</b>", text)
        self.assertEqual(projects.names(), [])
        self.assertIsNone(self.saved()[0]["project"])

    @unittest.skipUnless(HAVE_POPPLER, "poppler (pdftoppm) not installed")
    def test_visitor_is_not_shown_the_list_and_selections_carry_project_and_user(self):
        _, o = run_page(project="Secret Job", session={"_my_projects": {}})
        self.assertNotIn("project_options", o)
        run_page(project="Secret Job", session={"_admin_token": self.sign_in()})
        self.assertEqual([(r["project"], r["username"]) for r in self.saved()],
                         [("Secret Job", "alice"), ("Secret Job", "visitor")])

    @unittest.skipUnless(HAVE_POPPLER, "poppler (pdftoppm) not installed")
    def test_real_streamlit_keeps_the_project_on_reruns(self):
        from streamlit.testing.v1 import AppTest
        projects.ensure("Old Job", None, None)
        for token in (None, self.sign_in()):
            at = AppTest.from_file(os.path.join(SCRIPTS, "pump_app.py"), default_timeout=120)
            if token:
                at.session_state["_admin_token"] = token
            at.run()
            if token:
                at.selectbox(key="project_pick").select("Old Job")
            else:
                at.text_input(key="project_name").input("New Job")
            next(s for s in at.selectbox if s.label == "Division").select("Division 3")
            at.run()
            next(b for b in at.button if b.label == "Select pump").click()
            at.run()
            at.run()
            self.assertEqual(list(at.exception), [])
            self.assertTrue(any("Selected pump" in m.value for m in at.markdown))
        self.assertEqual(projects.names(), ["New Job", "Old Job"])


if __name__ == "__main__":
    unittest.main()
