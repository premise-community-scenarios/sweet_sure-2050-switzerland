"""Replace passenger-car battery hardware at fixed nominal capacity."""

from collections import defaultdict
from functools import lru_cache
from hashlib import file_digest
import json
from math import fsum, isclose
from pathlib import Path
from zipfile import ZipFile

import bw2data as bd
import pandas as pd
import yaml

from .lifecycle_score_interpolation import suppliers_by_edition


HERE = Path(__file__).resolve().parent
CONFIG = HERE / "vehicle_pack_hardware.yaml"
CAPACITY = HERE / "component_sensitivities.yaml"
ARCHIVE_DIR = HERE.parents[1] / "results/stem_2026_11_24/toolchains"
ARCHIVE_MANIFEST = ARCHIVE_DIR / "clic_archive.json"
ARCHIVE_VERSION = "1.0.0"
SUPPLIER_FIELDS = ["code", "name", "product", "location", "unit"]
ARCHIVE_IDENTITY = ("name", "reference product", "location", "unit")


def exchanges(node):
    return [(exchange.input, float(exchange["amount"])) for exchange in node.technosphere() if exchange["amount"]]


def pack_product(chemistry):
    return f"battery, Li-ion, {chemistry}, rechargeable"


def pack_purchases(node, quantity, chemistry):
    product = pack_product(chemistry)
    if node["reference product"] == product:
        return [(node, quantity)]
    return [(provider, amount * quantity) for provider, amount in exchanges(node)
            if amount > 0 and provider["reference product"] == product]


def combine(changes):
    amounts, providers = defaultdict(list), {}
    for provider, amount in changes:
        amounts[provider.key].append(amount)
        providers[provider.key] = provider
    return [(providers[key], total) for key, parts in amounts.items() if (total := fsum(parts))]


