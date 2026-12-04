"""Compile a signed construction, service and retirement inventory for STEM cohorts."""

from collections import Counter, defaultdict
from csv import DictReader, DictWriter
from functools import lru_cache
import gzip
import json
from math import fsum, isclose, isfinite
import re

import yaml

from build_maintenance_register import read
from map_construction import HERE, RUN, WINDOW, write_csv
from road_service_timing import RoadServiceTiming


OUTPUT = RUN / "maintenance" / "lifecycle"
RETIREMENT = RUN / "end_of_life"
MAINTENANCE = RUN / "maintenance"
IDENTITY = ("name", "product", "location", "unit", "code", "biosphere_database", "compartment")
COHORT_ID = ("scenario", "stem_variable", "installation_year")
CSV_FIELDS = (*COHORT_ID, "equipment", "event_year", "phase", "case_id", "status", "design_database",
              "inventory_role", *IDENTITY, "physical_quantity", "demand_per_bundle", "demand", "basis")
CCGT_LOCATIONS = {"ccgt": "RER", "ccgt_ccs": "RoW"}
ORC_BASE_ASSET = {"wood_chp_industry": "wood_chp_industry", "wood_chp_district": "wood_chp_district",
                  "wood_chp_ccs": "wood_chp_district"}
ALLOY = {"nickel, class 1", "chromium", "cobalt"}
NON_TECHNOSPHERE = {"direct_emission", "material_handoff", "physical_handoff", "scrap_at_cutoff"}


def key(row, fields=COHORT_ID):
    return tuple(row[field] for field in fields)


def group(rows, fields):
    result = defaultdict(list)
    for row in rows:
        result[key(row, fields)].append(row)
    return result


def provider(row):
    if "activity" in row:
        return {**row, "name": row["activity"], "product": row["reference_product"]}
    return row


def ccgt_part(row):
    return set(row["material_basis_products"].split("; ")) in (ALLOY, {"ceramic tile"})


def event(cohort, phase, case, year, database, row, role, status, amount=None, basis=""):
    bundles = float(cohort["construction_bundles"])
    # A physical handoff or direct biosphere line is not a technosphere demand.
    linked_demand = amount if role not in NON_TECHNOSPHERE else None
    return {**{field: cohort[field] for field in (*COHORT_ID, "equipment")},
            "event_year": year, "phase": phase, "case_id": case, "status": status,
            "design_database": database, "inventory_role": role,
            **{field: row.get(field, "") for field in IDENTITY},
            "physical_quantity": abs(amount) * bundles if amount is not None else "",
            "demand_per_bundle": amount if amount is not None else "",
            "demand": linked_demand * bundles if linked_demand is not None else "", "basis": basis}


def intervals(use, life):
    """Accept deliberate year counts, allowing a prorated share with no assigned date."""
    if "interval" in use:
        return {age: 1 for age in range(use["interval"], life, use["interval"])}
    result = use.get("events", {})
    if any(not 0 < age < life for age in result):
        raise ValueError(f"Maintenance age outside service lifetime: {use} / {life}")
    return result


