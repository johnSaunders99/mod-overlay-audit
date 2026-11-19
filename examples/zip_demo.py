"""Inspect two synthetic ZIP directories without extracting their contents."""
import subprocess
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
work = ROOT / "work"
work.mkdir(exist_ok=True)
with tempfile.TemporaryDirectory(dir=work) as tmp:
    for name, members, expected in (
            ("clean.zip", ["effects/palette.ini", "ui/layout.ini"], 0),
            ("unsafe.zip", ["../outside.ini", "effects/palette.ini", "EFFECTS/PALETTE.ini"], 1)):
        file = Path(tmp) / name
        with zipfile.ZipFile(file, "w") as archive:
            for member in members:
                archive.writestr(member, "synthetic-only")
        result = subprocess.run(["dotnet", "run", "--project", str(ROOT / "ModOverlayAudit.csproj"),
                                 "--", "--json", "--zip", str(file)], cwd=ROOT)
        print(f"{name}: audit_exit={result.returncode}", flush=True)
        if result.returncode != expected:
            raise SystemExit(1)
