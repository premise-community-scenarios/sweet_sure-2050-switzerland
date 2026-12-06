"""Apply the Citroën C3 e-HDi 70 system to CLIC's Mini diesel vehicle."""

import json

import bw2data as bd

from build_conventional_hybrid import archive_sources, engine_purchase_limits, first_build_rows
from construction_inventory import scenario_inventory
from map_construction import RUN, WINDOW
from mild_hybrid_inventory import (
    ALTERNATOR_DEDUCTIONS_PER_KG, NOTTER, cable_masses, claw_pole_rows, equipment_rows,
)

OUTPUT = RUN / "diesel_mild_hybrid_mini"
CITROEN = "https://www.media.stellantis.com/de-de/citroen/press/citroen-forciert-co2-reduzierung"
PSA = "https://www.stellantis.com/content/dam/stellantis-corporate/archives/psa/financial-documents/2011/2011-document_reference_en.pdf#page=135"
C3_RESCUE_SHEET = "https://public.servicebox-parts.com/secours/AC/documents/PDF_FAD/FAD_C3_1CA3_fr_FR.pdf#page=2"
FEV = "https://theicct.org/sites/default/files/FEV_LDV%20EU%20Technology%20Cost%20Analysis_StartStop%20Overview.pdf#page=17"
VALEO = "https://valeoservice.cld.bz/VS-Electrical-Systems-From-Stop-Start-to-Hybridization/37/"
MAXWELL_LAYOUT = "https://shop.richardsonrfpd.com/docs/rfpd/Maxwell_Supercap_Tech_Day-january-2023.pdf#page=22"
MAXWELL_MASS = "https://maxwell.com/wp-content/uploads/2021/08/ProductMatrix.pdf#page=1"
CAPACITOR_INVENTORY = "https://doi.org/10.3389/fenrg.2023.1266670"
STARTER_GENERATOR_KG = 9.0
ELECTRONICS_KG = 1.0
CELLS_KG = 2 * 0.26
BOOSTER_ELECTRONICS_KG = 0.5
FULL_HYBRID_PURCHASES = {
    "traction powertrain production, permanent magnet motor",
    "market for inverter, for electric passenger car",
    "market for power distribution unit, for electric passenger car",
    "market for battery, Li-ion, NMC622, rechargeable",
    "polyethylene production, high density, granulate",
}
SCOPE = (
    "One initial vehicle build using the CLIC 56.6 kW Mini diesel body and engine and the 50 kW "
    "Citroën C3 e-HDi 70 as the electrical reference. Remove the archived full-hybrid hardware and "
    "deduct the conventional alternator. Keep the 12 V lead-acid battery and conventional starter. "
    "Add a reversible starter-alternator with electronics and a separate e-Booster supercapacitor "
    "with power electronics and wiring. Estimate the machine and cell masses using comparable "
    "components. Cell materials follow a published activated-carbon supercapacitor inventory "
    "without separate cell assembly energy, electrolyte salt or transport. The extra belt and "
    "tensioner parts and separate diesel aftertreatment are unquantified. Retirement and direct "
    "glider factory emissions are outside the refined-metal recipe."
)


