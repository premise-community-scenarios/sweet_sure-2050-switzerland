"""Estimate the installed media of the approved SMR designs for retirement accounting."""

from csv import writer
from math import pi

from build_smr import HYDROGEN_KG_PER_NM3, HYDROGEN_NM3_PER_DAY
from map_construction import RUN


PATENT = "https://patents.google.com/patent/BR102018013483B1/en"
NRC = "https://publications.gc.ca/collections/collection_2022/cnrc-nrc/NR16-399-2022-eng.pdf#page=47"
QUEST = "https://open.alberta.ca/dataset/00bafb16-6e20-407b-9752-77acec295ff7/resource/c9d793d5-2381-4508-be37-6af329828c68/download/quest-2017-annual-summary-report.pdf#page=22"
QUEST_CAPACITY = "https://open.alberta.ca/dataset/113f470b-7230-408b-a4f6-8e1917f4e608/resource/e957e772-4fe2-4504-8fea-439120134427/download/quest-annual-summary-report-alberta-department-of-energy-2021.pdf#page=17"
PSA_BED = "https://patents.google.com/patent/US7404846B2/en"
CARBON_DENSITY = "https://www.mdpi.com/1996-1073/13/3/682#t1-energies-13-00682"
ZEOLITE_DENSITY = "https://www.jalonzeolite.com/wp-content/uploads/2020/05/SP-MS-5A.pdf"


def main():
    patent_scale = HYDROGEN_NM3_PER_DAY / 1_100_000
    nrc_scale = HYDROGEN_NM3_PER_DAY * HYDROGEN_KG_PER_NM3 / 146_780
    case_1a_scale = HYDROGEN_NM3_PER_DAY / 24 / 100_000
    captured_t_per_day = 46.596 * 24 * case_1a_scale
    psa_charge_kg = 111300
    # Convert the pilot's volume split to a dry mass split using packed bulk densities.
    carbon_per_m3 = 0.60 * 440
    zeolite_per_m3 = 0.40 * 680
    psa_carbon_kg = psa_charge_kg * carbon_per_m3 / (carbon_per_m3 + zeolite_per_m3)
    psa_evidence = (f"NRC Table 6-2 gives 111.3 tonnes of installed PSA media. Use Air Products Example 2 "
                    f"as a composition proxy with 60% PCB activated carbon and 40% zeolite by volume. Use bulk "
                    f"densities of 440 kg/m³ for PCB and 680 kg/m³ for commercial 5A beads. "
                    f"{NRC} {PSA_BED} {CARBON_DENSITY} {ZEOLITE_DENSITY}")
    rows = [
        ("Reformer", "Primary reformer nickel catalyst", 20.4 * 950, patent_scale,
         f"Example 5 gives 20.4 m³ at a hydrogen capacity of 1.1 million Nm³/day. Use 950 kg/m³, a commercial loaded density. {PATENT}"),
        ("Reformer", "High-temperature shift catalyst", 28 * 1220, patent_scale,
         f"Example 5 gives 28 m³ for HTS. Use 1220 kg/m³ for commercial iron, chrome and copper catalyst. {PATENT} https://www.osti.gov/etdeweb/servlets/purl/21461973#page=21"),
        ("Reformer", "Low-temperature shift catalyst", 8400, nrc_scale,
         f"NRC Table 6-2 specifies 8.4 tonnes of supported copper and zinc catalyst for a comparable 146.78 t/day H₂ plant. {NRC}"),
        ("Reformer", "Zinc oxide guard", 36000, nrc_scale,
         f"NRC Table 6-2 specifies a 36 tonne zinc oxide guard. Scale by hydrogen capacity as a screening proxy for throughput. Sulfur burden varies with the natural gas feed. {NRC}"),
        ("Reformer", "Hydrogen PSA activated carbon", psa_carbon_kg, nrc_scale, psa_evidence),
        ("Reformer", "Hydrogen PSA zeolite", psa_charge_kg - psa_carbon_kg, nrc_scale, psa_evidence),
        ("Capture", "Final circulating aqueous MDEA solution", 315 * 1045, captured_t_per_day / 3564,
         f"Quest documented 315 m³ circulating solution at a 3564 t/day initial CO₂ design rate. Use 1045 kg/m³ for provisional aqueous-amine density and scale to the mapped CO₂ capture rate. {QUEST} {QUEST_CAPACITY}"),
        ("Capture", "Two CO2 dryer beds", 2 * pi * (1.2 / 2) ** 2 * (5 * 0.75) * 700, case_1a_scale,
         "IEAGHG Case 1A §3.4.3 specifies two beds. Use 1.2 m diameter and 5 m barrel length from the existing vessel sizing proxy, 75% packed length and 700 kg/m³ as a representative 4A zeolite density. https://sorbitech.com/products/molecular-sieve-4a/"),
    ]
    output = RUN / "end_of_life/sources/smr_retirement_media.tsv"
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", encoding="utf-8", newline="") as stream:
        table = writer(stream, delimiter="\t", lineterminator="\n")
        table.writerow(("stage", "label", "amount", "unit", "factor", "target_unit", "evidence"))
        table.writerows((stage, label, amount, "kilogram", factor, "kilogram", evidence)
                        for stage, label, amount, factor, evidence in rows)
    print(f"Wrote {len(rows)} installed media estimates to {output}")


if __name__ == "__main__":
    main()
