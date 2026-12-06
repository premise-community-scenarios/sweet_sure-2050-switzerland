"""Check the archived STEM workbook and the package evidence for every year."""

import argparse
import csv
from hashlib import file_digest
import json
from pathlib import Path
from zipfile import ZipFile


YEARS = [2020, 2025, 2030, 2035, 2040, 2045, 2050]
MATRICES = {"A_matrix.csv", "A_matrix_index.csv", "B_matrix.csv", "B_matrix_index.csv"}
DELIVERY_SHA256 = "91714c5654e8f5eaefc581d601593956b8d8e113109cfbe35c568cb54a68a23a"


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def document(path):
    return json.loads(path.read_text())


def csv_rows(path):
    with path.open(newline="") as stream:
        return list(csv.DictReader(stream))


def verify(build, archive, inputs, selected=None):
    state = document(build / "progress.json")
    plan = state["plan"]
    entries = csv_rows(inputs / "crosswalk.csv")
    workbooks = {entry["scenario"]: entry for entry in entries}
    descriptor = Path(plan["datapackage"])
    declared = set(document(descriptor)["scenarios"])
    expected = set(selected) if selected else declared
    if (
        not len(entries) == len(workbooks) == len(declared) == 40
        or len({entry["workbook"] for entry in entries}) != len(declared)
        or not (set(workbooks) == declared == set(plan["scenarios"]) == set(state["scenarios"]))
        or not expected <= declared
        or (not selected and state["status"] != "complete")
        or plan["years"] != YEARS
        or plan["input_years"] != [2020, 2022, 2025, 2030, 2035, 2040, 2050]
        or plan["interpolated_years"] != [2045]
        or (plan["model"], plan["pathway"], plan["source_version"], plan["system_model"])
        != ("remind", "SSP2-PkBudg1000", "3.12", "cutoff")
    ):
        raise ValueError("The frozen package grid does not match the release contract")
    if digest(descriptor) != plan["datapackage_sha256"]:
        raise ValueError("Frozen datapackage descriptor changed")
    for name, info in plan["resources"].items():
        if digest(Path(info["path"])) != info["sha256"]:
            raise ValueError(f"Frozen resource changed: {name}")
    for name, expected_digest in state["nox_reference_sha256"].items():
        if digest(build / "inputs/nox_baseline_2020" / name) != expected_digest:
            raise ValueError(f"Frozen NOx reference changed: {name}")
    archive_hash = digest(archive)
    if not archive_hash == DELIVERY_SHA256 == (inputs / "archive.sha256").read_text().split()[0]:
        raise ValueError("STEM delivery checksum mismatch")
    with ZipFile(archive) as bundle:
        members = [name for name in bundle.namelist() if name.endswith(".xlsx")]
        by_basename = {Path(name).name: name for name in members}
        if len(members) != len(entries) or set(by_basename) != {
            row["workbook"] for row in entries
        }:
            raise ValueError("Workbook crosswalk does not match the STEM archive")
        for row in entries:
            with bundle.open(by_basename[row["workbook"]]) as stream:
                original = file_digest(stream, "sha256").hexdigest()
            if (
                original != row["sha256"]
                or digest(inputs / "workbooks" / row["workbook"]) != original
            ):
                raise ValueError(f"Staged workbook differs from archive: {row['workbook']}")

    rows = []
    if not selected and {path.name for path in (build / "packages").glob("*.zip")} != {
        Path(entry["package"]).name for entry in state["scenarios"].values()
    }:
        raise ValueError("The final package directory does not match the forty-scenario manifest")
    for case in sorted(expected):
        entry = state["scenarios"][case]
        if entry["status"] != "complete":
            raise ValueError(f"Package validation is incomplete for {case}")
        package = Path(entry["package"])
        manifest = document(package.with_suffix(".build.json"))
        package_sha256 = digest(package)
        if (
            package.parent != build / "packages"
            or manifest["scenario"] != case
            or manifest["resources"] != plan["resources"]
            or manifest["years"] != YEARS
            or {entry["package_sha256"], manifest["package_sha256"]} != {package_sha256}
        ):
            raise ValueError(f"Unverified package identity or provenance for {case}")
        with ZipFile(package) as bundle:
            names = bundle.namelist()
            prefix = f"inventories/{plan['model']}/{plan['pathway']}-{case}"
            required = {f"{prefix}/{year}/{matrix}" for year in YEARS for matrix in MATRICES}
            matrix_members = {name for name in names if Path(name).name in MATRICES}
            if (
                len(names) != len(set(names))
                or required != matrix_members
                or bundle.testzip()
            ):
                raise ValueError(f"Incomplete or corrupt seven-year ZIP for {case}")
        checks = document(package.with_suffix(".validation.json"))
        annual_matrix = document(package.with_suffix(".audit.json"))["years"]
        annual_nox = document(build / "scenarios" / case / "gains_car_audit.json")
        coverage = document(package.with_suffix(".coverage.json"))
        matrix = {row["year"]: row for row in annual_matrix}
        nox = {row["year"]: row for row in annual_nox["years"]}
        if (
            not checks["matrix_checks_passed"]
            or not checks["input_hashes_match"]
            or checks["unlinked_exchanges"]
            or checks["missing_efficiency_targets"]
            or any(row["severity"] == "error" for row in checks["findings_by_rule"])
            or not annual_nox["all_checks_passed"]
            or not coverage["passed"]
            or coverage["source_demand_values_checked"] != len(YEARS) * 101
            or coverage["supplier_year_checks"] != len(YEARS) * 101
            or sorted(matrix) != YEARS
            or sorted(nox) != YEARS
        ):
            raise ValueError(f"An inventory check failed for {case}")
        by_year = {year: {} for year in YEARS}
        for name in ("electricity_checks", "energy_ratios", "chp_ratios", "motor_magnet_checks"):
            records = csv_rows(package.with_suffix(f".{name}.csv"))
            if {int(row["year"]) for row in records} != set(YEARS) or any(
                row["passed"].lower() != "true" for row in records
            ):
                raise ValueError(f"Incomplete or failed {name} for {case}")
            for year in YEARS:
                by_year[year][name] = sum(int(row["year"]) == year for row in records)
        for year in YEARS:
            rows.append(
                {
                    "scenario": case,
                    "year": year,
                    "workbook": workbooks[case]["workbook"],
                    "workbook_sha256": workbooks[case]["sha256"],
                    "package": package.name,
                    "package_sha256": package_sha256,
                    "activities": matrix[year]["activities"],
                    "matrix_solve_residual": matrix[year]["solve_max_absolute_residual"],
                    "nox_reference_compartment_checks": nox[year]["nox_compartments_checked"],
                    **by_year[year],
                }
            )
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", required=True, type=Path)
    parser.add_argument("--archive", required=True, type=Path)
    parser.add_argument("--input-audit", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--scenarios", nargs="+")
    args = parser.parse_args()
    rows = verify(args.build.resolve(), args.archive, args.input_audit, args.scenarios)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    temporary = args.output.with_suffix(".tmp")
    with temporary.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    temporary.replace(args.output)
    print(f"Verified workbook, package and inventory audit coverage for {len(rows)} scenario-years.")
