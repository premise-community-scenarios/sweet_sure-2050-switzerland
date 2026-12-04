"""Reconcile Nant de Drance equipment sets, material flows and retirement dates."""

import json
from collections import Counter, defaultdict
from csv import DictReader
from hashlib import sha256
from math import fsum, isclose

import bw2data as bd

from audit_end_of_life import read_csv
from map_construction import RUN, WINDOW
from verify_retirement_schedule import cohort_key, reconciled


IRON = "iron scrap, unsorted"
COPPER = "copper scrap, sorted, pressed"
ALUMINIUM = "aluminium scrap, post-consumer"
INERT = "inert waste, for final disposal"
SF6 = "Electrical generator breaker: Initial SF6 charge"
OIL = "waste mineral oil"
RECLAIM_VENT_LOSS = 0.227 / 80  # Seo et al., higher measured SF6 vent per nominal batch.
SF6_VENT_GASES = {"Tetrafluoromethane": (3.78, 0.0880043), "Hexafluoroethane": (0.83, 0.1380124)}
SF6_BURDENS = {
    "electricity, low voltage": ("market for electricity, low voltage (SPS)", "CH", "kilowatt hour"),
    "nitrogen, liquid": ("market for nitrogen, liquid", "RER", "kilogram"),
}


def breaker_gas(charge):
    """Apply the ABB overall recycling share and the measured reclamation vent."""
    reclaimed = 0.99 * charge
    collected = reclaimed / (1 - RECLAIM_VENT_LOSS)
    vented = collected * RECLAIM_VENT_LOSS
    extracted_loss = charge - collected
    vent_sample_moles = 0.227 / 0.146055 / 0.0979
    return {
        SF6: collected, "Sulfur hexafluoride": extracted_loss + vented,
        "electricity, low voltage": charge * 1.5 * 8 / 1300 + reclaimed * 42.31 / 5188.6,
        "nitrogen, liquid": reclaimed * 12904 / 5188.6,
        **{gas: collected / 80 * vent_sample_moles * ppm * 1e-6 * molar_mass
           for gas, (ppm, molar_mass) in SF6_VENT_GASES.items()},
    }, extracted_loss, vented, reclaimed


def equipment_masses():
    with (RUN / "nant_de_drance/source_ledger.tsv").open(newline="", encoding="utf-8") as stream:
        mass = {(row["stage"], row["label"]): float(row["amount"]) * float(row["factor"])
                for row in DictReader(stream, delimiter="\t") if row["target_unit"] == "kilogram"}

    def select(stage, *labels):
        return fsum(mass[stage, label] for label in labels)

    machinery = {
        IRON: select("Mechanical", "Pump-turbine remaining machinery") +
              select("Electrical", "Motor-generator electrical steel", "Motor-generator structural steel"),
        COPPER: select("Electrical", "Motor-generator copper windings"),
    }
    transformer = {
        IRON: select("Electrical transformer", "Electrical steel", "Structural steel sheet and profile"),
        COPPER: select("Electrical transformer", "Copper wire and profiles"),
        ALUMINIUM: select("Electrical transformer", "Aluminium"),
        OIL: select("Electrical transformer", "Initial mineral oil"),
        INERT: select("Electrical transformer", "Glass fibre", "Electrical porcelain"),
    }
    cable = {
        COPPER: select("Electrical dedicated cable", "Copper conductor", "Copper screen"),
        ALUMINIUM: select("Electrical dedicated cable", "Aluminium barrier"),
        "waste polyethylene": select("Electrical dedicated cable", "Polymer layers"),
    }
    assert isclose(fsum(cable.values()), 6 * 5960 * 26)
    steel = select("Electrical generator breaker", "Steel", "Iron")
    copper = select("Electrical generator breaker", "Copper")
    aluminium = select("Electrical generator breaker", "Aluminium")
    charge = select("Electrical generator breaker", "Initial SF6 charge")
    breaker = {
        IRON: 0.8 * steel, COPPER: 0.9 * copper, ALUMINIUM: 0.8 * aluminium,
        INERT: 0.2 * (steel + aluminium) + 0.1 * copper,
        "waste plastic, mixture": select("Electrical generator breaker", "Epoxy"),
    }
    return machinery, transformer, cable, breaker, charge


def cable_services(database, cable_mass):
    """Apply the source treatment energy and transport to the project cable mass."""
    services = {}
    for name in ("treatment of used cable", "market for used cable"):
        node = bd.get_node(database=database, name=name, location="GLO", **{"reference product": "used cable"})
        for exchange in node.technosphere():
            if exchange["amount"] > 0:
                product = exchange.input["reference product"]
                assert product not in services
                services[product] = exchange["amount"] * cable_mass
    assert services.keys() == {"electricity, medium voltage", "manual treatment facility, waste electric and electronic equipment",
                               "transport, freight, lorry", "transport, freight, train"}
    return services


