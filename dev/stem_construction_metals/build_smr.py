"""Compile the NREL steam methane reformer plant material inventory."""

import csv

from construction_inventory import append_source_ledger, inventory_from_ledger
from map_construction import RUN

DIRECTORY = RUN / "smr"
SOURCE = "Spath and Mann (2001), NREL/TP-570-27637"
SOURCE_URL = "https://docs.nlr.gov/docs/fy01osti/27637.pdf"
SOURCE_HASH = "2706d46152c384d5d3de523b833fd66a16028791e0a0b8981b33543c586956d5"
HYDROGEN_NM3_PER_DAY = 1_500_000
HYDROGEN_KG_PER_NM3 = 0.08988
HYDROGEN_LHV_MJ_PER_KG = 120
RATING_MW_H2_LHV = HYDROGEN_NM3_PER_DAY * HYDROGEN_KG_PER_NM3 * HYDROGEN_LHV_MJ_PER_KG / 86_400
SCOPE = (
    "One initial natural gas steam methane reforming plant, using the NREL "
    "Table 2 physical materials. Excludes gas supply pipelines, plant "
    "operation, dismantling, and carbon capture. The plant is a design "
    "estimate and the four reported materials are the full modeled scope."
)


def main():
    DIRECTORY.mkdir(parents=True, exist_ok=True)
    ledger_path = DIRECTORY / "source_ledger.tsv"
    # Table 2 uses Mg (metric tonnes). The concrete market is in cubic metres.
    concrete_density = 2400
    materials = [
        ("Concrete", 10_242, 1000 / concrete_density, "concrete, normal strength", "CH", "cubic meter",
         "Normal-strength concrete at an assumed density of 2,400 kg/m³."),
        ("Steel", 3_272, 1000, "steel, low-alloyed, hot rolled", "GLO", "kilogram",
         "Low-alloy steel proxy for the unspecified steel grade."),
        ("Aluminum", 27, 1000, "aluminium, wrought alloy", "GLO", "kilogram",
         "Wrought alloy proxy for the unspecified aluminium grade."),
        ("Iron", 40, 1000, "cast iron", "GLO", "kilogram",
         "Cast iron proxy for the unspecified iron product."),
    ]
    with ledger_path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
        writer.writerow(("stage", "label", "amount", "unit", "factor", "supplier", "product", "location",
                         "target_unit", "decision"))
        for label, amount, factor, product, location, unit, decision in materials:
            writer.writerow(("Table 2, plant materials", label, amount, "Mg", factor,
                             f"market for {product}", product, location, unit, decision))
        writer.writerow(("Section 4, gas supply pipeline", "Pipeline steel", 12_539, "Mg", "", "", "", "", "",
                         "Excluded. The gas supply network lies outside the reformer site boundary."))

    workbook, ledger, amounts, _ = inventory_from_ledger(
        ledger_path, database="stem-smr-nrel", activity="steam methane reforming plant construction, nrel",
        product="steam methane reforming plant, nrel", location="CH", code="nrel-smr-initial-construction",
        source=f"{SOURCE}, Tables 1–2. {SOURCE_URL}", scope=SCOPE,
    )
    append_source_ledger(workbook, ledger, amounts)
    hydrogen_kg_per_day = HYDROGEN_NM3_PER_DAY * HYDROGEN_KG_PER_NM3
    documentation = {
        "README": (
            ("Scope", SCOPE),
            ("Rated capacity", "Use the full-load design output in Table 1. The study's 90% operating factor is an annual utilization assumption."),
            ("Geography", "NREL's design provides material quantities. Swiss concrete and global metal markets provide the local background links."),
            ("Coverage", "The report does not break out individual vessels, metal grades, construction energy, catalysts, or electrical hardware in the plant bill of materials."),
            ("Score comparison", "The publication reports life-cycle impacts per kg of hydrogen. This workbook represents initial plant materials per installation."),
        ),
        "Sources": ((SOURCE, SOURCE_URL), ("Source PDF SHA-256", SOURCE_HASH)),
        "Licence": (("Use", "Internal SWEET-SURE analysis. The public NREL report is cited. The workbook stores provider identities and requires a licensed ecoinvent 3.12 cutoff background."),),
        "Quantity checks": (
            ("Full-load hydrogen output, Nm³/day", HYDROGEN_NM3_PER_DAY),
            ("Hydrogen density at normal conditions, kg/Nm³", HYDROGEN_KG_PER_NM3),
            ("Full-load hydrogen output, kg/day", hydrogen_kg_per_day),
            ("Hydrogen lower heating value, MJ/kg", HYDROGEN_LHV_MJ_PER_KG),
            ("Rated hydrogen output, MW LHV", RATING_MW_H2_LHV),
            ("Plant equivalents per MW", 1 / RATING_MW_H2_LHV),
            ("Concrete density assumption, kg/m³", concrete_density),
            ("Total Table 2 materials, kg", sum(row[1] for row in materials) * 1000),
        ),
    }
    for title, rows in documentation.items():
        sheet = workbook.create_sheet(title)
        sheet.append(("skip",))
        for row in rows:
            sheet.append(row)
        sheet.column_dimensions["A"].width = 51
        sheet.column_dimensions["B"].width = 107
    path = DIRECTORY / "smr_nrel_187_25_mw_h2.xlsx"
    workbook.save(path)
    print(path)


if __name__ == "__main__":
    main()
