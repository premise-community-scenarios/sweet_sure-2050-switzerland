"""Recombine allocated Swiss CHP fuel across exported electricity and heat."""

import argparse
import json
from pathlib import Path
from zipfile import ZipFile

import numpy as np
import pandas as pd
import yaml

from stem_efficiency import source_allocations


CHP = {
    "wood": (
        "biomass (DH)",
        "DH_CHP_wood",
        "wood chips",
        "kilogram",
        "Wood",
        "CHP Wood (for District Heating)|CHP only",
    ),
    "gas": (
        "gas (CHP DH)",
        "DH_CHP_gas",
        "natural gas",
        "cubic meter",
        "Gas",
        "CHP Gas (for District Heating)",
    ),
    "gas fuel cell": (
        "gas (fuel cell DH)",
        "DH_CHP_gas_fuel_cell",
        "natural gas",
        "cubic meter",
        "Gas",
        "CHP Fuel Cell Gas (for District Heating)",
    ),
}


def audit(package, config, source, fuels, allocations):
    manifest = json.loads(package.with_suffix(".build.json").read_text())
    scenario = manifest["scenario"]
    source = source.loc[source.scenario.eq(scenario) & source.region.eq("CH")]
    source = source.set_index("variables")
    years = [column for column in source if column.isdigit()]
    year_numbers = [int(column) for column in years]
    efficiency_records = json.loads(
        package.with_suffix(".efficiencies.json").read_text()
    )
    recorded_allocations = {
        (row["year"], row["activity"]): row.get("allocation_factor", 1.0)
        for row in efficiency_records
    }

    def interpolate(values, year):
        return float(np.interp(year, year_numbers, values))

    with ZipFile(package) as archive:
        mapping = yaml.safe_load(archive.read("mapping/mapping.yaml"))
        for year in manifest["years"]:
            (member,) = [
                name for name in archive.namelist() if name.endswith(f"/{year}/A_matrix.csv")
            ]
            nodes = pd.read_csv(
                archive.open(member.replace("A_matrix.csv", "A_matrix_index.csv")),
                sep=";",
            ).set_index("index")
            coefficients = pd.read_csv(
                archive.open(member),
                sep=";",
                usecols=["index of activity", "index of product", "value", "flip"],
                float_precision="round_trip",
            ).groupby("index of activity")

            def exported_fuel(pathway, fuel_name, fuel_unit):
                variable = config[pathway]["production volume"]["variable"]
                volume = interpolate(source.loc[variable, years].to_numpy(float), year)
                if not volume:
                    return 0.0, 0.0, "", "", 1.0
                identities = mapping[f"EXT - 0 - {pathway}"]["dataset"]
                matching = set()
                for identity in identities:
                    matching.update(
                        nodes.loc[
                            nodes.location.eq("CH")
                            & nodes.name.eq(identity["name"])
                            & nodes["reference product"].eq(identity["reference product"])
                            & nodes.unit.eq(identity["unit"])
                        ].index
                    )
                (index,) = matching
                activity = nodes.loc[index]
                allocation_factor = recorded_allocations.get(
                    (year, activity["name"])
                )
                if allocation_factor is None:
                    source_name = activity["name"].split("_")[0]
                    allocation_factor = allocations.get(
                        (
                            source_name.lower(),
                            activity["reference product"].lower(),
                            activity.location,
                        ),
                        1.0,
                    )
                allocation_factor = float(allocation_factor)
                if not 0 < allocation_factor <= 1:
                    raise ValueError(
                        f"Invalid source production allocation factor "
                        f"{allocation_factor} for {activity['name']}"
                    )
                exchanges = coefficients.get_group(index)
                output = exchanges.loc[
                    exchanges.flip.eq(0)
                    & exchanges["index of product"].eq(index),
                    "value",
                ].item()
                bought = exchanges.loc[exchanges.flip.eq(1)].join(
                    nodes, on="index of product"
                )
                supplier_names = fuels[fuel_name]["ecoinvent_aliases"]["fltr"]
                if fuel_name == "natural gas":
                    supplier_names = ["market for methane (SPS)"]
                fuel = bought.loc[
                    bought.name.isin(supplier_names) & bought.unit.eq(fuel_unit)
                ]
                if fuel.empty or not fuel.value.gt(0).all():
                    raise ValueError(
                        f"No positive fuel input for {scenario}/{year}/{pathway}"
                    )
                if fuel_name == "natural gas" and not fuel.location.eq("CH").all():
                    raise ValueError(f"Non-Swiss gas supplier for {scenario}/{year}/{pathway}")
                output_MJ = {"kilowatt hour": 3.6, "megajoule": 1}[activity.unit] * output
                fuel_MJ = fuel.value.sum() * fuels[fuel_name]["lhv"]["value"]
                return (
                    volume,
                    volume * fuel_MJ / output_MJ,
                    activity["name"],
                    " | ".join(fuel.name),
                    allocation_factor,
                )

            for label, settings in CHP.items():
                power_pathway, heat_pathway, fuel, unit, carrier, technology = settings
                (
                    power,
                    allocated_fuel_for_power,
                    power_activity,
                    power_suppliers,
                    power_allocation,
                ) = exported_fuel(power_pathway, fuel, unit)
                (
                    heat,
                    allocated_fuel_for_heat,
                    heat_activity,
                    heat_suppliers,
                    heat_allocation,
                ) = exported_fuel(heat_pathway, fuel, unit)
                raw_power_variable = (
                    f"Fuel input for electricity generation|{carrier}|{technology}"
                )
                raw_heat_variable = (
                    "Fuel input for heat generation from CHPs and heat plants|"
                    f"District heating|CHP|{carrier}|{technology}"
                )
                raw_fuel = interpolate(
                    source.loc[[raw_power_variable, raw_heat_variable], years]
                    .sum()
                    .to_numpy(float),
                    year,
                )
                allocated_fuel = allocated_fuel_for_power + allocated_fuel_for_heat
                physical_fuel = (
                    allocated_fuel_for_power / power_allocation
                    + allocated_fuel_for_heat / heat_allocation
                )
                useful = power + heat
                allocated_ratio = useful / allocated_fuel if allocated_fuel else None
                physical_ratio = useful / physical_fuel if physical_fuel else None
                physical = useful == 0 or (
                    physical_ratio is not None and 0 < physical_ratio <= 1 + 1e-9
                )
                matches = (
                    None
                    if label == "wood" or useful == 0
                    else bool(np.isclose(allocated_fuel, raw_fuel, rtol=2e-6, atol=1e-12))
                )
                yield {
                    "scenario": scenario,
                    "year": year,
                    "pathway": label,
                    "electricity_PJ": power,
                    "heat_PJ": heat,
                    "stem_raw_fuel_PJ": raw_fuel,
                    "stem_combined_ratio": useful / raw_fuel if raw_fuel else None,
                    "packaged_electrical_allocation_fuel_PJ": allocated_fuel_for_power,
                    "packaged_heat_allocation_fuel_PJ": allocated_fuel_for_heat,
                    "packaged_allocated_combined_fuel_PJ": allocated_fuel,
                    "packaged_allocated_combined_ratio": allocated_ratio,
                    "electricity_source_allocation_factor": power_allocation,
                    "heat_source_allocation_factor": heat_allocation,
                    "packaged_physical_combined_fuel_PJ": physical_fuel,
                    "packaged_physical_combined_ratio": physical_ratio,
                    "matches_allocated_stem_fuel": matches,
                    "electricity_activity": power_activity,
                    "electricity_fuel_suppliers": power_suppliers,
                    "heat_activity": heat_activity,
                    "heat_fuel_suppliers": heat_suppliers,
                    "passed": physical and matches is not False,
                }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("packages", nargs="+", type=Path)
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--scenario-data", required=True, type=Path)
    parser.add_argument("--fuel-specifications", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    config = yaml.safe_load(args.config.read_text())["production pathways"]
    fuels = yaml.safe_load(args.fuel_specifications.read_text())
    first_manifest = json.loads(args.packages[0].with_suffix(".build.json").read_text())
    import bw2data

    bw2data.projects.set_current(first_manifest["project"])
    allocations = source_allocations(first_manifest["source_db"])
    scenarios = pd.read_csv(args.scenario_data, float_precision="round_trip")
    frame = pd.DataFrame(
        row
        for package in args.packages
        for row in audit(package, config, scenarios, fuels, allocations)
    )
    if frame.empty or frame.duplicated(["scenario", "year", "pathway"]).any():
        raise ValueError("Missing or repeated CHP package coordinates")
    frame.to_csv(args.output, index=False)
    failed = int((~frame.passed).sum())
    print(f"Checked {len(frame)} combined CHP fuel balances. {failed} failed.")
    if failed:
        raise SystemExit(1)
