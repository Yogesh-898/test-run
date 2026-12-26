"""Selection constraints, checked on the real catalog (CE-25-180 @ 2900 rpm, Division 3)."""
import json
import os
import shutil
import subprocess
import sys
import unittest

from helpers import HAVE_POPPLER, ROOT

import graph_library as gl  # noqa: E402
import select_pump as sp  # noqa: E402

DIVISIONS = gl.discover()
CATALOG = []
if HAVE_POPPLER:
    for _d in DIVISIONS:
        CATALOG += gl.read_division(_d)[0]
CE = next((m for m in CATALOG if m["model"] == "CE-25-180"), None)


def pick(q, h):
    return sp.select(CE, q, h)


class Ranking(unittest.TestCase):
    def mk(self, name, scale):
        c = dict(curve_no=1, colour="blue", impeller_mm=170, flow=[0.0, 10.0, 20.0], head=[60, 50, 30],
                 power=[scale, 2 * scale, 3 * scale], eff=[0, 60, 50])
        return dict(model=name, rpm=2900, division="D", curves=[c])

    def test_rank_keeps_the_three_lowest_final_power_in_order(self):
        res = [sp.select(self.mk(n, s), 10, 40) for n, s in (("E", 5), ("B", 2), ("A", 1), ("D", 4), ("C", 3))]
        top = sp.rank([r for r in res if r])
        self.assertEqual([r["model"] for r in top], ["A", "B", "C"])
        self.assertEqual([r["final_power_kw"] for r in top], [2.5, 5.0, 7.5])
        self.assertEqual(top, sorted(top, key=lambda r: r["final_power_kw"]))

    def test_fewer_than_three_returns_all_and_none_returns_nothing(self):
        res = [sp.select(self.mk(n, s), 10, 40) for n, s in (("B", 2), ("A", 1))]
        self.assertEqual([r["model"] for r in sp.rank(res)], ["A", "B"])
        self.assertEqual(sp.rank([]), [])
        self.assertIsNone(sp.select(self.mk("X", 1), 10, 70))                    # above the curve: not suitable

    def test_equal_final_power_has_a_fixed_order(self):
        res = [sp.select(self.mk(n, 1), 10, 40) for n in ("Z", "M", "A")]
        self.assertEqual([r["model"] for r in sp.rank(res)], ["A", "M", "Z"])
        self.assertEqual([r["model"] for r in sp.rank(list(reversed(res)))], ["A", "M", "Z"])

    def test_sp_gr_is_applied_to_every_model_before_ranking(self):
        a, b = self.mk("A", 1), self.mk("B", 1)
        b["curves"][0]["power"] = [1.9, 1.9, 6.0]
        for sg, want in ((None, ["B", "A"]), (1.5, ["A", "B"])):
            res = [sp.select(m, 10, 40, sg) for m in (a, b)]
            self.assertEqual([r["model"] for r in sp.rank(res)], want, sg)


@unittest.skipUnless(HAVE_POPPLER, "poppler (pdftoppm) not installed")
class SpGr(unittest.TestCase):
    """Optional SP. GR.: flow and power of the power plot are multiplied by it before the power is interpolated."""

    def test_empty_is_unchanged(self):
        base = pick(10, 40)
        self.assertEqual(sp.select(CE, 10, 40, None), base)
        self.assertEqual(sp.select(CE, 10, 40), base)
        self.assertEqual((base["power_graph_kw"], base["final_power_kw"], base["final_power_hp"]), (3.26, 4.07, 5.46))

    def test_entered_value_scales_flow_and_power_before_interpolation(self):
        c = CE["curves"][0]                                    # blue is the chosen curve at 10 m3/hr, 40 m
        for sg in (0.8, 1.2):
            want = round(sp.interp([x * sg for x in c["flow"]], [y * sg for y in c["power"]], 10), 2)
            r = sp.select(CE, 10, 40, sg)
            self.assertEqual(r["power_graph_kw"], want)
            self.assertEqual(r["final_power_kw"], round(want * 1.25, 2))          # 25% allowance unchanged
            self.assertEqual(r["final_power_hp"], round(r["final_power_kw"] / 0.746, 2))
        self.assertEqual(sp.select(CE, 10, 40, 0.8)["power_graph_kw"], 2.76)

    def test_head_efficiency_and_curve_choice_are_not_affected(self):
        a, b = pick(10, 40), sp.select(CE, 10, 40, 0.8)
        for k in ("colour", "impeller_mm", "curve_no", "head_available_m", "head_margin_m", "efficiency_at_duty_pct"):
            self.assertEqual(a[k], b[k], k)

    def test_corrected_power_plot_that_does_not_reach_the_flow_is_not_extrapolated(self):
        self.assertIsNotNone(pick(20, 20))
        self.assertIsNone(sp.select(CE, 20, 20, 0.5))          # power plot now ends near 10.9 m3/hr

    def test_curves_are_not_modified(self):
        before = [list(c["power"]) for c in CE["curves"]]
        sp.select(CE, 10, 40, 0.8)
        self.assertEqual(before, [c["power"] for c in CE["curves"]])


