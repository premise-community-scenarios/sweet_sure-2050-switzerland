"""Independently reconcile annual additions, retirement volumes and construction exclusions."""

import json
from collections import Counter, defaultdict, deque
from itertools import accumulate
from math import fsum, isclose, isfinite

import bw2data as bd
import yaml

from audit_end_of_life import read_csv
from audit_recycling_credits import audit_retirement_credits
from build_additions_dashboard import UNITS
from map_construction import HERE, RUN, WINDOW, read_stem, write_csv
from schedule_end_of_life import fixed_routes
from stationary_stack_timing import load_full_load_hours
from verify_retirement_sources import verify_linked_sources, verify_operating_transfers


def reconciled(actual, expected):
    return actual.keys() == expected.keys() and all(
        isclose(actual[key], expected[key], rel_tol=1e-11, abs_tol=1e-13) for key in actual
    )


def cohort_key(row):
    return row["scenario"], row["stem_variable"], int(row["installation_year"])


def provider_key(row):
    return tuple(row[field] for field in ("code", "name", "product", "location", "unit", "inventory_role", "biosphere_database", "compartment"))


def emission_key(row):
    return tuple(row[field] for field in (
        "equipment", "database", "biosphere_database", "code", "name", "unit", "compartment", "source_parent_code",
    ))


def verify_material_routes(recipes, construction, rules):
    installed = defaultdict(float)
    for row in construction:
        if row["role"] == "existing_first_build":
            installed[row["equipment"], row["database"], row["product"], row["unit"]] += float(row["demand_per_bundle"])
    verified = 0
    for (equipment, database), recipe in recipes.items():
        specs = deque(flow for flow in fixed_routes(rules[equipment]) if "material" in flow)
        fractions = Counter()
        for row in recipe:
            if row["source"] != "material_input_proxy":
                continue
            spec = specs.popleft()
            if "biosphere_flow" in spec:
                assert row["inventory_role"] == "direct_emission"
                assert [row["name"], *row["compartment"].split(" / "), row["unit"]] == spec["biosphere_flow"]
            elif "material_handoff" in spec:
                assert row["inventory_role"] == "material_handoff" and not row["code"]
                name, location, *products = spec["material_handoff"]
                assert (row["name"], row["location"]) == (name, location)
                assert row["unit"] == "kilogram" and [row["product"]] == (products or spec["material"]["products"])
            else:
                assert [row["name"], row["location"], row["product"], row["unit"]] == spec["provider"]
            material = spec["material"]
            products = row["material_basis_products"].split("; ")
            assert set(products) == set(material["products"])
            fraction = float(row["material_fraction"])
            assert fraction == material.get("fraction", 1)
            unit = row["material_basis_unit"]
            assert unit == material.get("unit", "kilogram")
            basis = float(row["material_basis_quantity_per_bundle"])
            net_adjustment = row["material_basis_adjustment_per_bundle"]
            assert bool(net_adjustment) == ("signed_adjustment" in material)
            assert basis > 0 and basis - float(net_adjustment or 0) > 0
            if material.get("from_build"):
                quantities = [installed[equipment, database, product, unit] for product in products]
                assert min(quantities) > 0 and isclose(sum(quantities), basis - float(net_adjustment or 0), rel_tol=1e-11)
            full_mass_demand = basis * material.get("signed_factor", -1)
            interval = spec.get("component_lifetime_years", "")
            configured = rules[equipment].get("component_lifetimes", {})
            component_lifetime = configured.get(interval, interval)
            replacement_ages = spec.get("replacement_lifetime_years", ())
            if spec.get("repeat_until_asset_retirement"):
                asset_life = rules[equipment]["lifetime_years"]
                full_intervals, final_service = divmod(asset_life - 1, component_lifetime)
                final = full_mass_demand * (1 - (1 - fraction) * (final_service + 1) / component_lifetime)
                deferred = full_mass_demand * fraction * full_intervals
                replacement_ages = [component_lifetime * i for i in range(1, full_intervals + 1)]
                component_lifetime = asset_life
            else:
                final_share = spec.get("final_fraction", 1)
                final = full_mass_demand * fraction * final_share
                deferred = full_mass_demand * fraction * (1 - final_share)
            assert isclose(float(row["retirement_demand_per_bundle"]), final, rel_tol=1e-11)
            assert isclose(float(row["deferred_replacement_treatment_per_bundle"]), deferred, rel_tol=1e-11)
            assert row["component_lifetime_years"] == str(component_lifetime)
            assert row["replacement_lifetime_years"] == ",".join(map(str, replacement_ages))
            if not material.get("per_feed"):
                for product in products:
                    source = tuple(material.get("via", ())), material.get("from_build", False), product
                    fractions[source] += fraction
            verified += 1
        assert not specs and all(0 < share <= 1 + 1e-12 for share in fractions.values())
    return verified


