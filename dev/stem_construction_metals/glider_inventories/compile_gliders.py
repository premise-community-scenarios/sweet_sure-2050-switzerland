"""Compile standalone passenger-car glider inventory pilots for ecoinvent 3.12 cutoff."""

import argparse
from hashlib import sha256
from math import fsum, isclose
from pathlib import Path
from typing import NamedTuple
from uuid import NAMESPACE_URL, uuid5

from openpyxl import Workbook, load_workbook


ROOT = Path(__file__).resolve().parents[3]
OUTPUT = ROOT / "results/stem_construction_metals/glider_inventories/size_classes"
SOURCE = "ecoinvent-3.12-cutoff"
BIOSPHERE = "ecoinvent-3.12-biosphere"
STEM_PROJECT = "sweet-sure-sps-construction-metals"
STEM_DATABASE = "stem-SPS1_bas0-2025-ecoinvent-3.12-cutoff"
CASES = ("lower", "central", "higher")
LOCATION = "GLO"
KG = "kilogram"
UNIT = "unit"

SEAT = "https://zaguan.unizar.es/record/160943/files/texto_completo.pdf%3B#page=6"
SEAT_BOARD = "https://www.treasureproject.eu/wp-content/uploads/2024/01/D5.5-Materials-recyclingrecovery-assessment-report.pdf#page=16"
VOLVO = "https://link.springer.com/article/10.1007/s43615-024-00353-x"
VOLVO_SI = "https://static-content.springer.com/esm/art%3A10.1007%2Fs43615-024-00353-x/MediaObjects/43615_2024_353_MOESM1_ESM.docx"
VW = "https://tkv-wissen.de/wp-content/uploads/2023/03/2014_RuR_103_126_Schmid.pdf#page=14"
SWISS = "https://ndownloader.figshare.com/files/3813316"
YANO = "https://link.springer.com/article/10.1007/s10163-019-00902-9"
LEAF = "https://www.env.go.jp/policy/kenkyu/suishin/kadai/syuryo_report/h26/pdf/3K123001.pdf#page=76"
FUTURAM = "https://github.com/MattRoess/VehicleComposition/blob/Version-1-0-0/Data/35_VehicleComponentData.xlsx"
CAMRY = "https://www.osti.gov/servlets/purl/1631331"
NORDELOF = "https://cpmdatabase.cpm.chalmers.se/Scripts/sheet.asp?ActId=JT-2017-06-26-43"
MODEL = "nordelof-inverter-v1.01.xlsm"

BASE_GLIDER = ("glider production, passenger car", "glider, passenger car", LOCATION, KG)
LEGACY_BOARD = (
    "market for printed wiring board, mounted mainboard, desktop computer, Pb free",
    "printed wiring board, mounted mainboard, desktop computer, Pb free", LOCATION, KG,
)
USED_GLIDER = ("market for used glider, passenger car", "used glider, passenger car", LOCATION, KG)

class Archetype(NamedTuple):
    label: str
    name: str
    product: str
    size: str
    boards_kg: float
    board_note: str
    source: str

    @property
    def basic_equipment(self):
        return self.size in {"mini", "small"}

    @property
    def vehicle(self):
        return self.name, self.product, "RER", UNIT


# FutuRaM 2025 kg of whole actuators, controllers and headlamps summed by segment.
# Their within-powertrain ratios inform size sensitivities only. The actual PCB
# masses come from the separate teardown anchors.
SIZE_DATA = (
    ("petrol", "gasoline", "medium", "C", 1.952 - 0.1299, CAMRY,
     "Camry sampled boards less its engine control board.",
     {"B": 45.753080, "C": 51.472215, "D": 62.910485}),
    ("bev", "battery electric", "medium SUV", "JC", 8.370 - 5.933 - 0.074 - 0.015, LEAF,
     "Leaf Table 8D less seven traction and charging items, unidentified board and spiral cable.",
     {"B": 30.419869, "JC": 39.926079, "D": 41.827320}),
    ("gasoline phev", "plugin gasoline hybrid", "medium", "D", 3.8383 - 0.452 - 0.533 - 0.545 - 0.298 - 0.347, LEAF,
     "Prius Table 8A proxy, less engine controller, hybrid computer, inverter, battery and unidentified boards.",
     {"B": 44.140940, "C": 49.658558, "D": 60.693793}),
)


