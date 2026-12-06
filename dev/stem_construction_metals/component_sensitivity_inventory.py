"""Make signed first-build demand changes for matched STEM component alternatives."""

from collections import defaultdict
from functools import cached_property
from math import isclose
from pathlib import Path
import re
import sys

import bw2data as bd
import yaml

# The retirement compiler is also used as a standalone script.
HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
from schedule_end_of_life import inputs, linked_retirement

from .score_lifecycle import RUN
from .vehicle_pack_hardware import PackHardware, pack_product, pack_purchases


CONFIG = HERE / "component_sensitivities.yaml"
RETIREMENT = HERE / "end_of_life_mapping.yaml"
CONSTRUCTION = HERE / "construction_mapping.yaml"
BUILD = RUN / "end_of_life/construction_demands.csv"


class Substitutions:
    def __init__(self, build):
        settings = yaml.safe_load(CONFIG.read_text())
        self.cases = settings["cases"]
        self.energy_density = settings["battery_packs"]
        self.build = build.groupby(["database", "equipment"])
        self.retirement = yaml.safe_load(RETIREMENT.read_text())
        self.ratings = yaml.safe_load(CONSTRUCTION.read_text())["equipment"]

    @cached_property
    def pack_hardware(self):
        return PackHardware()

    @staticmethod
    def alternative(database, selector, unit):
        name, location, product = selector
        node = bd.get_node(database=database, name=name, location=location, product=product, unit=unit)
        if node["unit"] != unit:
            raise ValueError(f"Unexpected unit for {node.key}")
        return node

    @staticmethod
    def source_roots(rows):
        roots = [(bd.get_node(database=row.inventory_database, code=row.code), row.amount_per_bundle)
                 for row in rows.itertuples(index=False) if row.inventory_role == "construction_component"]
        if not roots:
            raise ValueError(f"No construction activity for {rows.equipment.iloc[0]}")
        return roots

    def build_change(self, case, rows):
        equipment = rows.equipment.iloc[0]
        database = rows.inventory_database.iloc[0]
        roots = self.source_roots(rows)
        selected = [(root, count) for root, count in roots if "network connection" not in root["name"]]
        (root, count), = selected
        target = self.alternative(database, case["alternate"][equipment], root["unit"])
        links = self.retirement[equipment]["linked"]
        candidate_links = [
            {**link, "products": [case["module_waste"] if p == "used crystalline silicon photovoltaic module" else p
                                   for p in link["products"]]} if "module_waste" in case else link
            for link in links
        ]

        def moved(node, rules):
            components = [(target_node["code"], inputs(target_node), quantity)
                          for base_node, quantity in roots
                          for target_node in [node if base_node.key == root.key else base_node]]
            return list(linked_retirement(database, components, rules))

        baseline_retirement = moved(root, links)
        alternate_retirement = moved(target, candidate_links)
        # The source ledger already removes these quantities. Transfer any change
        # in embedded retirement out of construction along with the new equipment.
        delta = [(root, -count), (target, count)]
        for sign, transfers in ((1, baseline_retirement), (-1, alternate_retirement)):
            for row in transfers:
                amount = row["removed_from_construction_per_bundle"]
                if amount:
                    delta.append((bd.get_node(database=database, code=row["code"]), sign * amount))
        return delta

    def battery_change(self, case, rows):
        original = case["original"]
        purchases = [purchase for root, amount in self.source_roots(rows)
                     for purchase in pack_purchases(root, amount, original)]
        (base, mass), = purchases
        if base["unit"] != "kilogram" or mass <= 0:
            raise ValueError(f"Invalid original pack for {rows.equipment.iloc[0]}")
        new = case["alternate"]
        product = pack_product(new)
        capacity = mass * self.energy_density[original]
        if original == new:
            target, new_mass, delta = base, mass, []
        else:
            target = self.alternative(base["database"], (f"market for {product}", "GLO", product), "kilogram")
            new_mass = capacity / self.energy_density[new]
            delta = [(base, -mass), (target, new_mass)]
        if not isclose(new_mass * self.energy_density[new], capacity, rel_tol=1e-13):
            raise ValueError("Battery swap changed installed storage")
        if re.fullmatch(self.pack_hardware.pattern, rows.equipment.iloc[0]):
            # Reverse the hardware already in the baseline, then add the
            # non-cell inventory for the alternative at the same capacity.
            initial, _ = self.pack_hardware.changes(base, mass, original)
            alternative, _ = self.pack_hardware.changes(target, new_mass, new, case.get("hardware"))
            delta.extend((node, -amount) for node, amount in initial)
            delta.extend(alternative)
        return delta

    def panel_change(self, case, rows):
        (system, count), = self.source_roots(rows)
        panels = [(supplier, amount * count) for supplier, amount in inputs(system)
                  if supplier["reference product"].startswith("photovoltaic panel, single-crystalline silicon, ")]
        if len(panels) != 2 or any(n["unit"] != "square meter" or q <= 0 for n, q in panels):
            raise ValueError(f"Unexpected PV module mix in {system.key}")
        target, = [node for node, _ in panels if node["reference product"].endswith(case["alternate"])]
        return [(node, -quantity) for node, quantity in panels] + [(target, sum(q for _, q in panels))]

    def equipment_change(self, case, rows):
        database = rows.inventory_database.iloc[0]
        reference, alternate = rows.equipment.iloc[0], case["alternate"]
        base_rating, alt_rating = (self.ratings[name] for name in (reference, alternate))
        if base_rating["basis"] != alt_rating["basis"]:
            raise ValueError("Different electrolyser capacity units")
        scale = base_rating["rating"] / alt_rating["rating"]
        if not isclose(alt_rating["rating"] * scale, base_rating["rating"], rel_tol=1e-13):
            raise ValueError("Electrolyser swap changed installed hydrogen output capacity")
        variant = self.build.get_group((database, alternate))
        return [(bd.get_node(database=database, code=row.code), -row.amount_per_bundle)
                for row in rows.itertuples(index=False)] + [
                    (bd.get_node(database=database, code=row.code), scale * row.demand_per_bundle)
                    for row in variant.itertuples(index=False)]

    def changes(self, case, rows):
        change = {
            "construction_activity": self.build_change, "battery": self.battery_change,
            "panel_mix": self.panel_change, "equipment": self.equipment_change,
        }[case["method"]]
        amounts = defaultdict(float)
        nodes = {}
        for node, amount in change(case, rows):
            if node["database"] != rows.inventory_database.iloc[0]:
                raise ValueError(f"Unexpected sensitivity inventory edition for {node.key}")
            nodes[node.key] = node
            amounts[node.key] += amount
        return [(nodes[key], value) for key, value in amounts.items() if value]

    def module_treatment(self, case, rows):
        (root, _), = self.source_roots(rows)
        target = self.alternative(root["database"], case["alternate"][rows.equipment.iloc[0]], root["unit"])
        originals = [(node, amount) for node, amount in inputs(root)
                     if node["reference product"] == "used crystalline silicon photovoltaic module"]
        alternatives = [(node, amount) for node, amount in inputs(target)
                        if node["reference product"] == case["module_waste"]]
        (original, old_mass), = originals
        (alternate, new_mass), = alternatives
        production, = alternate.production()
        if original["unit"] != "kilogram" or alternate["unit"] != "kilogram" or old_mass * new_mass <= 0:
            raise ValueError(f"Different PV module treatment basis in {root.key}")
        if production["amount"] != 1 or any(
            ex["type"] == "substitution" or (ex["type"] == "production" and ex.input.key != alternate.key)
            for ex in alternate.exchanges()
        ):
            raise ValueError(f"PV treatment carries a co-product credit or non-unit reference: {alternate.key}")
        selector = (alternate["name"], alternate["location"], alternate["reference product"])
        return selector, new_mass / old_mass