def electrical_equipment(database, rows):
    yield from claw_pole_rows(
        rows, STARTER_GENERATOR_KG - ELECTRONICS_KG,
        "Apply the Notter alternator material split to the 8 kg Valeo-family machine. "
        "The exact machine materials and flux-assist magnet mass remain unverified.",
    )
    # Table 3 of Melzack et al. gives the bill of materials per kg of cells.
    # Combine aluminium foil, collectors, casing and lid into one purchase.
    aluminium_kg = CELLS_KG * (0.134 + 0.046 + 0.225 + 0.043)
    carbon_kg = CELLS_KG * 0.169
    electrolyte_kg = CELLS_KG * 0.252
    paper_kg = CELLS_KG * 0.043
    rubber_kg = CELLS_KG * 0.088
    copper_kg, jacket_kg = cable_masses(1.5, 35, 1.1)
    yield from equipment_rows(database, (
        ("Starter-alternator electronics", "market for inverter, for electric passenger car",
         "inverter, for electric passenger car", "GLO", ELECTRONICS_KG,
         "Reserve 1 kg of the 9 kg Valeo-family assembly for the integrated rectifier and electronics."),
        ("e-Booster aluminium", "market for aluminium, wrought alloy",
         "aluminium, wrought alloy", "GLO", aluminium_kg, "Use the published cell foil, case, collectors and lids."),
        ("e-Booster aluminium fabrication", "metal working, average for aluminium product manufacturing",
         "metal working, average for aluminium product manufacturing", "RER", aluminium_kg,
         "Generic forming and fabrication service for the aluminium cell parts."),
        ("e-Booster activated carbon", "market for activated carbon, granular",
         "activated carbon, granular", "GLO", carbon_kg, "Use the published activated-carbon electrode mass."),
        ("e-Booster electrolyte", "market for acetonitrile",
         "acetonitrile", "GLO", electrolyte_kg, "Represent the published electrolyte mass by its solvent."),
        ("e-Booster separator", "market for kraft paper",
         "kraft paper", "RER", paper_kg, "Use kraft paper as the published paper separator proxy."),
        ("e-Booster seals", "market for synthetic rubber",
         "synthetic rubber", "GLO", rubber_kg, "Use synthetic rubber for the published rubber mass."),
        ("e-Booster separate power electronics", "converter production, road vehicle, auxiliary dc",
         "converter, road vehicle, auxiliary DC", "GLO", BOOSTER_ELECTRONICS_KG,
         "Use a 0.5 kg screened electronics and housing estimate for the separate booster module."),
        ("Incremental 12 V cable conductor", "market for copper, cathode",
         "copper, cathode", "GLO", copper_kg, "Estimate 1.5 m total of 35 mm² copper for the engine-bay equipment."),
        ("Incremental 12 V cable fabrication", "metal working, average for copper product manufacturing",
         "metal working, average for copper product manufacturing", "RER", copper_kg,
         "Generic fabrication service for the estimated copper conductor."),
        ("Incremental 12 V cable insulation", "market for polyvinyl chloride, suspension polymerised",
         "polyvinyl chloride, suspension polymerised", "RER", jacket_kg,
         "Estimate a 1.1 mm round polymer jacket at 1,400 kg/m³."),
    ))


def main():
    receipt, vehicle, engine = archive_sources("diesel", "mini")
    inventory = vehicle["inventory_snapshot"]
    purchases = {ex["name"] for ex in inventory["exchanges"] if ex["type"] == "technosphere" and ex["amount"] > 0}
    if not FULL_HYBRID_PURCHASES <= purchases:
        raise ValueError("Missing full-hybrid purchases in the Mini diesel reference")
    exclusions = dict.fromkeys(FULL_HYBRID_PURCHASES, "Remove the archived full-hybrid equipment purchase.")
    engine_limits = engine_purchase_limits(engine)
    catalogue = json.loads((RUN / "brightway/databases.json").read_text())
    bd.projects.set_current(catalogue["project"], writable=False)
    scenario_rows = {}
    for record in catalogue["databases"]:
        if WINDOW[0] <= record["year"] <= WINDOW[1]:
            database = record["database"]
            rows = first_build_rows(
                database, inventory, engine_limits, engine_deductions=ALTERNATOR_DEDUCTIONS_PER_KG,
                excluded_purchases=exclusions,
            )
            scenario_rows[database] = rows + list(electrical_equipment(database, rows))
    anchor, = [r["database"] for r in catalogue["databases"] if r["scenario"] == "SPS1_bas0" and r["year"] == WINDOW[0]]
    workbook = scenario_inventory(
        OUTPUT, scenario_rows, anchor, database="stem-diesel-mild-hybrid-mini",
        activity="passenger car, diesel mild hybrid, mini, euro-6d, initial build",
        product="mini diesel mild hybrid car, initial build", location="RER",
        code="citroen-c3-ehdi-70-diesel-mild-hybrid-first-build", source=CITROEN, scope=SCOPE,
    )
    docs = workbook.create_sheet("Reference")
    docs.append(("skip",))
    for row in (
        ("Scope", SCOPE),
        ("50 kW e-HDi 70 vehicle specification", CITROEN),
        ("PSA reversible starter-alternator and e-Booster description", PSA),
        ("C3 e-Booster location and electrolyte confirmation", C3_RESCUE_SHEET),
        ("Related C3 e-HDi 90 electrical architecture", FEV),
        ("Valeo family starter-alternator mass", VALEO),
        ("e-Booster 5 V supercapacitors and separate electronics", MAXWELL_LAYOUT),
        ("Two 0.26 kg, 2.7 V Maxwell cells used as a module proxy", MAXWELL_MASS),
        ("Published Maxwell-type cell materials per kg, Table 3", CAPACITOR_INVENTORY),
        ("Conventional alternator materials and fabrication, Notter Table S2", NOTTER),
        ("CLIC Mini diesel body and engine source record", vehicle["id"]),
        ("CLIC archive SHA-256", receipt["sha256"]),
        ("Anchor scenario database", anchor),
    ):
        docs.append(row)
    docs.column_dimensions["A"].width = 69
    docs.column_dimensions["B"].width = 115
    path = OUTPUT / "diesel_mild_hybrid_mini.xlsx"
    workbook.save(path)
    print(path)


if __name__ == "__main__":
    main()
