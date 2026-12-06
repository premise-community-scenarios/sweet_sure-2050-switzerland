"""Audit a built STEM ZIP against its inputs, PV shares, and efficiency records.

Usage: python dev/validate_stem_build.py path/to/package.zip
"""

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import zipfile

import numpy as np
from openpyxl import load_workbook
import pandas as pd
import yaml

try:
    from dev.audit_pathways_package import audit
    from dev.stem_fuel_cells import (
        EFFICIENCY,
        RECOVERED,
        district_gas_chp_balances,
        district_gas_chp_efficiency,
        validate_recovered_series,
    )
except ModuleNotFoundError:
    from audit_pathways_package import audit
    from stem_fuel_cells import (
        EFFICIENCY,
        RECOVERED,
        district_gas_chp_balances,
        district_gas_chp_efficiency,
        validate_recovered_series,
    )


def validate(path):
    manifest = json.loads(path.with_suffix(".build.json").read_text())
    for resource in manifest["resources"].values():
        digest = hashlib.sha256(Path(resource["path"]).read_bytes()).hexdigest()
        assert (
            digest == resource["sha256"]
        ), f"Input changed since build: {resource['path']}"
    config = yaml.safe_load(Path(manifest["resources"]["config"]["path"]).read_text())
    frame = pd.read_csv(manifest["resources"]["scenario_data"]["path"])
    if EFFICIENCY + RECOVERED in frame.variables.values:
        validate_recovered_series(frame)
    data = frame[
        frame.scenario.eq(manifest["scenario"]) & frame.region.eq("CH")
    ].set_index("variables")
    input_years = sorted(int(c) for c in frame.columns if c.isdigit())
    chp_balances = (
        district_gas_chp_balances(data.reset_index())
        if data.index.str.startswith("Efficiency of CHP (useful output)|").any()
        else {}
    )

    def value(variable, year):
        values = data.loc[variable, [str(y) for y in input_years]].to_numpy(dtype=float)
        assert values.ndim == 1
        return float(np.interp(year, input_years, values))

    # Read Premise's actual bindings: provider copies can have arbitrary names.
    with zipfile.ZipFile(path) as archive:
        mapping = yaml.safe_load(archive.read("mapping/mapping.yaml"))
    aliases = {
        pathway: mapping[f"EXT - 0 - {pathway}"]["dataset"][0]["name"]
        for pathway in config["production pathways"]
    }

    adjustments = json.loads(path.with_suffix(".efficiencies.json").read_text())
    efficiency_checks = []
    missing_efficiency_targets = []
    for year in manifest["years"]:
        for pathway, settings in config["production pathways"].items():
            for efficiency in settings.get("efficiency", []):
                variable = efficiency["variable"]
                chp = variable in chp_balances
                target = (
                    district_gas_chp_efficiency(chp_balances[variable], year)
                    if chp
                    else value(variable, year)
                )
                if not efficiency.get("absolute"):
                    continue
                if target == 0:
                    production = value(settings["production volume"]["variable"], year)
                    if production > 0:
                        missing_efficiency_targets.append(
                            {
                                "year": year,
                                "pathway": pathway,
                                "electricity_generation_pj_per_year": production,
                                "reported_efficiency": 0,
                                "action": "retained proxy; no usable STEM target",
                            }
                        )
                    continue
                matches = [
                    r
                    for r in adjustments
                    if r["year"] == year
                    and r["activity"].lower() == aliases[pathway].lower()
                    and r["location"] == "CH"
                    and efficiency["variable"] in r["variables"]
                ]
                assert len(matches) == 1, (year, pathway, matches)
                record = matches[0]
                requested_key = "stem_useful_output_efficiency" if chp else "stem_target_efficiency"
                verified_key = "verified_allocated_efficiency" if chp else "verified_physical_efficiency"
                assert np.isclose(
                    record[requested_key], target, rtol=1e-10, atol=0
                )
                bounds = efficiency.get("bounds")
                applied = (
                    min(max(target, bounds["min"]), bounds["max"]) if bounds else target
                )
                assert np.isclose(
                    record[verified_key], applied, rtol=1e-9, atol=0
                )
                if bounds:
                    bounded = record["efficiency_bounds"]
                    assert bounded["bounds"] == bounds
                    assert bounded["clipped"] == (applied != target)
                    assert np.isclose(
                        bounded["requested_efficiency"], target, rtol=1e-10
                    )
                    assert np.isclose(
                        bounded["applied_efficiency"], applied, rtol=1e-10
                    )
                efficiency_checks.append(
                    {
                        "year": year,
                        "pathway": pathway,
                        "requested_target": target,
                        "target": applied,
                        "configured_bounds": bounds,
                        "clipped": applied != target,
                        "verified_at_adjustment": record[verified_key],
                        "basis": record["basis"],
                    }
                )

    matrix_audit = audit(path)
    assert sorted(r["year"] for r in matrix_audit["years"]) == manifest["years"]
    path.with_suffix(".audit.json").write_text(
        json.dumps(matrix_audit, indent=2) + "\n"
    )
    market = next(
        m
        for m in config["markets"]
        if m["name"] == "market for electricity, high voltage (SPS)"
    )
    pv_checks = []
    pumped_storage_checks = []
    build_log = (path.parent / "build.log").read_text()
    omitted_market_names = set(
        re.findall(r"No suppliers found for (.+?) in CH\. No market created", build_log)
    )
    zero_supply_omissions = []
    with zipfile.ZipFile(path) as archive:
        for record in matrix_audit["years"]:
            directory, year = record["matrix_directory"], record["year"]
            with archive.open(f"{directory}/A_matrix_index.csv") as stream:
                ai = pd.read_csv(stream, sep=";")
            with archive.open(f"{directory}/A_matrix.csv") as stream:
                a = pd.read_csv(
                    stream,
                    sep=";",
                    usecols=["index of activity", "index of product", "value", "flip"],
                )
            for omitted_name in sorted(omitted_market_names):
                omitted = next(
                    m for m in config["markets"] if m["name"] == omitted_name
                )
                supply = sum(
                    value(
                        config["production pathways"][p]["production volume"][
                            "variable"
                        ],
                        year,
                    )
                    for p in omitted["includes"]
                )
                if supply == 0:
                    assert not (
                        ai["name"].eq(omitted_name) & ai.location.eq("CH")
                    ).any()
                    zero_supply_omissions.append(
                        {
                            "year": year,
                            "market": omitted_name,
                            "stem_supply": 0,
                            "dangling_links": 0,
                        }
                    )
            market_id = ai.loc[
                ai["name"].eq(market["name"]) & ai.location.eq("CH"), "index"
            ].item()
            inputs = a[a["index of activity"].eq(market_id) & a.flip.eq(1)].merge(
                ai, left_on="index of product", right_on="index"
            )
            total = sum(
                value(
                    config["production pathways"][p]["production volume"]["variable"],
                    year,
                )
                for p in market["includes"]
            )
            for pathway, settings in config["production pathways"].items():
                if not pathway.startswith("pv "):
                    continue
                expected = (
                    value(settings["production volume"]["variable"], year) / total
                )
                supplier = inputs[
                    inputs["name"].str.lower().eq(aliases[pathway].lower())
                    & inputs["reference product"].eq(
                        settings["ecoinvent alias"]["reference product"]
                    )
                    & inputs.location.eq("CH")
                ]
                actual = float(supplier.value.sum())
                assert len(supplier) == (1 if expected > 0 else 0), (
                    year,
                    pathway,
                    supplier,
                )
                assert np.isclose(actual, expected, rtol=1e-9, atol=1e-12), (
                    year,
                    pathway,
                    expected,
                    actual,
                )
                pv_checks.append(
                    {
                        "year": year,
                        "pathway": pathway,
                        "supplier": aliases[pathway],
                        "expected_share": expected,
                        "exported_share": actual,
                    }
                )

            pump_settings = config["production pathways"].get(
                "hydro (pumped storage)", {}
            )
            pump_efficiency = next(
                (
                    setting
                    for setting in pump_settings.get("efficiency", [])
                    if setting.get("absolute")
                    and setting.get("includes", {}).get("technosphere")
                ),
                None,
            )
            if pump_efficiency:
                pump_id = ai.loc[
                    ai.name.eq(aliases["hydro (pumped storage)"])
                    & ai.location.eq("CH")
                    & ai["reference product"].eq("electricity, high voltage")
                    & ai.unit.eq("kilowatt hour"),
                    "index",
                ].item()
                pump_inputs = a.loc[
                    a["index of activity"].eq(pump_id) & a.flip.eq(1)
                ].merge(ai, left_on="index of product", right_on="index")
                electricity_input = pump_inputs.loc[
                    pump_inputs.unit.eq("kilowatt hour")
                    & pump_inputs.name.map(
                        lambda name: any(
                            token in name
                            for token in pump_efficiency["includes"]["technosphere"]
                        )
                    ),
                    "value",
                ].sum()
                output = a.loc[
                    a["index of activity"].eq(pump_id) & a.flip.eq(0), "value"
                ].sum()
                target = value(pump_efficiency["variable"], year)
                assert np.isclose(output / electricity_input, target, rtol=1e-7, atol=0)
                bi = pd.read_csv(
                    archive.open(f"{directory}/B_matrix_index.csv"), sep=";"
                )
                b = pd.read_csv(archive.open(f"{directory}/B_matrix.csv"), sep=";")
                bio = b.loc[b["index of activity"].eq(pump_id)].merge(
                    bi, left_on="index of biosphere flow", right_on="index"
                )
                withdrawal = bio.loc[
                    bio.name.eq("Water, turbine use, unspecified natural origin")
                    & bio.compartment.eq("natural resource"),
                    "value",
                ].sum()
                discharge = bio.loc[
                    bio.name.eq("Water") & bio.compartment.eq("water"), "value"
                ].sum()
                evaporation = bio.loc[
                    bio.name.eq("Water") & bio.compartment.eq("air"), "value"
                ].sum()
                # Cache/export exchanges have float32 precision. Comparing the
                # difference of two ~4.3 m3 flows needs an absolute tolerance.
                tolerance = 2 * float(np.spacing(np.float32(withdrawal)))
                assert np.isclose(evaporation, 0.00175, rtol=1e-7, atol=0)
                assert abs(withdrawal - discharge - evaporation) <= tolerance
                pumped_storage_checks.append(
                    {
                        "year": year,
                        "activity": aliases["hydro (pumped storage)"],
                        "stem_efficiency": target,
                        "exported_efficiency": output / electricity_input,
                        "pumping_kWh_per_kWh": electricity_input / output,
                        "withdrawal_m3": withdrawal,
                        "discharge_m3": discharge,
                        "evaporation_m3": evaporation,
                        "net_water_m3": withdrawal - discharge,
                        "water_balance_tolerance": tolerance,
                    }
                )

    unlinked = path.parent / "unlinked.log"
    assert unlinked.is_file(), "Missing inventory linking diagnostics"
    linking_diagnostics = unlinked.read_text().splitlines()
    actual_linking_errors = [
        line
        for line in linking_diagnostics
        if line.strip()
        and not re.search(r" - WARNING - new_database - LEGACY\.[A-Z0-9_]+:", line)
    ]
    assert not actual_linking_errors, actual_linking_errors[:10]
    log = build_log
    failures = re.findall(
        r"Traceback|Error processing dataset|Cannot find the biosphere flow|Could not find a biosphere flow|No candidate found for|Could not find unit for|KeyError for",
        log,
    )
    assert not failures, failures
    findings = []
    reports = sorted(path.parent.glob("export/change reports/*.xlsx"))
    assert reports, "Missing premise validation report"
    for report in reports:
        workbook = load_workbook(report, read_only=True, data_only=True)
        rows = iter(workbook["Validation Findings"].values)
        header = next(rows)
        findings.extend(dict(zip(header, row)) for row in rows if row[0] is not None)
        workbook.close()
    counts = Counter((r["severity"], r["rule ID"]) for r in findings)
    assert not any(
        r["severity"] == "error" for r in findings
    ), "premise validation errors"
    result = {
        "package": str(path.resolve()),
        "scenario": manifest["scenario"],
        "years": manifest["years"],
        "input_hashes_match": True,
        "unlinked_exchanges": 0,
        "legacy_validation_warning_log_lines": len(linking_diagnostics),
        "matrix_checks_passed": True,
        "efficiency_adjustment_checks": efficiency_checks,
        "missing_efficiency_targets": missing_efficiency_targets,
        "pv_share_checks": pv_checks,
        "pumped_storage_checks": pumped_storage_checks,
        "zero_supply_market_omissions": zero_supply_omissions,
        "premise_validation_findings": findings,
        "findings_by_rule": [
            {"severity": s, "rule": r, "count": n}
            for (s, r), n in sorted(counts.items())
        ],
        "warning_free": not findings
        and not missing_efficiency_targets
        and not re.search(r"Warning|warning", log),
        "note": "Efficiency checks verify each build-time adjustment against the STEM input. Waste combustion uses the declared inventory baseline; this is not an independent measurement of waste fuel. Matrix checks test linking and solvability, not all LCA modelling assumptions.",
    }
    if manifest.get("heat_pump_adapter_sha256"):
        try:
            from dev.audit_heat_pumps import validate_heat_pumps
        except ModuleNotFoundError:
            from audit_heat_pumps import validate_heat_pumps
        result["heat_pumps"] = validate_heat_pumps(path)
    output = path.with_suffix(".validation.json")
    output.write_text(json.dumps(result, indent=2) + "\n")
    print(
        json.dumps(
            {
                "efficiency_checks": len(efficiency_checks),
                "pv_share_checks": len(pv_checks),
                "findings_by_rule": result["findings_by_rule"],
                "warning_free": result["warning_free"],
                "report": str(output),
            },
            indent=2,
        )
    )
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path)
    validate(parser.parse_args().package)