def archetypes():
    for family, vehicle, middle_name, anchor_segment, anchor, source, basis, segments in SIZE_DATA:
        for size, segment in (("mini", "A"), ("small", "B"),
                              ("medium", "JC" if family == "bev" else "C"), ("large", "D")):
            if size == "mini":
                boards = 0.743 - 0.136
                note = "Basic common package. Corolla Table 8B less its engine control board."
                reference = LEAF
            else:
                ratio = segments[segment] / segments[anchor_segment]
                boards = anchor * ratio
                note = f"{basis} FutuRaM simple size factor {segment}/{anchor_segment} = {ratio:.5f}."
                reference = f"{source} · {FUTURAM}"
            variant = middle_name if size == "medium" else size
            suffix = "" if family == "bev" else ", EURO-6d"
            label = f"{'compact' if size == 'medium' and family != 'gasoline phev' else size} {family}"
            yield Archetype(label, f"passenger car, {vehicle}, {variant}{suffix}",
                            f"Passenger car{suffix}", size, boards, note, reference)


ARCHETYPES = tuple(archetypes())
MODULES = {
    # Gross module mass is only attributed separately for the detailed package.
    # The Corolla source measures the basic boards without cases; their cases
    # remain in the inherited glider residual.
    "basic": (
        ("basic instrument cluster electronics", 0.011, 0.011, None, 0, None, None),
        ("basic audio electronics", 0.280, 0.280, None, 0, None, None),
    ),
    "standard": (
        ("instrument cluster", 0.213, 0.200, 0.0005, 0.14, "polycarbonate", "RER"),
        ("infotainment", 1.513, 0.782, 0.0007, 0.39, "steel, low-alloyed, hot rolled", LOCATION),
    ),
}
PASSIVE = (
    (46, "capacitor, electrolyte type, < 2cm height"),
    (47, "capacitor, for surface-mounting"),
    (48, "electric connector, wire clamp"),
    (49, "switch, toggle type"),
    (50, "light emitting diode"),
    (51, "diode, glass-, for surface-mounting"),
    (52, "integrated circuit, logic type"),
    (53, "integrated circuit, memory type"),
    (54, "inductor, miniature radio frequency chip"),
    (55, "inductor, low value multilayer chip"),
    (56, "inductor, ring core choke type"),
    (57, "resistor, surface-mounted"),
    (58, "transistor, surface-mounted"),
)
LEGACY_MARKET = ("market for glider, passenger car", "glider, passenger car", LOCATION, KG)


def market(product, location=LOCATION, unit=KG):
    return (f"market for {product}", product, location, unit)


def key(activity):
    return tuple(activity[field] for field in ("name", "reference product", "location", "unit"))


def one_exchange(node, supplier):
    values = [float(exchange["amount"]) for exchange in node.technosphere() if key(exchange.input) == supplier]
    if len(values) != 1:
        raise ValueError(f"{node['name']} needs exactly one exchange for {supplier}. Found {len(values)}.")
    return values[0]


