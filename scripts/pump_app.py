#!/usr/bin/env python3
"""Pump Selection - Streamlit app (SOLIDWORKS-style dark industrial theme).

Run from the repository root (so .streamlit/config.toml is picked up):
    streamlit run scripts/pump_app.py

Graphs are the PDF / PNG / JPG files in references/catalog/<Division>/ (one folder per division); they are
found and read automatically, and only the selected division is searched. Same fixed selection rules as select_pump.py:
  - duty point between two curves -> UPPER curve (lowest curve whose head at Q is >= H)
  - above the top curve or outside the flow range -> No Fit (never extrapolates)
  - impeller diameter from the curve colour / legend
  - final power = graph power x 1.25 ; HP = kW / 0.746
Admin access (server-side, see README): administrators sign in at ?admin and can override the DISPLAYED outputs of a pump for a
given flow and head; the selection and the calculations above are never changed.
"""
import html
import os
import re
import sys

import streamlit as st

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import admin_auth  # noqa: E402
import admin_overrides  # noqa: E402
import admin_ui  # noqa: E402
import dashboard  # noqa: E402
import graph_library as gl  # noqa: E402
from duty_graphs import fnum, originals_of, plot_curves  # noqa: E402
import projects  # noqa: E402
import selection_log  # noqa: E402
from pdf_export import make_pdf, pdf_name  # noqa: E402
from select_pump import KW_PER_HP, SAFETY, interp, label, power_curve, rank, select  # noqa: E402

# --------------------------------------------------------------------------- theme
from ui_theme import BG, BG2, BORDER, CURVE_HEX, RED, SILVER, TXT, TXT2, inject_css  # noqa: E402

st.set_page_config(page_title="Pump Selection", page_icon="⚙", layout="wide", initial_sidebar_state="expanded")
inject_css(st)
admin_token, admin_user = admin_ui.gate(st)          # (None, None) for a normal user; shows the sign-in page for ?admin

# --------------------------------------------------------------------------- data
def division_graphs(name):
    """Read the graph files of ONE division folder. graph_library remembers each file until it changes."""
    with st.spinner(f"Reading the graphs in {name}…"):
        return gl.read_division(name)


FLOW_UNITS = {"m³/hr": 1.0, "L/s (LPS)": 3.6, "L/min": 0.06}
HEAD_UNITS = {"m": 1.0, "ft": 0.3048, "bar (≈10.2 m water)": 10.2}


def tile(k, v, u="", s="", accent=False):
    return (f'<div class="tile{" accent" if accent else ""}"><div class="k">{k}</div>'
            f'<div class="v">{v}<span class="u">{u}</span></div>'
            f'{f"<div class=s>{s}</div>" if s else ""}</div>')


# --------------------------------------------------------------------------- header
divisions = gl.discover()                      # {division folder: [graph files]}; new folders and files appear automatically
n_files = sum(len(f) for f in divisions.values())

st.markdown(
    f"""<div class="topbar"><div class="mark"></div>
    <div><h1>PUMP SELECTION</h1><div class="sub">Performance graph duty-point selector</div></div>
    <div class="chip">{n_files} graph{'s' if n_files != 1 else ''} found · {len(divisions)} division{'s' if len(divisions) != 1 else ''}</div></div>""",
    unsafe_allow_html=True,
)

