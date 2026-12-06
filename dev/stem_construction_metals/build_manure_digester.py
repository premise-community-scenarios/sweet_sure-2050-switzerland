"""Extract the initial construction materials of the covered Swiss manure digester."""

import csv
import json

import bw2data as bd

from construction_inventory import append_source_ledger, inventory_from_ledger
from map_construction import RUN

DIRECTORY = RUN / "manure_digester"
SOURCE_ACTIVITY = "anaerobic digestion plant construction, agriculture, with methane recovery"
SOURCE_PRODUCT = "anaerobic digestion plant, agriculture, with methane recovery"
SCOPE = (
    "Initial materials of the Swiss 500 m³ covered agricultural digester, "
    "including the 90 m³ receiving pit. The source reports additional digester "
    "materials and uses the existing manure store as the baseline. Upgrading, "
    "operation, disposal and direct land flows are outside this metals inventory."
)


def main():
    catalogue = json.loads((RUN / "brightway/databases.json").read_text())
    anchor, = [row["database"] for row in catalogue["databases"] if row["scenario"] == "SPS1_bas0" and row["year"] == 2025]
    bd.projects.set_current(catalogue["project"], writable=False)
    digester = bd.get_node(database=anchor, name=SOURCE_ACTIVITY, product=SOURCE_PRODUCT, location="CH", unit="unit")
    reference, = digester.production()
    if reference.input.key != digester.key or reference["amount"] != 1:
        raise ValueError("Expected one unit of Swiss covered digester construction")

    DIRECTORY.mkdir(parents=True, exist_ok=True)
    ledger_path = DIRECTORY / "source_ledger.tsv"
    with ledger_path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
        writer.writerow(("stage", "label", "amount", "unit", "factor", "supplier", "product", "location",
                         "target_unit", "decision"))
        for exchange in digester.technosphere():
            provider, amount = exchange.input, exchange["amount"]
            unit = provider["unit"]
            if amount > 0:
                writer.writerow(("Construction material", provider["name"], amount, unit, 1, provider["name"],
                                 provider["reference product"], provider["location"], unit,
                                 "Retain the original installed material quantity."))
            else:
                writer.writerow(("Retirement", provider["name"], amount, unit, "", "", "", "", "",
                                 "Exclude direct end-of-life treatment."))
        for exchange in digester.biosphere():
            flow = exchange.input
            writer.writerow(("Land use", flow["name"], exchange["amount"], flow["unit"], "", "", "", "", "",
                             "Exclude the direct land flow from this construction metals inventory."))

    workbook, ledger, amounts, suppliers = inventory_from_ledger(
        ledger_path, database="stem-manure-digester", activity="agricultural anaerobic digester construction, initial build",
        product="covered agricultural anaerobic digester, initial build", location="CH", code="swiss-covered-manure-digester-500-m3",
        source="ecoinvent 3.12 cutoff covered Swiss agricultural digestion infrastructure", scope=SCOPE,
    )
    append_source_ledger(workbook, ledger, amounts)
    annual_biogas_m3, lhv_mj_per_m3, hours_per_year = 350_000, 22.73, 8_000
    documentation = {
        "README": (
            ("Scope", SCOPE),
            ("Reference size", "The Swiss manure-digestion activity's exchange documentation specifies 350,000 m³ of biogas per year for the covered infrastructure reference. Its product properties specify 22.73 MJ/m³ LHV."),
            ("Rated output", "Divide the annual fuel energy by 8,000 operating hours. The result is the raw biogas output rating used with STEM fuel capacity additions."),
            ("Boundary", "The source material inventory covers the digester and reception works. It has no separately reported replacement quantities, CHP unit or dedicated equipment inventories for additional pumps and controls."),
            ("Source variation", "Stucki et al. Table 3.7 uses 300,000 m³/year for a similarly sized covered plant. The rating here follows the current ecoinvent production exchange."),
        ),
        "Sources": (
            ("Anchor scenario database", anchor),
            ("Source construction activity code", digester.key[1]),
            ("Reproduced construction material schedule, Table G.24",
             "https://www2.mst.dk/udgiv/publications/2010/978-87-92668-03-5/html/kap26_eng.htm"),
            ("Stucki et al. (2011), Table 3.7",
             "https://esu-services.ch/fileadmin/download/stucki-2011-LCA_Biogas_v1.0.pdf#page=20"),
        ),
        "Quantity checks": (
            ("Reference digester volume, m³", 500),
            ("Raw biogas output, m³/year", annual_biogas_m3),
            ("Biogas lower heating value, MJ/m³", lhv_mj_per_m3),
            ("Assumed operating hours per year", hours_per_year),
            ("Biogas output rating, MW LHV", annual_biogas_m3 * lhv_mj_per_m3 / (hours_per_year * 3600)),
            ("Distinct scenario suppliers", suppliers),
        ),
        "Licence": (("Use", "Internal analysis. Uses licensed ecoinvent 3.12 cutoff material quantities and requires the matching scenario databases."),),
    }
    for title, data in documentation.items():
        sheet = workbook.create_sheet(title)
        sheet.append(("skip",))
        for row in data:
            sheet.append(row)
        sheet.column_dimensions["A"].width = 51
        sheet.column_dimensions["B"].width = 109
    path = DIRECTORY / "covered_manure_digester_500_m3.xlsx"
    workbook.save(path)
    print(path)


if __name__ == "__main__":
    main()
