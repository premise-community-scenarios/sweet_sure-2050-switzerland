"""Verify and publish the approved material corrections and offline dashboard."""

import argparse
import base64
import gzip
import json
from pathlib import Path
import re
from shutil import copytree
import subprocess
import sys
from uuid import uuid4
from zipfile import ZipFile

import numpy as np
import pandas as pd

from .material_correction_inventory import OUTPUT as CORRECTIONS
from .score_lifecycle import EVENT, REPO, RUN, sha256

LIFECYCLE = RUN / "maintenance/lifecycle"
STAGE = LIFECYCLE / "material_corrections_release"
SCENARIOS = tuple(f"SPS{i}_bas0" for i in range(1, 5))
HTML = "SWEET-SURE_dashboard_standalone.html"
ZIP = Path(HTML).with_suffix(".zip").name
EXTRACTION = "RELICS extraction"
EVENT_SCORES = "event_scores.parquet"


def read_json(path):
    return json.loads(path.read_text())


def verify_candidate(scenario, source, candidate, changes):
    manifest = read_json(candidate / "validation.json")
    checks = read_json(candidate / "independent_checks.json")
    if manifest["scenario"] != scenario or checks["scenario"] != scenario or not checks["ledger_to_score_reconciliations"]:
        raise ValueError(f"Missing independent verification for {scenario}")
    correction = CORRECTIONS / f"{scenario}_corrections.parquet"
    if manifest["material_corrections"]["sha256"] != sha256(correction):
        raise ValueError(f"Scored correction ledger differs from the approved file for {scenario}")
    fields = [*EVENT, "indicator", "method_family", "scheduled_score_kg"]
    before = pd.read_parquet(source / EVENT_SCORES, columns=fields)
    after = pd.read_parquet(candidate / EVENT_SCORES, columns=fields)
    if set(before.method_family) != set(after.method_family):
        raise ValueError(f"Unexpected indicator coverage change for {scenario}")
    keys = [*EVENT, "indicator", "method_family"]
    joined = before.merge(after, on=keys, how="outer", indicator=True, validate="one_to_one", suffixes=("_old", "_new"))
    if not joined["_merge"].eq("both").all():
        raise ValueError(f"Published event coverage changes for {scenario}")
    relics = joined.loc[joined.method_family.eq("RELICS extraction via Edges")].drop(columns=["method_family", "_merge"])
    correction_scores = changes.loc[changes.method_family.eq(EXTRACTION)].groupby(
        [*EVENT, "indicator"], dropna=False, as_index=False
    ).delta_scheduled_kg.sum()
    linked = relics.merge(correction_scores, on=[*EVENT, "indicator"], how="outer", validate="one_to_one", indicator=True)
    if linked["_merge"].eq("right_only").any():
        raise ValueError(f"Approved correction targets an unscored event for {scenario}")
    delta = linked.delta_scheduled_kg.fillna(0).to_numpy()
    old = linked.scheduled_score_kg_old.to_numpy()
    new = linked.scheduled_score_kg_new.to_numpy()
    error = np.abs(new - (old + delta))
    if np.any(error > 1e-10 * (abs(old) + abs(delta)) + 1e-11):
        raise ValueError(f"New lifecycle scores differ from the approved correction for {scenario}. Max error {error.max():g} kg.")
    return {"scenario": scenario, "event_indicator_rows": len(joined), "verified_relics_rows": len(linked),
            "material_correction_rows": manifest["material_corrections"]["rows"],
            "maximum_correction_reconciliation_error_kg": float(error.max())}


