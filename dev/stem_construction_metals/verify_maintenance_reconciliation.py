"""Independently compare the original and split biosphere inventories."""

import json
from collections import defaultdict
from math import isclose

import bw2calc as bc
import bw2data as bd
import numpy as np

from reconcile_maintenance import RUN, read, sums


def matrix_check():
    project = 'sweet-sure-sps-construction-metals'
    database = 'stem-SPS1_bas0-2025-ecoinvent-3.12-cutoff'
    equipment = {
        'pv_utility', 'gas_chp_small', 'geothermal', 'solar_space', 'caes', 'reservoir',
        'lorry production, diesel, 3.5 metric ton',
        'passenger bus, diesel, 13m single deck urban bus, EURO-VI',
        'passenger bus, fuel cell electric, 13m single deck urban bus',
    }
    bd.projects.set_current(project, writable=False)
    output = RUN / 'maintenance/reconciled'
    cases = defaultdict(dict)
    for kind, path in (
        ('before', RUN / 'end_of_life/construction_demands.csv'),
        ('first_fit', output / 'first_build_demands.csv'),
        ('service', output / 'transferred_service_demands.csv'),
    ):
        parts = defaultdict(list)
        for row in read(path):
            if row['database'] == database and row['equipment'] in equipment:
                parts[row['equipment']].append(row)
        for design, rows in parts.items():
            cases[design][kind] = {bd.get_node(database=database, code=code).id: amount
                                   for code, amount in sums(rows).items() if amount}
    any_demand = next(iter(cases.values()))['before']
    lca = bc.LCA(demand=any_demand)
    lca.lci(factorize=True)
    checks = []
    for design, vectors in sorted(cases.items()):
        by_stage = {}
        for kind, demand in vectors.items():
            lca.redo_lci(demand=demand)
            by_stage[kind] = np.asarray(lca.inventory.sum(axis=1)).ravel()
        base = by_stage['before']
        recombined = by_stage['first_fit'] + by_stage['service']
        residual = recombined - base
        max_residual = float(np.max(np.abs(residual)))
        scale = max(float(np.max(np.abs(base))), 1)
        assert isclose(max_residual / scale, 0, abs_tol=1e-9), (design, max_residual, scale)
        assert np.allclose(recombined, base, rtol=1e-8, atol=1e-9 * scale)
        checks.append({'equipment': design, 'biosphere_flows': len(base),
                       'max_absolute_residual': max_residual, 'residual_relative_to_max_flow': max_residual/scale})
    result = {
        'brightway_project': project,
        'brightway_database': database,
        'bw2calc': bc.__version__,
        'comparison': 'Original construction demand inventory equals independent first-build and service LCIs summed together.',
        'checks': checks,
    }
    (output / 'brightway_lci_checks.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    matrix_check()
