"""Build the release: the wheel and the source archive, scanned before they exist.

    python release/build.py [output folder, default dist]

Set ``BINDABLE_RELEASE_DENY`` to a deny list kept outside this repository to
add its words to the scan (see ``scan.py``).

Both are built in a temporary folder and scanned there. They reach the output
folder only when the scan is clean, so a failed build leaves nothing to upload.
It publishes nothing. Upload only what this command made; ``python -m build``
on its own does not scan.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from scan import main as scan_archives

ROOT = Path(__file__).resolve().parents[1]


def build(source: Path, output: Path) -> int:
    with tempfile.TemporaryDirectory() as folder:
        subprocess.run(
            [sys.executable, "-m", "build", "--outdir", folder, str(source)],
            check=True,
            stdout=subprocess.DEVNULL,
        )
        built = sorted(Path(folder).iterdir())
        kinds = [p.name.endswith(".whl") for p in built]
        if sorted(kinds) != [False, True]:
            print(f"expected one wheel and one source archive, got {[p.name for p in built]}")
            return 1
        if scan_archives([str(p) for p in built]):
            print("BUILD FAILED: nothing was written")
            return 1
        output.mkdir(parents=True, exist_ok=True)
        for path in built:
            shutil.copy2(path, output / path.name)
        print(f"built in {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(build(ROOT, Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "dist"))
