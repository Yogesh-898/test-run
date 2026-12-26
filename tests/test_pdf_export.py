"""PDF export: the report holds the selected pump's details and its three graphs (selected curve only)."""
import io
import os
import sys
import unittest

import pdfplumber

from helpers import HAVE_POPPLER, SCRIPTS

sys.path.insert(0, SCRIPTS)
import graph_library as gl  # noqa: E402
import pdf_export  # noqa: E402
import select_pump as sp  # noqa: E402


def model(**kw):
    c1 = dict(curve_no=1, colour="blue", impeller_mm=175, flow=[0.0, 10.0, 20.0], head=[60.0, 50.0, 30.0],
              power=[1.0, 2.0, 3.0], eff=[0, 60, 50], bep_flow=10, peak_eff=60)
    c2 = dict(c1, curve_no=2, colour="red", impeller_mm=150, head=[40.0, 33.0, 20.0], power=[0.5, 1.0, 1.5])
    m = dict(model="CE-25-180", rpm=2900, division="Division 3", curves=[c1, c2], _file="CE.pdf",
             pump_size="32 mm x 25 mm", sp_gr="1.0")
    m.update(kw)
    return m


def pages(pdf_bytes):
    """[(text, images, width, height)] for every page."""
    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
        return [(pg.extract_text(), pg.images, pg.width, pg.height) for pg in pdf.pages]


def read(pdf_bytes):
    """Text and image count of a one-page PDF."""
    pgs = pages(pdf_bytes)
    assert len(pgs) == 1, "a single pump should give one page"
    return pgs[0][0], len(pgs[0][1])


def pdf_one(m, r, q, h, sp_gr=None):
    return pdf_export.make_pdf([(m, r)], q, h, sp_gr)


class Pdf(unittest.TestCase):
    def test_all_details_and_three_graphs_are_in_the_pdf(self):
        m = model()
        r = sp.select(m, 10, 40)                                    # blue curve (50 m at 10 m3/hr), 2 kW
        text, n_img = read(pdf_one(m, r, 10, 40))
        flat = " ".join(text.split())
        for want in ("Pump selection report", "CE-25-180", "32 mm x 25 mm", "175 mm", "Blue (curve 1)",
                     "SP. GR. 1 (from the graph, no correction)", "Duty flow 10 m³/hr", "Duty head (required) 40 m",
                     "Available head 50 m", "margin 10 m", "Efficiency at duty point 60 %", "Graph power 2 kW",
                     "Final power 2.5 kW", "Horse Power (HP) 3.35 HP", "÷ 0.746", "Division 3"):
            self.assertIn(want, flat, want)
        self.assertEqual(n_img, 3)

    def test_values_in_the_pdf_equal_the_selection_result(self):
        m = model()
        r = sp.select(m, 10, 40, 0.8)
        flat = " ".join(read(pdf_one(m, r, 10, 40, 0.8))[0].split())
        self.assertIn(f"Graph power {r['power_graph_kw']:g} kW", flat)
        self.assertIn(f"Final power {r['final_power_kw']:g} kW", flat)
        self.assertIn(f"Horse Power (HP) {r['final_power_hp']:g} HP", flat)
        self.assertIn("SP. GR. 0.8 (entered, applied to the power graph)", flat)

    def test_pdf_describes_the_curve_that_was_selected_not_another(self):
        m = model()
        r = sp.select(m, 10, 30)                                    # 30 m: red curve gives 33 m, blue 50 m -> red (lowest curve >= H)
        self.assertEqual(r["curve_no"], 2)
        flat = " ".join(read(pdf_one(m, r, 10, 30))[0].split())
        self.assertIn("150 mm", flat)
        self.assertIn("Red (curve 2)", flat)
        self.assertNotIn("175 mm", flat)

    def test_graphs_show_only_the_selected_curve_with_the_corrected_power(self):
        calls = []
        real = pdf_export.plt.subplots

        def spy(*a, **k):
            fig, ax = real(*a, **k)
            calls.append(ax)
            return fig, ax
        pdf_export.plt.subplots = spy
        try:
            m = model()
            r = sp.select(m, 10, 40, 0.8)
            pdf_one(m, r, 10, 40, 0.8)
        finally:
            pdf_export.plt.subplots = real
        self.assertEqual(len(calls), 3)
        for ax in calls:                                            # one curve line + the vertical duty line; no other curves
            curves = [ln for ln in ax.lines if len(ln.get_xdata()) == 3]
            self.assertEqual(len(curves), 1)
        head, power, eff = (ax.lines[0] for ax in calls)
        self.assertEqual(list(head.get_xdata()), [0.0, 10.0, 20.0])
        self.assertEqual(list(power.get_xdata()), [0.0, 8.0, 16.0])             # flow x SP. GR.
        self.assertEqual([round(v, 2) for v in power.get_ydata()], [0.8, 1.6, 2.4])   # power x SP. GR.
        self.assertEqual(list(eff.get_ydata()), [0, 60, 50])                    # efficiency untouched
        self.assertEqual(list(eff.get_xdata()), [0.0, 10.0, 20.0])

    def test_missing_efficiency_and_values_do_not_break_the_report(self):
        m = model()
        m["curves"][0]["eff"] = None
        m.pop("pump_size"); m["sp_gr"] = None
        r = sp.select(m, 10, 40)
        text, n_img = read(pdf_one(m, r, 10, 40))
        flat = " ".join(text.split())
        self.assertIn("Efficiency at duty point unclear", flat)
        self.assertEqual(n_img, 3)

    def test_file_name(self):
        r = sp.select(model(), 10, 40)
        self.assertEqual(pdf_export.pdf_name([r]), "pump_selection_CE-25-180_175mm.pdf")
        self.assertEqual(pdf_export.pdf_name([r, r, r]), "pump_selection_top3.pdf")


