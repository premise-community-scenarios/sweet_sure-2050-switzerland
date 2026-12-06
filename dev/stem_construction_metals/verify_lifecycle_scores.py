"""Reconcile published SPS lifecycle scores with the input ledger and unit scores."""

import argparse
from collections import defaultdict
from csv import DictReader
import gzip
import json
from math import fsum, isclose
from pathlib import Path
from random import Random

import numpy as np
import pandas as pd

from .score_lifecycle import EVENT, LEDGER, PHASES, RUN, sha256


def normalized_event(row):
    return tuple("" if pd.isna(row[field]) else str(row[field]) for field in EVENT)


def read_interpolation(output, manifest):
    editions = {database: int(year) for year, database in manifest.get("interpolation_backgrounds", {}).items()}
    if not editions:
        return {}
    plan = {}
    with gzip.open(output / "interpolation_weights.csv.gz", "rt", encoding="utf-8", newline="") as stream:
        for row in DictReader(stream):
            source = row["inventory_database"], row["code"]
            lower = row["lower_database"], row["lower_code"]
            upper = row["upper_database"], row["upper_code"]
            fraction = float(row["upper_weight"])
            key = (*source, row["event_year"])
            if key in plan:
                raise ValueError(f"Duplicate score interpolation entry {key}")
            if row["basis"] == "linear interpolation":
                year = int(row["event_year"])
                left = max(y for y in editions.values() if y < year)
                right = min(y for y in editions.values() if y > year)
                assert (editions[lower[0]], editions[upper[0]]) == (left, right)
                assert isclose(fraction, (year - left) / (right - left), rel_tol=1e-14)
            else:
                assert lower == upper and fraction == 0
                if row["basis"] == "undated source edition":
                    assert lower == source and not row["event_year"]
                elif row["basis"] == "source edition fallback":
                    assert lower == source and row["unresolved_editions"]
                else:
                    year = int(row["event_year"])
                    assert editions[lower[0]] == max(min(editions.values()), min(year, max(editions.values())))
            plan[key] = (lower, upper, fraction)
    return plan


def verify_scaling(output, scenario, manifest):
    events = pd.read_parquet(output / "event_scores.parquet")
    np.testing.assert_allclose(events.score_per_construction_bundle_kg * events.construction_bundles,
                               events.scheduled_score_kg, rtol=1e-13, atol=0)
    if set(events.scenario) != {scenario} or set(events.phase) != set(PHASES):
        raise ValueError("Exported scenarios or event phases differ from the request")
    sample = Random(20261204)
    keys = events[EVENT].drop_duplicates()
    sampled = {normalized_event(row) for phase in PHASES for row in sample.sample(
        keys.loc[keys.phase.eq(phase) & keys.event_year.notna()].to_dict("records"), 8)}
    undated = keys.loc[keys.event_year.isna()].to_dict("records")
    sampled.update(normalized_event(row) for row in sample.sample(undated, min(len(undated), 3)))
    plan = read_interpolation(output, manifest)
    if plan:
        sampled.update(normalized_event(row) for phase in PHASES for row in sample.sample(
            keys.loc[keys.phase.eq(phase) & keys.event_year.eq(2045)].to_dict("records"), 2))
    inventory = defaultdict(list)
    ledgers = [LEDGER]
    if manifest.get("vehicle_pack_hardware"):
        ledgers.append(output / "vehicle_pack_hardware_deltas.csv.gz")
        touched = keys.loc[keys.phase.eq("construction") & keys.event_year.eq(2025)
                           & keys.equipment.isin(item["root_name"] for item in manifest["vehicle_pack_hardware"])]
        sampled.update(normalized_event(row) for row in touched.to_dict("records"))
    if manifest.get("material_corrections"):
        correction = output / "material_correction_deltas.csv.gz"
        ledgers.append(correction)
        changed = pd.read_csv(correction)[EVENT].drop_duplicates()
        for phase, events_by_phase in changed.groupby("phase"):
            sampled.update(normalized_event(row) for row in sample.sample(
                events_by_phase.to_dict("records"), min(12, len(events_by_phase))))
    for ledger in ledgers:
        with gzip.open(ledger, "rt", encoding="utf-8", newline="") as stream:
            for row in DictReader(stream):
                if row["scenario"] != scenario or row["status"] not in {"modeled", "undated"}:
                    continue
                key = tuple(row[field] for field in EVENT)
                if key in sampled:
                    inventory[key].append(row)
    with gzip.open(output / "inventory_unit_scores.csv.gz", "rt", encoding="utf-8", newline="") as stream:
        units = {(row["inventory_database"], row["code"], row["indicator"]):
                 (float(row["score_per_reference_unit_kg"]), int(row["reference_direction"])) for row in DictReader(stream)}
    count = 0
    for event, group in events.groupby(EVENT, dropna=False):
        key = normalized_event(dict(zip(EVENT, event, strict=True)))
        if key not in sampled:
            continue
        for row in group.to_dict("records"):
            ledger = []
            for line in inventory[key]:
                if line["inventory_role"] == "direct_emission":
                    database = line["biosphere_database"]
                elif line["inventory_role"] in {"vehicle_pack_hardware_change", "material_correction"} or line["demand"]:
                    database = line["design_database"]
                else:
                    continue
                raw = float(line["demand_per_bundle"])
                source = database, line["code"]
                left, right, weight = plan.get((*source, line["event_year"]), (source, source, 0))
                if plan and line["inventory_role"] != "direct_emission":
                    assert (*source, line["event_year"]) in plan
                score_left, sign_left = units[*left, row["indicator"]]
                score_right, sign_right = units[*right, row["indicator"]]
                assert sign_left == sign_right
                ledger.append((score_left * (1 - weight) + score_right * weight) * sign_left * raw)
            assert isclose(fsum(ledger), row["score_per_construction_bundle_kg"], rel_tol=1e-10,
                           abs_tol=1e-12 * fsum(map(abs, ledger)) + 1e-24)
            count += 1
    assert count == len(sampled) * events.indicator.nunique()
    annual_group = ["event_year", "phase", "method_family", "indicator", "unit"]
    expected = events.loc[events.event_year.notna()].groupby(annual_group, sort=True).scheduled_score_kg.sum()
    reported = pd.read_csv(output / "annual_phase_totals.csv").set_index(annual_group).scheduled_score_kg
    assert list(expected.index) == list(reported.index)
    np.testing.assert_allclose(expected.to_numpy(), reported.to_numpy(), rtol=1e-12, atol=1e-24)
    return {"scored_event_rows": len(events), "year_phase_totals_verified": len(expected),
            "sampled_events": len(sampled), "ledger_to_score_reconciliations": count,
            "checked_interpolation_weight_rows": len(plan)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenario", default="SPS1_bas0")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    output = args.output or RUN / "maintenance/lifecycle/scores" / args.scenario
    manifest = json.loads((output / "validation.json").read_text())
    for filename, digest in manifest["output_sha256"].items():
        if sha256(output / filename) != digest:
            raise ValueError(f"Unexpected modification to {filename}")
    report = {"scenario": args.scenario, **verify_scaling(output, args.scenario, manifest)}
    (output / "independent_checks.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
