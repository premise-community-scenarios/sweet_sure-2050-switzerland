"""Build the four STEM baselines at their reported years in Brightway."""

import argparse
from contextlib import chdir, contextmanager
import csv
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
RELEASE = ROOT / "results/stem_2026_11_24"
FROZEN = RELEASE / "build_v5/inputs"
RUN = ROOT / "results/stem_construction_metals/brightway"
SOURCE = "ecoinvent-3.12-cutoff"
BIOSPHERE = "ecoinvent-3.12-biosphere"
PROJECT = "sweet-sure-sps-construction-metals"
MODEL = "remind"
PATHWAY = "SSP2-PkBudg1000"
BASELINES = tuple(f"SPS{i}_bas0" for i in range(1, 5))


def resource_plan():
    from create_data_packages import build_plan

    package_dir = RUN / "inputs"
    descriptor = json.loads((FROZEN / "datapackage.json").read_text())
    descriptor["scenarios"] = list(BASELINES)
    staged = HERE / "inputs/stem_sps_baselines_full.csv"
    with staged.open(newline="") as stream:
        years = [int(field) for field in next(csv.reader(stream)) if field.isdecimal()]
    for resource in descriptor["resources"]:
        path = resource["path"]
        source = staged if resource["name"] == "scenario_data" else FROZEN / path
        dest = package_dir / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, dest)
    metal_spec = "configuration_file/refined_metal_inputs.yaml"
    shutil.copyfile(FROZEN / metal_spec, package_dir / metal_spec)
    descriptor_path = package_dir / "datapackage.json"
    descriptor_path.write_text(json.dumps(descriptor, indent=2) + "\n")
    archive = json.loads((RELEASE / "toolchains/clic_archive.json").read_text())
    plan = build_plan(argparse.Namespace(
        datapackage=descriptor_path, scenarios=list(BASELINES), years=years,
        project=SOURCE, source_db=SOURCE, biosphere=BIOSPHERE, model=MODEL,
        pathway=PATHWAY, output_dir=RUN,
        clic_archive=RELEASE / "toolchains" / archive["filename"],
    ))
    if plan["clic_archive"]["sha256"] != archive["sha256"]:
        raise ValueError("CLIC archive does not match the validated STEM release")
    plan["target_project"] = PROJECT
    return plan


def initialize_project(bd):
    if SOURCE not in bd.projects:
        raise ValueError(f"Missing Brightway project {SOURCE}")
    bd.projects.set_current(SOURCE)
    for name in (SOURCE, BIOSPHERE):
        if name not in bd.databases:
            raise ValueError(f"Missing database {name} in {SOURCE}")
    if PROJECT not in bd.projects:
        flows = bd.Database(BIOSPHERE).load()
        bd.projects.set_current(PROJECT)
        bd.Database(BIOSPHERE).write(flows, searchable=False)
    bd.projects.set_current(PROJECT)
    if BIOSPHERE not in bd.databases:
        raise ValueError(f"Missing {BIOSPHERE} in {PROJECT}")


def database_name(scenario, year):
    return f"stem-{scenario}-{year}-ecoinvent-3.12-cutoff"


@contextmanager
def project_lock():
    with (RUN / "project.lock").open("a") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        yield


def catalogue(bd, plan):
    bd.projects.set_current(PROJECT)
    records = []
    for scenario in BASELINES:
        for year in plan["years"]:
            name = database_name(scenario, year)
            meta = bd.databases.get(name, {})
            dependencies = sorted(meta.get("depends", []))
            database = bd.Database(name)
            count = len(database) if meta else 0
            expected = {
                "ecoinvent_version": "3.12", "system_model": "cutoff",
                "iam_model": MODEL, "pathway": PATHWAY, "external_scenarios": [scenario],
                "representative_time": f"{year}-01-01T00:00:00",
            }
            record = {"scenario": scenario, "year": year, "database": name,
                      "activities": count, "dependencies": dependencies}
            if count:
                actual = {field: meta.get(field) for field in expected}
                if actual != expected or dependencies != [BIOSPHERE]:
                    raise RuntimeError(f"Unexpected metadata or dependencies for {name}: {actual}, {dependencies}")
                if meta.get("dirty") or not database.filepath_processed().is_file():
                    raise RuntimeError(f"Missing or incomplete processed database: {name}")
                record.update(actual)
            records.append(record)
    (RUN / "databases.json").write_text(json.dumps({
        "project": PROJECT, "project_path": str(bd.projects.dir),
        "source_project": SOURCE, "premise_revision": plan["premise_revision"],
        "databases": records,
    }, indent=2) + "\n")
    return records


