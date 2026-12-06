"""Audit saved STEM cells before formatting, with workbook coordinates for flags."""

import argparse
from collections import Counter
import csv
import json
import math
from pathlib import Path
import re

import yaml

from compare_stem_exports import YEARS, number, workbook_cells

COLUMNS = dict(zip(YEARS, "FGHIJKL"))
CHECK_GROUPS = {
    "Final energy consumption": ("Industry", "Services", "Residential", "Transport"),
    "Fuel input to energy conversion and DAC": (
        "Electricity and heat",
        "Biofuel production",
        "Hydrogen production",
        "DAC",
    ),
    "Total Primary energy consumption": ("Domestic production", "Imports", "-Exports"),
}
BLANK_TOKENS = (None, "", "-", "- ", " ", "n.a.")


def variables_used(item):
    if isinstance(item, dict):
        for key, value in item.items():
            if key == "variable" and isinstance(value, str):
                yield value
            yield from variables_used(value)
    elif isinstance(item, list):
        for value in item:
            yield from variables_used(value)


def export_rows(cells):
    headers = [cells[f"{column}1"][1] for column in COLUMNS.values()]
    if headers != YEARS:
        raise ValueError(f"Unexpected export years: {headers}")
    return [
        (int(address[1:]), value.strip(), cells.get("E" + address[1:], (None, None))[1])
        for address, (_, value, _) in cells.items()
        if re.fullmatch(r"D[0-9]+", address)
        and address != "D1"
        and isinstance(value, str)
        and value.strip()
    ]


def audit_checks(cells, workbook, scenario, flags, balances):
    labels = {
        v: addr[1:]
        for addr, (_, v, _) in cells.items()
        if re.fullmatch(r"B[0-9]+", addr)
    }
    for address, (kind, value, formula) in cells.items():
        if kind == "e" or (formula is not None and value is None):
            flags.writerow(
                (
                    scenario,
                    workbook,
                    "check",
                    address,
                    "",
                    "",
                    "",
                    value,
                    "",
                    "check_cell_error_or_missing_cache",
                )
            )
    for column in "CDEFGH":
        year = int(cells[column + "2"][1])
        for label, terms in CHECK_GROUPS.items():
            address = column + labels[label]
            expected = sum(
                (-1 if term.startswith("-") else 1)
                * cells[column + labels[term.lstrip("-")]][1]
                for term in terms
            )
            actual = cells[address][1]
            passed = math.isclose(actual, expected, rel_tol=1e-10, abs_tol=1e-8)
            balances.writerow(
                (
                    scenario,
                    workbook,
                    "check",
                    address,
                    label,
                    year,
                    "PJ/yr.",
                    actual,
                    expected,
                    1e-8,
                    passed,
                )
            )