def input_data(bd):
    bd.projects.set_current(SOURCE)
    source = {key(activity): activity for activity in bd.Database(SOURCE)
              if key(activity) in {BASE_GLIDER, LEGACY_MARKET}}
    glider = source[BASE_GLIDER]
    if [(key(e.input), e["amount"]) for e in source[LEGACY_MARKET].technosphere()] != [(BASE_GLIDER, 1.0)]:
        raise ValueError("Expected the existing glider market to contain exactly the reference production exchange.")
    desktop = one_exchange(glider, LEGACY_BOARD)
    end_of_life = one_exchange(glider, USED_GLIDER)
    if not 0 < desktop < 1 or end_of_life >= 0:
        raise ValueError("Unexpected sign or quantity in the legacy glider.")
    bd.projects.set_current(STEM_PROJECT)
    wanted = {entry.vehicle for entry in ARCHETYPES}
    vehicles = {}
    for activity in bd.Database(STEM_DATABASE):
        if (identity := key(activity)) in wanted:
            if identity in vehicles:
                raise ValueError(f"Duplicate reference vehicle {identity}")
            vehicles[identity] = one_exchange(activity, LEGACY_MARKET)
    if vehicles.keys() != wanted:
        raise ValueError(f"Missing reference vehicles {wanted - vehicles.keys()}")
    return desktop, end_of_life, vehicles


def logic_board(model_path):
    """Return the reference mass, unmounted area, same-boundary parts and process inputs."""
    book = load_workbook(model_path, read_only=True, data_only=True)
    components = book["2. Electronic subparts"]
    installed = book["1. Mass configuration"]
    # Tabs 1 and 2 describe the board before the separate external connector (Tab 7).
    laminate = fsum(installed.cell(row, 12).value for row in (55, 56, 57)) / 1000
    solder = installed["L58"].value / 1000
    coating = installed["L59"].value / 1000
    parts = [(product, components.cell(row, 9).value *
              {"g": 1e-3, "mg": 1e-6}[components.cell(row, 8).value], row) for row, product in PASSIVE]
    area = components["I45"].value * 0.01
    mass = laminate + solder + coating + fsum(amount for _, amount, _ in parts)
    return mass, area, parts, solder, coating, (
        (("market group for electricity, medium voltage", "electricity, medium voltage", LOCATION,
          "kilowatt hour"), components["I68"].value, 68),
        (market("dipropylene glycol monomethyl ether", "RoW"), components["I69"].value / 1000, 69),
        (market("monoethanolamine"), components["I70"].value / 1000, 70),
        (market("water, deionised", "RoW"), components["I71"].value / 1000, 71),
        (market("nitrogen, liquid", "RER"), components["I72"].value, 72),
        (market("solder, paste, Sn95.5Ag3.9Cu0.6, for electronics industry"),
         components["I82"].value / 1000, 82),
    )


def activity(label, product, unit=KG):
    return label, product, LOCATION, unit


def add_inventory(sheet, target, exchanges, scope, source, case):
    name, product, location, unit = target
    identifier = uuid5(NAMESPACE_URL, f"sweet-sure/gliders/{case}/{name}/{unit}").hex
    for row in (
        ("Activity", name), ("reference product", product), ("location", location),
        ("unit", unit), ("production amount", 1), ("type", "processwithreferenceproduct"),
        ("code", identifier), ("source", source), ("comment", scope), ("Exchanges",),
        ("name", "amount", "location", "unit", "categories", "type", "comment", "reference product"),
        (name, 1, location, unit, None, "production", "Reference output.", product),
    ):
        sheet.append(row)
    for (provider, reference, region, exchange_unit), amount, note in exchanges:
        sheet.append((provider, amount, region, exchange_unit, None, "technosphere", note, reference))
    sheet.append(())


def note_sheet(book, name, headings, rows):
    sheet = book.create_sheet(name)
    sheet.append(("skip",))
    sheet.append(headings)
    for row in rows:
        sheet.append(row)
    sheet.freeze_panes = "B3"
    sheet.auto_filter.ref = f"A2:{sheet.cell(sheet.max_row, sheet.max_column).coordinate}"


def tantalum_case(case, board_mass, seat_mass, volvo_share, basic=False, cluster=False):
    if case == "lower":
        return 0.0004 * board_mass
    if case == "central":
        return seat_mass if seat_mass is not None else 0.000469 * board_mass
    if basic:
        return board_mass * (0.00230738 if cluster else 0.000469)
    return 0.364 * 1_850_000 / 80_000_000 * volvo_share


