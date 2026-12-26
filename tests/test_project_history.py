"""Who may be told of a change, per project: 3 authors x 4 viewers, saves and removals."""
import json
import os
import unittest

from test_admin import HASH, AdminCase

import admin_overrides as ov

ROLES = ("proprietor", "employee", "marketing")
VIEWERS = ROLES + (None,)                                   # None = visitor
SEES = {"marketing": {"proprietor", "employee"}, "employee": {"proprietor"}, "proprietor": {"proprietor"}}
NOTHING = {"labels": {}, "calculated": {}, "history": []}
CALC = {"rpm": 2900, "points": {"head": [10, 40], "power": [10, 4], "eff": [10, 60]}}


def meta(project):
    return {"project": project, "division": "Division 3", "flow": 10, "head": 40, "graph": "g"}


def key(project):
    return ov.override_key("Division 3", 10, 40, "g", project)


class ProjectHistory(AdminCase):
    def setUp(self):
        super().setUp()
        os.environ["PUMP_ADMIN_USERS"] = json.dumps({r: {"hash": HASH, "role": r} for r in ROLES})
        self.tokens = {r: self.sign_in(r) for r in ROLES}

    def save(self, role, project, rpm):
        return ov.save_override(self.tokens[role], key(project), meta(project), {"rpm": rpm}, {"head": {"y": 41}},
                                f"for {project}", CALC)

    def view(self, project, viewer):
        return ov.visible_changes(ov.get_record(key(project)), viewer)

    def test_three_authors_by_four_viewers(self):
        for author in ROLES:
            project = f"Job {author}"
            self.save(author, project, 3000)
            for action in ("save", "remove"):
                if action == "remove":
                    ov.remove_override(self.tokens[author], key(project), f"for {project}")
                for viewer in VIEWERS:
                    with self.subTest(author=author, viewer=viewer, action=action):
                        got = self.view(project, viewer)
                        if viewer not in SEES[author]:
                            self.assertEqual(got, NOTHING)
                            continue
                        label = f"Adjusted by {author.capitalize()}"
                        removed = action == "remove"
                        self.assertEqual(got["labels"], {} if removed else {"rpm": label, "marker_head": label})
                        self.assertEqual(got["calculated"],
                                         {} if removed else {"rpm": 2900, "marker_head": {"x": 10, "y": 40}})
                        self.assertEqual(got["history"][-1]["action"], action)
                        # only this project's entries
                        self.assertEqual({e["reason"] for e in got["history"]}, {f"for {project}"})

    def test_history_never_crosses_projects(self):
        self.save("marketing", "Job A", 3000)
        self.save("employee", "Job B", 3100)
        ov.remove_override(self.tokens["employee"], key("Job B"), "for Job B")
        self.save("proprietor", "Job B", 3200)
        a, b = (self.view(p, "proprietor")["history"] for p in ("Job A", "Job B"))
        self.assertEqual([e["role"] for e in a], ["marketing"])
        self.assertEqual([e["role"] for e in b], ["employee", "employee", "proprietor"])
        self.assertEqual(self.view("Job C", "proprietor"), NOTHING)

    def test_a_key_of_another_project_is_refused(self):
        with self.assertRaises(ValueError):
            ov.save_override(self.tokens["employee"], key("Job A"), meta("Job B"), {"rpm": 3000}, {}, "reason", CALC)
        self.assertIsNone(ov.get_record(key("Job A")))

    def test_unchanged_values_keep_their_author_and_latest_save_wins(self):
        self.save("marketing", "Job A", 3000)
        rec = self.save("proprietor", "Job A", 3000)
        self.assertEqual(rec["changed"]["rpm"]["role"], "marketing")
        rec = self.save("employee", "Job A", 3100)
        self.assertEqual(rec["changed"]["rpm"]["role"], "employee")
        self.assertEqual(rec["changed"]["marker_head"]["role"], "marketing")
        self.assertEqual(len(rec["history"]), 3)


if __name__ == "__main__":
    unittest.main()
