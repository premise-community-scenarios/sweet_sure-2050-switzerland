"""Back-calculate representative process efficiencies from exported exchanges."""

import argparse
import json
from pathlib import Path
from zipfile import ZipFile

import numpy as np
import pandas as pd
import yaml

try:
    from .stem_fuel_cells import district_gas_chp_balances, district_gas_chp_efficiency
except ImportError:
    from stem_fuel_cells import district_gas_chp_balances, district_gas_chp_efficiency

POWER_PATHWAYS = ("gas (CCGT)", "gas (OCGT)", "gas (CHP DH)", "gas (fuel cell DH)")
HYDROGEN_PATHWAYS = (
    "hydrogen, PEM, small (domestic)",
    "hydrogen, PEM, large (domestic)",
)
BATTERY_PATHWAYS = tuple(
    f"battery ({kind})"
    for kind in (
        "large",
        "medium",
        "industry",
        "services",
        "single family",
        "multi family",
    )
)
STORAGE_PATHWAYS = ("hydro (pumped storage)", *BATTERY_PATHWAYS)


def audit(package, config, source, gas_lhv, hydrogen_lhv):
    manifest = json.loads(package.with_suffix(".build.json").read_text())
    scenario = manifest["scenario"]
    adjustments = json.loads(package.with_suffix(".efficiencies.json").read_text())
    allocations = {
        (row["year"], row["activity"]): row.get("allocation_factor", 1.0)
        for row in adjustments
    }
    result = []
    data = source[source.scenario.eq(scenario) & source.region.eq("CH")].set_index(
        "variables"
    )
    columns = [name for name in source if name.isdigit()]
    years = list(map(int, columns))
    chp_balances = (
        district_gas_chp_balances(data.reset_index())
        if data.index.str.startswith("Efficiency of CHP (useful output)|").any()
        else {}
    )

    def value(variable, year):
        return float(
            np.interp(year, years, data.loc[variable, columns].to_numpy(float))
        )

    with ZipFile(package) as archive:
        mapping = yaml.safe_load(archive.read("mapping/mapping.yaml"))
        for year in manifest["years"]:
            (member,) = [
                name
                for name in archive.namelist()
                if name.endswith(f"/{year}/A_matrix.csv")
            ]
            a = pd.read_csv(
                archive.open(member),
                sep=";",
                float_precision="round_trip",
                usecols=["index of activity", "index of product", "value", "flip"],
            )
            nodes = pd.read_csv(
                archive.open(member.replace("A_matrix.csv", "A_matrix_index.csv")),
                sep=";",
            )
            for pathway in (
                *POWER_PATHWAYS,
                *HYDROGEN_PATHWAYS,
                *STORAGE_PATHWAYS,
                "DH_heat_pump",
            ):
                settings = config["production pathways"][pathway]
                efficiency_variable = next(
                    iter(settings.get("efficiency", [])), {}
                ).get("variable")
                chp = efficiency_variable in chp_balances
                output_volume = value(settings["production volume"]["variable"], year)
                descriptors = mapping[f"EXT - 0 - {pathway}"]["dataset"]
                identities = {
                    (row["name"], row["reference product"], row["unit"])
                    for row in descriptors
                }
                selected = nodes[nodes.location.eq("CH")]
                match = selected.loc[
                    [
                        row in identities
                        for row in selected[
                            ["name", "reference product", "unit"]
                        ].itertuples(index=False, name=None)
                    ]
                ]
                if match.empty and output_volume == 0:
                    continue
                if len(match) != 1:
                    raise ValueError(
                        f"Expected one Swiss activity for {scenario}/{year}/{pathway}"
                    )
                activity = match.iloc[0]
                column = a[a["index of activity"].eq(activity["index"])]
                output = float(column[column.flip.eq(0)].value.item())
                inputs = column[column.flip.eq(1)].merge(
                    nodes, left_on="index of product", right_on="index"
                )
                if pathway in POWER_PATHWAYS:
                    inputs = inputs[
                        inputs["reference product"].str.startswith(
                            ("natural gas", "gas")
                        )
                        & inputs.unit.eq("cubic meter")
                    ]
                    output_energy = (
                        3.6 * output * (1.0 if chp else allocations.get((year, activity["name"]), 1.0))
                    )
                    input_energy = gas_lhv * inputs.value.sum()
                    routing = (
                        inputs.name.eq("market for methane (SPS)").all()
                        and inputs.location.eq("CH").all()
                    )
                    physical_name = (
                        "useful output per allocated fuel on gas LHV basis"
                        if chp
                        else "allocation-corrected electrical efficiency on gas LHV basis"
                    )
                else:
                    inputs = inputs[
                        inputs["reference product"].str.startswith("electricity,")
                        & inputs.unit.eq("kilowatt hour")
                    ]
                    input_energy = 3.6 * inputs.value.sum()
                    output_energy = (
                        hydrogen_lhv
                        if pathway in HYDROGEN_PATHWAYS
                        else 1.0 if pathway == "DH_heat_pump" else 3.6
                    ) * output
                    routing = (
                        inputs.name.str.endswith("(SPS)").all()
                        and inputs.location.eq("CH").all()
                    )
                    physical_name = (
                        "hydrogen LHV efficiency"
                        if pathway in HYDROGEN_PATHWAYS
                        else (
                            "coefficient of performance"
                            if pathway == "DH_heat_pump"
                            else "electricity round-trip efficiency"
                        )
                    )
                efficiency = output_energy / input_energy if input_energy > 0 else None
                target = (
                    district_gas_chp_efficiency(chp_balances[efficiency_variable], year)
                    if chp
                    else value(efficiency_variable, year) if efficiency_variable else None
                )
                target_matches = (
                    target is None
                    or target == 0
                    or (
                        efficiency is not None
                        and bool(np.isclose(efficiency, target, rtol=2e-6, atol=1e-12))
                    )
                )
                physical = efficiency is not None and (
                    efficiency >= 1
                    if pathway == "DH_heat_pump"
                    else 0 < efficiency <= 1
                )
                result.append(
                    {
                        "scenario": scenario,
                        "year": year,
                        "pathway": pathway,
                        "activity": activity["name"],
                        "reference_product": activity["reference product"],
                        "unit": activity.unit,
                        "volume_PJ": output_volume,
                        "ratio_definition": physical_name,
                        "output_MJ_on_ratio_basis": output_energy,
                        "input_MJ": input_energy,
                        "actual_ratio": efficiency,
                        "stem_target": target,
                        "target_matches": target_matches,
                        "ratio_physical": physical,
                        "swiss_market_routing": routing,
                        "suppliers": " | ".join(
                            f"{row['name']} / {row['location']}"
                            for _, row in inputs.iterrows()
                        ),
                        "tolerance_relative": 2e-6,
                        "passed": output_volume == 0
                        or (routing and physical and target_matches),
                    }
                )
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("packages", nargs="+", type=Path)
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--scenario-data", required=True, type=Path)
    parser.add_argument("--fuel-specifications", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    config = yaml.safe_load(args.config.read_text())
    fuels = yaml.safe_load(args.fuel_specifications.read_text())
    source = pd.read_csv(args.scenario_data, float_precision="round_trip")
    findings = pd.DataFrame(
        [
            row
            for path in args.packages
            for row in audit(
                path,
                config,
                source,
                fuels["natural gas"]["lhv"]["value"],
                fuels["hydrogen"]["lhv"]["value"],
            )
        ]
    )
    findings.to_csv(args.output, index=False)
    failed = int((~findings.passed).sum())
    print(
        f"Checked {len(findings)} ratios and supply routes. Active discrepancies: {failed}."
    )
    raise SystemExit(bool(failed))
