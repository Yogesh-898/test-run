"""Admin overrides of the calculated outputs, kept on the server.

An override belongs to one pump result for one duty point in one project: (project, division, flow m³/hr, head m, graph).
Overrides saved before projects existed have no project in their key: they stay stored but are never applied. It changes only what is
DISPLAYED (result tiles, the three duty-point markers, the PDF). The requested flow and head, the pump selection, the ranking
and the calculations are never touched: apply_override() works on a copy of an already calculated result.

Every change goes through save_override() / remove_override(), which first check the admin session (admin_auth.require),
validate the values and write an audit record."""
import math
import re

import admin_auth
import admin_store as store
import projects
from select_pump import KW_PER_HP, SAFETY

OVERRIDES_FILE = "admin_overrides.json"

# field -> (label, lower bound exclusive, upper bound inclusive)
NUMERIC = {
    "impeller_mm": ("Impeller diameter (mm)", 0, 5000),
    "rpm": ("RPM", 0, 100000),
    "head_available_m": ("Head on Curve (m)", 0, 10000),
    "power_graph_kw": ("Graph power (kW)", 0, 100000),
    "final_power_kw": ("Final power (kW)", 0, 100000),
    "final_power_hp": ("Horse Power (HP)", 0, 100000),
    "efficiency_at_duty_pct": ("Efficiency at duty point (%)", 0, 100),
}
TEXT = {"model": "Model", "pump_size": "Pump Size"}
FIELD_ORDER = ["model", "pump_size", "impeller_mm", "rpm", "head_available_m", "power_graph_kw", "final_power_kw",
               "final_power_hp", "efficiency_at_duty_pct"]
GRAPHS = ("head", "power", "eff")
GRAPH_NAME = {"head": "Head graph", "power": "Power graph", "eff": "Efficiency graph"}
# letters, digits, spaces and . , _ - / × ( ) + # : % only: nothing that could be read as markup in a page or in the PDF
TEXT_OK = re.compile(r"^[\w .,\-/×()+#:%]{1,60}$")


def override_key(division, q, h, graph, project):
    """The project part ignores case and extra spaces. It comes first, so a key without a project (the old global form)
    can never equal it."""
    return f"{projects.key(project)}|{division}|{round(q, 4):.4f}|{round(h, 4):.4f}|{graph}"


def load_overrides():
    return store.read_json(OVERRIDES_FILE, {}).get("items", {})


def get_override(key):
    return load_overrides().get(key)


def get_record(key):
    """The stored record with its history, also after the override was removed; None if there never was one."""
    doc = store.read_json(OVERRIDES_FILE, {})
    return doc.get("items", {}).get(key) or doc.get("removed", {}).get(key)


# --------------------------------------------------------------------------- who changed what
# change made by -> viewer roles that may know about it
VISIBLE_TO = {"marketing": {"proprietor", "employee"}, "employee": {"proprietor"}, "proprietor": {"proprietor"}}
MARKER = "marker_"                                     # item names: a field name, or marker_head / marker_power / marker_eff


def _set_value(rec, item):
    """The value the override itself sets for `item`, else None."""
    if item.startswith(MARKER):
        return (rec or {}).get("points", {}).get(item[len(MARKER):]) or None
    return (rec or {}).get("fields", {}).get(item)


def _calculated_value(calc, item):
    if item.startswith(MARKER):
        xy = (calc or {}).get("points", {}).get(item[len(MARKER):])
        return {"x": xy[0], "y": xy[1]} if xy else None
    return (calc or {}).get(item)


def _changes(before, after, calc):
    """{item: change} for every item whose value differs; a value not set by the override is the calculated one."""
    out = {}
    for item in FIELD_ORDER + [MARKER + g for g in GRAPHS]:
        values = []
        for rec in (before, after):
            v, base = _set_value(rec, item), _calculated_value(calc, item)
            if item.startswith(MARKER) and v is not None:
                v = {**(base or {}), **v}              # one axis may be set, the other stays calculated
            values.append(base if v is None else v)
        old, new = values
        if old != new:
            was_set = _set_value(before, item) is not None
            out[item] = {"old": old, "new": new, "old_set": was_set,
                         "old_role": (before or {}).get("changed", {}).get(item, {}).get("role") if was_set else None}
    return out


