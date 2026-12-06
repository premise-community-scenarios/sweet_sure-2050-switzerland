"""Verify signed ledger identities and gross treatment routes in Brightway."""

from collections import defaultdict
from csv import DictReader
import gzip
import json

import bw2data as bd
from bw2data.backends import ActivityDataset

from audit_recycling_credits import audit_routes
from schedule_lifecycle import OUTPUT, key
from map_construction import RUN


NEW_WASTE_CASES = {
    "routine_road_service", "stirling_burner", "orc_chp_lubrication", "osby_filter_material_discard",
    "waste_grate_replacement_discard", "road_dry_vessel_final", "road_bus_bev_battery_discard",
}


def verify_nodes(database, nodes):
    model = ActivityDataset
    codes = sorted(nodes)
    checked = set()
    for start in range(0, len(codes), 500):
        where = model.database == database, model.code.in_(codes[start:start + 500])
        for row in model.select(model.code, model.name, model.product, model.location, model.data).where(*where).iterator():
            target = row.name, row.product or "", row.location or "", row.data["unit"]
            if nodes[row.code] != target:
                raise ValueError(f"Unexpected provider metadata for {database}/{row.code}: {nodes[row.code]} / {target}")
            checked.add(row.code)
    if checked != nodes.keys():
        raise ValueError(f"Missing {len(nodes.keys() - checked)} providers in {database}")


def main():
    project = json.loads((RUN / "brightway/databases.json").read_text())["project"]
    bd.projects.set_current(project, writable=False)
    identities, biosphere, waste = defaultdict(dict), {}, defaultdict(set)
    with gzip.open(OUTPUT / "lifecycle_demands.csv.gz", "rt", encoding="utf-8", newline="") as stream:
        for row in DictReader(stream):
            database, code, kind = key(row, ("design_database", "code", "inventory_role"))
            if kind == "direct_emission":
                node = row["biosphere_database"], code
                value = row["name"], row["unit"], row["compartment"].replace(" / ", "::")
                if biosphere.setdefault(node, value) != value:
                    raise ValueError(f"Inconsistent biosphere labels for {node}")
            elif row["demand"]:
                value = key(row, ("name", "product", "location", "unit"))
                if identities[database].setdefault(code, value) != value:
                    raise ValueError(f"Inconsistent labels for {database}/{code}")
                if row["case_id"] in NEW_WASTE_CASES and kind in ("maintenance_purchase", "treatment"):
                    waste[database].add(code)
    for database, nodes in identities.items():
        verify_nodes(database, nodes)
    for (database, code), target in biosphere.items():
        node = bd.get_node(database=database, code=code)
        if (node["name"], node["unit"], "::".join(node["categories"])) != target:
            raise ValueError(f"Unexpected biosphere flow {database}/{code} in the signed ledger: {target}")
    routes = [audit_routes(database, roots) for database, roots in waste.items()]
    if any(report["credit_candidates"] for report in routes):
        raise ValueError("A new maintenance treatment route has credit candidates")
    report = {"brightway_project": project, "technosphere_databases": len(identities),
              "technosphere_identities": sum(map(len, identities.values())), "biosphere_identities": len(biosphere),
              "maintenance_treatment_routes": sum(map(len, waste.values())),
              "maintenance_waste_route_activities_checked": sum(r["route_activities_checked"] for r in routes),
              "credit_candidates": 0}
    (OUTPUT / "inventory_link_checks.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
