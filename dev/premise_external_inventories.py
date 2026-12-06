"""Include SWEET's external inventory requirements in Premise's CLIC selection."""

from collections import defaultdict
from contextlib import contextmanager
import json
from pathlib import Path


def register_external_requirements(
    database, package, configuration, metal_requirements
):
    """Resolve foreground purchases before the external scenario imports its workbook."""
    if not hasattr(database, "_clic_provider"):
        return

    from premise.inventory.clic_requirements import registry
    from premise.inventory.clic_user import ClicUserInventories
    from premise.vehicle_energy_use import source_name

    aliases = configuration.get("regionalize", {}).get("datasets", []) + [
        spec["ecoinvent alias"]
        for spec in configuration["production pathways"].values()
        if spec["ecoinvent alias"].get("exists in original database", True)
    ]
    external_identities = {
        (item["name"].casefold(), item["reference product"].casefold())
        for item in aliases
    }
    vehicle_names = {
        name.casefold()
        for item in configuration["production pathways"].values()
        if (name := source_name(item["ecoinvent alias"]["name"]))
    }
    metal_products = {
        product.casefold()
        for row in metal_requirements.get("indicators", [])
        for product, spec in row["products"].items()
        if not spec.get("optional")
    } | {
        product.casefold()
        for row in metal_requirements.get("alloy_indicators", [])
        for product in row["products"]
    }

    class ExternalRequirements(ClicUserInventories):
        def required_roots(self, archive, recipe, native, *, source_files=()):
            roots = super().required_roots(
                archive, recipe, native, source_files=source_files
            )
            available = {Path(path).name for path, _ in source_files}
            native_identities = {
                (
                    d["name"].casefold(),
                    d["reference product"].casefold(),
                    d["location"],
                    d["unit"],
                )
                for d in native
            }
            native_products = {
                product
                for _, product, _, unit in native_identities
                if unit == "kilogram"
            }
            required_products = metal_products - native_products
            for node in registry()["hybrid_sources"]["nodes"]:
                name, product, location, unit = node["identity"]
                identity = (name.casefold(), product.casefold(), location, unit)
                if (
                    (
                        identity[:2] in external_identities
                        or identity[0] in vehicle_names
                        or (unit == "kilogram" and identity[1] in required_products)
                    )
                    and node["file"] in available
                    and identity not in native_identities
                ):
                    self.required_nodes.add(node["id"])
            return roots

        def prepare(self, _database, _clic_activities):
            # ExternalScenario imports and regionalizes this workbook later.
            return [], []

    database._clic_user_inputs = ExternalRequirements(
        [
            {
                "filepath": package.get_resource("inventories").source,
                "ecoinvent version": package.descriptor["ecoinvent"]["version"],
            }
        ],
        database._load_original_database(),
        version=database.version,
        system_model=database.system_model,
        pins=database._clic_provider.recipe.user_inventories,
    )


@contextmanager
def bind_external_supplier_identities(audit_path, configuration):
    """Use the pinned provider's exact names for otherwise equivalent purchases."""
    from premise import external
    from premise.vehicle_energy_use import source_name

    original = external.AdditionalInventory
    changes = []
    rebuilt_wrappers = {
        item["ecoinvent alias"]["name"]
        for item in configuration["production pathways"].values()
        if source_name(item["ecoinvent alias"]["name"])
    }
    imports = {
        f"synthetic {fuel} import, from neighboring countries": (
            f"{fuel} production, synthetic, fischer tropsch process, hydrogen from electrolysis, energy allocation",
            f"{fuel}, synthetic",
        )
        for fuel in ("diesel", "kerosene")
    }

    def identity(row):
        return (
            row["name"],
            row.get("reference product", row.get("product")),
            row.get("location"),
            row["unit"],
        )

    def key(values):
        name, product, location, unit = values
        return name.casefold(), (product or "").casefold(), location, unit

    class LinkedExternalInventory(original):
        def lower_case_technosphere_exchanges(self):
            super().lower_case_technosphere_exchanges()
            exact = set()
            targets = defaultdict(set)
            imports_by_region = defaultdict(set)
            clic_imports_by_region = defaultdict(set)
            for provider in [*self.database, *self.import_db.data]:
                current = identity(provider)
                exact.add(current)
                targets[key(current)].add(current)
                name, product, location, unit = key(current)
                if (name, product) in imports.values() and unit == "kilogram":
                    imports_by_region[(name, product, location)].add(current)
                    if provider.get("clic provenance", {}).get("slug"):
                        clic_imports_by_region[(name, product, location)].add(current)
                for legacy in provider.get("clic provenance", {}).get(
                    "legacy_identities", ()
                ):
                    if len(legacy) == 4 and legacy[-1] == current[-1]:
                        targets[key(legacy)].add(current)

            for dataset in self.import_db.data:
                for exchange in dataset["exchanges"][:]:
                    if exchange.get("type") != "technosphere":
                        continue
                    old = identity(exchange)
                    species = imports.get(dataset["name"])
                    if (
                        species
                        and old[0].casefold() == species[0]
                        and old[3] == "kilogram"
                    ):
                        # Premise can regionalize these European template suppliers
                        # during its fuel update, before the Swiss import is linked.
                        matches = (
                            clic_imports_by_region[(*species, "RER")]
                            or imports_by_region[(*species, "RER")]
                            or clic_imports_by_region[(*species, "EUR")]
                            or imports_by_region[(*species, "EUR")]
                        )
                        if len(matches) != 1:
                            raise ValueError(
                                f"Expected one European Fischer–Tropsch supplier for {dataset['name']}: "
                                f"{sorted(matches)}; available same process "
                                f"{[candidate for fields, providers in imports_by_region.items() if fields[:2] == species for candidate in providers]}"
                            )
                    elif old in exact:
                        continue
                    else:
                        matches = targets.get(key(old), ())
                    if (
                        not matches
                        and dataset["location"] == "CH"
                        and dataset["name"] in rebuilt_wrappers
                        and old[0].endswith(
                            (
                                "carculator passenger car 2020",
                                "carculator regional truck 2020",
                            )
                        )
                    ):
                        dataset["exchanges"].remove(exchange)
                        changes.append(
                            {
                                "consumer": dataset["name"],
                                "old_supplier": old,
                                "amount": float(exchange["amount"]),
                                "basis": "Legacy equipment replaced by the scenario-specific vehicle inventory",
                            }
                        )
                        continue
                    if len(matches) != 1:
                        continue
                    (new,) = matches
                    name, product, location, unit = new
                    exchange.update(
                        name=name, product=product, location=location, unit=unit
                    )
                    exchange["reference product"] = product
                    exchange.pop("input", None)
                    changes.append(
                        {
                            "consumer": dataset["name"],
                            "old_supplier": old,
                            "new_supplier": new,
                            "amount": float(exchange["amount"]),
                        }
                    )

    external.AdditionalInventory = LinkedExternalInventory
    try:
        yield
    finally:
        external.AdditionalInventory = original
        audit_path.write_text(json.dumps(changes, indent=2) + "\n")