def three():
    ms = [model(model=f"P{i}", curves=[dict(model()["curves"][0], impeller_mm=170 + i, power=[i, 2.0 * i, 3.0 * i])])
          for i in (3, 1, 2)]
    res = sp.rank([sp.select(m, 10, 40) for m in ms])
    by = {x["model"]: m for x, m in zip([sp.select(m, 10, 40) for m in ms], ms)}
    return [(by[r["model"]], r) for r in res]


class OnePumpDownload(unittest.TestCase):
    def test_each_pdf_is_one_page_with_nothing_about_the_other_two(self):
        entries = three()
        for n, (m, r) in enumerate(entries, 1):
            text, images = read(pdf_one(m, r, 10, 40))                   # read() also checks there is one page
            self.assertGreaterEqual(images, 1)                           # its own graph
            self.assertIn(r["model"], text)
            for _, other in entries:
                if other is not r:
                    self.assertNotIn(other["model"], text)
            for gone in ("Rank", "Recommended Top 3", "Adjusted", "Calculated"):
                self.assertNotIn(gone, text)
            self.assertTrue(pdf_export.pdf_name([r], n).endswith(f"_{n}.pdf"))


class ThreePages(unittest.TestCase):
    def setUp(self):
        self.entries = three()
        self.all_pgs = pages(pdf_export.make_pdf(self.entries, 10, 40))
        self.pgs = self.all_pgs[:3]                                         # pages 1-3: one pump each

    def test_one_a4_page_per_model_in_ranking_order(self):
        self.assertEqual([r["model"] for _, r in self.entries], ["P1", "P2", "P3"])
        self.assertEqual(len(self.all_pgs), 4)                              # three pumps + the comparison page
        for (text, _, w, h), (_, r) in zip(self.pgs, self.entries):
            self.assertAlmostEqual(h, 841.89, delta=1)                   # A4 portrait
            self.assertAlmostEqual(w, 595.28, delta=1)
            flat = " ".join(text.split())
            self.assertIn(f"Pump model {r['model']}", flat)
            self.assertEqual(sum(f"Pump model P{i}" in flat for i in (1, 2, 3)), 1)      # only its own model on the page

    def test_each_page_has_the_complete_results_and_details(self):
        for i, ((text, _, _, _), (m, r)) in enumerate(zip(self.pgs, self.entries), 1):
            flat = " ".join(text.split())
            for want in (f"rank {i} of 3", f"Rank (lowest final power) {i} of 3", "32 mm x 25 mm", f"{r['impeller_mm']} mm",
                         "SP. GR.", "Duty flow 10 m³/hr", "Duty head (required) 40 m", f"Available head {r['head_available_m']:g} m",
                         "Efficiency at duty point 60 %", f"Graph power {r['power_graph_kw']:g} kW",
                         f"Final power {r['final_power_kw']:g} kW", f"Horse Power (HP) {r['final_power_hp']:g} HP"):
                self.assertIn(want, flat, want)

    def test_graphs_are_stacked_in_rows_large_and_inside_the_page(self):
        for text, imgs, w, h in self.pgs:
            self.assertEqual(len(imgs), 3)
            imgs = sorted(imgs, key=lambda im: im["top"])                   # head, power, efficiency from the top
            self.assertEqual(len({round(im["x0"]) for im in imgs}), 1)       # one column: stacked rows
            for a, b in zip(imgs, imgs[1:]):
                self.assertLessEqual(a["bottom"], b["top"] + 0.5)           # no overlap
            for im in imgs:
                self.assertGreaterEqual(im["x0"], 0)
                self.assertLessEqual(im["x1"], w)
                self.assertGreaterEqual(im["top"], 0)
                self.assertLessEqual(im["bottom"], h)
                self.assertGreater(im["x1"] - im["x0"], 500)                # full page width (> 17.6 cm)
                self.assertGreater(im["bottom"] - im["top"], 200)           # > 7 cm tall
            self.assertGreater((imgs[-1]["bottom"] - imgs[0]["top"]) / h, 0.7)   # the graphs fill most of the page

    def test_page_four_is_the_full_comparison_and_fills_the_page(self):
        text, imgs, w, h = self.all_pgs[3]
        flat = " ".join(text.split())
        self.assertIn("Recommended Top 3 Pumps", flat)
        self.assertEqual(len(imgs), 0)
        for want in ("Rank (lowest final power) 1 of 3 2 of 3 3 of 3", "#1 · P1", "#2 · P2", "#3 · P3", "Division", "Pump size",
                     "RPM", "Impeller diameter", "Curve", "Head available", "Graph power (kW)", "Final power (kW)",
                     "Horse Power (HP)", "Efficiency at duty point"):
            self.assertIn(want, flat, want)
        for _, r in self.entries:
            self.assertIn(f"{r['final_power_kw']:g}", flat)
        with pdfplumber.open(io.BytesIO(pdf_export.make_pdf(self.entries, 10, 40))) as pdf:
            tb = pdf.pages[3].find_tables()[0].bbox
        self.assertGreater((tb[3] - tb[1]) / h, 0.7)                        # table fills most of the page height
        self.assertGreater((tb[2] - tb[0]) / w, 0.9)
        self.assertGreaterEqual(tb[0], 0); self.assertLessEqual(tb[2], w); self.assertLessEqual(tb[3], h)

    def test_two_and_one_model_give_two_and_one_pages(self):
        self.assertEqual(len(pages(pdf_export.make_pdf(self.entries[:2], 10, 40))), 3)      # 2 pumps + comparison
        self.assertEqual(len(pages(pdf_export.make_pdf(self.entries[:1], 10, 40))), 1)


@unittest.skipUnless(HAVE_POPPLER, "poppler (pdftoppm) not installed")
class OnTheCatalog(unittest.TestCase):
    def test_real_graph_selection_exports(self):
        m = gl.read_division("Division 3")[0][0]
        r = sp.select(m, 10, 40)
        flat = " ".join(read(pdf_one(m, r, 10, 40))[0].split())
        for want in ("CE-25-180", "175 mm", "Graph power 3.26 kW", "Final power 4.07 kW", "Horse Power (HP) 5.46 HP"):
            self.assertIn(want, flat, want)


if __name__ == "__main__":
    unittest.main()
