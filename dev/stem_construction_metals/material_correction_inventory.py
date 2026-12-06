"""Construct signed, separately versioned SWEET-SURE material corrections."""

from collections import defaultdict
from functools import lru_cache
from math import fsum, isclose
from pathlib import Path
import re
from tempfile import NamedTemporaryFile

import bw2data as bd
from bw2io import ExcelImporter
from openpyxl import load_workbook
import pandas as pd
import yaml

from .component_sensitivity_inventory import RETIREMENT, inputs, linked_retirement
from .material_intensity_audit import ratings
from .score_lifecycle import EVENT, RUN

HERE = Path(__file__).resolve().parent
CONFIG = HERE / "material_corrections.yaml"
OUTPUT = RUN / "material_corrections"
GLIDERS = RUN / "glider_inventories/size_classes"
GLIDER = "glider, passenger car"
LIGHTWEIGHTING = "glider lightweighting"
USED_GLIDER = "used glider, passenger car"
LFP = "battery, Li-ion, LFP, rechargeable"
MODULE_PACKAGING = "battery module packaging, Li-ion"
LEGACY_BOARD = "printed wiring board, mounted mainboard, desktop computer, Pb free"
CAR = r"passenger car, .*|(?:diesel|gasoline)_(?:mild_)?hybrid_(?:mini|small|medium|large)"
BOILER = {"gas_boiler_residential", "biogas_boiler_services", "biogas_boiler_industry",
          "hydrogen_boiler_services", "hydrogen_boiler_industry"}
SIZES = {"mini": "A", "small": "B", "medium": "C", "large": "D"}
METAL_OLD = {"reinforcing steel", "steel, low-alloyed", "steel, low-alloyed, hot rolled",
             "steel, chromium steel 18/8", "steel, chromium steel 18/8, hot rolled", "cast iron",
             "aluminium, cast alloy", "aluminium, wrought alloy", "aluminium alloy, AlLi"}
SERVICE_OLD = {"sheet rolling, steel", "sheet rolling, aluminium",
               "metal working, average for steel product manufacturing",
               "metal working, average for aluminium product manufacturing"}
OLD_SCRAP = {"aluminium scrap, new", "iron scrap, unsorted"}
KG = "kilogram"


def identity(node):
    return (node["name"], node.get("reference product", node.get("product")), node["location"], node["unit"])


def market(product, location="GLO", unit=KG):
    return f"market for {product}", product, location, unit


def source_class(equipment):
    size = next(size for size in SIZES if re.search(rf"\b{size}\b", equipment) or equipment.endswith(f"_{size}"))
    if "battery electric" in equipment:
        return "BEV", "bev", size, "JC" if size == "medium" else SIZES[size]
    if "plugin" in equipment:
        return "PHEV", "gasoline phev", size, SIZES[size]
    if "fuel cell" in equipment:
        return "Other", "bev", size, "JC" if size == "medium" else SIZES[size]
    if "hybrid" in equipment and "mild" not in equipment:
        return "HEV", "petrol", size, SIZES[size]
    return ("Diesel" if "diesel" in equipment else "Petrol"), "petrol", size, SIZES[size]


def material_source(path, config):
    workbook = load_workbook(path, read_only=True, data_only=True)
    records, totals = [], {}
    selected = set(config["components"])
    for sheet in workbook:
        sheet.reset_dimensions()
        rows = iter(sheet.values)
        headers = next(rows)
        family = sheet.title.removeprefix("componentCar")
        for i, row in enumerate(rows, start=2):
            r = dict(zip(headers, row))
            if r["year"] != config["source_year"] or r["segment"] not in {*SIZES.values(), "JC"}:
                continue
            component, segment = r["components"], r["segment"]
            use = component in selected
            sums = totals.setdefault((family, segment), defaultdict(float))
            sums["curb_kg"] = r["weight"]
            if use:
                sums["scope_kg"] += r["weightratio"]
            for grade, fields in config["grades"].items():
                mass = fsum(r.get(field) or 0 for field in fields)
                if use:
                    sums[grade] += mass
                    if component in config["stamped_components"] and grade in {
                        "steel, low-alloyed, hot rolled", "aluminium, wrought alloy"
                    }:
                        sums[f"{grade}: stamped"] += mass
                if mass:
                    records.append((sheet.title, i, segment, component, grade, mass, "selected" if use else "outside glider structure"))
    workbook.close()
    columns = ["sheet", "row", "segment", "component", "grade", "installed_kg", "disposition"]
    with NamedTemporaryFile(mode="w", dir=OUTPUT, delete=False, suffix=".csv", newline="") as stream:
        pd.DataFrame(records, columns=columns).to_csv(stream, index=False)
    Path(stream.name).replace(OUTPUT / "futuram_source_ledger.csv")
    return totals


