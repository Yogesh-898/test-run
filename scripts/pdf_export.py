"""PDF export of one selected pump: its details and the head, power and efficiency graphs (selected curve only).

Uses only values that are already on screen: the selection result `r`, the graph it came from and the duty point.
The power graph is drawn with the same SP. GR. correction as the app (flow and power multiplied by it)."""
import io
import re
from datetime import date

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from reportlab.lib import colors  # noqa: E402
from reportlab.lib.pagesizes import A4  # noqa: E402
from reportlab.lib.styles import getSampleStyleSheet  # noqa: E402
from reportlab.lib.units import cm  # noqa: E402
from reportlab.platypus import Image, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle  # noqa: E402

from select_pump import KW_PER_HP, SAFETY, power_curve  # noqa: E402
from ui_theme import CURVE_HEX  # noqa: E402

RED = "#D32F2F"
GRAPH_W, GRAPH_H = 19.4, 7.35     # cm: three full-width graphs stacked (head, power, efficiency) fill most of a portrait A4 page
YLABEL = {"head": "Head - Mts.", "power": "Power - Kw", "eff": "Eff. - %"}     # axis wording of the company graph


def fnum(v):
    return f"{v:g}" if isinstance(v, (int, float)) else "—"


def graph_png(c, key, title, q, y_duty, sp_gr=None, width_in=GRAPH_W / 2.54, height_in=GRAPH_H / 2.54, x_duty=None):
    """One plot (PNG bytes): the selected curve only, the duty flow line and the duty point.
    x_duty moves the marker (and the flow line) when the displayed result has stored overrides."""
    x_duty = q if x_duty is None else x_duty
    xs, ys = power_curve(c, sp_gr) if key == "power" else (c["flow"], c[key])
    fig, ax = plt.subplots(figsize=(width_in, height_in), dpi=200)
    ax.plot(xs, ys, color=CURVE_HEX.get(str(c.get("colour")).lower(), "#888888"), lw=3,
            label=f'{c.get("colour")} · {fnum(c.get("impeller_mm"))} mm')
    ax.axvline(x_duty, color="#9AA0A6", lw=1, ls=":")
    if y_duty is not None:
        ax.plot([x_duty], [y_duty], marker="D", ms=10, color=RED, mec="#222222", mew=1, ls="none",
                label="Duty point")
    ax.set_title(title, loc="left", fontsize=11, fontweight="bold", color="#333333")
    ax.set_xlabel("Flow - M3/Hr.", fontsize=9)
    ax.set_ylabel(YLABEL[key], fontsize=9)
    ax.tick_params(labelsize=8.5)
    ax.grid(True, color="#DDDDDD", lw=0.7)
    ax.legend(fontsize=7.5, loc="lower right", bbox_to_anchor=(1.0, 1.0), ncol=2, frameon=False)
    fig.tight_layout()
    buf = io.BytesIO()
    fig.savefig(buf, format="png")
    plt.close(fig)
    return buf.getvalue()