# --------------------------------------------------------------------------- sidebar
with st.sidebar:
    # only signed-in admins get the switch; dashboard.render checks the role again on the server
    show_dashboard = bool(admin_user) and st.toggle("Dashboard", key="show_dashboard") is True
    st.markdown('<div class="side-title">Duty point</div>', unsafe_allow_html=True)
    # compulsory. Only signed-in roles are offered the saved names; visitors type one
    saved_names = projects.names()
    if admin_user:
        last = st.session_state.get("_project_typed")
        options = saved_names if not last or last in saved_names else saved_names + [last]
        typed = st.selectbox("Project", options, index=options.index(last) if last else None, accept_new_options=True,
                             placeholder="Choose a project or type a new name", key="project_pick")
    else:
        typed = st.text_input("Project", max_chars=projects.MAX_LENGTH, placeholder="Type the project name",
                              key="project_name")
    typed = projects.clean(typed)
    st.session_state["_project_typed"] = typed
    wanted = projects.match_key(typed)
    mine = st.session_state.get("_my_projects", {})      # created by this visitor in this session
    project, name_taken = typed if wanted else "", False
    if not admin_user and wanted in mine:
        project = mine[wanted]                           # keep the first spelling
    elif project and not (admin_user and project in saved_names):
        if any(projects.match_key(n) == wanted for n in saved_names):
            project, name_taken = "", True
    # another project: drop the old results and whatever was typed into the editor
    if st.session_state.get("_project_key", projects.key(project)) != projects.key(project):
        for k in [k for k in st.session_state if str(k).startswith(("adm_", "_adm_flash_")) and k != "adm_signout"]:
            del st.session_state[k]
        st.session_state.pop("ran", None)
    st.session_state["_project_key"] = projects.key(project)
    div_sel = st.selectbox("Division", list(divisions), index=None, placeholder="Select a division",
                           help="Only the graphs in this division folder are searched.")
    catalog, problems = division_graphs(div_sel) if div_sel else ([], [])
    with st.form("duty"):
        c1, c2 = st.columns([1, 1])
        flow_in = c1.number_input("Required flow", min_value=0.0, value=10.0, step=0.5, format="%.2f")
        flow_u = c2.selectbox("Unit", list(FLOW_UNITS), key="fu")
        c3, c4 = st.columns([1, 1])
        head_in = c3.number_input("Required head", min_value=0.0, value=40.0, step=0.5, format="%.2f")
        head_u = c4.selectbox("Unit ", list(HEAD_UNITS), key="hu")
        with st.expander("Optional Input"):
            sp_gr_in = st.number_input("SP. GR.", min_value=0.0, value=None, step=0.01, format="%.3f",
                                       placeholder="Optional",
                                       help="Optional. Leave empty to use the graph power as read. If entered, the flow and power of "
                                            "the power graph are multiplied by it before the power is read.")
            model_sel = st.multiselect("Model (optional)", sorted({m["model"] for m in catalog}), default=[])
        go_btn = st.form_submit_button("Select pump", disabled=show_dashboard)
    with st.expander("Selection rules"):
        st.markdown(
            f"""
1. Duty point on the head curves.
2. Between two curves → **upper** curve.
3. Above top curve or outside flow range → **No Fit** (no extrapolation).
4. Impeller diameter from curve **colour** and legend.
5. Power read at the required flow, same-colour curve.
6. Final kW = graph kW × {1 + SAFETY:.2f}; HP = kW ÷ {KW_PER_HP}.
"""
        )
    if admin_user:                                   # only a signed-in admin session ever renders this
        admin_ui.sidebar(st, admin_token, admin_user, project)

# --------------------------------------------------------------------------- main
def log_press(result):
    """Save this press of "Select pump". go_btn is True only on the run the press itself caused, so reruns add nothing."""
    if go_btn:
        role = admin_auth.role_of(admin_token) if admin_user else None
        selection_log.record(admin_user, role, div_sel,
                             flow_in, flow_u, head_in, head_u, flow_in * FLOW_UNITS[flow_u], head_in * HEAD_UNITS[head_u],
                             sp_gr_in, model_sel, result, project or None)


# a new name is claimed by the press itself; someone else may have taken it a moment ago
if go_btn and project and not any(projects.match_key(n) == wanted for n in [*saved_names, *mine.values()]):
    if projects.create(project, admin_user, admin_auth.role_of(admin_token) if admin_user else None):
        if not admin_user:
            st.session_state["_my_projects"] = {**mine, wanted: project}
    else:
        project, name_taken = "", True
if name_taken:
    log_press("Not run: project name already exists")
    st.error(projects.TAKEN)
    st.stop()

if show_dashboard:
    dashboard.render(st, admin_token, list(divisions))
    st.stop()
if not divisions:
    log_press("Not run: no pump graphs found")
    st.markdown('<div class="empty"><b>No pump graphs found.</b><br>No pump can be recommended. Create a folder for each '
                'division under <code>references/catalog/</code> and put the PDF, PNG or JPG graphs in it.</div>',
                unsafe_allow_html=True)
    st.stop()
if not div_sel:
    log_press("Not run: no division selected")
    st.markdown('<div class="empty">Select a <b>division</b> in the sidebar, enter the required flow and head, then press '
                '<b>SELECT PUMP</b>.</div>', unsafe_allow_html=True)
    st.stop()
