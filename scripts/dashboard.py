"""Dashboard of saved selections, for signed-in proprietor, employee and marketing only.

The role is checked on the server before anything is read. Overrides are applied as they are now; labels and original values
come only from the visibility function (admin_ui.view_for), so the calculated values saved with a selection are never shown
for a value the override replaced."""
import csv
import html
import io

import admin_auth
import admin_overrides as ov
import admin_ui
import duty_graphs
import graph_library as gl
import projects
import selection_log
from select_pump import label

PAGE_SIZE = 20
PAGE_KEY = "dash_page"
ROLE_FILTER = ("visitor",) + admin_auth.ROLES
SHOWN = ("model", "pump_size", "impeller_mm", "rpm", "head_available_m", "power_graph_kw", "final_power_kw",
         "final_power_hp", "efficiency_at_duty_pct")


def _outcome(result):
    # no pump names here: a saved name may since have been overridden
    return f"{len(result)} pump{'s' if len(result) != 1 else ''}" if isinstance(result, list) else str(result)


def _summary(row):
    return {"Time (IST)": f"{selection_log.when(row):%d %b %Y %H:%M}", "Project": row.get("project") or "—",
            "User": row.get("username"), "Role": row.get("role"),
            "Division": row.get("division") or "—", "Flow": f"{row.get('flow'):g} {row.get('flow_unit')}",
            "Head": f"{row.get('head'):g} {row.get('head_unit')}", "Result": _outcome(row.get("result"))}


def _safe_cell(v):
    """Text a spreadsheet would run as a formula gets a leading apostrophe."""
    if isinstance(v, str) and (v[:1] in ("\t", "\r", "\n") or v.lstrip()[:1] in tuple("=+-@＝＋－＠")):
        return "'" + v
    return v


def _all_rows(filters):
    page, more, seen = 0, True, []
    while more:
        rows, more = selection_log.read_page(page, 500, *filters)
        seen += rows
        page += 1
    return seen


def export_csv(token, filters):
    """Every selection matching the filters, one line per ranked pump, as this role may see it (same rules as on screen).
    The role is checked again here, when the download is made."""
    admin_auth.require(token, "view")
    role = admin_auth.role_of(token)
    overrides, records = ov.load_overrides(), {}
    out = io.StringIO()
    names = [admin_ui.item_name(k) for k in SHOWN]
    writer = csv.writer(out)
    writer.writerow(["Time (IST)", "Project", "User", "Role", "Division", "Flow", "Flow unit", "Head", "Head unit", "SP. GR.",
                     "Model filter", "Result", "Rank", *names, "Adjusted", "Calculated originals"])
    for row in _all_rows(filters):
        result = row.get("result")
        start = [f"{selection_log.when(row):%Y-%m-%d %H:%M}", row.get("project"), row.get("username"), row.get("role"), row.get("division"),
                 row.get("flow"), row.get("flow_unit"), row.get("head"), row.get("head_unit"), row.get("sp_gr"),
                 ", ".join(row.get("models") or []), _outcome(result)]
        lines = []
        for rank_no, saved in enumerate(result if isinstance(result, list) else [], 1):
            key, now = _current(row, saved, overrides)
            if key not in records:
                records[key] = ov.get_record(key)
            view = ov.visible_changes(records[key], role)
            lines.append([*start, rank_no, *[now[k] for k in SHOWN],
                          "; ".join(f"{admin_ui.item_name(i)}: {t}" for i, t in view["labels"].items()),
                          "; ".join(f"{admin_ui.item_name(i)}: {admin_ui.value_text(v)}"
                                    for i, v in view["calculated"].items())])
        for line in lines or [start + [""] * (len(SHOWN) + 3)]:
            writer.writerow([_safe_cell(v) for v in line])
    return out.getvalue().encode("utf-8-sig")            # the BOM makes Excel read m³ correctly


def _current(row, saved, overrides):
    """(override key, the saved pump with the override of today applied)."""
    q, h = row["flow_m3h"], row["head_m"]
    key = ov.override_key(row["division"], q, h, saved.get("graph"), row.get("project"))
    base = {**{k: None for k in selection_log.FIELDS}, **saved}
    return key, ov.apply_override(base, overrides.get(key), q, h)


