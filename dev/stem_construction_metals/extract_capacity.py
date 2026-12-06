"""Copy installed capacity, capacity additions and vehicle additions from STEM."""

import argparse
import csv
from io import BytesIO
from pathlib import Path
import re
from zipfile import ZipFile

from openpyxl import load_workbook


HERE = Path(__file__).resolve().parent
YEARS = (2020, 2022, 2025, 2030, 2035, 2040, 2050)
CAPACITY = re.compile(r"\bcapacity\b", re.IGNORECASE)
OTHER_MEASURES = re.compile(r"\b(capacity factor|efficiency)\b", re.IGNORECASE)


def read_baseline(data, label, filename):
    workbook = load_workbook(data, read_only=True, data_only=True, keep_links=False)
    try:
        rows = workbook[label].iter_rows(max_col=5 + len(YEARS), values_only=True)
        if next(rows) != ("Model", "Scenario", "Region", "Variable", "Unit", *YEARS):
            raise ValueError(f"Unexpected columns in {filename}/{label}")
        seen = set()
        for index, (model, _, region, variable, unit, *values) in enumerate(rows, 2):
            family = variable.split("|", 1)[0] if isinstance(variable, str) else ""
            capacity = CAPACITY.search(family) and not OTHER_MEASURES.search(family)
            vehicle_additions = family.strip().casefold().endswith(
                (" stock additions", " stock additions additions")
            )
            if not (capacity or vehicle_additions):
                continue
            # Some rows under SPS2–SPS4 repeat the template's SPS1 cell label.
            if model not in (None, "STEM") or region != "CH" or variable in seen:
                raise ValueError(f"Unexpected or duplicate row in {filename}/{label}:{index}")
            seen.add(variable)
            if not unit:
                raise ValueError(f"Missing unit in {filename}/{label}:{index}")
            yield "STEM", f"{label}_bas0", region, variable, unit, *values
        if not seen:
            raise ValueError(f"No capacity or additions rows in {filename}/{label}")
    finally:
        workbook.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True, type=Path)
    args = parser.parse_args()
    rows = []
    with ZipFile(args.archive.expanduser()) as archive:
        for label in ("SPS1", "SPS2", "SPS3", "SPS4"):
            filename = f"STEM_to_Premise_{label}_2035.xlsx"
            if archive.namelist().count(filename) != 1:
                raise ValueError(f"Expected one {filename} in {args.archive}")
            rows.extend(read_baseline(BytesIO(archive.read(filename)), label, filename))
    destination = HERE / "inputs/stem_sps_baselines.csv"
    temporary = destination.with_suffix(".tmp")
    with temporary.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(("model", "scenario", "region", "variables", "unit", *YEARS))
        writer.writerows(rows)
    temporary.replace(destination)
    print(f"Wrote {len(rows)} capacity, capacity addition and vehicle addition rows to {destination}")


if __name__ == "__main__":
    main()