def rebase_sensitivities(scenario, source, destination, changes, candidate):
    original = read_json(source / "validation.json")
    if original["scenario"] != scenario or not original["reference_reconciled"]:
        raise ValueError(f"Existing sensitivity reference is unverified for {scenario}")
    data = pd.read_csv(source / "annual_scores.csv")
    if set(data.scenario) != {scenario} or len(data) != original["annual_scores"]:
        raise ValueError(f"Sensitivity score size disagrees with the manifest for {scenario}")
    first_fit = changes.loc[changes.phase.eq("construction")]
    adjustments = []
    keys = ["case", "event_year", "family", "indicator"]
    for case in original["cases"]:
        affected = first_fit.loc[first_fit.equipment.str.fullmatch(case["equipment"])]
        if affected.empty:
            continue
        # Glider corrections occur in both vehicle alternatives. The stationary
        # chemistry swap replaces the entire LFP pack, including its overlay.
        if case["method"] != "battery" or not set(affected.module).issubset({"glider", "stationary controls"}):
            raise ValueError(f"Review overlap between the corrections and {case['id']}")
        by_year = affected.groupby(["event_year", "method_family", "indicator"], as_index=False).delta_scheduled_kg.sum()
        by_year = by_year.rename(columns={"method_family": "family", "delta_scheduled_kg": "approved_change"})
        replaces_controls = case["original"] == "LFP" and case["alternate"] != "LFP"
        if replaces_controls != set(affected.module).issubset({"stationary controls"}):
            raise ValueError(f"Unexpected stationary controls coverage in {case['id']}")
        by_year["case"] = case["id"]
        by_year["alternative_change"] = 0 if replaces_controls else by_year.approved_change
        adjustments.append(by_year)
    if not adjustments:
        raise ValueError(f"No validated sensitivity adjustments for {scenario}")
    adjustment = pd.concat(adjustments, ignore_index=True)
    data = data.merge(adjustment, on=keys, how="left", validate="one_to_one")
    data[["approved_change", "alternative_change"]] = data[["approved_change", "alternative_change"]].fillna(0)
    data["baseline_kg"] += data.approved_change
    data["alternative_kg"] += data.alternative_change
    data["delta_kg"] += data.alternative_change - data.approved_change
    np.testing.assert_allclose(data.alternative_kg, data.baseline_kg + data.delta_kg, rtol=1e-10, atol=1e-11)
    if not np.isfinite(data[["baseline_kg", "alternative_kg", "delta_kg"]].to_numpy()).all():
        raise ValueError(f"Recalculated sensitivity contains nonfinite values for {scenario}")
    published = pd.read_parquet(candidate / EVENT_SCORES, columns=[
        "equipment", "phase", "event_year", "indicator", "method_family", "scheduled_score_kg"
    ])
    published = published.loc[published.phase.eq("construction")
                              & published.method_family.eq("RELICS extraction via Edges")]
    for case in original["cases"]:
        result = data.loc[data.case.eq(case["id"]) & data.family.eq(EXTRACTION)]
        expected = published.loc[published.equipment.str.fullmatch(case["equipment"])].groupby(
            ["event_year", "indicator"]
        ).scheduled_score_kg.sum()
        compared = result.set_index(["event_year", "indicator"]).baseline_kg
        if set(compared.index) != set(expected.index):
            raise ValueError(f"Sensitivity reference years differ for {scenario}/{case['id']}")
        np.testing.assert_allclose(compared.to_numpy(), expected.loc[compared.index].to_numpy(), rtol=1e-10, atol=1e-11)
    copytree(source, destination, dirs_exist_ok=True)
    data.drop(columns=["approved_change", "alternative_change"]).to_csv(destination / "annual_scores.csv", index=False)
    original["material_correction_rebase"] = {
        "score_deltas_sha256": sha256(CORRECTIONS / f"{scenario}_score_deltas.parquet"),
        "original_scores_sha256": sha256(source / "annual_scores.csv"),
        "affected_cases": sorted(set(adjustment.case)),
        "baseline_and_passenger_variant": "include the approved glider corrections",
        "stationary_nmc_variant": "full NMC replacement without the LFP-specific controls",
        "substitutions_ledger": "component swaps relative to the pre-correction foreground",
    }
    (destination / "validation.json").write_text(json.dumps(original, indent=2) + "\n")


