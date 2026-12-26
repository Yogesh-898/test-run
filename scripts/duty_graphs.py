"""The head, power and efficiency figures, shared by the selection screen and the dashboard."""
import admin_overrides
from select_pump import power_curve
from ui_theme import BG, BG2, BORDER, CURVE_HEX, RED, SILVER, TXT, TXT2


def fnum(v):
    """Format a number with :g, or an em dash when the catalog has no value."""
    return f"{v:g}" if isinstance(v, (int, float)) else "—"


def originals_of(view):
    """{graph: ("Adjusted by <Role>", flow, value)} for the moved markers in `view`, i.e. only what this viewer may see."""
    out = {}
    for g in admin_overrides.GRAPHS:
        k = admin_overrides.MARKER + g
        if k in view["labels"] and view["calculated"][k]:
            out[g] = (view["labels"][k], view["calculated"][k]["x"], view["calculated"][k]["y"])
    return out


def plot_curves(model, chosen_no, q, h, p_graph, sp_gr=None, eff_duty=None, points=None, originals=None):
    """Head, power and efficiency plots; only the chosen curve is drawn; duty point marked.
    With an SP. GR. the power plot's flow and power values are both multiplied by it (head is unchanged).
    `points` ({"head"|"power"|"eff": (flow, value)}) is only given when the displayed result has stored overrides: it moves the
    duty-point markers (and the flow line).
    `originals` ({graph: ("Adjusted by <Role>", flow, value)}) holds only what this viewer may see; nothing else is drawn."""
    import plotly.graph_objects as go                # looked up per call
    figs = []
    for key, ytitle in (("head", "Head (m)"), ("power", "Power (kW)"), ("eff", "Efficiency (%)")):
        fig = go.Figure()
        for c in model["curves"]:
            col = CURVE_HEX.get(str(c.get("colour")).lower(), SILVER)
            sel = c["curve_no"] == chosen_no
            if not sel:
                continue                                   # only the selected pump curve is shown
            if key == "eff" and not c.get("eff"):
                continue                                   # no efficiency curve on this graph
            xs, ys = power_curve(c, sp_gr) if key == "power" else (c["flow"], c[key])
            fig.add_trace(go.Scatter(
                x=xs, y=ys, mode="lines",
                name=f'{c.get("colour")} · {fnum(c.get("impeller_mm"))} mm',
                line=dict(color=col, width=3.6 if sel else 1.6), opacity=1 if sel else 0.55,
                hovertemplate="Flow %{x:.1f} m³/hr<br>" + ytitle + " %{y:.2f}<extra>%{fullData.name}</extra>"))
        y_duty = h if key == "head" else p_graph if key == "power" else eff_duty
        x_duty = q
        if points and key in points:                       # stored marker position
            x_duty, y_duty = points[key]
        dp_name = "Duty point"
        fig.add_vline(x=x_duty, line=dict(color=SILVER, width=1, dash="dot"))
        def point(x, y, name, legend, **marker):
            fig.add_trace(go.Scatter(x=[x], y=[y], mode="markers", name=name, showlegend=legend, marker=marker,
                                     hovertemplate=f"{name}<br>Flow {x:g}<br>{ytitle} {y:.2f}<extra></extra>"))
        was = (originals or {}).get(key)
        if y_duty is None:
            pass
        elif was and was[2] is not None:                   # both points on this plot; autorange fits them
            label, x0, y0 = was
            fig.add_trace(go.Scatter(x=[x0, x_duty], y=[y0, y_duty], mode="lines", showlegend=False, hoverinfo="skip",
                                     line=dict(color=SILVER, width=1.5, dash="dash")))
            point(x0, y0, "Original", True, symbol="circle-open", size=13, color="#FFFFFF", line=dict(width=2))
            point(x_duty, y_duty, label, True, symbol="circle", size=13, color=RED)
        else:
            point(x_duty, y_duty, dp_name, key == "head", symbol="diamond", size=13, color=RED,
                  line=dict(color=TXT, width=1.5))
        fig.update_layout(
            autosize=True, height=340, margin=dict(l=8, r=8, t=30, b=8), paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor=BG,
            font=dict(family="Inter, sans-serif", color=TXT2, size=12),
            title=dict(text=ytitle, font=dict(size=13, color=SILVER), x=0.01),
            xaxis=dict(title="Flow (m³/hr)", gridcolor=BORDER, zerolinecolor=BORDER, linecolor=BORDER),
            yaxis=dict(gridcolor=BORDER, zerolinecolor=BORDER, linecolor=BORDER),
            legend=dict(orientation="h", y=-0.3, x=0, font=dict(size=11)),
            hoverlabel=dict(bgcolor=BG2, bordercolor=BORDER, font=dict(color=TXT)))
        figs.append(fig)
    return figs
