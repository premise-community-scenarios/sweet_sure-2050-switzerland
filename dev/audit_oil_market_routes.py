#!/usr/bin/env python3
"""Audit Swiss oil-heat suppliers in the published Pathways packages."""

import argparse
import json
from pathlib import Path
from zipfile import ZipFile

import pandas as pd
import yaml


def audit_scenario(build, scenario):
    root = build / "scenarios" / scenario
    demand = pd.read_csv(root / "pathways_temp/scenario_data/scenario_data.csv")
    package = build / "packages" / f"remind-SSP2-PkBudg1000-stem-{scenario}.zip"
    rows = []
    oil = demand[
        demand.region.eq("CH")
        & demand.variables.str.startswith("EXT - 0 - FE_")
        & demand.variables.str.contains("(?:light|heavy)_fuel_oil", case=False)
        & demand.value.gt(1e-12)
    ]
    with ZipFile(package) as archive:
        mapping = yaml.safe_load(archive.read("mapping/mapping.yaml"))
        members = archive.namelist()
        for year in sorted(oil.year.unique()):
            (member,) = [
                name
                for name in members
                if name.endswith(f"/{int(year)}/A_matrix.csv")
            ]
            a = pd.read_csv(
                archive.open(member), sep=";", float_precision="round_trip"
            )
            nodes = pd.read_csv(
                archive.open(member.replace("A_matrix.csv", "A_matrix_index.csv")),
                sep=";",
            )

            def node(name, product, unit, location):
                matches = nodes[
                    nodes.name.eq(name)
                    & nodes["reference product"].eq(product)
                    & nodes.unit.eq(unit)
                    & nodes.location.eq(location)
                ]
                if len(matches) != 1:
                    raise ValueError(
                        f"{scenario}/{year}: expected one node for "
                        f"{name} / {product} / {unit} / {location}, found {len(matches)}"
                    )
                return matches.iloc[0]

            for item in oil[oil.year.eq(year)].to_dict("records"):
                spec = mapping[item["variables"]]
                fuel = (
                    "light fuel oil"
                    if "light_fuel_oil" in item["variables"]
                    else "heavy fuel oil"
                )
                supply_variable = (
                    "EXT - 0 - light_fuel_oil"
                    if fuel == "light fuel oil"
                    else "EXT - 0 - heavy fuel oil"
                )
                supply_rows = demand[
                    demand.region.eq("CH")
                    & demand.year.eq(year)
                    & demand.variables.eq(supply_variable)
                ]
                if len(supply_rows) != 1:
                    raise ValueError(
                        f"{scenario}/{year}: expected one pathway supply row for "
                        f"{supply_variable}, found {len(supply_rows)}"
                    )
                pathway_supply = supply_rows.iloc[0]
                sps_name = f"market for {fuel} (SPS)"
                market_available = bool(
                    (
                        nodes.name.eq(sps_name)
                        & nodes["reference product"].eq(fuel)
                        & nodes.unit.eq("kilogram")
                        & nodes.location.eq("CH")
                    ).any()
                )
                market_expected = float(pathway_supply.value) > 1e-12
                if market_expected != market_available:
                    raise ValueError(
                        f"{scenario}/{year}: {fuel} supply and SPS market availability disagree"
                    )

                for dataset in spec["dataset"]:
                    wrapper = node(
                        dataset["name"],
                        dataset["reference product"],
                        dataset["unit"],
                        "CH",
                    )
                    wrapper_inputs = a[
                        a["index of activity"].eq(wrapper["index"])
                        & a["index of product"].ne(wrapper["index"])
                        & a.value.ne(0)
                    ].merge(
                        nodes,
                        left_on="index of product",
                        right_on="index",
                        suffixes=("", "_provider"),
                    )
                    heat = wrapper_inputs[
                        wrapper_inputs.name.str.startswith("heat production,")
                        & wrapper_inputs.location.eq("CH")
                    ]
                    if len(heat) != 1:
                        raise ValueError(
                            f"{scenario}/{year}: expected one CH heat supplier for "
                            f"{item['variables']}, found {len(heat)}"
                        )
                    supplier = heat.iloc[0]
                    fuel_inputs = a[
                        a["index of activity"].eq(supplier["index of product"])
                        & a["index of product"].ne(supplier["index of product"])
                        & a.value.ne(0)
                    ].merge(
                        nodes,
                        left_on="index of product",
                        right_on="index",
                        suffixes=("", "_provider"),
                    )
                    fuel_inputs = fuel_inputs[
                        fuel_inputs["reference product"].eq(fuel)
                        & fuel_inputs.unit.eq("kilogram")
                    ]
                    if len(fuel_inputs) != 1:
                        raise ValueError(
                            f"{scenario}/{year}: expected one {fuel} input from "
                            f"{supplier['name']}, found {len(fuel_inputs)}"
                        )
                    provider = fuel_inputs.iloc[0]
                    passed = (
                        provider["name"] == sps_name
                        and provider.location == "CH"
                        if market_available
                        else provider["name"] != sps_name
                    )
                    rows.append(
                        {
                            "scenario": scenario,
                            "year": int(year),
                            "stem_variable": item["variables"],
                            "stem_demand": float(item["value"]),
                            "stem_demand_unit": item["unit"],
                            "pathway_supply_variable": supply_variable,
                            "pathway_supply": float(pathway_supply.value),
                            "pathway_supply_unit": pathway_supply.unit,
                            "wrapper": dataset["name"],
                            "heat_supplier": supplier["name"],
                            "heat_supplier_product": supplier["reference product"],
                            "heat_supplier_location": supplier.location,
                            "heat_supplier_amount_per_wrapper": float(supplier.value),
                            "fuel": fuel,
                            "fuel_supplier": provider["name"],
                            "fuel_supplier_product": provider["reference product"],
                            "fuel_supplier_location": provider.location,
                            "fuel_amount_per_heat_activity": float(provider.value),
                            "sps_market_exists_in_CH": market_available,
                            "expected_supplier": (
                                f"{sps_name} in CH"
                                if market_available
                                else "generic ecoinvent fallback; no Swiss STEM market"
                            ),
                            "passed": bool(passed),
                            "interpretation": (
                                "Swiss heating demand uses the scenario-specific Swiss oil market."
                                if market_available
                                else "Swiss heating demand uses the generic ecoinvent fallback because the STEM oil supply is zero and the Swiss market is absent; no synthetic imports were added."
                            ),
                        }
                    )
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--scenarios", nargs="+", required=True)
    args = parser.parse_args()
    rows = [
        row
        for scenario in args.scenarios
        for row in audit_scenario(args.build, scenario)
    ]
    if not rows:
        raise ValueError("No active oil demand routes were found")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(rows).sort_values(
        ["scenario", "year", "stem_variable", "fuel_supplier_location"]
    ).to_csv(args.output, index=False)
    failed = [row for row in rows if not row["passed"]]
    print(json.dumps({"rows": len(rows), "passed": len(rows) - len(failed), "failed": len(failed), "output": str(args.output)}, indent=2))
    if failed:
        raise ValueError(f"Oil-market route audit failed for {len(failed)} active rows")


if __name__ == "__main__":
    main()
