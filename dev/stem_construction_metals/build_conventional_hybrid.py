"""Make first-build material recipes from pinned CLIC conventional hybrids."""

import argparse
from collections import defaultdict
import json
from math import fsum, isclose
from zipfile import ZipFile

import bw2data as bd

from construction_inventory import scenario_inventory
from map_construction import RUN, WINDOW

TOOLCHAIN = RUN.parent / "stem_2026_11_24/toolchains"
VEHICLE_VERSIONS = {
    "gasoline": {"mini": 5141, "small": 5166, "medium": 5090, "large": 5015},
    "diesel": {"mini": 5143, "small": 5168, "medium": 5092, "large": 5017},
}
ENGINE_VERSION = 5899
ENGINE = "dry combustion equipment lifecycle, historical Notter engineering reference"
AUXILIARY_BATTERY = "auxiliary battery production and attributed treatment, passenger car, historical burden proxy"
GLIDER = "market for glider, passenger car"
COMPONENT_RETIREMENT = {
    GLIDER: "market for used glider, passenger car",
    AUXILIARY_BATTERY: "market for scrap lead acid battery",
}
SCOPE = (
    "Keep the archived component weights and their linked scenario supplies. Remove vehicle and component "
    "retirement while retaining manufacturing scrap, initial fluids and factory wastewater. "
    "The glider is flattened to technosphere purchases for refined-metal accounting. Direct "
    "glider factory biosphere emissions are recorded in the ledger outside the scored recipe."
)


def archive_records(*version_ids):
    receipt = json.loads((TOOLCHAIN / "clic_archive.json").read_text())
    with ZipFile(TOOLCHAIN / receipt["filename"]) as archive:
        records = {
            row["id"]: row for line in archive.open("versions.jsonl")
            if (row := json.loads(line))["id"] in version_ids
        }
    return receipt, records


def archive_sources(fuel, size):
    vehicle_version = VEHICLE_VERSIONS[fuel][size]
    receipt, records = archive_records(vehicle_version, ENGINE_VERSION)
    vehicle, engine = records[vehicle_version], records[ENGINE_VERSION]
    expected_vehicle = f"passenger car, {fuel} hybrid, {size}, EURO-6d"
    if (vehicle["name"], vehicle["semantic_version"], vehicle["unit"]) != (expected_vehicle, "1.0.1", "unit"):
        raise ValueError("Unexpected archived vehicle reference")
    if (engine["name"], engine["semantic_version"]) != (ENGINE, "1.0.0"):
        raise ValueError("Unexpected archived combustion equipment reference")
    return receipt, vehicle, engine["inventory_snapshot"]["exchanges"]


def engine_purchase_limits(exchanges):
    """Separate the appended retirement block in the archived engine inventory."""
    exchanges = [exc for exc in exchanges if exc["type"] == "technosphere"]
    wastewater, = [i for i, exc in enumerate(exchanges) if exc["name"] == "market for wastewater, average"]
    parts = defaultdict(list)
    for exc in exchanges[:wastewater + 1]:
        parts[exc["name"]].append(exc["amount"])
    retirement = defaultdict(list)
    for exc in exchanges[wastewater + 1:]:
        retirement[exc["name"]].append(exc["amount"])
    return {name: (fsum(parts[name]) + fsum(amounts), fsum(parts[name]))
            for name, amounts in retirement.items()}


def first_build_rows(
    database, vehicle, engine_limits, *, engine_deductions=None, excluded_purchases=None,
    component_retirement=None,
):
    rows = []
    excluded_purchases = excluded_purchases or {}
    retirement_suppliers = {**COMPONENT_RETIREMENT, **(component_retirement or {})}

    def log(stage, label, amount, unit, factor, provider, decision):
        identity = ((provider["name"], provider["reference product"], provider["location"], provider["unit"])
                    if provider is not None else ("", "", "", ""))
        rows.append((stage, label, amount, unit, factor, *identity, decision))

    def add_component(component, share, name):
        production, = component.production()
        if production.input.key != component.key or production["amount"] != 1:
            raise ValueError(f"Expected one reference unit for {component.key}")
        limits = engine_limits if name == ENGINE else {}
        deductions = engine_deductions if name == ENGINE and engine_deductions else {}
        seen = set()
        adjusted = set()
        for exchange in component.technosphere():
            provider = exchange.input
            supplier, amount = provider["name"], exchange["amount"]
            retained = amount
            decision = "Keep the linked factory input or manufacturing waste exchange."
            if supplier in limits:
                total, retained = limits[supplier]
                if supplier in seen or not isclose(amount, total, rel_tol=1e-12):
                    raise ValueError(f"Engine retirement allocation diverged for {provider.key}")
                seen.add(supplier)
                decision = "Keep the manufacturing portion. Deduct the separately archived retirement portion."
            elif supplier == retirement_suppliers.get(name):
                retained = 0
                decision = "Remove the complete component retirement exchange."
            log(name, supplier, amount, provider["unit"], share * retained / amount if retained else "",
                provider if retained else None, decision)
            if supplier in deductions:
                deduction = deductions[supplier]
                if supplier in adjusted or not retained or not 0 < deduction / retained < 1:
                    raise ValueError(f"Unexpected manufacturing deduction for {provider.key}")
                adjusted.add(supplier)
                log("Replaced alternator", supplier, -deduction, provider["unit"], share, provider,
                    "Subtract the documented alternator's materials, fabrication or factory scrap from the engine recipe.")
        if seen != limits.keys():
            raise ValueError(f"Missing retirement suppliers in {component.key}")
        if adjusted != deductions.keys():
            raise ValueError(f"Missing manufacturing deduction suppliers in {component.key}")
        for exc in component.biosphere():
            flow = exc.input
            log(name, flow["name"], exc["amount"], flow["unit"], "", None,
                "Direct factory biosphere flow. Record outside the refined-metal technosphere recipe.")

    for exc in vehicle["exchanges"]:
        name, amount, unit = (exc[k] for k in ("name", "amount", "unit"))
        if exc["type"] == "production":
            continue
        if exc["type"] != "technosphere" or amount == 0:
            raise ValueError(f"Unexpected archived exchange {exc}")
        if amount < 0:
            log("Vehicle", name, amount, unit, "", None, "Remove the archived vehicle retirement exchange.")
            continue
        if name in excluded_purchases:
            log("Vehicle", name, amount, unit, "", None, excluded_purchases[name])
            continue
        provider = bd.get_node(database=database, name=name, product=exc["reference product"],
                               location=exc["location"], unit=unit)
        if name == ENGINE or name in retirement_suppliers:
            component = provider
            if name == GLIDER:
                supply, = provider.technosphere()
                if supply["amount"] != 1 or supply.input["name"] != "glider production, passenger car":
                    raise ValueError(f"Unexpected glider market chain {provider.key}")
                component = supply.input
            log("Vehicle", name, amount, unit, "", None,
                "Replace this mixed lifecycle purchase with the manufacturing exchanges below.")
            add_component(component, amount, name)
        else:
            log("Vehicle", name, amount, unit, 1, provider, "Retain the archived first-fit purchase.")
    return rows