if not project:
    log_press("Not run: no project entered")
    st.markdown('<div class="empty">Enter a <b>project</b> in the sidebar (required), then press <b>SELECT PUMP</b>.</div>',
                unsafe_allow_html=True)
    st.stop()
AXIS_MISMATCH = re.compile(r"(power|eff): axis numbers do not match the gridlines")
for p in problems:                                   # unreadable files, duplicates, reading notes
    if p["kind"] != "error" and AXIS_MISMATCH.match(p["message"]):
        continue                                     # power / efficiency axis-vs-gridline mismatch notes are not shown
    st.markdown(f'<div class="note"><b>{html.escape(p["file"])}</b>: {html.escape(p["message"])}'
                f'{" (file skipped)" if p["kind"] == "error" else ""}</div>', unsafe_allow_html=True)
if not catalog:
    log_press("Not run: no readable graphs")
    st.markdown(f'<div class="empty"><b>No readable graphs in {html.escape(div_sel)}.</b><br>No pump can be recommended.</div>',
                unsafe_allow_html=True)
    st.stop()

if not go_btn and "ran" not in st.session_state:
    st.markdown('<div class="empty">Enter the required flow and head in the sidebar, then press <b>SELECT PUMP</b>.</div>',
                unsafe_allow_html=True)
    st.stop()
st.session_state["ran"] = True

q = flow_in * FLOW_UNITS[flow_u]
h = head_in * HEAD_UNITS[head_u]
if q <= 0 or h <= 0:
    log_press("Not run: flow and head must be greater than zero")
    st.markdown('<div class="note">Flow and head must be greater than zero.</div>', unsafe_allow_html=True)
    st.stop()

if sp_gr_in is not None and sp_gr_in <= 0:
    log_press("Not run: SP. GR. must be greater than zero")
    st.markdown('<div class="note">SP. GR. must be greater than zero (or leave it empty).</div>', unsafe_allow_html=True)
    st.stop()
sp_gr = sp_gr_in if sp_gr_in else None               # empty -> existing power calculation, unchanged

pool = catalog                                       # only the graphs of the selected division
if model_sel:
    pool = [m for m in pool if m["model"] in model_sel]
if not pool:
    log_press("Not run: no graphs for the model filter")
    st.markdown('<div class="empty"><b>No graphs loaded for this selection.</b><br>No pump can be recommended.</div>',
                unsafe_allow_html=True)
    st.stop()

by_label = {label(m): m for m in pool}
results = [r for r in (select(m, q, h, sp_gr) for m in pool) if r]
results = rank(results)                              # the three lowest final power, lowest first (calculated values)
results_calc = results
log_press(selection_log.top3(results_calc))
saved_overrides = admin_overrides.load_overrides()   # admin overrides change only what is displayed, after ranking
results = [admin_overrides.apply_override(r, saved_overrides.get(admin_overrides.override_key(div_sel, q, h, r["graph"], project)), q, h)
           for r in results_calc]
searched = [div_sel]

st.markdown(
    f'<div class="sec">Duty point · {q:g} m³/hr · {h:g} m · searched {len(pool)} graph{"s" if len(pool) != 1 else ""} '
    f'({", ".join(searched)})</div>', unsafe_allow_html=True)

# ---- No Fit
if not results:
    st.markdown(f'<div class="nofit"><div class="t">NO FIT</div><div style="color:{TXT2};margin-top:6px">'
                f'The duty point is above the highest curve or outside the flow range of every graph searched. '
                f'No extrapolation is done and no pump is recommended.'
                f'{" With the SP. GR. applied, the power graph may no longer reach the required flow." if sp_gr else ""}</div></div>',
                unsafe_allow_html=True)
    rows = []
    for m in pool:
        hs = [interp(c["flow"], c["head"], q) for c in m["curves"]]
        hs = [x for x in hs if x is not None]
        rows.append({
            "Division": m.get("division", "Unassigned"), "Graph": label(m),
            "Max head at this flow (m)": round(max(hs), 1) if hs else "outside flow range",
            "Max flow on graph (m³/hr)": max(c["flow"][-1] for c in m["curves"])})
    st.markdown('<div class="sec">Closest values on the graphs searched</div>', unsafe_allow_html=True)
    st.dataframe(rows, use_container_width=True, hide_index=True)
    st.stop()

