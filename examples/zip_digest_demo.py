"""Verify a ZIP member digest without extracting a synthetic archive."""
import argparse
import hashlib
import json
import subprocess
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT / "work"
WORK.mkdir(exist_ok=True)
MEMBER = "effects/palette.ini"
PAYLOAD = b"color=gold\n" * 8000
EXTRA = "icons/marker.txt"
MARKER = b"synthetic"

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--batch", action="store_true", help="query two members and verify no output for a missing third")
options = parser.parse_args()

with tempfile.TemporaryDirectory(dir=WORK) as tmp:
    archive = Path(tmp) / "synthetic.zip"
    output = Path(tmp) / "build"
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as zip_file:
        zip_file.writestr(MEMBER, PAYLOAD)
        if options.batch:
            zip_file.writestr(EXTRA, MARKER)
    original = archive.read_bytes()
    subprocess.run(["dotnet", "build", "--nologo", "-o", str(output), str(ROOT / "ModOverlayAudit.csproj")],
                   cwd=ROOT, check=True)
    command = ["dotnet", str(output / "mod-overlay-audit.dll"), "--json", "--zip", str(archive),
               "--zip-member-sha256", "EFFECTS\\Palette.ini"]
    expected = [(MEMBER, PAYLOAD)]
    if options.batch:
        command.extend(("--zip-member-sha256", EXTRA))
        expected.append((EXTRA, MARKER))
    result = subprocess.run(command, cwd=ROOT, check=True, capture_output=True, text=True)
    report = json.loads(result.stdout)
    members = report["members"] if options.batch else [report]
    assert [(row["member"], row["bytes"], row["sha256"]) for row in members] == [
        (path, len(payload), hashlib.sha256(payload).hexdigest()) for path, payload in expected
    ]
    if options.batch:
        missing = subprocess.run([*command, "--zip-member-sha256", "missing.ini"], cwd=ROOT,
                                 capture_output=True, text=True)
        assert missing.returncode == 2 and not missing.stdout and "missing.ini" in missing.stderr
        report["missing_exit"] = missing.returncode
    assert archive.read_bytes() == original and not any((Path(tmp) / name).exists() for name in ("effects", "icons"))
    print(json.dumps({**report, "matches_python": True, "archive_unchanged": True}))
