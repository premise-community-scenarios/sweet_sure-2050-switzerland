"""Render a one-page lifecycle example for each selected STEM asset type."""

from collections import defaultdict

from reportlab.lib.colors import HexColor, white
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfgen.canvas import Canvas

from plot_lifecycle_timelines import (
    COLORS, HEIGHT, INK, LEFT, MUTED, PALE, PHASE_NAME, RIGHT, STYLE, SUBTITLE,
    dot, footer, label, paragraph, select_rows, series_name, short_title, years_text,
)
from schedule_lifecycle import MAINTENANCE, OUTPUT, key, read


SECTORS = (
    ("Power and storage", (
        ("Solar photovoltaic", "pv_commercial"),
        ("Wind turbines", "wind"),
        ("Hydropower", "reservoir"),
        ("Geothermal power", "geothermal"),
        ("Stationary battery storage", "battery_central_lfp"),
        ("Pumped storage", "pumped"),
        ("Gas turbine power", "ccgt"),
        ("Combined heat and power", "gas_chp_small"),
        ("Waste-to-energy", "waste_power_only"),
    )),
    ("Heat and hot water", (
        ("Heat pumps", "pump_industry"),
        ("Electric boilers", "electric_industry"),
        ("Combustion boilers", "gas_boiler_residential"),
        ("Solar thermal", "solar_space"),
    )),
    ("Hydrogen and fuels", (
        ("Water electrolysis", "pem_initial"),
        ("Hydrogen from reforming", "smr_ccs_initial"),
        ("Stationary fuel cells", "hydrogen_fuel_cell_industry"),
        ("Renewable gas production", "gaya_waste_gasification"),
        ("Synthetic liquid fuels", "ptl_diesel"),
        ("Solid biofuel processing", "pellets_factory"),
    )),
    ("Road transport", (
        ("Passenger cars", "passenger car, battery electric, medium SUV"),
        ("Buses and coaches", "passenger bus, battery electric - overnight charging, 13m single deck urban bus"),
        ("Light commercial vehicles", "light commercial vehicle production"),
        ("Heavy trucks", "lorry production, diesel, 26 metric ton"),
    )),
)
TITLE = ParagraphStyle("type-title", fontName="Helvetica-Bold", fontSize=26, leading=30, textColor=INK)
EVENT = ParagraphStyle("event", fontName="Helvetica-Bold", fontSize=8.6, leading=10.7, textColor=INK)
PHASE_LABELS = {"construction": "Construction", "maintenance": "Maintenance", "end_of_life": "End of life"}
STATUS_POSITION = {"modeled": 0, "sensitivity": -4.6, "planned_only": 4.6}
OVERVIEW_NAMES = {"lfp_original_pack_swap": "Replace original battery block",
                  "lfp_original_pack_swap_discard": "Treat the removed battery block"}


def cover(canvas):
    canvas.setFillColor(HexColor("#173541"))
    canvas.rect(0, HEIGHT - 223, A4[0], 223, stroke=0, fill=1)
    label(canvas, "SWEET-SURE 2050    /    SWITZERLAND", LEFT, HEIGHT - 54, 10, HexColor("#B1D3DC"), True)
    label(canvas, "Lifecycle timelines", LEFT, HEIGHT - 112, 39, white, True)
    label(canvas, "by asset type", LEFT, HEIGHT - 158, 39, white, True)
    label(canvas, f"{sum(len(entries) for _, entries in SECTORS)} representative STEM cohorts", LEFT, HEIGHT - 194, 12, white)
    paragraph(canvas, "Each page shows one example from SPS1–SPS4, with modeled event years and selected dataset names. "
              "Examples show the maintenance patterns of the chosen cohorts. Select an asset type to jump to its page.",
              LEFT, HEIGHT - 249, RIGHT - LEFT, SUBTITLE)
    for column, sectors in enumerate((SECTORS[:2], SECTORS[2:])):
        x = LEFT + column * 268
        y = HEIGHT - 319
        for sector, entries in sectors:
            label(canvas, sector.upper(), x, y, 9, MUTED, True)
            y -= 24
            for title, _ in entries:
                label(canvas, title, x, y, 10, COLORS["construction"], True)
                canvas.linkRect("", title, (x, y - 4, x + 240, y + 11), relative=0, thickness=0)
                y -= 23
            y -= 11
    footer(canvas)
    canvas.showPage()