def verify_source_periods(source, annual):
    """Reconcile Excel milestone totals to the exact years of each annualized period."""
    checked = set()
    periods = 0
    for name, source_rows in source.items():
        for row in source_rows:
            scenario, source_unit = row["scenario"], row["unit"]
            annual_unit, scale = UNITS[source_unit]
            milestones = sorted(int(field) for field in row if field.isdecimal())
            for left, end in zip(milestones, milestones[1:]):
                start = left + 1
                raw = float(row[str(end)]) if row[str(end)] else None
                values = []
                for year in range(start, end + 1):
                    key = scenario, name, year
                    cell = annual[key]
                    checked.add(key)
                    assert cell["period_start"] == str(start) and cell["period_end"] == str(end), key
                    assert cell["source_unit"] == source_unit and cell["annual_unit"] == f"{annual_unit} per year", key
                    assert cell["phase"] == ("projection" if year >= WINDOW[0] else "before_base_year"), key
                    if raw is None:
                        assert not cell["annual_additions"] and not cell["source_period_total"], key
                    else:
                        value = float(cell["annual_additions"])
                        assert isfinite(value) and value >= 0 and float(cell["source_period_total"]) == raw, key
                        values.append(value)
                if raw is not None:
                    assert isclose(fsum(values), raw * scale, rel_tol=1e-12), (scenario, name, start, end)
                periods += 1
    assert checked == annual.keys()
    return periods


def verify_opening_stock(source, excluded):
    """Compare the first projected additions with the adjoining installed stocks."""
    rows = read_csv(HERE / "inputs" / "stem_sps_baselines_full.csv")
    full_source = {(row["scenario"], row["variables"].strip()): row for row in rows}
    assert len(full_source) == len(rows)
    first_year = str(WINDOW[0])
    candidates = []
    matched = 0
    unmatched = []
    confirmed = set()
    for variable, additions in source.items():
        family, _, technology = variable.partition("|")
        stock_family = family.replace("capacity additions", "capacity").replace("stock additions", "stock")
        stock_variable = f"{stock_family}|{technology}"
        for addition in additions:
            quantity = float(addition[first_year] or 0)
            if quantity <= 0:
                continue
            scenario = addition["scenario"]
            previous_year = str(max(int(field) for field in addition if field.isdecimal() and int(field) < WINDOW[0]))
            stock = full_source.get((scenario, stock_variable))
            if not stock or stock["unit"] != addition["unit"] or not all(
                stock.get(year) for year in (previous_year, first_year)
            ):
                unmatched.append({"scenario": scenario, "addition_variable": variable, "stock_variable": stock_variable})
                continue
            matched += 1
            before, after = (float(stock[year]) for year in (previous_year, first_year))
            if isclose(before, after, rel_tol=1e-11) and isclose(quantity, after, rel_tol=1e-11):
                key = scenario, variable, WINDOW[0]
                if key in excluded:
                    confirmed.add(key)
                candidates.append({
                    "scenario": scenario, "addition_variable": variable, "stock_variable": stock_variable,
                    "previous_year": int(previous_year), "previous_stock": before,
                    "first_projection_year": WINDOW[0], "projection_stock": after, "reported_additions": quantity,
                    "unit": addition["unit"], "excluded_from_new_build": key in excluded,
                })
    assert confirmed == excluded.keys()
    return {"positive_projection_entry_matches": matched, "unmatched_stock_rows": unmatched,
            "additions_equal_to_the_unchanged_stock": candidates}


