"""Render an indexed vector PDF of representative STEM cohort timelines."""

from collections import defaultdict
from csv import DictReader
import gzip
from html import escape
from itertools import groupby

from reportlab.lib.colors import HexColor, white
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.utils import simpleSplit
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import Paragraph

from schedule_lifecycle import OUTPUT, MAINTENANCE, key, read


WIDTH, HEIGHT = A4
LEFT, RIGHT = 43, WIDTH - 43
INK, MUTED, PALE = map(HexColor, ("#172D36", "#4B626B", "#E3EAED"))
COLORS = {stage: HexColor(color) for stage, color in
          (("construction", "#215C7D"), ("maintenance", "#A34811"), ("end_of_life", "#3A6A56"))}
PHASE_NAME = {"construction": "Construction", "maintenance": "Maintenance & replacement", "end_of_life": "End of life"}
PHASE_ORDER = dict(zip(PHASE_NAME, range(3)))
STYLE = ParagraphStyle("dataset", fontName="Helvetica", fontSize=8.6, leading=11.2, textColor=INK)
SUBTITLE = ParagraphStyle("subtitle", fontName="Helvetica", fontSize=9.5, leading=13, textColor=MUTED)
STATUS_WORDS = {"modeled": "", "sensitivity": "sensitivity", "planned_only": "parts LCI open", "undated": "lifetime, undated"}
CASE_LABELS = {
    "first_build": "Initial installation",
    "asset_retirement": "Whole-asset retirement",
    "component_retirement": "Component retirement",
    "lifetime_routine_maintenance": "Lifetime service module",
    "excluded_vehicle_maintenance": "Lifetime service module",
    "excluded_vehicle_battery": "Archived battery purchases",
    "excluded_pellet_machinery": "Renew factory machinery",
    "excluded_pellet_silo": "Renew storage silo",
    "excluded_pellet_building_parts": "Building refurbishment",
    "operation_bundled_stack": "Replace electrolyzer stack",
    "operation_bundled_drives": "Replace electrolyzer drives",
    "ccgt_hot_section": "Renew turbine blades and shields",
    "ccgt_hot_section_spent_parts": "Spent turbine blades and shields",
    "lfp_first_augmentation": "First battery augmentation",
    "lfp_augmented_pack_retirement": "Retire added battery packs",
    "wind_lubrication": "Renew turbine lubricant",
    "wind_gearbox": "Gearbox material",
    "wind_generator": "Generator material",
    "wind_gearbox_discard": "Gearbox scrap handoff",
    "wind_generator_discard": "Generator scrap handoff",
    "solar_heat_fluid_system": "Change system heat-transfer fluid",
    "solar_heat_fluid_collector": "Change collector heat-transfer fluid",
    "hydro_machinery_steel": "Renew machinery steel",
}


def paragraph(canvas, value, x, top, width, style=STYLE):
    block = Paragraph(escape(value), style)
    _, height = block.wrap(width, HEIGHT)
    if canvas:
        block.drawOn(canvas, x, top - height)
    return height


def label(canvas, text, x, y, size=9, color=INK, bold=False):
    canvas.setFillColor(color)
    canvas.setFont("Helvetica-Bold" if bold else "Helvetica", size)
    canvas.drawString(x, y, text)


def footer(canvas):
    canvas.setStrokeColor(PALE)
    canvas.line(LEFT, 37, RIGHT, 37)
    label(canvas, "SWEET-SURE   /   STEM asset lifecycles", LEFT, 22, 8, MUTED)
    canvas.setFillColor(MUTED)
    canvas.setFont("Helvetica", 8)
    canvas.drawRightString(RIGHT, 22, str(canvas.getPageNumber()))


def short_title(cohort):
    return cohort["stem_variable"].rsplit("|", 1)[-1]


def years_text(years):
    if not years or years == ("",):
        return "Undated"
    ranges = []
    for _, part in groupby(enumerate(sorted(years)), lambda item: item[1] - item[0]):
        values = [year for _, year in part]
        ranges.append(str(values[0]) if len(values) == 1 else f"{values[0]}–{values[-1]}")
    return ", ".join(ranges)


def reading_order(row):
    return (PHASE_ORDER[row["phase"]], int(row["event_year"] or 9999), row["case_id"], row["status"])