def add_board(sheet, target, fraction, recipe, case):
    mass, area, components, solder, coating, processing = recipe
    exchanges = [
        (market("printed wiring board, for surface mounting, Pb free surface", unit="square meter"),
         area / mass, "Bare board fabrication and substrate. Nordelöf tab 2 I45, divided by installed board mass."),
        (market("solder, paste, Sn95.5Ag3.9Cu0.6, for electronics industry"), solder / mass,
         "Installed lead-free solder, tab 1 L58."),
        (market("polyurethane adhesive"), coating / mass,
         "Proxy for cured polyurethane conformal coat, tab 1 L59."),
        (market("tantalum powder, capacitor-grade"), fraction,
         "Explicit Ta net content. Capacitor-grade powder proxy with 100% retention in the absence of measured fabrication losses."),
    ]
    for product, installed, row in components:
        # A Ta-bearing fraction replaces an equal part of the generic passive
        # capacitor mass. All other installed parts maintain the same recipe.
        amount = installed / mass - (fraction if row == 47 else 0)
        if amount <= 0:
            raise ValueError(f"Tantalum overwrites the passive component mass for {target}")
        exchanges.append((market(product), amount, f"Nordelöf tab 2 I{row}, scaled per kg of mounted board."))
    for supplier, per_area, row in processing:
        if row == 82:
            # Combine gross solder purchase with the installed solder exchange.
            index = 1
            provider, installed, note = exchanges[index]
            exchanges[index] = (provider, installed + per_area * area / mass,
                                note + " Includes additional solder input for the mounting offcut, tab 2 I82.")
        else:
            exchanges.append((supplier, per_area * area / mass, f"Nordelöf tab 2 I{row} per m² of mounted board."))
    add_inventory(sheet, target, exchanges,
                  "Populated automotive board. Ta composition uses the case evidence. "
                  "Other components use Nordelöf's automotive logic board as a process analogue. "
                  "Coating is simplified. Direct mounting emissions and waste handling are outside this pilot.",
                  NORDELOF, case)