def main():
    folder = RUN / "end_of_life"
    rows = read_csv(RUN / "construction_mapping/stem_construction_crosswalk.csv")
    crosswalk = {row["stem_variable"]: row for row in rows}
    coverage = {row["stem_variable"]: row for row in read_csv(folder / "retirement_coverage.csv")}
    assert crosswalk.keys() == coverage.keys()
    assert len(rows) == len(crosswalk)
    assert all(not any(other.startswith(name + "|") for other in crosswalk) for name in crosswalk)
    source = read_stem()
    assert source.keys() == crosswalk.keys()
    source_scenarios = sorted({row["scenario"] for rows in source.values() for row in rows})
    years = range(WINDOW[0], WINDOW[1] + 1)
    source_active = set()
    for name, source_rows in source.items():
        assert sorted(row["scenario"] for row in source_rows) == source_scenarios
        assert {row["unit"] for row in source_rows} == {crosswalk[name]["stem_unit"]}
        maximum = max((float(row[str(year)]) for row in source_rows for year in years if row.get(str(year))), default=0)
        assert isclose(maximum, float(crosswalk[name]["max_reported_period_additions"]), rel_tol=1e-12)
        if maximum > 0:
            source_active.add(name)
    active = {name for name, row in crosswalk.items() if row["has_positive_additions"] == "True"}
    assert active == source_active
    assert active == {name for name, row in coverage.items() if row["coverage"] != "outside_projection"}
    rules = yaml.safe_load((HERE / "end_of_life_mapping.yaml").read_text())
    for name in active:
        row = coverage[name]
        rule = rules[row["equipment"]]
        assert int(row["lifetime_years"]) > 0 and row["lifetime_source"] and row["lifetime_basis"]
        assert all(str(rule[field]) == row[field] for field in ("lifetime_years", "lifetime_source", "lifetime_basis"))
    annual = {}
    for row in read_csv(RUN / "additions_dashboard/annual_additions.csv"):
        name = row["variable"].strip()
        if name in crosswalk:
            key = row["scenario"], name, int(row["year"])
            assert key not in annual
            annual[key] = row
    period_count = verify_source_periods(source, annual)
    projection = {key: row for key, row in annual.items() if row["phase"] == "projection"}
    assert projection.keys() == {(s, name, year) for s in source_scenarios for name in source for year in years}
    reported = {key: row for key, row in projection.items() if float(row["annual_additions"] or 0) > 0}
    assert {name for _, name, _ in reported} == active
    excluded = {}
    exclusion_file = "opening_stock_exclusions.csv"
    for row in read_csv(folder / exclusion_file) if (folder / exclusion_file).exists() else ():
        key = cohort_key(row)
        assert key not in excluded and key in reported
        assert row["equipment"] == coverage[key[1]]["equipment"]
        assert coverage[key[1]]["opening_stock_exclusions"] == exclusion_file
        opening = rules[row["equipment"]]["opening_stock"]
        assert int(row["source_period_end"]) == opening["source_period_end"]
        assert float(row["source_period_total"]) == opening["source_period_total"]
        assert row["evidence"] == opening["evidence"]
        assert row["source_period_end"] == reported[key]["period_end"]
        assert all(row[field] == reported[key][field] for field in (
            "annual_additions", "annual_unit", "source_period_total",
        ))
        excluded[key] = row
    assert excluded.keys() == {
        key for key, row in reported.items()
        if int(row["period_end"]) == rules[coverage[key[1]]["equipment"]].get("opening_stock", {}).get("source_period_end")
    }
    additions = {key: float(row["annual_additions"]) for key, row in reported.items() if key not in excluded}
    before = read_csv(folder / "retirement_cohorts.csv")
    cohorts = {cohort_key(row): row for row in before}
    assert len(cohorts) == len(before) and additions.keys() == cohorts.keys()
    cohorts_by_variable = Counter(name for _, name, _ in cohorts)
    cohorts_by_scenario = Counter((name, scenario) for scenario, name, _ in cohorts)
    excluded_by_variable = Counter(name for _, name, _ in excluded)
    stack_variables = {name for name in active if rules.get(coverage[name]["equipment"], {}).get("stack_lifetime_hours")}
    stack_hours = load_full_load_hours(stack_variables) if stack_variables else {}
    stack_events = defaultdict(list)
    if stack_variables:
        for row in read_csv(folder / "stationary_stack_events.csv"):
            stack_events[cohort_key(row)].append(row)
    assert set(stack_events) == {key for key in cohorts if key[1] in stack_variables}
    catalogue = json.loads((RUN / "brightway/databases.json").read_text())
    bd.projects.set_current(catalogue["project"], writable=False)
    scenarios = {
        row["database"]: (row["scenario"], row["year"])
        for row in catalogue["databases"] if WINDOW[0] <= row["year"] <= WINDOW[1]
    }
    assert {scenario for scenario, _ in scenarios.values()} == set(source_scenarios)
    recipes = defaultdict(list)
    transfers = defaultdict(float)
    emission_transfers = defaultdict(float)
    previous_exclusions = set()
    for row in read_csv(folder / "retirement_recipes.csv"):
        recipes[row["equipment"], row["database"]].append(row)
        if not row["source_amount_per_bundle"]:
            continue
        moved = float(row["retirement_demand_per_bundle"]) - float(row["retirement_adjustment_per_bundle"])
        deferred = float(row["deferred_replacement_treatment_per_bundle"])
        retained = float(row["retained_in_construction_per_bundle"])
        removed = float(row["removed_from_construction_per_bundle"])
        previous = float(row["previously_excluded_per_bundle"])
        assert isclose(removed + previous, moved + deferred, rel_tol=1e-11, abs_tol=1e-13)
        assert isclose(float(row["source_amount_per_bundle"]), retained + removed + previous, rel_tol=1e-11)
        component_provider = row["equipment"], row["database"], row["code"]
        if removed:
            if row["inventory_role"] == "direct_emission":
                assert removed > 0 and not deferred and float(row["source_parent_quantity_per_bundle"]) > 0
                emission_transfers[emission_key(row)] += removed
            else:
                transfers[component_provider] += removed
        if previous:
            assert not removed
            previous_exclusions.add(component_provider)
    editions = {
        equipment: {database for eq, database in recipes if equipment == eq}
        for equipment, _ in recipes
    }
    assert editions.keys() == {coverage[name]["equipment"] for name in active}
    assert all(set(scenarios) == databases for databases in editions.values())
    construction = defaultdict(float)
    construction_rows = read_csv(folder / "construction_demands.csv")
    excluded_references = {key for key, rule in rules.items() if "excluded_reference" in rule}
    for row in construction_rows:
        key = row["equipment"], row["database"], row["code"]
        if row["equipment"] in excluded_references:
            assert key not in previous_exclusions
        if row["role"] == "remove_embedded_retirement":
            construction[key] -= float(row["demand_per_bundle"])
    assert reconciled(construction, transfers)
    adjustments = defaultdict(float)
    adjustment_file = "construction_biosphere_adjustments.csv"
    adjusted_equipment = {key[0] for key in emission_transfers}
    assert adjusted_equipment == {
        row["equipment"] for row in coverage.values() if row["construction_biosphere_adjustments"] == adjustment_file
    }
    if emission_transfers:
        dependencies = {row["database"]: row["dependencies"] for row in catalogue["databases"]}
        for row in read_csv(folder / adjustment_file):
            quantity = float(row["demand_per_bundle"])
            assert quantity < 0 and row["role"] == "remove_embedded_emission"
            assert row["biosphere_database"] in dependencies[row["database"]]
            assert not row["product"] and not row["location"] and float(row["source_parent_quantity_per_bundle"]) > 0
            adjustments[emission_key(row)] -= quantity
    assert reconciled(adjustments, emission_transfers)
    operating_file = folder / "operating_treatment_exclusions.csv"
    operating_exclusions = read_csv(operating_file) if operating_file.exists() else []
    linked_source_check = verify_linked_sources(recipes)
    operating_source_check = verify_operating_transfers(operating_exclusions, recipes, rules)

    expected = defaultdict(float)
    expected_treatment = defaultdict(float)
    replacement_lines = 0
    first_stack_cohorts = 0
    for key, row in cohorts.items():
        scenario, name, year = key
        assert WINDOW[0] <= year <= WINDOW[1]
        selected = row["design_database"]
        design_year = max(y for s, y in scenarios.values() if s == scenario and y <= year)
        assert scenarios[selected] == (scenario, design_year)
        assert isclose(float(row["annual_additions"]), additions[key])
        bundles = additions[key] * float(crosswalk[name]["bundles_per_dashboard_unit"])
        assert isclose(float(row["construction_bundles"]), bundles)
        asset = coverage[name]
        lifetime = asset["lifetime_years"]
        assert row["equipment"] == asset["equipment"] and row["lifetime_years"] == lifetime
        assert row["retirement_year"] == (str(year + int(lifetime) + 1) if lifetime else "")
        timed_stacks = stack_events.get(key, [])
        if name in stack_variables:
            hours = stack_hours[scenario, name]
            design_life = rules[row["equipment"]]["stack_lifetime_hours"]
            elapsed = list(accumulate(hours[min(year + age, WINDOW[1])] for age in range(1, int(lifetime) + 1)))
            fit = year
            used = 0.0
            actual_count = len(timed_stacks)
            assert int(row["stationary_stack_count"]) == actual_count > 0
            for number, stack in enumerate(timed_stacks, 1):
                limit = design_life * number
                crossing = next((age for age, cumulative in enumerate(elapsed, 1) if cumulative + 1e-8 >= limit), None)
                age = crossing if crossing is not None else int(lifetime)
                condition = "stack_hours_reached" if crossing is not None else "plant_retirement"
                service = design_life if crossing is not None else elapsed[-1] - used
                assert int(stack["stack_number"]) == number
                assert stack["equipment"] == row["equipment"] and isclose(float(stack["construction_bundles"]), bundles)
                assert int(stack["fit_year"]) == fit and int(stack["retirement_age"]) == age
                assert int(stack["retirement_year"]) == year + age + 1 <= int(row["retirement_year"])
                assert stack["retirement_condition"] == condition
                assert isclose(float(stack["operating_equivalent_hours"]), service, abs_tol=1e-8)
                assert isclose(float(stack["plant_equivalent_hours_at_year_end"]), elapsed[age - 1])
                assert scenarios[stack["design_database"]] == (scenario, max(y for s, y in scenarios.values() if s == scenario and y <= fit))
                assert number == actual_count or (service == design_life and elapsed[-1] > limit + 1e-8)
                used += service
                fit = year + age
            assert isclose(used, elapsed[-1], abs_tol=1e-8)
            assert float(row["first_stack_design_life_hours"]) == design_life
            first = timed_stacks[0]
            assert row["first_stack_lifetime_years"] == first["retirement_age"]
            assert row["first_stack_accumulated_equivalent_hours"] == first["plant_equivalent_hours_at_year_end"]
            assert row["first_stack_retirement_condition"] == first["retirement_condition"]
            first_stack_cohorts += 1
        else:
            assert not row["first_stack_lifetime_years"] and not row["stationary_stack_count"]
        recipe = [(flow, selected, None) for flow in recipes.get((row["equipment"], selected), ())
                  if flow["stationary_stack_retirement"] != "True"]
        for stack in timed_stacks:
            event_design = stack["design_database"]
            stack_recipe = [flow for flow in recipes[row["equipment"], event_design] if flow["stationary_stack_retirement"] == "True"]
            assert stack_recipe
            recipe.extend((flow, event_design, stack) for flow in stack_recipe)
        for flow, event_design, stack in recipe:
            age = flow["component_lifetime_years"]
            stack_number = ""
            if stack:
                assert not age and not flow["replacement_lifetime_years"]
                age = stack["retirement_age"]
                stack_number = stack["stack_number"]
            events = {age: float(flow["retirement_demand_per_bundle"])}
            times = flow["replacement_lifetime_years"]
            if times:
                replacements = times.split(",")
                weights = [float(value) for value in flow["replacement_weights"].split(",")] if flow["replacement_weights"] else [1] * len(replacements)
                assert min(weights) > 0 and len(replacements) == len(set(replacements))
                amount = float(flow["deferred_replacement_treatment_per_bundle"]) / sum(weights)
                assert amount
                for replacement, weight in zip(replacements, weights, strict=True):
                    assert 0 < int(replacement) < int(lifetime) and replacement not in events
                    events[replacement] = amount * weight
                    replacement_lines += 1
            for component, amount in events.items():
                if not amount:
                    continue
                if component:
                    assert int(component) > 0
                event_year = str(year + int(component) + 1) if component else row["retirement_year"]
                group = key, event_design, event_year, component, stack_number, provider_key(flow)
                expected[group] += abs(amount) * bundles
                if flow["inventory_role"] == "treatment":
                    expected_treatment[group] += amount * bundles
    physical = defaultdict(float)
    treatment = defaultdict(float)
    scheduled_cohorts = set()
    cohorts_with_asset_year_events = set()
    flow_roles = Counter()
    event_years = defaultdict(set)
    late_lines = Counter()
    treatment_locations = defaultdict(set)
    schedule = read_csv(folder / "scheduled_retirement_demands.csv")
    for row in schedule:
        key = cohort_key(row)
        variable = key[1]
        year = int(row["retirement_year"])
        event_years[variable].add(year)
        flow_roles[variable, row["inventory_role"]] += 1
        late_lines[variable] += year > WINDOW[1]
        scheduled_cohorts.add(key)
        if row["retirement_year"] == cohorts[key]["retirement_year"]:
            cohorts_with_asset_year_events.add(key)
        group = (key, row["design_database"], row["retirement_year"], row["component_lifetime_years"],
                 row["stationary_stack_number"], provider_key(row))
        physical[group] += float(row["physical_quantity"])
        if row["inventory_role"] == "treatment":
            treatment_locations[variable].add(row["location"])
            treatment[group] += float(row["demand"])
        else:
            assert row["inventory_role"] in {"scrap_at_cutoff", "direct_emission", "material_handoff"} and row["demand"] == ""
            if row["inventory_role"] == "direct_emission":
                assert row["biosphere_database"] and row["compartment"] and float(row["physical_quantity"]) > 0
            if row["inventory_role"] == "material_handoff":
                assert not row["code"] and row["unit"] == "kilogram" and float(row["physical_quantity"]) > 0
    assert reconciled(physical, expected) and reconciled(treatment, expected_treatment)
    assert scheduled_cohorts == cohorts.keys()

    summary = {
        "coverage": Counter(row["coverage"] for row in coverage.values()),
        "detailed_source_variables_verified": len(source),
        "source_period_totals_reconciled": period_count,
        "detailed_projection_cells_verified": len(projection),
        "active_variables_with_retirement_inventory": len(active),
        "new_build_variables_scheduled": len({name for _, name, _ in cohorts}),
        "equipment_designs_with_retirement_inventory": len(editions),
        "reporting_databases": len(scenarios),
        "construction_cancellation_totals_verified": len(construction),
        "construction_biosphere_adjustments_verified": len(adjustments),
        "linked_source_exchanges_verified": linked_source_check,
        "operating_source_exchanges_verified": operating_source_check,
        "previously_excluded_provider_totals_verified": len(previous_exclusions),
        "material_routes_verified": verify_material_routes(recipes, construction_rows, rules),
        "installation_cohorts_verified": len(cohorts),
        "opening_stock_rows_excluded": len(excluded),
        "opening_stock_source_check": verify_opening_stock(source, excluded),
        "cohorts_with_at_least_one_asset_retirement_year_event": len(cohorts_with_asset_year_events),
        "cohorts_with_only_component_events_by_equipment": Counter(
            row["equipment"] for key, row in cohorts.items() if key not in cohorts_with_asset_year_events
        ),
        "first_stack_cohorts_verified": first_stack_cohorts,
        "stationary_stack_events_verified": sum(map(len, stack_events.values())),
        "scheduled_lines_verified": len(schedule),
        "direct_emission_lines_verified": sum(row["inventory_role"] == "direct_emission" for row in schedule),
        "component_retirement_lines_verified": sum(bool(row["component_lifetime_years"]) for row in schedule),
        "timed_replacement_routes_verified": replacement_lines,
        "undated_replacement_recipes_by_equipment": Counter(
            row["equipment"]
            for recipe in recipes.values() for row in recipe
            if float(row["deferred_replacement_treatment_per_bundle"]) and not row["replacement_lifetime_years"]
        ),
        "retirements_after_2050": sum(int(row["retirement_year"]) > 2050 for row in cohorts.values() if row["retirement_year"]),
    }
    summary["recycling_credit_candidates"] = audit_retirement_credits(folder)["credit_candidates"]
    asset_year_counts = Counter(name for _, name, _ in cohorts_with_asset_year_events)
    coverage_rows = []
    for name, row in coverage.items():
        construction_row = crosswalk[name]
        timestamps = event_years[name]
        coverage_rows.append({
            **row,
            "construction_mapping_status": construction_row["mapping_status"],
            "construction_mapping_note": construction_row["basis_and_limitations"],
            "design_databases_with_recipe": len(editions.get(row["equipment"], ())) if name in active else 0,
            "new_installation_cohorts": cohorts_by_variable[name],
            **{f"{scenario}_cohorts": cohorts_by_scenario[name, scenario] for scenario in source_scenarios},
            "opening_stock_rows_excluded": excluded_by_variable[name],
            "cohorts_with_asset_retirement_year_events": asset_year_counts[name],
            "first_scheduled_event_year": min(timestamps, default=""),
            "last_scheduled_event_year": max(timestamps, default=""),
            "scheduled_lines_after_projection": late_lines[name],
            "treatment_lines": flow_roles[name, "treatment"],
            "direct_emission_lines": flow_roles[name, "direct_emission"],
            "physical_handoff_lines": flow_roles[name, "scrap_at_cutoff"] + flow_roles[name, "material_handoff"],
            "treatment_locations": "; ".join(sorted(treatment_locations[name])),
        })
    write_csv(folder / "retirement_coverage_summary.csv", coverage_rows)
    report = json.dumps(summary, indent=2) + "\n"
    (folder / "schedule_validation.json").write_text(report)
    print(report, end="")


if __name__ == "__main__":
    main()
