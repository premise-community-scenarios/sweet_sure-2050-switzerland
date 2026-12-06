"""Build the local, factory-gate Famiglietti gas absorption heat pump inventory."""

import hashlib
from math import fsum

from construction_inventory import append_source_ledger, inventory_from_ledger

from map_construction import RUN

SOURCE = "Famiglietti et al. (2021), DOI 10.1016/j.scitotenv.2020.144392, section 3.3 and Table 4"
REPOSITORY = "https://re.public.polimi.it/handle/11311/1160247"
DIRECTORY = RUN / "industrial_gas_heat_pump"
ACTIVITY = "gas absorption heat pump production, 19.1 kwth"
PRODUCT = "gas absorption heat pump, 19.1 kwth"
SCOPE = (
    "One gas absorption heat pump with an 80 L storage tank, at factory gate. "
    "The heat output is 19.1 kW at A0/W65. This building-scale design is a proxy "
    "for low-temperature industrial heat. Foreground maintenance, operation, "
    "outbound freight and retirement are excluded. The similar-mass circulation "
    "pump provider retains its small upstream plastic retirement exchanges."
)


def build_workbook():
    ledger_path = DIRECTORY / "source_ledger.tsv"
    workbook, ledger, amounts, exchange_count = inventory_from_ledger(
        ledger_path, database="stem-industrial-gas-heat-pump", activity=ACTIVITY,
        product=PRODUCT, location="RER", code="famiglietti-2021-gas-absorption-heat-pump-19-1-kwth",
        source=SOURCE, scope=SCOPE, exchange_prefix="Table 4. ",
    )

    readme = workbook.create_sheet("README")
    readme.append(("skip",))
    for row in (
        ("Source", SOURCE),
        ("Repository record", REPOSITORY),
        ("Scope", SCOPE),
        ("Intended use", "SWEET-SURE internal scenario calculations only"),
        ("Brightway project", "sweet-sure-sps-construction-metals"),
        ("Reference background", "stem-SPS1_bas0-2025-ecoinvent-3.12-cutoff"),
        ("Scenario backgrounds", "Four SPS baselines and five projection years, ecoinvent 3.12 cutoff"),
        ("Biosphere", "ecoinvent-3.12-biosphere"),
        ("Score comparability", "The publication uses a cradle-to-grave functional unit of 1 kWh of heat and ecoinvent 3.6. This workbook represents one manufactured unit. The published full-system scores are not comparable."),
        ("Ledger SHA-256", hashlib.sha256(ledger_path.read_bytes()).hexdigest()),
    ):
        readme.append(row)

    licence = workbook.create_sheet("Licence")
    licence.append(("skip",))
    licence.append(("Publication", "Politecnico di Milano repository identifies the publisher's version as publicly accessible and reserves rights unless otherwise indicated."))
    licence.append(("Distribution", "Internal analytical reconstruction. No redistribution of this workbook or source ledger is authorized here."))
    licence.append(("Background", "Workbook identifies ecoinvent providers. It requires licensed access to the local background."))
    licence.append(("Source URL", REPOSITORY))

    append_source_ledger(workbook, ledger, amounts)

    checks = workbook.create_sheet("Quantity checks")
    checks.append(("skip",))
    component_mass = fsum(
        float(row["amount"]) * (0.001 if row["unit"] == "g" else 1)
        for row in ledger
        if row["stage"].endswith("components")
    )
    for row in (
        ("Component sum in Table 4, kg", component_mass),
        ("Published equipment mass, kg", 167.5),
        ("Unreconciled difference, kg", 167.5 - component_mass),
        ("Mass handling", "Retain source quantities. The difference is unassigned."),
        ("MWth per unit", 0.0191),
        ("Units per MWth", 1 / 0.0191),
        ("Electricity per package, kWh", 75.01 + 17.2),
        ("Heat per package, MJ", (535.8 + 10.6) * 3.6),
        ("Source ledger rows", len(ledger)),
        ("Included source rows", sum(amount is not None for amount in amounts)),
        ("Aggregated technosphere exchanges", exchange_count),
    ):
        checks.append(row)

    for sheet in workbook:
        sheet.column_dimensions["A"].width = 36
        sheet.column_dimensions["B"].width = 35
    path = DIRECTORY / "industrial_gas_heat_pump_19_1_kwth.xlsx"
    workbook.save(path)
    print(path)


if __name__ == "__main__":
    build_workbook()
