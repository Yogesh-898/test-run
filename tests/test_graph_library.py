import os
import shutil
import time
import unittest

from helpers import HAVE_OCR, HAVE_POPPLER, PDF, image_copies, make_library

import graph_library as gl  # noqa: E402


@unittest.skipUnless(HAVE_POPPLER, "poppler (pdftoppm) not installed")
class Discovery(unittest.TestCase):
    def setUp(self):
        self.root = make_library({
            "Division 2": {"a.pdf": PDF, "notes.txt": b"x", "data.json": b"{}", "sheet.xlsx": b"x"},
            "Division 10": {"b.PDF": PDF},                       # capital extension
            "Division 1": {"c.png": b"not really a png"},
            "Empty": {},
            "Only unsupported": {"readme.md": b"hi", "x.docx": b"x"},
            ".hidden": {"d.pdf": PDF},
        })
        open(os.path.join(self.root, "loose.pdf"), "wb").close()  # a file directly in the root is not in a division
        self.addCleanup(shutil.rmtree, self.root)

    def test_only_folders_with_pdf_png_jpg_are_divisions_in_natural_order(self):
        self.assertEqual(list(gl.discover(self.root)), ["Division 1", "Division 2", "Division 10"])

    def test_unsupported_files_are_ignored(self):
        files = gl.discover(self.root)["Division 2"]
        self.assertEqual([os.path.basename(f) for f in files], ["a.pdf"])

    def test_extension_is_case_insensitive(self):
        self.assertEqual([os.path.basename(f) for f in gl.discover(self.root)["Division 10"]], ["b.PDF"])

    def test_a_new_folder_and_file_appear_without_any_registration(self):
        before = set(gl.discover(self.root))
        os.makedirs(os.path.join(self.root, "Brand new"))
        self.assertEqual(set(gl.discover(self.root)), before)   # still empty -> still ignored
        shutil.copyfile(PDF, os.path.join(self.root, "Brand new", "x.pdf"))
        self.assertEqual(set(gl.discover(self.root)) - before, {"Brand new"})

    def test_missing_library_folder(self):
        self.assertEqual(gl.discover(os.path.join(self.root, "nope")), {})


@unittest.skipUnless(HAVE_POPPLER, "poppler (pdftoppm) not installed")
class Reading(unittest.TestCase):
    def tearDown(self):
        shutil.rmtree(getattr(self, "root", "."), ignore_errors=True) if hasattr(self, "root") else None

    def test_graphs_are_read_straight_from_the_pdf(self):
        self.root = make_library({"Division 3": {"CE-25-180-2900.pdf": PDF}})
        models, problems = gl.read_division("Division 3", self.root)
        self.assertEqual(problems, [])
        m = models[0]
        self.assertEqual((m["model"], m["rpm"], m["division"]), ("CE-25-180", 2900.0, "Division 3"))
        self.assertEqual({c["colour"]: c["impeller_mm"] for c in m["curves"]},
                         {"blue": 175, "red": 165, "green": 155, "purple": 145})
        self.assertEqual(m["curves"][0]["head"][0], 48.96)           # blue shutoff head

    def test_only_the_requested_division_is_read(self):
        self.root = make_library({"A": {"a.pdf": PDF}, "B": {"b.pdf": b"garbage"}})
        models, problems = gl.read_division("A", self.root)
        self.assertEqual(len(models), 1)
        self.assertEqual(problems, [])                                # B's broken file was never touched
        models, problems = gl.read_division("B", self.root)
        self.assertEqual(models, [])
        self.assertEqual(problems[0]["kind"], "error")

    def test_a_broken_file_is_reported_and_the_others_still_work(self):
        self.root = make_library({"A": {"good.pdf": PDF, "bad.pdf": b"%PDF-1.4 broken", "empty.png": b""}})
        models, problems = gl.read_division("A", self.root)
        self.assertEqual(len(models), 1)
        self.assertEqual(sorted(p["file"] for p in problems if p["kind"] == "error"), ["bad.pdf", "empty.png"])

    def test_the_same_graph_twice_is_used_once(self):
        self.root = make_library({"A": {"one.pdf": PDF, "two.pdf": PDF}})
        models, problems = gl.read_division("A", self.root)
        self.assertEqual(len(models), 1)
        self.assertEqual([p["file"] for p in problems], ["two.pdf"])

    def test_unknown_division(self):
        self.root = make_library({"A": {"a.pdf": PDF}})
        models, problems = gl.read_division("Nope", self.root)
        self.assertEqual((models, problems[0]["kind"]), ([], "error"))

    def test_a_changed_file_is_read_again(self):
        self.root = make_library({"A": {"g.pdf": PDF}})
        gl.read_division("A", self.root)
        n = len(gl._CACHE)
        gl.read_division("A", self.root)
        self.assertEqual(len(gl._CACHE), n)                           # unchanged file: served from memory
        p = os.path.join(self.root, "A", "g.pdf")
        os.utime(p, (time.time() + 5, time.time() + 5))
        gl.read_division("A", self.root)
        self.assertEqual(len(gl._CACHE), n + 1)                       # changed file: read again


