"""Annualize STEM additions and build the local, offline dashboard."""

import argparse
from collections import defaultdict
import csv
from itertools import groupby
import json
import math
from pathlib import Path

import numpy as np
from plotly.offline import get_plotlyjs
from scipy.interpolate import PchipInterpolator

if __package__:
    from .lifecycle_dashboard_data import DEFAULT_SCORES, navigation, write_dashboards
    from .sensitivity_dashboard_data import write_sensitivity_dashboard
else:
    from lifecycle_dashboard_data import DEFAULT_SCORES, navigation, write_dashboards
    from sensitivity_dashboard_data import write_sensitivity_dashboard


HERE = Path(__file__).resolve().parent
DEFAULT_OUTPUT = HERE.parents[1] / "results/stem_construction_metals/additions_dashboard"
SCENARIOS = tuple(f"SPS{i}_bas0" for i in range(1, 5))
PROJECTION_BASE_YEAR = 2025
FAMILIES = {
    "Electricity generation capacity additions": "Electricity",
    "Space and water heat boiler capacity additions in Residential sector": "Residential heat",
    "Process and space heating capacity additions in industry sectors": "Industrial heat",
    "Space water and process heat boiler capacity additions in Services sectors": "Services heat",
    "Domestic hydrogen production capacity additions": "Hydrogen production",
    "Other fuel synthesis capacity additions": "Fuel synthesis",
    "Cars stock additions": "Cars",
    "Urban buses stock additions": "Urban buses",
    "Coaches stock additions": "Coaches",
    "Light duty vehicles stock additions": "Light duty vehicles",
    "Heavy duty vehicles stock additions": "Heavy duty vehicles",
}
UNITS = {
    "GWe/yr.": ("GW electrical", 1),
    "GWth/yr.": ("GW thermal", 1),
    "GW-H2/yr.": ("GW hydrogen output", 1),
    "GW-output/yr.": ("GW fuel output", 1),
    "Million": ("vehicles", 1_000_000),
    "Thousand": ("vehicles", 1_000),
}


def annualize(total, start, end):
    """Linearly interpolate cumulative additions between the two milestones."""
    width = end - start + 1
    if total is None:
        return [None] * width
    annual = [total / width] * width
    if not math.isclose(math.fsum(annual), total, rel_tol=1e-14):
        raise ValueError(f"Annual values do not recover {start}–{end} total {total}")
    return annual


def smooth_periods(periods, totals):
    """Fit a monotone cubic to cumulative additions and take annual increments."""
    annual = []
    # A missing report leaves an empty interval and breaks the cumulative curve.
    for reported, block in groupby(zip(periods, totals, strict=True), key=lambda item: item[1] is not None):
        chunk = list(block)
        if not reported:
            annual.extend(annualize(None, start, end) for (start, end), _ in chunk)
            continue

        boundaries = [chunk[0][0][0] - 1, *(period[1] for period, _ in chunk)]
        cumulative = np.r_[0.0, np.cumsum([total for _, total in chunk])]
        curve = PchipInterpolator(boundaries, cumulative, extrapolate=False)
        for ((start, end), total), coeff in zip(chunk, curve.c.T, strict=True):
            offsets = np.arange(end - start + 2)
            # Use the local polynomial without its cumulative offset. This avoids
            # subtracting large, nearly equal numbers for tiny additions.
            changes = np.maximum(np.diff(np.polyval([*coeff[:-1], 0.0], offsets)), 0)
            weight = math.fsum(changes)
            if total == 0 or weight == 0:
                values = annualize(total, start, end)
            else:
                values = (changes / weight * total).tolist()
            if not math.isclose(math.fsum(values), total, rel_tol=1e-14):
                raise ValueError(f"Smoothed values do not recover {start}–{end} total {total}")
            annual.append(values)
    return annual


