"""Record of every "Select pump" press (Supabase table "selections", or selections.jsonl when no keys are set)."""
import json
from datetime import datetime, time, timedelta, timezone

import admin_store as store

LOG_FILE = "selections.jsonl"
FIELDS = ("graph", "model", "pump_size", "impeller_mm", "colour", "rpm", "head_available_m", "power_graph_kw",
          "final_power_kw", "final_power_hp", "efficiency_at_duty_pct")
IST = timezone(timedelta(hours=5, minutes=30))          # dates are filtered and shown in Indian time


def top3(results):
    """The calculated (not admin-adjusted) ranked results in short form, or "No Fit"."""
    return [{k: r.get(k) for k in FIELDS} for r in results[:3]] or "No Fit"


def when(row):
    """The row's time as an aware datetime in IST."""
    return datetime.fromisoformat(str(row["created_at"]).replace("Z", "+00:00")).astimezone(IST)


@store._shown
def read_page(page=0, size=20, date_from=None, date_to=None, division=None, role=None, project=None):
    """(rows of one page, newest first; whether older rows exist). Dates are inclusive IST days."""
    start = datetime.combine(date_from, time.min, IST) if date_from else None
    end = datetime.combine(date_to, time.min, IST) + timedelta(days=1) if date_to else None
    wanted = {k: v for k, v in (("division", division), ("role", role), ("project", project)) if v}
    first = page * size
    if store._remote():
        params = {"select": "*", "order": "created_at.desc,id.desc", "offset": first, "limit": size + 1,
                  **{k: f"eq.{v}" for k, v in wanted.items()}}
        bounds = [f"created_at.{op}.{t.isoformat()}" for op, t in (("gte", start), ("lt", end)) if t]
        if bounds:
            params["and"] = f"({','.join(bounds)})"
        rows = store._request("GET", "selections", params=params)
    else:
        try:
            with open(store._path(LOG_FILE), encoding="utf-8") as f:
                lines = f.read().splitlines()
        except FileNotFoundError:
            lines = []
        rows = []
        for line in reversed(lines):
            try:
                row = json.loads(line)
                t = when(row)
            except (ValueError, KeyError, TypeError):   # a damaged line must not hide the rest
                continue
            if (start and t < start) or (end and t >= end) or any(row.get(k) != v for k, v in wanted.items()):
                continue
            rows.append(row)
        rows = rows[first:]
    return rows[:size], len(rows) > size


def record(user, role, division, flow, flow_unit, head, head_unit, flow_m3h, head_m, sp_gr, models, result, project=None):
    store.append_row("selections", LOG_FILE, {
        "created_at": store.utc_now(), "username": user or "visitor", "role": role or "visitor", "division": division,
        "flow": flow, "flow_unit": flow_unit, "head": head, "head_unit": head_unit,
        "flow_m3h": flow_m3h, "head_m": head_m, "sp_gr": sp_gr, "models": list(models), "result": result, "project": project})
