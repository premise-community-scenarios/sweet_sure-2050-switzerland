"""Apply the Fiat Panda Hybrid electrical hardware to the Mini gasoline car."""

from construction_inventory import scenario_inventory
from map_construction import RUN
from mild_hybrid_inventory import (
    ALTERNATOR_INSTALLED_KG, ENGINE_REFERENCE_KG, NOTTER, base_vehicle_rows, cable_masses, claw_pole_rows, equipment_rows,
)

BASE_CAR = "passenger car, gasoline, mini, EURO-6d"
OUTPUT = RUN / "gasoline_mild_hybrid_mini"
FIAT = "https://www.media.stellantis.com/em-en/fiat/press/fiat-500-and-fiat-panda-hybrid-the-hybrid-according-to-fiat"
FIAT_MANUAL = "https://aftersales.fiat.com/eLumData/IT/00/319_PANDA/00_319_PANDA_603.85.396_IT_02_11.21_L_LG/00_319_PANDA_603.85.396_IT_02_11.21_L_LG.pdf#page=7"
STARTER = "https://www.autodemolizionepollini.it/en/used-parts-fiat-panda-11-33-chiedi-targa-1-0-mild-hybrid-51kw-ber-5p-b-e-999cc/motorino-avviamento-1777/motorino-avviamento-877746-903/K00NBA200"
VALEO = "https://valeoservice.cld.bz/VS-Electrical-Systems-From-Stop-Start-to-Hybridization/37/"
MOTOR_DESIGN = "https://docnum.univ-lorraine.fr/public/DDOC_T_2019_0292_CORNE.pdf#page=54"
PACK_ANALOGUE = "https://media.audi.com/is/content/audi/country/jp/ja/accessory_service/info_top/recycle/layer/kanrengyosya/asset/pdf/F2_A7_MHEV48.pdf#page=9"

BATTERY_KWH = 12 * 11 / 1_000
BATTERY_KG = BATTERY_KWH / (0.446 / 8.92)
STARTER_GENERATOR_KG = 9.0
ELECTRONICS_KG = 1.0
SCOPE = (
    "One first build using the Premise Mini gasoline car and the Fiat Panda 51.5 kW 12 V "
    "mild-hybrid system as the component reference. Replace the conventional alternator while "
    "keeping the lead-acid service battery and separate starter. Add the auxiliary 11 Ah lithium-ion "
    "battery, the belt starter-generator with integrated electronics, and incremental wiring. "
    "Component masses and battery chemistry are screening estimates. The claw-pole machine materials "
    "use the historical alternator as a proxy. Assist magnet material and a belt or tensioner delta "
    "are unquantified. Retirement and direct glider factory emissions are outside the refined-metal recipe."
)


def electrical_equipment(database, rows):
    yield from claw_pole_rows(
        rows, STARTER_GENERATOR_KG - ELECTRONICS_KG,
        "Scale the Notter 6 kg alternator materials, fabrication and scrap to the 8 kg machine portion. "
        "The Valeo claw-pole design has no verified component mass or magnet bill of materials for this variant.",
    )

    copper_kg, jacket_kg = cable_masses(2.5, 35, 1.1)
    yield from equipment_rows(database, (
        ("First 12 V lithium-ion battery", "market for battery, Li-ion, NMC622, rechargeable",
         "battery, Li-ion, NMC622, rechargeable", "GLO", BATTERY_KG,
         "Fiat specifies 12 V and 11 Ah. Approximate 132 Wh of storage using the 50 Wh/kg "
         "complete-pack ratio from the documented Audi mild-hybrid pack and model it with the NMC622 proxy."),
        ("Integrated starter-generator electronics", "market for inverter, for electric passenger car",
         "inverter, for electric passenger car", "GLO", ELECTRONICS_KG,
         "Reserve 1 kg within the 9 kg Valeo-family assembly for the integrated electronics. "
         "Use the linked inverter manufacturing recipe as a material proxy."),
        ("Incremental 12 V cable conductor", "market for copper, cathode", "copper, cathode", "GLO", copper_kg,
         "Screen the under-seat battery to engine connection with 2.5 m of effective 35 mm² copper at 8,960 kg/m³."),
        ("Incremental 12 V cable drawing and fabrication", "metal working, average for copper product manufacturing",
         "metal working, average for copper product manufacturing", "RER", copper_kg,
         "Generic fabrication service for the modelled copper conductor."),
        ("Incremental 12 V cable insulation", "market for polyvinyl chloride, suspension polymerised",
         "polyvinyl chloride, suspension polymerised", "RER", jacket_kg,
         "Use a 1.1 mm polymer jacket over 2.5 m of 35 mm² round conductor at 1,400 kg/m³."),
    ))


def main():
    scenario_rows, anchor, archive_sha = base_vehicle_rows(BASE_CAR)
    for database, rows in scenario_rows.items():
        rows.extend(electrical_equipment(database, tuple(rows)))

    workbook = scenario_inventory(
        OUTPUT, scenario_rows, anchor, database="stem-gasoline-mild-hybrid-mini",
        activity="passenger car, gasoline mild hybrid, mini, euro-6d, initial build",
        product="mini gasoline mild hybrid car, initial build", location="RER",
        code="fiat-panda-12v-mild-hybrid-mini-first-build", source=FIAT, scope=SCOPE,
    )
    docs = workbook.create_sheet("Reference")
    docs.append(("skip",))
    for row in (
        ("Scope", SCOPE),
        ("Fiat engine rating, auxiliary pack and peak BSG output", FIAT),
        ("Retention of the lead-acid service battery", FIAT_MANUAL),
        ("Separate pinion starter from a Fiat Panda 1.0 Hybrid, engine 46341162", STARTER),
        ("Estimated pack energy, kWh nominal", BATTERY_KWH),
        ("Estimated pack mass, kg", BATTERY_KG),
        ("Source of complete-pack energy per kg used as an analogue", PACK_ANALOGUE),
        ("Valeo family mass range, 8–9.5 kg. Use the 9 kg analogue.", VALEO),
        ("Claw-pole machine with field windings and small flux-assist magnets", MOTOR_DESIGN),
        ("Conventional alternator materials and fabrication, Notter Table S2", NOTTER),
        ("Baseline engine dry hardware reference, kg", ENGINE_REFERENCE_KG),
        ("Alternator removed from the dry-engine reference, installed kg", ALTERNATOR_INSTALLED_KG),
        ("Base vehicle traced in each scenario", BASE_CAR),
        ("Pinned engine archive SHA-256", archive_sha),
        ("Anchor scenario database", anchor),
    ):
        docs.append(row)
    docs.column_dimensions["A"].width = 64
    docs.column_dimensions["B"].width = 115
    path = OUTPUT / "gasoline_mild_hybrid_mini.xlsx"
    workbook.save(path)
    print(path)


if __name__ == "__main__":
    main()
