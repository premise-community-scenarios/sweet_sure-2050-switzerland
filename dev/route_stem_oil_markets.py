"""Bind Swiss residential light-oil boilers to the active STEM import market."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
from zipfile import ZipFile

import pandas as pd


HEAT_NAME = "heat production, light fuel oil, at boiler 10kW condensing, non-modulating"
HEAT_PRODUCT = "heat, central or small-scale, other than natural gas"
MARKET_NAME = "market for light fuel oil (SPS)"
FUEL_PRODUCT = "light fuel oil"


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def read_rows(archive, member):
    with ZipFile(archive) as zf:
        return zf.read(member)


def matrix_patch(content, activity_index, old_product_index, new_product_index):
    lines = content.splitlines(keepends=True)
    header = lines[0].decode("utf-8").rstrip("\r\n").split(";")
    activity_col = header.index("index of activity")
    product_col = header.index("index of product")
    flip_col = header.index("flip")
    changed = 0
    result = [lines[0]]
    for raw in lines[1:]:
        fields = raw.decode("utf-8").rstrip("\r\n").split(";")
        if (
            fields[activity_col] == str(activity_index)
            and fields[product_col] == str(old_product_index)
            and fields[flip_col] == "1"
        ):
            fields[product_col] = str(new_product_index)
            ending = b"\r\n" if raw.endswith(b"\r\n") else b"\n" if raw.endswith(b"\n") else b""
            result.append(";".join(fields).encode("utf-8") + ending)
            changed += 1
        else:
            result.append(raw)
    return b"".join(result), changed


def update_zip_member(archive, member, content, temp_root):
    target = temp_root / member
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(content)
    now = time.time() + 3
    os.utime(target, (now, now))
    subprocess.run(
        ["/usr/bin/zip", "-q", "-u", str(archive), member],
        cwd=temp_root,
        check=True,
    )
    with ZipFile(archive) as zf:
        if zf.read(member) != content:
            raise ValueError(f"Updated package member failed verification: {archive}::{member}")


def inspect_and_patch(archive, scenario_data, scenario, apply, temp_root):
    data = pd.read_csv(scenario_data, float_precision="round_trip")
    data = data.loc[
        data.pathway.eq(f"SSP2-PkBudg1000 - {scenario}")
        & data.region.eq("CH")
        & data.variables.eq("EXT - 0 - light_fuel_oil")
    ]
    if data.empty or data.year.duplicated().any():
        raise ValueError(f"Missing or duplicate Swiss light-oil supply rows: {scenario}")
    supply = {int(row.year): float(row.value) for row in data.itertuples()}
    changes, years = [], []
    with ZipFile(archive) as zf:
        members = set(zf.namelist())
        matrix_members = sorted(
            name for name in members if name.endswith("/A_matrix.csv")
        )
        if len(matrix_members) != 7:
            raise ValueError(f"Expected seven matrix years in {archive}, found {len(matrix_members)}")
        for matrix_member in matrix_members:
            year = int(matrix_member.split("/")[-2])
            index_member = matrix_member.replace("A_matrix.csv", "A_matrix_index.csv")
            nodes = pd.read_csv(zf.open(index_member), sep=";")
            market = nodes.loc[
                nodes.name.eq(MARKET_NAME)
                & nodes["reference product"].eq(FUEL_PRODUCT)
                & nodes.unit.eq("kilogram")
                & nodes.location.eq("CH")
            ]
            expected_market = supply.get(year, 0.0) > 1e-12
            if expected_market != (len(market) == 1):
                raise ValueError(
                    f"{scenario}/{year}: STEM supply {supply.get(year)} PJ and "
                    f"Swiss market count {len(market)} disagree"
                )
            if len(market) > 1:
                raise ValueError(f"{scenario}/{year}: repeated Swiss light-oil market")
            years.append(
                {
                    "year": year,
                    "stem_light_oil_supply_PJ": supply.get(year, 0.0),
                    "market_available": bool(len(market)),
                    "changed_exchanges": 0,
                }
            )
            if not expected_market:
                continue
            heat = nodes.loc[
                nodes.name.eq(HEAT_NAME)
                & nodes["reference product"].eq(HEAT_PRODUCT)
                & nodes.unit.eq("megajoule")
                & nodes.location.eq("CH")
            ]
            if len(heat) != 1:
                raise ValueError(f"{scenario}/{year}: expected one Swiss residential oil boiler")
            fuel_nodes = nodes.loc[
                nodes["reference product"].eq(FUEL_PRODUCT)
                & nodes.unit.eq("kilogram")
            ]
            matrix = zf.read(matrix_member)
            lines = matrix.splitlines(keepends=True)
            header = lines[0].decode("utf-8").rstrip("\r\n").split(";")
            activity_col = header.index("index of activity")
            product_col = header.index("index of product")
            flip_col = header.index("flip")
            activity_index = int(heat["index"].item())
            market_index = int(market["index"].item())
            edges = []
            for line_number, raw in enumerate(lines[1:], start=1):
                fields = raw.decode("utf-8").rstrip("\r\n").split(";")
                if fields[activity_col] == str(activity_index) and fields[flip_col] == "1":
                    provider = fuel_nodes.loc[
                        fuel_nodes["index"].eq(int(fields[product_col]))
                    ]
                    if not provider.empty:
                        edges.append((line_number, int(fields[product_col]), provider.iloc[0]))
            if len(edges) != 1:
                raise ValueError(
                    f"{scenario}/{year}: expected one residential oil-fuel exchange, found {len(edges)}"
                )
            line_number, old_index, old_provider = edges[0]
            if old_index == market_index:
                continue
            if old_provider["name"] != "market for light fuel oil":
                raise ValueError(
                    f"{scenario}/{year}: unexpected supplier before reroute: "
                    f"{old_provider['name']} / {old_provider.location}"
                )
            patched, count = matrix_patch(
                matrix, activity_index, old_index, market_index
            )
            if count != 1:
                raise ValueError(f"{scenario}/{year}: expected one matrix link update, got {count}")
            years[-1]["changed_exchanges"] = count
            changes.append(
                {
                    "year": year,
                    "activity": HEAT_NAME,
                    "activity_index": activity_index,
                    "old_supplier": old_provider["name"],
                    "old_supplier_location": old_provider.location,
                    "new_supplier": MARKET_NAME,
                    "new_supplier_location": "CH",
                    "matrix_member": matrix_member,
                    "matrix_line": line_number + 1,
                }
            )
            if apply:
                update_zip_member(archive, matrix_member, patched, temp_root)
    if apply:
        with ZipFile(archive) as zf:
            if zf.testzip() is not None:
                raise ValueError(f"Updated package failed ZIP integrity check: {archive}")
    return changes, years


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, required=True)
    parser.add_argument("--scenarios", nargs="+", required=True)
    parser.add_argument("--apply", action="store_true", help="Rewrite package links; default is audit-only")
    args = parser.parse_args()
    build = args.build.resolve()
    all_changes, summaries = [], []
    with tempfile.TemporaryDirectory(prefix="stem-oil-route-") as temporary:
        temp_root = Path(temporary)
        for scenario in args.scenarios:
            basename = f"remind-SSP2-PkBudg1000-stem-{scenario}"
            source_archive = build / "scenarios" / scenario / f"{basename}.zip"
            scenario_data = build / "scenarios" / scenario / "pathways_temp/scenario_data/scenario_data.csv"
            changes, years = inspect_and_patch(
                source_archive, scenario_data, scenario, args.apply, temp_root
            )
            if args.apply:
                public_archive = build / "packages" / f"{basename}.zip"
                shutil.copy2(source_archive, public_archive)
                package_hash = digest(public_archive)
                revision = {
                    "name": "route_stem_oil_markets.py",
                    "script_sha256": digest(Path(__file__).resolve()),
                    "scenario": scenario,
                    "package_sha256": package_hash,
                    "changed_exchanges": changes,
                    "year_checks": years,
                }
                for base in (build / "scenarios" / scenario, build / "packages"):
                    manifest = base / f"{basename}.build.json"
                    if not manifest.is_file():
                        raise FileNotFoundError(manifest)
                    data = json.loads(manifest.read_text())
                    data["package"] = str(base / f"{basename}.zip")
                    data["package_sha256"] = package_hash
                    data.setdefault("post_build_transformations", []).append(revision)
                    manifest.write_text(json.dumps(data, indent=2) + "\n")
                progress_path = build / "progress.json"
                progress = json.loads(progress_path.read_text())
                entry = progress["scenarios"][scenario]
                entry["package_sha256"] = package_hash
                entry.setdefault("post_build_transformations", []).append(revision)
                progress.setdefault("post_build_transformations", []).append(revision)
                progress["updated_at"] = pd.Timestamp.now(tz="UTC").isoformat()
                progress_path.write_text(json.dumps(progress, indent=2) + "\n")
                scenario_report = build / "scenarios" / scenario / f"{basename}.oil_route_transform.json"
                scenario_report.write_text(json.dumps(revision, indent=2) + "\n")
            all_changes.extend(changes)
            summaries.append({"scenario": scenario, "changes": len(changes), "years": years})
    print(json.dumps({"applied": args.apply, "changed_links": len(all_changes), "scenarios": summaries}, indent=2))


if __name__ == "__main__":
    main()
