"""Join the source task review to the implemented cohort schedule and mark residual gaps."""

from collections import Counter, defaultdict
from csv import DictReader
import gzip
import json

import yaml

from schedule_lifecycle import HERE, MAINTENANCE, OUTPUT, RETIREMENT, key, read, write_csv


def scheduled_cases():
    cases = defaultdict(lambda: defaultdict(set))
    with gzip.open(OUTPUT / "lifecycle_demands.csv.gz", "rt", encoding="utf-8", newline="") as stream:
        for row in DictReader(stream):
            if row["phase"] == "maintenance":
                cases[row["equipment"]][row["case_id"]].add(row["status"])
    return cases


def main():
    review = yaml.safe_load((HERE / "maintenance_closure.yaml").read_text())
    cases = scheduled_cases()
    assets = {row["equipment"]: row for row in read(MAINTENANCE / "asset_review.csv")}
    cohorts = Counter(row["equipment"] for row in read(RETIREMENT / "retirement_cohorts.csv"))
    source_tasks = read(MAINTENANCE / "cases.csv")
    existing_keys = {(row["equipment"], row["case_id"]) for row in source_tasks}
    retained = defaultdict(set)
    for row in read(MAINTENANCE / "gap_research/retained_operation_maintenance.csv"):
        retained[row["equipment"]].add(row["name"])
    tasks = []
    for row in source_tasks:
        asset, case = key(row, ("equipment", "case_id"))
        events = {identifier: cases[asset][identifier] for identifier in [case, *review["related_cases"].get(case, [])]
                  if identifier in cases[asset]}
        direct = cases[asset].get(case, set())
        statuses = set().union(*events.values())
        if "modeled" in direct:
            result = "scheduled_with_lci"
        elif "modeled" in statuses:
            result = "scheduled_related_scope"
        elif "sensitivity" in statuses:
            result = "sensitivity"
        elif "undated" in statuses:
            result = "lifetime_lci_timing_open"
        elif "planned_only" in statuses:
            result = "condition_or_timing_known_inventory_open"
        else:
            result = "open"
        tasks.append({**row, "closure_status": result,
                      "linked_schedule_cases": "; ".join(sorted(events)),
                      "latest_evidence_and_residual": review["findings"].get(case, row["boundary_or_gap"])})
    for asset in sorted(cases):
        for case, statuses in sorted(cases[asset].items()):
            if (asset, case) in existing_keys:
                continue
            result = "; ".join(sorted(statuses))
            tasks.append({"equipment": asset, "case_id": case, "task": case.replace("_", " "),
                          "frequency": "See the cohort event years", "frequency_basis": "Signed lifecycle schedule and event basis",
                          "status": result, "boundary_or_gap": "See the event evidence and linked source tasks.", "source_ledger": "",
                          "closure_status": result, "linked_schedule_cases": case, "latest_evidence_and_residual": ""})
    write_csv(OUTPUT / "maintenance_task_coverage.csv", sorted(tasks, key=lambda row: (row["equipment"], row["case_id"])))
    designs, by_outcome = [], Counter()
    for asset, source in sorted(assets.items()):
        progress = cases[asset]
        statuses = set().union(*progress.values())
        if "modeled" in statuses:
            outcome = "dated_base_case_lci"
        elif "sensitivity" in statuses:
            outcome = "sensitivity_with_lci"
        elif "undated" in statuses:
            outcome = "lifetime_lci_timing_open"
        elif "planned_only" in statuses:
            outcome = "service_plan_or_condition_only"
        else:
            outcome = "no_defensible_cohort_event"
        if asset == "electric_water" and progress.get("hoiax_normal") == {"planned_only"}:
            outcome = "documented_zero_routine_replacement"
        if asset in retained and outcome == "no_defensible_cohort_event":
            outcome = "identified_service_flows_in_operation"
        if outcome == "no_defensible_cohort_event" and asset not in review["design_findings"]:
            raise ValueError(f"Document the design-specific remaining evidence for {asset}")
        by_outcome[outcome] += 1
        designs.append({"equipment": asset, "groups": source["groups"], "installation_cohorts": cohorts[asset],
                        "detailed_stem_variables": source["stem_variables"], "coverage": outcome,
                        **{f"{level}_cases": "; ".join(sorted(case for case, s in progress.items() if level in s))
                           for level in ("modeled", "sensitivity", "undated", "planned_only")},
                        "original_tasks": source["case_ids"],
                        "existing_operating_inventory": "; ".join(sorted(retained[asset])),
                        "remaining_design_review": review["design_findings"].get(asset, source["remaining_service_review"])})
    if set(assets) != set(cohorts) or not set(cases) <= set(assets) or int(sum(cohorts.values())) != 14007:
        raise ValueError("Schedule and coverage report disagree on the approved cohort scope")
    write_csv(OUTPUT / "maintenance_design_coverage.csv", designs)
    summary = {"technology_designs": len(designs), "per_design_outcomes": dict(by_outcome),
               "source_and_scheduled_task_records": len(tasks), "cohorts": sum(cohorts.values())}
    (OUTPUT / "maintenance_coverage_summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