@unittest.skipUnless(HAVE_POPPLER, "poppler (pdftoppm) not installed")
class Rules(unittest.TestCase):
    def test_between_two_curves_takes_the_upper_one(self):
        r = pick(10, 30)            # green 31.1 m is above, purple 26.4 m is below -> green
        self.assertEqual((r["colour"], r["impeller_mm"]), ("green", 155))
        r = pick(10, 40)            # blue 42.2 m above, red 38.7 m below -> blue
        self.assertEqual((r["colour"], r["impeller_mm"]), ("blue", 175))
        r = pick(15, 25)            # green 26.1 m above, purple 21.8 m below -> green
        self.assertEqual(r["colour"], "green")

    def test_below_the_lowest_curve_uses_the_lowest_curve(self):
        r = pick(10, 20)            # purple 26.4 m is above the point and there is no curve below it
        self.assertEqual((r["colour"], r["impeller_mm"]), ("purple", 145))

    def test_no_fit_above_top_curve_or_outside_flow_range(self):
        self.assertIsNone(pick(10, 50))        # above the blue curve (42 m)
        self.assertIsNone(pick(25, 20))        # beyond every curve's last flow
        self.assertIsNone(pick(22.5, 15))      # only purple reaches 22.5 m3/hr and it is below 15 m there

    def test_impeller_follows_the_legend_colour(self):
        sizes = {c["colour"]: c["impeller_mm"] for c in CE["curves"]}
        self.assertEqual(sizes, {"blue": 175, "red": 165, "green": 155, "purple": 145})

    def test_final_power_is_graph_power_plus_25_percent(self):
        r = pick(10, 30)
        self.assertAlmostEqual(r["final_power_kw"], r["power_graph_kw"] * 1.25, places=6)
        self.assertAlmostEqual(r["final_power_hp"], r["final_power_kw"] / 0.746, delta=0.006)
        self.assertEqual(r["power_graph_kw"], 2.64)
        self.assertEqual(r["final_power_kw"], 3.3)
        self.assertEqual(r["final_power_hp"], 4.42)

    def test_head_margin_is_never_negative(self):
        for q in (2, 5, 10, 15, 20):
            for h in (10, 20, 30, 40):
                r = pick(q, h)
                if r:
                    self.assertGreaterEqual(r["head_margin_m"], 0)


@unittest.skipUnless(HAVE_POPPLER, "poppler (pdftoppm) not installed")
class Division(unittest.TestCase):
    def run_cli(self, *args):
        p = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "select_pump.py"), *args],
                           capture_output=True, text=True)
        return p.returncode, json.loads(p.stdout)

    def test_graph_is_only_used_for_division_3(self):
        self.assertEqual(CE["division"], "Division 3")
        code, out = self.run_cli("10", "30", "--division", "Division 3")
        self.assertEqual((code, out["status"], out["divisions_searched"]), (0, "OK", ["Division 3"]))
        code, out = self.run_cli("10", "30", "--division", "division 3")      # case does not matter
        self.assertEqual(code, 0)
        code, out = self.run_cli("10", "30", "--division", "Division 1")
        self.assertEqual((code, out["status"]), (3, "UNKNOWN_DIVISION"))

    def test_a_division_must_be_chosen(self):
        code, out = self.run_cli("10", "30")
        self.assertEqual((code, out["status"]), (3, "DIVISION_REQUIRED"))
        self.assertIn("Division 3", out["divisions"])

    def test_graphs_of_other_divisions_are_never_searched(self):
        from helpers import PDF, make_library
        root = make_library({"A": {"CE-25-180-2900.pdf": PDF}, "B": {"other.pdf": b"not a graph"}})
        self.addCleanup(shutil.rmtree, root)
        code, out = self.run_cli("10", "30", "--division", "B", "--catalog", root)
        self.assertEqual((code, out["status"]), (2, "CATALOG_EMPTY"))        # B has nothing readable; A is NOT used instead
        code, out = self.run_cli("10", "30", "--division", "A", "--catalog", root)
        self.assertEqual((code, out["status"]), (0, "OK"))


@unittest.skipUnless(HAVE_POPPLER, "poppler (pdftoppm) not installed")
class CatalogIntegrity(unittest.TestCase):
    """Guards every graph that gets added later (up to 21)."""

    def test_each_graph_is_well_formed(self):
        for m in CATALOG:
            self.assertTrue(m.get("model") and m.get("rpm"), m.get("_file"))
            sizes = [c["impeller_mm"] for c in m["curves"]]
            self.assertTrue(all(sizes), f"{m['model']}: a curve has no impeller size")
            self.assertEqual(sizes, sorted(sizes, reverse=True), f"{m['model']}: impeller sizes not descending")
            for c in m["curves"]:
                n = len(c["flow"])
                self.assertEqual((len(c["head"]), len(c["power"])), (n, n))
                self.assertEqual(c["flow"], sorted(c["flow"]))
                self.assertGreater(c["head"][0], c["head"][-1])

    def test_every_graph_carries_the_name_of_its_folder(self):
        for m in CATALOG:
            self.assertEqual(m["division"], os.path.dirname(m["_file"]))


if __name__ == "__main__":
    unittest.main()
