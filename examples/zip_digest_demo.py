"""Verify a ZIP member digest without extracting a synthetic archive."""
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

with tempfile.TemporaryDirectory(dir=WORK) as tmp:
    archive = Path(tmp) / "synthetic.zip"
    output = Path(tmp) / "build"
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as zip_file:
        zip_file.writestr(MEMBER, PAYLOAD)
    original = archive.read_bytes()
    subprocess.run(["dotnet", "build", "--nologo", "-o", str(output), str(ROOT / "ModOverlayAudit.csproj")],
                   cwd=ROOT, check=True)
    result = subprocess.run(["dotnet", str(output / "mod-overlay-audit.dll"), "--json", "--zip", str(archive),
                             "--zip-member-sha256", "EFFECTS\\Palette.ini"],
                            cwd=ROOT, check=True, capture_output=True, text=True)
    report = json.loads(result.stdout)
    assert (report["member"], report["bytes"], report["sha256"]) == (
        MEMBER, len(PAYLOAD), hashlib.sha256(PAYLOAD).hexdigest()
    )
    assert archive.read_bytes() == original and not (Path(tmp) / "effects").exists()
    print(json.dumps({**report, "matches_python": True, "archive_unchanged": True}))
