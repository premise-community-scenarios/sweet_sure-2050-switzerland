"""Build the Staffell et al. 1 kWe SOFC construction inventory."""

import csv
import hashlib
from math import fsum

from construction_inventory import append_source_ledger, inventory_from_ledger
from map_construction import RUN

DIRECTORY = RUN / "services_sofc"
SOURCE = "Staffell, Ingram and Kendall (2012), DOI 10.1016/j.ijhydene.2011.10.060"
SUPPLEMENT = (
    "https://www.researchgate.net/publication/251580594_"
    "Energy_and_carbon_payback_times_for_solid_oxide_fuel_cell_based_domestic_CHP"
)
SCOPE = (
    "First manufacture of one 1 kWe natural-gas SOFC micro-CHP with one stack, "
    "desulphuriser, steam reformer and balance of plant. The domestic design is "
    "a services-sector proxy. Auxiliary boiler, water tank, fuel use, spare "
    "stacks, outbound freight and retirement are outside the scope."
)
COMPONENT_STAGES = ("Stack, Table 14", "Fuel processor, Table 5", "Balance of plant, Table 5")


def write_retirement_materials(ledger):
    """Keep the finished component masses before construction precursor conversions."""
    with (DIRECTORY / "retirement_materials.tsv").open("w", newline="", encoding="utf-8") as stream:
        table = csv.writer(stream, delimiter="\t", lineterminator="\n")
        table.writerow(("stage", "label", "amount", "factor", "target_unit"))
        for row in ledger:
            if row["stage"] in COMPONENT_STAGES and row["unit"] == "kg" and row["label"] not in {"Binders", "Ethanol"}:
                table.writerow((row["stage"], row["label"], row["amount"], 1, "kilogram"))


def build_workbook():
    ledger_path = DIRECTORY / "source_ledger.tsv"
    workbook, ledger, amounts, exchange_count = inventory_from_ledger(
        ledger_path, database="stem-staffell-sofc", activity="sofc micro-chp production, 1 kwe",
        product="sofc micro-chp, 1 kwe", location="GB", code="staffell-2012-sofc-1-kwe",
        source=SOURCE, scope=SCOPE,
    )
    append_source_ledger(workbook, ledger, amounts)
    documentation = {
        "README": (
            ("Source", SOURCE),
            ("Paper and appended supplement", SUPPLEMENT),
            ("Source coverage", "Section 4.4, Tables 5 and 14–19. Use the merged stack column of Table 14."),
            ("Scope", SCOPE),
            ("Supplier background", "Four SPS baselines, five projection years, ecoinvent 3.12 cutoff"),
            ("Chromium alloy", "Use 95% Cr, 4% Fe and 1% YSZ as specified for the stack in Table 14. Apply the same grade to the auxiliary alloys as a proxy. Separate alloy processing is unquantified."),
            ("Ceramics", "Use Table 18 quantities on a mass basis. For LSM, the inferred nitrate correction is documented on Quantity checks. Proxy inputs preserve the implied element masses."),
            ("Units", "Source ledger amounts are per package. Multiplying each amount by its factor gives the linked supplier amount in its target unit."),
            ("Comparability", "One factory-gate package on a prospective background. The paper's full-system results also count use, replacements and disposal."),
            ("Ledger SHA-256", hashlib.sha256(ledger_path.read_bytes()).hexdigest()),
        ),
        "Licence": (
            ("Publication", "The author-posted manuscript and supplement are publicly readable. No open adaptation or redistribution permission was established."),
            ("Distribution", "For internal SWEET-SURE analysis only."),
            ("Inventory dependencies", "Licensed ecoinvent data are required to resolve the providers."),
        ),
    }
    for title, rows in documentation.items():
        sheet = workbook.create_sheet(title)
        sheet.append(("skip",))
        for row in rows:
            sheet.append(row)

    stage_masses = [
        fsum(float(row["amount"]) for row in ledger if row["stage"] == stage and row["unit"] == "kg")
        for stage in COMPONENT_STAGES
    ]
    manufacturing_electricity = fsum(
        float(row["amount"]) for row in ledger
        if row["stage"] in COMPONENT_STAGES and row["unit"] == "kWh"
    )
    checks = workbook.create_sheet("Quantity checks")
    checks.append(("skip",))
    for row in (
        ("Stack inputs, kg", stage_masses[0]),
        ("Fuel processor inputs, kg", stage_masses[1]),
        ("Balance of plant inputs, kg", stage_masses[2]),
        ("Package inputs at component tier, kg", fsum(stage_masses)),
        ("Published rounded component masses, kg", "17.6 + 16.4 + 46.2"),
        ("Manufacturing electricity, kWh", manufacturing_electricity),
        ("Chromium in interconnect alloy, kg", 9.853 * .95),
        ("Chromium from all high-Cr alloy, kg", (9.853 + 9.20 + 11.21) * .95),
        ("Inferred Table 17 transcription error", "Switch 63.5 g and 178.9 g between manganese nitrate and strontium nitrate."),
        ("Nitrate-batch check", "227.4 g La(NO3)3, 63.5 g Sr(NO3)2 and 178.9 g Mn(NO3)2 give about 0.700 mol La, 0.300 mol Sr and 1.000 mol Mn."),
        ("Ceramic-batch check", "La0.7Sr0.3MnO3 has a molar mass of 226.454 g/mol. This agrees with the reported 226.4 g batch within rounding."),
        ("As-printed nitrate-batch check", "As printed, the same anhydrous basis gives 0.700 mol La, 0.845 mol Sr and 0.355 mol Mn, incompatible with the reported LSM batch."),
        ("MWe per package", 0.001),
        ("Packages per MWe", 1000),
        ("Source ledger rows", len(ledger)),
        ("Aggregated technosphere exchanges", exchange_count),
    ):
        checks.append(row)

    for sheet in workbook:
        sheet.column_dimensions["A"].width = 38
        sheet.column_dimensions["B"].width = 48 if sheet.title in ("Inventory", "Source ledger") else 108
    path = DIRECTORY / "services_sofc_1_kwe.xlsx"
    workbook.save(path)
    write_retirement_materials(ledger)
    print(path)


if __name__ == "__main__":
    build_workbook()
