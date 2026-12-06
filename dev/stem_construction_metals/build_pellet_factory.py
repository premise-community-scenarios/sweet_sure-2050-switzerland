"""Extract the first installation from the lifetime wood pellet factory inventory."""

import csv
import json

import bw2data as bd

from construction_inventory import append_source_ledger, inventory_from_ledger
from map_construction import RUN

DIRECTORY = RUN / "pellet_factory"
HEATING_VALUE_URL = "https://www.holzenergie.ch/_Resources/Persistent/7f69e4cffdfd9615673a2720ef3a422f251e4ccf/322_HeizenMitPellets_D.pdf#page=2"
BUILDINGS_URL = "https://belglas.com/wp-content/uploads/2019/01/07_buildingproducts.pdf#page=592"
FACTORY_SCOPE = (
    "One initial Swiss-reference wood pellet factory. Includes the first machinery and "
    "silo sets and the materials of the drying and pelletizing buildings. Direct "
    "retirement, routine operation and factory land flows are outside this metals inventory."
)

# Ecoinvent report 7, Part XVIII, Fig. 3.2. Over the 50-year hall life
# the 20- and 30-year components are counted as three and two sets.
HALL_FRACTIONS = {
    "aluminium, wrought alloy": 1 / 3,
    "fibre cement corrugated slab": 1 / 3,
    "flat glass, uncoated": 1 / 3,
    "polystyrene foam slab": 1 / 3,
    "stone wool, packed": 1 / 3,
    "sheet rolling, steel": 1 / 2,
    "zinc coating, coils": 1 / 2,
    # 30 kg in the structural steel, 0.2 kg in concrete, and two 1.6 kg roof sheets.
    "reinforcing steel": 31.8 / 33.4,
}

# Report 7, Part XVIII, section 3.2. These multi-storey materials have one
# refurbishment set. Excavation accounts for 5 of the 15 MJ/m³ of diesel.
MULTI_STOREY_FRACTIONS = {
    "cement mortar": 1 / 2,
    "flat glass, coated": 1 / 2,
    "sawnwood, softwood, dried (u=10%), planed": 1 / 2,
    "stone wool, packed": 1 / 2,
    "polyvinyl chloride, emulsion polymerised": 1 / 2,
    "polyvinyl chloride, suspension polymerised": 1 / 2,
    "packaging film, low density polyethylene": 1 / 2,
    "extrusion, plastic film": 1 / 2,
    "diesel, burned in building machine": 1 / 3,
}

COMPONENTS = {
    "building, hall, steel construction": ("Drying hall", "building construction, hall, steel construction", "CH", 1),
    "building, multi-storey": ("Pelletizing building", "building construction, multi-storey", "RER", 1),
    "tower silo, plastic": ("Storage silos", "tower silo production, plastic", "CH", 1 / 2),
}


