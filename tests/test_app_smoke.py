"""Runs scripts/pump_app.py top to bottom with stand-ins for streamlit and plotly, so the UI code path is
exercised without installing them (and in CI)."""
import os
import runpy
import shutil
import sys
import unittest
from unittest.mock import MagicMock

from helpers import HAVE_POPPLER, PDF, SCRIPTS, make_library

import graph_library as gl  # noqa: E402


class Stop(Exception):
    pass


def wire(w, o):
    """Give a container (page or column) the widget behaviour the app expects."""
    def number_input(label, **k):
        o.setdefault("where", {})[label] = o.get("open_expander")
        if label in o.get("admin_inputs", {}) or label not in ("Required flow", "Required head", "SP. GR."):
            return o.get("admin_inputs", {}).get(label)                  # admin editor boxes: empty unless the test fills them
        return o["flow"] if label == "Required flow" else o.get("sp_gr") if label == "SP. GR." else o["head"]

    w.number_input.side_effect = number_input

    def selectbox(label, options, **k):
        options = list(options)
        if label == "Division":
            o["division_options"] = options
            return o["div"]
        if label == "Project":
            o["project_options"] = options
            return o["project"]
        return o["flow_unit"] if label == "Unit" else o["head_unit"] if label == "Unit " else options[0]

    w.selectbox.side_effect = selectbox
    def multiselect(label, options, default=None, **k):
        o.setdefault("where", {})[label] = o.get("open_expander")
        return o["model"] if label.startswith("Model") else []

    w.multiselect.side_effect = multiselect
    w.form_submit_button.side_effect = lambda label, **k: o["submit"] if label == "Select pump" else o.get("clicks", {}).get(label, False)
    w.text_input.side_effect = lambda label, **k: o.get("texts", {}).get(label, o["project"] if label == "Project" else "")
    w.button.return_value = False
    return w


def run_page(path="pump_app.py", **opts):
    o = dict(flow=10.0, head=40.0, flow_unit="m³/hr", head_unit="m", div="Division 3", model=[], submit=True, project="Test project")
    o.update(opts)
    out = []
    st = wire(MagicMock(name="streamlit"), o)
    st.markdown.side_effect = lambda body, **k: out.append(str(body))
    st.dataframe.side_effect = lambda rows, **k: out.append("DF:" + repr(rows))
    # the default project counts as created by this visitor, so repeated runs may use it
    st.session_state = {"_my_projects": {"testproject": "Test project"}, **o.get("session", {})}
    o["_session"] = st.session_state
    st.query_params = o.get("query", {})
    for name in ("error", "success", "caption"):
        getattr(st, name).side_effect = lambda m, _n=name, **k: out.append(f"{_n.upper()}:{m}")
    st.cache_data = MagicMock(side_effect=lambda *a, **k: (lambda f: f))
    st.columns.side_effect = lambda spec, **k: (o.setdefault("cols", []).append(spec),
                                                [wire(MagicMock(), o) for _ in range(spec if isinstance(spec, int) else len(spec))])[1]
    st.stop.side_effect = Stop
    class Expander:
        def __init__(self, title):
            self.title = title

        def __enter__(self):
            o["open_expander"] = self.title
            o.setdefault("expanders", []).append(self.title)

        def __exit__(self, *a):
            o["open_expander"] = None
            return False
    st.expander.side_effect = lambda title, **k: Expander(title)
    st.download_button.side_effect = lambda label, data=None, **k: o.setdefault("downloads", []).append(dict(label=label, data=data, **k))
    st.tabs.side_effect = lambda labels, **k: (o.__setitem__("tabs", list(labels)), [
        MagicMock(open=i == o.get("open_tab", 0)) for i in range(len(labels))])[1]
    saved = {k: sys.modules.get(k) for k in ("streamlit", "plotly", "plotly.graph_objects")}
    sys.modules["streamlit"] = st
    plotly_mock, o["go"] = MagicMock(), MagicMock(name="graph_objects")
    plotly_mock.graph_objects = o["go"]
    sys.modules["plotly"] = plotly_mock
    sys.modules["plotly.graph_objects"] = o["go"]
    sys.path.insert(0, SCRIPTS)
    try:
        runpy.run_path(os.path.join(SCRIPTS, path), run_name="__main__")
    except Stop:
        pass
    finally:
        sys.path.remove(SCRIPTS)
        for k, v in saved.items():
            if v is None:
                sys.modules.pop(k, None)
            else:
                sys.modules[k] = v
    return "\n".join(out), o


