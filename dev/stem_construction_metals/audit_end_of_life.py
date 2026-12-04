"""Trace potential retirement exchanges in the construction reference database."""

import csv
import json
import re

import bw2data as bd

from map_construction import LIFECYCLE, RUN, WINDOW, write_csv

LIFETIME = re.compile(
    r".{0,45}\b(?:life\s*time|service life|years of operation|km per year|yearly mileage)\b.{0,70}",
    re.I,
)
WASTE = re.compile(r"\b(?:scrap|waste|recycling)\b", re.I)


def read_csv(path):
    with path.open(newline="", encoding="utf-8") as stream:
        return list(csv.DictReader(stream))


def activity_fields(node):
    return {
        "name": node["name"],
        "product": node["reference product"],
        "location": node["location"],
        "unit": node["unit"],
        "code": node.key[1],
    }


def main():
    mapping = RUN / "construction_mapping"
    crosswalk = read_csv(mapping / "stem_construction_crosswalk.csv")
    components = read_csv(mapping / "construction_components.csv")
    catalogue = json.loads((RUN / "brightway/databases.json").read_text())
    anchor, = [
        row["database"] for row in catalogue["databases"]
        if row["scenario"] == "SPS1_bas0" and row["year"] == WINDOW[0]
    ]
    bd.projects.set_current(catalogue["project"], writable=False)
    active = {row["equipment"] for row in crosswalk if row["has_positive_additions"] == "True"}
    candidates = []
    source_metadata = []
    for row in components:
        equipment = row["equipment"]
        if equipment not in active:
            continue
        if row["reference_scenario"] != anchor or not row["reference_code"]:
            raise ValueError(f"Missing {anchor} activity key for {equipment}")
        node = bd.get_node(database=anchor, code=row["reference_code"])
        component = {"equipment": equipment, "database": anchor, **activity_fields(node)}
        comment = " ".join((node.get("comment") or "").split())
        source_metadata.append({
            **component,
            "lifetime_comment_snippets": " | ".join(match[0] for match in LIFETIME.finditer(comment)),
        })
        for exchange in node.technosphere():
            supplier = exchange.input
            name = supplier["name"]
            if not (LIFECYCLE.search(name) or WASTE.search(name)):
                continue
            candidates.append({
                **component,
                **{f"provider_{key}": value for key, value in activity_fields(supplier).items()},
                "provider_database": supplier.key[0],
                "source_amount": exchange["amount"],
                "component_quantity_per_bundle": row["quantity_per_bundle"],
                "exchange_comment": " ".join((exchange.get("comment") or "").split()),
            })

    direct_components = {row["equipment"] for row in source_metadata}
    with_candidates = {row["equipment"] for row in candidates}
    with_lifetime_text = {row["equipment"] for row in source_metadata if row["lifetime_comment_snippets"]}
    coverage = [{
        "group": row["group"],
        "stem_variable": row["stem_variable"],
        "equipment": row["equipment"],
        "positive_additions": row["has_positive_additions"],
        "construction_recipe": row["initial_build_recipe"],
        "direct_component_inspected": row["equipment"] in direct_components,
        "has_candidate_exchange": row["equipment"] in with_candidates,
        "has_lifetime_comment": row["equipment"] in with_lifetime_text,
    } for row in crosswalk]
    out = RUN / "end_of_life"
    out.mkdir(exist_ok=True)
    write_csv(out / "direct_exchange_candidates.csv", candidates)
    write_csv(out / "component_source_metadata.csv", source_metadata)
    write_csv(out / "stem_retirement_screening.csv", coverage)
    print(f"Screened {len(coverage)} STEM variables and identified {len(candidates)} candidate exchanges.")


if __name__ == "__main__":
    main()
