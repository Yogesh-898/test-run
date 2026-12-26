"""Dashboard: who may open it, newest-first paging and filters, and what each role sees of an override."""
import datetime as dt
import json
import os
import unittest
from unittest.mock import MagicMock, patch

from helpers import HAVE_POPPLER
from test_admin import HASH, AdminCase
from test_app_smoke import run_page

import admin_overrides as ov
import dashboard
import selection_log

ROLES = ("proprietor", "employee", "marketing")
SAVED = {"graph": "g", "model": "CALC-1", "rpm": 2900, "power_graph_kw": 4.0, "final_power_kw": 5.0,
         "final_power_hp": 6.7, "efficiency_at_duty_pct": 60}


def press(at, division="Division 3", role="visitor", result="No Fit", project="Job"):
    selection_log.store.append_row("selections", selection_log.LOG_FILE, {
        "created_at": at, "username": role, "role": role, "project": project, "division": division, "flow": 10, "flow_unit": "m³/hr",
        "head": 40, "head_unit": "m", "flow_m3h": 10, "head_m": 40, "sp_gr": None, "models": [], "result": result})


def fake_st(open_row=None):
    st = MagicMock()
    st.session_state = {}
    st.columns.side_effect = lambda n: [st] * n
    st.date_input.return_value = None
    st.button.return_value = False
    st.selectbox.side_effect = lambda label, options, **k: open_row if label == "Open a selection" else None
    return st