@unittest.skipUnless(HAVE_POPPLER, "poppler (pdftoppm) not installed")
class MainPage(unittest.TestCase):
    def test_selected_pump_is_shown_with_every_field(self):
        text, _ = run_page(flow=10, head=40)
        for want in ("Selected pump", "CE-25-180", "Division 3", "175", "Blue curve (curve 1)", "2900",
                     "4.07", "5.46", "kW ÷ 0.746", "graph power × 1.25", "1 graph found · 1 division",
                     "searched 1 graph (Division 3)"):
            self.assertIn(want, text, want)

    def test_hp_is_labelled_horse_power_with_the_same_value(self):
        text, _ = run_page(flow=10, head=40)
        self.assertIn("Horse Power (HP)", text)
        self.assertIn("5.46", text)                                  # 4.07 kW / 0.746, unchanged
        self.assertIn("final power kW ÷ 0.746", text)

    def test_pump_size_impeller_and_sp_gr_are_shown_for_the_selected_curve(self):
        text, _ = run_page(flow=10, head=40)                         # blue curve, 175 mm; graph liquid water, sp. gr. 1.0
        for want in ("Pump Size", '<div class="v">32 mm x 25 mm<', "Model", '<div class="v">CE-25-180<', "Impeller diameter", "175", "Blue · curve 1",
                     'SP. GR.</div><div class="v">1<', "from the graph, no correction"):
            self.assertIn(want, text, want)
        text, _ = run_page(flow=10, head=30)                         # green curve, 155 mm
        self.assertIn("Green · curve 3", text)
        self.assertIn("155", text)
        text, _ = run_page(flow=10, head=40, sp_gr=0.8)
        self.assertIn('SP. GR.</div><div class="v">0.8<', text)
        self.assertIn("entered, applied to the power graph", text)

    def test_head_and_head_on_curve_are_separate_tiles(self):
        text, _ = run_page(flow=10, head=40)
        self.assertNotIn("Pump size / model", text)
        self.assertNotIn("Head available", text)
        self.assertRegex(text, r'Head</div><div class="v">40<span class="u">m</span></div><div class=s>Required head at the duty point')
        self.assertRegex(text, r'Head on Curve</div><div class="v">42\.18<span class="u">m</span></div>'
                               r'<div class=s>Available head from the selected performance curve · required 40 m \+ margin 2\.18 m')

    def test_every_output_tile_has_a_short_subtitle(self):
        text, _ = run_page(flow=10, head=40)
        import re
        tiles = re.findall(r'<div class="tile[^"]*"><div class="k">(.*?)</div>.*?</div>(?:<div class=s>(.*?)</div>)?</div>', text)
        self.assertGreaterEqual(len(tiles), 12)
        for name, sub in tiles:
            self.assertTrue(sub, f"{name} has no subtitle")
        for want in ("Division folder of the selected graph.", "Suction × discharge size.", "Pump model from the selected graph.",
                     "Selected impeller diameter", "Pump speed from the selected graph.", "Power read from the power curve",
                     "Graph power after the applicable allowance and corrections", "Motor power equivalent calculated from final power",
                     "Efficiency at the duty point"):
            self.assertIn(want, text, want)

    def test_minimised_sidebar_has_a_visible_expand_arrow(self):
        import ui_theme
        css = ui_theme.css()
        self.assertIn('[data-testid="stExpandSidebarButton"]', css)      # the arrow that reopens the sidebar
        self.assertRegex(css, r'stExpandSidebarButton"\], \[data-testid="stSidebarCollapsedControl"\], \[data-testid="collapsedControl"\] \{\s*visibility: visible')
        self.assertIn("position: fixed", css)

    def test_three_graphs_are_laid_out_side_by_side(self):
        _, o = run_page(flow=10, head=40)
        self.assertIn(3, o["cols"])

    def test_between_two_curves_picks_the_upper_curve(self):
        text, _ = run_page(flow=10, head=30)
        self.assertIn("Green curve (curve 3)", text)
        self.assertIn("155", text)
        self.assertIn("3.3", text)

    def test_no_fit_message_and_no_pump(self):
        text, _ = run_page(flow=10, head=60)
        self.assertIn("NO FIT", text)
        self.assertNotIn("Selected pump", text)

    def test_units_are_converted(self):
        text, _ = run_page(flow=2.7778, flow_unit="L/s (LPS)", head=131.2336, head_unit="ft")
        self.assertIn("Blue curve (curve 1)", text)         # 10 m3/hr at 40 m
        text, _ = run_page(flow=166.6667, flow_unit="L/min", head=30)
        self.assertIn("Green curve (curve 3)", text)        # 166.67 L/min = 10 m3/hr, 30 m
        text, _ = run_page(flow=600, flow_unit="L/min", head=30)
        self.assertIn("NO FIT", text)                       # 600 L/min = 36 m3/hr, beyond every curve

    def test_a_division_must_be_selected_first(self):
        text, o = run_page(div=None)
        self.assertIn("Select a <b>division</b>", text)
        self.assertNotIn("Selected pump", text)
        self.assertEqual(o["division_options"], ["Division 3"])      # the dropdown lists the folders found

    def test_empty_sp_gr_keeps_the_existing_power(self):
        text, _ = run_page(flow=10, head=40, sp_gr=None)
        for want in ("3.26", "4.07", "5.46"):
            self.assertIn(want, text, want)
        self.assertNotIn("multiplied by SP. GR.", text)

    def test_entered_sp_gr_corrects_the_power_only(self):
        text, _ = run_page(flow=10, head=40, sp_gr=0.8)
        for want in ("2.76", "3.45", "4.62", "multiplied by SP. GR. 0.8", "Blue curve (curve 1)", "175"):
            self.assertIn(want, text, want)
        self.assertNotIn("5.46", text)

    def test_sp_gr_zero_is_rejected(self):
        text, _ = run_page(flow=10, head=40, sp_gr=0.0)
        self.assertIn("SP. GR. must be greater than zero", text)
        self.assertNotIn("Selected pump", text)

    def test_waits_for_the_button(self):
        text, _ = run_page(submit=False)
        self.assertIn("press <b>SELECT PUMP</b>", text)
        self.assertNotIn("Selected pump", text)


