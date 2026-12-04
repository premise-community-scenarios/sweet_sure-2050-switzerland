"""Build the incremental construction inventory for Nant de Drance."""

import csv
from hashlib import sha256
from math import fsum, pi, sqrt

from construction_inventory import append_source_ledger, inventory_from_ledger
from map_construction import RUN

DIRECTORY = RUN / "nant_de_drance"
ACTIVITY = "pumped storage plant construction, nant de drance, 900 mw"
PRODUCT = "pumped storage plant, nant de drance, 900 mw"
SCOPE = (
    "Installation of the 900 MW Nant de Drance pumped storage project. Includes "
    "the new civil works, the Vieux Emosson dam raising, machinery, electrical "
    "equipment and the dedicated station-to-Châtelard cables. The pre-existing "
    "dams and reservoirs, Swissgrid routes beyond Châtelard, operation, "
    "replacement and retirement are outside scope."
)
SOURCES = {
    "Plant specifications": "https://www.nant-de-drance.ch/en/the-power-plant",
    "Operator construction history": "https://www.nant-de-drance.ch/fileadmin/user_upload/public/Entreprise/Timeline/NDD_book_2022_F_14oct_BAT.pdf",
    "Dam raising": "https://www.alpiq.com/alpiq-group/media-relations/media-releases/media-release-detail/another-20-metres-for-the-vieux-emosson-dam",
    "On-site construction totals (Seingre, 2018)": "https://www.texum.swiss/fr/wikitex/news/1198/-conference-du-genie-civil-2-mai-2018",
    "Civil contractor totals (Marti)": "https://www.marti.com/ch_fr/projets/nant-de-drance.php",
    "Civil contractor totals (Implenia, 2016)": "https://implenia.com/fileadmin/implenia.com/nachhaltigkeit/pdf/Sustainability_Report_Publication_2016_FR.pdf#page=39",
    "Machine hall and reinforcement (WSP)": "https://www.wsp.com/fr-ch/projets/ch-nant-de-drance",
    "Civil works and aggregate reuse": "https://www.engineersireland.ie/Engineers-Journal/Civil/the-nant-de-drance-hydropower-scheme-brief-overview-of-the-civil-works",
    "Concrete formulations (Sika)": "https://www.sika.com/dam/dms/corporate/3/glo-hydro-power-plant-wallis-switzerland.pdf#page=2",
    "Steel liner bid quantities (ANDRITZ presentation, slides 12–13)": "https://pdfcoffee.com/03-penstocks-and-gates-pdf-free.html",
    "Steel liner delivery cross-check (Dillinger and ANDRITZ)": "https://www.blechnet.com/from-water-to-wire-a-6f2e248ff77533a0271c94825e20a785/",
    "Pump-turbines, rotor and equipment design (AF Consult)": "https://www.espazium.ch/fr/actualites/les-defis-techniques-de-lequipement-electromecanique-dune-centrale-de-pompage-turbinage-de-900-mw",
    "Spiral casing mass": "https://www.nant-de-drance.ch/fileadmin/user_upload/public/Entreprise/Rapports_gestion/DE/Geschaeftsbericht_NDD_2017_final_f.pdf#page=6",
    "Upper safety valves (AF Consult presentation)": "https://keralaenergy.gov.in/files/pdf2018/presentations09_02_2018.pdf#page=70",
    "Intake grilles (engineers, Tracés 2015)": "https://www.e-periodica.ch/cntmng?pid=bts-004%3A2015%3A141%3A%3A1269#page=3",
    "Generator sizing regression": "https://doi.org/10.1038/s41598-023-43228-1",
    "Pumped storage material estimates (Simon et al.)": "https://www.nlr.gov/docs/libraries/water/psh-lca-fact-sheet.pdf",
    "Installed transformers and circuit-breakers (Hitachi Energy)": "https://www.hitachienergy.com/us/en/news-and-events/customer-stories/nant-de-drance-pumped-storage-power-plant--switzerland",
    "Transformer dry mass": "https://www.nant-de-drance.ch/fileadmin/user_upload/public/Entreprise/Rapports_gestion/DE/Geschaeftsbericht_NDD_2016_final_f.pdf#page=7",
    "250 MVA transformer material proxy (ABB EPD)": "https://library.e.abb.com/public/e7c381463152c60bc1256de900407090/PT%20250%20MVA.pdf#page=3",
    "Generator circuit-breaker material proxy (ABB HECS EPD)": "https://library.e.abb.com/public/d659404cf0d5f88ec1256e69003e0da4/EPD%20Generator%20Circuit%20Breaker%20Type%20HECS%20-%20english.pdf#page=2",
    "275–400 kV switchgear material proxy (NLR Table 4)": "https://www.govinfo.gov/content/pkg/GOVPUB-E9-PURL-gpo253902/pdf/GOVPUB-E9-PURL-gpo253902.pdf#page=19",
    "Drive mass proxy (ABB ACS6000)": "https://library.e.abb.com/public/d30de1862c34d04dc1257b0c00551f88/ACS_6000_EN_RevD-3.pdf#page=15",
    "Dedicated high-voltage cable section (Swissgrid)": "https://www.swissgrid.ch/en/home/projects/project-overview/nant-de-drance.html",
    "Cable dimensions (Swissgrid cable study, Table 1-1)": "https://www.swissgrid.ch/dam/jcr%3Aa9cf83da-1fd1-4510-a41c-4970bca45ca3/Kabelstudie-Schweiz-en.pdf#page=10",
    "Cable material geometry (NKT 400 kV catalogue)": "https://www.cablejoints.co.uk/upload/NKT_Cables_Extra_High_Voltage_132kV_220kV_400kV_500kV___Brochure.pdf#page=9",
}