def page_flowables(model, r, q, h, sp_gr, rank):
    """Everything on one page: title, the selection results and pump details, then the three graphs stacked (head, power, efficiency)."""
    c = next(x for x in model["curves"] if x["curve_no"] == r["curve_no"])      # the actual selected curve
    sg_graph = model.get("sp_gr")
    try:
        sg_txt = f"{float(sp_gr if sp_gr else sg_graph):g}"
    except (TypeError, ValueError):
        sg_txt = "—"
    sg_txt += " (entered, applied to the power graph)" if sp_gr else " (from the graph, no correction)"
    eff = r["efficiency_at_duty_pct"]
    eff_txt = f"{eff:g} %" if isinstance(eff, (int, float)) else "unclear"
    adj = r.get("admin_adjusted")
    direct = set(adj["fields"]) if adj else set()
    rows = [
        ("Division", r["division"]),
        ("Pump model", r["model"]),
        ("Pump size", r.get("pump_size") or "—"),
        ("Impeller diameter", f"{fnum(r['impeller_mm'])} mm"),
        ("Curve", f"{str(r['colour']).capitalize()} (curve {r['curve_no']})"),
        ("RPM", fnum(r["rpm"])),
        ("SP. GR.", sg_txt),
        ("Duty flow", f"{q:g} m³/hr"),
        ("Duty head (required)", f"{h:g} m"),
        ("Available head", f"{r['head_available_m']:g} m  (margin {r['head_margin_m']:g} m)"),
        ("Efficiency at duty point", eff_txt),
        ("Graph power", f"{r['power_graph_kw']:g} kW"),
        ("Final power", f"{r['final_power_kw']:g} kW" + ("" if "final_power_kw" in direct else f"  (graph power × {1 + SAFETY:.2f})")),
        ("Horse Power (HP)", f"{r['final_power_hp']:g} HP" + ("" if "final_power_hp" in direct else f"  (final power kW ÷ {KW_PER_HP})")),
    ]
    if rank[1] > 1:
        rows.insert(1, ("Rank (lowest final power)", f"{rank[0]} of {rank[1]}"))

    ss = getSampleStyleSheet()
    cell = ss["BodyText"]
    cell.fontSize, cell.leading = 7.5, 9
    title = ss["Title"]
    title.fontSize, title.leading, title.spaceAfter = 13, 15, 2
    per = -(-len(rows) // 2)                                                  # rows per column block (2 blocks side by side)
    blocks = [rows[i * per:(i + 1) * per] for i in range(2)]
    blocks = [b + [("", "")] * (per - len(b)) for b in blocks]
    data = [sum(([Paragraph(f"<b>{b[i][0]}</b>", cell), Paragraph(b[i][1], cell)] for b in blocks), []) for i in range(per)]
    details = Table(data, colWidths=[3.7 * cm, 6.0 * cm] * 2)
    details.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#CCCCCC")),
                                 *[("BACKGROUND", (c, 0), (c, -1), colors.HexColor("#F3F4F6")) for c in (0, 2)],
                                 ("TOPPADDING", (0, 0), (-1, -1), 2), ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
                                 ("VALIGN", (0, 0), (-1, -1), "MIDDLE")]))

    dp = r.get("duty_points") or {}                                           # marker positions when overrides are stored
    hx, hy = dp.get("head", (q, h))
    px, py = dp.get("power", (q, r["power_graph_kw"]))
    ex, ey = dp.get("eff", (q, eff if isinstance(eff, (int, float)) else None))
    gh = GRAPH_H
    kw = dict(height_in=gh / 2.54)
    imgs = [graph_png(c, "head", "Head (m)", q, hy, x_duty=hx, **kw),
            graph_png(c, "power", "Power (kW)", q, py, sp_gr, x_duty=px, **kw),
            graph_png(c, "eff", "Efficiency (%)", q, ey, x_duty=ex, **kw)
            if c.get("eff") else graph_png({**c, "eff": [], "flow": []}, "eff", "Efficiency (%) · no curve on this graph", q, ey,
                                           x_duty=ex, **kw)]
    w, ht = GRAPH_W * cm, gh * cm
    plots = Table([[Image(io.BytesIO(b), width=w, height=ht)] for b in imgs], colWidths=[w], rowHeights=[ht] * 3)
    plots.setStyle(TableStyle([("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                               ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
                               ("BOX", (0, 0), (-1, -1), 0.6, colors.HexColor("#999999")),
                               ("INNERGRID", (0, 0), (-1, -1), 0.6, colors.HexColor("#999999"))]))
    heading = f"Pump selection report · {r['model']}" + (f" · rank {rank[0]} of {rank[1]}" if rank[1] > 1 else "")
    story = [Paragraph(heading, title),
             Paragraph(f"{date.today().isoformat()} · graph: {r.get('graph_file') or r['graph']}", ss["BodyText"])]
    return story + [Spacer(1, 0.15 * cm), details, Spacer(1, 0.2 * cm), plots]


def comparison_flowables(entries, q, h, sp_gr):
    """Page 4: the Recommended Top 3 Pumps comparison, one column per pump, filling the A4 page."""
    ss = getSampleStyleSheet()
    title = ss["Title"]
    title.fontSize, title.leading, title.spaceAfter = 18, 22, 4
    cell = ss["BodyText"]
    cell.fontSize, cell.leading = 11, 13
    head = ss["BodyText"].clone("cmp_head", fontSize=12, leading=14, textColor=colors.white)

    def eff_txt(r):
        e = r["efficiency_at_duty_pct"]
        return f"{e:g} %" if isinstance(e, (int, float)) else "unclear"

    spec = [("Rank (lowest final power)", None, lambda r, i: f"{i} of {len(entries)}"),
            ("Division", None, lambda r, i: r["division"]),
            ("Pump model", "model", lambda r, i: r["model"]),
            ("Pump size", "pump_size", lambda r, i: r.get("pump_size") or "—"),
            ("RPM", "rpm", lambda r, i: fnum(r["rpm"])),
            ("Impeller diameter", "impeller_mm", lambda r, i: f"{fnum(r['impeller_mm'])} mm"),
            ("Curve", None, lambda r, i: f"{str(r['colour']).capitalize()} (curve {r['curve_no']})"),
            ("Duty flow", None, lambda r, i: f"{q:g} m³/hr"),
            ("Duty head (required)", None, lambda r, i: f"{h:g} m"),
            ("Head available (m)", "head_available_m", lambda r, i: f"{r['head_available_m']:g}  (margin {r['head_margin_m']:g} m)"),
            ("Efficiency at duty point", "efficiency_at_duty_pct", lambda r, i: eff_txt(r)),
            ("Graph power (kW)", "power_graph_kw", lambda r, i: f"{r['power_graph_kw']:g}"),
            ("Final power (kW)", "final_power_kw", lambda r, i: f"{r['final_power_kw']:g}"),
            ("Horse Power (HP)", "final_power_hp", lambda r, i: f"{r['final_power_hp']:g}")]
    n = len(entries)
    data = [[Paragraph("<b>Parameter</b>", head)] + [Paragraph(f"<b>#{i} · {r['model']}</b>", head)
                                                     for i, (_, r) in enumerate(entries, 1)]]
    for name, key, fn in spec:
        data.append([Paragraph(f"<b>{name}</b>", cell)] +
                    [Paragraph(fn(r, i), cell) for i, (_, r) in enumerate(entries, 1)])
    label_w = 5.2 * cm
    col_w = (19.4 * cm - label_w) / n
    row_h = 1.6 * cm
    table = Table(data, colWidths=[label_w] + [col_w] * n, rowHeights=[row_h] * len(data))
    style = [("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#BBBBBB")),
             ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1F2937")),
             ("BACKGROUND", (0, 1), (0, -1), colors.HexColor("#F3F4F6")),
             ("VALIGN", (0, 0), (-1, -1), "MIDDLE")]
    for name in ("Final power (kW)", "Horse Power (HP)"):                         # the figures the ranking is based on
        row = [x[0] for x in spec].index(name) + 1
        style.append(("BACKGROUND", (1, row), (-1, row), colors.HexColor("#FDECEA")))
    table.setStyle(TableStyle(style))
    try:
        sg = f"{float(sp_gr):g}"
    except (TypeError, ValueError):
        sg = None
    sub = (f"{date.today().isoformat()} · duty {q:g} m³/hr at {h:g} m" + (f" · SP. GR. {sg} applied to the power graph" if sg else ""))
    return [Paragraph("Recommended Top 3 Pumps", title), Paragraph(sub, ss["BodyText"]), Spacer(1, 0.3 * cm), table]