def plot_events(canvas, rows, cohort, top):
    first = int(cohort["installation_year"])
    last = max(int(cohort["retirement_year"]), *(int(r["event_year"]) for r in rows if r["event_year"]))
    left, right = LEFT + 109, RIGHT - 14
    span = last - first
    step = next(step for step in (5, 10, 20, 50) if span / step <= 6)
    ticks = sorted({first, last, *range(first + step, last, step)})
    if len(ticks) > 2 and ticks[-1] - ticks[-2] < span * 0.10:
        ticks.pop(-2)

    def x_at(year):
        return left + (year - first) / span * (right - left)

    canvas.setFillColor(HexColor("#F4F7F8"))
    canvas.roundRect(left - 13, top - 84, right - left + 26, 89, 6, stroke=0, fill=1)
    for year in ticks:
        x = x_at(year)
        canvas.setStrokeColor(PALE)
        canvas.line(x, top - 74, x, top - 6)
        canvas.setFillColor(MUTED)
        canvas.setFont("Helvetica", 8)
        canvas.drawCentredString(x, top - 97, str(year))
    for i, (phase, title) in enumerate(PHASE_LABELS.items()):
        y = top - 13 - i * 27
        label(canvas, title, LEFT, y - 3, 9, COLORS[phase], True)
        canvas.setStrokeColor(PALE)
        canvas.line(left, y, right, y)
        for year, status in sorted({(int(r["event_year"]), r["status"]) for r in rows
                                    if r["phase"] == phase and r["event_year"]}):
            dot(canvas, x_at(year), y + STATUS_POSITION[status], COLORS[phase], status)
    for x, status, title in ((LEFT, "modeled", "Modeled"), (LEFT + 89, "sensitivity", "Sensitivity"),
                             (LEFT + 182, "planned_only", "Inventory open")):
        dot(canvas, x + 3, top - 115, MUTED, status)
        label(canvas, title, x + 12, top - 118, 8, MUTED)
    return top - 146


def event_name(row):
    place = f" [{row['location']}]" if row["location"] else ""
    return f"{row['name']}{place}"


def supplier_rank(row):
    # Show fitted assets first, then the main material quantities. Keep emissions
    # and handoffs available as fallbacks for events with no linked supplier.
    is_treatment = row["inventory_role"] == "treatment" and float(row["demand_per_bundle"] or 0) < 0
    return (0 if is_treatment else 1, 0 if row["code"] else 1,
            {"unit": 0, "kilogram": 1, "cubic meter": 2, "kilowatt hour": 3}.get(row["unit"], 4),
            -abs(float(row["demand_per_bundle"] or 0)), event_name(row).casefold())


def case_details(rows):
    events = defaultdict(list)
    for row in rows:
        events[key(row, ("phase", "case_id", "status"))].append(row)
    for phase in PHASE_LABELS:
        phase_events = [(case, status, members) for (row_phase, case, status), members in events.items() if row_phase == phase]
        for case, status, members in sorted(phase_events, key=lambda event: min(int(row["event_year"] or 9999) for row in event[2])):
            years = {int(row["event_year"]) for row in members if row["event_year"]}
            when = years_text(tuple(years))
            if years and any(not row["event_year"] for row in members):
                when += " + undated"
            suppliers = list(dict.fromkeys(event_name(row) for row in sorted(members, key=supplier_rank)))
            yield phase, case, status, when, suppliers