class Schedule:
    def __init__(self):
        self.rules = yaml.safe_load((HERE / "lifecycle_timing.yaml").read_text())
        self.cohorts = {key(row): row for row in read(RETIREMENT / "retirement_cohorts.csv")}
        self.assets = {row["equipment"] for row in self.cohorts.values()}
        self.editions = defaultdict(list)
        config = json.loads((RUN / "brightway/databases.json").read_text())
        for entry in config["databases"]:
            if WINDOW[0] <= entry["year"] <= WINDOW[1]:
                self.editions[entry["scenario"]].append((entry["year"], entry["database"]))
        def load(name, fields=("equipment", "database"), folder=MAINTENANCE / "reconciled"):
            return group(read(folder / f"{name}.csv"), fields)
        self.build = load("first_build_demands")
        self.transfers = load("transferred_service_demands")
        self.archive = load("already_excluded_service_purchases")
        self.operating_replacements = load("operating_replacement_demands")
        self.operating_exclusions = load("operating_infrastructure_exclusions")
        self.adjustments = load("construction_biosphere_adjustments", folder=RETIREMENT)
        self.recipes = load("retirement_recipes", folder=RETIREMENT)
        self.stack_fits = load("stationary_stack_fits", COHORT_ID, MAINTENANCE)
        self.cases = load("cases", ("equipment",), MAINTENANCE)
        self.procurement = load("procurement_inventories", ("equipment", "database", "case_id"), MAINTENANCE)
        self.road_service = load("road_service_inventories", ("equipment", "database"), MAINTENANCE)
        self.road_tanks = load("road_tank_inventories", ("equipment", "database"), MAINTENANCE)
        self.road_timing = RoadServiceTiming()
        self.ccgt = load("ccgt_embedded_parts", ("database", "plant_location"), MAINTENANCE / "gap_research")
        self.audit = {key(row, ("database", "candidate_role")): provider(row)
                      for row in read(MAINTENANCE / "gap_research/verified_providers.csv")
                      if not row["candidate_role"].startswith("Existing ")}
        self.oil = {row["database"]: row for row in read(MAINTENANCE / "gap_research/wind_existing_lubrication.csv")}
        self.orc_oil = load("orc_existing_lubrication", folder=MAINTENANCE / "gap_research")
        self.heat_pump_consumables = load("industrial_heat_pump_consumables", folder=MAINTENANCE / "gap_research")
        self.duty = load("stem_duty", ("scenario", "technology"), MAINTENANCE / "gap_research")
        self.coverage = {row["equipment"]: row for row in read(MAINTENANCE / "asset_review.csv")}
        self.expected_old_retirement = Counter()
        self.triggers = Counter()
        self.calendar_assumptions = Counter()
        self.duty_screens = []

    @lru_cache(maxsize=None)
    def database(self, scenario, year):
        return max(item for item in self.editions[scenario] if item[0] <= year)[1]

    @lru_cache(maxsize=None)
    def usage(self, scenario, label, year):
        points = sorted(self.duty[scenario, label], key=lambda row: int(row["year"]))
        if not points:
            raise ValueError(f"No STEM duty for {scenario}/{label}")
        lower = max((row for row in points if int(row["year"]) <= year), key=lambda row: int(row["year"]))
        upper = next((row for row in points if int(row["year"]) >= year), lower)
        span = int(upper["year"]) - int(lower["year"])
        weight = (year - int(lower["year"])) / span if span else 0
        output, capacity = [(1 - weight) * float(lower[field]) + weight * float(upper[field])
                            for field in ("generation_pj", "capacity_gwe")]
        if output < 0 and not isclose(output, 0, abs_tol=1e-12):
            raise ValueError(f"Negative duty for {scenario}/{label}/{year}")
        if capacity < 0.001:
            return 0
        duration = float(lower["duration_hours_assumed"] or 1)
        return max(output, 0) * (1_000_000 / 3_600) / capacity / duration

    def schedule_bundled(self, cohort, rows, spec, age0, life):
        for row in rows:
            case = row["case_id"]
            rule = spec[case]
            equipment = cohort["equipment"]
            rule = rule.get("by_equipment", {}).get(equipment, rule)
            if re.fullmatch(rule.get("scheduled_equipment", ""), equipment):
                rule = rule["scheduled"]
            ages = intervals(rule, life)
            timing_basis = rule.get("basis", "")
            if rule.get("distance_weighted"):
                ages, distance_basis = self.road_timing.weights(cohort, age0, ages)
                timing_basis = f"{timing_basis} {distance_basis}"
            undated = rule.get("undated_weight", 1 if not ages else 0)
            total = fsum(ages.values()) + undated
            original = float(row["demand_per_bundle"])
            allocation = []
            for age, fraction in [*ages.items(), ("", undated)]:
                if not fraction:
                    continue
                quantity = original * fraction / total
                allocation.append(quantity)
                # Keep the installation edition for transfers of the exact bundled source coefficient.
                yield event(cohort, "maintenance", case, age0 + age if age != "" else "",
                            row["database"], row, row["role"], "modeled" if age != "" else "undated",
                            quantity, " ".join(filter(None, (row["evidence"], timing_basis))).strip())
            if not isclose(fsum(allocation), original, rel_tol=1e-12, abs_tol=1e-13):
                raise ValueError(f"Bundled inventory mismatch for {cohort['equipment']}/{case}")

    def procurement_events(self, cohort, age0, life):
        equipment = cohort["equipment"]
        scenario = cohort["scenario"]
        for case in self.cases[equipment,]:
            identifier = case["case_id"]
            rule = self.rules["procurement"].get(identifier)
            if not rule:
                continue
            if "by_vehicle" in rule:
                family = "lorry" if "lorry" in equipment else "bus"
                rule = {**rule, "interval": rule["by_vehicle"][family]}
            for age in range(1, life):
                database = self.database(scenario, age0 + age)
                rows = self.procurement[equipment, database, identifier]
                if not rows:
                    raise ValueError(f"No procurement inventory for {equipment}/{identifier}")
                for row in rows:
                    timing = rule
                    if "with_label" in rule:
                        timing, = [r for label, r in rule["with_label"].items() if re.fullmatch(label, row["ledger_label"])]
                    if age not in intervals(timing, life):
                        continue
                    amount_field = "original_quantity_per_bundle" if rule.get("use_original_quantity") else "amount_per_event_per_bundle"
                    amount = float(row[amount_field])
                    yield event(cohort, "maintenance", identifier, age0 + age, database, provider(row),
                                "part_purchase", rule.get("status", "modeled"), amount, case["frequency_basis"])
                    if rule.get("retire_replaced_link"):
                        treatment, = [recipe for recipe in self.recipes[equipment, database]
                                      if recipe["source_parent_code"] == row["code"]
                                      and isclose(float(recipe["source_parent_quantity_per_bundle"]), amount)]
                        embedded = float(treatment["removed_from_construction_per_bundle"])
                        if embedded >= 0 or not isclose(embedded, float(treatment["retirement_demand_per_bundle"])):
                            raise ValueError(f"Wrong linked retirement offset for {equipment}/{identifier}")
                        yield event(cohort, "maintenance", identifier, age0 + age, database, treatment,
                                    "cancel_embedded_retirement", rule["status"], -embedded,
                                    "Cancel disposal inside the replacement supplier. Treatment is booked for the removed pack and the final installed pack.")
                        yield event(cohort, "end_of_life", f"{identifier}_discard", age0 + age + 1, database, treatment,
                                    treatment["inventory_role"], rule["status"], embedded,
                                    "Treat the replaced pack and keep the final vehicle's own pack inventory at retirement.")
                    if identifier == "large_sofc_stack":
                        # The first and replacement stack use the same manufacturing process.
                        # Its ceramics disposal already has separate spent-stack events.
                        treatment, = [
                            recipe for recipe in self.recipes[equipment, database]
                            if recipe["source_parent_code"] == row["code"]
                            and float(recipe["removed_from_construction_per_bundle"])
                        ]
                        removal = -float(treatment["removed_from_construction_per_bundle"])
                        yield event(cohort, "maintenance", identifier, age0 + age, database, treatment,
                                    "cancel_embedded_retirement", "modeled", amount * removal,
                                    "The manufacturing inventory's linked spent stack ceramics are scheduled separately.")
        stack = self.rules["stationary_stacks"].get(equipment)
        for fit in self.stack_fits[key(cohort)]:
            year = int(fit["fit_year"])
            rows = self.procurement[equipment, fit["design_database"], stack]
            if not stack or not rows or not age0 < year < int(cohort["retirement_year"]):
                raise ValueError(f"Invalid stationary fuel cell procurement fit: {fit}")
            for row in rows:
                yield event(cohort, "maintenance", stack, year, fit["design_database"], provider(row),
                            "stack_manufacture", "modeled", float(row["amount_per_event_per_bundle"]),
                            "Existing STEM operating-hour fit schedule.")

    def ccgt_events(self, cohort, age0, life, database, label):
        equipment = cohort["equipment"]
        rules = self.rules["research"]["ccgt"]
        factor = rules["hours_per_event"] / rules["source_hours"]
        rows = self.ccgt[database, CCGT_LOCATIONS[equipment]]
        if len(rows) != 4 or not isclose(fsum(float(row["quantity_per_plant"]) for row in rows), 12196):
            raise ValueError(f"CCGT source coefficient no longer agrees in {database}")
        consumers = []
        for row in rows:
            link = {field: row["purchased_" + field] for field in ("product", "location", "unit", "code")}
            link["name"] = row["purchased_activity"]
            quantity = float(row["quantity_per_plant"])
            yield event(cohort, "construction", "ccgt_remove_bundled_hot_section", age0, database, link,
                        "transfer_to_service", "modeled", -quantity, "Lifetime maintenance in ecoinvent report 6-V.")
            consumers.append((link, quantity))
        recipes = [row for row in self.recipes[equipment, database] if ccgt_part(row)]
        if len(recipes) != 4:
            raise ValueError(f"Expected four CCGT hot-section treatment rows in {database}/{equipment}")
        cumulative = 0
        dates = []
        for year in range(age0 + 1, age0 + life):
            cumulative += self.usage(cohort["scenario"], label, year)
            while cumulative >= rules["hours_per_event"]:
                dates.append(year)
                cumulative -= rules["hours_per_event"]
        # Preserve the source coefficient on reclassification. Use its dated shares in the cohort schedule.
        self.calendar_assumptions["ccgt_with_no_threshold_crossing"] += not dates
        self.triggers["ccgt_hot_section"] += len(dates)
        for year in dates:
            for link, source_quantity in consumers:
                yield event(cohort, "maintenance", "ccgt_hot_section", year, database, link,
                            "part_purchase", "modeled", source_quantity * factor,
                            "25,000 equivalent full-load hours proxy. Uses source Ni/Cr/Co and shield inputs.")
        for year in [*(year + 1 for year in dates), int(cohort["retirement_year"])]:
            for recipe in recipes:
                quantity = float(recipe["retirement_demand_per_bundle"])
                yield event(cohort, "end_of_life", "ccgt_hot_section_spent_parts", year, database, recipe,
                            recipe["inventory_role"], "modeled", quantity * factor,
                            "One source-equivalent spent hot-section set. Final installed first-set manufacturing is unquantified. No recovery credit.")
        for recipe in recipes:
            identity = (*key(cohort), *(recipe.get(field, "") for field in IDENTITY), recipe["inventory_role"])
            self.expected_old_retirement[identity] += 1

    def extra_battery_events(self, cohort, age0, life, label):
        research = self.rules["research"]["battery"]
        first = research["depth_of_discharge"]
        secondary = research["augmentation_dod"]
        trigger = research["first_trigger_cycles"] * first
        fraction = (first - secondary) / secondary
        duties = {year: self.usage(cohort["scenario"], label, year) for year in range(age0 + 1, age0 + life)}
        cumulative = 0
        augmentation = None
        for year, duty in duties.items():
            cumulative += duty
            if cumulative >= trigger:
                augmentation = year
                break
        if augmentation is None:
            return
        equipment = cohort["equipment"]
        service = [(augmentation, fraction, "lfp_first_augmentation", "additional_pack", int(cohort["retirement_year"]),
                    "PNNL first augmentation after 1,920 nominal cycles. Additional one-third capacity stays installed.")]
        new_limit = research["replacement_block_cycles"] * secondary
        # Share post-augmentation discharge by rated energy. Both modules then accrue
        # the same equivalent full cycles relative to their own nameplate capacities.
        for share, block, limit in ((1, "original", research["aged_block_remaining_cycles"] * secondary),
                                    (fraction, "supplemental", new_limit)):
            elapsed = 0
            for year in range(augmentation, age0 + life):
                elapsed += (cumulative - trigger if year == augmentation else duties[year]) / (1 + fraction)
                while elapsed >= limit:
                    service.append((year, share, f"lfp_{block}_pack_swap", "replacement_pack", year + 1,
                                    "PNNL block replacement threshold. Remove one spent block and install the same capacity."))
                    elapsed -= limit
                    limit = new_limit
        for year, share, case, role, waste_year, basis in service:
            self.triggers[case] += 1
            database = self.database(cohort["scenario"], year)
            supplier = self.audit[database, "approved LFP pack proxy"]
            initial, = [row for row in self.build[equipment, database] if row["code"] == supplier["code"] and
                        row["role"] == "construction_component"]
            yield event(cohort, "maintenance", case, year, database, supplier, role, "sensitivity",
                        float(initial["demand_per_bundle"]) * share, basis)
            treatment = "lfp_augmented_pack_retirement" if role == "additional_pack" else f"{case}_discard"
            for recipe in self.recipes[equipment, database]:
                if recipe["component_lifetime_years"] or recipe["replacement_lifetime_years"] or recipe["stationary_stack_retirement"] == "True":
                    raise ValueError(f"Battery block treatment needs component-specific scheduling for {equipment}")
                yield event(cohort, "end_of_life", treatment, waste_year, database, recipe, recipe["inventory_role"],
                            "sensitivity", float(recipe["retirement_demand_per_bundle"]) * share,
                            "Existing pack treatment scaled to the removed capacity, with no recycling credits.")

    def wind_events(self, cohort, age0, life, database):
        source = self.oil[database]
        oil = float(source["source_kg_oil_per_turbine"]) / life
        for age in range(1, life + 1):
            year = age0 + age
            market = self.database(cohort["scenario"], year)
            for purpose, amount, when, phase, role in (
                ("wind lubricant proxy", oil, year, "maintenance", "lubricant_purchase"),
                ("existing Swiss spent-oil route", -oil, year + 1, "end_of_life", "treatment"),
            ):
                yield event(cohort, phase, "wind_lubrication", when, market, self.audit[market, purpose], role,
                            "modeled", amount, "Annual source-equivalent oil and paired operating exclusions.")
            if age == life:
                continue
            for part, rule in self.rules["research"]["wind"].items():
                fraction = intervals(rule, life).get(age, 0) * rule.get("expected_share", 1)
                if not fraction:
                    continue
                for purpose, quantity in rule["inputs"]:
                    amount = quantity * fraction
                    yield event(cohort, "maintenance", f"wind_{part}", year, market, self.audit[market, purpose],
                                "replacement_material", "sensitivity", amount, rule["basis"])
                    material = self.audit[market, purpose]
                    handoff = {**material, "name": f"{part.capitalize()} {material['product']} scrap handoff", "code": "",
                               "product": f"{material['product']} scrap"}
                    yield event(cohort, "end_of_life", f"wind_{part}_discard", year + 1, market, handoff,
                                "physical_handoff", "sensitivity", -amount,
                                "Incoming and outgoing expected mass balance. Treatment beyond handoff and credits are excluded.")

    def orc_oil_events(self, cohort, start, life, database):
        base = ORC_BASE_ASSET[cohort["equipment"]]
        electricity, = [row for row in self.orc_oil[base, database] if row["operation_unit"] == "kilowatt hour"]
        yearly = float(electricity["source_kg_oil_per_plant"]) / life
        for age in range(1, life + 1):
            year = start + age
            market = self.database(cohort["scenario"], year)
            yield event(cohort, "maintenance", "orc_chp_lubrication", year, market,
                        self.audit[market, "wind lubricant proxy"], "lubricant_purchase", "modeled", yearly,
                        "The paired Swiss CHP heat and electricity inventories share one source lifetime oil budget.")
            yield event(cohort, "end_of_life", "orc_chp_lubrication", year + 1, market,
                        self.audit[market, "existing Swiss spent-oil route"], "treatment", "modeled", -yearly,
                        "The same existing Swiss oil treatment in the annual cohort accounting.")

    def industrial_heat_pump_events(self, cohort, start, life, database):
        equipment = cohort["equipment"]
        consumables = {row["role"]: row for row in self.heat_pump_consumables[equipment, database]}
        if life != 15 or set(consumables) != {"refrigerant_purchase", "direct_emission", "lubricant_purchase"}:
            raise ValueError(f"Review source lifetime and service for the industrial heat pump in {database}")
        source = "Zeilerbauer et al. (2023), §3.2.2: 65 kg first fill and 1% operating loss with annual refill."
        initial = consumables["refrigerant_purchase"]
        yield event(cohort, "construction", "industrial_heat_pump_first_fill", start, database, initial,
                    "refrigerant_purchase", "modeled", 65, source)
        oil = consumables["lubricant_purchase"]
        oil_amount = float(oil["amount"])
        yield event(cohort, "construction", "industrial_heat_pump_lifetime_oil", start, database, oil,
                    "transfer_to_service", "sensitivity", -oil_amount,
                    "Reallocate the full CLIC lifetime oil allowance. Its assumed continuous consumption does not identify a drain volume.")
        for age in range(1, life + 1):
            year = start + age
            market = self.database(cohort["scenario"], year)
            for row in self.heat_pump_consumables[equipment, market]:
                role = row["role"]
                if role == "lubricant_purchase":
                    # Use the same provider edition as the offset to preserve the source vector.
                    yield event(cohort, "maintenance", "industrial_heat_pump_lifetime_oil", year, database, oil,
                                role, "sensitivity", oil_amount / life,
                                "Annual allocation of CLIC lifetime consumed oil, with no separately quantified drain or waste treatment.")
                else:
                    yield event(cohort, "maintenance", "industrial_heat_pump_refill", year, market, row,
                                role, "modeled", 0.65, source)

    def source_operation_service(self, cohort, start, life, database, rule):
        rows = self.operating_exclusions[cohort["equipment"], database]
        service = [row for row in rows if row["linked_component"] == rule["provider"]]
        by_operation = {row["operation_code"]: row for row in rows if row["linked_component"] == "system"}
        ratios = [float(row["existing_infrastructure_per_output"]) /
                  float(by_operation[row["operation_code"]]["existing_infrastructure_per_output"]) for row in service]
        if not ratios or not isclose(ratios[0], rule["events"], abs_tol=0.01) or any(
                not isclose(ratios[0], value, rel_tol=1e-6) for value in ratios):
            raise ValueError(f"Cannot reconcile the linked operation maintenance in {key(cohort)}")
        if len({row["code"] for row in service}) != 1 or life != rule["events"] + 1:
            raise ValueError(f"Unexpected service provider or age coverage in {key(cohort)}")
        for age in range(1, life):
            yield event(cohort, "maintenance", rule["case"], start + age, database, service[0],
                        "maintenance_purchase", "modeled", ratios[0] / rule["events"], rule["basis"])

    def field_part_events(self, cohort, start, life):
        equipment, design_db = key(cohort, ("equipment", "design_database"))
        retirement = int(cohort["retirement_year"])
        for rule in self.rules["field_parts"]:
            if not re.fullmatch(rule["equipment"], equipment):
                continue
            dates = intervals(rule, life + 1) if "interval" in rule else intervals(rule, life)
            multiplier = rule.get("multipliers", {}).get(equipment, 1)
            case, basis = rule["id"], rule["basis"]
            treatments = rule.get("treatments", [])
            transferred_waste = []
            if rule.get("reallocate_bundled_steel"):
                (purpose, per_event), = rule["inputs"]
                total = fsum(dates.values()) * per_event
                provider_row = self.audit[design_db, purpose]
                transferred_waste = [row for row in self.recipes[equipment, design_db]
                                     if isclose(float(row["retirement_demand_per_bundle"]), -2800000)
                                     and row["inventory_role"] in ("treatment", "scrap_at_cutoff")]
                if life != 40 or len(transferred_waste) != 2:
                    raise ValueError(f"Unresolved pooled stock and waste split for {equipment}/{design_db}")
                yield event(cohort, "construction", case, start, design_db, provider_row,
                            "transfer_to_service", "sensitivity", -total, basis)
                for row in transferred_waste:
                    role = row["inventory_role"]
                    yield event(cohort, "end_of_life", f"{case}_retirement_offset", retirement,
                                design_db, row, role, "sensitivity", total,
                                "Move the earlier grate discards out of the original pooled steel retirement amount.")
            for age, weight in dates.items():
                year = start + age
                database = design_db if transferred_waste else self.database(cohort["scenario"], year)
                factor = multiplier * weight
                for purpose, quantity in rule["inputs"]:
                    part = self.audit[database, purpose]
                    yield event(cohort, "maintenance", case, year, database, part, "replacement_material",
                                "sensitivity", factor * quantity, basis)
                    if not (treatments or transferred_waste):
                        handoff = {**part, "name": f"Spent {part['product']} in compressor", "code": ""}
                        yield event(cohort, "end_of_life", f"{case}_discard", year + 1, database, handoff,
                                    "physical_handoff", "sensitivity", -factor * quantity,
                                    "Mass handoff for the removed part. Use zero recovered-material credit.")
                for purpose, quantity in treatments:
                    yield event(cohort, "end_of_life", f"{case}_discard", year + 1, database,
                                self.audit[database, purpose], "treatment", "sensitivity", factor * quantity, basis)
                if transferred_waste:
                    for row in transferred_waste:
                        yield event(cohort, "end_of_life", f"{case}_discard", year + 1, database, row,
                                    row["inventory_role"], "sensitivity", -factor * per_event, basis)

    def cohort_rows(self, cohort):
        equipment, database = key(cohort, ("equipment", "design_database"))
        life = int(cohort["lifetime_years"])
        age0 = int(cohort["installation_year"])
        if age0 + life + 1 != int(cohort["retirement_year"]):
            raise ValueError(f"Unexpected retirement year for {key(cohort)}")
        for row in self.build[equipment, database]:
            yield event(cohort, "construction", row["case_id"] or "first_build", age0, database, row, row["role"],
                        "modeled", float(row["demand_per_bundle"]), row["evidence"])
        for row in self.adjustments[equipment, database]:
            yield event(cohort, "construction", "first_build_biosphere_offset", age0, database, row,
                        "direct_emission", "modeled", float(row["demand_per_bundle"]), "Existing signed biosphere correction.")
        yield from self.schedule_bundled(cohort, self.transfers[equipment, database], self.rules["transferred"], age0, life)
        archival = [row for row in self.archive[equipment, database] if row["case_id"] in self.rules["archived"]]
        yield from self.schedule_bundled(cohort, archival, self.rules["archived"], age0, life)
        for row in self.operating_replacements[equipment, database]:
            ages = [int(value) for value in row["service_age_years"].split(",")]
            for age in ages:
                yield event(cohort, "maintenance", row["case_id"], age0 + age, database, row, row["role"],
                            "modeled", float(row["demand_per_bundle"]) / len(ages), row["evidence"])
        for row in self.road_service[equipment, database]:
            weights, basis = self.road_timing.weights(cohort, age0, range(1, life + 1))
            total = fsum(weights.values())
            for age, weight in weights.items():
                yield event(cohort, "maintenance", "routine_road_service", age0 + age, database, row,
                            "maintenance_purchase", "modeled", float(row["lifetime_amount"]) * weight / total,
                            f"{row['basis']} {basis}Source: {row['source']}.")
        for tank in self.road_tanks[equipment, database]:
            # The approved first-fit vessel treatment uses the 15-year certificate limit.
            # The vehicle remains in service and needs a like-for-like vessel for its last years.
            retired = [row for row in self.recipes[equipment, database] if row["component_lifetime_years"] == "15"]
            vessel_collection = [row for row in retired if row["material_basis_products"] == tank["product"]]
            if not retired or any(not isclose(float(row["material_basis_quantity_per_bundle"]), float(tank["amount"]))
                                  for row in vessel_collection) or not vessel_collection or life != 17:
                raise ValueError(f"Unexpected first-fit vessel retirement basis for {equipment}/{database}")
            yield event(cohort, "maintenance", "road_dry_vessel", age0 + 15, database, tank,
                        "part_purchase", "modeled", float(tank["amount"]),
                        "Replace the first-fit dry vessel at its 15-year retirement limit using the identical CLIC purchase.")
            for row in retired:
                yield event(cohort, "end_of_life", "road_dry_vessel_final", int(cohort["retirement_year"]), database,
                            row, row["inventory_role"], "modeled", float(row["retirement_demand_per_bundle"]),
                            "One like-for-like vessel at vehicle retirement. The earlier event treats only the first vessel.")
        yield from self.procurement_events(cohort, age0, life)
        yield from self.field_part_events(cohort, age0, life)
        if rule := self.rules["research"]["operational_service"].get(equipment):
            yield from self.source_operation_service(cohort, age0, life, database, rule)
        for plan in self.rules["plans"]:
            if not re.fullmatch(plan["equipment"], equipment):
                continue
            timed = intervals(plan, life)
            for age in timed or [""]:
                yield event(cohort, "maintenance", plan["id"], age0 + age if age != "" else "", database,
                            {"name": plan["title"]}, "unlinked_service", "planned_only", basis=plan["note"])
        label = cohort["stem_variable"].rsplit("|", 1)[-1]
        if equipment in CCGT_LOCATIONS:
            yield from self.ccgt_events(cohort, age0, life, database, label)
        elif equipment == "ocgt":
            threshold = self.rules["research"]["ocgt"]["early_inspection_hours"]
            use = fsum(self.usage(cohort["scenario"], label, year) for year in range(age0 + 1, age0 + life + 1))
            self.duty_screens.append({**dict(zip(COHORT_ID, key(cohort), strict=True)), "equipment": equipment,
                                      "proxy_hours": use, "inspection_analogue_hours": threshold,
                                      "proxy_crossed": use >= threshold})
            yield event(cohort, "maintenance", "ocgt_duty_screen", "", database,
                        {"name": "Open-cycle gas turbine hot-gas-path inspection and stator service"},
                        "unlinked_service", "planned_only", basis=f"STEM gives {use:,.0f} lifetime equivalent full-load "
                        f"hours against the SGT-400 analogue's {threshold:,.0f} running-hour interval. Starts and "
                        "actual running hours are unknown, and an inspection does not imply a stator purchase.")
        elif equipment.startswith("battery_") and equipment.endswith("_lfp"):
            yield from self.extra_battery_events(cohort, age0, life, label)
        elif equipment == "wind":
            yield from self.wind_events(cohort, age0, life, database)
        elif equipment in ORC_BASE_ASSET:
            yield from self.orc_oil_events(cohort, age0, life, database)
        elif self.heat_pump_consumables[equipment, database]:
            yield from self.industrial_heat_pump_events(cohort, age0, life, database)

    def existing_retirement(self):
        with (RETIREMENT / "scheduled_retirement_demands.csv").open(newline="", encoding="utf-8") as stream:
            for row in DictReader(stream):
                cohort = self.cohorts[key(row)]
                when = int(row["retirement_year"])
                role = row["inventory_role"]
                bundles = float(cohort["construction_bundles"])
                if row["demand"]:
                    signed = float(row["demand"]) / bundles
                else:
                    direction = 1 if role == "direct_emission" else -1
                    signed = direction * float(row["physical_quantity"]) / bundles
                if cohort["equipment"] in CCGT_LOCATIONS and when == int(cohort["retirement_year"]):
                    identity = (*key(cohort), *(row[field] for field in IDENTITY), role)
                    if self.expected_old_retirement[identity] and any(
                        ccgt_part(recipe) and key(recipe, IDENTITY) == key(row, IDENTITY)
                        and isclose(abs(float(recipe["retirement_demand_per_bundle"])), abs(signed), rel_tol=1e-12)
                        for recipe in self.recipes[cohort["equipment"], row["design_database"]]
                    ):
                        self.expected_old_retirement[identity] -= 1
                        continue
                case = "asset_retirement" if when == int(cohort["retirement_year"]) else "component_retirement"
                yield event(cohort, "end_of_life", case, when, row["design_database"], row, role, "modeled", signed,
                            "Existing cohort and component retirement schedule.")
        if any(self.expected_old_retirement.values()):
            raise ValueError("Original CCGT part retirement was not removed exactly once for every cohort")

    def operating_oil_exclusions(self):
        for database, row in self.oil.items():
            for supplier, amount in (("wind lubricant proxy", -float(row["oil_kg_per_kwh"])),
                                     ("existing Swiss spent-oil route", -float(row["oil_waste_signed_kg_per_kwh"]))):
                linked = self.audit[database, supplier]
                yield {"database": database, "operation_name": row["operation"], "operation_code": row["operation_code"],
                       "operation_unit": row["operation_unit"], **{field: linked.get(field, "") for field in IDENTITY},
                       "amount_to_add_as_signed_demand_per_output": amount,
                       "scope": "Apply to output from cohorts already assigned annual wind lubrication only."}

    def operating_orc_oil_exclusions(self):
        for (equipment, database), rows in self.orc_oil.items():
            for row in rows:
                for supplier, field in (("wind lubricant proxy", "oil_kg_per_output"),
                                        ("existing Swiss spent-oil route", "waste_oil_signed_kg_per_output")):
                    linked = self.audit[database, supplier]
                    yield {"equipment": equipment, "database": database, "operation_name": row["operation"],
                           "operation_product": row["product"], "operation_code": row["operation_code"],
                           "operation_unit": row["operation_unit"], **{field: linked.get(field, "") for field in IDENTITY},
                           "amount_to_add_as_signed_demand_per_output": -float(row[field]),
                           "scope": "Apply to this activity's attributed output from cohorts assigned annual ORC oil. For CCS apply at the linked base process only."}

    def operating_industrial_heat_pump_exclusions(self):
        for rows in self.heat_pump_consumables.values():
            for row in rows:
                if row["role"] == "lubricant_purchase":
                    continue
                yield {**row, "amount_to_add_as_signed_demand_per_output": -float(row["amount"]),
                       "scope": "Remove the existing lifetime R134a purchase and leakage per MJ only for output attributed to the cohort's first fill and annual refill inventory."}