def build(fuel, size):
    receipt, source, engine = archive_sources(fuel, size)
    vehicle = source["inventory_snapshot"]
    production, = [row for row in vehicle["exchanges"] if row["type"] == "production"]
    parameters = json.loads(vehicle["vehicle inventory provenance"])["baseline vehicle parameters"]
    if production["amount"] != 1 or parameters["battery lifetime replacements"] != 0:
        raise ValueError("Expected one vehicle provision and a single lifetime traction pack")
    engine_limits = engine_purchase_limits(engine)
    catalogue = json.loads((RUN / "brightway/databases.json").read_text())
    bd.projects.set_current(catalogue["project"], writable=False)
    databases = [r for r in catalogue["databases"] if WINDOW[0] <= r["year"] <= WINDOW[1]]
    anchor, = [r["database"] for r in databases if r["scenario"] == "SPS1_bas0" and r["year"] == WINDOW[0]]
    scenario_rows = {r["database"]: first_build_rows(r["database"], vehicle, engine_limits) for r in databases}

    output = RUN / f"{fuel}_hybrid_{size}"
    catalogue_url = f"https://clic.psi.ch/datasets/passenger-car-{fuel}-hybrid-{size}-euro-6d/"
    archive_url = f"https://zenodo.org/records/{receipt['record_id']}"
    citation = f"CLIC archive {archive_url}, version record {source['id']} ({source['semantic_version']})."
    design_kw = float(source["design_capacity"])
    scope = f"First vehicle build for the CLIC {design_kw:.3f} kW {size} conventional {fuel} hybrid. {SCOPE}"
    if fuel == "diesel":
        scope += (" The archived combustion equipment uses the same historical materials recipe as "
                  "the gasoline hybrids. It provides no separate diesel aftertreatment inventory.")
    workbook = scenario_inventory(
        output, scenario_rows, anchor,
        database=f"stem-{fuel}-hybrid-{size}", activity=f"{vehicle['name'].lower()}, initial build",
        product=f"{size} conventional {fuel} hybrid car, initial build", location=source["location"],
        code=f"clic-{source['id']}-{size}-hybrid-initial-build", source=citation, scope=scope,
    )
    docs = workbook.create_sheet("Reference")
    docs.append(("skip",))
    pack, = [row for row in vehicle["exchanges"]
             if row["type"] == "technosphere" and row["name"] == "market for battery, Li-ion, NMC622, rechargeable"]
    for row in (
        ("Scope", scope),
        ("CLIC catalogue entry", catalogue_url),
        ("Pinned recipe", citation),
        ("CLIC archive SHA-256", receipt["sha256"]),
        ("CLIC vehicle version record", source["id"]),
        ("Design rating, kW", design_kw),
        ("Vehicle count per addition", 1),
        ("Original nominal pack, kWh", parameters["electric energy stored"]),
        ("Lifetime traction pack replacements", parameters["battery lifetime replacements"]),
        ("Pack proxy", f"Use the archived MIX-derived purchase of {pack['amount']:.3f} kg of NMC622. "
         f"The archived {parameters['energy battery mass']:g} kg model parameter is distinct from the actual supply amount."),
        ("Initial build", "Keep component manufacture and the first installed pack once. The scenario "
         "supplier recipes are traced independently to retain regional supplier changes."),
        ("Anchor scenario database", anchor),
    ):
        docs.append(row)
    docs.column_dimensions["A"].width = 37
    docs.column_dimensions["B"].width = 112
    path = output / f"{fuel}_hybrid_{size}.xlsx"
    workbook.save(path)
    print(path)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fuel", choices=VEHICLE_VERSIONS)
    parser.add_argument("size")
    args = parser.parse_args(argv)
    sizes = VEHICLE_VERSIONS[args.fuel]
    if args.size not in sizes:
        parser.error(f"Available {args.fuel} sizes: {', '.join(sizes)}")
    build(args.fuel, args.size)


if __name__ == "__main__":
    main()
