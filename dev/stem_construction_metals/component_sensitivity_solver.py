"""Solve selected Brightway functional units with UMFPACK."""

import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

import numpy as np
from scipy import sparse


def forward_scores(matrix, kernels, positions, solver_python):
    with TemporaryDirectory(prefix="stem-component-lca-") as folder:
        work = Path(folder)
        sparse.save_npz(work / "matrix.npz", matrix, compressed=False)
        np.savez(work / "inputs.npz", kernels=kernels, positions=positions)
        subprocess.run([str(solver_python), "-B", "-m", __name__, str(work)],
                       cwd=Path(__file__).resolve().parents[2], check=True)
        return np.load(work / "scores.npy"), json.loads((work / "solver.json").read_text())


def solve(matrix, kernels, positions):
    from scikits.umfpack import splu
    from dev.refine_inventory_solution import compensated_residual

    factor = splu(matrix)
    rows = matrix.tocsr()
    matrix_norm = float(abs(rows).sum(axis=1).max())
    blocks, largest_error = [], 0.0
    for block in np.array_split(positions, max(1, (len(positions) + 15) // 16)):
        demands = np.zeros((matrix.shape[0], len(block)))
        demands[block, np.arange(len(block))] = 1
        supply = factor.solve(demands)
        for _ in range(2):
            residual = compensated_residual(rows.indptr, rows.indices, rows.data, supply, demands)
            supply += factor.solve(residual)
        residual = compensated_residual(rows.indptr, rows.indices, rows.data, supply, demands)
        backward_error = np.max(np.max(np.abs(residual), axis=0) /
                                (matrix_norm * np.max(np.abs(supply), axis=0) + 1))
        largest_error = max(largest_error, float(backward_error))
        blocks.append(supply.T @ kernels)
    scores = np.concatenate(blocks)
    if largest_error > 1e-12 or not np.isfinite(scores).all():
        raise ValueError(f"Invalid component-inventory solution, backward error {largest_error:.3g}")
    return scores, {"maximum_inventory_normwise_backward_error": largest_error}


if __name__ == "__main__":
    directory = Path(sys.argv[1])
    with np.load(directory / "inputs.npz") as data:
        scores, validation = solve(sparse.load_npz(directory / "matrix.npz"), data["kernels"], data["positions"])
    np.save(directory / "scores.npy", scores)
    (directory / "solver.json").write_text(json.dumps(validation))
