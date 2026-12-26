# Pump Selection

Enter the required **flow** and **head** and pick a **division**. The app searches only the pump graphs in that division
and returns the **model, impeller diameter (from the curve colour), rpm, graph power, final power in kW and HP**, with
the curves and the duty point plotted. The same folder is also the `/select-pump` Claude skill (`SKILL.md`).

## The graph library (what you maintain)
```
references/catalog/
├── Division 1/
│   ├── CE-25-140-2900.pdf
│   └── CE-32-160-2900.png
├── Division 2/
│   └── ...
└── Division 3/
    └── CE-25-180-2900.pdf
```
- Each **folder = a division**. Each **PDF, PNG or JPG in it = a pump graph**. No JSON, no registration, no upload.
- Create a folder, drop graph files in, commit. The division appears in the dropdown automatically.
- Unlimited divisions and files. Other file types, empty folders and folders starting with "." are ignored.
- Files go directly inside the division folder (sub-folders are not read). Division names are shown as written.
- Two files with the same model and rpm in one division count once (PDFs are preferred over images).

## How a graph is read
Every graph has the layout of CE-25-180 (header table with model, rpm and the impeller legend by colour, then the head,
power and efficiency plots). `scripts/read_graph.py` reads the file when the division is first used and again whenever
the file changes (about 2 s per PDF, 4 to 7 s per image).

| File | How |
|---|---|
| **PDF** (best) | Header and axis numbers from the text layer, curves from the page image. |
| **PNG / JPG** | Header and axis numbers with Tesseract OCR, curves from the pixels. |

Readings are good to about 0.5 m of head and 0.1 kW. Images are **cross-checked and rejected rather than guessed**:
the axis numbers must be an evenly spaced series with one number per gridline, and the efficiency calculated from
head, flow and power must match the efficiency curve (this catches a lost decimal point on an axis). A file that
cannot be read is skipped and listed on screen with the reason; the other graphs still work. Use a sharp, upright image
of the whole page. For the most reliable result, use the PDF.

## Selection constraints (fixed)
1. The duty point (flow, head) is placed on the head curves of the graphs **in the selected division only**.
2. If it lies between two curves, the **upper** curve is chosen (the lowest curve still at or above the point).
3. Above the top curve, or beyond the flow range of every graph searched: **NO FIT**. Nothing is extrapolated.
4. The impeller diameter is the one in the graph's colour legend for the chosen curve's colour.
5. The power is read from the power plot, same-colour curve, at the required flow.
6. Final power = graph power + 25% (x 1.25). HP = kW / 0.746. Not rounded to a standard motor size.

All of this lives in `scripts/select_pump.py`; the app, the skill and the tests all use that one file.

## Run
```bash
pip install -r requirements.txt
streamlit run scripts/pump_app.py          # run from the repository root so .streamlit/config.toml is used
```
- PDFs need **poppler** (`apt install poppler-utils`, `brew install poppler`, or poppler for Windows on your PATH).
- PNG/JPG graphs also need **Tesseract OCR** (`apt install tesseract-ocr`, `brew install tesseract`, or the Windows
  installer, on your PATH). Without it PDFs still work and images are reported as unreadable.

Command line (same rules): `python scripts/select_pump.py 10 30 --division "Division 3"`.
Check what was read from a file: `python scripts/read_graph.py "references/catalog/Division 3/CE-25-180-2900.pdf"`.

## Deploying
- **Keep the repository private.** The graphs are confidential and are stored in it.
- Streamlit Community Cloud: main file `scripts/pump_app.py`; `requirements.txt` and `packages.txt` (poppler and
  tesseract) are picked up automatically.
- To add graphs to a deployed app, commit the files into the division folder and push.

## Notes
- The curves are for the test liquid on the graph (water, sp. gr. 1.0). Other liquids need a power correction.
- The graph format has no motor HP column, so HP is the final power converted to HP.
- The rule for choosing a division automatically is not defined; the user picks the division.

## Tests
`python -m unittest discover -s tests -v` (about a minute). They cover the selection rules, division isolation, folder
discovery, reading PDF/PNG/JPG, the safety checks and the app. Tests that need poppler or tesseract are skipped if
those are not installed. The same tests run in GitHub Actions on every push.

## Shared storage (Streamlit Community Cloud)
Local files can be lost there, so use Supabase: run `supabase.sql` once in its SQL editor, then set `SUPABASE_URL` and
`SUPABASE_SERVICE_KEY` (the secret / service_role key, never a public one) in the app's secrets or the environment, above any
`[admin_users.NAME]` tables. Overrides, sign-in lock-out, the audit log and saved selections then live there. If Supabase fails the app
shows an error; it does not fall back to files. Local files are used only when neither key is set, and are not migrated.

