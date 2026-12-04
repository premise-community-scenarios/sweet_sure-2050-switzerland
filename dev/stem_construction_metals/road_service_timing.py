"""Allocate lifetime road maintenance using annual STEM distance per vehicle."""

from bisect import bisect_right
from functools import lru_cache
from math import fsum, isfinite

from build_maintenance_register import read
from map_construction import HERE, WINDOW


ROADS = {
    "Cars": "Cars mileage",
    "Urban buses": "Urban buses mileage",
    "Coaches": "Coaches mileage",
    "Light duty vehicles": "Mileage in light duty vehicles",
    "Heavy duty vehicles": "Mileage in heavy duty vehicles",
}
STOCK_UNITS = {"Million": 1e6, "Thousand": 1e3}
MIN_FLEET = 10


class RoadServiceTiming:
    def __init__(self):
        rows = read(HERE / "inputs/stem_sps_baselines_full.csv")
        names = {f"{prefix} stock" for prefix in ROADS} | set(ROADS.values())
        self.years = sorted(int(field) for field in rows[0] if field.isdecimal() and int(field) >= WINDOW[0])
        self.rows = {}
        for row in rows:
            if row["variables"].split("|", 1)[0] not in names:
                continue
            key = row["scenario"], row["variables"].casefold()
            if key in self.rows:
                raise ValueError(f"Duplicate STEM road service input {key}")
            self.rows[key] = row

    def interpolate(self, row, year):
        index = bisect_right(self.years, year)
        low = self.years[index - 1]
        high = self.years[index] if index < len(self.years) else low
        first = float(row[str(low)])
        if low == high:
            return first
        last = float(row[str(high)])
        return first + (last - first) * (year - low) / (high - low)

    @lru_cache(maxsize=None)
    def distances(self, scenario, variable, first, last):
        family, _, detail = variable.partition(" stock additions|")
        stock = self.rows.get((scenario, f"{family} stock|{detail}".casefold()))
        mileage = self.rows.get((scenario, f"{ROADS[family]}|{detail}".casefold()))
        if stock is None or mileage is None or mileage["unit"].casefold() != "billion km/yr.":
            raise ValueError(f"Missing road stock or mileage input for {scenario}/{variable}")
        scale = STOCK_UNITS[stock["unit"]]
        valid = {}
        for year in range(first, last + 1):
            vehicles = self.interpolate(stock, year) * scale
            distance = self.interpolate(mileage, year) * 1e9
            if vehicles > MIN_FLEET and distance > 0 and isfinite(distance / vehicles):
                valid[year] = distance / vehicles
        return valid

    def weights(self, cohort, start, ages):
        if not ages:
            raise ValueError("A road service allocation must contain a service year")
        distance = self.distances(cohort["scenario"], cohort["stem_variable"], start + min(ages), start + max(ages))
        known = len(distance)
        mean = fsum(distance.values()) / known if known else 1.0
        weights = {age: distance.get(start + age, mean) for age in ages}
        basis = "Allocate the lifetime total by STEM kilometres per in-service vehicle. "
        if known != len(weights):
            basis += ("Use the cohort's mean for years without a positive mileage and a stock above 10 vehicles. "
                      if known else "No usable stock and mileage combination. Allocate the total evenly over active years. ")
        return weights, basis
