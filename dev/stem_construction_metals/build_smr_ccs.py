"""Build the NREL reformer with an IEAGHG Case 1A capture and compression add-on."""

import csv
from math import pi

from build_smr import DIRECTORY as REFORMER_DIR, SOURCE_URL as NREL_URL
from build_smr import HYDROGEN_NM3_PER_DAY, RATING_MW_H2_LHV
from construction_inventory import append_source_ledger, inventory_from_ledger
from map_construction import RUN

DIRECTORY = RUN / "smr_ccs"
IEAGHG = "https://ieaghg.org/publications/2017-02%20Techno%20-%20Economic%20Evaluation%20of%20SMR%20Based%20Standalone%20%28Merchant%29%20Hydrogen%20Plant%20with%20CCS.pdf"
QUEST = "https://www.ilsung.com/wp-content/uploads/2015/03/Vessel_20150320.pdf"
DMX = "https://doi.org/10.1016/j.ijggc.2025.104396"
COMPRESSOR = "https://dspace.library.uu.nl/bitstream/handle/1874/32886/NWS-E-2008-71.pdf"
SCOPE = (
    "One initial 187.25 MW LHV natural gas hydrogen plant. Includes the NREL reformer "
    "and the additional on-site MDEA capture, CO₂ drying, compression and associated "
    "materials through the custody transfer point at 11 MPa. The gas supply network, "
    "off-site CO₂ transport and injection assets, operating inputs, replacements and "
    "dismantling are outside the construction scope."
)


def vessel_area(diameter, length):
    """Approximate the surface of a cylinder with two elliptical heads."""
    return pi * diameter * length + 1.38 * pi * diameter**2 / 2