def compile_case(case, output, desktop, end_of_life, vehicles, recipe, model_hash):
    book = Workbook()
    sheet = book.active
    sheet.title = "Inventory"
    sheet.append(("database", f"stem-gliders-{case}"))
    sheet.append(())
    structural = activity(f"glider structural baseline overlay, {case}", f"glider without mounted boards, {case}")
    per_net_kg = 1 / (1 - desktop)
    add_inventory(sheet, structural, [
        (BASE_GLIDER, per_net_kg, "Inherited non-electronics production, calibrated per finished kg of remainder."),
        (LEGACY_BOARD, -desktop * per_net_kg, "Remove the desktop motherboard included in the provider."),
        (USED_GLIDER, -end_of_life * per_net_kg, "Cancel baseline retirement. Retirement is scheduled separately."),
    ], "Construction-only structural residual. Existing licensed glider provider is resolved at run time.",
        "https://ecoquery.ecoinvent.org/3.12/cutoff/dataset/1639/documentation", case)

    packages = {}
    audit = []
    for package, designs in MODULES.items():
        modules = []
        basic = package == "basic"
        for label, module_mass, pcb_mass, seat_ta, volvo_share, housing, region in designs:
            ta = tantalum_case(case, pcb_mass, seat_ta, volvo_share, basic, "cluster" in label)
            board = activity(f"automotive pcb production, {label}, {case}", f"populated automotive pcb, {label}, {case}")
            add_board(sheet, board, ta / pcb_mass, recipe, case)
            module = activity(f"automotive module production, {label}, {case}", f"automotive module, {label}, {case}", UNIT)
            module_inputs = [(board, pcb_mass, "Populated board mass per module.")]
            if housing:
                module_inputs.append((market(housing, region), module_mass - pcb_mass,
                                      "Residual housing and hardware material proxy."))
            scope = ("One installed electronics package, cases included in the residual glider."
                     if basic else "One installed module with its enclosure and hardware.")
            source = LEAF if basic else SEAT
            add_inventory(sheet, module, module_inputs, scope, source, case)
            modules.append((module, module_mass, pcb_mass, ta))
            audit.append((label, module_mass, pcb_mass, ta * 1000, ta / pcb_mass * 1000, source))
        packages[package] = modules

    for car in ARCHETYPES:
        archetype = car.label
        source = car.source
        ref_mass = vehicles[car.vehicle]
        total_boards = car.boards_kg
        modules = packages["basic" if car.basic_equipment else "standard"]
        other_mass = total_boards - fsum(item[2] for item in modules)
        if other_mass <= 0:
            raise ValueError(f"PCB mass below that of explicit modules for {archetype}.")
        other_ta = tantalum_case(case, other_mass, None, 0.47, car.basic_equipment)
        board = activity(f"automotive pcb production, other boards, {archetype}, {case}",
                         f"populated automotive pcb, other boards, {archetype}, {case}")
        add_board(sheet, board, other_ta / other_mass, recipe, case)
        module_mass = fsum(item[1] for item in modules)
        remaining = ref_mass - module_mass - other_mass
        target = activity(f"passenger car glider production, {archetype}, {case}",
                          f"passenger car glider, {archetype}, {case}", UNIT)
        if not isclose(remaining + module_mass + other_mass, ref_mass, abs_tol=1e-10):
            raise ValueError(f"Mass balance failed for {target}")
        add_inventory(sheet, target, [
            (structural, remaining, "Residual finished glider mass after explicit electronics."),
            *((item[0], 1, "One installed module per glider.") for item in modules),
            (board, other_mass, car.board_note + " Subtract the dedicated cluster and media PCB masses."),
        ], f"One construction-only glider of {ref_mass:.3f} kg. Excludes drivetrain, traction pack, servicing "
           "and retirement. Legacy structure and factory process proxy. PCB mass and chemistry are scenario inputs.",
            source, case)
        adapter = activity(target[0].replace(" production,", " supply by mass,"), target[1])
        add_inventory(sheet, adapter, [(target, 1 / ref_mass, "Convert one specific assembled glider to kg.")],
                      "One kilogram of this specific reference glider. There is one unit of equipment per full glider.",
                      source, case)
        total_ta = fsum(item[3] for item in modules) + other_ta
        audit.extend([
            (archetype + " other PCB", None, other_mass, other_ta * 1000, other_ta / other_mass * 1000, source),
            (archetype + " whole glider", ref_mass, total_boards, total_ta * 1000, None, source),
        ])

    note_sheet(book, "README", ("Field", "Definition"), (
        ("Status", "Internal-only screening reconstruction. Ecoinvent 3.12 cutoff with separately licensed providers."),
        ("Scenario", case),
        ("Scope", "Four sizes each for petrol ICEV, BEV, and gasoline PHEV. Electronics-only sensitivity."),
        ("Reference", f"{STEM_PROJECT} / {STEM_DATABASE}. The vehicle recipe is used to establish reference glider mass."),
        ("Manufacturing", "Black-box bare-board and mounted component suppliers. Coating, module housing and assembly are approximated. Direct mounting solvents/waste treatment and separate module testing are incomplete."),
        ("Treatment correction", "The structural residual explicitly removes the desktop PCB and embedded end-of-life exchange. Only construction is in scope."),
        ("Volvo comparison", "8.4175 g finished Ta per high-trim glider. 5.9 g standard trim is an external check. 39% multimedia and 14% driver controls allocated to example units as a high-case screening approximation."),
        ("SEAT composition", "Cluster has 2.30738 g Ta/kg and a rounded 0.5 g per complete module. A 0.200 kg board gives 0.461 g using its reported concentration. The central scenario uses the rounded 0.5 g."),
        ("Case convention", "VW 0.4 g/kg for all boards in lower. The central standard package uses SEAT values for matched modules and Swiss 0.469 g/kg elsewhere. The basic package uses the Swiss value across all boards. Higher standard package uses the Volvo trim total. Higher basic package applies the SEAT Ta concentration to the cluster board only."),
    ))
    note_sheet(book, "Balance and Ta", ("Module or glider", "Finished kg", "Populated boards kg",
                                     "Finished Ta g", "Ta g per kg of board", "Source"), audit)
    note_sheet(book, "Source ledger", ("Source", "Reference", "Disposition"), (
        (SEAT, "Table 1, pp. 6 and 10, 1.513 and 0.213 kg gross, 0.7 and 0.5 g Ta per module.",
         "Module mass and Ta anchors. Gross housing metal values do not close with the reported masses."),
        (SEAT_BOARD, "D5.5 Table 2, partially disclosed populated board composition.",
         "Ta concentration check. Non-Ta measurements are not imposed on the Nordelöf recipe to avoid double counting."),
        (CAMRY, "Table 2. 1.952 kg boards in sampled modules and 0.1299 kg ECM board.",
         "Compact petrol mass proxy. Subtract propulsion control."),
        (LEAF, "Table 8D. 8.370 kg including connected hardware.",
         "Subtract identified propulsion and charging boards, the unidentified board and spiral cable."),
        (LEAF, "Table 8A and 8B, Prius and Corolla.",
         "Use the remaining Prius boards as the PHEV anchor. Mini uses the Corolla simple package across powertrains. Mini and small use the 11 g cluster and 280 g audio boards without separate housings."),
        (YANO, "Figure 4 and supplementary board table.",
         "0.782 kg EV audio board as full-size infotainment analogue."),
        (FUTURAM, "2025 component workbook, embedded controllers, actuators and headlamps.",
         "Use ratios of complete module mass by size to scale teardown PCB anchors. These ratios are extrapolations, not measured PCB differences."),
        (VW, "Table 2, pooled automotive boards.", "Lower scenario Ta parameter."),
        (SWISS, "Table SI 2, pooled Cd/Ta digestion sample.", "Central other-board Ta parameter."),
        (VOLVO_SI, "Tables S2 and S8, Ta variation, primary production and hypothetical fleet fraction.",
         "Standard and higher checks. No direct allocation to a single board claimed."),
        (NORDELOF, f"Workbook SHA256 {model_hash}. Tab 1 L55:L59 and Tab 2 rows 45:58, 68:73, 82.",
         "Automotive logic board proxy. Separate external connector is excluded. Direct mounting emissions and waste treatment are excluded."),
    ))
    note_sheet(book, "Licences", ("Evidence", "Restriction"), (
        ("SEAT numerical facts and TREASURE", "Internal analysis using public numerical results. Detailed supplier data were withheld. No source files redistributed."),
        ("Volvo", "Article and accompanying public tables, CC BY 4.0 unless otherwise marked."),
        ("Widmer et al.", "Supplement CC BY-NC 4.0. Retain attribution and do not redistribute commercially."),
        ("Nordelöf and Volkswagen", "Publicly readable, copyright retained. Treat this adaptation as internal only."),
        ("ecoinvent", "Separate licensed databases required. No unit-process dataset is copied into this workbook."),
    ))
    path = output / f"gliders_{case}.xlsx"
    book.save(path)
    print(path)


def main():
    import bw2data as bd

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    args = parser.parse_args()
    workbook = args.output / "source" / MODEL
    recipe = logic_board(workbook)
    desktop, end_of_life, vehicles = input_data(bd)
    for case in CASES:
        compile_case(case, args.output, desktop, end_of_life, vehicles, recipe,
                     sha256(workbook.read_bytes()).hexdigest())


if __name__ == "__main__":
    main()
