#!/usr/bin/env python3
"""Read one company pump graph (PDF, PNG or JPG) into curve data.

  python read_graph.py "references/catalog/Division 3/CE-25-180-2900.pdf"      # prints what was read

The graph layout is fixed (see references/graph_layout.md): a header table (model, rpm, impeller legend
with colour swatches) and three plots (head, power, efficiency) on one flow axis.

  PDF with a text layer: everything is read from the text layer and the page image.
  PNG / JPG (or a scanned PDF): the header text and the axis numbers are read with Tesseract OCR; the
  curves are read from the pixels. The OCR results are sanity-checked, and a graph that cannot be read
  reliably is rejected with a reason, never guessed.

Optional overrides (mainly for images when OCR is not available):
  --model --rpm --legend "blue=175,red=165,green=155,purple=145" --head 0 25 0 60 --power 0 25 1.1 4.4 --eff 0 25 0 50
"""
import argparse
import glob
import json
import os
import re
import subprocess
import sys
import tempfile

import numpy as np
from PIL import Image

DPI = 200
HUES = {"red": [(345, 360), (0, 20)], "orange": [(20, 45)], "yellow": [(45, 65)],
        "green": [(65, 160)], "blue": [(160, 250)], "purple": [(250, 320)]}
IMAGE_EXT = (".png", ".jpg", ".jpeg")
MM_TOKEN = re.compile(r"^(mm|rnm|mim|mn|rn)\.?$", re.I)


class GraphReadError(Exception):
    """The file could not be turned into reliable curve data. The message says why."""


# ----------------------------------------------------------------------------- input
def _render_pdf(path):
    """(page image array, words with pixel boxes, page text) from a PDF."""
    try:
        import pdfplumber
    except ImportError:
        raise GraphReadError("the 'pdfplumber' package is not installed")
    with tempfile.TemporaryDirectory() as tmp:
        try:
            subprocess.run(["pdftoppm", "-png", "-r", str(DPI), "-f", "1", "-l", "1", path, os.path.join(tmp, "p")],
                           check=True, capture_output=True)
        except FileNotFoundError:
            raise GraphReadError("pdftoppm (poppler) is not installed, so the PDF cannot be rendered")
        except subprocess.CalledProcessError as e:
            raise GraphReadError("the PDF could not be rendered: " + e.stderr.decode(errors="ignore").strip()[:120])
        files = sorted(glob.glob(os.path.join(tmp, "p*.png")))
        if not files:
            raise GraphReadError("the PDF has no pages")
        a = np.asarray(Image.open(files[0]).convert("RGB")).astype(int)
    try:
        with pdfplumber.open(path) as pdf:
            page = pdf.pages[0]
            s = DPI / 72.0
            words = [(w["text"], w["x0"] * s, w["x1"] * s, w["top"] * s, w["bottom"] * s) for w in page.extract_words()]
            text = page.extract_text() or ""
    except Exception as e:
        raise GraphReadError(f"the PDF could not be read: {e}")
    return a, words, text


def parse_header(text):
    t = re.sub(r"[|\[\]_]", " ", text)

    def g(pat):
        m = re.search(pat, t, re.I | re.S)
        return re.sub(r"\s+", " ", m.group(1)).strip(" :-.") if m else None
    return {
        "model": g(r"PUMP\s*MODEL\s*:?\s*(.+?)\s*PUMP\s*RPM"),
        "rpm": g(r"PUMP\s*RPM\s*:?\s*(\d+)"),
        "pump_size": g(r"PUMP\s*SIZE\s*:?\s*(.+?)\s*TEST\s*LIQUID"),
        "test_liquid": g(r"TEST\s*LIQUID\s*:?\s*([A-Za-z]+)"),
        "flange": g(r"FLANGE\s*STD\.?\s*:?\s*(.+?)\s*SP\.?\s*GR"),
        "sp_gr": g(r"SP\.?\s*GR\.?\s*:?\s*([\d.]+)"),
    }


# ----------------------------------------------------------------------------- OCR (images and scanned PDFs)
def ocr_available():
    try:
        import pytesseract
        pytesseract.get_tesseract_version()
        return True
    except Exception:
        return False


