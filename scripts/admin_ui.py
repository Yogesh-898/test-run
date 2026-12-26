"""Streamlit screens of the admin feature: the hidden sign-in page, the admin block in the sidebar and the per-pump editor.

Rights are never decided here. A signed-in admin is a token in st.session_state (server memory) that admin_auth checks on every
call, and every change is made by admin_overrides.save_override / remove_override, which check it again. Normal users never
reach any of these functions' output: the sign-in page only exists behind ?admin and is not linked from the application."""
import hashlib
import html
from collections.abc import Mapping
from datetime import datetime

import admin_auth
import admin_overrides as ov
import admin_store as store
import projects

TOKEN_KEY = "_admin_token"
QUERY_FLAG = "admin"


def _secret_users(st):
    try:
        s = st.secrets.get("admin_users")
    except Exception:                                   # no secrets file
        return None
    return dict(s) if isinstance(s, Mapping) else None


def current(st):
    """(token, admin name) of this browser session if it is a live admin session, else (None, None)."""
    admin_auth.configure(_secret_users(st))               # accounts held in the secrets are server configuration too
    token = st.session_state.get(TOKEN_KEY)
    user = admin_auth.session_user(token) if token else None
    if token and not user:
        st.session_state.pop(TOKEN_KEY, None)            # timed out or forged: back to a normal user
        return None, None
    return (token, user) if user else (None, None)


def gate(st):
    """Called first. Shows the sign-in page (and stops) for ?admin when nobody is signed in; otherwise returns current(st)."""
    token, user = current(st)
    if user:
        return token, user
    if QUERY_FLAG in st.query_params:
        render_login(st)
        st.stop()
    return None, None


def render_login(st):
    st.markdown('<div class="topbar"><div class="mark"></div><div><h1>ADMIN SIGN IN</h1>'
                '<div class="sub">Authorised administrators only</div></div></div>', unsafe_allow_html=True)
    extra = _secret_users(st)
    if not admin_auth.is_configured(extra):
        st.markdown(f'<div class="note">{admin_auth.NOT_CONFIGURED}</div>', unsafe_allow_html=True)
        st.markdown('<a href="?" target="_self">← Back to pump selection</a>', unsafe_allow_html=True)
        return
    with st.form("admin_login", clear_on_submit=False):
        name = st.text_input("Username", max_chars=64)
        pw = st.text_input("Password", type="password", max_chars=256)
        sent = st.form_submit_button("Sign in")
    if sent:
        token, err = admin_auth.login(name, pw, extra)
        if err:
            st.error(err)
        else:
            st.session_state[TOKEN_KEY] = token
            st.query_params.clear()
            st.rerun()
            st.stop()
    st.markdown('<a href="?" target="_self">← Back to pump selection</a>', unsafe_allow_html=True)


# --------------------------------------------------------------------------- what this viewer may be told
def view_for(token, key):
    """Labels, originals and history of one override that the signed-in role may see; empty for everyone else."""
    role = admin_auth.role_of(token) if token else None
    return ov.visible_changes(ov.get_record(key) if role else None, role)


def item_name(item):
    if item.startswith(ov.MARKER):
        return ov.GRAPH_NAME[item[len(ov.MARKER):]] + " marker"
    return ov.NUMERIC[item][0] if item in ov.NUMERIC else ov.TEXT[item]


def value_text(v):
    if isinstance(v, dict):
        return ", ".join(f"{'flow' if a == 'x' else 'value'} {value_text(v.get(a))}" for a in ("x", "y"))
    return "—" if v is None else f"{v:g}" if isinstance(v, float) else str(v)


def _change_text(changes):
    return "; ".join(f"{item_name(i)}: " + (f"{value_text(c['old'])} → " if "old" in c else "→ ") + value_text(c["new"])
                     for i, c in changes.items())


