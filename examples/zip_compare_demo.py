"""Compare synthetic ZIP layers without creating an extracted directory."""
import subprocess
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
work = ROOT / "work"
work.mkdir(exist_ok=True)
with tempfile.TemporaryDirectory(dir=work) as tmp:
    left, right = (Path(tmp) / name for name in ("base.zip", "overlay.zip"))
    for file, palette in ((left, b"color=blue"), (right, b"color=gold")):
        with zipfile.ZipFile(file, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("effects/palette.ini", palette)
            archive.writestr("ui/layout.ini", b"spacing=4")
    result = subprocess.run(["dotnet", "run", "--project", str(ROOT / "ModOverlayAudit.csproj"),
                             "--", "--json", "--compare-zips", str(left), str(right)], cwd=ROOT)
    raise SystemExit(result.returncode)