def ocr_words(arr, whitelist=None, scale=2.0, psm=11):
    """Words with boxes (in the coordinates of `arr`) found by Tesseract."""
    import pytesseract
    from pytesseract import Output
    im = Image.fromarray(arr.astype("uint8")).convert("L")
    if scale != 1.0:
        im = im.resize((max(1, int(im.width * scale)), max(1, int(im.height * scale))), Image.LANCZOS)
    cfg = f"--psm {psm}" + (f" -c tessedit_char_whitelist={whitelist}" if whitelist else "")
    d = pytesseract.image_to_data(im, config=cfg, output_type=Output.DICT)
    out = []
    for i, t in enumerate(d["text"]):
        t = t.strip()
        if t and float(d["conf"][i]) >= 0:
            out.append((t, d["left"][i] / scale, (d["left"][i] + d["width"][i]) / scale,
                        d["top"][i] / scale, (d["top"][i] + d["height"][i]) / scale))
    return out


def words_to_text(words):
    """Reading-order text from word boxes (so the header regexes work on OCR output too)."""
    if not words:
        return ""
    med = sorted(w[4] - w[3] for w in words)[len(words) // 2]
    lines = []
    for w in sorted(words, key=lambda w: (w[3] + w[4]) / 2):
        cy = (w[3] + w[4]) / 2
        if lines and abs(cy - lines[-1][0]) < 0.6 * med:
            lines[-1][1].append(w)
        else:
            lines.append([cy, [w]])
    return "\n".join(" ".join(t for t, *_ in sorted(ws, key=lambda w: w[1])) for _, ws in lines)


def whiten_lines(a, minlen_h, minlen_v):
    """Remove long dark lines (table borders) so Tesseract reads the text in the cells."""
    out = a.copy()
    dark = (a.max(2) < 150) & ((a.max(2) - a.min(2)) < 60)
    for y in range(dark.shape[0]):
        d = np.diff(np.concatenate([[0], dark[y].astype(int), [0]]))
        for s_, e_ in zip(np.where(d == 1)[0], np.where(d == -1)[0]):
            if e_ - s_ >= minlen_h:
                out[max(0, y - 1):y + 2, s_:e_] = 255
    for x in range(dark.shape[1]):
        d = np.diff(np.concatenate([[0], dark[:, x].astype(int), [0]]))
        for s_, e_ in zip(np.where(d == 1)[0], np.where(d == -1)[0]):
            if e_ - s_ >= minlen_v:
                out[s_:e_, max(0, x - 1):x + 2] = 255
    return out


def ocr_ticks(a, box):
    """Axis numbers around one plot: digits-only OCR of the two label strips, at two scales."""
    x0, x1, y0, y1 = box
    H, W, _ = a.shape
    lw = int(0.14 * (x1 - x0))
    strips = [(max(0, x0 - lw), max(0, y0 - 30), max(1, x0 - 3), min(H, y1 + 30)),          # y labels
              (max(0, x0 - 40), y1 + 3, min(W, x1 + 40), min(H, y1 + 95))]                  # x labels
    out = []
    for sc in (2.0, 3.0):
        for cx0, cy0, cx1, cy1 in strips:
            crop = a[cy0:cy1, cx0:cx1]
            if crop.size == 0:
                continue
            for t, wx0, wx1, top, bot in ocr_words(crop, whitelist="0123456789.", scale=sc):
                out.append((t.strip("."), wx0 + cx0, wx1 + cx0, top + cy0, bot + cy0))
    return out


# ----------------------------------------------------------------------------- colours
def hue_name(rgb):
    import colorsys
    r, g, b = [v / 255 for v in rgb]
    h, s, v = colorsys.rgb_to_hsv(r, g, b)
    if s < 0.22 or v < 0.35:
        return None
    deg = h * 360
    for name, rs in HUES.items():
        if any(lo <= deg <= hi for lo, hi in rs):
            return name
    return None


def curve_mask(a, name):
    r, g, b = a[..., 0] / 255, a[..., 1] / 255, a[..., 2] / 255
    mx, mn = np.maximum(np.maximum(r, g), b), np.minimum(np.minimum(r, g), b)
    d = mx - mn
    m = d > 1e-6
    dd = np.where(m, d, 1)
    rc, gc, bc = (mx - r) / dd, (mx - g) / dd, (mx - b) / dd
    hue = (np.where(mx == r, bc - gc, np.where(mx == g, 2 + rc - bc, 4 + gc - rc)) / 6.0) % 1.0 * 360
    sat = d / np.maximum(mx, 1e-6)
    ok = (sat > 0.22) & (mx > 0.35) & m
    hm = np.zeros_like(ok)
    for lo, hi in HUES[name]:
        hm |= (hue >= lo) & (hue <= hi)
    return ok & hm


def read_legend(a, words):
    """'175 mm' in the header, each matched to the colour swatch next to it: {colour: impeller mm}."""
    found = {}
    clean = lambda t: t.strip("()[]{}|.,:;_'\"")
    for i, (t0, x0, x1, top, bot) in enumerate(words):
        t = clean(t0)
        size = None
        m = re.fullmatch(r"(\d{2,4})\s*mm", t, re.I)
        if m:
            size = m.group(1)
        elif re.fullmatch(r"\d{2,4}", t) and i + 1 < len(words):
            nxt = words[i + 1]
            if MM_TOKEN.match(clean(nxt[0])) and abs(nxt[3] - top) < 0.8 * (bot - top) + 6 and nxt[1] - x1 < 30:
                size = t
        if size is None:
            continue
        yc = int((top + bot) / 2)
        band = a[max(0, yc - 2):yc + 3]
        best = None
        for x in range(int(max(2, x0 - 60)), int(min(a.shape[1] - 2, x0 + 25))):     # nearest coloured swatch on this row
            nm = hue_name(np.median(band[:, x - 1:x + 2].reshape(-1, 3), axis=0))
            if nm:
                d = abs(x - (x0 - 4))
                if best is None or d < best[0]:
                    best = (d, nm)
        if best:
            found[best[1]] = float(size)
    return found


# ----------------------------------------------------------------------------- geometry
def _runs(idx, gap=2):
    out, cur = [], []
    for i in idx:
        if cur and i - cur[-1] > gap:
            out.append(float(np.mean(cur))); cur = []
        cur.append(i)
    if cur:
        out.append(float(np.mean(cur)))
    return out


def find_panels(a):
    """The three chart frames: long dark lines far apart. Table lines in the header are close together and ignored."""
    mx, mn = a.max(2), a.min(2)
    line = ((mx - mn) < 40) & (mx < 235)
    frac = line.sum(1) / a.shape[1]
    borders = _runs([i for i, f in enumerate(frac) if f > 0.88], gap=3)
    min_gap = 0.12 * a.shape[0]
    return [(int(borders[i]) + 6, int(borders[i + 1]) - 6)
            for i in range(len(borders) - 1) if borders[i + 1] - borders[i] > min_gap]


def find_grid(a, r0, r1):
    mx, mn = a.max(2), a.min(2)
    gray = ((mx - mn) < 25) & (mx > 100) & (mx < 235)
    g = gray[r0:r1]
    cols = g.sum(0)
    cols[cols > 0.9 * (r1 - r0)] = 0
    if cols.max() <= 0:
        raise GraphReadError("no gridlines found in a plot")
    vx = [x for x in _runs([i for i, c in enumerate(cols) if c > 0.55 * cols.max()]) if x > 10]
    if len(vx) < 2:
        raise GraphReadError("no gridlines found in a plot")
    lo, hi = int(min(vx)), int(max(vx))
    rs = g[:, lo:hi + 1].sum(1)
    hy = _runs([i + r0 for i, c in enumerate(rs) if c > 0.55 * rs.max()])
    if len(hy) < 2:
        raise GraphReadError("no gridlines found in a plot")
    return vx, hy


def axis_label_positions(words, box):
    """Numbers printed under (x) and left of (y) a plot, as (value, pixel position) pairs."""
    x0, x1, y0, y1 = box
    num = lambda t: re.fullmatch(r"-?\d+(\.\d+)?", t)
    xs, ys = [], []
    for t, wx0, wx1, top, bot in words:
        t = t.strip(".")
        if not num(t):
            continue
        cx, cy = (wx0 + wx1) / 2, (top + bot) / 2
        if y1 + 4 < cy < y1 + 110 and x0 - 25 <= cx <= x1 + 25:
            xs.append((float(t), cx))
        elif x0 - 160 < cx < x0 - 2 and y0 - 25 <= cy <= y1 + 25:
            ys.append((float(t), cy))
    return xs, ys


def axis_labels(words, box):
    xs, ys = axis_label_positions(words, box)
    return [v for v, _ in xs], [v for v, _ in ys]


def infer_axis(labels, pos, tol=0.06):
    """Axis numbers are an evenly spaced series, one per gridline. Wrong or missing OCR labels are ignored:
    find the (first value, step) that the most labels agree on. `pos` = gridline positions in the direction the
    values increase. Returns up to 3 candidates [(first, last, votes)], best first (needs at least 3 votes)."""
    if len(pos) < 3:
        return []
    sp = abs(float(np.median(np.diff(pos))))                 # positions may run downwards (y axis)
    pts = set()
    for v, p in labels:
        k = int(np.argmin([abs(p - q) for q in pos]))
        if abs(p - pos[k]) <= 0.5 * sp:
            pts.add((k, round(v, 6)))
    pts = sorted(pts)
    cands = {}
    for i in range(len(pts)):
        for j in range(i + 1, len(pts)):
            (ki, vi), (kj, vj) = pts[i], pts[j]
            if kj == ki or vj <= vi:
                continue
            step = (vj - vi) / (kj - ki)
            v0 = vi - ki * step
            votes = len({k for k, v in pts if abs(v - (v0 + k * step)) <= tol * step + 1e-9})
            if votes >= 3:
                key = (round(v0, 6), round(v0 + (len(pos) - 1) * step, 6))
                cands[key] = max(cands.get(key, 0), votes)
    ranked = sorted(cands.items(), key=lambda kv: -kv[1])[:3]
    return [(lo, hi, votes) for (lo, hi), votes in ranked]


def ticks_consistent(vals, n_grid):
    """Axis numbers must be an evenly spaced list with one number per gridline."""
    v = sorted(set(round(x, 6) for x in vals))
    if len(v) < 3 or len(v) != n_grid:
        return False
    d = np.diff(v)
    return bool(np.allclose(d, d.mean(), rtol=0.02, atol=1e-6))


def pixel_curve(a, box, name):
    """Column positions and row positions (pixels) of one coloured curve inside a plot, or None."""
    x0, x1, y0, y1 = box
    m = curve_mask(a[y0 - 2:y1 + 3, x0:x1 + 1], name)          # only the plot area, not the whole page
    js, ps = [], []
    for j in range(m.shape[1]):
        rows = np.nonzero(m[:, j])[0]
        if len(rows):
            js.append(j); ps.append(np.median(rows) + (y0 - 2))
    return (np.array(js, float), np.array(ps, float)) if len(js) >= 20 else None


def curve_values(pix, box, xr, yr, anchor_zero=False):
    """Pixel curve -> (flow, value) using the axis ranges xr = (min, max), yr = (min, max)."""
    x0, x1, y0, y1 = box
    js, ps = pix
    xs = xr[0] + js / (x1 - x0) * (xr[1] - xr[0])
    ys = yr[0] + (y1 - ps) / (y1 - y0) * (yr[1] - yr[0])
    w = 7
    ys = np.convolve(np.pad(ys, (w // 2, w // 2), mode="edge"), np.ones(w) / w, mode="valid")
    gap = xs.min() - xr[0]
    if 0 < gap <= 0.08 * (xr[1] - xr[0]):                  # first columns sit on the axis line
        k = min(15, len(xs))
        s_, c_ = np.polyfit(xs[:k], ys[:k], 1)
        xs = np.concatenate([[xr[0]], xs]); ys = np.concatenate([[s_ * xr[0] + c_], ys])
    if anchor_zero and xs.min() > xr[0] + 0.02 * (xr[1] - xr[0]):   # efficiency is 0 at zero flow
        xs = np.concatenate([[xr[0]], xs]); ys = np.concatenate([[yr[0]], ys])
    return xs, ys


def physical_check(curves, sp_gr):
    """Efficiency must equal hydraulic power / shaft power: eff = 100 * sg * Q * H / (367 * P).
    A wrongly read axis (for example a lost decimal point on the power axis) breaks this by a large factor.
    Returns (ok, median ratio per curve) or None when there is no efficiency plot."""
    sg = float(sp_gr) if sp_gr else 1.0
    meds = []
    for c in curves:
        if "eff" not in c:
            return None
        f, H, P, E = (np.array(c[k], float) for k in ("flow", "head", "power", "eff"))
        sel = (f >= 0.3 * f[-1]) & (f <= 0.9 * f[-1]) & (P > 0)
        calc = np.where(P > 0, 100 * sg * f * H / (367.0 * np.where(P > 0, P, 1)), 0)
        sel &= calc > 1
        meds.append(float(np.median(E[sel] / calc[sel])) if sel.sum() >= 3 else 0.0)
    overall = float(np.median(meds)) if meds else 0.0
    return (0.85 <= overall <= 1.15 and all(0.75 <= m <= 1.25 for m in meds)), meds


def parse_map(s):
    out = {}
    for part in (s or "").split(","):
        if "=" in part:
            k, v = part.split("=")
            out[k.strip().lower()] = float(v)
    return out


def _guess_from_filename(path):
    stem = os.path.splitext(os.path.basename(path))[0]
    m = re.match(r"^(.+?)[-_ ]+(\d{3,4})$", stem)
    return (m.group(1), float(m.group(2))) if m else (stem, None)


# ----------------------------------------------------------------------------- the reader
def read_graph(path, model=None, rpm=None, legend=None, ranges=None, hp=None, motor_kw=None, step=1.0):
    """Read one graph file. Returns (entry, warnings). Raises GraphReadError when it cannot be read reliably.

    `legend` ({colour: mm}) and `ranges` ({"head": (xmin, xmax, ymin, ymax), ...}) override what is read from the file.
    """
    import itertools
    ext = os.path.splitext(path)[1].lower()
    ranges = ranges or {}
    warns = []
    if ext == ".pdf":
        a, words, text = _render_pdf(path)
        via = "pdf-text"
    elif ext in IMAGE_EXT:
        try:
            a = np.asarray(Image.open(path).convert("RGB")).astype(int)
        except Exception as e:
            raise GraphReadError(f"the image could not be opened: {e}")
        words, text, via = [], "", "ocr"
    else:
        raise GraphReadError("unsupported file type")

    panels = find_panels(a)
    if len(panels) < 2:
        raise GraphReadError("the head / power / efficiency plots were not found (is this the graph page?)")

    if not words:                                       # image or scanned PDF: read the header with OCR
        via = "ocr"
        if not (legend and model and rpm):
            if not ocr_available():
                raise GraphReadError("reading PNG/JPG graphs needs Tesseract OCR (pip install pytesseract, and install "
                                     "the tesseract program). A PDF with a text layer does not need it")
            header = whiten_lines(a[:panels[0][0]], int(0.04 * a.shape[1]), int(0.012 * a.shape[0]))
            words = ocr_words(header, scale=max(2.0, 2600.0 / a.shape[1]))
            text = words_to_text(words)

    hdr = parse_header(text) if text else {}
    f_model, f_rpm = _guess_from_filename(path)
    h_model = hdr.get("model")
    if via == "ocr" and h_model and h_model.lower() == f_model.lower():
        h_model = f_model                                # OCR may get the letter case wrong; the file name is exact
    h_rpm = float(hdr["rpm"]) if hdr.get("rpm") else None
    if h_rpm is not None and not 300 <= h_rpm <= 4000:
        warns.append(f"the rpm read from the file ({h_rpm:g}) looks wrong and was ignored")
        h_rpm = None
    model = model or h_model or f_model
    rpm = rpm or h_rpm or f_rpm
    if via == "ocr":
        if not h_model:
            warns.append(f"model name taken from the file name ({model})")
        if f_rpm and h_rpm and f_rpm != h_rpm:
            warns.append(f"rpm read from the image ({h_rpm:g}) differs from the file name ({f_rpm:g})")
        elif f_rpm and not h_rpm:
            warns.append(f"rpm taken from the file name ({f_rpm:g})")
    if not rpm:
        raise GraphReadError("the pump rpm could not be read")
    legend = legend or read_legend(a, words)
    if not legend:
        raise GraphReadError("the impeller legend (colour = impeller size, e.g. '175 mm') could not be read")
    if len(set(legend.values())) != len(legend):
        raise GraphReadError(f"the impeller legend looks wrong: {legend}")

    names = ["head", "power", "eff"][:len(panels)]
    plots = {}
    for pname, (r0, r1) in zip(names, panels):
        vx, hy = find_grid(a, r0, r1)
        box = (int(round(min(vx))), int(round(max(vx))), int(round(min(hy))), int(round(max(hy))))
        pix = {c: pixel_curve(a, box, c) for c in HUES}
        plots[pname] = {"box": box, "vx": vx, "hy": hy, "pix": {c: p for c, p in pix.items() if p is not None}}
    if via == "ocr" and "eff" not in plots:
        raise GraphReadError("the efficiency plot was not found, so the axis numbers cannot be verified")

    def axis_options(pname):
        P = plots[pname]
        if ranges.get(pname):
            r = ranges[pname]
            return [((r[0], r[1]), (r[2], r[3]))]
        if via != "ocr":
            xs, ys = axis_labels(words, P["box"])
            if len(xs) < 2 or len(ys) < 2:
                raise GraphReadError(f"the {pname} axis numbers were not found")
            if not (ticks_consistent(xs, len(P["vx"])) and ticks_consistent(ys, len(P["hy"]))):
                warns.append(f"{pname}: axis numbers do not match the gridlines (x {len(xs)}/{len(P['vx'])}, y {len(ys)}/{len(P['hy'])})")
            return [((min(xs), max(xs)), (min(ys), max(ys)))]
        if not ocr_available():
            raise GraphReadError("Tesseract OCR is needed to read the axis numbers of a PNG/JPG graph")
        xl, yl = axis_label_positions(ocr_ticks(a, P["box"]), P["box"])
        xc = infer_axis(xl, sorted(P["vx"]))
        yc = infer_axis(yl, sorted(P["hy"], reverse=True))
        if not xc or not yc:
            raise GraphReadError(f"the {pname} axis numbers could not be read reliably from the image. "
                                 "Use the PDF, or a sharper image")
        return [((xc[0][0], xc[0][1]), (c[0], c[1])) for c in yc]

    def assemble(axes):
        d = {}
        for pname, (xr, yr) in axes.items():
            P = plots[pname]
            for cname, pix in P["pix"].items():
                d.setdefault(cname, {})[pname] = curve_values(pix, P["box"], xr, yr, anchor_zero=(pname == "eff"))
        found = [(c, v) for c, v in d.items() if "head" in v and "power" in v]
        if not found:
            raise GraphReadError("no coloured curves were found in both the head and power plots")
        found.sort(key=lambda t: -t[1]["head"][1][0])        # curve 1 = highest head at zero flow
        hp_map, kw_map = hp or {}, motor_kw or {}
        out = []
        for n, (cname, v) in enumerate(found, 1):
            imp = legend.get(cname)
            if imp is None:
                raise GraphReadError(f"the {cname} curve has no impeller size in the legend (legend read: {legend})")
            hx, hy_ = v["head"]; px, py = v["power"]
            qmax = float(min(hx.max(), px.max()))
            grid = [g for g in list(np.arange(0, qmax, step)) + [qmax] if g >= max(hx.min(), px.min()) - 1e-6]
            c = {"curve_no": n, "colour": cname, "impeller_mm": imp,
                 "motor_hp": hp_map.get(str(int(imp))), "motor_kw_table": kw_map.get(str(int(imp))),
                 "flow": [round(float(g), 2) for g in grid],
                 "head": [round(float(np.interp(g, hx, hy_)), 2) for g in grid],
                 "power": [round(float(np.interp(g, px, py)), 3) for g in grid]}
            if "eff" in v:
                ex, ey = v["eff"]
                c["eff"] = [round(float(np.interp(g, ex, ey)), 1) for g in grid]
                i = int(np.argmax(ey))
                c["bep_flow"], c["peak_eff"] = round(float(ex[i]), 1), round(float(ey[i]), 1)
            out.append(c)
        return out

    strict = via == "ocr" and not all(ranges.get(p) for p in names)     # axis numbers came from OCR: they must pass the check
    chosen = None
    for combo in itertools.product(*[axis_options(p) for p in names]):
        axes = dict(zip(names, combo))
        curves = assemble(axes)
        chk = physical_check(curves, hdr.get("sp_gr"))
        if chk is None or chk[0]:
            chosen = (axes, curves)
            break
        if chosen is None:
            first = (axes, curves, chk)
    if chosen is None:
        if strict:
            raise GraphReadError("the axis numbers read from the image do not agree with the efficiency curve "
                                 "(efficiency = flow x head / power). Use the PDF, or a sharper image")
        axes, curves, chk = first
        warns.append("efficiency calculated from head, flow and power differs from the efficiency curve "
                     f"(ratio {np.median(chk[1]):.2f}): CHECK the axis numbers")
        chosen = (axes, curves)
    axes, curves = chosen
    xr_all = {tuple(axes[p][0]) for p in names}
    if len(xr_all) > 1:
        warns.append("the three plots have different flow axes: " + ", ".join(f"{p} {axes[p][0]}" for p in names))
    calib = {p: {"box": list(plots[p]["box"]), "x": list(axes[p][0]), "y": list(axes[p][1]),
                 "gridlines": [len(plots[p]["vx"]), len(plots[p]["hy"])]} for p in names}

    imps = [c["impeller_mm"] for c in curves]
    if imps != sorted(imps, reverse=True):
        warns.append("impeller sizes do not decrease from curve 1 to the last curve: CHECK the colour-to-impeller mapping")
    unused = [k for k in legend if k not in [c["colour"] for c in curves]]
    if unused:
        warns.append("legend colours not found as curves: " + ", ".join(unused))

    entry = {"model": model, "rpm": rpm, "division": "Unassigned",
             "pump_size": hdr.get("pump_size"), "flange": hdr.get("flange"),
             "test_liquid": hdr.get("test_liquid"), "sp_gr": hdr.get("sp_gr"),
             "source_file": os.path.basename(path), "read_via": via, "legend_mm": legend,
             "read_warnings": warns, "curves": curves, "calibration": calib}
    return entry, warns


# ----------------------------------------------------------------------------- command line
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("file")
    ap.add_argument("--model"); ap.add_argument("--rpm", type=float)
    ap.add_argument("--legend", help='colour=impeller_mm pairs, e.g. "blue=175,red=165"')
    for k in ("head", "power", "eff"):
        ap.add_argument(f"--{k}", nargs=4, type=float, metavar=("XMIN", "XMAX", "YMIN", "YMAX"))
    ap.add_argument("--hp", help='motor HP per impeller, e.g. "175=7.5,165=5.5"')
    ap.add_argument("--motor-kw", help='motor kW per impeller, e.g. "175=5.5,165=4"')
    ap.add_argument("--step", type=float, default=1.0, help="flow step of the stored points (default 1)")
    ap.add_argument("--out", help="also write the data to this JSON file (for inspection)")
    o = ap.parse_args()
    ranges = {k: getattr(o, k) for k in ("head", "power", "eff") if getattr(o, k)}
    try:
        entry, warns = read_graph(o.file, model=o.model, rpm=o.rpm, legend=parse_map(o.legend) if o.legend else None,
                                  ranges=ranges, hp=parse_map(o.hp), motor_kw=parse_map(o.motor_kw), step=o.step)
    except GraphReadError as e:
        sys.exit(f"CANNOT READ {os.path.basename(o.file)}: {e}")
    rpm = entry["rpm"]
    print(f"MODEL {entry['model']}  RPM {f'{rpm:g}' if rpm else '?'}  SIZE {entry['pump_size']}  "
          f"LIQUID {entry['test_liquid']}  SP.GR {entry['sp_gr']}  (read via {entry['read_via']})")
    print("LEGEND (colour -> impeller):", ", ".join(f"{k}={v:g} mm" for k, v in entry["legend_mm"].items()))
    for p, cal in entry["calibration"].items():
        print(f"AXES {p}: flow {cal['x'][0]:g}-{cal['x'][1]:g}, value {cal['y'][0]:g}-{cal['y'][1]:g}  gridlines {cal['gridlines']}")
    print(f"{'curve':<6}{'colour':<8}{'impeller':<10}{'shutoff head':<14}{'max flow':<10}{'power (kW)':<14}{'peak eff / at flow'}")
    for c in entry["curves"]:
        eff = f"{c['peak_eff']}% @ {c['bep_flow']}" if "peak_eff" in c else "-"
        print(f"{c['curve_no']:<6}{c['colour']:<8}{c['impeller_mm']:g} mm".ljust(24)
              + f"{c['head'][0]:<14}{c['flow'][-1]:<10}{c['power'][0]}-{c['power'][-1]:<9}{eff}")
    for w in warns:
        print("WARNING:", w)
    if o.out:
        with open(o.out, "w") as f:
            json.dump(entry, f, indent=1)
        print("saved", o.out)


if __name__ == "__main__":
    main()