def market(product, location="GLO", unit="kilogram"):
    return f"market for {product}", product, location, unit


def build_workbook():
    rows = []

    def add(stage, label, amount, factor, supplier, evidence, unit="kg"):
        name, product, location, target_unit = supplier
        rows.append((stage, label, amount, unit, factor, name, product, location, target_unit, evidence))

    steel = market("steel, low-alloyed, hot rolled")
    steel_working = market("metal working, average for steel product manufacturing")
    stainless = market("steel, chromium steel 18/8, hot rolled")
    copper = market("copper, cathode")
    copper_working = market("wire drawing, copper")
    aluminium = market("aluminium, wrought alloy")
    go_steel = market("grain oriented electrical steel, 0.23 mm coil", "RER")
    electricity = ("market for electricity, medium voltage (SPS)", "electricity, medium voltage", "CH", "kilowatt hour")

    turbines, unit_mw = 6, 150
    capacity = turbines * unit_mw
    total_concrete, dam_concrete, hall_concrete = 450_000, 68_000, 53_000
    other_concrete = total_concrete - dam_concrete - hall_concrete
    spoil_aggregate = 600_000_000
    mixing_kwh_per_m3, crushing_kwh_per_kg = 4.9, .005
    site_construction_kwh = capacity * 72_900
    concrete = (
        ("Dam raising", dam_concrete, 310, 0, 1937, 150, 2,
         "Alpiq placed volume for the raising. Swiss 37 MPa inventory provides a generic mix with site cement class."),
        ("Machine hall", hall_concrete, 320, 160, 1630, 150, 4.8,
         "WSP placed volume. Sika OB24-SCC mix, with estimated water from the Swiss concrete inventory."),
        ("Other civil works", other_concrete, 272.5, 207.5, 1608, 150, 4.3,
         "Residual of Seingre's project total. Unmeasured mix approximated by equal shares of Sika OB24 and OB27."),
    )
    aggregate_total = fsum(volume * aggregate for _, volume, _, _, aggregate, _, _, _ in concrete)
    recovered_fly_ash = fsum(volume * fly_ash for _, volume, _, fly_ash, _, _, _, _ in concrete)
    new_aggregate_fraction = (aggregate_total - spoil_aggregate) / aggregate_total
    for label, volume, cement, _, aggregate, water, admixture, evidence in concrete:
        for material, amount, supplier in (
            ("Cement", cement, market("cement, CEM II/B", "CH")),
            ("Purchased aggregate", aggregate * new_aggregate_fraction, market("gravel, crushed", "CH")),
            ("Water", water, market("tap water", "CH")),
            ("Plasticiser", admixture, market("polycarboxylates, 40% active substance", "RER")),
            ("Batching and mixing electricity", mixing_kwh_per_m3, electricity),
        ):
            if amount:
                add("Civil concrete", f"{label}, {material}", volume, amount, supplier, evidence, "m³")
    for mode, km in (("lorry", 25.77), ("train", 3.56)):
        add("Civil concrete", f"Recovered fly ash transport by {mode}", recovered_fly_ash, km / 1000,
            market(f"transport, freight, {mode}", "NEU", "ton kilometer"),
            "Sika mix quantities. Cutoff ash at recovery, with freight distances from the Swiss ecoinvent ash market as a screening proxy.")
    add("Civil concrete", "Site crushing electricity", spoil_aggregate, crushing_kwh_per_kg, electricity,
        "Project engineers report 600,000 t reused spoil. Use a screening 5 kWh/t for its processing. The mineral feed is an internal flow.")
    rebar_cavern = 6_200_000
    add("Civil steel", "Machine hall reinforcement", rebar_cavern, 1, market("reinforcing steel"), "WSP reported tonnage.")
    rebar_other = .5 * .01 * 7850
    add("Civil steel", "Other underground reinforcement", other_concrete, rebar_other, market("reinforcing steel"),
        "Screening estimate treating half the remaining volume as reinforced at 1% steel by volume, from the NLR tailrace assumption. No separate dam reinforcement allowance.", "m³")
    other_construction_kwh = site_construction_kwh - total_concrete * mixing_kwh_per_m3 - spoil_aggregate * crushing_kwh_per_kg
    add("Civil construction", "Other site electricity", other_construction_kwh, 1, electricity,
        "Simon et al. Table 3 construction proxy at new pumped-storage capacity, less the mixing and crushing included above.", "kWh")

    def fabricated_steel(label, mass, count, supplier, evidence):
        add("Mechanical", label, mass, count, supplier, evidence)
        working = market("metal working, average for chromium steel product manufacturing") if supplier == stainless else steel_working
        add("Mechanical", f"{label}, forming and fabrication", mass, count, working, evidence + " Generic metalworking.")

    fabricated_steel("Pressure waterway linings and manifolds", 3_600_000, 1, steel,
                     "ANDRITZ supplier presentation gives 2,300 t upstream and 1,300 t downstream. Dillinger reports 3,276 t delivered by one plate supplier. Low-alloy steel is a proxy for S690-class plates.")
    fabricated_steel("Spiral casing", 70_000, turbines, steel,
                     "Nant de Drance 2017 management report, installed replacement casing mass. This is part of the reported 120 t pump-turbine envelope.")
    fabricated_steel("Pump-turbine remaining machinery", 50_000, turbines, stainless,
                     "120 t per pump-turbine less the reported 70 t spiral casing. Stainless is a proxy for the remaining wet-end machinery. Exact grade split is unavailable.")
    for label, tonnes, count, evidence in (
        ("Spherical inlet valves", 120, turbines, "Operator reported mass per inlet valve."),
        ("Spherical outlet valves", 135, turbines, "Operator reported mass per outlet valve."),
        ("Upper butterfly safety valves", 255, 2, "AF Consult valve chamber drawing and ANDRITZ valve count."),
        ("Lower safety gates", 35, 2, "Screening mass for the lower gates, consistent with the operator history's several-dozen-tonne description."),
        ("Lower intake gratings", 36, 2, "Tracés installation report, reported mass of the two galvanised steel intake grilles."),
    ):
        fabricated_steel(label, tonnes * 1000, count, steel, evidence)
    add("Mechanical", "Zinc coating on lower intake gratings", 178, 2, market("zinc coat, pieces", unit="square meter"),
        "Tracés published projected grating area. Use it as the coating area proxy.", "m²")

    generator_mva, rpm = 175, 428.57
    generator_mass = 1020 * (generator_mva / sqrt(rpm)) ** .74 * 1000 / 9.80665
    generator_copper_fraction = .34975 / (.34975 + 2.1502)
    generator_copper = generator_mass * generator_copper_fraction
    generator_core = (generator_mass - generator_copper) / 2
    for label, mass, supplier in (
        ("Motor-generator copper windings", generator_copper, copper),
        ("Motor-generator winding fabrication", generator_copper, copper_working),
        ("Motor-generator electrical steel", generator_core, go_steel),
        ("Motor-generator structural steel", generator_core, steel),
        ("Motor-generator structural fabrication", generator_core, steel_working),
    ):
        add("Electrical", label, mass, turbines, supplier,
            "175 MVA at 428.57 rpm. Use the European fleet regression for a similar 14-pole generator, checked against the 300 t rotor alone. "
            "Apply the NLR copper share and split the remaining metal equally between core and structural steel. Grain-oriented coil proxies generator laminations.")

    transformer_dry_mass = 140_000
    epd_dry_mass, epd_fill = 152_000, 48_000
    transformer_factor = turbines * transformer_dry_mass / epd_dry_mass
    for label, mass, supplier in (
        ("Electrical steel", 67165, go_steel),
        ("Structural steel sheet and profile", 45573, steel),
        ("Glass fibre", 1109, market("glass fibre")),
        ("Insulating paper and pressboard", 6773, market("kraft paper", "RER")),
        ("Copper wire and profiles", 24228, copper),
        ("Electrical porcelain", 2009, market("sanitary ceramics")),
        ("Aluminium", 1987, aluminium),
        ("Paint", 95, market("alkyd paint, white, without solvent, in 60% solution state", "RER")),
        ("Initial mineral oil", epd_fill, market("lubricating oil", "RER")),
        ("Resin", 188, market("epoxy resin, liquid", "RER")),
    ):
        add("Electrical transformer", label, mass, transformer_factor, supplier,
            "ABB 250 MVA EPD material split scaled to six 140 t dry, 175 MVA project units. Oil is counted once as initial charge.")
    for label, mass, supplier in (
        ("Aluminium", 1837, aluminium),
        ("Steel", 1377, steel),
        ("Copper", 190, copper),
        ("Iron", 25, market("cast iron")),
        ("Epoxy", 239, market("epoxy resin, liquid", "RER")),
        ("Initial SF6 charge", 37.4, market("sulfur hexafluoride, liquid", "RER")),
    ):
        add("Electrical generator breaker", label, mass, turbines, supplier,
            "Six ABB/Hitachi generator breakers reported by OEM. Use ABB HECS EPD manufacturing material quantities as equipment proxy.")
    for label, mass, supplier in (
        ("Aluminium", 9300, aluminium), ("Steel", 3900, steel), ("Copper", 2000, copper),
    ):
        add("Electrical 380 kV switchgear", label, mass, 8, supplier,
            "NLR Table 4 screening materials per 275–400 kV gas-insulated bay. Assume six machine and two outgoing line positions. Bus couplers and switchgear SF6 charge are unquantified.")
    modeled_drive_mass = 9540
    add("Electrical", "Rotor frequency converters", modeled_drive_mass, turbines / 36,
        ("motor drive production, industrial, 75 kw", "motor drive, industrial, 75 kW", "GLO", "unit"),
        "ABB 18 MVA ACS 6000 drive mass proxy. Scale the 75 kW manufacturing inventory on mass using about 36 kg of direct physical inputs per reference drive.")

    cable_length = 5960 * 6
    copper_conductor = .0016 * 8960
    copper_screen = .000170 * 8960
    aluminium_barrier = pi * .12 * .0002 * 2700
    cable_polymer = 26 - copper_conductor - copper_screen - aluminium_barrier
    for label, mass, supplier in (
        ("Copper conductor", copper_conductor, copper), ("Copper screen", copper_screen, copper),
        ("Copper wire drawing", copper_conductor + copper_screen, copper_working),
        ("Aluminium barrier", aluminium_barrier, aluminium),
        ("Polymer layers", cable_polymer, market("polyethylene, high density, granulate", "RER")),
        ("Polymer extrusion", cable_polymer, market("extrusion, plastic pipes")),
    ):
        add("Electrical dedicated cable", label, cable_length, mass, supplier,
            "Swissgrid table 1-1 gives 5.96 km and 1,600 mm² for the plant cable. Six conductors for the double circuit. "
            "NKT 400 kV Cu/XLPE cable is the declared composition proxy. Assume an aluminium foil moisture barrier and assign residual mass to polymer.", "conductor m")

    ledger_path = DIRECTORY / "source_ledger.tsv"
    with ledger_path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
        writer.writerow(("stage", "label", "amount", "unit", "factor", "supplier", "product", "location", "target_unit", "decision"))
        writer.writerows(rows)
    workbook, ledger, amounts, exchange_count = inventory_from_ledger(
        ledger_path, database="stem-nant-de-drance", activity=ACTIVITY, product=PRODUCT, location="CH",
        code="nant-de-drance-pumped-hydro-900-mw", source="Nant de Drance project records and material proxies", scope=SCOPE,
    )
    append_source_ledger(workbook, ledger, amounts)
    checks = (
        ("Generating and pumping rating, MW each", capacity),
        ("Reversible units", turbines),
        ("Bundles per MW", 1 / capacity),
        ("Placed concrete, m³", total_concrete),
        ("New dam concrete within total, m³", dam_concrete),
        ("Machine hall concrete within total, m³", hall_concrete),
        ("Remaining civil concrete within total, m³", other_concrete),
        ("Aggregate demand, kg", aggregate_total),
        ("Aggregates recovered from excavation, kg", spoil_aggregate),
        ("Recovered fly ash in the machine hall and other civil works, kg", recovered_fly_ash),
        ("Site construction electricity budget, kWh", site_construction_kwh),
        ("Estimated civil reinforcement, kg", rebar_cavern + other_concrete * rebar_other),
        ("Pressure steel linings and manifolds, kg", 3_600_000),
        ("Estimated motor-generator mass per unit, kg", generator_mass),
        ("Reported motor-generator rotor only, kg per unit", 300_000),
        ("Estimated motor-generator windings per unit, kg", generator_copper),
        ("Dry transformer mass per unit, kg", transformer_dry_mass),
        ("Estimated initial oil in six transformers, kg", epd_fill * transformer_factor),
        ("Cable layout, conductor metres", cable_length),
        ("Estimated copper in dedicated link, kg", cable_length * (copper_conductor + copper_screen)),
        ("Distinct scenario suppliers", exchange_count),
    )
    documentation = {
        "README": (
            ("Scope", SCOPE),
            ("Intended use", "Internal SWEET-SURE screening inventory. Inputs estimated from public project facts and licensed ecoinvent."),
            ("Concrete boundary", "The central 450,000 m³ project total includes the documented 68,000 m³ dam raising and 53,000 m³ machine hall. Other published reference scopes report roughly 365,000–500,000 m³."),
            ("Recovered fly ash", "The Swiss ecoinvent ash market treats waste, so the recipe starts at recovery and uses the market's transport distances as a proxy. Ash preparation and the project delivery distances are unquantified."),
            ("Replacement and construction loss", "Count the six installed spiral cases once. Extra fabrication linked to rework is unquantified."),
            ("Reinforcement", "The hall quantity is directly documented. The residual estimate depends strongly on assumed reinforced volume. No surveyed breakdown was available."),
            ("Electrical scope", "Includes plant equipment and the dedicated Châtelard underground link. Equipment material mixes and cable metallurgy are proxies where the project reports only power, mass or geometry."),
            ("Unquantified works", "Separate demolition and spoil disposal, ventilation and crane materials, construction transport beyond background providers, geotechnical consumables and site-specific electrical auxiliaries."),
            ("Ledger SHA-256", sha256(ledger_path.read_bytes()).hexdigest()),
        ),
        "Sources": tuple(SOURCES.items()),
        "Quantity checks": checks,
    }
    for title, data in documentation.items():
        sheet = workbook.create_sheet(title)
        sheet.append(("skip",))
        for row in data:
            sheet.append(row)
    for sheet in workbook:
        sheet.column_dimensions["A"].width = 47
        sheet.column_dimensions["B"].width = 54 if sheet.title in ("Inventory", "Source ledger") else 113
    path = DIRECTORY / "nant_de_drance_900_mw.xlsx"
    workbook.save(path)
    print(path)


if __name__ == "__main__":
    build_workbook()