def event_layout(details, tasks, per_case, style):
    rows = []
    last_phase = None
    for phase, case, status, when, suppliers in details:
        new_phase = phase != last_phase
        last_phase = phase
        title = series_name(case, status, tasks)
        summary = " · ".join(suppliers[:per_case])
        remaining = len(suppliers) - per_case
        if remaining > 0:
            summary += f" · +{remaining} more"
        height = max(paragraph(None, when, 0, 0, 82, STYLE),
                     paragraph(None, title, 0, 0, RIGHT - LEFT - 104, EVENT) +
                     paragraph(None, summary, 0, 0, RIGHT - LEFT - 104, style))
        rows.append((new_phase, phase, when, title, summary, height))
    return rows, sum(height + 5 + 18 * new_phase for new_phase, _, _, _, _, height in rows)


def render_example(canvas, sector, title, cohort, rows, tasks):
    canvas.bookmarkPage(title)
    canvas.addOutlineEntry(title, title, 0)
    label(canvas, sector.upper(), LEFT, HEIGHT - 39, 9, COLORS["construction"], True)
    y = HEIGHT - 51 - paragraph(canvas, title, LEFT, HEIGHT - 51, RIGHT - LEFT, TITLE) - 7
    meta = (f"{cohort['scenario'].replace('_bas0', '')}   /   Installed {cohort['installation_year']}   /   "
            f"Service life {cohort['lifetime_years']} years   /   End of life {cohort['retirement_year']}")
    y -= paragraph(canvas, meta, LEFT, y, RIGHT - LEFT, SUBTITLE) + 3
    y -= paragraph(canvas, f"Example: {short_title(cohort)}", LEFT, y, RIGHT - LEFT, STYLE) + 19
    y = plot_events(canvas, rows, cohort, y)
    details = list(case_details(rows))
    table, height = event_layout(details, tasks, 2, STYLE)
    if height > y - 69:
        table, height = event_layout(details, tasks, 1, STYLE)
    if height > y - 69:
        raise ValueError(f"Event list does not fit the one-page format for {title}")
    for new_phase, phase, when, case, summary, height in table:
        if new_phase:
            label(canvas, PHASE_NAME[phase].upper(), LEFT, y, 8.5, COLORS[phase], True)
            canvas.setStrokeColor(PALE)
            canvas.line(LEFT, y - 4, RIGHT, y - 4)
            y -= 18
        paragraph(canvas, when, LEFT, y, 82, STYLE)
        used = paragraph(canvas, case, LEFT + 99, y, RIGHT - LEFT - 104, EVENT)
        paragraph(canvas, summary, LEFT + 99, y - used, RIGHT - LEFT - 104, STYLE)
        y -= height + 5
    paragraph(canvas, "Additional suppliers and accounting details are in the full technology PDF and signed inventory.",
              LEFT, 60, RIGHT - LEFT, STYLE)
    footer(canvas)
    canvas.showPage()


def main():
    choices = {row["equipment"]: row for row in read(OUTPUT / "representative_cohorts.csv")}
    selected = [choices[asset] for _, entries in SECTORS for _, asset in entries]
    schedules = select_rows(selected)
    tasks = {row["case_id"]: row["task"] for row in read(MAINTENANCE / "cases.csv")}
    tasks.update(OVERVIEW_NAMES)
    destination = OUTPUT / "STEM_asset_type_lifecycle_timelines.pdf"
    temporary = destination.with_suffix(".tmp")
    try:
        canvas = Canvas(str(temporary), pagesize=A4, pageCompression=1)
        canvas.setTitle("SWEET-SURE STEM lifecycle timelines by asset type")
        canvas.setAuthor("SWEET-SURE scenario analysis")
        cover(canvas)
        for sector, entries in SECTORS:
            for title, equipment in entries:
                cohort = choices[equipment]
                render_example(canvas, sector, title, cohort, schedules[key(cohort)], tasks)
        canvas.save()
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)
    print(destination)


if __name__ == "__main__":
    main()
