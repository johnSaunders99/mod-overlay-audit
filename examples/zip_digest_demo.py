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
mode = parser.add_mutually_exclusive_group()
mode.add_argument("--batch", action="store_true", help="query two members and verify no output for a missing third")
mode.add_argument("--verify", action="store_true", help="verify an expected digest against the same path with two contents")
mode.add_argument("--manifest", action="store_true", help="reuse a batch query as an approved manifest")
mode.add_argument("--exact", action="store_true", help="reject an extra file even if approved digests match")
options = parser.parse_args()

with tempfile.TemporaryDirectory(dir=WORK) as tmp:
    archive = Path(tmp) / "synthetic.zip"
    output = Path(tmp) / "build"
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as zip_file:
        zip_file.writestr(MEMBER, PAYLOAD)
        if options.batch or options.manifest or options.exact:
            zip_file.writestr(EXTRA, MARKER)
    original = archive.read_bytes()
    subprocess.run(["dotnet", "build", "--nologo", "-o", str(output), str(ROOT / "ModOverlayAudit.csproj")],
                   cwd=ROOT, check=True)
    command = ["dotnet", str(output / "mod-overlay-audit.dll"), "--json", "--zip", str(archive)]
    if options.manifest or options.exact:
        queried = subprocess.run([*command, "--zip-member-sha256", MEMBER, "--zip-member-sha256", EXTRA],
                                 cwd=ROOT, check=True, capture_output=True)
        manifest = Path(tmp) / "approved.json"
        manifest.write_bytes(queried.stdout)
        verify = ["--expect-zip-digests", str(manifest)]
        if options.exact:
            verify.append("--require-exact-zip-members")
        approved = subprocess.run([*command, *verify], cwd=ROOT, check=True, capture_output=True)
        assert [row["matches"] for row in json.loads(approved.stdout)["members"]] == [True, True]
        changed = Path(tmp) / "changed.zip"
        with zipfile.ZipFile(changed, "w", compression=zipfile.ZIP_DEFLATED) as zip_file:
            zip_file.writestr(MEMBER.upper() if options.exact else MEMBER, PAYLOAD)
            zip_file.writestr(EXTRA, MARKER if options.exact else MARKER + b"-changed")
            if options.exact:
                zip_file.writestr("unexpected.ini", b"synthetic extra")
        original_changed = changed.read_bytes()
        result = subprocess.run([*command[:-1], str(changed), *verify], cwd=ROOT, capture_output=True)
        rows = json.loads(result.stdout)["members"]
        assert result.returncode == 1 and [row["matches"] for row in rows] == [True, options.exact]
        unexpected = json.loads(result.stdout).get("unexpected_members")
        if options.exact:
            assert rows[0]["member"] == MEMBER.upper()
            assert unexpected == ["unexpected.ini"]
            aliases = Path(tmp) / "aliases.zip"
            with zipfile.ZipFile(aliases, "w", compression=zipfile.ZIP_DEFLATED) as zip_file:
                zip_file.writestr(MEMBER, PAYLOAD)
                zip_file.writestr(MEMBER.upper(), PAYLOAD)
                zip_file.writestr(EXTRA, MARKER)
            before = aliases.read_bytes()
            refused = subprocess.run([*command[:-1], str(aliases), *verify], cwd=ROOT, capture_output=True)
            assert refused.returncode == 2 and not refused.stdout
            assert all(value.encode() in refused.stderr for value in ("duplicate_path", MEMBER, MEMBER.upper()))
            assert aliases.read_bytes() == before
        assert (archive.read_bytes() == original and changed.read_bytes() == original_changed and
                manifest.read_bytes() == queried.stdout)
        assert not any((Path(tmp) / name).exists() for name in ("effects", "icons"))
        print(json.dumps({"approved_exit": approved.returncode, "changed_exit": result.returncode,
                          "matches": [row["matches"] for row in rows], "inputs_unchanged": True,
                          **({"unexpected_members": unexpected, "alias_exit": refused.returncode} if options.exact else {})}))
        raise SystemExit(0)
    if options.verify:
        pin = hashlib.sha256(PAYLOAD).hexdigest()
        args = ["--expect-zip-member-sha256", "EFFECTS\\Palette.ini", pin]
        approved = subprocess.run([*command, *args], cwd=ROOT, check=True, capture_output=True, text=True)
        approved_report = json.loads(approved.stdout)
        assert approved_report["passed"] and approved_report["members"][0]["matches"]
        changed = Path(tmp) / "changed.zip"
        with zipfile.ZipFile(changed, "w", compression=zipfile.ZIP_DEFLATED) as zip_file:
            zip_file.writestr(MEMBER, PAYLOAD + b"changed")
        original_changed = changed.read_bytes()
        blocked = subprocess.run([*command[:-1], str(changed), *args], cwd=ROOT, capture_output=True, text=True)
        blocked_report = json.loads(blocked.stdout)
        assert blocked.returncode == 1 and not blocked_report["passed"] and not blocked_report["members"][0]["matches"]
        assert blocked_report["members"][0]["sha256"] == hashlib.sha256(PAYLOAD + b"changed").hexdigest()
        assert archive.read_bytes() == original and changed.read_bytes() == original_changed
        assert not (Path(tmp) / "effects").exists()
        print(json.dumps({"approved_exit": approved.returncode, "changed_exit": blocked.returncode,
                          "archive_unchanged": True, "changed_member": blocked_report["members"][0]["member"]}))
        raise SystemExit(0)
    command.extend(("--zip-member-sha256", "EFFECTS\\Palette.ini"))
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