def validate_package(folder):
    with ZipFile(folder / ZIP) as archive:
        if archive.namelist() != [HTML] or archive.testzip() is not None:
            raise ValueError("Standalone archive failed integrity validation")
        page = archive.read(HTML).decode()
    for section in ("Capacity additions", "Compare lifecycle scores", "Detailed pivot", "Component sensitivities"):
        if section not in page:
            raise ValueError(f"Standalone dashboard is missing {section}")
    encoded = re.search(r'<script id="page-sensitivities" type="application/octet-stream">([^<]+)</script>', page)
    embedded = gzip.decompress(base64.b64decode(encoded[1])).decode()
    if "Passenger EV · Mercedes EQS hardware" not in embedded or "Stationary storage · NMC622 pack" not in embedded:
        raise ValueError("Missing battery sensitivities in the packaged dashboard")


def publish(stage):
    score_root = LIFECYCLE / "scores"
    sensitivity_root = LIFECYCLE / "component_sensitivities"
    dashboard = RUN / "additions_dashboard"
    next_dashboard = RUN / f"additions_dashboard_material_corrections_{uuid4().hex[:8]}"
    packaged = stage / "packaged"
    backup = stage / "previous_release"
    if any(path.is_file() for path in backup.rglob("*")):
        raise FileExistsError("There is already a previous release in the backup folder")
    registry_dir = REPO / "results/stem_2026_11_24"
    old, approved = ({m["label"]: m["definition"] for m in read_json(registry_dir / path)["methods"]
                      if m["family"] == "Refined-metal inputs"}
                     for path in ("refined_metals/method_registry.json", "refined_metals_oilroute_v6/method_registry.json"))
    if old != approved:
        raise ValueError("Sensitivity and approved refined-metal methods differ")
    validation = []
    for scenario in SCENARIOS:
        changes = pd.read_parquet(CORRECTIONS / f"{scenario}_score_deltas.parquet")
        candidate = stage / "scores" / f"{scenario}_linear"
        validation.append(verify_candidate(scenario, score_root / candidate.name, candidate, changes))
        rebase_sensitivities(scenario, sensitivity_root / scenario, stage / "sensitivities" / scenario, changes, candidate)
        print(f"Verified corrected scores and sensitivities for {scenario}", flush=True)
    packaged.mkdir(exist_ok=True)
    moved = []

    def move(source, target):
        if target.exists():
            raise FileExistsError(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        source.rename(target)
        moved.append((source, target))

    try:
        for scenario in SCENARIOS:
            score = f"{scenario}_linear"
            move(score_root / score, backup / "scores" / score)
            move(stage / "scores" / score, score_root / score)
            move(sensitivity_root / scenario, backup / "component_sensitivities" / scenario)
            move(stage / "sensitivities" / scenario, sensitivity_root / scenario)
        subprocess.run([sys.executable, "-B", "dev/stem_construction_metals/build_additions_dashboard.py",
                        "--output-dir", str(next_dashboard)], cwd=REPO, check=True)
        subprocess.run([sys.executable, "-B", "dev/stem_construction_metals/package_dashboard.py",
                        "--source", str(next_dashboard), "--output", str(packaged / HTML)], cwd=REPO, check=True)
        validate_package(packaged)
        move(dashboard, backup / dashboard.name)
        move(next_dashboard, dashboard)
        for asset in (HTML, ZIP):
            move(RUN / asset, backup / asset)
            move(packaged / asset, RUN / asset)
    except BaseException:
        for source, target in reversed(moved):
            target.rename(source)
        raise
    report = {"scenarios": validation, "dashboard": str(RUN / HTML), "archive": str(RUN / ZIP),
              "archive_sha256": sha256(RUN / ZIP)}
    (stage / "release_validation.json").write_text(json.dumps(report, indent=2) + "\n")
    print(RUN / HTML)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", type=Path, default=STAGE)
    publish(parser.parse_args().stage)