def select_rows(cohorts):
    selected = {key(row) for row in cohorts}
    rows = defaultdict(list)
    with gzip.open(OUTPUT / "lifecycle_demands.csv.gz", "rt", newline="", encoding="utf-8") as stream:
        for row in DictReader(stream):
            if key(row) not in selected or row["inventory_role"] in (
                "transfer_to_service", "remove_embedded_retirement", "cancel_embedded_retirement",
            ) or row["case_id"] in ("first_build_biosphere_offset", "waste_grate_replacement_retirement_offset"):
                continue
            rows[key(row)].append(row)
    return rows


def event_groups(rows):
    by_occurrence = defaultdict(set)
    for row in sorted(rows, key=reading_order):
        phase, case, status = key(row, ("phase", "case_id", "status"))
        year = int(row["event_year"]) if row["event_year"] else ""
        annotation = ""
        if row["inventory_role"] in ("physical_handoff", "scrap_at_cutoff"):
            annotation = " — physical handoff"
        elif row["inventory_role"] == "direct_emission":
            annotation = " — direct emission"
        if row["location"]:
            name = f"{row['name']} [{row['location']}]{annotation}"
        else:
            name = f"{row['name']}{annotation}"
        by_occurrence[phase, case, status, year].add(name)
    grouped = defaultdict(list)
    for (phase, case, status, year), names in by_occurrence.items():
        grouped[phase, case, status, tuple(sorted(names, key=str.casefold))].append(year)
    return grouped


def series_name(case, status, tasks):
    title = CASE_LABELS.get(case, tasks.get(case, case.replace("_", " ").capitalize()))
    return f"{title} ({STATUS_WORDS[status]})" if STATUS_WORDS[status] else title


def dot(canvas, x, y, color, status):
    canvas.setStrokeColor(color)
    canvas.setFillColor(color)
    if status == "planned_only":
        canvas.circle(x, y, 2.6, stroke=1, fill=0)
    elif status == "sensitivity":
        canvas.setFillColor(white)
        canvas.rect(x - 2.3, y - 2.3, 4.6, 4.6, stroke=1, fill=1)
    else:
        canvas.circle(x, y, 2.65, stroke=0, fill=1)


def chart(canvas, rows, cohort, top, tasks):
    initial = int(cohort["installation_year"])
    retire = int(cohort["retirement_year"])
    very_last = max(retire, max(int(row["event_year"] or initial) for row in rows))
    tracks = defaultdict(set)
    for row in sorted(rows, key=reading_order):
        if row["event_year"]:
            tracks[key(row, ("phase", "case_id", "status"))].add(int(row["event_year"]))
    chart_start = LEFT + 159
    chart_end = RIGHT - 11
    minimum_span = max(very_last - initial, 1)
    position = lambda year: chart_start + (chart_end - chart_start) * (year - initial) / minimum_span
    tick_step = next(step for step in (2, 5, 10, 20, 25, 50, 100) if minimum_span / step <= 7)
    ticks = sorted({initial, *range(initial, very_last, tick_step), very_last})
    if len(ticks) > 2 and (ticks[-1] - ticks[-2]) / minimum_span < 0.10:
        ticks.pop(-2)
    footer_y = top - 17 * len(tracks) - 5
    canvas.setFillColor(HexColor("#F4F7F8"))
    canvas.roundRect(chart_start - 6, footer_y + 2, chart_end - chart_start + 12, top - footer_y + 6, 5, stroke=0, fill=1)
    for year in ticks:
        x = position(year)
        canvas.setStrokeColor(PALE)
        canvas.line(x, footer_y + 3, x, top + 4)
        canvas.setFont("Helvetica", 8)
        canvas.setFillColor(MUTED)
        canvas.drawCentredString(x, footer_y - 9, str(year))
    for i, ((phase, case, status), years) in enumerate(tracks.items()):
        y = top - i * 17 - 4
        color = COLORS[phase]
        canvas.setStrokeColor(PALE)
        canvas.line(chart_start, y, chart_end, y)
        title = series_name(case, status, tasks)
        lines = simpleSplit(title, "Helvetica", 7.7, chart_start - LEFT - 10)
        for j, line in enumerate(lines[:2]):
            label(canvas, line, LEFT, y + (1 if len(lines) > 1 else -2) - 8 * j, 7.7, color)
        for year in years:
            dot(canvas, position(year), y, color, status)
    y = footer_y - 30
    offset = LEFT
    for stage, short in (("construction", "First build"), ("maintenance", "Service"), ("end_of_life", "Retirement")):
        dot(canvas, offset + 2, y + 2, COLORS[stage], "modeled")
        label(canvas, short, offset + 11, y, 8, MUTED)
        offset += {"construction": 82, "maintenance": 66, "end_of_life": 78}[stage]
    dot(canvas, offset + 2, y + 2, COLORS["maintenance"], "sensitivity")
    label(canvas, "Sensitivity", offset + 11, y, 8, MUTED)
    dot(canvas, offset + 81, y + 2, COLORS["maintenance"], "planned_only")
    label(canvas, "Inventory open", offset + 91, y, 8, MUTED)
    return y - 26