# ---- Best match and the next lowest-power matches (rank 1 first, shown by default)
def show_result(r, rank_no, kicker, calc):
    """Hero, tiles, notes and the selected-curve plots for one ranked graph. `r` is what is displayed (admin overrides applied),
    `calc` the calculated result."""
    adj = r.get("admin_adjusted")
    direct = set(adj["fields"]) if adj else set()
    col_hex = CURVE_HEX.get(str(r["colour"]).lower(), SILVER)
    st.markdown(
        f"""<div class="hero"><div class="k">{kicker}</div>
        <div class="model">{r['model']}</div>
        <div class="meta"><span class="sw" style="background:{col_hex}"></span>{str(r['colour']).capitalize()} curve (curve {r['curve_no']}) ·
        {fnum(r['impeller_mm'])} mm impeller · {fnum(r['rpm'])} rpm · {r['division']}</div></div>""",
        unsafe_allow_html=True)

    eff = r["efficiency_at_duty_pct"]
    eff_txt = f"{eff:g}" if isinstance(eff, (int, float)) else "unclear"
    st.markdown("<div style='height:12px'></div>", unsafe_allow_html=True)
    model = by_label[r["graph"]]                      # the graph this result was selected from
    sg_used = sp_gr if sp_gr else model.get("sp_gr")  # entered SP. GR., else the graph's own (no correction)
    try:
        sg_txt = f"{float(sg_used):g}"
    except (TypeError, ValueError):
        sg_txt = "—"
    tiles = [
        tile("Division", r["division"], s="Division folder of the selected graph."),
        tile("Pump Size", r["pump_size"] if r.get("pump_size") else "—", s="Suction × discharge size."),
        tile("Model", r["model"], s="Pump model from the selected graph."),
        tile("Impeller diameter", fnum(r['impeller_mm']), "mm",
             s=f"Selected impeller diameter · {str(r['colour']).capitalize()} · curve {r['curve_no']}"),
        tile("SP. GR.", sg_txt, s="entered, applied to the power graph" if sp_gr else "from the graph, no correction"),
        tile("RPM", fnum(r["rpm"]), s="Pump speed from the selected graph."),
        tile("Head", f"{h:g}", "m", s="Required head at the duty point."),
        tile("Head on Curve", f"{r['head_available_m']:g}", "m",
             s=f"Available head from the selected performance curve · required {h:g} m + margin {r['head_margin_m']:g} m"),
        tile("Graph power", f"{r['power_graph_kw']:g}", "kW",
             s="Power read from the power curve" + ("" if "power_graph_kw" in direct else f" · at {q:g} m³/hr")),
        tile("Final power", f"{r['final_power_kw']:g}", "kW",
             s="Graph power after the applicable allowance and corrections" + ("" if "final_power_kw" in direct
                                                                              else f" · graph power × {1 + SAFETY:.2f}"),
             accent=True),
        tile("Horse Power (HP)", f"{r['final_power_hp']:g}", "HP",
             s="Motor power equivalent calculated from final power" + ("" if "final_power_hp" in direct
                                                                      else f" · final power kW ÷ {KW_PER_HP}"),
             accent=True),
        tile("Efficiency at duty point", eff_txt, "%" if eff_txt != "unclear" else "",
             s="Efficiency at the duty point" + ("" if "efficiency_at_duty_pct" in direct else
                                                 f" · peak {r['peak_eff']:g} % at {r['bep_flow']:g} m³/hr"
                                                 if r.get("peak_eff") and r.get("bep_flow") else "")),
    ]
    okey = admin_overrides.override_key(div_sel, q, h, r["graph"], project)
    view = admin_ui.view_for(admin_token, okey)       # empty for visitors and roles that may not know
    items = ["division", "pump_size", "model", "impeller_mm", "sp_gr", "rpm", "head", "head_available_m",
             "power_graph_kw", "final_power_kw", "final_power_hp", "efficiency_at_duty_pct"]      # same order as `tiles`
    for i, item in enumerate(items):
        if item in view["labels"]:
            note = f"{view['labels'][item]} · calculated {admin_ui.value_text(view['calculated'][item])}"
            tiles[i] = tiles[i].removesuffix("</div>") + f'<div class="adj">{html.escape(note)}</div></div>'
    st.markdown('<div class="grid">' + "".join(tiles) + "</div>", unsafe_allow_html=True)
    if admin_user:                                   # administrators only: the editor is never rendered for anyone else
        admin_ui.editor(st, admin_token, calc, saved_overrides.get(okey), okey,
                        {"project": project, "division": div_sel, "flow": round(q, 4), "head": round(h, 4), "graph": r["graph"]}, q, h, rank_no, r)

    if r.get("motor_hp_on_graph") or r.get("motor_kw_on_graph"):
        st.markdown(f'<div class="note">Motor on graph: HP {r.get("motor_hp_on_graph") or "—"} · kW {r.get("motor_kw_on_graph") or "—"}</div>',
                    unsafe_allow_html=True)
    if r["missing_fields"]:
        st.markdown(f'<div class="note">Not in catalog: {", ".join(r["missing_fields"])}</div>', unsafe_allow_html=True)

    # ---- Notes (only when they apply)
    notes = list(r["notes"])
    if sp_gr:
        notes.append(f"Power graph flow and power were multiplied by SP. GR. {sp_gr:g} before the power was read; "
                     f"head and efficiency are as on the graph.")
    for n in notes:
        st.markdown(f'<div class="note">{n[0].upper() + n[1:]}</div>', unsafe_allow_html=True)

    # ---- Charts
    st.markdown('<div class="sec">Head, power and efficiency curves · selected curve highlighted</div>', unsafe_allow_html=True)
    fh, fp, fe = plot_curves(model, r["curve_no"], q, h, r["power_graph_kw"], sp_gr, r["efficiency_at_duty_pct"],
                             r.get("duty_points"),
                             originals_of(view))
    c1, c2, c3 = st.columns(3)
    c1.plotly_chart(fh, use_container_width=True, config={"displaylogo": False}, key=f"head_{rank_no}")
    c2.plotly_chart(fp, use_container_width=True, config={"displaylogo": False}, key=f"power_{rank_no}")
    c3.plotly_chart(fe, use_container_width=True, config={"displaylogo": False}, key=f"eff_{rank_no}")