def main():
    catalogue = json.loads((RUN / "brightway/databases.json").read_text())
    anchor, = [r["database"] for r in catalogue["databases"] if r["scenario"] == "SPS1_bas0" and r["year"] == 2025]
    bd.projects.set_current(catalogue["project"], writable=False)
    factory = bd.get_node(database=anchor, name="wood pellet factory production", location="RER",
                          product="wood pellet factory", unit="unit")
    rows = []
    component_quantities = {}

    def record(stage, exchange, multiplier, decision):
        provider = exchange.input
        label, unit = provider["name"], provider["unit"]
        target = (label, provider["reference product"], provider["location"], unit) if multiplier else ("", "", "", "")
        rows.append((stage, label, exchange["amount"], unit, multiplier or "", *target, decision))

    def expand(stage, activity, quantity):
        production, = activity.production()
        assert production.input.key == activity.key and production["amount"] == 1
        fractions = {"Drying hall": HALL_FRACTIONS, "Pelletizing building": MULTI_STOREY_FRACTIONS}.get(stage, {})
        for exchange in activity.technosphere():
            provider = exchange.input
            product = provider["reference product"]
            if exchange["amount"] < 0:
                record(stage, exchange, None, "Exclude direct disposal at maintenance and retirement.")
            elif product in fractions:
                fraction = fractions[product]
                record(stage, exchange, quantity * fraction,
                       f"Retain the first-installation fraction {fraction:.6g} per ecoinvent report 7, Part XVIII §3.2 and Figs. 3.1–3.2.")
            elif product.startswith(("electricity", "diesel, burned in building machine")):
                record(stage, exchange, None, "Exclude energy bundled across construction, maintenance and demolition.")
            else:
                record(stage, exchange, quantity, "Positive material or installation input from the component inventory.")
        for exchange in activity.biosphere():
            record(stage, exchange, None, "Direct on-site land flows are outside this metals inventory.")

    for exchange in factory.technosphere():
        provider = exchange.input
        product = provider["reference product"]
        if product in COMPONENTS:
            stage, activity_name, location, first_set = COMPONENTS[product]
            supplier = bd.get_node(database=anchor, name=activity_name, product=product,
                                   location=location, unit=provider["unit"])
            quantity = exchange["amount"] * first_set
            record("Factory", exchange, None, f"Expand {quantity:g} {provider['unit']} of the {stage.lower()} through its material recipe.")
            component_quantities[stage] = quantity
            expand(stage, supplier, quantity)
        elif exchange["amount"] < 0:
            record("Factory", exchange, None, "Exclude the direct retirement or recycling exchange.")
        elif product == "reinforcing steel":
            record("Machinery and fixed works", exchange, 1, "Fixed site reinforcement retained once.")
        elif product == "metal working, average for metal product manufacturing":
            # The source formula links this service to cast iron plus reinforcing steel.
            cast_iron, rebar = 573, 9_959
            assert exchange["amount"] == cast_iron + rebar
            fraction = (cast_iron / 2.5 + rebar) / (cast_iron + rebar)
            record("Machinery and fixed works", exchange, fraction,
                   "Apply the first-set fraction to cast-iron working and retain the fixed rebar working.")
        else:
            record("Machinery and fixed works", exchange, 1 / 2.5,
                   "One first set out of the initial machinery and 1.5 replacements over the factory life.")
    for exchange in factory.biosphere():
        record("Factory", exchange, None, "Direct factory land use is outside this metals inventory.")

    # Table 3.1 lists two steel inputs. The current multi-storey recipe retains
    # the reinforcement but omits the other steel input from its positive demands.
    rows.append(("Pelletizing building", "Structural steel in source table", 16.96, "kg/m³",
                 component_quantities["Pelletizing building"], "market for steel, low-alloyed",
                 "steel, low-alloyed", "EUR", "kilogram",
                 "Report 7, Part XVIII, Table 3.1 lists 16.96 kg of steel per m³ in addition to the 7.17 kg of reinforcement. Restore this documented first-build quantity."))

    DIRECTORY.mkdir(parents=True, exist_ok=True)
    ledger_path = DIRECTORY / "source_ledger.tsv"
    with ledger_path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
        writer.writerow(("stage", "label", "amount", "unit", "factor", "supplier", "product", "location",
                         "target_unit", "decision"))
        writer.writerows(rows)

    workbook, ledger, amounts, suppliers = inventory_from_ledger(
        ledger_path, database="stem-pellet-factory", activity="wood pellet factory construction, initial build",
        product="wood pellet factory, initial build", location="CH", code="swiss-wood-pellet-factory-initial-build",
        source="ecoinvent 3.12 cutoff wood pellet factory (RER), with documented initial-build adjustments",
        scope=FACTORY_SCOPE,
    )
    append_source_ledger(workbook, ledger, amounts)
    annual_kg, hours, kwh_per_kg = 50_000_000, 8_000, 4.8
    documentation = {
        "README": (
            ("Scope", FACTORY_SCOPE),
            ("Sources", "Source is a Swiss factory represented by an RER dataset. Use the Swiss construction variants for the hall and silo and the original RER multi-storey building."),
            ("Capacity", "Apply the approved Swiss delivered-pellet heating value to the stated factory mass output. The ecoinvent pellet-production product separately lists 13.38 MJ/kg, a carbon-based estimate. The conversion assumes 8,000 operating hours per year."),
            ("Machinery", "The 50-year factory recipe includes the first machinery set and 1.5 replacements. Top-level glass and insulation are treated as equipment materials because their exact allocation to fixed fabric is unavailable."),
            ("Buildings", "Use the construction shares in report 7, including its multi-storey refurbishment split and 5 MJ/m³ of excavation diesel. Restore the separate structural steel in Table 3.1. Omit bundled building energy where there is no construction-only split."),
            ("Building metals", "The original multi-storey proxy assumes 8.48 kg/m³ each of copper and aluminium. These amounts dominate those material totals and represent generic building assumptions, with no pellet-site measurement."),
            ("Silo", "One replacement is modeled at the factory level. Count half the lifetime storage volume. The silo proxy's positive materials may contain inseparable repair inputs within its own 25-year scope."),
            ("Operation", "No additional electronics or drying equipment are borrowed from the pellet operation inventory because the factory already represents machinery and controls."),
        ),
        "Sources": (
            ("Anchor scenario database", anchor),
            ("Factory record in that database", factory.key[1]),
            ("ecoinvent report 7, Part XVIII, section 3 and figures 3.1–3.2", BUILDINGS_URL),
            ("Holzenergie Schweiz, net calorific value", HEATING_VALUE_URL),
        ),
        "Quantity checks": (
            ("Annual reference pellet output, kg", annual_kg),
            ("Assumed annual operation, h", hours),
            ("Approved pellet energy content, kWh/kg", kwh_per_kg),
            ("Full-load fuel output, MW", annual_kg / hours * kwh_per_kg / 1000),
            ("Drying hall, m²", component_quantities["Drying hall"]),
            ("Pelletizing building, m³", component_quantities["Pelletizing building"]),
            ("First-set silo capacity, m³", component_quantities["Storage silos"]),
            ("Distinct scenario suppliers", suppliers),
        ),
        "Licence": (("Use", "Internal analysis. Uses licensed ecoinvent 3.12 cutoff material quantities and requires the matching scenario databases."),),
    }
    for title, data in documentation.items():
        sheet = workbook.create_sheet(title)
        sheet.append(("skip",))
        for row in data:
            sheet.append(row)
        sheet.column_dimensions["A"].width = 55
        sheet.column_dimensions["B"].width = 107
    path = DIRECTORY / "wood_pellet_factory_30_mw.xlsx"
    workbook.save(path)
    print(path)


if __name__ == "__main__":
    main()