def prepare(source, annual_csv):
    groups = defaultdict(dict)
    with source.open(newline="", encoding="utf-8-sig") as stream:
        reader = csv.DictReader(stream)
        milestones = sorted(int(field) for field in reader.fieldnames if field.isdecimal())
        if PROJECTION_BASE_YEAR not in milestones[1:-1]:
            raise ValueError(f"Expected an interior reporting year for the {PROJECTION_BASE_YEAR} projection base")
        split = milestones.index(PROJECTION_BASE_YEAR)
        periods = [(left + 1, right) for left, right in zip(milestones, milestones[1:])]
        for row in reader:
            variable = row["variables"].strip()
            family = variable.split("|", 1)[0]
            if "additions" not in family:
                continue
            # The workbook repeats the word “additions” in the aggregate car row.
            family = family.removesuffix(" additions") if family.endswith("additions additions") else family
            if family not in FAMILIES:
                raise ValueError(f"Unmapped additions family: {family}")
            series = groups[family].setdefault(variable, {})
            if row["scenario"] in series or row["region"] != "CH":
                raise ValueError(f"Unexpected or duplicate additions row: {row['scenario']} / {variable}")
            series[row["scenario"]] = row

    fields = ["scenario", "region", "group", "variable", "year", "phase", "annual_additions", "even_additions", "annual_unit",
              "period_start", "period_end", "source_period_total", "source_unit"]
    families = []
    with annual_csv.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(fields)
        for family, label in FAMILIES.items():
            entries = []
            names = groups[family]
            for variable, scenarios in names.items():
                source_units = {row["unit"] for row in scenarios.values()}
                if set(scenarios) != set(SCENARIOS) or len(source_units) != 1:
                    raise ValueError(f"Scenario or unit coverage differs for {variable}")
                source_unit = source_units.pop()
                unit, scale = UNITS[source_unit]
                entry = {
                    "name": variable, "label": variable.partition("|")[2].replace("|", " › ") or "Total",
                    "unit": unit, "aggregate": any(name.startswith(variable + "|") for name in names)
                    or "|" not in variable,
                    "series": [],
                }
                for scenario in SCENARIOS:
                    row = scenarios[scenario]
                    raw = [float(row[str(year)]) if row[str(year)] else None for year in milestones]
                    if any(value is not None and (not math.isfinite(value) or value < 0) for value in raw):
                        raise ValueError(f"Invalid additions for {scenario} / {variable}")
                    reported = [value * scale if value is not None else None for value in raw]
                    totals = reported[1:]
                    # Fit both windows independently so earlier milestones cannot
                    # change the slope at the start of the projection.
                    smoothed = smooth_periods(periods[:split], totals[:split]) + smooth_periods(periods[split:], totals[split:])
                    annual = []
                    even = []
                    for (start, end), values, raw_total, total in zip(
                        periods, smoothed, raw[1:], totals, strict=True
                    ):
                        even_values = annualize(total, start, end)
                        annual.extend(values)
                        even.extend(even_values)
                        for year, value, even_value in zip(range(start, end + 1), values, even_values, strict=True):
                            phase = "projection" if year >= PROJECTION_BASE_YEAR else "before_base_year"
                            writer.writerow([scenario, "CH", label, variable, year, phase, value, even_value,
                                             unit + " per year", start, end, raw_total, source_unit])
                    entry["series"].append({"reported": reported, "annual": annual, "even": even})
                entries.append(entry)
            families.append({"label": label, "entries": entries})

    return {"years": list(range(milestones[0] + 1, milestones[-1] + 1)),
            "milestones": milestones, "periods": periods,
            "projectionBaseYear": PROJECTION_BASE_YEAR,
            "scenarios": [name.split("_", 1)[0] for name in SCENARIOS], "families": families}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=HERE / "inputs/stem_sps_baselines.csv")
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--scores-dir", type=Path, action="append", help="Directory of lifecycle scores, repeat for each scenario")
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    annual_csv = args.output_dir / "annual_additions.csv"
    payload = prepare(args.input, annual_csv)
    template = (HERE / "additions_dashboard.html").read_text(encoding="utf-8")
    data = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False).replace("<", "\\u003c")
    dashboard = args.output_dir / "index.html"
    plotly = get_plotlyjs()
    baseline_scores = DEFAULT_SCORES.with_name(DEFAULT_SCORES.name.removesuffix("_linear"))
    linear = [DEFAULT_SCORES.with_name(f"{scenario}_linear") for scenario in SCENARIOS]
    scores = args.scores_dir or [path for path in linear if (path / "independent_checks.json").is_file()]
    if not scores and (baseline_scores / "validation.json").is_file():
        scores = [baseline_scores]
    nav = ""
    if scores:
        styles = template.partition("<style>")[2].partition("</style>")[0]
        sensitivities = write_sensitivity_dashboard(args.output_dir, SCENARIOS, styles, plotly)
        comparing = write_dashboards(scores, args.output_dir, FAMILIES, styles, plotly, sensitivities)
        nav = navigation("capacity", comparing, sensitivities)
    dashboard.write_text(template.replace("__DASHBOARD_DATA__", data).replace("__PLOTLY__", plotly)
                         .replace("__DASHBOARD_NAV__", nav), encoding="utf-8")
    series = sum(len(family["entries"]) for family in payload["families"])
    print(f"Wrote {dashboard} and {annual_csv} ({series} series across {len(SCENARIOS)} baselines)")


if __name__ == "__main__":
    main()