# --------------------------------------------------------------------------- sidebar block
def sidebar(st, token, user, project):
    st.markdown('<div class="side-title" style="margin-top:1.4rem">Admin</div>', unsafe_allow_html=True)
    try:
        admin_auth.require(token, "view")                 # role checked on the server before anything is read
    except PermissionError:
        st.session_state.pop(TOKEN_KEY, None)
        st.caption("Your admin session has ended or your role may not view this.")
        return
    st.caption(f"Signed in as {user} · {admin_auth.role_of(token)}")
    if st.button("Sign out", key="adm_signout"):
        admin_auth.logout(token)
        st.session_state.pop(TOKEN_KEY, None)
        st.rerun()
    with st.expander("Stored overrides"):
        role = admin_auth.role_of(token)
        rows = []
        for v in ov.load_overrides().values():
            if not projects.key(project) or projects.key(v.get("project")) != projects.key(project):
                continue                                     # other projects, and old global overrides
            view = ov.visible_changes(v, role)
            legacy = role == "proprietor" and not v.get("history")      # saved before authors were tracked
            if not view["labels"] and not legacy:
                continue
            rows.append({"Division": v["division"], "Flow (m³/hr)": v["flow"], "Head (m)": v["head"], "Pump": v["graph"],
                         "Changed": "; ".join(f"{item_name(i)}: {t} (calculated {value_text(view['calculated'][i])})"
                                              for i, t in view["labels"].items())
                                    or f"by {v['updated_by']} at {v['updated_at']}"})
        if rows:
            st.dataframe(rows, use_container_width=True, hide_index=True)
        else:
            st.caption("No override details to show for this project." if project else "Choose a project first.")
    with st.expander("Audit log"):
        ok, n, msg = store.verify_audit()
        st.caption(f"{n} record{'s' if n != 1 else ''} · chain {msg}" + ("" if ok else " — log may have been altered"))
        st.dataframe(_audit_rows(store.read_audit(100), admin_auth.role_of(token)),
                     use_container_width=True, hide_index=True)


def _audit_rows(records, role):
    """The log as `role` may see it. The proprietor sees every record. For others an override record appears only when the
    visibility function allows that change, and its details come from that function, never from the raw record."""
    views, rows = {}, []
    for r in records:
        if role == "proprietor" or not str(r["event"]).startswith("override_"):
            details = _summary(r)
        else:
            d = r.get("details") or {}
            key = d.get("key")
            if key not in views:
                views[key] = ov.visible_changes(ov.get_record(key), role)["history"]
            action = "remove" if r["event"] == "override_removed" else "save"
            reason = " ".join(str(d.get("reason", "")).split())
            entry = next((e for e in reversed(views[key]) if (e["by"], e["action"], e["reason"]) ==
                          (r["admin"], action, reason) and 0 <= _seconds(r["ts"]) - _seconds(e["at"]) <= 60), None)
            if not entry:
                continue
            details = f"project: {d.get('project') or '—'} | {key} | {_change_text(entry['changes'])} | reason: {entry['reason']}"
        rows.append({"#": r["seq"], "Time (UTC)": r["ts"], "Admin": r["admin"] or "—", "Event": r["event"],
                     "Details": details})
    return rows


def _seconds(ts):
    return datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").timestamp()


def _summary(rec):
    d = rec.get("details") or {}
    if "username" in d:
        return f"user name: {d['username']}"
    parts = []
    if d.get("role"):
        parts.append(f"role: {d['role']}")
    if d.get("project"):
        parts.append(f"project: {d['project']}")
    if "meta" in d:
        m = d["meta"]
        parts.append(f"{m.get('division')} · {m.get('flow')} m³/hr · {m.get('head')} m · {m.get('graph')}")
    for k in ("before", "after"):
        if d.get(k) is not None:
            parts.append(f"{k}: {d[k]}")
    if d.get("reason"):
        parts.append(f"reason: {d['reason']}")
    return " | ".join(parts)


# --------------------------------------------------------------------------- per-pump editor
def _calculated(calc, q, h):
    snap = {k: calc.get(k) for k in ov.FIELD_ORDER}
    snap["points"] = {"head": [q, h], "power": [q, calc["power_graph_kw"]], "eff": [q, calc["efficiency_at_duty_pct"]]}
    return snap


def submit(token, key, meta, calc, q, h, fields, points, reason, action):
    """Handle the editor's Save / Remove. Returns (ok, message). All checks are server-side in admin_overrides."""
    try:
        if action == "remove":
            ov.remove_override(token, key, reason)
            return True, "Override removed. The calculated values are shown again."
        ov.save_override(token, key, meta, fields, points, reason, _calculated(calc, q, h))
        return True, "Override saved. The requested flow and head are unchanged."
    except PermissionError as e:                         # no live session, or the account's role may not do this
        return False, str(e) or "Your admin session has ended. Sign in again."
    except ValueError as e:
        return False, str(e)


