"""Select matching supplier identities and calendar-year interpolation weights."""

from bisect import bisect_left
from collections import defaultdict

from bw2data.backends import ActivityDataset
import numpy as np
import pandas as pd


IDENTITY = ["name", "product", "location", "unit"]
SOURCE = ["inventory_database", "code"]
REQUEST = [*SOURCE, "event_year"]


def suppliers_by_edition(editions, requested):
    candidates = {}
    model = ActivityDataset
    for database in editions.values():
        by_identity = defaultdict(list)
        for code, name, product, location, data in model.select(
            model.code, model.name, model.product, model.location, model.data
        ).where(model.database == database).tuples().iterator():
            identity = name, product or "", location or "", data.get("unit", "")
            if identity in requested:
                by_identity[identity].append(code)
        candidates[database] = by_identity
    return candidates


def matched_code(candidates, source_code):
    if source_code in candidates:
        return source_code
    if len(candidates) == 1:
        return candidates[0]
    return ""


def interpolate_demands(rows, editions):
    """Return weighted endpoint demands and a lookup for every original scored line."""
    years = sorted(editions)
    scored = rows.loc[rows.included & rows.is_linked]
    tech = scored.loc[~scored.is_biosphere]
    requests = tech[[*REQUEST, *IDENTITY]].drop_duplicates()
    if requests.duplicated(REQUEST).any():
        raise ValueError("Conflicting supplier identity in interpolation request")
    candidates = suppliers_by_edition(editions, set(tech[IDENTITY].itertuples(index=False, name=None)))
    for source, code, _, *identity in requests.itertuples(index=False, name=None):
        if code not in candidates[source][tuple(identity)]:
            raise ValueError(f"Source identity does not resolve in {source}/{code}")

    selections = []
    for source, code, year, *identity in requests.itertuples(index=False, name=None):
        record = {**dict(zip(REQUEST, (source, code, year), strict=True)),
                  **dict(zip(IDENTITY, identity, strict=True)), "basis": "undated source edition",
                  "lower_database": source, "lower_code": code, "upper_database": source, "upper_code": code,
                  "upper_weight": 0.0, "unresolved_editions": ""}
        if pd.notna(year):
            clamped = max(years[0], min(years[-1], year))
            offset = bisect_left(years, clamped)
            upper = years[offset]
            lower = upper if upper == clamped else years[offset - 1]
            pair = [editions[lower], editions[upper]]
            codes = [matched_code(candidates[database][tuple(identity)], code) for database in pair]
            unresolved = {database for database, match in zip(pair, codes, strict=True) if not match}
            if unresolved:
                record.update(basis="source edition fallback", unresolved_editions="; ".join(sorted(unresolved)))
            else:
                record.update(lower_database=pair[0], lower_code=codes[0], upper_database=pair[1], upper_code=codes[1])
                if lower < upper:
                    record.update(basis="linear interpolation", upper_weight=(year - lower) / (upper - lower))
                elif year != clamped:
                    record["basis"] = "boundary edition held"
                else:
                    record["basis"] = "exact calendar edition"
        selections.append(record)

    plan = pd.DataFrame(selections)
    plan["event_year"] = plan.event_year.astype("Int64")
    expanded = tech.merge(plan.drop(columns=IDENTITY), on=REQUEST, validate="many_to_one", how="left")
    if len(expanded) != len(tech) or expanded.basis.isna().any():
        raise ValueError("Incomplete interpolation plan")
    counts = expanded.groupby(["basis", "phase"], sort=True).size().rename("scoring_ledger_rows").reset_index()
    weighted = [rows.loc[~(rows.included & rows.is_linked & ~rows.is_biosphere)]]
    for side, weights in (("lower", 1 - expanded.upper_weight), ("upper", expanded.upper_weight)):
        active = weights.gt(0)
        endpoint = expanded.loc[active, rows.columns].copy()
        endpoint["inventory_database"] = expanded.loc[active, f"{side}_database"]
        endpoint["code"] = expanded.loc[active, f"{side}_code"]
        endpoint[["scheduled_amount", "amount_per_bundle"]] = endpoint[["scheduled_amount", "amount_per_bundle"]].mul(
            weights[active], axis=0)
        weighted.append(endpoint)
    for field in ("scheduled_amount", "amount_per_bundle"):
        before = tech.groupby("phase")[field].sum()
        after = pd.concat(weighted[1:]).groupby("phase")[field].sum()
        np.testing.assert_allclose(before, after, rtol=1e-12, atol=1e-14)
    return pd.concat(weighted, ignore_index=True), plan, counts


def verify_reference_directions(plan, unit_scores):
    directions = unit_scores.set_index(SOURCE).reference_direction
    original = directions.reindex(pd.MultiIndex.from_frame(plan[SOURCE])).to_numpy()
    for side in ("lower", "upper"):
        target = directions.reindex(pd.MultiIndex.from_frame(plan[[f"{side}_database", f"{side}_code"]])).to_numpy()
        if not np.array_equal(original, target):
            raise ValueError(f"Missing supplier or changed waste/production reference direction at the {side} endpoint")