def visible_changes(record, viewer_role):
    """What `viewer_role` may be told about a record: {"labels": {item: "Adjusted by <Role>"},
    "calculated": {item: original value}, "history": [entries, oldest first]}. All empty when nothing is allowed
    (visitors have no role). Show screens only this, never the record itself."""
    def allowed(role):
        return viewer_role in VISIBLE_TO.get(role, ())

    rec = record or {}
    labels, calculated, history = {}, {}, []
    for item, who in rec.get("changed", {}).items():
        if _set_value(rec, item) is not None and allowed(who["role"]):
            labels[item] = f"Adjusted by {who['role'].capitalize()}"
            calculated[item] = _calculated_value(rec.get("calculated"), item)
    for entry in rec.get("history", []):
        if not allowed(entry["role"]) or not entry["changes"]:
            continue
        changes = {}
        for item, c in entry["changes"].items():
            changes[item] = {"new": c["new"]}
            if not c["old_set"] or allowed(c["old_role"]):     # never reveal a value set by a hidden change
                changes[item]["old"] = c["old"]
        history.append({**{k: entry[k] for k in ("at", "by", "role", "action", "reason")}, "changes": changes})
    return {"labels": labels, "calculated": calculated, "history": history}


# --------------------------------------------------------------------------- validation
def _num(label, v, low, high):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        raise ValueError(f"{label}: enter a number.")
    if not (low < v <= high):
        raise ValueError(f"{label}: must be greater than {low:g} and at most {high:g}.")
    return float(v)


def validate_override(fields, points):
    """Clean the values typed by an admin. Blank (None or "") means 'not overridden'. Raises ValueError with a message."""
    clean, pts = {}, {}
    for k, v in (fields or {}).items():
        if v is None or (isinstance(v, str) and not v.strip()):
            continue
        if k in NUMERIC:
            label, low, high = NUMERIC[k]
            clean[k] = _num(label, v, low, high)
        elif k in TEXT:
            v = str(v).strip()
            if not TEXT_OK.match(v):
                raise ValueError(f"{TEXT[k]}: up to 60 letters, digits, spaces and . , - / × ( ) + # : % only.")
            clean[k] = v
        else:
            raise ValueError(f"Unknown field: {k}")
    for g, xy in (points or {}).items():
        if g not in GRAPHS:
            raise ValueError(f"Unknown graph: {g}")
        for axis, v in (xy or {}).items():
            if axis not in ("x", "y"):
                raise ValueError(f"Unknown axis: {axis}")
            if v is None or (isinstance(v, str) and not v.strip()):
                continue
            high = 100 if (g == "eff" and axis == "y") else 1_000_000
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not (0 <= v <= high):
                raise ValueError(f"{GRAPH_NAME[g]} {'flow' if axis == 'x' else 'value'}: enter a number from 0 to {high:g}.")
            pts.setdefault(g, {})[axis] = float(v)
    return clean, pts


def _reason(reason):
    r = " ".join(str(reason or "").split())
    if len(r) < 3:
        raise ValueError("Enter a reason for the audit record (at least 3 characters).")
    return r[:300]


# --------------------------------------------------------------------------- changes (admin only, audited)
def save_override(token, key, meta, fields, points, reason, calculated=None):
    """Create or replace the override for `key`. `meta` = {project, division, flow, head, graph}. Returns the stored record."""
    admin = admin_auth.require(token, "override")
    role = admin_auth.role_of(token)
    reason = _reason(reason)
    project = projects.clean(meta.get("project"))
    if not project:
        raise ValueError("Choose a project first.")
    # a key of one project (or pump) must never receive another's values or history
    if "|" in key and key != override_key(meta["division"], meta["flow"], meta["head"], meta["graph"], project):
        raise ValueError("This override belongs to a different project or pump.")
    fields, points = validate_override(fields, points)
    if not fields and not points:
        raise ValueError("Enter at least one value to override, or remove the override.")
    with store.locked("overrides"):
        doc = store.read_json(OVERRIDES_FILE, {})
        items = doc.setdefault("items", {})
        before = items.get(key)
        now = store.utc_now()
        rec = {"project": project, "division": meta["division"], "flow": meta["flow"], "head": meta["head"], "graph": meta["graph"],
               "fields": fields, "points": points, "reason": reason,
               "created_by": before["created_by"] if before else admin, "created_at": before["created_at"] if before else now,
               "updated_by": admin, "updated_at": now}
        past = before or doc.get("removed", {}).pop(key, None) or {}
        calc = calculated or past.get("calculated") or {}
        changes = _changes(before, rec, calc)
        changed = {k: v for k, v in (before or {}).get("changed", {}).items() if _set_value(rec, k) is not None}
        for item in changes:                           # only changed values get a new author
            if _set_value(rec, item) is not None:
                changed[item] = {"by": admin, "role": role, "at": now}
            else:
                changed.pop(item, None)
        rec.update(calculated=calc, changed=changed, history=past.get("history", []) + [
            {"at": now, "by": admin, "role": role, "action": "save", "reason": reason, "changes": changes}])
        items[key] = rec
        store.write_json(OVERRIDES_FILE, doc)
    store.audit("override_updated" if before else "override_created", admin, key=key, meta=meta, project=project, reason=reason,
                before=None if not before else {"fields": before["fields"], "points": before["points"]},
                after={"fields": fields, "points": points}, calculated=calculated or {})
    return rec