class PackHardware:
    def __init__(self):
        config = yaml.safe_load(CONFIG.read_text())
        self.pattern = config["vehicle_equipment"]
        self.chemistry = config["baseline_chemistry"]
        self.defaults = config["defaults"]
        self.assembly = set(config["retained_assembly_products"])
        self.density = yaml.safe_load(CAPACITY.read_text())["battery_packs"]
        manifest = json.loads(ARCHIVE_MANIFEST.read_text())
        self.archive = ARCHIVE_DIR / manifest["filename"]
        with self.archive.open("rb") as stream:
            if file_digest(stream, "sha256").hexdigest() != manifest["sha256"]:
                raise ValueError("The CLIC battery inventory archive differs from the recorded freeze.")
        recipes = {}
        with ZipFile(self.archive) as archive:
            designs = {slug: design for design, slug in config["designs"].items()}
            ids = {item["id"]: designs[item["slug"]] for item in map(json.loads, archive.open("datasets.jsonl"))
                   if item["slug"] in designs}
            for item in map(json.loads, archive.open("versions.jsonl")):
                if item["dataset_id"] not in ids or item["semantic_version"] != ARCHIVE_VERSION:
                    continue
                design = ids[item["dataset_id"]]
                if design in recipes or (item["status"], item["background_version"], item["background_system_model"]) != (
                    "published", "3.12", "cutoff"
                ):
                    raise ValueError(f"Unexpected archived inventory for {design}.")
                recipe = item["inventory_snapshot"]["exchanges"]
                production, = [row for row in recipe if row["type"] == "production"]
                if production["unit"] != "kilowatt hour" or production["amount"] != 1:
                    raise ValueError(f"Unexpected production basis for {design}.")
                recipes[design] = [row for row in recipe if row["type"] != "production"]
                if any(row["type"] != "technosphere" or row["amount"] <= 0 or
                       row["reference product"].startswith("battery cell, ") for row in recipes[design]):
                    raise ValueError(f"Unexpected battery hardware input for {design}.")
        if recipes.keys() != config["designs"].keys():
            raise ValueError("The CLIC archive does not cover all configured battery hardware designs.")
        self.recipes = recipes
        self.identities = {tuple(row[field] for field in ARCHIVE_IDENTITY)
                           for recipe in recipes.values() for row in recipe}

    @lru_cache(maxsize=None)
    def supplier_codes(self, database):
        return suppliers_by_edition({0: database}, self.identities)[database]

    @lru_cache(maxsize=None)
    def supplies(self, database, design):
        codes = self.supplier_codes(database)
        suppliers = []
        for row in self.recipes[design]:
            identity = tuple(row[field] for field in ARCHIVE_IDENTITY)
            if len(codes[identity]) != 1:
                raise ValueError(f"{len(codes[identity])} matches for {identity} in {database}")
            suppliers.append((bd.get_node(database=database, code=codes[identity][0]), row["amount"]))
        return suppliers

    def changes(self, market, mass, chemistry, design=None):
        """Cancel legacy non-cell purchases and add the selected teardown inputs."""
        product = pack_product(chemistry)
        if market["reference product"] != product or market["unit"] != "kilogram" or mass <= 0:
            raise ValueError(f"Expected a positive kilogram purchase of {product}.")
        design = design or self.defaults[chemistry]
        producers = [(plant, share) for plant, share in exchanges(market) if plant["reference product"] == product]
        if not producers or not isclose(fsum(amount for _, amount in producers), 1.0, rel_tol=1e-6):
            raise ValueError(f"Battery market {market.key} does not balance at one kilogram.")
        old = []
        cell_mass = 0.0
        for plant, share in producers:
            if plant["unit"] != "kilogram" or share <= 0:
                raise ValueError(f"Unexpected battery market supplier {plant.key}.")
            recipe = exchanges(plant)
            cells = fsum(amount for node, amount in recipe
                         if node["reference product"] == f"battery cell, Li-ion, {chemistry}" and node["unit"] == "kilogram")
            if not 0 < cells < 1 or any(amount < 0 for _, amount in recipe):
                raise ValueError(f"Unexpected cell mass or treatment in {plant.key}.")
            cell_mass += cells * share * mass
            for node, amount in recipe:
                item = node["reference product"]
                if item.startswith("battery cell, ") or item in self.assembly or node["unit"] == "kilowatt hour":
                    continue
                old.append((node, -amount * share * mass))
        capacity = mass * self.density[chemistry]
        new = [(node, amount * capacity) for node, amount in self.supplies(market["database"], design)]
        return combine(old + new), {"design": design, "chemistry": chemistry, "pack_mass_kg": mass,
                                    "nominal_kwh": capacity, "retained_cell_kg": cell_mass}

    def apply(self, rows, event):
        """Append signed hardware exchanges to first fit and any explicit pack replacements."""
        vehicles = rows.equipment.str.fullmatch(self.pattern)
        first_fit = rows.phase.eq("construction") & rows.inventory_role.eq("construction_component")
        replacement = rows.phase.eq("maintenance") & rows["product"].eq(pack_product(self.chemistry))
        eligible = rows.loc[vehicles & (first_fit | replacement) & rows.included & rows.is_linked
                            & ~rows.is_biosphere & rows.amount_per_bundle.gt(0)]
        changes, matched, checks = [], [], []
        for (database, code, quantity), group in eligible.groupby(["inventory_database", "code", "amount_per_bundle"]):
            root = bd.get_node(database=database, code=code)
            purchases = pack_purchases(root, quantity, self.chemistry)
            if not purchases:
                continue
            (market, mass), = purchases
            edits, audit = self.changes(market, mass, self.chemistry)
            matched.append(group[event])
            checks.append({**audit, "database": database, "root_code": code, "root_name": root["name"],
                           "events": len(group), "signed_supplier_changes": len(edits)})
            suppliers = pd.DataFrame([(node["code"], node["name"], node["reference product"],
                                       node["location"], node["unit"], amount)
                                      for node, amount in edits], columns=[*SUPPLIER_FIELDS, "amount_per_bundle"])
            added = group.drop(columns=[*SUPPLIER_FIELDS, "amount_per_bundle"]).merge(suppliers, how="cross")
            added["scheduled_amount"] = added.amount_per_bundle * added.construction_bundles
            added["demand_per_bundle"] = added.amount_per_bundle.astype(str)
            added["demand"] = added.scheduled_amount.astype(str)
            added["inventory_role"] = "vehicle_pack_hardware_change"
            changes.append(added)
        if len(eligible):
            expected = eligible[event].drop_duplicates()
            represented = pd.concat(matched, ignore_index=True) if matched else expected.iloc[:0]
            if represented.duplicated(event).any() or len(represented) != len(expected):
                raise ValueError("Expected exactly one traction pack in every relevant passenger-car event.")
        amendment = pd.concat(changes, ignore_index=True) if changes else rows.iloc[:0].copy()
        return pd.concat([rows, amendment], ignore_index=True), amendment, checks
