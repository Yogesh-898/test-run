"""The graph library: references/catalog/<Division>/<graph file>.

Each sub-folder of references/catalog is a division. Every PDF, PNG or JPG inside it is a pump graph.
Nothing is registered anywhere: folders and files are found when the app (or script) runs, and a
graph's curve data is read from the file itself with read_graph.py the first time it is needed
(and again if the file changes).

  - other file types are ignored, and so are folders without any PDF/PNG/JPG, and hidden folders (".x")
  - only the graphs of the division you ask for are read
"""
import os
import re
from concurrent.futures import ThreadPoolExecutor

import read_graph as rg

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CATALOG = os.path.join(BASE, "references", "catalog")
SUPPORTED = (".pdf", ".png", ".jpg", ".jpeg")

_CACHE = {}          # (path, mtime, size) -> ("ok", entry) | ("err", message)


def _natural(s):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", s)]


def graph_files(folder):
    """Supported graph files directly inside a folder (PDF first, then images, each in natural order)."""
    try:
        names = os.listdir(folder)
    except OSError:
        return []
    out = [os.path.join(folder, n) for n in names
           if not n.startswith((".", "~$")) and os.path.splitext(n)[1].lower() in SUPPORTED
           and os.path.isfile(os.path.join(folder, n))]
    return sorted(out, key=lambda p: (not p.lower().endswith(".pdf"), _natural(os.path.basename(p))))


def discover(root=None):
    """{division name: [graph files]} for every non-empty division folder, in natural order."""
    root = root or CATALOG
    try:
        names = os.listdir(root)
    except OSError:
        return {}
    out = {}
    for n in sorted(names, key=_natural):
        p = os.path.join(root, n)
        if n.startswith(".") or not os.path.isdir(p):
            continue
        files = graph_files(p)
        if files:
            out[n] = files
    return out


def _read_one(path):
    try:
        st = os.stat(path)
    except OSError as e:
        return ("err", f"cannot open the file ({e.strerror})")
    key = (os.path.abspath(path), st.st_mtime_ns, st.st_size)
    if key not in _CACHE:
        try:
            entry, _ = rg.read_graph(path)
            _CACHE[key] = ("ok", entry)
        except rg.GraphReadError as e:
            _CACHE[key] = ("err", str(e))
        except Exception as e:                      # a broken file must never stop the others
            _CACHE[key] = ("err", f"unexpected error while reading ({type(e).__name__}: {e})")
    return _CACHE[key]


def read_division(name, root=None):
    """Read the graphs of ONE division. Returns (models, problems).

    models   = list of graph dicts (model, rpm, division, curves, ...) ready for select_pump.select
    problems = list of {"file", "kind": "error" | "note", "message"}: files that could not be read, duplicates, reading notes
    """
    root = root or CATALOG
    files = discover(root).get(name)
    if files is None:
        return [], [{"file": name, "kind": "error", "message": "no such division (or it has no PDF/PNG/JPG graphs)"}]
    with ThreadPoolExecutor(max_workers=min(4, len(files))) as ex:
        results = list(ex.map(_read_one, files))
    models, problems, seen = [], [], {}
    for path, (kind, val) in zip(files, results):
        fn = os.path.basename(path)
        if kind == "err":
            problems.append({"file": fn, "kind": "error", "message": val})
            continue
        m = dict(val)
        m["division"] = name
        m["_file"] = os.path.join(name, fn)
        ident = (str(m["model"]).lower(), m.get("rpm"))
        if ident in seen:
            problems.append({"file": fn, "kind": "note",
                             "message": f"same model and rpm as {seen[ident]}; this file was skipped"})
            continue
        seen[ident] = fn
        models.append(m)
        for w in m.get("read_warnings", []):
            problems.append({"file": fn, "kind": "note", "message": w})
    return models, problems
