"""Compare synthetic ZIP layers without creating an extracted directory."""
import argparse
import subprocess
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--show-unique", action="store_true")
mode = parser.add_mutually_exclusive_group()
mode.add_argument("--file-set-demo", action="store_true", help="use only additions/removals, with no overlaps in conflict")
mode.add_argument("--overwrite-demo", action="store_true", help="use a content overwrite without a file/directory collision")
parser.add_argument("--require-same-files", action="store_true", help="fail if either archive has unique file paths")
parser.add_argument("--expect-file-changes", type=Path, help="validate a JSON manifest of removed and added paths")
parser.add_argument("--expect-zip-overwrites", type=Path, help="validate a JSON list of content-overwrite paths")
parser.add_argument("--overlay-palette", choices=("gold", "copper"), default="gold", help="change the synthetic overlay bytes")
options = parser.parse_args()
work = ROOT / "work"
work.mkdir(exist_ok=True)
with tempfile.TemporaryDirectory(dir=work) as tmp:
    left, right = (Path(tmp) / name for name in ("base.zip", "overlay.zip"))
    layers = ((left, b"color=blue", "menu"), (right, f"color={options.overlay_palette}".encode(), "Menu/item.ini"))
    for file, palette, menu in layers:
        with zipfile.ZipFile(file, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("effects/palette.ini", b"color=blue" if options.file_set_demo else palette)
            archive.writestr("ui/layout.ini", b"spacing=4")
            if not (options.file_set_demo or options.overwrite_demo):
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
    if options.expect_zip_overwrites is not None:
        extra.extend(("--expect-zip-overwrites", str(options.expect_zip_overwrites.resolve())))
    result = subprocess.run(["dotnet", "run", "--project", str(ROOT / "ModOverlayAudit.csproj"),
                             "--", "--json", "--compare-zips", str(left), str(right), *extra], cwd=ROOT)
    raise SystemExit(result.returncode)
