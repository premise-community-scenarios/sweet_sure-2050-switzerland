"""Reconcile the November indicator release and compare its scenario totals."""

import argparse
from hashlib import file_digest
import json
from pathlib import Path

import numpy as np
import pandas as pd

TOTAL_KEYS = ["model", "scenario", "region", "year", "impact_category", "unit"]
REPORTING_YEARS = [2020, 2025, 2030, 2035, 2040, 2045, 2050]


def sha256(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def changes(current, comparison, name):
    keys = [key for key in TOTAL_KEYS if key != "scenario"]
    scope = ["case", *keys]
    evidence = current.merge(
        comparison[scope + ["value"]],
        on=scope,
        how="left",
        validate="one_to_one",
        suffixes=("", "_comparison"),
    )
    if evidence.value_comparison.isna().any():
        raise ValueError(f"Missing comparison data in {name}")
    evidence = evidence.rename(columns={"value": "value_current"})
    evidence["comparison"] = name
    evidence["change"] = evidence.value_current - evidence.value_comparison
    reference = evidence.value_comparison.abs()
    evidence["relative_change"] = evidence.change / reference.where(reference > 0)
    return evidence


def material_rows(rows):
    scale = rows.groupby(["case", "impact_category"]).value_comparison.transform(
        lambda values: values.abs().max()
    )
    difference = rows.change.abs()
    return rows.loc[
        difference.ge(0.1 * rows.value_comparison.abs())
        & difference.gt(1e-8 * scale + 1e-12)
    ]


def compare_method_registries(previous, current):
    old = {entry["indicator"]: entry for entry in previous["methods"]}
    new = {entry["indicator"]: entry for entry in current["methods"]}
    if set(old) != set(new):
        raise ValueError(
            "The historical and current method registries cover different indicators"
        )
    return pd.DataFrame(
        {
            "impact_category": name,
            "unit": new[name]["unit"],
            "changed_registry_fields": ", ".join(
                field for field in sorted(old[name].keys() | new[name].keys())
                if old[name].get(field) != new[name].get(field)
            ),
        }
        for name in sorted(new)
    )


def demand_by_scenario(base, expected_cases, checksums):
    demand = {}
    for case in sorted(expected_cases):
        (path,) = (base / "scenarios" / case).glob("*_demands.csv")
        if sha256(path) != checksums[str(path.relative_to(base))]:
            raise ValueError(f"Changed demand data for {case}")
        frame = pd.read_csv(path, float_precision="round_trip")
        if (
            frame.duplicated(["year", "variable"]).any()
            or set(frame.year) != set(REPORTING_YEARS)
            or set(frame.scenario_unit) != {"PJ/yr."}
            or not np.isfinite(frame.scenario_demand).all()
            or frame.scenario_demand.lt(0).any()
        ):
            raise ValueError(f"Invalid demand data for {case}")
        demand[case] = frame[["year", "variable", "scenario_demand"]]
    return demand


def attribute_change(delta, scenario, parent):
    demand_keys = ["year", "variable"]
    attributed = delta.merge(
        scenario.rename(columns={"scenario_demand": "scenario_demand_PJ"}),
        on=demand_keys,
        how="left",
        validate="many_to_one",
    ).merge(
        parent.rename(columns={"scenario_demand": "parent_demand_PJ"}),
        on=demand_keys,
        how="left",
        validate="many_to_one",
    )
    demand_columns = ["scenario_demand_PJ", "parent_demand_PJ"]
    if attributed[demand_columns].isna().any().any():
        raise ValueError("A contribution lacks scenario or parent demand")
    scenario_demand, parent_demand = [attributed[name] for name in demand_columns]
    current = attributed.value_scenario.fillna(0) / scenario_demand.where(scenario_demand > 0)
    reference = attributed.value_parent.fillna(0) / parent_demand.where(parent_demand > 0)
    average = (current.fillna(reference) + reference.fillna(current)).fillna(0) / 2
    attributed["change_due_to_demand"] = (scenario_demand - parent_demand) * average
    attributed["change_due_to_supply_chain"] = (
        attributed.contribution_change - attributed.change_due_to_demand
    )
    return attributed


def reconcile_independent_scores(root, totals, variables, provenance, base):
    """Bind the published values to the package-level calculation and audit files."""
    if sha256(base / "completion_summary.json") != provenance["base_summary_sha256"]:
        raise ValueError("EF/RELICS completion summary changed")
    records = []
    for case in sorted(totals.case.unique()):
        (manifest_path,) = (base / "scenarios" / case).glob("*.manifest.json")
        manifest = json.loads(manifest_path.read_text())
        manifest_key = str(manifest_path.relative_to(base))
        package = Path(manifest["package"])
        package_digest = provenance["packages"][package.name]
        if (
            sha256(manifest_path) != provenance["base_manifests_sha256"][manifest_key]
            or manifest["status"] != "complete"
            or manifest["calculation"]["years"] != REPORTING_YEARS
            or manifest["calculation"]["package_sha256"] != package_digest
            or manifest["calculation"]["working_package_sha256"] != package_digest
            or sha256(package) != package_digest
        ):
            raise ValueError(f"Invalid package binding for {case}")
        base_check = manifest_path.with_name(
            f"{manifest_path.name.removesuffix('.manifest.json')}_independent_validation.json"
        )
        ef_relics = json.loads(base_check.read_text())
        if (
            not ef_relics["passed"]
            or len(ef_relics["checks"]) != 81 * len(REPORTING_YEARS)
        ):
            raise ValueError(f"Incomplete EF/RELICS audit for {case}")
        digest = sha256(base_check)
        for row in ef_relics["checks"]:
            label, unit = manifest["methods"][row["method"]]
            if (
                row["solve_normwise_backward_error"]
                > ef_relics["normwise_backward_error_tolerance"]
            ):
                raise ValueError(f"Unreliable EF/RELICS solve for {case}/{row['year']}")
            records.append(
                {
                    "case": case,
                    "year": row["year"],
                    "impact_category": label,
                    "unit": unit,
                    "calculated_score": row["pathways_score"],
                    "independent_score": row["independent_score"],
                    "relative_tolerance": ef_relics["relative_tolerance"],
                    "absolute_tolerance": ef_relics["absolute_tolerance"],
                    "validation_sha256": digest,
                }
            )
        directory = root / "scenarios" / case
        case_units = (
            totals.loc[totals.case.eq(case), ["impact_category", "unit"]]
            .drop_duplicates()
            .set_index("impact_category").unit
        )
        for year in REPORTING_YEARS:
            metal_path = directory / f"{year}_validation.json"
            metal = json.loads(metal_path.read_text())
            if not metal["passed"] or metal["year"] != year or len(metal["checks"]) != 65:
                raise ValueError(f"Incomplete metal/alloy audit for {case}/{year}")
            for name, expected in metal["outputs_sha256"].items():
                if sha256(directory / name) != expected:
                    raise ValueError(f"Changed metal/alloy source result for {case}/{name}")
            digest = sha256(metal_path)
            for row in metal["checks"]:
                if (
                    row["year"] != year
                    or row["verified_demand_count"] != len(variables)
                    or max(
                        row["normwise_backward_error"],
                        row["pathways_normwise_backward_error"],
                    ) > 1e-12
                    or row["unmatched_eligible_edges"] != 0
                ):
                    raise ValueError(f"Invalid metal/alloy audit for {case}/{year}")
                records.append(
                    {
                        "case": case,
                        "year": year,
                        "impact_category": row["indicator"],
                        "unit": case_units[row["indicator"]],
                        "calculated_score": row["score"],
                        "independent_score": row["independent_score"],
                        "relative_tolerance": 1e-8,
                        "absolute_tolerance": (len(variables) + 1) * 1e-7,
                        "validation_sha256": digest,
                    }
                )

    scores = pd.DataFrame(records)
    score_keys = ["case", "year", "impact_category", "unit"]
    coupled = totals[score_keys + ["value"]].merge(
        scores, on=score_keys, how="outer", validate="one_to_one", indicator=True
    )
    if not coupled._merge.eq("both").all():
        raise ValueError("Released and independently checked coordinates differ")
    np.testing.assert_allclose(coupled.value, coupled.calculated_score, rtol=1e-10, atol=2e-5)
    within = np.isclose(
        coupled.calculated_score,
        coupled.independent_score,
        rtol=coupled.relative_tolerance,
        atol=coupled.absolute_tolerance,
    )
    if not np.isfinite(coupled.independent_score).all() or not within.all():
        raise ValueError("Recomputed report scores exceed the release tolerances")
    return coupled.drop(columns="_merge")


def release(root, previous, descriptor, output):
    output.mkdir(exist_ok=True, parents=True)
    expected_cases = set(json.loads(descriptor.read_text())["scenarios"])
    totals = pd.read_parquet(root / "indicator_totals.parquet")
    if totals.duplicated(TOTAL_KEYS).any() or not np.isfinite(totals.value).all():
        raise ValueError("Invalid annual result coordinates or values")
    registry = json.loads((root / "method_registry.json").read_text())
    methods = {entry["indicator"]: entry["unit"] for entry in registry["methods"]}
    assert len(methods) == len(registry["methods"]) == 146
    for method, unit in (
        totals[["impact_category", "unit"]]
        .drop_duplicates()
        .itertuples(index=False, name=None)
    ):
        assert methods[method] == unit, (method, unit)
    totals["case"] = totals.scenario.str.rsplit(" - ", n=1).str[-1]
    assert set(totals.case) == expected_cases
    assert set(totals.year) == set(REPORTING_YEARS) and set(totals.region) == {"CH"}
    per_case = totals.groupby(["case", "year"]).impact_category.nunique()
    assert len(per_case) == len(expected_cases) * len(REPORTING_YEARS)
    assert per_case.eq(146).all()
    summary = json.loads((root / "completion_summary.json").read_text())
    assert summary["independent_checks"] == len(totals) == 40_880
    for name, expected in summary["outputs_sha256"].items():
        if sha256(root / name) != expected:
            raise ValueError(f"Release artifact changed: {name}")

    data = pd.read_parquet(root / "df_final.parquet")
    required_groups = {"sector", "variable", "location"}
    assert required_groups <= set(data.columns)
    assert set(data.location) == {"CH", "EU wo CH", "RoW"}
    assert np.isfinite(data.value).all()
    assert not data.duplicated([*TOTAL_KEYS, *sorted(required_groups)]).any()
    actual_totals = data.groupby(TOTAL_KEYS, as_index=False).value.sum()
    reconciled = totals.merge(
        actual_totals,
        on=TOTAL_KEYS,
        validate="one_to_one",
        suffixes=("_released", "_contributions"),
    )
    assert len(reconciled) == len(totals)
    err = reconciled.value_contributions - reconciled.value_released
    np.testing.assert_allclose(
        reconciled.value_contributions,
        reconciled.value_released,
        rtol=1e-10,
        atol=1e-10,
    )
    reconciled.assign(difference=err).to_csv(
        output / "contribution_reconciliation.csv", index=False
    )

    historical = pd.read_csv(
        previous / "indicator_totals.csv", float_precision="round_trip"
    )
    if historical.duplicated(TOTAL_KEYS).any() or not np.isfinite(historical.value).all():
        raise ValueError("Invalid previous baseline result coordinates or values")
    historical["case"] = historical.scenario.str.rsplit(" - ", n=1).str[-1]
    baseline = totals.loc[totals.case.str.endswith("_bas0")].copy()
    assert historical.case.nunique() == baseline.case.nunique() == 4
    method_comparison = compare_method_registries(
        json.loads((previous / "method_registry.json").read_text()), registry
    )
    method_comparison.to_csv(output / "method_comparison.csv", index=False)
    baseline_comparison = changes(baseline, historical, "previous release").merge(
        method_comparison, on=["impact_category", "unit"], validate="many_to_one"
    )
    baseline_comparison.to_csv(output / "baseline_comparison.csv", index=False)

    parent = baseline.rename(columns={"case": "parent"})
    sensitivities = totals.loc[~totals.case.str.endswith("_bas0")].copy()
    sensitivities["parent"] = sensitivities.case.str.split("_").str[0] + "_bas0"
    parents = (
        sensitivities[["case", "parent"]]
        .drop_duplicates()
        .merge(parent, on="parent", validate="many_to_many")
    )
    sensitivity_comparison = changes(sensitivities, parents, "current parent baseline")
    sensitivity_comparison.to_csv(output / "sensitivity_comparison.csv", index=False)
    assert len(baseline_comparison) + len(sensitivity_comparison) == len(totals)

    material_baselines = material_rows(baseline_comparison)
    material_sensitivities = material_rows(sensitivity_comparison)
    provenance = json.loads((root / "provenance.json").read_text())
    base = Path(summary["base_results"])
    independent = reconcile_independent_scores(
        root, totals, summary["variables"], provenance, base
    )
    independent.to_csv(output / "independent_reconciliation.csv", index=False)
    scenario_demands = demand_by_scenario(
        base, expected_cases, provenance["base_demands_sha256"]
    )
    channel_keys = ["sector", "variable", "location"]
    selected_baselines = data.merge(
        material_baselines[TOTAL_KEYS], on=TOTAL_KEYS, validate="many_to_one"
    )
    selected_baselines["magnitude"] = selected_baselines.value.abs()
    (
        selected_baselines.sort_values("magnitude", ascending=False)
        .groupby(TOTAL_KEYS, sort=False)
        .head(3)
        .drop(columns="magnitude")
        .rename(columns={"value": "current_contribution"})
        .to_csv(output / "material_baseline_contributions.csv", index=False)
    )

    # Attach the largest measured contribution changes for each material sensitivity.
    drivers = []
    by_scenario = {
        name.rsplit(" - ", 1)[-1]: frame
        for name, frame in data.groupby("scenario", sort=False)
    }
    method_keys = ["year", "impact_category", "unit"]
    driver_keys = [*method_keys, *channel_keys]
    for case, rows in material_sensitivities.groupby("case", sort=False):
        selected = rows[method_keys]
        parent_case = rows.parent.iat[0]
        own = by_scenario[case].merge(selected, on=method_keys, validate="many_to_one")
        other = by_scenario[parent_case][driver_keys + ["value"]].merge(
            selected, on=method_keys, validate="many_to_one"
        )
        delta = own.merge(
            other,
            on=driver_keys,
            how="outer",
            validate="one_to_one",
            suffixes=("_scenario", "_parent"),
        )
        delta["contribution_change"] = delta.value_scenario.fillna(
            0
        ) - delta.value_parent.fillna(0)
        actual_delta = delta.groupby(
            method_keys, as_index=False
        ).contribution_change.sum()
        expected_delta = rows.merge(actual_delta, on=method_keys, validate="one_to_one")
        assert len(expected_delta) == len(rows)
        np.testing.assert_allclose(
            expected_delta.contribution_change, expected_delta.change, rtol=1e-9, atol=1e-10
        )
        delta["magnitude"] = delta.contribution_change.abs()
        dominant = (
            delta.sort_values("magnitude", ascending=False)
            .groupby(method_keys, sort=False)
            .head(3)
        )
        attributed = attribute_change(
            dominant, scenario_demands[case], scenario_demands[parent_case]
        )
        drivers.append(attributed.assign(case=case, parent=parent_case))
    if drivers:
        pd.concat(drivers, ignore_index=True).to_csv(
            output / "material_sensitivity_drivers.csv", index=False
        )

    report = {
        "scenarios": len(expected_cases),
        "scenario_years": len(per_case),
        "indicators": len(methods),
        "totals_reconciled": len(reconciled),
        "independent_scores_reconciled": len(independent),
        "max_absolute_contribution_difference": float(err.abs().max()),
        "baseline_totals_compared": len(baseline_comparison),
        "sensitivity_totals_compared": len(sensitivity_comparison),
        "material_baseline_changes": len(material_baselines),
        "material_sensitivity_changes": len(material_sensitivities),
        "methods_with_changed_registry_fields": int(
            method_comparison.changed_registry_fields.ne("").sum()
        ),
        "material_baseline_contributions_scope": "Current contribution levels. The previous release supplies annual totals only.",
        "sensitivity_attribution": "Change in demand multiplied by the average contribution per PJ. The balance is the change in contribution per PJ. At zero demand, the counterpart's contribution per PJ is used.",
        "previous_registry_sha256": sha256(previous / "method_registry.json"),
        "release_registry_sha256": sha256(root / "method_registry.json"),
        "comparison_sha256": {
            path.name: sha256(path) for path in sorted(output.glob("*.csv"))
        },
    }
    (output / "validation.json").write_text(json.dumps(report, indent=2) + "\n")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release", required=True, type=Path)
    parser.add_argument("--previous", required=True, type=Path)
    parser.add_argument("--descriptor", type=Path, default=Path("datapackage.json"))
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    print(
        json.dumps(
            release(args.release, args.previous, args.descriptor, args.output), indent=2
        )
    )
