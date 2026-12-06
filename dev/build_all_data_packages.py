"""Build and validate all STEM packages with isolated workers and resumable state.

Run with the premise Python environment. Inputs and premise source are frozen
under the output directory. Validated ZIPs are collected in packages/.
"""

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import queue
import re
import shutil
import subprocess
import sys
import threading
import time

try:
    from dev.create_data_packages import (
        ROOT,
        build_plan,
        file_hash,
        parse_args,
        resolve_key,
    )
except ModuleNotFoundError:
    from create_data_packages import (
        ROOT,
        build_plan,
        file_hash,
        parse_args,
        resolve_key,
    )

SCRIPTS = [
    "build_all_data_packages.py",
    "create_data_packages.py",
    "stem_efficiency.py",
    "stem_heat_pumps.py",
    "stem_wood_coproducts.py",
    "stem_vehicle_energy.py",
    "stem_electric_boilers.py",
    "stem_stationary_energy.py",
    "audit_electric_boiler_package.py",
    "audit_aggregate_electric_package.py",
    "audit_vehicle_energy_package.py",
    "audit_stationary_energy_package.py",
    "stem_source_cache.py",
    "stem_fuel_cells.py",
    "validate_wood_coproducts.py",
    "compare_heat_pump_inventories.py",
    "premise_compat.py",
    "premise_external_inventories.py",
    "validate_stem_build.py",
    "audit_heat_pumps.py",
    "audit_pathways_package.py",
    "audit_stem_electricity.py",
    "audit_stem_energy_ratios.py",
    "audit_stem_chp_package.py",
    "validate_package_coverage.py",
    "audit_gains_car_emissions.py",
    "audit_motor_magnet_package.py",
]
PREMISE_ROOT = ROOT.parent / "premise"
TESTED_RUN = ROOT / "dev/smoke_sps1_ei312_20260928/mapping_fixed_run"
NOX_BASELINE = ROOT / "dev/reference_data/nox_baseline_2020"
NOX_MATRICES = (
    "A_matrix.csv",
    "B_matrix.csv",
    "A_matrix_index.csv",
    "B_matrix_index.csv",
)


def now():
    return datetime.now(timezone.utc).isoformat()


def write_json(path, value):
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, indent=2) + "\n")
    temporary.replace(path)


