"""Reconcile the formatted STEM candidate against workbook cells and demand mappings."""

import argparse
import csv
import json
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

from audit_stem_delivery import BLANK_TOKENS, COLUMNS, export_rows, variables_used
from compare_stem_exports import workbook_cells
from create_data_packages import DEFAULT_YEARS, file_hash
from stem_fuel_cells import EFFICIENCY, FUEL_E, FUEL_H, RECOVERED, UNALLOCATED_FUEL


def verify(root, descriptor, config):
    candidate = root / "scenario_data_candidate.csv"
    frame = pd.read_csv(candidate, keep_default_na=False, float_precision="round_trip")
    years = list(COLUMNS)
    columns = [str(year) for year in years]
    metadata = ["model", "scenario", "region", "variables", "unit"]
    assert frame.columns.tolist() == metadata + columns
    assert not frame.duplicated(metadata[:4]).any()
    assert set(frame.model) == {"STEM"} and set(frame.region) == {"CH"}
    assert np.isfinite(frame[columns].to_numpy(dtype=float)).all()

    package = json.loads(descriptor.read_text())
    configuration = yaml.safe_load(config.read_text())
    mapped = set(variables_used(configuration))
    demands = {
        key: settings["production volume"]["variable"]
        for key, settings in configuration["production pathways"].items()
        if key.startswith("FE_")
    }
    assert set(frame.scenario) == set(package["scenarios"])
    assert len(demands) == 101
    assert set(demands.values()) <= mapped
    with (root / "crosswalk.csv").open(newline="") as stream:
        crosswalk = list(csv.DictReader(stream))
    assert len(crosswalk) == len(set(frame.scenario)) == 40

    raw_cells, demand_checks = 0, 0
    exceptions = []
    for entry in crosswalk:
        scenario = entry["scenario"]
        workbook = root / "workbooks" / entry["workbook"]
        assert file_hash(workbook) == entry["sha256"]
        cells = workbook_cells(workbook.read_bytes())[entry["sheet"]]
        original = pd.DataFrame(
            [
                [
                    variable,
                    unit,
                    *[
                        cells.get(f"{col}{row}", (None, None))[1]
                        for col in COLUMNS.values()
                    ],
                ]
                for row, variable, unit in export_rows(cells)
            ],
            columns=["variables", "unit", *columns],
        ).set_index("variables")
        raw_labels = {
            value
            for address, (_, value, _) in cells.items()
            if address.startswith("B")
            and address[1:].isdigit()
            and address != "B1"
            and value
        }
        assert raw_labels == {entry["sheet"]}, (entry, raw_labels)
        original[columns] = original[columns].apply(pd.to_numeric, errors="coerce")
        expected = original[columns].copy()
        efficiency = expected.index.str.startswith("Efficiency")
        expected.loc[efficiency] = (
            expected.loc[efficiency]
            .where(expected.loc[efficiency].ne(0))
            .bfill(axis=1)
            .ffill(axis=1)
        )
        expected = expected.fillna(0)
        expected.loc["Imports|Electricity"] = (
            expected.loc["Imports|Electricity"] - expected.loc["Exports|Electricity"]
        ).clip(lower=0)
        actual = frame[frame.scenario.eq(scenario)].set_index("variables")
        assert mapped <= set(actual.index), (scenario, mapped - set(actual.index))
        np.testing.assert_allclose(
            actual.loc[expected.index, columns].to_numpy(float),
            expected.to_numpy(float),
            atol=1e-12,
            rtol=1e-12,
            err_msg=scenario,
        )
        expected_units = original.unit.map(
            lambda unit: "0" if unit in BLANK_TOKENS else unit
        )
        assert actual.loc[expected.index, "unit"].eq(expected_units).all(), scenario
        raw_cells += expected.size
        for label, factor in (("Pressure water", 0.6), ("Boiling water", 0.4)):
            np.testing.assert_allclose(
                actual.loc[
                    f"Electricity generation|Nuclear fuel|{label}", columns
                ].to_numpy(float),
                factor
                * expected.loc["Electricity generation|Nuclear Fuel"].to_numpy(float),
                rtol=1e-12,
            )
        for pathway, variable in demands.items():
            assert actual.loc[variable, "unit"] == "PJ/yr.", (scenario, pathway)
            demand = actual.loc[variable, columns].to_numpy(float)
            assert (demand >= 0).all(), (scenario, pathway)
            assert (np.interp(DEFAULT_YEARS, years, demand) >= 0).all()
            demand_checks += len(DEFAULT_YEARS)
        for pathway, settings in configuration["production pathways"].items():
            for efficiency in settings.get("efficiency", []):
                if not efficiency.get("absolute"):
                    continue
                variable = efficiency["variable"]
                volume = settings["production volume"]["variable"]
                for year in DEFAULT_YEARS:
                    volumes = actual.loc[volume, columns].to_numpy(float)
                    targets = actual.loc[variable, columns].to_numpy(float)
                    production = np.interp(year, years, volumes)
                    target = np.interp(year, years, targets)
                    if production > 0 and target == 0:
                        exceptions.append(
                            (
                                scenario,
                                year,
                                pathway,
                                volume,
                                production,
                                variable,
                                target,
                            )
                        )

    audit = pd.read_csv(root / "fuel_cell_source_balance.csv")
    assert (
        len(audit) == len(crosswalk) * len(years)
        and not audit.duplicated(["scenario", "year"]).any()
    )
    table = frame.set_index(["scenario", "variables"])
    for row in audit.itertuples(index=False):
        column = str(row.year)
        e, h, f = row.saved_electricity_PJ, row.saved_heat_PJ, row.saved_fuel_PJ
        useful = e + h
        allocated_e = f * e / useful if useful else 0
        allocated_h = f * h / useful if useful else 0
        for label, value in (
            (FUEL_E + RECOVERED, allocated_e),
            (FUEL_H + RECOVERED, allocated_h),
            (EFFICIENCY + RECOVERED, e / f if f else 0),
            (UNALLOCATED_FUEL, f if not useful else 0),
        ):
            np.testing.assert_allclose(
                table.loc[(row.scenario, label), column], value, rtol=1e-12, atol=1e-12
            )

    with (root / "positive_generation_without_efficiency.csv").open(
        "w", newline=""
    ) as stream:
        writer = csv.writer(stream)
        writer.writerow(
            (
                "scenario",
                "year",
                "pathway",
                "production_variable",
                "production",
                "efficiency_variable",
                "efficiency",
            )
        )
        writer.writerows(exceptions)
    return {
        "candidate_sha256": file_hash(candidate),
        "rows": len(frame),
        "original_values_reconciled": raw_cells,
        "scenarios": sorted(frame.scenario.unique()),
        "stem_years": years,
        "reporting_years": DEFAULT_YEARS,
        "demand_variables": len(demands),
        "demand_coverage_checks": demand_checks,
        "config_variables": len(mapped),
        "positive_generation_without_efficiency": len(exceptions),
        "fuel_cell_source_year_checks": len(audit),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-audit", required=True, type=Path)
    parser.add_argument("--descriptor", type=Path, default=Path("datapackage.json"))
    parser.add_argument(
        "--config", type=Path, default=Path("configuration_file/config.yaml")
    )
    args = parser.parse_args()
    report = verify(args.input_audit, args.descriptor, args.config)
    rendered = json.dumps(report, indent=2) + "\n"
    (args.input_audit / "candidate_validation.json").write_text(rendered)
    print(rendered, end="")
