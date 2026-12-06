#!/usr/bin/env python3
"""Independently audit refined-metal results from raw Pathways matrix CSVs.

This audit does not call Edges. It reconstructs A from the package CSV,
factorizes it with SciPy, solves all final-energy demand vectors, then sums
eligible supplier-to-consumer exchanges times the reviewed product factors.
"""

import argparse
import hashlib
import json
from pathlib import Path
from zipfile import ZipFile

import numpy as np
import pandas as pd
from scipy import sparse
from scipy.sparse.linalg import splu


ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--scenario", default="SPS1_bas0")
    parser.add_argument("--year", type=int, default=2035)
    parser.add_argument("--package", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    release = ROOT / "results/stem_2026_11_24/refined_metals_oilroute_v6"
    package = args.package or ROOT / "results/stem_2026_11_24/build_v5/packages" / f"remind-SSP2-PkBudg1000-stem-{args.scenario}.zip"
    scenario_dir = release / "scenarios" / args.scenario
    output = args.output or release / "manual_supply_chain_audit" / args.scenario / str(args.year)
    output.mkdir(parents=True, exist_ok=True)
    expected_hash = json.loads((release / "provenance.json").read_text())["packages"][package.name]
    package_hash = hashlib.sha256(package.read_bytes()).hexdigest()
    if package_hash != expected_hash:
        raise ValueError(f"Package hash mismatch: {package.name}")

    with ZipFile(package) as z:
        prefix = f"inventories/remind/SSP2-PkBudg1000-{args.scenario}/{args.year}/"
        names = [prefix + n for n in ["A_matrix.csv", "A_matrix_index.csv"]]
        if any(n not in z.namelist() for n in names):
            raise FileNotFoundError(f"Missing matrix resources: {names}")
        raw_a = pd.read_csv(z.open(names[0]), sep=";", float_precision="round_trip")
        nodes_df = pd.read_csv(z.open(names[1]), sep=";", keep_default_na=False)
    nodes_df["index"] = nodes_df["index"].astype(int)
    n = int(nodes_df["index"].max()) + 1
    # This is the documented Pathways sign convention: flip=1 reverses A's
    # stored exchange sign. Rows are products; columns are consuming activities.
    vals = raw_a.value.to_numpy() * np.where(raw_a.flip.to_numpy() == 1, -1.0, 1.0)
    matrix = sparse.coo_matrix(
        (vals, (raw_a["index of product"].to_numpy(), raw_a["index of activity"].to_numpy())),
        shape=(n, n),
    ).tocsc()
    demands = pd.read_csv(scenario_dir / "pathways_demands.csv")
    demands = demands.loc[demands.year.eq(args.year)].copy()
    if len(demands) != 101 or demands.variable.nunique() != 101:
        raise ValueError(f"Expected 101 final-energy demands, got {len(demands)}")
    key_to_pos = {
        (r["name"], r["reference product"], r["unit"], r["location"]): int(r["index"])
        for _, r in nodes_df.iterrows()
    }
    demand = np.zeros((n, len(demands)))
    for j, r in enumerate(demands.to_dict("records")):
        key = (r["name"], r["reference_product"], r["unit"], r["location"])
        if key not in key_to_pos:
            raise ValueError(f"Demand supplier absent from matrix index: {key}")
        demand[key_to_pos[key], j] = r["scenario_demand"] * r["conversion_factor"]

    # Independent sparse direct solve: A x = f for every final-energy demand.
    lu = splu(matrix)
    supplies = lu.solve(demand)
    # Correct the ill-conditioned direct solution by iteratively solving the
    # residual with the same independently assembled matrix and LU.
    refinement_history = []
    matrix_norm = float(abs(matrix).sum(axis=1).max())
    for step in range(4):
        residual = demand - matrix @ supplies
        denominator = matrix_norm * np.max(abs(supplies), axis=0) + np.max(abs(demand), axis=0)
        normwise = np.divide(
            np.max(abs(residual), axis=0), denominator,
            out=np.zeros_like(denominator), where=denominator != 0
        )
        refinement_history.append(float(np.max(normwise)))
        if step < 3:
            supplies += lu.solve(residual)
    max_relative_residual = refinement_history[-1]
    if not np.isfinite(supplies).all() or max_relative_residual > 1e-12:
        raise ValueError(f"Unreliable independently refined solution: residual={max_relative_residual}")

    registry = json.loads((release / "method_registry.json").read_text())
    methods = [m for m in registry["methods"] if m["family"] in {"Refined-metal inputs", "Alloy inputs"}]
    ref_products = nodes_df["reference product"].to_numpy()
    units = nodes_df["unit"].to_numpy()
    names_by_pos = nodes_df["name"].to_numpy()
    locations = nodes_df["location"].to_numpy()
    product_positions = {}
    for i, product in enumerate(ref_products):
        product_positions.setdefault(product, []).append(i)

    # Manual characterized score per demand and explicit contribution edge.
    manual = {}
    edge_records = []
    selected_for_trace = {
        "Aluminium": "EXT - 0 - FE_cars_electricity",
        "Copper": "EXT - 0 - FE_cars_electricity",
        "Lithium": "EXT - 0 - FE_cars_electricity",
        "Cobalt": "EXT - 0 - FE_cars_electricity",
        "Neodymium": "EXT - 0 - FE_cars_electricity",
        "Iron and steel alloys": "EXT - 0 - FE_industry_process_FE_other_electric",
    }
    for method in methods:
        definition = method["definition"]
        internal = set(definition["internal_products"])
        score_by_demand = np.zeros(len(demands))
        detail = []
        for product in sorted(internal):
            factor = next(p["factor"] for p in definition["products"] if p["product"] == product)
            suppliers = product_positions.get(product, [])
            if any(units[i] != "kilogram" for i in suppliers):
                raise ValueError(f"Non-kg product supplier for {method['label']}: {product}")
            for supplier in suppliers:
                row = matrix.getrow(supplier).tocoo()
                for consumer, a_value in zip(row.col, row.data):
                    # Negative A entries are consumed products; same-indicator
                    # product-to-product conversions/transfers are excluded.
                    if consumer == supplier or a_value >= 0 or ref_products[consumer] in internal:
                        continue
                    amounts = (-a_value * factor) * supplies[consumer, :]
                    score_by_demand += amounts
                    detail.append((supplier, int(consumer), product, factor, a_value, amounts))
                    trace_variable = selected_for_trace.get(method["label"])
                    if trace_variable in demands.variable.to_numpy():
                        j = int(np.flatnonzero(demands.variable.to_numpy() == trace_variable)[0])
                        amount = float(amounts[j])
                        if amount:
                            edge_records.append({
                                "scenario": args.scenario,
                                "year": args.year,
                                "indicator": method["label"],
                                "unit": method["unit"],
                                "demand_variable": trace_variable,
                                "supplier_product": product,
                                "supplier_activity": names_by_pos[supplier],
                                "supplier_location": locations[supplier],
                                "consumer_activity": names_by_pos[consumer],
                                "consumer_product": ref_products[consumer],
                                "consumer_location": locations[consumer],
                                "input_kg_per_consumer_unit": float(-a_value),
                                "product_factor": factor,
                                "consumer_supply_units": float(supplies[consumer, j]),
                                "manual_contribution": amount,
                            })
        manual[method["indicator"]] = (method, score_by_demand, detail)
        manual[method["label"]] = (method, score_by_demand, detail)

    # Split selected-product deliveries by the actual producer mix behind
    # ecoinvent market suppliers. Only high-confidence route labels are used;
    # ambiguous processes remain unresolved instead of being guessed.
    route_memo = {}
    secondary_terms = ("scrap", "recycl", "recovery from used", "treatment of used", "treatment of waste")
    primary_terms = ("primary", "from ore", "from concentrate", "from spodumene", "from bauxite", "mine operation", "mining", "extraction", "smelting", "production", "electrolysis", "from brine", "solvent extraction and electrowinning")

    def route_fraction(supplier, product, stack=()):
        key = (int(supplier), product)
        if key in route_memo:
            return route_memo[key]
        if key in stack:
            return {"unresolved": 1.0}
        name = str(names_by_pos[supplier]).lower()
        if any(term in name for term in secondary_terms):
            result = {"secondary": 1.0}
        elif "electrorefining" in name:
            # Electrorefining may process primary or recycled anode. Follow
            # its same-metal anode inputs to their supplier market.
            element = next((e.lower() for e in ["aluminium", "antimony", "arsenic", "barium", "beryllium", "boron", "cadmium", "calcium", "cerium", "chromium", "cobalt", "copper", "dysprosium", "erbium", "europium", "gadolinium", "gallium", "gold", "hafnium", "holmium", "indium", "iridium", "iron", "lanthanum", "lead", "lithium", "lutetium", "magnesium", "manganese", "molybdenum", "neodymium", "nickel", "niobium", "palladium", "platinum", "praseodymium", "rhenium", "rhodium", "ruthenium", "samarium", "scandium", "selenium", "silicon", "silver", "sodium", "strontium", "tantalum", "tellurium", "terbium", "thulium", "tin", "titanium", "tungsten", "vanadium", "ytterbium", "yttrium", "zinc", "zirconium"] if e.lower() in product.lower()), None)
            upstream = []
            if element:
                col = matrix.getcol(supplier).tocoo()
                for row, value in zip(col.row, col.data):
                    if value < 0 and row != supplier and element in str(ref_products[row]).lower():
                        upstream.append((int(row), -float(value), str(ref_products[row])))
            result = expand_suppliers(upstream, product, stack + (key,)) if upstream else {"unresolved": 1.0}
        elif "market for " in name or "market group for " in name:
            col = matrix.getcol(supplier).tocoo()
            upstream = [(int(row), -float(value)) for row, value in zip(col.row, col.data)
                        if value < 0 and row != supplier and ref_products[row] == product]
            result = expand_suppliers(upstream, product, stack + (key,)) if upstream else {"unresolved": 1.0}
        elif "steel production" in name and "electric" in name:
            # Electric steelmaking can mix scrap and primary iron; the generic
            # technology name does not disclose the route split on its own.
            result = {"unresolved": 1.0}
        elif any(term in name for term in primary_terms):
            result = {"primary": 1.0}
        else:
            result = {"unresolved": 1.0}
        route_memo[key] = result
        return result

    def expand_suppliers(upstream, product, stack):
        total = sum(entry[1] for entry in upstream)
        if total <= 0:
            return {"unresolved": 1.0}
        result = {}
        for entry in upstream:
            provider, amount = entry[:2]
            provider_product = entry[2] if len(entry) > 2 else product
            for route, share in route_fraction(provider, provider_product, stack).items():
                result[route] = result.get(route, 0.0) + amount / total * share
        return result

    provider_rows = []
    route_rows = []
    for method in methods:
        indicator = method["indicator"]
        definition, _, detail = manual[indicator]
        route_amounts = {"primary": 0.0, "secondary": 0.0, "unresolved": 0.0}
        positive_total = negative_total = 0.0
        for supplier, consumer, product, factor, a_value, amounts in detail:
            signed_amount = float(np.sum(amounts))
            positive_amount = float(np.maximum(amounts, 0).sum())
            negative_amount = float(np.minimum(amounts, 0).sum())
            positive_total += positive_amount
            negative_total += negative_amount
            routes = route_fraction(supplier, product)
            row = {
                "scenario": args.scenario,
                "year": args.year,
                "indicator": indicator,
                "product": product,
                "supplier_activity": names_by_pos[supplier],
                "supplier_location": locations[supplier],
                "positive_delivery_kg": positive_amount,
                "signed_delivery_kg": signed_amount,
                "primary_share_of_supplier": routes.get("primary", 0.0),
                "secondary_share_of_supplier": routes.get("secondary", 0.0),
                "unresolved_share_of_supplier": routes.get("unresolved", 0.0),
            }
            provider_rows.append(row)
            for route in route_amounts:
                route_amounts[route] += positive_amount * routes.get(route, 0.0)
        denominator = sum(route_amounts.values())
        route_rows.append({
            "scenario": args.scenario,
            "year": args.year,
            "indicator": indicator,
            "unit": method["unit"],
            "positive_deliveries": positive_total,
            "negative_credits": negative_total,
            "net_score": positive_total + negative_total,
            "primary_amount": route_amounts["primary"],
            "secondary_amount": route_amounts["secondary"],
            "unresolved_amount": route_amounts["unresolved"],
            "primary_share_percent": 100 * route_amounts["primary"] / denominator if denominator else 0.0,
            "secondary_share_percent": 100 * route_amounts["secondary"] / denominator if denominator else 0.0,
            "unresolved_share_percent": 100 * route_amounts["unresolved"] / denominator if denominator else 0.0,
            "route_share_denominator": denominator,
        })
    pd.DataFrame(route_rows).to_csv(output / "route_splits.csv", index=False)
    pd.DataFrame(provider_rows).to_csv(output / "route_provider_detail.csv", index=False)

    exported = pd.read_parquet(scenario_dir / f"{args.year}.parquet")
    exported = exported.groupby(["impact_category", "variable"], as_index=False).value.sum()
    export_lookup = {(r.impact_category, r.variable): float(r.value) for r in exported.itertuples()}
    comparison = []
    for method in methods:
        indicator = method["indicator"]
        calculated = manual[indicator][1]
        exported_vector = np.array([export_lookup[(indicator, v)] for v in demands.variable])
        diffs = calculated - exported_vector
        material = np.abs(exported_vector) > 1e-6
        rel = np.abs(diffs[material]) / np.abs(exported_vector[material]) if material.any() else np.array([0.0])
        comparison.append({
            "scenario": args.scenario,
            "year": args.year,
            "indicator": indicator,
            "unit": method["unit"],
            "manual_total": float(calculated.sum()),
            "reported_total": float(exported_vector.sum()),
            "absolute_difference": float(calculated.sum() - exported_vector.sum()),
            "max_abs_demand_difference": float(np.max(np.abs(diffs))),
            "max_relative_demand_difference_above_1e-6": float(np.max(rel)),
            "demand_chains_compared": len(demands),
        })
    comparison_df = pd.DataFrame(comparison)
    comparison_df.to_csv(output / "indicator_reconciliation.csv", index=False)

    edges_df = pd.DataFrame(edge_records)
    if not edges_df.empty:
        edges_df.sort_values(["indicator", "manual_contribution"], ascending=[True, False], inplace=True)
        edges_df.to_csv(output / "manual_edge_contributions.csv", index=False)
        traces = []
        full_indicator = {m["label"]: m["indicator"] for m in methods}
        for (indicator, variable), part in edges_df.groupby(["indicator", "demand_variable"]):
            manual_chain = float(manual[indicator][1][list(demands.variable).index(variable)])
            reported_chain = export_lookup[(full_indicator[indicator], variable)]
            traces.append({
                "indicator": indicator,
                "demand_variable": variable,
                "manual_chain_total": manual_chain,
                "reported_chain_total": reported_chain,
                "edge_sum": float(part.manual_contribution.sum()),
                "difference": manual_chain - reported_chain,
                "largest_edge_contribution": float(part.manual_contribution.max()),
                "edges_listed": len(part),
            })
        pd.DataFrame(traces).to_csv(output / "chain_reconciliation.csv", index=False)

    significant = comparison_df.loc[comparison_df.reported_total.abs() > 1e-6]
    summary = {
        "scenario": args.scenario,
        "year": args.year,
        "package": str(package),
        "package_sha256": package_hash,
        "matrix_shape": list(matrix.shape),
        "matrix_nonzero_entries": int(matrix.nnz),
        "final_energy_demand_chains": len(demands),
        "indicators_manually_recalculated": len(methods),
        "indicator_demand_pairs_compared": int(len(methods) * len(demands)),
        "max_relative_linear_solve_residual": max_relative_residual,
        "max_relative_indicator_demand_difference_above_1e-6": float(comparison_df["max_relative_demand_difference_above_1e-6"].max()),
        "max_relative_difference_for_totals_over_1e-6": float(significant.absolute_difference.abs().div(significant.reported_total.abs()).max()),
        "max_absolute_indicator_total_difference": float(comparison_df.absolute_difference.abs().max()),
        "max_relative_linear_solve_residual": max_relative_residual,
        "linear_solve_componentwise_backward_error_by_refinement_step": refinement_history,
        "all_finite": bool(np.isfinite(comparison_df.select_dtypes(include=[np.number])).all().all()),
        "method": "Raw package A_matrix.csv reconstructed with flip signs; independent SciPy sparse LU A x=f with three iterative residual corrections; explicit sum over selected supplier products and non-internal consumers using registry factors.",
    }
    (output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    report = [
        f"# Manual refined-metal supply-chain audit: {args.scenario}, {args.year}",
        "",
        f"Input package SHA-256 verified against release provenance: `{package_hash}`.",
        "",
        f"Reconstructed a {n:,} × {n:,} technosphere matrix ({matrix.nnz:,} nonzero entries) from the package. Independently solved all {len(demands)} final-energy demand chains and applied the product factors by summing selected supplier input × factor × consumer supply. Compared all {len(methods) * len(demands):,} indicator-demand pairs.",
        "",
        f"Maximum relative difference among indicator totals above 1e-6 kg: {summary['max_relative_difference_for_totals_over_1e-6']:.3g}. Maximum absolute total difference: {summary['max_absolute_indicator_total_difference']:.3g} kg. Maximum normwise linear-solve backward error after corrections: {max_relative_residual:.3g}.",
        "",
        "## Manually traced demand chains",
        "",
        "Full eligible exchange detail is in `manual_edge_contributions.csv`; the chain reconciliation is in `chain_reconciliation.csv`.",
        "",
        "| Indicator | Final-energy demand | Manual total | Reported total | Difference |",
        "|---|---|---:|---:|---:|",
    ]
    if (output / "chain_reconciliation.csv").exists():
        for row in pd.read_csv(output / "chain_reconciliation.csv").itertuples():
            report.append(f"| {row.indicator} | `{row.demand_variable}` | {row.manual_chain_total:.9g} | {row.reported_chain_total:.9g} | {row.difference:.3g} |")
    report.extend(["", "These are model-attributed gross deliveries within the selected-product boundary. Refined-metal and alloy indicators overlap and must not be added together.", ""])
    (output / "REPORT.md").write_text("\n".join(report))
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
