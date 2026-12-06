"""Check for avoided-product credits in the selected end-of-life routes."""

import json
import re
from collections import Counter, defaultdict
from csv import DictReader
from math import isfinite

import bw2data as bd
from bw2data.backends import ActivityDataset, ExchangeDataset

from audit_end_of_life import activity_fields, read_csv
from map_construction import RUN, WINDOW


ROUTE = re.compile(
    r"\b(?:scrap|waste|used |recycl\w*|dismantl\w*|sort\w*|landfill\w*|treatment|"
    r"decommission\w*|recover\w*|incinerat\w*|remelt\w*|shred\w*|disposal|collection|co-process\w*)\b",
    re.I,
)
CUTOFF = "Recycled Content cut-off"


def exchanges(database, codes, types=None):
    codes = sorted(codes)
    for start in range(0, len(codes), 500):
        selection = ExchangeDataset.select(
            ExchangeDataset.output_code, ExchangeDataset.input_database, ExchangeDataset.input_code,
            ExchangeDataset.type, ExchangeDataset.data,
        ).where(ExchangeDataset.output_database == database, ExchangeDataset.output_code.in_(codes[start:start + 500]))
        if types is not None:
            selection = selection.where(ExchangeDataset.type.in_(types))
        yield from selection.tuples().iterator()


def audit_routes(database, roots):
    names = dict(ActivityDataset.select(ActivityDataset.code, ActivityDataset.name).where(
        ActivityDataset.database == database).tuples().iterator())
    production = defaultdict(lambda: 1)
    checked = set()
    pending = set(roots)
    credits = []
    physical_cutoffs = set()
    while pending:
        rows = list(exchanges(database, pending, ("production", "technosphere", "substitution")))
        checked.update(pending)
        pending = set()
        candidates = {code for _, supplier_db, code, kind, data in rows if supplier_db == database
                      and kind == "technosphere" and data["amount"]}
        for out, supplier_db, code, kind, data in exchanges(database, candidates - production.keys(), ("production",)):
            if supplier_db == database and out == code:
                production[code] = data["amount"]
        for out, supplier_db, code, kind, data in rows:
            amount = data["amount"]
            if not amount:
                continue
            if supplier_db != database:
                raise ValueError(f"External technosphere provider in the end-of-life route {database}/{out}: {supplier_db}/{code}")
            cutoff = names[code].endswith(CUTOFF)
            if cutoff:
                physical_cutoffs.add(code)
            if kind == "substitution" or (kind == "production" and code != out) or (
                kind == "technosphere" and not cutoff and amount * production[code] < 0
            ):
                credits.append({"activity": names[out], "activity_code": out, "exchange_type": kind,
                                "amount": amount, "provider_code": code, "provider": names.get(code, "")})
            if (kind == "technosphere" and not cutoff
                    and (ROUTE.search(names[code]) or production[code] < 0) and code not in checked):
                pending.add(code)
    for out, supplier_db, code, kind, data in exchanges(database, physical_cutoffs):
        if data["amount"] and (kind != "production" or (supplier_db, code) != (database, out)):
            raise ValueError(f"Expected an empty scrap cut-off activity in {database}: {names[out]}")
    return {"treatment_providers": len(roots), "route_activities_checked": len(checked),
            "empty_scrap_cutoffs_checked": len(physical_cutoffs), "credit_candidates": credits}


def inventory_identity(row, database_field):
    return (row[database_field], row["inventory_role"], row["code"], row["name"],
            row["product"], row["location"], row["unit"], row["biosphere_database"],
            row["compartment"])


def audit_recipe_providers(identities, dependencies):
    """Check what every recipe code actually names in its edition."""
    providers_checked = Counter()
    signs = {}
    biosphere_flows = {}
    for database, role, code, name, product, location, unit, biosphere, compartment in sorted(identities):
        if role == "material_handoff":
            if any((code, biosphere, compartment)) or unit != "kilogram":
                raise ValueError(f"Invalid physical handoff in {database}: {name}")
            continue
        if role == "direct_emission":
            if biosphere not in dependencies[database] or product or location:
                raise ValueError(f"Invalid biosphere dependency or metadata in {database}: {biosphere}/{code}")
            key = biosphere, code
            if key not in biosphere_flows:
                flow = bd.get_node(database=biosphere, code=code)
                biosphere_flows[key] = (flow["name"], flow["unit"], " / ".join(flow["categories"]))
            if biosphere_flows[key] != (name, unit, compartment):
                raise ValueError(f"Biosphere flow metadata differs in {database}: {biosphere}/{code}")
        elif role in {"treatment", "scrap_at_cutoff"}:
            node = bd.get_node(database=database, code=code)
            fields = activity_fields(node)
            if any((biosphere, compartment)) or (name, product, location, unit) != (
                fields["name"], fields["product"], fields["location"], fields["unit"]
            ):
                raise ValueError(f"Technosphere provider metadata differs in {database}: {code}")
            production, = node.production()
            amount = production["amount"]
            if production.input.key != node.key or not isfinite(amount) or not amount:
                raise ValueError(f"Invalid reference production in {database}: {code}")
            if role == "treatment":
                signs[database, code] = amount
            else:
                cutoff = node
                if not name.endswith(CUTOFF):
                    supply, = node.technosphere()
                    if supply["amount"] != 1 or any(node.biosphere()):
                        raise ValueError(f"Expected a burden-free scrap market: {node.key}")
                    cutoff = supply.input
                if (cutoff.key[0] != database or not cutoff["name"].endswith(CUTOFF)
                        or any(cutoff.technosphere()) or any(cutoff.biosphere())):
                    raise ValueError(f"Expected an empty scrap cut-off activity for {node.key}")
        else:
            raise ValueError(f"Unexpected recipe role in {database}: {role}")
        providers_checked[role] += 1
    return signs, dict(providers_checked)