shown = 0                                            # which result's tab is open
if len(results) == 1:
    show_result(results[0], 1, "Selected pump", results_calc[0])
else:
    tabs = st.tabs([f"#{i} {x['graph']} · {fnum(x['impeller_mm'])} mm" for i, x in enumerate(results, 1)],
                   key="pump_tabs", on_change="rerun")   # rerun on a switch, so the app knows the open tab
    shown = next((i for i, tab in enumerate(tabs) if tab.open), 0)
    for i, (tab, x) in enumerate(zip(tabs, results), 1):
        with tab:
            show_result(x, i, "Selected pump" if i == 1 else f"Alternative pump · rank {i}", results_calc[i - 1])

# ---- PDF of the pump whose tab is open: its page only (no rank, comparison or anything about the others)
st.download_button("Download selected pump",
                   data=lambda x=results[shown]: make_pdf([(by_label[x["graph"]], x)], q, h, sp_gr),
                   file_name=pdf_name([results[shown]], shown + 1), mime="application/pdf", key="pdf_selected")

# ---- Other matches
if len(results) > 1:
    st.markdown('<div class="sec">Recommended Top 3 Pumps</div>', unsafe_allow_html=True)
    rows = [{
        "Division": x["division"], "Model": x["model"], "RPM": x["rpm"], "Impeller (mm)": x["impeller_mm"],
        "Colour": x["colour"], "Head (m)": x["head_available_m"], "Graph kW": x["power_graph_kw"],
        "Final kW": x["final_power_kw"], "Horse Power (HP)": x["final_power_hp"],
        "Eff (%)": x["efficiency_at_duty_pct"]}
        for x in results]
    marks = ["; ".join(f"{admin_ui.item_name(i)}: {t}" for i, t in admin_ui.view_for(
        admin_token, admin_overrides.override_key(div_sel, q, h, x["graph"], project))["labels"].items()) for x in results]
    if any(marks):
        rows = [{**row, "Adjustments": mark} for row, mark in zip(rows, marks)]
    st.dataframe(rows, use_container_width=True, hide_index=True)

# ---- PDF export: every suggested pump, one A4 page each, then the comparison page (built only when the download is requested)
st.download_button("Export PDF", data=lambda: make_pdf([(by_label[x["graph"]], x) for x in results], q, h, sp_gr),
                   file_name=pdf_name(results), mime="application/pdf", key="pdf_all")
