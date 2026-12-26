---
name: select-pump
description: Invoked with /select-pump. Select the correct pump model, impeller size (by curve colour), RPM, HP and final power from the company's pump performance graphs when a client gives a required flow rate (m3/hr), head (m) and division. Use this skill whenever a user or client states a duty point, flow and head, pump requirement, "I need a pump for X m3/hr at Y m", or asks which pump, impeller, motor or kW/HP to choose, even if they do not say "pump selection" explicitly. Also use it to add or check a pump graph file (PDF, PNG or JPG).
---

# Select Pump (/select-pump)

Picks the model, impeller size, RPM, HP and final power for a client's duty point from the company's performance graphs.

**The graph library** is the folder `references/catalog/`. Each sub-folder is a **division**, and every PDF, PNG or JPG inside it is a pump graph. There is nothing to register: folders and files are found automatically and each graph is read straight from its file (`scripts/read_graph.py`). All graphs have the layout of CE-25-180 @ 2900 rpm: a header table (model, rpm, impeller legend by colour) and three plots: head, power, efficiency (`references/graph_layout.md`).

Two modes: **A. Select a pump** (normal use) and **B. Add or check a graph**.

---

## Mode A: Select a pump

### Inputs
- **Flow** in m3/hr and **head** in metres. If either is missing, ask. Convert other units first (1 LPS = 3.6 m3/hr, 1 L/min = 0.06 m3/hr, 1 ft = 0.3048 m, 1 bar = about 10.2 m of water).
- **Division (required).** Only the graphs inside that division folder are searched. Graphs of other divisions are never searched. If the user has not named one, run the script without `--division`: it answers `DIVISION_REQUIRED` and lists the divisions found. Ask the user to pick. Do not guess, and do not search all divisions.

### Selection rule (do not change)
Curve 1 is the top curve on the head plot, then curve 2, and so on.
1. Mark the duty point (required flow, required head) on the head plot.
2. If the point lies in the area **between two curves**, choose the **upper** curve (the lowest curve still at or above the point). Between curve 1 and curve 2 means curve 1.
3. If the point is above curve 1, or beyond the flow range of every curve in the division, there is no fit. Say so. Never extrapolate.
4. The **impeller size** is the one in the graph's colour legend for the colour of the chosen curve (for example blue = 175 mm). Always take it from the colour, never from the curve order.
5. Read the **power** from the power plot, same colour curve, at the required flow.
6. **Final power = power + 25% of power** (power x 1.25). Quote kW, and HP = kW / 0.746. This graph format prints no motor HP, so the HP is the final power converted to HP. Do not round it to a standard motor size unless the user asks.

### Run the script, never read values by eye
```bash
python scripts/select_pump.py <FLOW_M3HR> <HEAD_M> --division "<Division>" [--model NAME] [--rpm N]
```
Statuses:
- `OK`: matches, lowest final power first.
- `NO_MATCH`: the point is outside the curves in that division. It lists the best head each graph gives at that flow.
- `CATALOG_EMPTY`: the division has no readable graph. Say so. Do not recommend a pump, and do not fall back to another division.
- `DIVISION_REQUIRED` / `UNKNOWN_DIVISION`: ask the user for one of the listed divisions.

The JSON has a `problems` list: graph files that could not be read (and were skipped), duplicates, and reading notes. Tell the user about any `error` entry, because a skipped graph might have been the one that fits.

`python scripts/select_pump.py --audit --division "<Division>"` lists every graph read in that division, with each curve's colour and impeller size.

### Reply format
- **Division:** ...
- **Model:** ... (pump size ..., rpm ...)
- **Impeller size:** ... mm (curve no., colour)
- **RPM:** ...
- **Head available at the required flow:** ... m (required ... m)
- **Power from graph at the required flow:** ... kW
- **Final power (+25%):** ... kW = ... HP
- **Efficiency at the duty point:** ... %

If `motor_hp_on_graph` or `motor_kw_on_graph` is present, show it as well. If `missing_fields` is not empty, write "not in catalog". Never guess.

Warnings, only when they apply:
- Duty flow below about 70% or above about 110% of the best-efficiency flow (`flow_vs_bep_pct`): efficiency will be lower.
- Head margin above about 3 m: the pump may need throttling or a trimmed impeller (mention only as an option).
- The fluid is not clean water at normal temperature: the curves are for water (see the graph's test liquid and sp. gr.) so power needs correcting.
- Several graphs match: list them, lowest final power first.
- A graph was read from a PNG/JPG (`read_via` = `ocr`): say the values were read from an image and are good to about 0.5 m of head and 0.1 kW.

For `NO_MATCH`, suggest another division, two pumps in series (more head) or in parallel (more flow), or re-checking the requirement. Do not invent a model.

---

## Mode B: Add or check a graph

To add graphs, create a folder for the division inside `references/catalog/` (if it does not exist) and put the PDF, PNG or JPG files in it. That is all: nothing is registered, and the division appears automatically. Other file types and empty folders are ignored. To make the change permanent in an installed skill, the user adds the files to the skill folder and uploads it again.

To check what was read from a file:
```bash
python scripts/read_graph.py "references/catalog/<Division>/<file>"
```
It prints the model, rpm, impeller legend (colour -> size), axis ranges and each curve (shutoff head, max flow, power range, peak efficiency). Compare these with the graph. Treat any `WARNING:` line as something to resolve, and tell the user if the file is rejected (`CANNOT READ ...`).

- **PDF with a text layer** (best): the header and axis numbers come from the text, the curves from the page image.
- **PNG / JPG**: the header text and axis numbers are read with Tesseract OCR and cross-checked: the axis numbers must be an evenly spaced series with one number per gridline, and the efficiency calculated from head, flow and power must match the efficiency curve. A file that fails is rejected with a reason, never guessed. If an image is rejected, ask for the PDF or a sharper image.
- Readings are good to about 0.5 m of head and 0.1 kW. If the company has the original curve data (Excel), use that instead.

---

## Streamlit app (same folder, same rules)

`streamlit run scripts/pump_app.py` (from the repository root) opens the selection UI: choose a division, enter flow and head, press Select pump. It imports `select_pump.py` and `graph_library.py`, so the app and this skill always apply the same rules to the same graph files. See `README.md`.
