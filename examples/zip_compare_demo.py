"""Compare synthetic ZIP layers without creating an extracted directory."""
import argparse
import subprocess
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--show-unique", action="store_true")
parser.add_argument("--file-set-demo", action="store_true", help="use only additions/removals, with no overlaps in conflict")
parser.add_argument("--require-same-files", action="store_true", help="fail if either archive has unique file paths")
parser.add_argument("--expect-file-changes", type=Path, help="validate a JSON manifest of removed and added paths")
options = parser.parse_args()
work = ROOT / "work"
work.mkdir(exist_ok=True)
with tempfile.TemporaryDirectory(dir=work) as tmp:
    left, right = (Path(tmp) / name for name in ("base.zip", "overlay.zip"))
    for file, palette, menu in ((left, b"color=blue", "menu"), (right, b"color=gold", "Menu/item.ini")):
        with zipfile.ZipFile(file, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("effects/palette.ini", b"color=blue" if options.file_set_demo else palette)
            archive.writestr("ui/layout.ini", b"spacing=4")
            if not options.file_set_demo:
                archive.writestr(menu, b"synthetic menu")
            if options.show_unique or options.file_set_demo or options.require_same_files:
                path = "effects/old.ini" if file == left else "effects/new.ini"
                archive.writestr(path, b"only in one layer")
    extra = []
    if options.show_unique or options.file_set_demo:
        extra.append("--show-unique")
    if options.require_same_files:
        extra.append("--require-same-files")
    if options.expect_file_changes is not None:
        extra.extend(("--expect-file-changes", str(options.expect_file_changes.resolve())))
    result = subprocess.run(["dotnet", "run", "--project", str(ROOT / "ModOverlayAudit.csproj"),
                             "--", "--json", "--compare-zips", str(left), str(right), *extra], cwd=ROOT)
    raise SystemExit(result.returncode)