def synthetic(name, rpm, power_scale, head_scale=1.0, impeller=170):
    """A small made-up graph: one curve, so the selected power is easy to predict. kW at 10 m3/hr = 2 * power_scale."""
    c = dict(curve_no=1, colour="blue", impeller_mm=impeller, flow=[0.0, 10.0, 20.0],
             head=[60 * head_scale, 50 * head_scale, 30 * head_scale],
             power=[1 * power_scale, 2 * power_scale, 3 * power_scale], eff=[0, 60, 50], bep_flow=10, peak_eff=60)
    return dict(model=name, rpm=rpm, division="D", curves=[c], _file=f"{name}.pdf", pump_size="x")


@unittest.skipUnless(HAVE_POPPLER, "poppler (pdftoppm) not installed")
class NotesAndPdfButton(unittest.TestCase):
    REMOVED = ("best-efficiency flow", "Curves are for", "graph values may not apply", "sp. gr. 1.0", "Graph readings are approximate",
               "about 0.5 m of head", "do not match the gridlines")

    def test_the_four_messages_are_no_longer_shown(self):
        for head in (40, 30, 9):                                    # different distances from the best-efficiency flow
            text, _ = run_page(flow=10, head=head)
            for gone in self.REMOVED:
                self.assertNotIn(gone, text, gone)
        text, _ = run_page(flow=21, head=10)                         # far above the best-efficiency flow
        self.assertNotIn("best-efficiency flow", text)

    def test_sp_gr_note_is_kept(self):
        text, _ = run_page(flow=10, head=40, sp_gr=0.8)
        self.assertIn("multiplied by SP. GR. 0.8", text)

    def test_axis_mismatch_notes_are_hidden_but_skipped_files_and_other_notes_stay(self):
        probs = [
            {"file": "a.pdf", "kind": "note", "message": "power: axis numbers do not match the gridlines (x 5/6, y 4/5)"},
            {"file": "a.pdf", "kind": "note", "message": "eff: axis numbers do not match the gridlines (x 5/6, y 4/5)"},
            {"file": "b.pdf", "kind": "error", "message": "no gridlines found in a plot"},
            {"file": "c.pdf", "kind": "error", "message": "power: axis numbers do not match the gridlines (x 1/6, y 4/5)"},
            {"file": "d.pdf", "kind": "note", "message": "same graph as e.pdf; ignored"},
            {"file": "e.pdf", "kind": "note", "message": "rpm taken from the file name (2900)"},
        ]
        real = (gl.discover, gl.read_division)
        gl.read_division = lambda name, root=None: ([synthetic("P1", 2900, 1)], probs)
        gl.discover = lambda root=None: {"D": ["x"]}
        try:
            text, _ = run_page(div="D", flow=10, head=40)
        finally:
            gl.discover, gl.read_division = real
        self.assertNotIn("a.pdf", text)
        self.assertIn("b.pdf", text)
        self.assertIn("no gridlines found in a plot (file skipped)", text)
        self.assertIn("c.pdf", text)                                  # a skipped file is always reported
        self.assertIn("(file skipped)", text)
        self.assertIn("d.pdf", text)
        self.assertIn("rpm taken from the file name", text)

    def test_one_result_gets_one_numbered_button_and_the_full_export(self):
        _, o = run_page(flow=10, head=40)
        self.assertEqual([d["label"] for d in o["downloads"]], ["Download selected pump", "Export PDF"])
        self.assertTrue(o["downloads"][0]["data"]().startswith(b"%PDF"))
        d = o["downloads"][-1]
        self.assertEqual((d["label"], d["mime"]), ("Export PDF", "application/pdf"))
        self.assertTrue(d["file_name"].endswith(".pdf") and "CE-25-180" in d["file_name"] and "175mm" in d["file_name"])
        self.assertTrue(d["data"]().startswith(b"%PDF"))

    def test_the_button_exports_all_three_suggested_pumps_in_ranking_order(self):
        import io
        import pdfplumber
        real = (gl.discover, gl.read_division)
        ms = [synthetic("P3", 2900, 3), synthetic("P1", 2900, 1), synthetic("P2", 2900, 2), synthetic("P4", 2900, 4)]
        gl.discover = lambda root=None: {"D": ["x"]}
        gl.read_division = lambda name, root=None: (ms, [])
        try:
            _, o = run_page(div="D", flow=10, head=40, sp_gr=0.8)
        finally:
            gl.discover, gl.read_division = real
        self.assertEqual([d["label"] for d in o["downloads"]], ["Download selected pump", "Export PDF"])
        for i, name in enumerate(("P1", "P2", "P3")):                    # the open tab decides: that pump's single page only
            gl.discover, gl.read_division = (lambda root=None: {"D": ["x"]}), (lambda name, root=None: (ms, []))
            try:
                one = run_page(div="D", flow=10, head=40, sp_gr=0.8, open_tab=i)[1]["downloads"][0]
            finally:
                gl.discover, gl.read_division = real
            self.assertTrue(one["file_name"].endswith(f"mm_{i + 1}.pdf"), one["file_name"])
            with pdfplumber.open(io.BytesIO(one["data"]())) as pdf:
                self.assertEqual(len(pdf.pages), 1)
                text = pdf.pages[0].extract_text().replace("Pump selection", "")
            self.assertIn(name, text)
            for other in {"P1", "P2", "P3", "P4"} - {name}:
                self.assertNotIn(other, text)
            self.assertNotIn("Rank", text)
        d = o["downloads"][-1]
        self.assertEqual(d["file_name"], "pump_selection_top3.pdf")
        with pdfplumber.open(io.BytesIO(d["data"]())) as pdf:
            texts = [" ".join(pg.extract_text().split()) for pg in pdf.pages]
        self.assertEqual(len(texts), 4)                                  # three pump pages + the comparison page
        for t, name in zip(texts[:3], ("P1", "P2", "P3")):
            self.assertIn(f"Pump model {name}", t)
            self.assertIn("SP. GR. 0.8 (entered", t)
        self.assertIn("Recommended Top 3 Pumps", texts[3])
        self.assertFalse(any("P4" in t.replace("Pump selection", "") for t in texts))

    def test_no_fit_has_no_export_button(self):
        _, o = run_page(flow=10, head=500)
        self.assertNotIn("downloads", o)

    def test_sp_gr_and_model_inputs_live_in_the_optional_input_dropdown(self):
        _, o = run_page(flow=10, head=40)
        self.assertEqual(o["expanders"], ["Optional Input", "Selection rules"])
        self.assertEqual(o["where"]["SP. GR."], "Optional Input")
        self.assertEqual(o["where"]["Model (optional)"], "Optional Input")
        self.assertIsNone(o["where"]["Required flow"])
        self.assertIsNone(o["where"]["Required head"])