def editor(st, token, calc, current_override, key, meta, q, h, rank_no, shown):
    """Admin-only form under one pump's results. `calc` is the calculated result, `shown` the displayed one. Hints give the
    current value; the calculated one is added only where this role may see the change."""
    view = view_for(token, key)

    def hint(item, value):
        text = f"Current: {value_text(value)}"
        if item in view["calculated"]:
            text += f" · calculated: {value_text(view['calculated'][item])}"
        return text
    flash_key = f"_adm_flash_{rank_no}"
    with st.expander("Admin · adjust outputs for this pump", expanded=bool(current_override)):
        flash = st.session_state.pop(flash_key, None)
        if flash:
            (st.success if flash[0] else st.error)(flash[1])
        cur_f = (current_override or {}).get("fields", {})
        cur_p = (current_override or {}).get("points", {})
        st.markdown(f'<div class="note">Project: <b>{html.escape(meta["project"])}</b></div>', unsafe_allow_html=True)
        st.caption(f"For {meta['flow']:g} m³/hr at {meta['head']:g} m. Leave a box empty to use the calculated value. "
                   f"The requested flow and head are never changed.")
        tag = hashlib.sha1(key.encode("utf-8")).hexdigest()[:8]
        with st.form(f"adm_form_{rank_no}_{tag}"):
            raw, praw = {}, {}
            cols = st.columns(4)
            for col, k in zip(cols, ("model", "pump_size")):
                raw[k] = col.text_input(ov.TEXT[k], value=cur_f.get(k, ""), placeholder=hint(k, shown.get(k)),
                                        max_chars=60, key=f"adm_{k}_{rank_no}_{tag}")
            for k in ("impeller_mm", "rpm", "head_available_m", "power_graph_kw", "final_power_kw", "final_power_hp",
                      "efficiency_at_duty_pct"):
                label = ov.NUMERIC[k][0]
                raw[k] = st.number_input(label, value=cur_f.get(k), min_value=0.0, format="%g",
                                         placeholder=hint(k, shown.get(k)),
                                         key=f"adm_{k}_{rank_no}_{tag}")
            st.markdown("**Duty-point position on each graph** (flow, value)")
            default = shown.get("duty_points") or {"head": (q, h), "power": (q, shown["power_graph_kw"]),
                                                   "eff": (q, shown["efficiency_at_duty_pct"])}
            for g in ov.GRAPHS:
                c1, c2 = st.columns(2)
                dx, dy = default[g]
                was = view["calculated"].get(ov.MARKER + g) or {}
                praw[g] = {
                    "x": c1.number_input(f"{ov.GRAPH_NAME[g]} · flow (m³/hr)", value=cur_p.get(g, {}).get("x"), min_value=0.0,
                                         format="%g", placeholder=f"Current: {dx:g}" + (f" · calculated: {value_text(was.get('x'))}" if was else ""), key=f"adm_{g}x_{rank_no}_{tag}"),
                    "y": c2.number_input(f"{ov.GRAPH_NAME[g]} · value", value=cur_p.get(g, {}).get("y"), min_value=0.0,
                                         format="%g", placeholder=f"Current: {value_text(dy)}" + (f" · calculated: {value_text(was.get('y'))}" if was else ""),
                                         key=f"adm_{g}y_{rank_no}_{tag}")}
            reason = st.text_input("Reason (kept in the audit log)", max_chars=300, key=f"adm_reason_{rank_no}_{tag}")
            b1, b2 = st.columns(2)
            save = b1.form_submit_button("Save override")
            remove = b2.form_submit_button("Remove override", disabled=not current_override)
        if save or remove:
            ok, msg = submit(token, key, meta, calc, q, h, raw, praw, reason, "remove" if remove else "save")
            st.session_state[flash_key] = (ok, msg)
            st.rerun()
        if view["history"]:
            st.markdown("**Change history**")
            st.dataframe([{"At (UTC)": e["at"], "By": f"{e['by']} ({e['role']})", "Action": e["action"],
                           "Changes": _change_text(e["changes"]), "Reason": e["reason"]} for e in reversed(view["history"])],
                         use_container_width=True, hide_index=True)
        elif current_override and not current_override.get("history") and admin_auth.role_of(token) == "proprietor":
            st.caption(f"Stored override · last changed by {current_override['updated_by']} at "
                       f"{current_override['updated_at']} UTC · reason: {current_override['reason']}")