def main():
    schedule = Schedule()
    OUTPUT.mkdir(exist_ok=True)
    path = OUTPUT / "lifecycle_demands.csv.gz"
    pending = path.with_suffix(".tmp")
    counts = Counter()
    dated_assets = set()
    cohorts_with_build = set()
    representatives = {}
    try:
        with gzip.open(pending, "wt", encoding="utf-8", newline="") as stream:
            writer = DictWriter(stream, fieldnames=CSV_FIELDS, lineterminator="\n")
            writer.writeheader()
            def write(row):
                if row["demand"] != "" and not isfinite(row["demand"]):
                    raise ValueError(f"Nonfinite lifecycle demand: {row}")
                counts[row["phase"], row["status"]] += 1
                if row["phase"] == "construction":
                    cohorts_with_build.add(key(row))
                if row["phase"] == "maintenance" and row["event_year"] and row["status"] == "modeled":
                    dated_assets.add(row["equipment"])
                writer.writerow(row)
            for cohort in schedule.cohorts.values():
                research_trigger = 0
                for row in schedule.cohort_rows(cohort):
                    if row["case_id"] in ("ccgt_hot_section", "lfp_first_augmentation"):
                        research_trigger = max(research_trigger, 1)
                    elif row["case_id"] == "lfp_original_pack_swap":
                        research_trigger = 2
                    write(row)
                priority = (research_trigger, float(cohort["construction_bundles"]))
                asset = cohort["equipment"]
                if asset not in representatives or priority > representatives[asset][0]:
                    representatives[asset] = priority, cohort
            for row in schedule.existing_retirement():
                write(row)
        if cohorts_with_build != schedule.cohorts.keys():
            raise ValueError("Missing construction rows for an approved installation cohort")
        pending.replace(path)
    finally:
        pending.unlink(missing_ok=True)
    write_csv(OUTPUT / "wind_operating_exclusions.csv", list(schedule.operating_oil_exclusions()))
    write_csv(OUTPUT / "orc_operating_exclusions.csv", list(schedule.operating_orc_oil_exclusions()))
    write_csv(OUTPUT / "industrial_heat_pump_operating_exclusions.csv", list(schedule.operating_industrial_heat_pump_exclusions()))
    write_csv(OUTPUT / "maintenance_duty_screens.csv", schedule.duty_screens)
    write_csv(OUTPUT / "representative_cohorts.csv", [representatives[asset][1] for asset in sorted(representatives)])
    summary = {
        "scenarios": sorted(schedule.editions), "technology_designs": len(schedule.assets),
        "installation_cohorts": len(schedule.cohorts),
        "with_dated_modeled_maintenance": len(dated_assets),
        "lifecycle_rows": {f"{phase}/{status}": count for (phase, status), count in sorted(counts.items())},
        "dynamic_events": dict(schedule.triggers), "timing_limits": dict(schedule.calendar_assumptions),
        "operation_exclusions": {
            "wind": "wind_operating_exclusions.csv",
            "orc_chp": "orc_operating_exclusions.csv",
            "industrial_heat_pump": "industrial_heat_pump_operating_exclusions.csv",
            "existing_construction_and_maintenance": "../reconciled/operating_infrastructure_exclusions.csv",
            "existing_end_of_life": "../../end_of_life/operating_treatment_exclusions.csv",
        },
    }
    (OUTPUT / "validation.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