def build_scenario(bd, plan, scenario, years, key):
    import premise
    from datapackage import Package
    import yaml

    from premise_external_inventories import bind_external_supplier_identities, register_external_requirements
    from stem_efficiency import absolute_stem_efficiencies
    from stem_electric_boilers import swiss_electric_boilers
    from stem_heat_pumps import swiss_stem_heat_pumps
    from stem_stationary_energy import swiss_stationary_energy
    from stem_vehicle_energy import swiss_vehicle_energy
    from stem_wood_coproducts import wood_coproduct_inventories

    output = RUN / scenario
    output.mkdir(exist_ok=True)
    (output / "variables.yaml").write_text(json.dumps({
        "USER_DATA_BASE_DIR": str(output / "premise_cache"),
    }) + "\n")
    source_csv = plan["resources"]["scenario_data"]["path"]
    package = Package(plan["datapackage"])
    configuration = yaml.safe_load(Path(plan["resources"]["config"]["path"]).read_text())
    metal_spec = yaml.safe_load(Path(plan["refined_metal_requirements"]["path"]).read_text())
    bd.projects.set_current(SOURCE)
    with chdir(output):
        print(f"Building {scenario}: {years}", flush=True)
        builder = premise.NewDatabase(
            scenarios=[{"model": MODEL, "pathway": PATHWAY, "year": year,
                        "external scenarios": [{"scenario": scenario, "data": package}]}
                       for year in years],
            source_db=SOURCE, source_version="3.12", source_type="brightway",
            system_model="cutoff", biosphere_name=BIOSPHERE, key=key,
            use_absolute_efficiency=True, generate_reports=False,
            clic_options={"archive_path": plan["clic_archive"]["path"], "offline": True,
                          "freshness": "snapshot"},
        )
        register_external_requirements(builder, package, configuration, metal_spec)
        with (
            bind_external_supplier_identities(output / "supplier_identities.json", configuration),
            absolute_stem_efficiencies(SOURCE, output / "efficiencies.json",
                                       scenario_data=source_csv, scenario=scenario),
            swiss_stem_heat_pumps(source_csv, scenario, output / "heat_pumps.json"),
            wood_coproduct_inventories(source_csv, scenario, output / "wood_coproducts.json"),
            swiss_vehicle_energy(output / "vehicle_energy.json"),
            swiss_electric_boilers(source_csv, scenario, output / "electric_boilers.json"),
            swiss_stationary_energy(),
        ):
            builder.update()
            with project_lock():
                bd.projects.set_current(PROJECT)
                builder.write_db_to_brightway([database_name(scenario, year) for year in years])


def worker(bd, plan, scenario, years, key):
    with project_lock():
        missing = [row["year"] for row in catalogue(bd, plan)
                   if row["scenario"] == scenario and row["year"] in years and not row["activities"]]
    try:
        if missing:
            build_scenario(bd, plan, scenario, missing, key)
    finally:
        with project_lock():
            records = catalogue(bd, plan)
            complete = sum(bool(row["activities"]) for row in records)
            print(f"{complete}/{len(records)} databases registered in {PROJECT}", flush=True)


def run_workers(scenarios, years):
    processes = {}
    environment = dict(os.environ, OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1",
                       VECLIB_MAXIMUM_THREADS="1")
    for scenario in scenarios:
        log = RUN / f"{scenario}.log"
        with log.open("a") as stream:
            processes[scenario] = subprocess.Popen(
                [sys.executable, "-B", "-u", __file__, "--worker", scenario,
                 "--years", *map(str, sorted(years))], stdout=stream, stderr=subprocess.STDOUT,
                env=environment,
            )
    failures = [scenario for scenario, process in processes.items() if process.wait()]
    if failures:
        raise RuntimeError(f"See per-scenario logs for failed builds: {', '.join(failures)}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenarios", nargs="+", choices=BASELINES, default=BASELINES)
    parser.add_argument("--years", nargs="+", type=int, help="Select reported years for a partial run")
    parser.add_argument("--plan", action="store_true", help="Inspect the input plan without writing to Brightway")
    parser.add_argument("--worker", choices=BASELINES, help=argparse.SUPPRESS)
    args = parser.parse_args()
    sys.path.insert(0, str(ROOT / "dev"))
    import bw2data as bd

    if args.worker:
        plan = json.loads((RUN / "plan.json").read_text())
        worker(bd, plan, args.worker, set(args.years), iam_key())
        return

    plan = resource_plan()
    years = set(plan["years"] if args.years is None else args.years)
    if years - set(plan["years"]):
        parser.error(f"Choose from reported years {plan['years']}")
    import premise

    premise_checkout = Path(premise.__file__).resolve().parents[1]
    plan["premise_revision"] = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=premise_checkout, text=True).strip()
    plan["premise_version"] = str(premise.__version__)
    (RUN / "plan.json").write_text(json.dumps(plan, indent=2) + "\n")
    if args.plan:
        print(f"Prepared {len(BASELINES) * len(plan['years'])} database inputs at {RUN}")
        return
    with project_lock():
        initialize_project(bd)
    try:
        run_workers(dict.fromkeys(args.scenarios), years)
    finally:
        with project_lock():
            records = catalogue(bd, plan)
        print(f"{sum(bool(row['activities']) for row in records)}/{len(records)} databases registered in {PROJECT}", flush=True)
    if any(not row["activities"] for row in records if row["scenario"] in args.scenarios and row["year"] in years):
        raise RuntimeError("One or more requested Brightway databases are missing")


def iam_key():
    if key := os.environ.get("PREMISE_KEY"):
        return key
    keys = set(re.findall(rb"(?<![A-Za-z0-9_-])[A-Za-z0-9_-]{43}=(?![A-Za-z0-9_=-])",
                          (Path.home() / "Documents/premise.txt").read_bytes()))
    if len(keys) != 1:
        raise ValueError("Expected one IAM key in Documents/premise.txt")
    return keys.pop().decode()


if __name__ == "__main__":
    main()
