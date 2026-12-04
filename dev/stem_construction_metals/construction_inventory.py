"""Write one manufacturing bundle and preserve its source-to-supplier ledger."""

from collections import defaultdict
import csv
from math import fsum

from openpyxl import Workbook


def scaled_vehicle_rows(rows, scaling):
    for stage, label, amount, unit, factor, supplier, product, location, target_unit, decision in rows:
        if stage == "Vehicle" and label in scaling:
            scale, decision = scaling[label]
            factor *= scale
        yield stage, label, amount, unit, factor, supplier, product, location, target_unit, decision


def inventory_from_ledger(
    ledger_path, *, database, activity, product, location, code, source, scope, exchange_prefix="",
):
    with ledger_path.open(encoding="utf-8", newline="") as stream:
        ledger = list(csv.DictReader(stream, delimiter="\t"))
    grouped = defaultdict(list)
    amounts = []
    for row in ledger:
        amount = None
        if row["supplier"]:
            amount = float(row["amount"]) * float(row["factor"])
            key = tuple(row[field] for field in ("supplier", "product", "location", "target_unit"))
            grouped[key].append((amount, row["stage"], row["label"], row["decision"]))
        amounts.append(amount)

    workbook = Workbook()
    inventory = workbook.active
    inventory.title = "Inventory"
    inventory.append(("database", database))
    inventory.append(())
    for row in [
        ("Activity", activity),
        ("reference product", product),
        ("location", location),
        ("unit", "unit"),
        ("production amount", 1),
        ("type", "processwithreferenceproduct"),
        ("code", code),
        ("source", source),
        ("comment", scope),
        ("Exchanges",),
        ("name", "amount", "location", "unit", "categories", "type", "comment", "reference product"),
        (activity, 1, location, "unit", None, "production", "One assembled package", product),
    ]:
        inventory.append(row)
    for (name, product, location, unit), records in grouped.items():
        amount = fsum(record[0] for record in records)
        notes = " ".join(f"{stage}, {label}. {note}" for _, stage, label, note in records)
        inventory.append((name, amount, location, unit, None, "technosphere", exchange_prefix + notes, product))

    return workbook, ledger, amounts, len(grouped)


def append_source_ledger(workbook, ledger, amounts):
    audit = workbook.create_sheet("Source ledger")
    audit.append(("skip",))
    audit.append((*ledger[0], "compiled amount"))
    for row, amount in zip(ledger, amounts, strict=True):
        audit.append((*row.values(), amount))
    audit.freeze_panes = "C3"
    audit.auto_filter.ref = f"A2:{audit.cell(audit.max_row, audit.max_column).coordinate}"


def scenario_inventory(output, scenario_rows, anchor, **reference):
    """Write the anchor inventory and the exact supplier recipe for each scenario."""
    output.mkdir(parents=True, exist_ok=True)
    ledger_path = output / "source_ledger.tsv"
    with ledger_path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
        writer.writerow(("stage", "label", "amount", "unit", "factor", "supplier", "product", "location", "target_unit", "decision"))
        writer.writerows(scenario_rows[anchor])
    workbook, ledger, amounts, _ = inventory_from_ledger(ledger_path, **reference)
    append_source_ledger(workbook, ledger, amounts)
    suppliers = workbook.create_sheet("Scenario suppliers")
    suppliers.append(("skip",))
    suppliers.append(("Database", "Supplier", "Location", "Reference product", "Unit", "First-build amount"))
    for database, rows in scenario_rows.items():
        grouped = defaultdict(list)
        for _, _, amount, _, share, name, product, location, unit, _ in rows:
            if name:
                grouped[name, location, product, unit].append(amount * share)
        for selector, contributions in grouped.items():
            suppliers.append((database, *selector, fsum(contributions)))
    suppliers.auto_filter.ref = suppliers.dimensions.replace("A1", "A2", 1)
    suppliers.freeze_panes = "C3"
    return workbook