def title_page(canvas, count, scenarios):
    canvas.setFillColor(HexColor("#173541"))
    canvas.rect(0, HEIGHT - 257, WIDTH, 257, stroke=0, fill=1)
    label(canvas, "SWEET-SURE 2050    /    SWITZERLAND", LEFT, HEIGHT - 64, 11, HexColor("#B1D3DC"), True)
    for top, line in ((HEIGHT - 119, "Asset lifecycle"), (HEIGHT - 167, "timelines")):
        label(canvas, line, LEFT, top, 43, white, True)
    label(canvas, f"{count} technology designs   •   {len(scenarios)} STEM scenarios", LEFT, HEIGHT - 218, 13, white)
    y = HEIGHT - 302
    for heading, description in (
        ("One installation cohort per technology",
         "Each page shows a real STEM scenario and installation year. The example uses the largest annual "
         "installation cohort for the design, prioritizing an example with a threshold crossing for gas hot-section "
         "service or LFP augmentation and later swap when available."),
        ("How to read the events",
         "Filled dots show scheduled source or model quantities. Open squares show sensitivities. Open circles "
         "show planned work with an unresolved inventory. Undated service bundles appear in the lists below each "
         "chart. Nearby events can share a year. Spent components follow the existing one-year treatment convention."),
        ("How to read the datasets",
         "Dataset names and locations are listed by event. Identical dataset sets at several dates share an entry. "
         "The companion signed CSV includes quantities and accounting offsets. Cut-off and material handoffs carry no recovery credit."),
        ("Coverage",
         "The illustrated designs are the approved new-installation assets in SPS1–SPS4 from 2025 onward. "
         "The existing nuclear opening stock is outside this set. The schedule includes retirement years after 2050."),
    ):
        label(canvas, heading, LEFT, y, 13, INK, True)
        y -= 13
        y -= paragraph(canvas, description, LEFT, y, RIGHT - LEFT, SUBTITLE) + 24
    footer(canvas)
    canvas.showPage()


def contents(canvas, cohorts):
    per_page = 31
    for start in range(0, len(cohorts), per_page):
        heading = "Technology index" if not start else "Technology index continued"
        label(canvas, heading, LEFT, HEIGHT - 64, 26, INK, True)
        label(canvas, "Select a technology to jump to its timeline.", LEFT, HEIGHT - 89, 10, MUTED)
        for offset, cohort in enumerate(cohorts[start:start + per_page]):
            y = HEIGHT - 118 - offset * 20.5
            name = f"{short_title(cohort)}  /  {cohort['equipment'].replace('_', ' ')}"
            line = simpleSplit(name, "Helvetica", 9.2, RIGHT - LEFT)[0]
            label(canvas, line, LEFT, y, 9.2, COLORS["construction"])
            canvas.linkRect("", f"asset-{start + offset}", (LEFT, y - 4, RIGHT, y + 10), relative=0, thickness=0)
            canvas.setStrokeColor(PALE)
            canvas.line(LEFT, y - 8, RIGHT, y - 8)
        footer(canvas)
        canvas.showPage()


