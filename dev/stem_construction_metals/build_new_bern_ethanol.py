"""Estimate initial construction materials from the New Bern wood ethanol design."""

import csv
from math import fsum, pi
from pathlib import Path

from build_falkenhagen_methanation import CARBON, STAINLESS, WORKING, pipe_mass, shell_mass
from construction_inventory import append_source_ledger, inventory_from_ledger
from map_construction import RUN

DIRECTORY = RUN / "new_bern_ethanol"
VESSELS = Path(__file__).parent / "inputs/new_bern_ethanol_vessels.csv"
REPORT = "https://www.osti.gov/servlets/purl/135014"
FOOT = 0.3048
POUND = 0.45359237
SCOPE = (
    "Initial construction of the stand-alone New Bern wood ethanol plant, represented with Swiss "
    "construction suppliers where applicable. Includes wood handling, dilute-acid hydrolysis, "
    "fermentation, distillation, dehydration, ethanol storage, stillage dewatering, dedicated "
    "boiler and process utilities. The original proposal shares water services and wastewater "
    "treatment with the existing mill. Operation, replacements and retirement fall outside the "
    "construction inventory."
)


def main():
    rows = []

    def add(stage, component, amount, product, evidence, location="GLO", unit="kilogram", factor=1):
        rows.append((stage, component, amount, unit, factor, f"market for {product}", product, location, unit, evidence))

    def steel(stage, component, mass, grade, evidence):
        if grade in {"316", "317"}:
            nickel, chromium, molybdenum = {"316": (0.101, 0.172, 0.021), "317": (0.130, 0.190, 0.035)}[grade]
            base = (1 - nickel - chromium - molybdenum) / (1 - 0.08 - 0.18)
            for material, share in ((STAINLESS, base), ("nickel, class 1", nickel - base * 0.08),
                                    ("chromium", chromium - base * 0.18), ("molybdenum", molybdenum)):
                add(stage, component, mass, material, evidence + f" Approximate grade {grade} using 18/8 steel and alloy additions.", factor=share)
        else:
            add(stage, component, mass, CARBON if grade == "carbon" else STAINLESS, evidence)
        service = WORKING[CARBON if grade == "carbon" else STAINLESS]
        add(stage, component + " fabrication", mass, service, "Generic fabrication for this equipment group.")

    def reinforced_concrete(stage, component, volume, rebar_density, evidence):
        add(stage, component, volume, "concrete, normal strength", evidence, "CH", "cubic meter")
        add(stage, component + " reinforcement", volume * rebar_density, "reinforcing steel",
            f"Assume {rebar_density:g} kg of installed rebar per m³ of concrete.")

    # Table 2-8 identifies the stainless and carbon steel vessels by tag. It
    # does not give empty weights, so use the stated geometry and assumed plate thickness.
    with VESSELS.open(encoding="utf-8", newline="") as stream:
        for row in csv.DictReader(stream):
            count, trays = int(row["count"]), int(row["trays"])
            diameter, height = float(row["diameter_ft"]) * FOOT, float(row["height_ft"]) * FOOT
            wall = float(row["wall_mm"]) / 1_000
            if row["shape"] == "pressure":
                mass = shell_mass(diameter, height, wall)
                allowance = "Elliptical heads and 25% for supports and fittings."
            else:
                mass = 1.15 * pi * (diameter * height + diameter**2 / 2) * wall * 7_850
                allowance = "Flat floor and roof with 15% for supports and fittings."
            mass += trays * pi * diameter**2 / 4 * 0.003 * 8_000
            evidence = (
                f"Table 2-8, PDF page {row['page']}, {row['tag']}. "
                f"{count} item(s), each {row['diameter_ft']} ft diameter by {row['height_ft']} ft high. "
                f"Assume {row['wall_mm']} mm wall. {allowance}"
            )
            if trays:
                evidence += f" Includes {trays} trays per column at 3 mm effective plate thickness."
            steel(row["area"], row["label"], count * mass, row["grade"], evidence)

    fermentation_concrete = 0.0
    fermentation_volume = 0.0
    for count, diameter_ft, tag, gallons in ((2, 40, "M-301 A/B", 434_000), (7, 56, "M-303 A–G", 921_000),
                                            (1, 56, "M-304 beer well", 921_000)):
        bore, height = diameter_ft * FOOT, 50 * FOOT
        floor_area = pi * bore**2 / 4
        shell_area = pi * bore * height
        wall, slab = 0.45, 0.55
        volume = count * (pi * (bore + wall) * height * wall + pi * (bore + 2 * wall)**2 / 4 * slab)
        fermentation_concrete += volume
        fermentation_volume += count * gallons
        reinforced_concrete("Fermentation", tag + " walls and base", volume, 135,
                            f"Table 2-8 identifies {count} tanks of {diameter_ft} ft inside diameter by 50 ft high. Assume 450 mm walls and 550 mm base slabs.")
        add("Fermentation", tag + " ceramic lining", count * (floor_area + shell_area) * 0.020 * 2_300,
            "ceramic tile", "Reported lining. Assume 20 mm ceramic at 2,300 kg/m³ over wetted sides and floor.")
        steel("Fermentation", tag + " cone roofs and agitator supports", count * floor_area * 50, "carbon",
              "Table 2-8 describes concrete vessels with metal roof/support fittings. Estimate 50 kg/m² of plan area for roofs and agitator framing.")

    steel("Pretreatment", "V-205 packaged dilute-acid hydrolyzer", shell_mass(1.5, 6, 0.045), "316",
          "Table 1-5 reports five minutes residence time and 615 psia. Table 2-8 names the packaged unit. Estimate 1.5 m diameter by 6 m and 45 mm walls. Assume grade 316 for the wet section.")
    for tag, area_ft2, grade, shell_grade in (
        ("T-201 LP flash condenser", 2_840, "316", "316"),
        ("T-202 process water plate cooler", 750, "316", "carbon"),
        ("T-501 stillage cooler", 1_350, "304", "carbon"),
        ("T-502 recycle cooler", 850, "304", "carbon"),
    ):
        area = area_ft2 * FOOT**2
        steel("Process cooling", tag + " surfaces", area * 0.0015 * 8_000, grade,
              f"Table 2-8 reports {area_ft2:,} ft² of heat transfer surface. Assume 1.5 mm effective metal thickness.")
        steel("Process cooling", tag + " shell, ends and racks", area * 7, shell_grade,
              "Allow 7 kg/m² of surface for housings, connections and supports.")
    for count, parallel_units, lengths, tag in (
        (1, 5, 6, "T-301 first-stage fermenter cooler"),
        (1, 4, 4, "T-302 fermenter cooler"),
        (5, 4, 4, "T-303 A–E fermenter coolers"),
    ):
        length = count * parallel_units * lengths * 40 * FOOT
        evidence = f"Table 2-8 reports {count} cooler(s), with {parallel_units} parallel units of {lengths} × 40 ft each. Use standard 3 and 4 inch nominal pipe outer diameters, 4 mm effective walls and 15% fittings."
        steel("Process cooling", tag + " inner pipes", 1.15 * pipe_mass(length, 0.0889, 0.004), "316", evidence)
        steel("Process cooling", tag + " outer pipes", 1.15 * pipe_mass(length, 0.1143, 0.004), "carbon", evidence)
    for component, duty_mmbtu_h, shell_grade in (
        ("T-401 beer heater", 8.5, "304"), ("T-402 beer preheater", 17, "304"),
        ("T-403 column condenser", 40, "carbon"), ("T-405 vapor superheater", 2, "carbon"),
        ("T-406 regeneration condenser", 4, "carbon"), ("T-407 product condenser", 10, "carbon"),
    ):
        area = duty_mmbtu_h * 293_071 / (650 * 22)
        steel("Distillation", component + " tubes", area * 0.0015 * 8_000, "304",
              f"Table 2-8 heat duty {duty_mmbtu_h:g} MMBtu/h. Estimate area at 650 W/(m² K), a 22 K mean temperature difference and 1.5 mm effective steel thickness.")
        steel("Distillation", component + " shell and ends", area * 7, shell_grade,
              "Allow 7 kg/m² of exchanger surface for shells, tube sheets, connections and supports.")
    add("Dehydration", "First charge in two molecular sieve beds", 2 * 600 * FOOT**3 * 680, "zeolite, powder",
        "Table 2-8 specifies two 600 ft³ beds. Assume 680 kg/m³ initial packed density. Powder is the available proxy for the sieve material.")

    # Motor-equipment masses cover the drives. Nonmotor machinery is accounted for separately.
    motor_groups = (
        ("Fermentation", "Table 2-8 fermenter agitator drives", 8 * 350 + 10 * 150 + 3 * 20 + 2 * 3 + 0.5),
        ("Dewatering", "Table 2-8 centrifuge and vacuum-filter drives", 3 * (250 + 400 + 25)),
        ("Other drives", "Feed handling, pumps, blowers and utility drives", 2_400),
    )
    for stage, component, hp in motor_groups:
        mass = hp * 0.7457 * (1_410 / 250)
        evidence = f"{hp:g} hp installed. Convert using a 1,410 kg per 250 kW industrial induction-motor proxy. Other drives combine table entries and an allowance for auxiliaries."
        add(stage, component, mass, "cast iron", evidence + " Assume 21% cast housing and ends.", factor=0.21)
        add(stage, component, mass, CARBON, evidence + " Use low-alloy steel for 70% electrical steel and shaft material.", factor=0.70)
        add(stage, component, mass, "copper, cathode", evidence + " Assume 9% copper windings.", factor=0.09)
    for stage, component, mass, grade, evidence in (
        ("Wood handling", "Truck unloaders, wood screen and hog, and reclaim conveyors", 92_000, "carbon",
         "Estimate three unloading stations, screens and size-reduction equipment, and 350 ft of dedicated feed conveying from §2.5.2."),
        ("Pretreatment", "Feeders, screws and pretreatment equipment internals", 24_000, "316",
         "Approximate the wet and high-pressure feeders and process screws from Table 2-8."),
        ("Fermentation", "Agitator shafts and blades, process pump heads and rack fittings", 33_000, "316",
         "Approximate the wetted agitator and pumping assemblies in Table 2-8. The pump P-301 is included as a separate 317 entry."),
        ("Fermentation", "P-301 high-volume cooler pump wetted head", 950, "317",
         "Table 2-8 gives 1,300 gpm and grade 317. Estimate the housing, rotor and wetted internals."),
        ("Dewatering", "Three centrifuge bowls and three filter assemblies", 46_000, "304",
         "Estimate six process assemblies from Table 2-8 without their drive motors."),
        ("Utilities", "Refrigeration skid and service air equipment", 36_000, "carbon",
         "Size an aggregate allowance around the §2.5.2 ammonia refrigeration, service air and instrument air packages."),
        ("Boiler", "Dedicated package boiler, steam drum and tubes", 38_000, "carbon",
         "The stand-alone case uses 114 MMBtu/h boiler fuel input. Use an approximate steam package mass informed by Cleaver-Brooks shipping weights at comparable steam throughput."),
        ("Boiler", "Boiler balance of plant, deaerator and stack", 17_000, "carbon",
         "Screening estimate of dedicated feedwater, stack, boiler-side utility steel and steam fittings."),
    ):
        steel(stage, component, mass, grade, evidence)

    for name, length, width, height, levels, foundation in (
        ("Pretreatment building", 50, 50, 80, 4, 0.45),
        ("Chiller building", 30, 50, 22, 1, 0.35),
        ("Yeast building", 40, 50, 40, 1, 0.25),
        ("Chemical mixing building", 25, 50, 20, 1, 0.25),
        ("Stillage handling building", 100, 100, 30, 1, 0.35),
    ):
        floor_area = length * width * FOOT**2
        skin = 2 * (length + width) * height * FOOT**2 + floor_area
        reinforced_concrete("Site works", name + " foundation", floor_area * foundation, 95,
                            f"§2.5.2 reports a {length} by {width} ft footprint. Use a {foundation:g} m equivalent depth for slab and foundations.")
        steel("Site works", name + " framing and cladding", 36 * floor_area * levels + 8 * skin, "carbon",
              "Process building dimensions follow §2.5.2. Use 36 kg/m² of served floors for frame and 8 kg/m² of roof/wall area for cladding. Chiller height is estimated.")
    reinforced_concrete("Site works", "Outdoor equipment pads, pipe racks and tank containment", 640, 95,
                        "Screening allowance for the distillation and utility pads, ethanol storage and condensate works. Fermentation tank bases are already included in the tank recipe.")
    for length, diameter, wall, grade, label in (
        (1_500, 0.1683, 0.005, "316", "Dedicated process and cleaning piping"),
        (2_600, 0.2191, 0.006, "carbon", "Steam, service water and process utility piping"),
    ):
        steel("Site works", label, 1.25 * pipe_mass(length, diameter, wall), grade,
              f"Screening route length of {length:,} m at effective diameter {diameter:g} m with {wall * 1000:g} mm wall. Add 25% for fittings.")
    add("Site works", "Pipe and vessel insulation", 27_000, "stone wool, packed", "Screening allowance over the dedicated plant steam lines and hot equipment.")
    add("Site works", "Plant power and controls cabling", 26_000, "cable, unspecified", "Screening allowance for dedicated power distribution to process motors, instrumentation and controls.")
    add("Site works", "Distributed controls and instrumentation", 1_700, "electronics, for control units", "Screening allowance for the facility's dedicated instrumentation and distributed controls.")

    ethanol_lb_h, lhv = 21_700, 26.8
    ethanol_kg_h = ethanol_lb_h * POUND
    output_mw = ethanol_kg_h * lhv / 3_600
    DIRECTORY.mkdir(parents=True, exist_ok=True)
    ledger_path = DIRECTORY / "source_ledger.tsv"
    with ledger_path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
        writer.writerow(("stage", "label", "amount", "unit", "factor", "supplier", "product", "location", "target_unit", "decision"))
        writer.writerows(rows)
    workbook, ledger, amounts, suppliers = inventory_from_ledger(
        ledger_path, database="stem-new-bern-ethanol", activity="wood ethanol plant construction, new bern",
        product="wood ethanol plant, new bern", location="CH", code="new-bern-wood-ethanol-21700-lb-h",
        source=f"NREL/TP-421-7942, Table 2-8 and §§2.5.2, 2.6.2. {REPORT}", scope=SCOPE,
    )
    append_source_ledger(workbook, ledger, amounts)
    documentation = {
        "README": (
            ("Scope", SCOPE),
            ("Reference size", "Use §2.6.2 stand-alone capacity of 21,700 lb/hour of ethanol at 26.8 MJ/kg LHV. Use the operating hour rate for power capacity. The 94% annual onstream factor provides a separate throughput check."),
            ("Data quality", "The report is a feasibility design. Vessel count, major dimensions, duties and material grades come from the report. The ledger records assumed wall thicknesses, installed masses and balance-of-plant quantities. Use feedstock suitable for the design pretreatment."),
            ("Fermentation tanks", "Table 2-8 lists two 434,000 US gallon first-stage fermenters, seven 921,000 US gallon fermenters and one beer well of the same size. Count each vessel once and use the stated tile-lined concrete design."),
            ("Lignin co-product", "The screening inventory assigns the ethanol train's construction demand to ethanol output. It includes in-process stillage dewatering and excludes the separate combined-cycle gasification plant and its conveyors."),
        ),
        "Sources": (
            ("Equipment schedule, Table 2-8", REPORT + "#page=70"),
            ("Facilities and dedicated services, section 2.5.2", REPORT + "#page=123"),
            ("Stand-alone throughput and boiler duty, section 2.6.2", REPORT + "#page=133"),
            ("ORNL, ethanol lower heating value", "https://info.ornl.gov/sites/publications/files/Pub7767.pdf#page=33"),
            ("Outokumpu, typical grade 316 composition", "https://www.outokumpu.com/en/products/product-ranges/supra"),
            ("Rolled Alloys, grades 317/317L", "https://www.rolledalloys.com/wp-content/uploads/317-317L_Datasheet_rolled-alloys_USA.pdf"),
            ("ABB M3BP induction motor catalogue, 250 kW example", "https://library.e.abb.com/public/c7d0628c2f5547c6a3f5522500ce49e3/High%20Output%20Series.pdf#page=3"),
            ("Cleaver-Brooks boiler shipping weights, compiled in US Army Corps steam plant specifications",
             "https://imlive.s3.amazonaws.com/Federal%20Government/ID222700228355928660464657364029397833267/B08%20W9123822R0006%20Attachment%2003%20HAFB%20B1286%20Steam%20Plant%20Specifications%20Vol%202%20-%2020220318.pdf#page=438"),
        ),
        "Quantity checks": (
            ("Design ethanol output, lb/hour", ethanol_lb_h),
            ("Design ethanol output, kg/hour", ethanol_kg_h),
            ("Ethanol lower heating value, MJ/kg", lhv),
            ("Ethanol output rating, MW LHV", output_mw),
            ("Ethanol output at 94% onstream, metric t/year", ethanol_kg_h * 8_760 * 0.94 / 1_000),
            ("Reference plants per GW ethanol output", 1_000 / output_mw),
            ("Combined nominal fermentation capacity, US gal", fermentation_volume),
            ("Concrete in fermentation walls and bases, m³", fermentation_concrete),
            ("All reinforced concrete, m³", fsum(amount for row, amount in zip(ledger, amounts, strict=True) if row["product"] == "concrete, normal strength")),
            ("Distinct scenario suppliers", suppliers),
        ),
    }
    for title, data in documentation.items():
        sheet = workbook.create_sheet(title)
        sheet.append(("skip",))
        for row in data:
            sheet.append(row)
        sheet.column_dimensions["A"].width = 54
        sheet.column_dimensions["B"].width = 116
    path = DIRECTORY / "new_bern_ethanol_73_28_mw.xlsx"
    workbook.save(path)
    print(path)


if __name__ == "__main__":
    main()