def audit_scheduled_demands(path, signs, identities):
    counts = defaultdict(int)
    with path.open(newline="", encoding="utf-8") as stream:
        for row in DictReader(stream):
            role = row["inventory_role"]
            key = row["design_database"], row["code"]
            if inventory_identity(row, "design_database") not in identities:
                raise ValueError(f"Scheduled inventory provider differs from the verified recipe: {key}")
            physical = float(row["physical_quantity"])
            if not isfinite(physical) or physical <= 0:
                raise ValueError(f"Invalid physical quantity on a scheduled inventory line: {key}")
            if role == "treatment":
                demand = float(row["demand"])
                if abs(demand) != physical or not demand * signs.get(key, 0) > 0:
                    raise ValueError(f"Invalid or unaudited treatment demand: {key}")
            elif role not in {"scrap_at_cutoff", "direct_emission", "material_handoff"} or row["demand"]:
                raise ValueError(f"Unexpected scoring demand for {role}: {key}")
            elif role == "material_handoff" and row["code"]:
                raise ValueError(f"Unexpected scoring provider on a physical handoff: {key}")
            counts[role] += 1
    return dict(counts)


def audit_retirement_credits(output):
    catalogue = json.loads((output.parent / "brightway/databases.json").read_text())
    bd.projects.set_current(catalogue["project"], writable=False)
    roots = defaultdict(set)
    scrap_processes = defaultdict(set)
    identities = set()
    for row in read_csv(output / "retirement_recipes.csv"):
        identities.add(inventory_identity(row, "database"))
        if row["inventory_role"] == "treatment":
            roots[row["database"]].add(row["code"])
        if row["source"] == "scrap_processing":
            if not row["source_parent_code"]:
                raise ValueError(f"Missing the scrap process behind a burden in {row['database']}")
            scrap_processes[row["database"]].add(row["source_parent_code"])
    for database, sources in scrap_processes.items():
        if sources & roots[database]:
            raise ValueError(f"Recovered scrap products carry scoring demand in {database}: {sources & roots[database]}")
    editions = [entry for entry in catalogue["databases"] if WINDOW[0] <= entry["year"] <= WINDOW[1]]
    if (not editions or roots.keys() != {entry["database"] for entry in editions}
            or any(entry["system_model"] != "cutoff" or entry["ecoinvent_version"] != "3.12" for entry in editions)):
        raise ValueError("Expected scheduled treatment providers for every ecoinvent 3.12 cut-off design database")
    signs, providers_checked = audit_recipe_providers(
        identities, {entry["database"]: set(entry["dependencies"]) for entry in editions}
    )
    result = {database: audit_routes(database, codes) for database, codes in sorted(roots.items())}
    scheduled = audit_scheduled_demands(output / "scheduled_retirement_demands.csv", signs, identities)
    report = {
        "allocation": "ecoinvent 3.12 cut-off with treatment burdens only",
        "scope": "Scheduled treatment providers and linked treatment, dismantling, recycling and waste routes. Other upstream suppliers retain their ecoinvent cut-off inventories.",
        "databases": result,
        "recipe_provider_links_verified": providers_checked,
        "scrap_process_products_with_zero_scoring_demand": sum(map(len, scrap_processes.values())),
        "scheduled_inventory_lines_checked": scheduled,
        "credit_candidates": sum(len(row["credit_candidates"]) for row in result.values()),
    }
    (output / "recycling_credit_audit.json").write_text(json.dumps(report, indent=2) + "\n")
    if report["credit_candidates"]:
        raise ValueError("Review recycling-credit candidates in recycling_credit_audit.json")
    return report


if __name__ == "__main__":
    result = audit_retirement_credits(RUN / "end_of_life")
    print(f"Screened {len(result['databases'])} databases for recycling credits. Found {result['credit_candidates']} candidates.")
