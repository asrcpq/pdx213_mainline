#!/usr/bin/env python3
"""Pick the next read speed to sample: Gaussian process on log2(speed) -> log(crash time), most uncertain candidate wins."""
import itertools
import json
from pathlib import Path

import numpy as np

LOW, HIGH = 1, 4096

def kernel(a, b, length):
	return np.exp(-(a[:, None] - b[None, :]) ** 2 / (2 * length ** 2))

def fit(x, y, length, noise):
	factor = np.linalg.cholesky(kernel(x, x, length) + noise * np.eye(len(x)))
	alpha = np.linalg.solve(factor.T, np.linalg.solve(factor, y))
	return factor, alpha, -y @ alpha / 2 - np.log(np.diag(factor)).sum()

def next_speed(runs):
	x = np.log2([run["limit_kbps"] for run in runs])
	y = np.log([run["crash_after"] for run in runs])
	mean, scale = y.mean(), y.std() or 1
	y = (y - mean) / scale
	length, noise = max(itertools.product([0.5, 1, 2, 4], [0.01, 0.03, 0.1, 0.3, 1]), key=lambda p: fit(x, y, *p)[2])
	factor, alpha, _ = fit(x, y, length, noise)
	candidates = np.unique(np.round(2 ** np.linspace(np.log2(LOW), np.log2(HIGH), 200)))
	cross = kernel(np.log2(candidates), x, length)
	variance = 1 - (np.linalg.solve(factor, cross.T) ** 2).sum(axis=0)
	return int(candidates[variance.argmax()]), length, noise

if __name__ == "__main__":
	runs = [json.loads(path.read_text()) for path in Path(__file__).parent.glob("*.json")]
	speed, length, noise = next_speed(runs)
	print(f"next: {speed} KB/s (length scale {length} octaves, noise {noise}, {len(runs)} runs)")