@unittest.skipUnless(HAVE_POPPLER and HAVE_OCR, "poppler and tesseract needed to test image graphs")
class ImageGraphs(unittest.TestCase):
    """PNG and JPG graphs are read with OCR and must give the same answer as the PDF."""

    @classmethod
    def setUpClass(cls):
        cls.pdf, _ = gl.rg.read_graph(PDF)
        cls.png_path, cls.jpg_path = image_copies()

    def check_same(self, path, head_tol):
        entry, _ = gl.rg.read_graph(path)
        self.assertEqual((entry["model"], entry["rpm"]), ("CE-25-180", 2900.0))
        self.assertEqual({c["colour"]: c["impeller_mm"] for c in entry["curves"]},
                         {"blue": 175, "red": 165, "green": 155, "purple": 145})
        for c, p in zip(entry["curves"], self.pdf["curves"]):
            self.assertEqual(c["colour"], p["colour"])
            for q in (5, 10, 15, 20):
                i = min(range(len(c["flow"])), key=lambda k: abs(c["flow"][k] - q))
                j = min(range(len(p["flow"])), key=lambda k: abs(p["flow"][k] - q))
                self.assertAlmostEqual(c["head"][i], p["head"][j], delta=head_tol)
                self.assertAlmostEqual(c["power"][i], p["power"][j], delta=0.1)
        return entry

    def test_png_matches_the_pdf(self):
        self.check_same(self.png_path, 0.3)

    def test_small_compressed_jpg_matches_the_pdf(self):
        self.check_same(self.jpg_path, 0.5)

    def test_images_work_inside_a_division_folder(self):
        root = make_library({"Pumps": {"CE-25-180-2900.png": self.png_path, "phone.jpg": self.jpg_path}})
        self.addCleanup(shutil.rmtree, root)
        models, problems = gl.read_division("Pumps", root)
        self.assertEqual(len(models), 1)                              # same model and rpm: the second file is a duplicate
        self.assertEqual(problems[0]["kind"], "note")

    def test_a_picture_that_is_not_a_graph_is_rejected_not_guessed(self):
        from PIL import Image
        blank = os.path.join(os.path.dirname(self.png_path), "blank.png")
        Image.new("RGB", (900, 1200), "white").save(blank)
        with self.assertRaises(gl.rg.GraphReadError):
            gl.rg.read_graph(blank)


class Safeguards(unittest.TestCase):
    def test_axis_numbers_survive_wrong_and_missing_ocr_labels(self):
        pos = [100, 200, 300, 400, 500, 600]
        clean = [(10, 300), (15, 400), (20, 500), (25, 600)]                      # 0 and 5 were not read
        self.assertEqual(gl.rg.infer_axis(clean, pos)[0][:2], (0.0, 25.0))
        self.assertEqual(gl.rg.infer_axis(clean + [(3, 305)], pos)[0][:2], (0.0, 25.0))   # plus a wrong label
        self.assertEqual(gl.rg.infer_axis([(10, 300), (15, 400)], pos), [])       # too little to trust

    def test_y_axis_runs_upwards_from_the_bottom_gridline(self):
        pos = [600, 500, 400, 300, 200, 100]                                      # pixel rows, bottom first
        got = gl.rg.infer_axis([(10, 500), (20, 400), (30, 300), (40, 200)], pos)
        self.assertEqual(got[0][:2], (0.0, 50.0))

    def test_a_lost_decimal_point_is_caught_by_the_efficiency_check(self):
        entry, _ = gl.rg.read_graph(PDF) if HAVE_POPPLER else (None, None)
        if entry is None:
            self.skipTest("poppler not installed")
        ok, _ = gl.rg.physical_check(entry["curves"], entry["sp_gr"])
        self.assertTrue(ok)
        for c in entry["curves"]:
            c["power"] = [p * 10 for p in c["power"]]                             # power axis read as 11..44 instead of 1.1..4.4
        ok, _ = gl.rg.physical_check(entry["curves"], entry["sp_gr"])
        self.assertFalse(ok)


if __name__ == "__main__":
    unittest.main()