## Projects
A **Project** is required for every selection (above Division). Names match ignoring case and extra spaces. Signed-in roles pick from
the saved list or type a new name; visitors only type. On an existing Supabase database, run `supabase_projects.sql` once.
Overrides, their history and "Stored overrides" belong to one project; a new project starts with calculated values. Overrides saved
before projects existed stay stored but are no longer applied. Changing project clears the results and the editor.

## Saved selections and dashboard
Every **Select pump** press is saved (project, time, user and role or "visitor", inputs, calculated top 3 or No Fit). A signed-in proprietor,
employee or marketing account gets a **Dashboard** switch in the sidebar: newest first, paged, filtered by project, date (India time), division
and role; open a selection to see it with today's overrides, or download all filtered rows as CSV, with the project name (text that a spreadsheet would run as
a formula is prefixed with an apostrophe).

## Admin access

Administrators can adjust the **displayed** outputs of a pump for a given duty point. Selection, ranking and every calculation stay
exactly as they are; an override is applied to a copy of the calculated result afterwards.

**Set up (on the server).** There are no default accounts; with none configured, admin sign-in is switched off.

    python scripts/admin_tool.py add-user alice employee   # asks for a password (12+ characters), prints the configuration entry

The role is one of `proprietor`, `employee` or `marketing`; every account has exactly one, set only in server configuration (never in the
browser). An account without a valid role, or an old entry that is just a hash, has no access. All three roles may adjust values. Put the
printed entry in the environment variable `PUMP_ADMIN_USERS` (JSON, `{"alice": {"hash": "...", "role": "employee"}}`), in a JSON file named by
`PUMP_ADMIN_USERS_FILE`, or in an `[admin_users.alice]` table (`hash`, `role`) of `.streamlit/secrets.toml`. The role is checked on the
server for every admin action, against the configuration as it is at that moment, so removing a role or an account ends access at once.
Only salted PBKDF2-SHA256 hashes are stored. Overrides and the audit log are kept in
`PUMP_ADMIN_DATA_DIR` (default `admin_data/`, owner-only files, not in version control, not served by Streamlit).

**Use.** Open the app with `?admin` added to its address (it is not linked anywhere), sign in, run a selection as usual. Under each pump
an **Admin · adjust outputs for this pump** form appears: model, pump size, impeller, RPM, head on curve, graph power, final power, HP,
efficiency, and the duty-point position (flow, value) on each of the Head, Power and Efficiency graphs. An empty box keeps the calculated
value. A reason is required. Follow-on values stay consistent: head margin follows head on curve, final power follows graph power × 1.25 and
HP follows final power ÷ 0.746, unless you set those directly. An override belongs to one project + division + flow + head + pump; the entered flow
and head are never changed. Every other duty point and pump is unaffected.

**What everyone sees.** Visitors see only current values: no label, original, reason or name. The exported PDF never carries labels,
originals or history, for anyone. Signed-in roles see "Adjusted by <Role>", the calculated values and the history only as follows:

| Change made by | Visible to |
|---|---|
| marketing | proprietor, employee |
| employee | proprietor |
| proprietor | proprietor |

This applies to the screens, the dashboard and the CSV. All three roles can still edit, so a filled editor box shows that a value was
adjusted, and removing the override reveals the calculated value. Overrides saved before authors were tracked carry no labels.

**Security model.**
- Authentication and permissions are server-side only. A signed-in admin is a random token in server memory (30 min idle / 8 h
  maximum), never a cookie, URL parameter or form field. Reloading the page signs out.
- Every admin action (`admin_overrides.save_override` / `remove_override`) re-checks the session itself, so there is no direct URL or
  request that changes anything without one. Unknown paths only return Streamlit's empty app shell.
- Five failed sign-ins lock that account name for 15 minutes; wrong name and wrong password give the same message and take the same time.
- Administrator-typed text is limited to a safe character set, so it can't carry markup into the page or the PDF.
- `python scripts/admin_tool.py audit` lists the audit log and checks its hash chain (also shown in the app's **Audit log** panel, filtered by the table above for employee and marketing). Each record
  names the administrator, time (UTC), action, the before and after values, the calculated values and the reason. The chain makes edits,
  removals and re-ordering detectable; it cannot stop someone with write access to the data folder, so protect that folder.
