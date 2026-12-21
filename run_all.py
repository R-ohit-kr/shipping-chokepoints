"""Run the whole project in order. From the project folder:  python run_all.py
Add --skip-download to reuse data/raw/ from an earlier run."""
import subprocess
import sys
import time

steps = ["01_download.py", "02_clean.py", "03_build_database.py", "04_analysis.py", "05_export.py"]
if "--skip-download" in sys.argv:
    steps = steps[1:]
for s in steps:
    t = time.time()
    print(f"\n=== {s} ===", flush=True)
    subprocess.run([sys.executable, f"scripts/{s}"], check=True)
    print(f"=== {s} done in {time.time() - t:.0f}s ===", flush=True)
print("\nAll done. Findings are in README.md and outputs/findings.md; charts in outputs/charts/.")