def audit(args):
    with (args.output / "crosswalk.csv").open(newline="") as stream:
        crosswalk = list(csv.DictReader(stream))
    mapped = set(variables_used(yaml.safe_load(args.config.read_text())))
    current, previous, counts = {}, {}, Counter()
    with (
        (args.output / "raw_flags.csv").open("w", newline="") as flag_stream,
        (args.output / "raw_comparisons.csv").open(
            "w", newline=""
        ) as comparison_stream,
        (args.output / "energy_balances.csv").open("w", newline="") as balance_stream,
        (args.output / "raw_variable_coverage.csv").open(
            "w", newline=""
        ) as coverage_stream,
    ):
        flags = csv.writer(flag_stream)
        flags.writerow(
            (
                "scenario",
                "workbook",
                "sheet",
                "cell",
                "variable",
                "unit",
                "year",
                "value",
                "comparison_value",
                "flag",
            )
        )
        comparisons = csv.writer(comparison_stream)
        comparisons.writerow(
            (
                "scenario",
                "workbook",
                "sheet",
                "cell",
                "variable",
                "unit",
                "year",
                "value",
                "reference",
                "reference_sheet",
                "reference_cell",
                "reference_unit",
                "reference_value",
            )
        )
        balances = csv.writer(balance_stream)
        balances.writerow(
            (
                "scenario",
                "workbook",
                "sheet",
                "cell",
                "variable",
                "year",
                "unit",
                "actual",
                "expected",
                "absolute_tolerance",
                "passed",
            )
        )
        coverage = csv.writer(coverage_stream)
        coverage.writerow(
            ("scenario", "variable", "unit", "cell", "direct_configuration_reference")
        )
        for entry in crosswalk:
            scenario, filename, sheet = (
                entry[k] for k in ("scenario", "workbook", "sheet")
            )
            sheets = workbook_cells((args.output / "workbooks" / filename).read_bytes())
            cells = sheets[sheet]
            old_sheets = workbook_cells((args.previous / filename).read_bytes())
            (old_sheet,) = [name for name in old_sheets if name.startswith("SPS")]
            old_cells = old_sheets[old_sheet]
            previous[scenario] = (
                old_sheet,
                old_cells,
                {v: (r, u) for r, v, u in export_rows(old_cells)},
            )
            rows = {}
            for row, variable, unit in export_rows(cells):
                if variable in rows:
                    raise ValueError(
                        f"Duplicate variable at {filename}:{sheet}!D{row}: {variable}"
                    )
                rows[variable] = (row, unit)
                coverage.writerow(
                    (scenario, variable, unit, f"D{row}", variable in mapped)
                )
                prior_year = None
                for year, column in COLUMNS.items():
                    address = f"{column}{row}"
                    kind, value, formula = cells.get(address, (None, None, None))
                    counts["audited_export_cells"] += 1
                    issues = []
                    if kind == "e":
                        issues.append("excel_error")
                    elif formula is not None and value is None:
                        issues.append("missing_formula_cache")
                    elif value in BLANK_TOKENS:
                        issues.append("gap_or_placeholder")
                    elif not number(value) or not math.isfinite(value):
                        issues.append("nonnumeric_or_nonfinite")
                    if number(value):
                        floor = 0.1 if unit == "PJ/yr." else 0.01
                        if value < -1e-9:
                            issues.append("negative")
                        if (
                            number(prior_year)
                            and max(abs(value), abs(prior_year)) >= floor
                        ):
                            if (value == 0) != (prior_year == 0):
                                issues.append("zero_transition")
                            elif abs(value - prior_year) >= max(
                                floor, 0.5 * abs(prior_year)
                            ):
                                issues.append("sharp_year_change")
                    for issue in issues:
                        counts[issue] += 1
                        flags.writerow(
                            (
                                scenario,
                                filename,
                                sheet,
                                address,
                                variable,
                                unit,
                                year,
                                value,
                                prior_year,
                                issue,
                            )
                        )
                    prior_year = value
            current[scenario] = (sheet, cells, rows)
            audit_checks(sheets["check"], filename, scenario, flags, balances)
            print(f"Audited saved workbook cells for {scenario}", flush=True)

        for entry in crosswalk:
            scenario, filename = entry["scenario"], entry["workbook"]
            sheet, cells, rows = current[scenario]
            references = [("previous_delivery", previous[scenario])]
            if not scenario.endswith("_bas0"):
                references.append(
                    ("parent_baseline", current[scenario.split("_")[0] + "_bas0"])
                )
            for label, (reference_sheet, reference_cells, reference_rows) in references:
                for variable, (row, unit) in rows.items():
                    ref_row, ref_unit = reference_rows.get(variable, (None, None))
                    for year, column in COLUMNS.items():
                        address = f"{column}{row}"
                        ref_address = (
                            f"{column}{ref_row}" if ref_row is not None else ""
                        )
                        value = cells.get(address, (None, None))[1]
                        ref_value = reference_cells.get(ref_address, (None, None))[1]
                        counts[f"{label}_comparisons"] += 1
                        if isinstance(value, (float, int)) and isinstance(
                            ref_value, (float, int)
                        ):
                            equivalent = math.isclose(
                                value, ref_value, rel_tol=1e-6, abs_tol=1e-9
                            )
                        else:
                            equivalent = value == ref_value
                        if not equivalent or unit != ref_unit:
                            counts[f"{label}_differences"] += 1
                            comparisons.writerow(
                                (
                                    scenario,
                                    filename,
                                    sheet,
                                    address,
                                    variable,
                                    unit,
                                    year,
                                    value,
                                    label,
                                    reference_sheet,
                                    ref_address,
                                    ref_unit,
                                    ref_value,
                                )
                            )
                            if unit != ref_unit:
                                counts[f"{label}_unit_differences"] += 1
    (args.output / "raw_audit_summary.json").write_text(
        json.dumps(counts, indent=2) + "\n"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--previous", required=True, type=Path)
    parser.add_argument("--config", required=True, type=Path)
    audit(parser.parse_args())
