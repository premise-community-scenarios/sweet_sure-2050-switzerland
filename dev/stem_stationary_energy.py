"""Apply documented Swiss heat links after external providers exist."""

from contextlib import contextmanager
import json


LIGHT_OIL_HEAT_PROVIDER = (
    "heat production, light fuel oil, at boiler 10kW condensing, non-modulating",
    "heat, central or small-scale, other than natural gas",
    "CH",
    "megajoule",
)
LIGHT_OIL_SPS_MARKET = (
    "market for light fuel oil (SPS)",
    "light fuel oil",
    "CH",
    "kilogram",
)


def route_swiss_heat(database):
    providers = {}
    for ds in database:
        key = (ds["name"], ds["reference product"], ds["location"], ds["unit"])
        providers.setdefault(key, []).append(ds)
    for ds in database:
        if ds.get("location") != "CH" or ds.get("unit") != "megajoule":
            continue
        for record in json.loads(ds.get("Swiss heat provider routing", "[]")):
            key = (record["supplier"], record["product"], "CH", record["unit"])
            if len(providers.get(key, [])) != 1:
                raise ValueError(f"Swiss heat provider is not unique: {key}")
            inputs = [
                e
                for e in ds["exchanges"]
                if e.get("type") == "technosphere"
                and (e.get("name"), e.get("product"), e.get("unit"))
                == (key[0], key[1], key[3])
            ]
            if len(inputs) != 1:
                raise ValueError(f"Heat input is not unique: {ds['name']} / {key}")
            inputs[0]["location"] = "CH"
            inputs[0].pop("input", None)

    # Residential light-oil boilers use the scenario-specific Swiss import
    # market whenever STEM reports a positive import volume. If that market is
    # absent, preserve Premise's generic ecoinvent fallback; do not fabricate
    # Swiss supply for a zero-volume scenario.
    markets = [
        ds
        for ds in database
        if (ds["name"], ds["reference product"], ds["location"], ds["unit"])
        == LIGHT_OIL_SPS_MARKET
    ]
    if markets:
        if len(markets) != 1:
            raise ValueError(f"Swiss light-oil market is not unique: {len(markets)}")
        market = markets[0]
        boilers = [
            ds
            for ds in database
            if (ds["name"], ds["reference product"], ds["location"], ds["unit"])
            == LIGHT_OIL_HEAT_PROVIDER
        ]
        if not boilers:
            raise ValueError("Swiss residential light-oil boiler provider is missing")
        for boiler in boilers:
            inputs = [
                e
                for e in boiler["exchanges"]
                if e.get("type") == "technosphere"
                and e.get("product") == "light fuel oil"
                and e.get("unit") == "kilogram"
            ]
            if len(inputs) != 1:
                raise ValueError(
                    f"Expected one residential light-oil fuel input in {boiler['name']}, "
                    f"found {len(inputs)}"
                )
            inputs[0]["name"] = market["name"]
            inputs[0]["location"] = "CH"
            inputs[0].pop("input", None)


@contextmanager
def swiss_stationary_energy():
    from premise.external import ExternalScenario

    original = ExternalScenario.relink_datasets

    def relinked(self, *args, **kwargs):
        result = original(self, *args, **kwargs)
        route_swiss_heat(self.database)
        return result

    ExternalScenario.relink_datasets = relinked
    try:
        yield
    finally:
        ExternalScenario.relink_datasets = original
