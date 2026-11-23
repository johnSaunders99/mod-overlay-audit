"""Compare synthetic ZIP layers without creating an extracted directory."""
import argparse
import subprocess
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--show-unique", action="store_true")
options = parser.parse_args()
work = ROOT / "work"
work.mkdir(exist_ok=True)
with tempfile.TemporaryDirectory(dir=work) as tmp:
    left, right = (Path(tmp) / name for name in ("base.zip", "overlay.zip"))
    for file, palette, menu in ((left, b"color=blue", "menu"), (right, b"color=gold", "Menu/item.ini")):
        with zipfile.ZipFile(file, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("effects/palette.ini", palette)
            archive.writestr("ui/layout.ini", b"spacing=4")
            archive.writestr(menu, b"synthetic menu")
            if options.show_unique:
                path = "effects/old.ini" if file == left else "effects/new.ini"
                archive.writestr(path, b"only in one layer")
    extra = ["--show-unique"] if options.show_unique else []
    result = subprocess.run(["dotnet", "run", "--project", str(ROOT / "ModOverlayAudit.csproj"),
                             "--", "--json", "--compare-zips", str(left), str(right), *extra], cwd=ROOT)
    raise SystemExit(result.returncode)
