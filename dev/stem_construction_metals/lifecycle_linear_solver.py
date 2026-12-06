"""Solve Brightway systems with UMFPACK and verify the Edges adjoints."""

from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

import numpy as np
from scipy import sparse


def solve(matrix, kernels, check_demands):
    from scikits.umfpack import UMFPACK_At, splu
    from dev.refine_inventory_solution import compensated_residual

    factor = splu(matrix)
    adjoint = np.column_stack([factor.umf.solve(UMFPACK_At, factor._A, right, autoTranspose=True)
                               for right in kernels.T])
    supply = factor.solve(check_demands)
    rows = matrix.tocsr()
    for _ in range(2):
        supply += factor.solve(compensated_residual(rows.indptr, rows.indices, rows.data, supply, check_demands))
    return adjoint, supply


def checked_solutions(matrix, kernels, check_demands, solver_python=None):
    clock = perf_counter()
    if solver_python:
        with TemporaryDirectory(prefix="stem-edges-lu-") as folder:
            work = Path(folder)
            sparse.save_npz(work / "matrix.npz", matrix, compressed=False)
            np.savez(work / "right.npz", kernels=kernels, demands=check_demands)
            subprocess.run([str(solver_python), "-B", "-m", "dev.stem_construction_metals.lifecycle_linear_solver", str(work)],
                           cwd=Path(__file__).resolve().parents[2], check=True)
            with np.load(work / "solution.npz") as result:
                adjoint, supply = result["adjoint"], result["supply"]
    else:
        adjoint, supply = solve(matrix, kernels, check_demands)
    left_scores = adjoint.T @ check_demands
    right_scores = kernels.T @ supply
    if not np.isfinite(adjoint).all() or not np.isfinite(supply).all():
        raise ValueError("Nonfinite LU solution")
    # Backward error is scaled elementwise for widely different units and metal abundances.
    left_residual = matrix.T @ adjoint - kernels
    right_residual = matrix @ supply - check_demands
    left_error = np.max(np.abs(left_residual) / (abs(matrix.T) @ np.abs(adjoint) + np.abs(kernels) + 1e-24))
    right_error = np.max(np.abs(right_residual) / (abs(matrix) @ np.abs(supply) + np.abs(check_demands) + 1e-24))
    normwise = np.max(np.max(np.abs(right_residual), axis=0) /
                      (float(abs(matrix).sum(axis=1).max()) * np.max(np.abs(supply), axis=0) +
                       np.max(np.abs(check_demands), axis=0) + 1e-24))
    if left_error > 1e-8 or normwise > 1e-12:
        raise ValueError(f"Excessive adjoint or inventory backward error: {left_error:.3g}, {normwise:.3g}")
    score_error = np.max(np.abs(left_scores - right_scores) /
                         (np.abs(adjoint.T) @ np.abs(check_demands) + np.abs(kernels.T) @ np.abs(supply) + 1e-24))
    if score_error > 1e-8:
        raise ValueError(f"Edges forward and adjoint results disagree: {score_error:.3g}")
    return adjoint, {"adjoint_componentwise_backward_error": float(left_error),
                     "inventory_componentwise_backward_error": float(right_error), "inventory_normwise_backward_error": float(normwise),
                     "forward_adjoint_score_error": float(score_error), "seconds": perf_counter() - clock}


if __name__ == "__main__":
    directory = Path(sys.argv[1])
    with np.load(directory / "right.npz") as rhs:
        adjoint, supply = solve(sparse.load_npz(directory / "matrix.npz"), rhs["kernels"], rhs["demands"])
    np.savez(directory / "solution.npz", adjoint=adjoint, supply=supply)
