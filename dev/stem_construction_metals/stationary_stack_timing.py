"""Estimate stationary stack retirements from STEM full-load hours."""

from bisect import bisect_left
from collections import defaultdict
from itertools import accumulate
from math import ceil, isclose, isfinite

import numpy as np

from audit_end_of_life import read_csv
from extract_capacity import YEARS
from map_construction import HERE, WINDOW


def load_full_load_hours(variables):
    suffixes = {name: name.split("|", 1)[1] for name in variables}
    expected = {f"{series}|{suffix}": (name, series) for name, suffix in suffixes.items()
                for series in ("Electricity generation", "Electricity generation capacity")}
    series_by_cohort = defaultdict(dict)
    for row in read_csv(HERE / "inputs/stem_sps_baselines_full.csv"):
        if row["variables"] not in expected or row["region"] != "CH":
            continue
        name, series = expected[row["variables"]]
        unit = "PJ/yr." if series == "Electricity generation" else "GWe/yr."
        key = row["scenario"], name
        values = [float(row[str(year)]) for year in YEARS]
        if row["unit"] != unit or series in series_by_cohort[key] or any(not isfinite(v) or v < 0 for v in values):
            raise ValueError(f"Invalid STEM operating data for {key}: {series}")
        series_by_cohort[key][series] = values

    first, last = WINDOW
    years = range(first, last + 1)
    by_cohort = {}
    for key, series in series_by_cohort.items():
        generation = np.interp(years, YEARS, series["Electricity generation"])
        capacity = np.interp(years, YEARS, series["Electricity generation capacity"])
        hourly = {}
        for year, energy, capacity_gw in zip(years, generation, capacity, strict=True):
            if energy > 0 and capacity_gw <= 0:
                raise ValueError(f"Positive generation without capacity for {key} in {year}")
            value = energy * 1000 / (3.6 * capacity_gw) if capacity_gw else 0.0
            if value > 8760 + 1e-8:
                raise ValueError(f"Implausible full-load hours for {key} in {year}: {value}")
            hourly[year] = min(float(value), 8760)
        by_cohort[key] = hourly
    return by_cohort


def stack_retirements(hours, installation_year, plant_life, stack_life_hours):
    """Allocate hours across whole stacks before rounding the event ages to years."""
    if not isfinite(stack_life_hours) or stack_life_hours <= 0:
        raise ValueError(f"Invalid stack life in hours: {stack_life_hours}")
    last = max(hours)
    elapsed = list(accumulate(hours[min(last, installation_year + age)] for age in range(1, plant_life + 1)))
    total = elapsed[-1]
    nearest_limit = round(total / stack_life_hours) * stack_life_hours
    if isclose(total, nearest_limit, rel_tol=0, abs_tol=1e-8):
        total = nearest_limit
    fit_age = 0
    for number in range(1, max(1, ceil(total / stack_life_hours)) + 1):
        threshold = number * stack_life_hours
        exhausted = total >= threshold
        age = bisect_left(elapsed, threshold - 1e-8) + 1 if exhausted else plant_life
        yield {
            "stack_number": number, "fit_year": installation_year + fit_age, "retirement_age": age,
            "operating_equivalent_hours": min(total, threshold) - (number - 1) * stack_life_hours,
            "plant_equivalent_hours_at_year_end": elapsed[age - 1],
            "retirement_condition": "stack_hours_reached" if exhausted else "plant_retirement",
        }
        fit_age = age