def workbook_inventory(case):
    importer = ExcelImporter(GLIDERS / f"gliders_{case}.xlsx")
    importer.apply_strategies()
    result = {}
    for record in importer.data:
        own = identity(record)
        production = [ex for ex in record["exchanges"] if ex["type"] == "production"]
        if len(production) != 1 or production[0]["amount"] != 1:
            raise ValueError(f"Expected one unit of workbook reference product for {own}")
        result[own] = [(identity(ex), float(ex["amount"])) for ex in record["exchanges"] if ex["type"] == "technosphere"]
    return result


def expansion(provider, recipes, quantity=1):
    if provider not in recipes:
        yield provider, quantity
        return
    for supplier, amount in recipes[provider]:
        yield from expansion(supplier, recipes, amount * quantity)


@lru_cache(maxsize=None)
def node_for(database, provider):
    name, product, location, unit = provider
    return bd.get_node(database=database, name=name, product=product, location=location, unit=unit)


@lru_cache(maxsize=None)
def coded(database, code):
    return bd.get_node(database=database, code=code)


@lru_cache(maxsize=None)
def reference_direction(node):
    production, = node.production()
    return production.amount


@lru_cache(maxsize=None)
def children(node):
    return tuple(inputs(node))


def markets(node):
    """Consume the homogeneous producers of a market in their recorded shares."""
    producers = [(supplier, share) for supplier, share in children(node)
                 if supplier["reference product"] == node["reference product"]]
    if not producers or not isclose(fsum(q for _, q in producers), 1., rel_tol=1e-6):
        raise ValueError(f"Market product shares differ from one: {node.key}")
    return producers