def render(st, token, divisions):
    try:
        admin_auth.require(token, "view")
    except PermissionError:
        st.error("Sign in as proprietor, employee or marketing to see the dashboard.")
        return
    st.markdown('<div class="topbar"><div class="mark"></div><div><h1>SELECTION DASHBOARD</h1>'
                '<div class="sub">Saved selections, newest first</div></div></div>', unsafe_allow_html=True)
    project = st.selectbox("Project filter", projects.names(), index=None, placeholder="All projects", key="dash_project")
    c1, c2, c3, c4 = st.columns(4)
    date_from = c1.date_input("From date", value=None, key="dash_from")
    date_to = c2.date_input("To date", value=None, key="dash_to")
    division = c3.selectbox("Division filter", list(divisions), index=None, placeholder="All divisions", key="dash_div")
    role = c4.selectbox("Role filter", list(ROLE_FILTER), index=None, placeholder="All roles", key="dash_role")

    filters = (date_from, date_to, division, role, project)
    if st.session_state.get("dash_filters") != filters:          # new filters start on the newest page
        st.session_state["dash_filters"], st.session_state[PAGE_KEY] = filters, 0
    page = st.session_state.get(PAGE_KEY, 0)
    rows, older = selection_log.read_page(page, PAGE_SIZE, *filters)

    if rows:
        st.dataframe([_summary(r) for r in rows], use_container_width=True, hide_index=True)
    else:
        st.markdown('<div class="empty">No saved selections match.</div>', unsafe_allow_html=True)
    b1, b2 = st.columns(2)
    if b1.button("← Newer", disabled=page == 0, key="dash_newer"):
        st.session_state[PAGE_KEY] = page - 1
        st.rerun()
    if b2.button("Older →", disabled=not older, key="dash_older"):
        st.session_state[PAGE_KEY] = page + 1
        st.rerun()
    st.caption(f"Page {page + 1}")
    if rows:
        st.download_button("Download CSV (all filtered)", data=lambda: export_csv(token, filters),
                           file_name="selections.csv", mime="text/csv", key="dash_csv")
        i = st.selectbox("Open a selection", list(range(len(rows))), index=None, placeholder="Choose one",
                         format_func=lambda n: " · ".join(str(v) for v in _summary(rows[n]).values()), key="dash_open")
        if i is not None:
            _detail(st, token, rows[i])


def _detail(st, token, row):
    st.markdown('<div class="sec">Inputs</div>', unsafe_allow_html=True)
    sp_gr, models = row.get("sp_gr"), row.get("models")
    st.dataframe([{**_summary(row), "SP. GR.": "—" if sp_gr is None else f"{sp_gr:g}",
                   "Model filter": ", ".join(models or []) or "All"}], use_container_width=True, hide_index=True)
    result = row.get("result")
    if not isinstance(result, list):
        st.markdown(f'<div class="note">{html.escape(str(result))}</div>', unsafe_allow_html=True)
        return
    overrides = ov.load_overrides()
    for rank_no, saved in enumerate(result, 1):
        key, now = _current(row, saved, overrides)
        view = admin_ui.view_for(token, key)
        st.markdown(f'<div class="sec">Rank {rank_no} · {html.escape(str(now["model"]))}</div>', unsafe_allow_html=True)
        st.dataframe([{"Field": admin_ui.item_name(k), "Current value": admin_ui.value_text(now[k]),
                       "Adjusted": view["labels"].get(k, ""),
                       "Calculated": admin_ui.value_text(view["calculated"][k]) if k in view["calculated"] else ""}
                      for k in SHOWN], use_container_width=True, hide_index=True)
        _graphs(st, row, saved, now, view, rank_no)


def _graphs(st, row, saved, now, view, rank_no):
    """The selection screen's three figures for one saved pump."""
    models = gl.read_division(row["division"])[0]
    model = next((m for m in models if label(m) == saved.get("graph")), None)
    curve = next((c for c in (model or {}).get("curves", []) if c.get("colour") == saved.get("colour")
                  and c.get("impeller_mm") == saved.get("impeller_mm")), None)
    if curve is None:
        st.markdown('<div class="note">The graph of this saved pump is no longer in the library.</div>', unsafe_allow_html=True)
        return
    figs = duty_graphs.plot_curves(model, curve["curve_no"], row["flow_m3h"], row["head_m"], now["power_graph_kw"],
                                   row.get("sp_gr"), now["efficiency_at_duty_pct"], now.get("duty_points"),
                                   duty_graphs.originals_of(view))
    for name, col, fig in zip(ov.GRAPHS, st.columns(3), figs):
        col.plotly_chart(fig, use_container_width=True, config={"displaylogo": False}, key=f"dash_{name}_{rank_no}")