def prepare(output, batch_scenarios=None, premise_root=PREMISE_ROOT):
    state_path = output / "progress.json"
    if state_path.exists():
        state = json.loads(state_path.read_text())
        if batch_scenarios is not None and set(batch_scenarios) != set(
            state["plan"]["scenarios"]
        ):
            raise ValueError(
                "Frozen batch scenario selection changed; use a new output directory"
            )
        for resource in state["plan"]["resources"].values():
            if file_hash(resource["path"]) != resource["sha256"]:
                raise ValueError("Frozen batch inputs changed; refusing to resume")
        return state
    try:
        from dev.audit_motor_magnet_package import (
            check_premise_source,
            source_reference,
        )
    except ModuleNotFoundError:
        from audit_motor_magnet_package import check_premise_source, source_reference

    premise_root = Path(premise_root).resolve()
    check_premise_source(premise_root)
    premise_commit = subprocess.check_output(
        ["git", "-C", str(premise_root), "rev-parse", "HEAD"], text=True
    ).strip()
    selection = ["--scenarios", *batch_scenarios] if batch_scenarios else []
    plan = build_plan(parse_args(["--output-dir", str(output), *selection]))
    nox_provenance = NOX_BASELINE / "provenance.json"
    nox_hashes = json.loads(nox_provenance.read_text())["sha256"]
    for name in NOX_MATRICES:
        if file_hash(NOX_BASELINE / name) != nox_hashes[name]:
            raise ValueError(f"NOx reference checksum mismatch: {name}")
    nox_hashes = {name: nox_hashes[name] for name in NOX_MATRICES}
    nox_hashes["provenance.json"] = file_hash(nox_provenance)
    if any((output / name).exists() for name in ["inputs", "software", "packages"]):
        raise ValueError(
            "Incomplete batch setup already exists; inspect it before reusing this directory"
        )
    descriptor = json.loads(Path(plan["datapackage"]).read_text())
    inputs = output / "inputs"
    inputs.mkdir()
    shutil.copy2(plan["datapackage"], inputs / "datapackage.json")
    for resource in descriptor["resources"]:
        destination = inputs / resource["path"]
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / resource["path"], destination)
    if metal_requirements := plan.get("refined_metal_requirements"):
        shutil.copy2(
            metal_requirements["path"],
            inputs / "configuration_file/refined_metal_inputs.yaml",
        )
    software = output / "software"
    (software / "dev").mkdir(parents=True)
    for name in SCRIPTS:
        shutil.copy2(ROOT / "dev" / name, software / "dev" / name)
    shutil.copytree(
        premise_root / "premise",
        software / "premise",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    if (
        premise_commit
        != subprocess.check_output(
            ["git", "-C", str(premise_root), "rev-parse", "HEAD"], text=True
        ).strip()
    ):
        raise RuntimeError("Premise checkout changed while freezing; use a fresh batch")
    write_json(
        inputs / "motor_magnet_reference.json",
        source_reference(plan["project"], plan["source_db"]),
    )
    baseline = inputs / "nox_baseline_2020"
    baseline.mkdir()
    for name, expected in nox_hashes.items():
        shutil.copy2(NOX_BASELINE / name, baseline / name)
        if file_hash(baseline / name) != expected:
            raise ValueError(f"NOx reference changed while freezing inputs: {name}")
    frozen_plan = build_plan(
        parse_args(
            [
                "--datapackage",
                str(inputs / "datapackage.json"),
                "--output-dir",
                str(output),
                *selection,
            ]
        )
    )
    source_hashes = {
        str(path.relative_to(software)): file_hash(path)
        for path in software.rglob("*")
        if path.is_file()
    }
    (output / "packages").mkdir()
    state = {
        "created_at": now(),
        "status": "prepared",
        "plan": frozen_plan,
        "python": sys.executable,
        "premise_commit": premise_commit,
        "premise_source": str(premise_root),
        "nox_reference_sha256": nox_hashes,
        "motor_magnet_reference_sha256": file_hash(
            inputs / "motor_magnet_reference.json"
        ),
        "software_hashes": source_hashes,
        "scenarios": {
            name: {"status": "pending", "attempts": 0} for name in plan["scenarios"]
        },
    }
    write_json(state_path, state)
    return state


def verify_completed(output, state):
    if archive := state.get("plan", {}).get("clic_archive"):
        if file_hash(archive["path"]) != archive["sha256"]:
            raise ValueError("Frozen CLIC archive checksum mismatch")
    if metal_requirements := state.get("plan", {}).get("refined_metal_requirements"):
        if file_hash(metal_requirements["path"]) != metal_requirements["sha256"]:
            raise ValueError("Frozen refined-metal inventory requirements changed")
    for name, expected in state.get("nox_reference_sha256", {}).items():
        if file_hash(output / "inputs/nox_baseline_2020" / name) != expected:
            raise ValueError(f"Frozen NOx reference checksum mismatch: {name}")
    if (
        state.get("motor_magnet_reference_sha256")
        and file_hash(output / "inputs/motor_magnet_reference.json")
        != state["motor_magnet_reference_sha256"]
    ):
        raise ValueError("Motor/magnet source reference changed")
    for scenario, entry in state["scenarios"].items():
        if entry["status"] == "complete":
            path = Path(entry["package"])
            if not path.is_file() or file_hash(path) != entry["package_sha256"]:
                raise ValueError(f"Completed package changed: {scenario}")
    for relative, expected in state["software_hashes"].items():
        if file_hash(output / "software" / relative) != expected:
            raise ValueError(f"Frozen software changed: {relative}")


def reuse_tested(run, plan):
    stem = "remind-SSP2-PkBudg1000-stem-SPS1_bas0"
    build_path = TESTED_RUN / f"{stem}.build.json"
    if not build_path.exists():
        return False
    build = json.loads(build_path.read_text())
    for name, resource in plan["resources"].items():
        if build["resources"][name]["sha256"] != resource["sha256"]:
            return False
    for field in [
        "project",
        "source_db",
        "biosphere_name",
        "model",
        "pathway",
        "years",
        "use_absolute_efficiency",
    ]:
        if build[field] != plan[field]:
            return False
    for name, field in [
        ("create_data_packages.py", "build_script_sha256"),
        ("stem_efficiency.py", "efficiency_adapter_sha256"),
        ("premise_compat.py", "pathways_adapter_sha256"),
        ("stem_heat_pumps.py", "heat_pump_adapter_sha256"),
        ("stem_wood_coproducts.py", "wood_coproduct_adapter_sha256"),
        ("stem_vehicle_energy.py", "vehicle_energy_adapter_sha256"),
        ("stem_electric_boilers.py", "electric_boiler_adapter_sha256"),
        ("stem_stationary_energy.py", "stationary_energy_adapter_sha256"),
    ]:
        if file_hash(run.parents[1] / "software/dev" / name) != build.get(field):
            return False
    package = TESTED_RUN / f"{stem}.zip"
    if file_hash(package) != build["package_sha256"]:
        raise ValueError("Previously tested SPS1 package checksum changed")
    provenance = json.loads((TESTED_RUN / "software_provenance.json").read_text())
    premise_sources = provenance["repositories"]["premise"]["source_sha256"]
    if (
        not {"premise/inventory_imports.py", "premise/new_database.py"}
        <= premise_sources.keys()
    ):
        return False  # Older provenance cannot establish which imports/cache were used.
    for relative, expected in premise_sources.items():
        if file_hash(run.parents[1] / "software" / relative) != expected:
            return False
    for suffix in [
        ".zip",
        ".efficiencies.json",
        ".heat_pumps.json",
        ".wood_coproducts.json",
    ]:
        shutil.copy2(TESTED_RUN / f"{stem}{suffix}", run / f"{stem}{suffix}")
    for name in ["build.log", "unlinked.log"]:
        shutil.copy2(TESTED_RUN / name, run / name)
    shutil.copytree(
        TESTED_RUN / "export/change reports",
        run / "export/change reports",
        dirs_exist_ok=True,
    )
    build.update(
        resources=plan["resources"],
        datapackage=plan["datapackage"],
        output_dir=str(run),
        package=str(run / f"{stem}.zip"),
        reused_from=str(package),
    )
    write_json(run / f"{stem}.build.json", build)
    return True


class InventoryImportFailure(RuntimeError):
    """The worker cache contains inventories with dropped biosphere flows."""


def check_inventory_import(run, cache):
    failures = [
        line
        for line in (run / "build.log").read_text().splitlines()
        if re.search(
            r"Could not find a biosphere flow|Cannot find the biosphere flow", line
        )
    ]
    if failures:
        cache.mkdir(parents=True, exist_ok=True)
        write_json(
            cache / "IMPORT_FAILURES.json", {"scenario": run.name, "messages": failures}
        )
        raise InventoryImportFailure(
            f"Inventory import dropped biosphere flows; worker cache is quarantined: {cache}"
        )


def prune_worker_checkpoints(output, cache):
    """Remove only disposable UUID stores from this batch's finished worker."""
    expected_parent = (output / "worker_caches").resolve()
    if cache.is_symlink() or cache.resolve().parent != expected_parent:
        raise ValueError(f"Refusing cache cleanup outside this batch: {cache}")
    if (cache / "IMPORT_FAILURES.json").exists():
        raise InventoryImportFailure("Refusing to prune a quarantined cache")
    directory = cache / "cached_files"
    if directory.is_symlink():
        raise ValueError(f"Refusing symlinked checkpoint directory: {directory}")
    removed = []
    for checkpoint in directory.glob("*.inventory-store"):
        if not re.fullmatch(r"[0-9a-f]{32}\.inventory-store", checkpoint.name):
            continue
        if checkpoint.is_symlink() or not checkpoint.is_dir():
            raise ValueError(f"Unexpected checkpoint type: {checkpoint}")
        size = sum(p.stat().st_size for p in checkpoint.rglob("*") if p.is_file())
        shutil.rmtree(checkpoint)
        removed.append({"checkpoint": str(checkpoint), "bytes": size})
    return removed


def run_batch(
    output, state, workers, retry_failed, scenarios=None, prune_checkpoints=False
):
    key = resolve_key(None)
    verify_completed(output, state)
    selected = set(state["scenarios"] if scenarios is None else scenarios)
    unknown = selected - state["scenarios"].keys()
    if unknown:
        raise ValueError(f"Unknown scenarios: {sorted(unknown)}")
    failed_caches = list((output / "worker_caches").glob("*/IMPORT_FAILURES.json"))
    if failed_caches:
        raise InventoryImportFailure(
            f"Previously failed imports must be resolved in a fresh batch: {failed_caches}"
        )
    for scenario, entry in state["scenarios"].items():
        if entry.get("child_pid"):
            try:
                os.kill(entry["child_pid"], 0)
            except ProcessLookupError:
                pass
            else:
                raise RuntimeError(
                    f"Previous worker for {scenario} is still running (PID {entry['child_pid']}); refusing a concurrent rebuild"
                )
    lock = threading.RLock()
    pending = queue.Queue()
    for scenario, entry in state["scenarios"].items():
        if (
            scenario in selected
            and entry["status"] != "complete"
            and (entry["status"] != "failed" or retry_failed)
        ):
            pending.put(scenario)
    state.update(
        status="running",
        coordinator_pid=os.getpid(),
        workers=workers,
        prune_checkpoints=prune_checkpoints,
        resumed_at=now(),
    )
    coordinator_hash = file_hash(__file__)
    coordinator = output / "coordinators" / f"{coordinator_hash}.py"
    coordinator.parent.mkdir(exist_ok=True)
    if not coordinator.exists():
        shutil.copy2(__file__, coordinator)
    state.setdefault("coordinator_runs", []).append(
        {
            "started_at": now(),
            "source": str(coordinator),
            "sha256": coordinator_hash,
            "selected_scenarios": sorted(selected),
        }
    )

    def update(scenario=None, **values):
        with lock:
            if scenario:
                state["scenarios"][scenario].update(values)
            else:
                state.update(values)
            counts = {
                label: sum(e["status"] == label for e in state["scenarios"].values())
                for label in [
                    "complete",
                    "failed",
                    "pending",
                    "building",
                    "validating",
                    "coverage",
                    "nox",
                ]
            }
            state["counts"] = counts
            state["updated_at"] = now()
            write_json(output / "progress.json", state)
            rows = [
                f"Batch status: **{state['status']}**. Completed **{counts['complete']}/{len(state['scenarios'])}**; failed **{counts['failed']}**. Updated {state['updated_at']}.\n",
                "All packages use frozen ecoinvent 3.12 / STEM inputs and cover 2020–2050 in five-year steps. Completed ZIPs are in `packages/`.\n",
                "| Scenario | Status | Output or log |",
                "| --- | --- | --- |",
            ]
            for name, entry in state["scenarios"].items():
                path = (
                    entry.get("package")
                    or entry.get("log")
                    or str(output / "scenarios" / name / "build.log")
                )
                rows.append(f"| {name} | {entry['status']} | [Open]({path}) |")
            temporary = output / "STATUS.md.tmp"
            temporary.write_text("\n".join(rows) + "\n")
            temporary.replace(output / "STATUS.md")
            if scenario:
                print(
                    f"{now()} {scenario}: {values.get('status', state['scenarios'][scenario]['status'])}; {counts['complete']}/{len(state['scenarios'])} complete",
                    flush=True,
                )

    update()

    def worker(worker_number):
        environment = os.environ.copy()
        environment.update(
            PREMISE_KEY=key,
            PYTHONPATH=str(output / "software"),
            OMP_NUM_THREADS="1",
            OPENBLAS_NUM_THREADS="1",
            MKL_NUM_THREADS="1",
        )
        if archive := state["plan"].get("clic_archive"):
            environment["SWEET_CLIC_ARCHIVE"] = archive["path"]
        else:
            environment.pop("SWEET_CLIC_ARCHIVE", None)
        while True:
            try:
                scenario = pending.get_nowait()
            except queue.Empty:
                return
            run = output / "scenarios" / scenario
            run.mkdir(parents=True, exist_ok=True)
            cache = output / "worker_caches" / str(worker_number)
            write_json(
                run / "variables.yaml",
                {"USER_DATA_BASE_DIR": str(cache)},
            )
            scripts = output / "software/dev"
            stem = (
                f"{state['plan']['model']}-{state['plan']['pathway']}-stem-{scenario}"
            )
            package = run / f"{stem}.zip"
            started = time.monotonic()
            update(
                scenario,
                status="building",
                worker=worker_number,
                started_at=now(),
                attempts=state["scenarios"][scenario]["attempts"] + 1,
            )

            def execute(script, arguments, log_name):
                with (run / log_name).open("w") as log:
                    child = subprocess.Popen(
                        [
                            sys.executable,
                            "-u",
                            str(scripts / script),
                            *map(str, arguments),
                        ],
                        cwd=run,
                        env=environment,
                        stdout=log,
                        stderr=subprocess.STDOUT,
                    )
                    update(scenario, child_pid=child.pid, log=str(run / log_name))
                    code = child.wait()
                if script == "create_data_packages.py":
                    check_inventory_import(run, cache)
                if code:
                    raise RuntimeError(f"{script} exited {code}; see {run / log_name}")

            try:
                reused = scenario == "SPS1_bas0" and reuse_tested(run, state["plan"])
                if not reused:
                    execute(
                        "create_data_packages.py",
                        [
                            "--datapackage",
                            output / "inputs/datapackage.json",
                            "--output-dir",
                            run,
                            "--scenarios",
                            scenario,
                        ],
                        "build.log",
                    )
                check_inventory_import(run, cache)
                update(scenario, status="validating", reused_tested_package=reused)
                execute("validate_stem_build.py", [package], "validation.log")
                execute(
                    "audit_motor_magnet_package.py",
                    [
                        package,
                        "--reference",
                        output / "inputs/motor_magnet_reference.json",
                    ],
                    "motor_magnet_validation.log",
                )
                execute(
                    "audit_vehicle_energy_package.py",
                    [package],
                    "vehicle_validation.log",
                )
                execute(
                    "audit_electric_boiler_package.py",
                    [
                        package,
                        "--scenario-data",
                        state["plan"]["resources"]["scenario_data"]["path"],
                    ],
                    "electric_boiler_validation.log",
                )
                execute(
                    "audit_aggregate_electric_package.py",
                    [
                        package,
                        "--workbook",
                        state["plan"]["resources"]["inventories"]["path"],
                    ],
                    "aggregate_electric_validation.log",
                )
                execute(
                    "validate_wood_coproducts.py",
                    [package],
                    "wood_coproduct_validation.log",
                )
                execute(
                    "audit_stationary_energy_package.py",
                    [
                        package,
                        "--workbook",
                        state["plan"]["resources"]["inventories"]["path"],
                    ],
                    "stationary_routing_validation.log",
                )
                update(scenario, status="coverage")
                execute("validate_package_coverage.py", [package], "coverage.log")
                config = state["plan"]["resources"]["config"]["path"]
                scenario_data = state["plan"]["resources"]["scenario_data"]["path"]
                electricity_checks = package.with_suffix(".electricity_checks.csv")
                execute(
                    "audit_stem_electricity.py",
                    [
                        package,
                        "--config",
                        config,
                        "--scenario-data",
                        scenario_data,
                        "--output",
                        electricity_checks,
                    ],
                    "electricity_validation.log",
                )
                energy_ratios = package.with_suffix(".energy_ratios.csv")
                execute(
                    "audit_stem_energy_ratios.py",
                    [
                        package,
                        "--config",
                        config,
                        "--scenario-data",
                        scenario_data,
                        "--fuel-specifications",
                        output / "software/premise/iam_variables_mapping/fuels.yaml",
                        "--output",
                        energy_ratios,
                    ],
                    "energy_ratio_validation.log",
                )
                chp_ratios = package.with_suffix(".chp_ratios.csv")
                execute(
                    "audit_stem_chp_package.py",
                    [
                        package,
                        "--config",
                        config,
                        "--scenario-data",
                        scenario_data,
                        "--fuel-specifications",
                        output / "software/premise/iam_variables_mapping/fuels.yaml",
                        "--output",
                        chp_ratios,
                    ],
                    "chp_ratio_validation.log",
                )
                update(scenario, status="nox")
                matrix_dir = (
                    TESTED_RUN / "pathways_temp" if reused else run / "pathways_temp"
                )
                execute(
                    "audit_gains_car_emissions.py",
                    [
                        output / "inputs/nox_baseline_2020",
                        matrix_dir,
                        "--output",
                        run / "gains_car_audit.json",
                        "--vehicle-workbook",
                        output
                        / "software/premise/data/additional_inventories/lci-pass_cars.xlsx",
                    ],
                    "gains_car_audit.log",
                )
                validation = json.loads(
                    package.with_suffix(".validation.json").read_text()
                )
                destination = output / "packages" / package.name
                temporary = destination.with_suffix(".zip.tmp")
                shutil.copy2(package, temporary)
                temporary.replace(destination)
                for suffix in [
                    ".build.json",
                    ".validation.json",
                    ".coverage.json",
                    ".audit.json",
                    ".efficiencies.json",
                    ".heat_pumps.json",
                    ".heat_pump_validation.json",
                    ".wood_coproducts.json",
                    ".wood_coproduct_validation.json",
                    ".vehicle_energy.json",
                    ".vehicle_checks.csv",
                    ".vehicle_validation.json",
                    ".electric_boilers.json",
                    ".electric_boiler_checks.csv",
                    ".electric_boiler_validation.json",
                    ".aggregate_electric_checks.csv",
                    ".aggregate_electric_validation.json",
                    ".stationary_routing_checks.csv",
                    ".stationary_routing_validation.json",
                    ".motor_magnet_checks.csv",
                    ".motor_magnet_validation.json",
                    ".electricity_checks.csv",
                    ".energy_ratios.csv",
                    ".chp_ratios.csv",
                ]:
                    shutil.copy2(
                        package.with_suffix(suffix), destination.with_suffix(suffix)
                    )
                supplier_audit = package.with_suffix(".supplier_identities.json")
                if supplier_audit.is_file():
                    shutil.copy2(
                        supplier_audit,
                        destination.with_suffix(".supplier_identities.json"),
                    )
                removed = (
                    prune_worker_checkpoints(output, cache) if prune_checkpoints else []
                )
                if removed:
                    write_json(run / "pruned_checkpoints.json", removed)
                update(
                    scenario,
                    status="complete",
                    package=str(destination),
                    package_sha256=file_hash(destination),
                    finished_at=now(),
                    elapsed_seconds=round(time.monotonic() - started, 2),
                    child_pid=None,
                    validation_warnings=validation["findings_by_rule"],
                    missing_efficiency_targets=validation["missing_efficiency_targets"],
                    pruned_checkpoint_bytes=sum(r["bytes"] for r in removed),
                )
            except Exception as error:
                update(
                    scenario,
                    status="failed",
                    error=f"{type(error).__name__}: {error}",
                    child_pid=None,
                    finished_at=now(),
                )
                if isinstance(error, InventoryImportFailure):
                    return  # Further scenarios must not reuse this worker's cache.
            finally:
                pending.task_done()

    with ThreadPoolExecutor(max_workers=workers) as executor:
        list(executor.map(worker, range(workers)))
    complete = all(
        entry["status"] == "complete" for entry in state["scenarios"].values()
    )
    selected_complete = all(
        state["scenarios"][s]["status"] == "complete" for s in selected
    )
    status = (
        "complete" if complete else ("partial" if selected_complete else "incomplete")
    )
    update(status=status, finished_at=now())
    return 0 if selected_complete else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output-dir", type=Path, default=ROOT / "results/data_packages"
    )
    parser.add_argument("--workers", type=int, choices=range(1, 5), default=3)
    parser.add_argument("--prepare-only", action="store_true")
    parser.add_argument(
        "--premise-root",
        type=Path,
        default=PREMISE_ROOT,
        help="Premise checkout to freeze, including vehicle wrappers and metals scope/unit fixes.",
    )
    parser.add_argument("--retry-failed", action="store_true")
    parser.add_argument(
        "--batch-scenarios",
        nargs="+",
        help="Define a complete batch containing only these scenarios (frozen on first run).",
    )
    parser.add_argument(
        "--prune-checkpoints",
        action="store_true",
        help="Remove disposable worker scenario stores only after package validation; retain source caches, matrices and reports.",
    )
    parser.add_argument(
        "--scenarios",
        nargs="+",
        help="Build only these scenarios; a later run can resume the rest.",
    )
    args = parser.parse_args()
    output = args.output_dir.resolve()
    output.mkdir(parents=True, exist_ok=True)
    with (output / ".batch.lock").open("a") as lock_file:
        try:
            fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("This batch already has a running coordinator")
        state = prepare(output, args.batch_scenarios, args.premise_root)
        if args.prepare_only:
            print(f"Prepared {len(state['scenarios'])} scenarios in {output}")
            return 0
        return run_batch(
            output,
            state,
            args.workers,
            args.retry_failed,
            args.scenarios,
            args.prune_checkpoints,
        )


if __name__ == "__main__":
    raise SystemExit(main())