def dataset_pages(canvas, cohort, rows, tasks, index, coverage):
    name = short_title(cohort)
    canvas.bookmarkPage(f"asset-{index}")
    canvas.addOutlineEntry(name, f"asset-{index}", level=0)
    label(canvas, "ASSET LIFECYCLE", LEFT, HEIGHT - 38, 8.5, COLORS["construction"], True)
    display = name if len(name) < 70 else name[:67] + "…"
    title = ParagraphStyle("asset-title", fontName="Helvetica-Bold", fontSize=20, leading=24, textColor=INK)
    y = HEIGHT - 50
    y -= paragraph(canvas, display, LEFT, y, RIGHT - LEFT, title) + 8
    subtitle = (f"{cohort['scenario'].replace('_bas0', '')}  /  Installed {cohort['installation_year']}"
                f"  /  Asset life {cohort['lifetime_years']} years  /  End of life {cohort['retirement_year']}")
    y -= paragraph(canvas, subtitle, LEFT, y, RIGHT - LEFT, SUBTITLE) + 6
    y -= paragraph(canvas, cohort["stem_variable"], LEFT, y, RIGHT - LEFT, STYLE) + 17
    y = chart(canvas, rows, cohort, y, tasks)
    if not any(row["phase"] == "maintenance" and row["status"] == "modeled" for row in rows):
        note = {
            "sensitivity_with_lci": "Quantified maintenance is shown as a sensitivity for this design.",
            "documented_zero_routine_replacement": "The product declaration assumes zero routine replacements.",
            "identified_service_flows_in_operation": "Identified service flows remain in the operating inventory.",
            "no_defensible_cohort_event": "Cohort service quantities and dates remain open. See the coverage register.",
        }.get(coverage, "This cohort has no dated base-case maintenance demand.")
        y -= paragraph(canvas, note, LEFT, y, RIGHT - LEFT, SUBTITLE) + 10

    def next_page():
        footer(canvas)
        canvas.showPage()
        label(canvas, "DATASET LIST CONTINUED", LEFT, HEIGHT - 37, 8.5, COLORS["construction"], True)
        return HEIGHT - 50 - paragraph(canvas, display, LEFT, HEIGHT - 50, RIGHT - LEFT, title) - 13

    last_phase = None
    for (phase, case, status, names), years in event_groups(rows).items():
        when = years_text(tuple(years))
        case_title = f"{when}   |   {series_name(case, status, tasks)}"
        if y < 104:
            y = next_page()
            last_phase = None
        if phase != last_phase:
            label(canvas, PHASE_NAME[phase].upper(), LEFT, y, 9, COLORS[phase], True)
            y -= 15
            last_phase = phase
        y -= paragraph(canvas, case_title, LEFT, y, RIGHT - LEFT, SUBTITLE) + 3
        for entry in names:
            length = paragraph(None, entry, LEFT + 7, y, RIGHT - LEFT - 7)
            if y - length < 49:
                y = next_page()
                y -= paragraph(canvas, f"{PHASE_NAME[phase]} / {case_title}", LEFT, y, RIGHT - LEFT, SUBTITLE) + 5
            y -= paragraph(canvas, entry, LEFT + 7, y, RIGHT - LEFT - 7) + 1.3
        y -= 9
    footer(canvas)
    canvas.showPage()


def main():
    cohorts = sorted(read(OUTPUT / "representative_cohorts.csv"), key=lambda row: (row["stem_variable"], row["equipment"]))
    rows = select_rows(cohorts)
    if len(rows) != len(cohorts):
        raise ValueError("Missing representative lifecycle data")
    tasks = {row["case_id"]: row["task"] for row in read(MAINTENANCE / "cases.csv")}
    coverage = {row["equipment"]: row["coverage"] for row in read(OUTPUT / "maintenance_design_coverage.csv")}
    destination = OUTPUT / "STEM_technology_lifecycle_timelines.pdf"
    temporary = destination.with_suffix(".tmp")
    canvas = Canvas(str(temporary), pagesize=A4, pageCompression=1)
    canvas.setTitle("SWEET-SURE STEM technology lifecycle timelines")
    canvas.setAuthor("SWEET-SURE scenario analysis")
    title_page(canvas, len(cohorts), {row["scenario"] for row in cohorts})
    contents(canvas, cohorts)
    for i, cohort in enumerate(cohorts):
        dataset_pages(canvas, cohort, rows[key(cohort)], tasks, i, coverage[cohort["equipment"]])
    canvas.save()
    temporary.replace(destination)
    print(destination)


if __name__ == "__main__":
    main()
