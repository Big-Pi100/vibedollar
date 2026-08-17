import os
from pathlib import Path

ROOT = Path(__file__).parent
for name in ["_selfcheck_p4_source_align.py", "_p4_out.txt", "_t1.txt", "_t2.txt", "_t3.txt", "_clean.txt"]:
    p = ROOT / name
    if p.exists():
        p.unlink()
        print("removed", name)
print("done")