class ThreePlots(unittest.TestCase):
    """plot_curves() with the real plotly: head, power and efficiency, each with only the selected curve."""

    @classmethod
    def setUpClass(cls):
        try:
            import plotly.graph_objects as go
        except ImportError:
            raise unittest.SkipTest("plotly not installed")
        import duty_graphs
        cls.ns = {"plot_curves": duty_graphs.plot_curves}

    def model(self):
        m = synthetic("M", 2900, 1)
        other = dict(m["curves"][0], curve_no=2, colour="red", eff=[0, 40, 30])
        m["curves"].append(other)
        return m

    def test_all_three_plots_show_only_the_selected_curve_and_the_duty_point(self):
        m = self.model()
        figs = self.ns["plot_curves"](m, 1, 10, 40, 2.0, None, 60.0)
        self.assertEqual(len(figs), 3)
        self.assertEqual([f.layout.title.text for f in figs], ["Head (m)", "Power (kW)", "Efficiency (%)"])
        for f in figs:
            lines = [t for t in f.data if t.mode == "lines"]
            self.assertEqual(len(lines), 1)
            self.assertIn("blue", lines[0].name)
            self.assertEqual([t.name for t in f.data if t.mode == "markers"], ["Duty point"])
        self.assertEqual(list(figs[2].data[0].y), [0, 60, 50])                    # blue's efficiency, not red's
        self.assertEqual(figs[2].data[1].y[0], 60.0)

    def test_efficiency_plot_is_not_affected_by_sp_gr_but_power_is(self):
        m = self.model()
        plain = self.ns["plot_curves"](m, 1, 10, 40, 2.0, None, 60.0)
        scaled = self.ns["plot_curves"](m, 1, 10, 40, 1.6, 0.8, 60.0)
        self.assertEqual(list(plain[2].data[0].x), list(scaled[2].data[0].x))
        self.assertEqual(list(plain[2].data[0].y), list(scaled[2].data[0].y))
        self.assertEqual(list(plain[0].data[0].y), list(scaled[0].data[0].y))
        self.assertEqual(list(scaled[1].data[0].x), [0.0, 8.0, 16.0])

    def test_missing_efficiency_or_value_does_not_break_the_plots(self):
        m = self.model()
        m["curves"][0]["eff"] = None
        figs = self.ns["plot_curves"](m, 1, 10, 40, 2.0, None, None)
        self.assertEqual(len(figs), 3)
        self.assertEqual(len(figs[2].data), 0)


