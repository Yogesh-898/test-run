"""Who changed what, and which viewer roles may be told."""
import json
import unittest

from test_admin import HASH, AdminCase
import os

import admin_overrides as ov

ROLES = ("proprietor", "employee", "marketing")
SEES = {"marketing": {"proprietor", "employee"}, "employee": {"proprietor"}, "proprietor": {"proprietor"}}
NOTHING = {"labels": {}, "calculated": {}, "history": []}
KEY = ov.override_key("Division 3", 10, 40, "g", "Job")
META = {"project": "Job", "division": "Division 3", "flow": 10, "head": 40, "graph": "g"}
CALC = {"rpm": 2900, "model": "CE", "points": {"head": [10, 40], "power": [10, 4], "eff": [10, 60]}}


class History(AdminCase):
    def setUp(self):
        super().setUp()
        os.environ["PUMP_ADMIN_USERS"] = json.dumps({r: {"hash": HASH, "role": r} for r in ROLES})
        self.tokens = {r: self.sign_in(r) for r in ROLES}

    def save(self, role, fields, points=None):
        return ov.save_override(self.tokens[role], KEY, META, fields, points or {}, "test", CALC)

    def remove(self, role):
        ov.remove_override(self.tokens[role], KEY, "test")

    def view(self, viewer):
        return ov.visible_changes(ov.get_record(KEY), viewer)

    def test_three_authors_by_four_viewers_save_and_removal(self):
        for author in ROLES:
            for removal in (False, True):
                self.save(author, {"rpm": 3000}, {"head": {"y": 41}})
                if removal:
                    self.remove(author)
                for viewer in ROLES + (None,):
                    with self.subTest(author=author, viewer=viewer, removal=removal):
                        got = self.view(viewer)
                        if viewer not in SEES[author]:
                            self.assertEqual(got, NOTHING)
                            continue
                        last = got["history"][-1]
                        self.assertEqual((last["role"], last["action"]), (author, "remove" if removal else "save"))
                        label = f"Adjusted by {author.capitalize()}"
                        self.assertEqual(got["labels"], {} if removal else {"rpm": label, "marker_head": label})
                        self.assertEqual(got["calculated"],
                                         {} if removal else {"rpm": 2900, "marker_head": {"x": 10, "y": 40}})
            # start the next author with an empty record
            ov.store.write_json(ov.OVERRIDES_FILE, {})

    def test_unchanged_values_keep_their_author_and_latest_save_wins(self):
        self.save("marketing", {"rpm": 3000, "model": "CE"})           # model equals the calculated one
        rec = self.save("proprietor", {"rpm": 3000, "model": "CE", "impeller_mm": 180})
        self.assertEqual({k: v["role"] for k, v in rec["changed"].items()},
                         {"rpm": "marketing", "impeller_mm": "proprietor"})
        rec = self.save("employee", {"rpm": 3100})
        self.assertEqual(rec["changed"]["rpm"]["role"], "employee")
        self.assertEqual(len(rec["history"]), 3)

    def test_hidden_old_values_are_not_revealed_and_history_survives_removal(self):
        self.save("proprietor", {"rpm": 3000})
        self.save("marketing", {"rpm": 3100})
        (entry,) = self.view("employee")["history"]
        self.assertEqual(entry["changes"]["rpm"], {"new": 3100})
        self.remove("marketing")
        self.save("employee", {"rpm": 3200})
        self.assertEqual([e["action"] for e in self.view("proprietor")["history"]], ["save", "save", "remove", "save"])


if __name__ == "__main__":
    unittest.main()