def remove_override(token, key, reason):
    admin = admin_auth.require(token, "override")
    role = admin_auth.role_of(token)
    reason = _reason(reason)
    with store.locked("overrides"):
        doc = store.read_json(OVERRIDES_FILE, {})
        before = doc.get("items", {}).pop(key, None)
        if before is None:
            raise ValueError("There is no override to remove.")
        calc = before.get("calculated") or {}
        entry = {"at": store.utc_now(), "by": admin, "role": role, "action": "remove", "reason": reason,
                 "changes": _changes(before, None, calc)}
        doc.setdefault("removed", {})[key] = {"project": before.get("project"), "calculated": calc, "history": before.get("history", []) + [entry]}
        store.write_json(OVERRIDES_FILE, doc)
    store.audit("override_removed", admin, key=key, project=before.get("project"), reason=reason,
                before={"fields": before["fields"], "points": before["points"]})


# --------------------------------------------------------------------------- applying to a calculated result
def apply_override(r, ov, q, h):
    """The result as it is DISPLAYED: `r` itself when there is no override, else a copy with the overridden values.

    Dependent values follow so the figures add up: the margin follows Head on Curve, final power follows graph power
    (x1.25) and HP follows final power (/0.746), unless the admin set those values directly. `duty_points` gives the marker
    position (flow, value) on each of the three graphs; `admin_adjusted` lists what was changed, for labelling."""
    if not ov or not (ov.get("fields") or ov.get("points")):
        return r
    f, pts = ov.get("fields") or {}, ov.get("points") or {}
    e = dict(r)
    direct = [k for k in FIELD_ORDER if k in f]
    for k in direct:
        e[k] = f[k]
    derived = []
    if "head_available_m" in f:
        e["head_margin_m"] = round(f["head_available_m"] - h, 2)
    if "power_graph_kw" in f and "final_power_kw" not in f:
        e["final_power_kw"] = round(f["power_graph_kw"] * (1 + SAFETY), 2)
        derived.append("final_power_kw")
    if "final_power_hp" not in f and e["final_power_kw"] != r["final_power_kw"]:
        e["final_power_hp"] = round(e["final_power_kw"] / KW_PER_HP, 2)
        derived.append("final_power_hp")
    base = {"head": (q, h), "power": (q, r["power_graph_kw"]), "eff": (q, r["efficiency_at_duty_pct"])}
    dflt = {"head": (q, h), "power": (q, e["power_graph_kw"]), "eff": (q, e["efficiency_at_duty_pct"])}
    dp = {}
    for g in GRAPHS:
        p = pts.get(g, {})
        dp[g] = (p.get("x", dflt[g][0]), p.get("y", dflt[g][1]))
    e["duty_points"] = dp
    e["admin_adjusted"] = {"fields": direct, "derived": derived, "points": [g for g in GRAPHS if dp[g] != base[g]],
                           "date": str(ov.get("updated_at", ""))[:10]}
    return e


def adjusted_keys(r):
    """Names of the result fields whose displayed value was changed by an admin (directly or as a follow-on)."""
    a = r.get("admin_adjusted")
    return set(a["fields"]) | set(a["derived"]) if a else set()
