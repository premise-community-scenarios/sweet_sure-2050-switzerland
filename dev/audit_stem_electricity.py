"""Check Swiss grid purchases and losses directly in the exported A matrices."""

import argparse
from collections import defaultdict
import json
from pathlib import Path
from zipfile import ZipFile

import numpy as np
import pandas as pd
import yaml

GRID = "market for electricity, {voltage} voltage (SPS)"
RTOL = 2e-6
ATOL = 1e-12


def identity(name, product, unit):
    return name.lower(), product, unit


def audit_package(package, config, source):
    manifest = json.loads(package.with_suffix(".build.json").read_text())
    scenario = manifest["scenario"]
    columns = [column for column in source if column.isdigit()]
    years = list(map(int, columns))
    data = source.loc[source.scenario.eq(scenario) & source.region.eq("CH")].set_index(
        "variables"
    )

    def volume(pathway, year):
        variable = config["production pathways"][pathway]["production volume"][
            "variable"
        ]
        return float(
            np.interp(year, years, data.loc[variable, columns].to_numpy(float))
        )

    records = []
    with ZipFile(package) as archive:
        mapping = yaml.safe_load(archive.read("mapping/mapping.yaml"))
        for year in manifest["years"]:
            (member,) = [
                path
                for path in archive.namelist()
                if path.endswith(f"/{year}/A_matrix.csv")
            ]
            index = pd.read_csv(
                archive.open(member.replace("A_matrix.csv", "A_matrix_index.csv")),
                sep=";",
            )
            matrix = pd.read_csv(
                archive.open(member),
                sep=";",
                usecols=["index of activity", "index of product", "value", "flip"],
                float_precision="round_trip",
            )
            for voltage in ("high", "medium", "low"):
                market_name = GRID.format(voltage=voltage)
                (spec,) = [
                    entry for entry in config["markets"] if entry["name"] == market_name
                ]
                market_index = index.loc[
                    index.name.eq(market_name)
                    & index.location.eq("CH")
                    & index["reference product"].eq(spec["reference product"])
                    & index.unit.eq("kilowatt hour"),
                    "index",
                ].item()
                column = matrix.loc[matrix["index of activity"].eq(market_index)]
                production = column.loc[column.flip.eq(0), "value"].item()
                assert production == 1, (scenario, year, market_name, production)
                exchanges = column.loc[column.flip.eq(1)].merge(
                    index, left_on="index of product", right_on="index"
                )
                electricity = exchanges.loc[
                    exchanges.unit.eq("kilowatt hour")
                    & exchanges["reference product"].str.startswith("electricity,")
                    & exchanges.value.ne(0)
                ]
                actual = defaultdict(float)
                places = defaultdict(set)
                for name, product, unit, location, amount in electricity[
                    ["name", "reference product", "unit", "location", "value"]
                ].itertuples(index=False, name=None):
                    key = identity(name, product, unit)
                    actual[key] += float(amount)
                    places[key].add(location)
                shares = {
                    pathway: volume(pathway, year) for pathway in spec["includes"]
                }
                total = sum(shares.values())
                assert total > 0, (scenario, year, market_name)
                expected = defaultdict(float)
                origins = defaultdict(list)
                for pathway, amount in shares.items():
                    if not amount:
                        continue
                    mapped = mapping[f"EXT - 0 - {pathway}"]["dataset"]
                    matches = {
                        identity(row["name"], row["reference product"], row["unit"])
                        for row in mapped
                    } & actual.keys()
                    if len(matches) == 1:
                        key = next(iter(matches))
                    else:
                        assert len(mapped) == 1, (
                            scenario,
                            year,
                            market_name,
                            pathway,
                            mapped,
                            matches,
                        )
                        (row,) = mapped
                        key = identity(
                            row["name"], row["reference product"], row["unit"]
                        )
                    expected[key] += amount / total
                    origins[key].append(pathway)
                for extra in spec.get("add", []):
                    product = extra.get("reference product", "")
                    if extra["name"].startswith(
                        "market for electricity,"
                    ) and product.startswith("electricity,"):
                        key = identity(extra["name"], product, "kilowatt hour")
                        expected[key] += extra["amount"]
                        origins[key].append("configured voltage conversion losses")
                for key in sorted(actual.keys() | expected.keys()):
                    supplied, target = actual[key], expected[key]
                    supplier_locations = places[key]
                    records.append(
                        {
                            "scenario": scenario,
                            "year": year,
                            "market": market_name,
                            "supplier": key[0],
                            "reference_product": key[1],
                            "unit": key[2],
                            "locations": "|".join(sorted(supplier_locations)),
                            "pathways": "|".join(origins[key]),
                            "expected_kwh_per_kwh": target,
                            "actual_kwh_per_kwh": supplied,
                            "rtol": RTOL,
                            "atol": ATOL,
                            "passed": bool(
                                np.isclose(supplied, target, rtol=RTOL, atol=ATOL)
                            )
                            and (not supplied or supplier_locations == {"CH"}),
                        }
                    )
    return records


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("packages", nargs="+", type=Path)
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--scenario-data", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    config = yaml.safe_load(args.config.read_text())
    source = pd.read_csv(args.scenario_data, float_precision="round_trip")
    results = pd.DataFrame(
        [row for path in args.packages for row in audit_package(path, config, source)]
    )
    results.to_csv(args.output, index=False)
    if failures := int((~results.passed).sum()):
        raise SystemExit(
            f"{failures} out of {len(results)} electricity exchange checks failed. See {args.output}."
        )
    print(f"Passed {len(results)} electricity supply and voltage-loss checks.")
