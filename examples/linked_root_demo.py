"""Reproduce a linked-ancestor root safely using synthetic Windows fixtures."""
import os
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main():
    if os.name != "nt":
        raise SystemExit("This demonstration requires Windows junctions.")
    scratch = ROOT / "work"
    scratch.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=scratch) as tmp:
        root = Path(tmp)
        target, other = root / "target", root / "other"
        (target / "child").mkdir(parents=True)
        other.mkdir()
        sentinel = target / "child" / "synthetic.ini"
        sentinel.write_bytes(b"synthetic-only")
        link = root / "linked"
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True)
        result = subprocess.run(["dotnet", "run", "--project", str(ROOT / "ModOverlayAudit.csproj"),
                                 "--", "--json", str(link / "child"), str(other)],
                                cwd=ROOT, capture_output=True, text=True)
        print(f"audit_exit={result.returncode}")
        print(result.stderr.strip())
        unchanged = sentinel.read_bytes() == b"synthetic-only"
        print(f"synthetic_input_unchanged={unchanged}")
        return 0 if result.returncode == 2 and "linked root or ancestor" in result.stderr and unchanged else 1


if __name__ == "__main__":
    raise SystemExit(main())