def make_pdf(entries, q, h, sp_gr=None):
    """PDF bytes: one A4 page per selected pump, then (for several pumps) a Recommended Top 3 Pumps comparison page. `entries` = [(graph model, select() result), ...] in ranking
    order, for the duty flow q and head h."""
    out = io.BytesIO()
    doc = SimpleDocTemplate(out, pagesize=A4, leftMargin=0.8 * cm, rightMargin=0.8 * cm,
                            topMargin=0.8 * cm, bottomMargin=0.8 * cm, title="Pump selection")
    story = []
    for i, (model, r) in enumerate(entries, 1):
        if i > 1:
            story.append(PageBreak())
        story += page_flowables(model, r, q, h, sp_gr, (i, len(entries)))
    if len(entries) > 1:                                          # the app shows this table only when there are alternatives
        story.append(PageBreak())
        story += comparison_flowables(entries, q, h, sp_gr)
    doc.build(story)
    return out.getvalue()


def pdf_name(results, number=None):
    """File name for the exported results (one pump, or the top N). `number` marks a single-pump download #1, #2 or #3."""
    if len(results) > 1:
        return f"pump_selection_top{len(results)}.pdf"
    r = results[0]
    return re.sub(r"[^A-Za-z0-9._-]+", "_", f"pump_selection_{r['model']}_{fnum(r['impeller_mm'])}mm{f'_{number}' if number else ''}") + ".pdf"