def main():
    DIRECTORY.mkdir(parents=True, exist_ok=True)
    hydrogen_nm3_per_hour = HYDROGEN_NM3_PER_DAY / 24
    case_1a_fraction = hydrogen_nm3_per_hour / 100_000
    case_1a_capture_kg_per_hour = 46_596
    capture_kg_per_hour = case_1a_capture_kg_per_hour * case_1a_fraction
    operating_hours = 8_000
    dmx_fraction = capture_kg_per_hour * operating_hours / 1e9

    rows = []

    def add(stage, label, amount, factor, product, decision, location="GLO", unit="kilogram", raw_unit="kg"):
        rows.append((stage, label, amount, raw_unit, factor, f"market for {product}", product, location, unit, decision))

    carbon = "steel, low-alloyed, hot rolled"
    stainless = "steel, chromium steel 18/8, hot rolled"
    copper = "copper, cathode"
    concrete = "concrete, normal strength"
    carbon_fabrication = "metal working, average for steel product manufacturing"
    stainless_fabrication = "metal working, average for chromium steel product manufacturing"

    def equipment(stage, label, equipment_mass, stainless_share, decision, copper_share=0, aluminium_share=0):
        shares = (
            (carbon, 1 - stainless_share - copper_share - aluminium_share, carbon_fabrication),
            (stainless, stainless_share, stainless_fabrication),
            (copper, copper_share, None),
            ("aluminium, wrought alloy", aluminium_share, None),
        )
        for product, share, fabrication in shares:
            if share:
                factor = share * case_1a_fraction
                add(stage, label, equipment_mass, factor, product, decision)
                if fabrication:
                    add(stage, label + " fabrication", equipment_mass, factor, fabrication, decision)

    # Match the as-built Quest absorber weight to the simplified shell model.
    shell_density, cladding_density, cladding = 7_850, 8_000, 0.003
    quest_pressure_mpa = 36 * 0.0980665
    quest_area = vessel_area(3.35, 23.4)
    quest_shell_mass = quest_area * (0.046 * shell_density + cladding * cladding_density)
    vessel_allowance = 184_850 / quest_shell_mass
    columns = (
        ("Absorber", 3.361, 20, 2.8),
        ("Stripper", 4.893, 20, 0.35),
    )
    for label, diameter, length, pressure in columns:
        shell = max(0.020, 0.046 * (pressure / quest_pressure_mpa) * (diameter / 3.35))
        mass_per_area = shell * shell_density + cladding * cladding_density
        mass = vessel_area(diameter, length) * mass_per_area * vessel_allowance
        equipment("Capture vessels", label, mass, cladding * cladding_density / mass_per_area,
                  f"Case 1A sheet 1 geometry, {diameter} m × {length} m. "
                  f"Screening shell basis {pressure} MPa, {shell * 1000:.1f} mm carbon steel and 3 mm cladding. "
                  "The Quest delivered absorber calibrates the allowance for internals and attachments.")

    equipment("Capture vessels", "Flash drum", 19_230, 0.10,
              "Case 1A sheet 1 identifies the drum. Same-technology Quest amine drain drum weight as a proxy. "
              "Stainless share is an assumption for cladding and internals.")
    equipment("Capture vessels", "Amine solution tank", vessel_area(3, 8) * 0.010 * shell_density * 1.4, 0,
              "Case 1A sheet 1. Estimate a 3 m by 8 m low-pressure carbon steel tank, "
              "with a 10 mm shell and a 40% allowance for fittings and supports.")

    # Case 1A utility balances constrain the exchanger duties without supplier weights.
    steam_mw = 64.4 * 2.1 / 3.6
    cooling_mw = 841 * 11 * 4.18 / 3600
    compression_cooling_mw = 857 * 7 * 4.18 / 3600
    exchangers = (
        ("Stripper reboiler", steam_mw, 14, 0.40, 0),
        ("Lean/rich amine exchanger", 0.8 * steam_mw, 10, 0.40, 0),
        ("Stripper condenser", 0.6 * cooling_mw, 12, 0.40, 0),
        ("Lean amine trim cooler", 0.4 * cooling_mw, 8, 0.40, 0),
        ("Lean amine air cooler", 0.3 * cooling_mw, 4, 0.30, 0.10),
        ("Seven compressor interstage coolers", compression_cooling_mw, 10, 0.40, 0),
    )
    for label, duty_mw, heat_flux, stainless_share, aluminium_share in exchangers:
        mass = duty_mw * 1000 / heat_flux * 24
        equipment("Heat exchange", label, mass, stainless_share,
                  f"Case 1A equipment list and utility balance, {duty_mw:.2f} MW modelled duty. "
                  f"Assume {heat_flux} kW/m² overall heat flux and 24 kg/m² installed equipment mass. "
                  "Heat recovery and air cooler duties and metal splits are screening assumptions.",
                  aluminium_share=aluminium_share)

    for label, power in (("Amine booster, circulation and makeup pumps", 569), ("Dense CO₂ pump", 3_005 - 2_939)):
        equipment("Pumping", label, power * 8, 0.12,
                  "Case 1A power balance used as a sizing proxy, including any minor loads within that duty. "
                  "Assume 8 kg/kW for pumps and motors and 8% copper.", copper_share=0.08)

    # The published compressor quantities scale with shaft power. Site-specific
    # installation energy is outside the scope of the construction material model.
    compressor_kw = 2_939
    compressor_scale = compressor_kw / 40_000
    equipment("Compression", "Centrifugal CO₂ compressor", 65_000 * compressor_scale, 0.05,
              "Koornneef et al. Appendix D. Scale the 40 MW CO₂ compressor steel by shaft power. "
              "Published split is 95% low-alloy and 5% high-alloy steel.")
    add("Compression", "Compressor electrical copper", 7_000, compressor_scale * case_1a_fraction, copper,
        "Koornneef et al. Appendix D. Scale by shaft power.")
    add("Compression", "Compressor polyethylene", 20_000, compressor_scale * case_1a_fraction, "polyethylene, low density, granulate",
        "Koornneef et al. Appendix D. Scale by shaft power.", "RER")
    add("Compression", "Compressor concrete", 65, compressor_scale * case_1a_fraction, concrete,
        "Koornneef et al. Appendix D. Scale the separate compressor foundation by shaft power.", "CH", "cubic meter", "m³")
    equipment("Compression", "Three compressor separators", 3 * vessel_area(1.2, 3) * (0.025 * shell_density + cladding * cladding_density) * 1.4, 0.11,
              "Case 1A sheet 4 lists three separators. Assumed 1.2 m × 3 m, "
              "25 mm shell, 3 mm lining and 40% allowance for fittings. No measured weight.")
    equipment("Drying", "Two molecular-sieve dryer vessels", 2 * vessel_area(1.2, 5) * (0.029 * shell_density + cladding * cladding_density) * 1.4, 0.09,
              "Case 1A §3.4.3 specifies two beds. Screening geometry and 29 mm shell, "
              "3 mm cladding and 40% fittings allowance. Solid adsorbents are operating inputs.")

    shared = "Shu et al. (2025), Table 3 process-unit quantities scaled to equivalent annual CO₂ capture. "
    add("Site works", "Capture unit foundations", 404, dmx_fraction, concrete,
        shared + "Swiss normal-strength concrete.", "CH", "cubic meter", "m³")
    add("Site works", "Process support steel", 150, 1000 * dmx_fraction, "reinforcing steel",
        shared + "Generic steel proxy for support structures.")
    add("Site works", "On-site stainless process piping", 552, 1000 * dmx_fraction, "chromium steel pipe",
        shared + "Includes upstream pipe manufacturing.")
    for product in (carbon, carbon_fabrication):
        add("Site works", "On-site carbon steel process piping", 2_280, 1000 * dmx_fraction, product,
            shared + "Low-alloy steel with generic fabrication.")
    add("Site works", "Bulk electrical cables", 234, 1000 * dmx_fraction, "cable, unspecified",
        shared + "Generic cable for the add-on. Compressor motor copper is separate.")

    ledger_path = DIRECTORY / "source_ledger.tsv"
    with (REFORMER_DIR / "source_ledger.tsv").open(encoding="utf-8", newline="") as base_stream, \
         ledger_path.open("w", encoding="utf-8", newline="") as stream:
        base = csv.reader(base_stream, delimiter="\t")
        writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
        writer.writerows(base)
        writer.writerows(rows)

    workbook, ledger, amounts, suppliers = inventory_from_ledger(
        ledger_path, database="stem-smr-ccs", activity="steam methane reforming plant construction, with carbon capture",
        product="steam methane reforming plant, with carbon capture", location="CH", code="nrel-smr-ieaghg-case-1a",
        source=f"NREL/TP-570-27637 and IEAGHG 2017-02, Case 1A. {IEAGHG}", scope=SCOPE,
    )
    append_source_ledger(workbook, ledger, amounts)
    documentation = {
        "README": (
            ("Scope", SCOPE),
            ("Application", "SMR-based construction proxy for the combined STEM SMR/ATR route with CCS. The add-on scales the Case 1A equipment quantities linearly by hydrogen design throughput."),
            ("Column pressure", "Case 1A sheet 1 prints 28 and 3.5 under MPa. Interpreted as bar for the mass estimate using the heat and material balance, which gives about 2.58 MPa for treated syngas and 0.29 MPa at the stripper outlet."),
            ("Capture equipment", "The equipment list is preliminary. Equipment masses and metallurgy are reconstructed. The absorber, strip column and compressor use reported sizing. Heat exchanger duties and ancillary sizes use proxies."),
            ("Site works", "The DMX steelworks capture design supplies representative piping, cables, support and foundation coefficients. The full DMX equipment, buildings and off-site infrastructure are excluded. Site piping and cable lengths can vary significantly."),
            ("Other exclusions", "The original reformer already represents the hydrogen process plant. Changes to the steam reformer's heat recovery coils, site-specific construction energy, detailed instrumentation and separate utility infrastructure are unquantified."),
            ("Comparability", "The result is a construction material proxy. Published operating or full CCS-chain impacts cover different system boundaries."),
        ),
        "Sources": (
            ("Spath and Mann (2001), Tables 1–2", NREL_URL),
            ("IEAGHG (2017), Case 1A §§3.3–3.9 and equipment list", IEAGHG),
            ("IEAGHG source PDF SHA-256", "33a3dd61486a7fe748a06be7a61903470f356332e0e8a7be7fde66979b555e44"),
            ("Il Sung (2015), delivered Quest pressure vessels", QUEST),
            ("Shu et al. (2025), Table 3", DMX),
            ("Koornneef et al. (2008), Appendix D", COMPRESSOR),
        ),
        "Licence": (("Use", "Internal SWEET-SURE screening inventory. Public studies cited. The workbook records background supplier identities and requires licensed ecoinvent 3.12 cutoff data."),),
        "Quantity checks": (
            ("NREL-equivalent hydrogen output, MW LHV", RATING_MW_H2_LHV),
            ("NREL-equivalent hydrogen output, Nm³/h", hydrogen_nm3_per_hour),
            ("Case 1A equipment scaling factor", case_1a_fraction),
            ("Case 1A captured CO₂, kg/h", case_1a_capture_kg_per_hour),
            ("NREL-equivalent captured CO₂, kg/h", capture_kg_per_hour),
            ("Case 1A compressor shaft power, kW", compressor_kw),
            ("Assumed operating hours per year for site-works normalization", operating_hours),
            ("DMX annual capture scaling factor", dmx_fraction),
            ("Quest installed / bare-shell mass factor", vessel_allowance),
            ("Distinct scenario suppliers", suppliers),
        ),
    }
    for title, data in documentation.items():
        sheet = workbook.create_sheet(title)
        sheet.append(("skip",))
        for row in data:
            sheet.append(row)
        sheet.column_dimensions["A"].width = 59
        sheet.column_dimensions["B"].width = 108
    path = DIRECTORY / "smr_ccs_187_25_mw_h2.xlsx"
    workbook.save(path)
    print(path)


if __name__ == "__main__":
    main()
