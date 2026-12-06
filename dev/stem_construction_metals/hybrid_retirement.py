"""Trace passenger-car retirement against the approved custom build recipes."""

import csv
import json
from collections import defaultdict
from math import fsum, isclose

from build_conventional_hybrid import ENGINE_VERSION, archive_records, engine_purchase_limits, first_build_rows
from build_diesel_mild_hybrid_mini import FULL_HYBRID_PURCHASES
from map_construction import RUN
from mild_hybrid_inventory import (
    ALTERNATOR_DEDUCTIONS_PER_KG, ALTERNATOR_INSTALLED_KG, ENGINE_REFERENCE_KG, claw_pole_rows,
)


class HybridReferences:
    def __init__(self, rules):
        version_ids = {rule["archive_record"] for rule in rules.values() if "archive_record" in rule}
        _, self.archive = archive_records(ENGINE_VERSION, *version_ids)
        self.engine_limits = engine_purchase_limits(self.archive[ENGINE_VERSION]["inventory_snapshot"]["exchanges"])
        self.additions = {}
        for equipment, rule in rules.items():
            if not rule.get("mild"):
                continue
            ledger = RUN / equipment / "source_ledger.tsv"
            with ledger.open(newline="", encoding="utf-8") as stream:
                self.additions[equipment] = [
                    row for row in csv.DictReader(stream, delimiter="\t")
                    if row["stage"] in ("Mild-hybrid equipment", "Belt starter-generator machine")
                ]

    def resolve(self, equipment, rule, live_vehicle):
        if live_vehicle is not None:
            exchanges = [
                {key: exchange.input[key] for key in ("name", "location", "reference product", "unit")}
                | {"type": "technosphere", "amount": exchange["amount"]}
                for exchange in live_vehicle.technosphere()
            ]
            provenance = live_vehicle["vehicle inventory provenance"]
            reference = live_vehicle.key[1]
        else:
            record = self.archive[rule["archive_record"]]
            inventory = record["inventory_snapshot"]
            production, = [row for row in inventory["exchanges"] if row["type"] == "production"]
            if record["semantic_version"] != "1.0.1" or production["unit"] != "unit" or production["amount"] != 1:
                raise ValueError(f"Unexpected archived passenger-car reference for {equipment}")
            exchanges = [row for row in inventory["exchanges"] if row["type"] == "technosphere"]
            provenance = inventory["vehicle inventory provenance"]
            reference = f"CLIC archive {record['id']}"
        parameters = json.loads(provenance)["baseline vehicle parameters"]
        if round(parameters["lifetime kilometers"] / parameters["kilometers per year"]) != rule["lifetime_years"]:
            raise ValueError(f"The documented passenger-car lifetime changed for {equipment}")
        return exchanges, reference

    def verify_build(self, database, equipment, rule, reference_exchanges, build):
        """Rebuild the existing recipe and verify that it already excludes retirement."""
        additions = self.additions.get(equipment, [])
        deductions = ALTERNATOR_DEDUCTIONS_PER_KG if rule.get("mild") else None
        exclusions = dict.fromkeys(FULL_HYBRID_PURCHASES, "Superseded by the mild-hybrid build.") if rule.get("substitute_full_hybrid") else None
        terms = defaultdict(list)
        rows = first_build_rows(
            database, {"exchanges": reference_exchanges}, self.engine_limits,
            engine_deductions=deductions, excluded_purchases=exclusions,
        )
        machine_factors = {float(row["factor"]) for row in additions if row["stage"] == "Belt starter-generator machine"}
        if machine_factors:
            factor, = machine_factors
            mass = factor * ALTERNATOR_INSTALLED_KG / ENGINE_REFERENCE_KG
            rows.extend(list(claw_pole_rows(rows, mass, "Reproduce the approved starter-generator.")))
        for _, _, amount, _, factor, name, product, location, unit, _ in rows:
            if name:
                terms[name, product, location, unit].append(amount * factor)
        for row in additions:
            if row["stage"] == "Mild-hybrid equipment":
                key = tuple(row[field] for field in ("supplier", "product", "location", "target_unit"))
                terms[key].append(float(row["amount"]) * float(row["factor"]))
        actual = {(row["name"], row["product"], row["location"], row["unit"]): row["demand_per_bundle"] for row in build}
        expected = {key: fsum(amounts) for key, amounts in terms.items() if fsum(amounts)}
        if actual.keys() != expected.keys() or any(
            not isclose(actual[key], expected[key], rel_tol=1e-12, abs_tol=1e-14) for key in expected
        ):
            diff = sorted(actual.keys() ^ expected.keys())
            raise ValueError(f"Existing first-build recipe differs for {equipment} in {database}: {diff}")
