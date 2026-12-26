# Company graph layout (Chempro-style datasheet, one page per model and rpm)

All 21 graphs, in all three divisions, have exactly this layout (CE-25-180 @ 2900 rpm is the reference example),
so the same reader works for every one of them. Only the model, rpm, impeller sizes, colours and axis ranges change.

**Header table** (text, readable from a PDF):
- PUMP MODEL (e.g. `CE-25-180`), PUMP RPM (e.g. `2900`), PUMP SIZE, FLANGE STD., TEST LIQUID, SP. GR.
- **PUMP IMPELLER DIA legend:** coloured swatches, each followed by an impeller size, e.g.
  blue = 175 mm, green = 155 mm, red = 165 mm, purple = 145 mm.
  The impeller size of a curve is ALWAYS taken from its colour in this legend. Never from the order of the curves.

**Three plots** stacked on one flow axis (m3/hr), one coloured line per impeller size, same colours in all three:
1. Head (m), top
2. Power (kW), middle
3. Efficiency (%), bottom

Curve numbers go from the top of the head plot: curve 1 = highest head, then 2, 3, 4.
Normally the largest impeller is curve 1, and the reader warns if the legend sizes are not in that order.

**What is not on this graph:** motor HP and motor kW per impeller. HP is calculated from the final power
(kW / 0.746). If another graph format lists a motor HP/kW table, pass it with `--hp` and `--motor-kw`.

## Reading the file
`scripts/read_graph.py` reads the layout above straight from the file.

- **PDF with a text layer:** model, rpm, size, impeller legend (colour -> size) and axis numbers come from the text; the
  curves are traced from the page image.
- **PNG / JPG (or a scanned PDF):** the header text and axis numbers are read with Tesseract OCR; the curves are traced
  the same way. The result is sanity-checked (evenly spaced axis numbers, one per gridline; efficiency = flow x head /
  power must match the efficiency curve) and the file is rejected, with a reason, if it fails.

The graph must be the whole page (header table and the three plots), upright and sharp. A photo taken at an angle
is not supported.