class Dashboard(AdminCase):
    def setUp(self):
        super().setUp()
        p = patch.dict(os.environ, {"PUMP_ADMIN_USERS": json.dumps({r: {"hash": HASH, "role": r} for r in ROLES}),
                                    "SUPABASE_URL": "", "SUPABASE_SERVICE_KEY": "", "SUPABASE_KEY": ""})
        p.start()
        self.addCleanup(p.stop)

    def test_only_a_signed_in_role_gets_any_data(self):
        for token in (None, "forged"):
            st = fake_st()
            with patch.object(selection_log, "read_page") as read:
                dashboard.render(st, token, ["Division 3"])
            read.assert_not_called()
            st.error.assert_called_once()
            st.dataframe.assert_not_called()
        for role in ROLES:
            st = fake_st()
            dashboard.render(st, self.sign_in(role), ["Division 3"])
            st.error.assert_not_called()

    def test_newest_first_paged_and_filtered(self):
        for day in range(1, 6):
            press(f"2026-12-0{day}T10:00:00Z", role="employee" if day % 2 else "visitor")
        press("2026-12-05T20:00:00Z", division="Division 4")              # 6 December in India
        days = lambda rows: [selection_log.when(r).day for r in rows]
        rows, older = selection_log.read_page(0, 4)
        self.assertEqual((days(rows), older), ([6, 5, 4, 3], True))
        rows, older = selection_log.read_page(1, 4)
        self.assertEqual((days(rows), older), ([2, 1], False))
        d = lambda n: dt.date(2026, 12, n)
        self.assertEqual(days(selection_log.read_page(date_from=d(2), date_to=d(3))[0]), [3, 2])
        self.assertEqual(days(selection_log.read_page(date_from=d(6))[0]), [6])
        self.assertEqual(days(selection_log.read_page(division="Division 4")[0]), [6])
        self.assertEqual(days(selection_log.read_page(role="employee")[0]), [5, 3, 1])

    def test_supabase_query_has_the_order_page_and_filters(self):
        with patch.object(selection_log.store, "_remote", lambda: ("u", "k")), \
                patch.object(selection_log.store, "_request", return_value=[]) as request:
            selection_log.read_page(2, 20, dt.date(2026, 12, 1), dt.date(2026, 12, 1), "Division 3", "visitor")
        params = request.call_args.kwargs["params"]
        self.assertEqual((params["order"], params["offset"], params["limit"]), ("created_at.desc,id.desc", 40, 21))
        self.assertEqual((params["division"], params["role"]), ("eq.Division 3", "eq.visitor"))
        self.assertEqual(params["and"], "(created_at.gte.2026-12-01T00:00:00+05:30,created_at.lt.2026-12-02T00:00:00+05:30)")

    def test_detail_applies_overrides_and_shows_originals_only_to_allowed_roles(self):
        press("2026-12-05T10:00:00Z", result=[SAVED])
        meta = {"project": "Job", "division": "Division 3", "flow": 10, "head": 40, "graph": "g"}
        calc = {**SAVED, "points": {"head": [10, 40], "power": [10, 4], "eff": [10, 60]}}
        ov.save_override(self.sign_in("employee"), ov.override_key("Division 3", 10, 40, "g", "Job"), meta,
                         {"model": "NEW-9"}, {}, "reason", calc)
        for role in ROLES:
            st = fake_st(open_row=0)
            dashboard.render(st, self.sign_in(role), ["Division 3"])
            shown = repr(st.dataframe.call_args_list) + repr(st.markdown.call_args_list)
            self.assertIn("NEW-9", shown, role)
            allowed = role == "proprietor"
            self.assertEqual("Adjusted by Employee" in shown, allowed, role)
            self.assertEqual("CALC-1" in shown, allowed, role)

    def test_graph_traces_for_each_author_and_role(self):
        sees = {"marketing": {"proprietor", "employee"}, "employee": {"proprietor"}, "proprietor": {"proprietor"}}
        model = {"model": "M", "rpm": 2900, "curves": [{"curve_no": 1, "colour": "red", "impeller_mm": 200,
                 "flow": [0, 20], "head": [50, 30], "power": [1, 6], "eff": [0, 70]}]}
        saved = {**SAVED, "graph": "M @ 2900 rpm", "colour": "red", "impeller_mm": 200}
        meta = {"project": "Job", "division": "Division 3", "flow": 10, "head": 40, "graph": saved["graph"]}
        key = ov.override_key("Division 3", 10, 40, saved["graph"], "Job")
        calc = {"points": {"head": [10, 40], "power": [10, 4], "eff": [10, 60]}}
        press("2026-12-05T10:00:00Z", result=[saved])
        for author, allowed in sees.items():
            ov.save_override(self.sign_in(author), key, meta, {},
                             {"head": {"y": 42}, "power": {"y": 3}, "eff": {"x": 12}}, "reason", calc)
            for role in ROLES:
                with self.subTest(author=author, role=role):
                    plotly = MagicMock()
                    go = plotly.graph_objects
                    st = fake_st(open_row=0)
                    with patch.dict("sys.modules", {"plotly": plotly, "plotly.graph_objects": go}), \
                            patch.object(dashboard.gl, "read_division", return_value=([model], [])):
                        dashboard.render(st, self.sign_in(role), ["Division 3"])
                    traces = [c.kwargs for c in go.Scatter.call_args_list]
                    names = [t["name"] for t in traces if t["mode"] == "markers"]
                    joins = [t for t in traces if t.get("line", {}).get("dash") == "dash"]
                    self.assertEqual(st.plotly_chart.call_count, 3)
                    self.assertNotIn("graph marker", repr(st.markdown.call_args_list))
                    if role in allowed:
                        self.assertEqual(names, ["Original", f"Adjusted by {author.capitalize()}"] * 3)
                        self.assertEqual((len(joins), joins[0]["x"], joins[0]["y"]), (3, [10, 10], [40, 42]))
                    else:
                        self.assertEqual((names, joins, len(traces)), (["Duty point"] * 3, [], 6))
            ov.remove_override(self.sign_in("proprietor"), key, "reset")

    def test_project_filter_on_screen_csv_and_supabase(self):
        press("2026-12-01T10:00:00Z", project="=Job A")
        press("2026-12-02T10:00:00Z", project="Job B")
        dashboard.projects.ensure("=Job A", None, None)
        rows, _ = selection_log.read_page(project="=Job A")
        self.assertEqual([r["project"] for r in rows], ["=Job A"])
        token = self.sign_in("marketing")
        st = fake_st()
        st.selectbox.side_effect = lambda label, options, **k: "=Job A" if label == "Project filter" else None
        dashboard.render(st, token, ["Division 3"])
        self.assertEqual([r["Project"] for r in st.dataframe.call_args.args[0]], ["=Job A"])
        text = dashboard.export_csv(token, (None, None, None, None, "=Job A")).decode("utf-8-sig")
        self.assertIn(",'=Job A,", text)                                  # filtered, and not run as a formula
        self.assertNotIn("Job B", text)
        with patch.object(selection_log.store, "_remote", lambda: ("u", "k")), \
                patch.object(selection_log.store, "_request", return_value=[]) as request:
            selection_log.read_page(project="Job B")
        self.assertEqual(request.call_args.kwargs["params"]["project"], "eq.Job B")

    @unittest.skipUnless(HAVE_POPPLER, "poppler (pdftoppm) not installed")
    def test_visitors_get_no_switch(self):
        text, o = run_page()
        self.assertNotIn("SELECTION DASHBOARD", text)


if __name__ == "__main__":
    unittest.main()
