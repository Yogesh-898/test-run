#!/usr/bin/env python3
"""Pump selection.

  python select_pump.py FLOW_M3HR HEAD_M --division "Division 3" [--model NAME] [--rpm N]
  python select_pump.py --audit [--division NAME]       # what is read from the graph files, per graph and curve

The graphs are the PDF / PNG / JPG files in references/catalog/<Division>/ (see graph_library.py).
Only the graphs of the division you name are searched.

Rule: the duty point (Q, H) sits between two curves of a graph -> choose the UPPER one
(the lowest curve whose head at Q is >= H). Power is read from that curve's power graph at Q.
Final power = power * 1.25.  HP = final power in kW / 0.746 (unless the graph lists a motor HP).
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import graph_library as gl  # noqa: E402

SAFETY = 0.25
KW_PER_HP = 0.746
TOP_N = 3
DEFAULT_CATALOG = gl.CATALOG


def interp(xs, ys, x):
    if x < xs[0] or x > xs[-1]:
        return None
    for i in range(len(xs) - 1):
        if xs[i] <= x <= xs[i + 1]:
            t = (x - xs[i]) / (xs[i + 1] - xs[i]) if xs[i + 1] != xs[i] else 0
            return ys[i] + t * (ys[i + 1] - ys[i])
    return None

def power_curve(c, sp_gr=None):
    """Flow and power values of a curve's power plot. With a specific gravity both are multiplied by it
    (the head and efficiency plots are never touched); without one the graph values are returned unchanged."""
    if not sp_gr:
        return c["flow"], c["power"]
    return [x * sp_gr for x in c["flow"]], [y * sp_gr for y in c["power"]]

def label(m):
    rpm = m.get("rpm")
    return f"{m['model']} @ {rpm:g} rpm" if rpm else m["model"]

def select(model, q, h, sp_gr=None):
    fits = []
    for c in model["curves"]:
        hq = interp(c["flow"], c["head"], q)
        if hq is not None and hq >= h:
            fits.append((hq, c))
    if not fits:
        return None
    fits.sort(key=lambda t: t[0])              # lowest curve still at/above the point = the UPPER curve of the pair
    hq, c = fits[0]
    pf, pp = power_curve(c, sp_gr)                     # SP. GR. correction is applied BEFORE the power interpolation
    p = interp(pf, pp, q)
    if p is None:                                      # corrected power plot does not reach this flow: never extrapolate
        return None
    p = round(p, 2)                                    # the graph power shown to the user
    final = round(p * (1 + SAFETY), 2)                      # computed from that same number, so the figures add up
    eff = interp(c["flow"], c["eff"], q) if c.get("eff") else None
    missing = [k for k in ("impeller_mm",) if c.get(k) is None] + ([] if model.get("rpm") else ["rpm"])
    notes = []
    return {
        "graph": label(model), "model": model["model"], "rpm": model.get("rpm"),
        "division": model.get("division", "Unassigned"), "graph_file": model.get("_file"),
        "pump_size": model.get("pump_size"), "flange": model.get("flange"),
        "curve_no": c["curve_no"], "colour": c.get("colour"), "impeller_mm": c.get("impeller_mm"),
        "head_available_m": round(hq, 2), "head_margin_m": round(hq - h, 2),
        "power_graph_kw": p, "final_power_kw": final,
        "final_power_hp": round(final / KW_PER_HP, 2),
        "motor_hp_on_graph": c.get("motor_hp"), "motor_kw_on_graph": c.get("motor_kw_table"),
        "efficiency_at_duty_pct": round(eff, 1) if eff is not None else None,
        "bep_flow": c.get("bep_flow"), "peak_eff": c.get("peak_eff"),
        "flow_vs_bep_pct": round(100 * q / c["bep_flow"]) if c.get("bep_flow") else None,
        "missing_fields": missing, "notes": notes,
    }

def rank(results, n=TOP_N):
    """The n suitable graphs with the lowest final power, lowest first (ties keep a fixed, name-based order)."""
    return sorted(results, key=lambda r: (r["final_power_kw"], r["graph"]))[:n]

def audit(models, problems):
    for m in models:
        print(f"{label(m)}  division={m.get('division')}  size={m.get('pump_size')}  file={m['_file']}  read via {m.get('read_via')}")
        for c in m["curves"]:
            ok = len(c["flow"]) == len(c["head"]) == len(c["power"])
            print(f"   curve {c['curve_no']}: {c.get('colour')} impeller={c.get('impeller_mm')} mm  "
                  f"flow 0-{c['flow'][-1]}  head {c['head'][0]}-{c['head'][-1]}  power {c['power'][0]}-{c['power'][-1]}  arrays_ok={ok}")
    for p in problems:
        print(f"{p['kind'].upper()}: {p['file']}: {p['message']}")


def pick_division(name, divisions):
    """Case-insensitive match of a division name against the folders found."""
    for d in divisions:
        if d.lower() == (name or "").strip().lower():
            return d
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("flow", type=float, nargs="?")
    ap.add_argument("head", type=float, nargs="?")
    ap.add_argument("--catalog", default=DEFAULT_CATALOG, help="graph library folder (default: references/catalog)")
    ap.add_argument("--division", help="the division (folder) to search; required")
    ap.add_argument("--model")
    ap.add_argument("--rpm", type=float)
    ap.add_argument("--audit", action="store_true")
    a = ap.parse_args()

    divisions = gl.discover(a.catalog)
    names = list(divisions)
    if a.audit:
        for d in ([pick_division(a.division, names)] if a.division else names):
            if d:
                models, problems = gl.read_division(d, a.catalog)
                audit(models, problems)
        return
    if a.flow is None or a.head is None:
        ap.error("flow and head are required")
    if not names:
        print(json.dumps({"status": "CATALOG_EMPTY", "divisions": [],
                          "note": "No division folders with PDF/PNG/JPG graphs were found. Do not recommend a pump."}, indent=2))
        sys.exit(2)
    if not a.division:
        print(json.dumps({"status": "DIVISION_REQUIRED", "divisions": names,
                          "note": "Ask which division to search. Graphs of other divisions are never searched."}, indent=2))
        sys.exit(3)
    div = pick_division(a.division, names)
    if not div:
        print(json.dumps({"status": "UNKNOWN_DIVISION", "division": a.division, "divisions": names}, indent=2))
        sys.exit(3)

    models, problems = gl.read_division(div, a.catalog)
    if a.model:
        models = [m for m in models if m["model"].lower() == a.model.lower()]
    if a.rpm:
        models = [m for m in models if m.get("rpm") == a.rpm]
    if not models:
        print(json.dumps({"status": "CATALOG_EMPTY", "division": div, "problems": problems,
                          "note": "No readable graphs for this selection. Do not recommend a pump."}, indent=2))
        sys.exit(2)
    results = [r for r in (select(m, a.flow, a.head) for m in models) if r]
    if not results:
        near = []
        for m in models:
            hs = [interp(c["flow"], c["head"], a.flow) for c in m["curves"]]
            hs = [x for x in hs if x is not None]
            near.append({"graph": label(m), "max_head_at_this_flow_m": round(max(hs), 1) if hs else None,
                         "max_flow_m3hr": max(c["flow"][-1] for c in m["curves"])})
        print(json.dumps({"status": "NO_MATCH", "flow": a.flow, "head": a.head, "divisions_searched": [div],
                          "graphs_searched": len(models), "closest": near, "problems": problems}, indent=2))
        sys.exit(1)
    results.sort(key=lambda r: r["final_power_kw"])
    print(json.dumps({"status": "OK", "flow": a.flow, "head": a.head, "divisions_searched": [div],
                      "graphs_searched": len(models), "matches": results, "problems": problems}, indent=2))


if __name__ == "__main__":
    main()