class Corrections:
    def __init__(self, raw_glider, case):
        self.config = yaml.safe_load(CONFIG.read_text())
        self.ratings = ratings().set_index("stem_variable").basis_per_bundle.to_dict()
        self.recipes = workbook_inventory(case)
        self.futuram = material_source(raw_glider, self.config["glider"])
        self.retirement = yaml.safe_load(RETIREMENT.read_text())
        self.case = case
        self.controls = []

    @lru_cache(maxsize=None)
    def flat_glider(self, equipment):
        ledger = pd.read_csv(RUN / equipment / "source_ledger.tsv", sep="\t")
        ledger.columns = ["stage", "source_flow", "raw_amount", "raw_unit", "factor",
                          "name", "product", "location", "unit", "evidence"]
        original = ledger.loc[ledger.stage.eq("Vehicle") & ledger.source_flow.eq("market for glider, passenger car")]
        mass, = original.raw_amount.to_list()
        legacy = ledger.loc[ledger.stage.eq("market for glider, passenger car")
                            & ledger["product"].isin(METAL_OLD | SERVICE_OLD | OLD_SCRAP | {LEGACY_BOARD})]
        if not legacy["product"].eq(LEGACY_BOARD).any():
            raise ValueError(f"No archived factory PCB for {equipment}")
        return float(mass), legacy.to_dict("records")

    def glider(self, first, database, equipment):
        original = []
        lightweighting = []
        vehicle = None
        for row in first.itertuples(index=False):
            if row.inventory_role in {"remove_embedded_retirement", "transfer_to_service"}:
                continue
            root = coded(database, row.code)
            immediate = [(root, row.amount_per_bundle)]
            if root["name"].startswith("passenger car,"):
                vehicle = root
                immediate += [(provider, row.amount_per_bundle * q) for provider, q in children(root)]
            original.extend((provider, amount, root["name"]) for provider, amount in immediate
                            if provider["reference product"] == GLIDER)
            lightweighting.extend((provider, amount) for provider, amount in immediate
                                  if provider["reference product"].casefold() == LIGHTWEIGHTING)
        if original:
            mass = fsum(q for _, q, _ in original)
        else:
            mass, archived = self.flat_glider(equipment)
        changes = [(node, -amount, "retire legacy glider purchase") for node, amount, _ in original]
        changes.extend((node, -amount, "remove separate glider lightweighting") for node, amount in lightweighting)
        changes.extend((coded(database, row.code), -row.amount_per_bundle,
                        "reverse the original construction retirement transfer")
                       for row in first.itertuples(index=False) if row.inventory_role == "remove_embedded_retirement"
                       and row.product == USED_GLIDER)
        family, electronics, size, segment = source_class(equipment)
        label = f"{'compact' if size == 'medium' and electronics != 'gasoline phev' else size} {electronics}"
        glider = next(key for key in self.recipes if key[0] == f"passenger car glider production, {label}, {self.case}")
        adapter, = [key for key in self.recipes if key[0] == glider[0].replace(" production,", " supply by mass,")]
        base_amount = 0.0
        for provider, amount in expansion(adapter, self.recipes, mass):
            inherited = provider[0] == "glider production, passenger car" or provider[1] in {LEGACY_BOARD, USED_GLIDER}
            if not original and inherited:
                continue
            node = node_for(database, provider)
            if provider[0] == "glider production, passenger car":
                base_amount += amount
            changes.append((node, amount, "size-class glider with automotive electronics"))
        if original:
            base = node_for(database, ("glider production, passenger car", GLIDER, "GLO", KG))
            removed = [(node, -quantity * base_amount, "replace legacy bulk metal, scrap and forming services")
                       for node, quantity in children(base) if node["reference product"] in METAL_OLD | SERVICE_OLD | OLD_SCRAP]
        else:
            removed = []
            for item in archived:
                candidates = first.loc[first.name.eq(item["name"]) & first["product"].eq(item["product"])
                                       & first.unit.eq(item["unit"])]
                exact = candidates.loc[candidates.location.eq(item["location"])]
                available = exact if len(exact) else candidates
                codes = available.code.unique()
                if len(codes) != 1:
                    raise ValueError(f"Archived glider supplier is ambiguous in {equipment}: {item['name']}")
                expected = float(item["raw_amount"]) * float(item["factor"])
                if abs(available.amount_per_bundle.sum()) + 1e-7 < abs(expected):
                    raise ValueError(f"Archived glider source exceeds the first-build exchange in {equipment}: {item['name']}")
                removed.append((coded(database, codes[0]), -expected, "replace archived flattened glider material or desktop PCB"))
        if not any(node["reference product"] == "reinforcing steel" for node, _, _ in removed):
            raise ValueError(f"Could not locate legacy reinforcement for {equipment}")
        changes.extend(removed)
        targets = self.futuram[family, segment]
        scale = 1.
        if vehicle is not None:
            curb = re.search(r"Curb mass \(excl\. driver and cargo\):\s*([\d.]+)\s*kg",
                             vehicle.get("comment", ""), re.I)
            if curb:
                scale = float(curb[1]) / targets["curb_kg"]
        installed = {grade: targets[grade] * scale for grade in self.config["glider"]["grades"]}
        metal_total = fsum(installed.values())
        if not 0 < metal_total < mass:
            raise ValueError(f"Source structural metal exceeds planned glider mass for {equipment}")
        stamps = defaultdict(float)
        for grade, retained in installed.items():
            if not retained:
                continue
            stamped = targets.get(f"{grade}: stamped", 0) * scale
            feed = retained - stamped + stamped / self.config["glider"]["stamped_sheet_yield"]
            changes.append((node_for(database, market(grade)), feed, "FutuRaM installed metal plus documented sheet yield"))
            if stamped:
                service = "metal working, average for aluminium product manufacturing" if grade.startswith("aluminium") else "metal working, average for steel product manufacturing"
                changes.append((node_for(database, market(service)), stamped, "form structural body sheet"))
                scrap = "aluminium scrap, new" if grade.startswith("aluminium") else "iron scrap, unsorted"
                stamps[scrap] += feed - retained
        for scrap, amount in stamps.items():
            node = node_for(database, (f"{scrap}, Recycled Content cut-off", scrap, "GLO", KG))
            if children(node) or list(node.biosphere()):
                raise ValueError(f"Existing scrap handoff is not burden-free: {node.key}")
            changes.append((node, -amount, "record stamping offcuts with zero recovery credit"))
        self.controls.append((equipment, database, "glider used by ledger, kg", mass))
        self.controls.append((equipment, database, "FutuRaM reference curb mass, kg", targets["curb_kg"]))
        self.controls.append((equipment, database, "structural adjustment for vehicle curb mass", scale))
        self.controls.append((equipment, database, "modeled structural steel and aluminium installed, kg", metal_total))
        self.controls.append((equipment, database, "body stamping offcuts, kg", fsum(stamps.values())))
        self.controls.append((equipment, database, "remaining glider mass for all other installed components, kg", mass - metal_total))
        return changes

    def stationary(self, database, equipment, row, capacity):
        root = coded(database, row.code)
        removed = []
        old = set(self.config["battery"]["old_electronics"])
        old_mass = {product: 0.0 for product in old}
        for plant, share in markets(root):
            delivered = row.amount_per_bundle * share
            for node, amount in children(plant):
                if node["reference product"] in old:
                    removed.append((node, -amount * delivered, "remove legacy pack controls and passive electronics"))
                    old_mass[node["reference product"]] += amount * delivered
                if node["reference product"] == MODULE_PACKAGING:
                    for packaging, part in markets(node):
                        for item, demand in children(packaging):
                            if item["reference product"] in old:
                                removed.append((item, -demand * amount * part * delivered,
                                                "remove electronics from otherwise retained module packaging"))
        if len(removed) < 3 or not all(old_mass.values()):
            raise ValueError(f"Stationary electronics inventory changed for {equipment}")
        config = self.config["battery"]
        rack = config["residential_kWh_per_controller"] if equipment == "battery_residential_lfp" else config["central_kWh_per_controller"]
        quantities = {"battery central control and protection unit": capacity / rack,
                      "printed circuit board, battery module control, mounted": capacity / config["module_and_interface_reference_kWh"],
                      "battery auxiliary interface and power conditioning unit": capacity / config["module_and_interface_reference_kWh"]}
        control = node_for(database, (config["control_set"], "battery monitoring and central control system, Li-ion, LFP", "GLO", "unit"))
        additions, mass = [], 0.
        for node, amount in children(control):
            product = node["reference product"]
            if product not in quantities:
                if product != "used Li-ion battery" or not isclose(amount, -6.6428, rel_tol=1e-6):
                    raise ValueError(f"Changed control-set boundary in {database}")
                continue
            sets = quantities.pop(product)
            additions.append((node, sets * amount, "install separated CLIC battery controls"))
            mass += sets * amount * (4.4928 if node["unit"] == "unit" else 1)
        if quantities:
            raise ValueError(f"Unresolved control components: {quantities}")
        self.controls.append((equipment, database, "first-fit nominal capacity, kWh", capacity))
        self.controls.append((equipment, database, "first-fit new controls mass, kg", mass))
        return removed + additions, mass, fsum(old_mass.values())

    def boiler(self, database, equipment, first, capacity):
        old, = [row for row in first.itertuples(index=False)
                if row.inventory_role == "construction_component" and row.product == "gas boiler"]
        old_node = coded(database, old.code)
        rules = [rule for rule in self.retirement[equipment]["linked"] if rule.get("via") != ["chimney production"]]
        offset = list(linked_retirement(database, [(old.code, inputs(old_node), old.amount_per_bundle)], rules))
        changes = [(old_node, -old.amount_per_bundle, "remove legacy oil-boiler manufacturing proxy")]
        for row in offset:
            if row["removed_from_construction_per_bundle"]:
                changes.append((coded(database, row["code"]), row["removed_from_construction_per_bundle"],
                                "reverse the removed boiler-only embedded waste"))
        config = self.config["boiler"]
        mass = config["dry_mass_kg"] * capacity / config["reference_kWth"]
        if not isclose(sum(config["composition"].values()), 1, abs_tol=1e-12):
            raise ValueError("Boiler material share mismatch")
        locations = {"brass": "RoW", "polypropylene, granulate": "RER", "polyurethane, rigid foam": "RER"}
        amounts = {product: mass * share for product, share in config["composition"].items()}
        for product, amount in amounts.items():
            changes.append((node_for(database, market(product, locations.get(product, "GLO"))), amount,
                            "derive first-fit boiler materials from dry mass and EPD shares"))
        for metal, supply in (("steel", "steel, low-alloyed, hot rolled"), ("steel", "steel, chromium steel 18/8, hot rolled"),
                              ("aluminium", "aluminium, cast alloy"), ("copper", "copper, cathode")):
            changes.append((node_for(database, market(f"metal working, average for {metal} product manufacturing")),
                            amounts[supply], "fabrication service, screen based on material mass"))
        self.controls.extend([(equipment, database, "boiler dry mass per original capacity bundle, kg", mass),
                              (equipment, database, "boiler steel per original capacity bundle, kg", mass * .65)])
        return changes, amounts

    def build(self, ledger):
        eligible = ledger.loc[ledger.included & ledger.is_linked]
        grouped = eligible.groupby(["scenario", "stem_variable", "equipment", "installation_year"], sort=False)
        out, covered = [], set()

        def emit(template, items, module):
            event = template.to_dict()
            for node, amount, reason in items:
                if not amount:
                    continue
                if node["database"] != event["design_database"]:
                    raise ValueError(f"Unexpected correction database {node.key}")
                # Ledger demands are positive purchases and negative waste handoffs.
                record = {**event, **dict(zip(("name", "product", "location", "unit"), identity(node), strict=True)),
                          "inventory_database": node["database"], "is_biosphere": False, "biosphere_database": "",
                          "is_linked": True, "included": True, "code": node["code"],
                          "amount_per_bundle": amount, "scheduled_amount": amount * event["construction_bundles"],
                          "demand_per_bundle": str(amount), "inventory_role": "material_correction",
                          "demand": str(amount * event["construction_bundles"]), "module": module, "reason": reason,
                          "supplier_reference_direction": reference_direction(node)}
                out.append(record)

        for (_, variable, equipment, installed), group in grouped:
            first = group.loc[group.phase.eq("construction")]
            if first.empty:
                continue
            database = first.design_database.iloc[0]
            template = first.loc[first.case_id.eq("first_build")].iloc[0]
            if re.fullmatch(CAR, equipment):
                emit(template, self.glider(first, database, equipment), "glider")
            elif equipment in self.config["hydro"]["life"]:
                mass = self.ratings[variable] * self.config["hydro"]["copper_kg_per_kwe"]
                recipe = [(node_for(database, market(product)), mass, "add generator winding copper at source intensity")
                          for product in ("copper, cathode", "wire drawing, copper")]
                emit(template, recipe, "hydro windings")
                service = group.loc[group.phase.eq("maintenance") & group.case_id.eq("hydro_machinery_steel")]
                if len(service) != 1 or service.event_year.iloc[0] != installed + self.config["hydro"]["life"][equipment]:
                    raise ValueError(f"Unexpected hydro generator service timing: {equipment}/{installed}")
                emit(service.iloc[0], recipe, "hydro windings")
                scrap = ("copper scrap, sorted, pressed, Recycled Content cut-off", "copper scrap, sorted, pressed", "GLO", KG)
                node = node_for(database, scrap)
                if list(node.technosphere()) or list(node.biosphere()):
                    raise ValueError("Copper scrap route has physical burdens or potential credit")
                end = group.loc[group.phase.eq("end_of_life")]
                for _, eol in end.sort_values("event_year").groupby("event_year"):
                    emit(eol.iloc[0], [(node, -mass, "record separated winding copper with zero-credit cut-off")], "hydro windings")
            elif re.fullmatch(r"battery_.*_lfp", equipment):
                root, = [row for row in first.itertuples(index=False) if row.product == LFP]
                changes, mass, old_mass = self.stationary(database, equipment, root, self.ratings[variable])
                emit(template, changes, "stationary controls")
                end = group.loc[group.phase.eq("end_of_life") & group["product"].eq("electronics scrap from control units")]
                actual = fsum(end.amount_per_bundle)
                if not isclose(actual, -old_mass, rel_tol=2e-6):
                    raise ValueError(f"Legacy stationary controls retirement does not match the old BMS: {equipment} {actual} vs {-old_mass}")
                provider = coded(database, end.code.iloc[0])
                emit(end.iloc[0], [(provider, -actual - mass, "replace legacy BMS disposal with revised control mass")],
                     "stationary controls")
            elif equipment in BOILER:
                changes, masses = self.boiler(database, equipment, first, self.ratings[variable])
                emit(template, changes, "condensing boiler")
                end = group.loc[group.phase.eq("end_of_life") & group.case_id.eq("asset_retirement")
                                & group.event_year.eq(installed + 21)]
                if end.empty or not end["product"].eq("waste bulk iron, excluding reinforcement").any():
                    raise ValueError(f"Unresolved boiler retirement event for {equipment}/{installed}")
                prior = [(coded(database, row.code), -row.amount_per_bundle, "reverse legacy boiler-only retirement")
                         for row in end.itertuples(index=False) if not row.is_biosphere]
                old_iron = next(node for node, _, _ in prior if node["reference product"] == "waste bulk iron, excluding reinforcement")
                end_changes = [(old_iron, -masses["steel, low-alloyed, hot rolled"] - masses["steel, chromium steel 18/8, hot rolled"],
                                "collect and sort modern boiler ferrous metal")]
                for item, product in (("aluminium scrap, post-consumer", "aluminium, cast alloy"),
                                      ("copper scrap, sorted, pressed", "copper, cathode")):
                    node = node_for(database, (f"{item}, Recycled Content cut-off", item, "GLO", KG))
                    end_changes.append((node, -masses[product], "record separated metal at zero-credit handoff"))
                end_changes.append((node_for(database, market("waste plastic, mixture", "CH")),
                                    -masses["polypropylene, granulate"] - masses["polyurethane, rigid foam"],
                                    "treat removed jacket plastics"))
                end_changes.append((node_for(database, market("electronics scrap from control units")),
                                    -masses["electronics, for control units"], "treat separated boiler control electronics"))
                end_changes.append((node_for(database, market("inert waste, for final disposal", "CH")),
                                    -masses["glass fibre"], "treat the mineral remainder using inert waste proxy"))
                nonferrous = fsum(masses[product] for product in ("aluminium, cast alloy", "copper, cathode", "brass"))
                for vehicle, tkm_per_kg in (("lorry", 0.025769999250769615), ("train", 0.0035600000992417336)):
                    end_changes.append((node_for(database, market(f"transport, freight, {vehicle}", "NEU", "ton kilometer")),
                                        nonferrous * tkm_per_kg, "reuse Swiss nonferrous collection distance proxy"))
                self.controls.append((equipment, database, "brass handoff kg without material credit", masses["brass"]))
                emit(end.iloc[0], prior + end_changes, "condensing boiler")
            else:
                continue
            covered.add((variable, equipment, installed))
        if not out:
            raise ValueError("No correction amendments")
        frame = pd.DataFrame(out)
        if frame[[*EVENT, "module"]].drop_duplicates().empty or not covered:
            raise ValueError("No corrected event groups")
        return frame