def main():
    folder = RUN / "end_of_life"
    catalogue = json.loads((RUN / "brightway/databases.json").read_text())
    bd.projects.set_current(catalogue["project"], writable=False)
    databases = {r["database"] for r in catalogue["databases"] if WINDOW[0] <= r["year"] <= WINDOW[1]}
    machinery, transformer, cable, breaker, charge = equipment_masses()
    gas, extraction_loss, reclamation_loss, reclaimed = breaker_gas(charge)
    assert isclose(reclaimed + extraction_loss + reclamation_loss, charge, rel_tol=1e-12)
    breaker.update(gas)
    gas_rows = defaultdict(lambda: defaultdict(list))
    for row in read_csv(folder / "retirement_recipes.csv"):
        if row["equipment"] == "pumped" and row["material_basis_products"] == SF6:
            product = row["product"] or row["name"]
            assert row["component_lifetime_years"] == "40" and float(row["removed_from_construction_per_bundle"]) == 0
            if product in SF6_BURDENS:
                assert (row["name"], row["location"], row["unit"]) == SF6_BURDENS[product]
                provider = bd.get_node(database=row["database"], code=row["code"])
                assert provider["reference product"] == product
                assert (provider["name"], provider["location"], provider["unit"]) == SF6_BURDENS[product]
                assert row["inventory_role"] == "treatment"
            elif product == SF6:
                assert row["inventory_role"] == "material_handoff" and not row["code"]
            else:
                assert product in (*SF6_VENT_GASES, "Sulfur hexafluoride") and row["inventory_role"] == "direct_emission"
                flow = bd.get_node(database=row["biosphere_database"], code=row["code"])
                assert flow["name"] == product and flow["categories"] == ("air",) and flow["unit"] == "kilogram"
            gas_rows[row["database"]][product].append(abs(float(row["retirement_demand_per_bundle"])))
    assert gas_rows.keys() == databases
    for emitted in gas_rows.values():
        assert reconciled({product: fsum(values) for product, values in emitted.items()}, gas)
        assert len(emitted["Sulfur hexafluoride"]) == 2
        assert isclose(emitted["Sulfur hexafluoride"][0], extraction_loss, rel_tol=1e-11)
        assert isclose(emitted["Sulfur hexafluoride"][1], reclamation_loss, rel_tol=1e-11)

    initial_sf6 = {row["database"]: float(row["demand_per_bundle"]) for row in read_csv(folder / "construction_demands.csv")
                   if row["equipment"] == "pumped" and row["product"] == "sulfur hexafluoride, liquid"}
    assert initial_sf6.keys() == databases and all(isclose(amount, charge, rel_tol=1e-12) for amount in initial_sf6.values())
    total_cable = fsum(cable.values())
    expected = {}
    for database in databases:
        machinery_and_cable = Counter(machinery)
        machinery_and_cable.update(cable)
        machinery_and_cable.update(cable_services(database, total_cable))
        year_40 = machinery_and_cable + Counter(breaker)
        year_80 = machinery_and_cable + Counter(transformer)
        expected[database] = {35: transformer, 40: year_40, 70: transformer, 80: year_80}

    cohorts = {cohort_key(row): row for row in read_csv(folder / "retirement_cohorts.csv") if row["equipment"] == "pumped"}
    events = defaultdict(lambda: defaultdict(Counter))
    lines = 0
    with (folder / "scheduled_retirement_demands.csv").open(newline="", encoding="utf-8") as stream:
        for row in DictReader(stream):
            if row["equipment"] != "pumped":
                continue
            key = cohort_key(row)
            installation = key[2]
            event_year = int(row["retirement_year"])
            age = event_year - installation - 1
            assert row["design_database"] == cohorts[key]["design_database"]
            assert row["component_lifetime_years"] == (str(age) if age < 80 else "")
            assert event_year > WINDOW[-1]
            product = row["product"] or row["name"]
            if product in (IRON, COPPER, ALUMINIUM, SF6, "Sulfur hexafluoride", *SF6_VENT_GASES):
                assert not row["demand"]
            events[key][age][product] += float(row["physical_quantity"])
            lines += 1
    assert events.keys() == cohorts.keys()
    for key, row in cohorts.items():
        expected_ages = expected[row["design_database"]]
        assert events[key].keys() == expected_ages.keys() and int(row["retirement_year"]) == key[2] + 81
        bundles = float(row["construction_bundles"])
        for age, products in expected_ages.items():
            assert reconciled(events[key][age], {product: mass * bundles for product, mass in products.items()})

    report = {
        "design_databases": len(databases),
        "installation_cohorts": len(cohorts),
        "asset_retirement_cohorts": sum(80 in ages for ages in events.values()),
        "inventory_lines_verified": lines,
        "event_ages_years": [35, 40, 70, 80],
        "replacement_and_terminal_sets": {"removable_machinery": 2, "transformers": 3, "dedicated_cable": 2},
        "whole_cable_kg_per_set": total_cable,
        "first_breaker_sf6_charge_kg": charge,
        "first_breaker_sf6_handoff_kg": breaker[SF6],
        "first_breaker_sf6_air_loss_kg": breaker["Sulfur hexafluoride"],
        "first_breaker_sf6_extraction_air_loss_kg": extraction_loss,
        "first_breaker_sf6_reclamation_air_loss_kg": reclamation_loss,
        "first_breaker_sf6_reclaimed_kg": reclaimed,
        "first_breaker_sf6_treatment_electricity_kwh": gas["electricity, low voltage"],
        "first_breaker_sf6_reclamation_liquid_nitrogen_kg": gas["nitrogen, liquid"],
        "first_breaker_sf6_reclamation_trace_air_losses_kg": {name: gas[name] for name in SF6_VENT_GASES},
        "reclamation_source": {
            "doi": "10.18770/KEPCO.2020.06.01.053", "tables": [7, 9],
            "pdf_sha256": sha256((folder / "sources/seo_2020_sf6_reclamation.pdf").read_bytes()).hexdigest(),
        },
    }
    result = json.dumps(report, indent=2) + "\n"
    (folder / "pumped_retirement_validation.json").write_text(result)
    print(result, end="")


if __name__ == "__main__":
    main()