class TopThree(unittest.TestCase):
    """Top 3 by final power, lowest first; the first is the default; fewer than three are all shown; none -> NO FIT."""

    def use(self, models):
        real = (gl.discover, gl.read_division)
        gl.discover = lambda root=None: {"D": ["x"]}
        gl.read_division = lambda name, root=None: (models, [])
        self.addCleanup(lambda: (setattr(gl, "discover", real[0]), setattr(gl, "read_division", real[1])))

    def models(self):
        return [synthetic("P5", 2900, 5), synthetic("P1", 2900, 1), synthetic("P3", 2900, 3), synthetic("P4", 2900, 4),
                synthetic("P2", 2900, 2), synthetic("TOOWEAK", 2900, 0.1, head_scale=0.5)]     # TOOWEAK cannot reach 40 m

    def test_only_the_three_lowest_power_models_in_ranking_order(self):
        self.use(self.models())
        text, o = run_page(div="D", flow=10, head=40)
        self.assertEqual([t.split()[1] for t in o["tabs"]], ["P1", "P2", "P3"])        # lowest power first, default tab
        self.assertEqual(text.count("Selected pump"), 1)
        self.assertLess(text.index("P1"), text.index("P2"))
        self.assertLess(text.index("P2"), text.index("P3"))
        for out in ("P4", "P5", "TOOWEAK"):
            self.assertNotIn(f'<div class="model">{out}</div>', text)
        self.assertIn("Alternative pump · rank 2", text)
        self.assertIn("Alternative pump · rank 3", text)
        self.assertIn("Recommended Top 3 Pumps", text)
        self.assertNotIn("lowest final power first", text)

    def test_every_model_shows_impeller_head_efficiency_and_powers(self):
        self.use(self.models())
        text, _ = run_page(div="D", flow=10, head=40)
        for want in ("170", "Head on Curve", "Efficiency at duty point", "60", "Graph power", "Final power",
                     "2.5", "3.35", "5", "6.7", "7.5", "10.05"):
            self.assertIn(want, text, want)
        self.assertEqual(text.count("Efficiency at duty point"), 3)

    def test_each_model_gets_its_own_pair_of_plots(self):
        self.use(self.models())
        _, o = run_page(div="D", flow=10, head=40)
        self.assertEqual(len(o["tabs"]), 3)

    def test_sp_gr_is_applied_to_every_model_before_ranking(self):
        # Power curves are scaled by SP. GR. first, so a flatter-but-bigger curve can change places with another.
        a = synthetic("A", 2900, 1)
        b = synthetic("B", 2900, 1)
        b["curves"][0]["power"] = [1.9, 1.9, 6.0]             # 1.9 kW at 10 m3/hr vs A's 2.0, but flat at low flow
        self.use([a, b, synthetic("C", 2900, 3)])
        _, o = run_page(div="D", flow=10, head=40, sp_gr=None)
        self.assertEqual([t.split()[1] for t in o["tabs"]], ["B", "A", "C"])
        _, o = run_page(div="D", flow=10, head=40, sp_gr=1.5)  # read at 6.67 m3/hr on the unscaled curve, then x1.5
        self.assertEqual([t.split()[1] for t in o["tabs"]], ["A", "B", "C"])

    def test_fewer_than_three_shows_all_without_tabs(self):
        self.use([synthetic("P2", 2900, 2), synthetic("P1", 2900, 1)])
        text, o = run_page(div="D", flow=10, head=40)
        self.assertEqual([t.split()[1] for t in o["tabs"]], ["P1", "P2"])
        self.use([synthetic("ONLY", 2900, 1)])
        text, o = run_page(div="D", flow=10, head=40)
        self.assertNotIn("tabs", o)
        self.assertIn("Selected pump", text)
        self.assertNotIn("Top 1 pumps", text)

    def test_none_suitable_keeps_no_fit(self):
        self.use([synthetic("P1", 2900, 1), synthetic("P2", 2900, 2)])
        text, o = run_page(div="D", flow=10, head=70)
        self.assertIn("NO FIT", text)
        self.assertNotIn("Selected pump", text)
        self.assertNotIn("tabs", o)


