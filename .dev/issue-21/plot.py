import json
from pathlib import Path

from matplotlib import pyplot

R = Path(__file__).parent

runs = [json.loads(path.read_text()) for path in R.glob("*.json")]
speeds = [run["limit_kbps"] for run in runs]
figure, axes = pyplot.subplots(1, 2, figsize=(12, 5))
for axis, key, scale, label in [(axes[0], "crash_after", 1, "time to crash (s)"), (axes[1], "bytes", 1 << 20, "data transferred before the crash (MiB)")]:
	axis.scatter(speeds, [run[key] / scale for run in runs], marker = "x")
	axis.set_xscale("log", base=2)
	axis.set_xlabel("read speed (KB/s)")
	axis.set_ylabel(label)
axes[1].set_yscale("log")
figure.savefig(R / "scatter.png")