@unittest.skipUnless(HAVE_POPPLER, "poppler (pdftoppm) not installed")
class LibraryOnDisk(unittest.TestCase):
    """The app works from whatever folders are in the library: no code changes, no registration."""

    def use(self, layout):
        root = make_library(layout)
        real = gl.CATALOG
        gl.CATALOG = root
        self.addCleanup(lambda: (setattr(gl, "CATALOG", real), shutil.rmtree(root)))
        return root

    def test_new_divisions_appear_in_the_dropdown_automatically(self):
        self.use({"Zone 2": {"x.pdf": PDF}, "Zone 10": {"y.pdf": PDF}, "Zone 1": {"z.pdf": PDF}, "Empty": {}, "Docs": {"a.txt": b"x"}})
        text, o = run_page(div=None)
        self.assertEqual(o["division_options"], ["Zone 1", "Zone 2", "Zone 10"])
        self.assertIn("3 graphs found · 3 divisions", text)

    def test_only_the_selected_division_is_searched(self):
        self.use({"A": {"a.pdf": PDF}, "B": {"b.pdf": b"garbage"}})
        text, _ = run_page(div="A")
        self.assertIn("Selected pump", text)
        self.assertIn("searched 1 graph (A)", text)
        self.assertNotIn("b.pdf", text)                              # B was never read

    def test_an_unreadable_file_is_reported_and_the_rest_still_works(self):
        self.use({"A": {"good.pdf": PDF, "bad.png": b"not an image"}})
        text, _ = run_page(div="A")
        self.assertIn("bad.png", text)
        self.assertIn("(file skipped)", text)
        self.assertIn("Selected pump", text)

    def test_a_division_with_no_readable_graph_gives_no_recommendation(self):
        self.use({"A": {"bad.pdf": b"nope"}})
        text, _ = run_page(div="A")
        self.assertIn("No readable graphs in A", text)
        self.assertNotIn("Selected pump", text)

    def test_empty_library(self):
        self.use({"Empty": {}})
        text, _ = run_page(div=None)
        self.assertIn("No pump graphs found", text)


if __name__ == "__main__":
    unittest.main()
