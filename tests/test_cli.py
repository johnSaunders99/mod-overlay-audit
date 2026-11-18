import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class OverlayCLI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.build.cleanup)
        subprocess.run(["dotnet", "build", "ModOverlayAudit.csproj", "-c", "Release", "--nologo",
                        "-o", cls.build.name], cwd=ROOT, check=True)
        cls.dll = str(Path(cls.build.name) / "mod-overlay-audit.dll")

    def run_audit(self, *paths):
        return subprocess.run(["dotnet", self.dll, "--json", *map(str, paths)], cwd=ROOT,
                              capture_output=True, text=True)

    def test_windows_case_order_and_byte_comparison(self):
        for left, right in [("vanilla-tint", "night-tint"), ("night-tint", "vanilla-tint")]:
            with self.subTest(first=left):
                r = self.run_audit(f"examples/{left}", f"examples/{right}")
                self.assertEqual(r.returncode, 1, r.stderr)
                report = json.loads(r.stdout)
                self.assertEqual((report["conflicts"], report["identical"]), (1, 1))
                hit, copy = report["overlaps"]
                self.assertEqual((hit["kind"], hit["path"].lower()), ("overwrite", "effects/palette.ini"))
                self.assertEqual(report["layers"][hit["winner"] - 1], f"examples/{right}")
                self.assertEqual(copy["kind"], "identical")

    def test_identical_only_then_file_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            a, b = Path(tmp) / "A", Path(tmp) / "B"
            a.mkdir()
            b.mkdir()
            (a / "menu").write_bytes(b"ui")
            (b / "menu").write_bytes(b"ui")
            self.assertEqual(self.run_audit(a, b).returncode, 0)
            (b / "menu").unlink()
            (b / "menu").mkdir()
            r = self.run_audit(a, b)
            self.assertEqual(r.returncode, 1, r.stderr)
            self.assertEqual(json.loads(r.stdout)["overlaps"][0]["kind"], "file_directory")
            self.assertIsNone(json.loads(r.stdout)["overlaps"][0]["winner"])

    def test_missing_layer_is_incomplete(self):
        with tempfile.TemporaryDirectory() as tmp:
            r = self.run_audit(tmp, Path(tmp) / "absent")
            self.assertEqual(r.returncode, 2)
            self.assertIn("cannot open mod directory", r.stderr)

    def test_no_recursion_through_link(self):
        with tempfile.TemporaryDirectory() as tmp:
            a, b = Path(tmp) / "A", Path(tmp) / "B"
            a.mkdir()
            b.mkdir()
            try:
                os.symlink(a, b / "linked", target_is_directory=True)
            except OSError as error:
                self.skipTest(f"host cannot create directory symlinks: {error}")
            r = self.run_audit(a, b)
            self.assertEqual(r.returncode, 2, r.stderr)
            self.assertEqual(json.loads(r.stdout)["unscanned"][0]["path"], "linked")

    @unittest.skipUnless(os.name == "nt", "Windows junction test")
    def test_no_recursion_through_windows_junction(self):
        with tempfile.TemporaryDirectory() as tmp:
            a, b = Path(tmp) / "A", Path(tmp) / "B"
            a.mkdir()
            b.mkdir()
            created = subprocess.run(["cmd", "/c", "mklink", "/J", str(b / "linked"), str(a)],
                                     capture_output=True)
            self.assertEqual(created.returncode, 0, created.stderr)
            result = self.run_audit(a, b)
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertEqual(json.loads(result.stdout)["unscanned"][0]["path"], "linked")

    def test_expected_overwrite_and_changed_load_order(self):
        args = ("--expect-overwrites", "examples/expected-overwrites.json")
        result = self.run_audit(*args, "examples/vanilla-tint", "examples/night-tint")
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual((report["conflicts"], report["expected_overwrites"], report["unexpected_conflicts"]),
                         (1, 1, 0))
        self.assertTrue(report["overlaps"][0]["expected"])
        self.assertEqual(report["unused_expected_overwrites"], [])
        changed = self.run_audit(*args, "examples/night-tint", "examples/vanilla-tint")
        self.assertEqual(changed.returncode, 1, changed.stderr)
        self.assertEqual(json.loads(changed.stdout)["unexpected_conflicts"], 1)
        self.assertEqual(len(json.loads(changed.stdout)["unused_expected_overwrites"]), 1)

    @unittest.skipUnless(os.name == "nt", "Windows junction ancestor test")
    def test_root_beneath_junction_is_rejected_before_scan(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target, other = root / "target", root / "other"
            (target / "child" / "nested").mkdir(parents=True)
            other.mkdir()
            sentinel = target / "child" / "nested" / "synthetic.ini"
            sentinel.write_bytes(b"synthetic-only")
            link = root / "linked"
            created = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True)
            self.assertEqual(created.returncode, 0, created.stderr)
            for path in (link, link / "child", link / "child" / "nested"):
                with self.subTest(path=path):
                    result = self.run_audit(path, other)
                    self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                    self.assertIn("linked", result.stderr)
                    self.assertEqual(result.stdout, "")
            self.assertEqual(sentinel.read_bytes(), b"synthetic-only")

    def test_new_conflict_stays_unexpected_and_inputs_unchanged(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            a, b = root / "A", root / "B"
            a.mkdir()
            b.mkdir()
            original = {a / "known.ini": b"one", b / "known.ini": b"two",
                        a / "new.ini": b"old", b / "new.ini": b"new"}
            for file, content in original.items():
                file.write_bytes(content)
            manifest = root / "expected.json"
            manifest.write_text(json.dumps([dict(path="KNOWN.INI", winner="B")]), encoding="utf-8")
            result = self.run_audit("--expect-overwrites", manifest, a, b)
            self.assertEqual(result.returncode, 1, result.stderr)
            report = json.loads(result.stdout)
            self.assertEqual((report["expected_overwrites"], report["unexpected_conflicts"]), (1, 1))
            self.assertEqual({file: file.read_bytes() for file in original}, original)

    def test_stale_rule_and_file_directory_cannot_be_approved(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            a, b = root / "A", root / "B"
            a.mkdir()
            b.mkdir()
            manifest = root / "expected.json"
            manifest.write_text(json.dumps([dict(path="menu", winner="B")]), encoding="utf-8")
            self.assertEqual(self.run_audit("--expect-overwrites", manifest, a, b).returncode, 1)
            (a / "menu").write_text("ui", encoding="utf-8")
            (b / "menu").mkdir()
            result = self.run_audit("--expect-overwrites", manifest, a, b)
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertEqual(json.loads(result.stdout)["expected_overwrites"], 0)
            self.assertEqual(json.loads(result.stdout)["overlaps"][0]["kind"], "file_directory")

    def test_invalid_manifests_are_not_a_pass(self):
        bad = ["{}", "not JSON", '[{"path":"../escape","winner":"B"}]',
               '[{"path":"*.ini","winner":"B"}]', '[{"path":"a","winner":""}]',
               '[{"path":"a","winner":"B","typo":true}]',
               '[{"path":"a","winner":"B"},{"path":"A","winner":"B"}]']
        with tempfile.TemporaryDirectory() as tmp:
            manifest = Path(tmp) / "bad.json"
            for content in bad:
                with self.subTest(content=content):
                    manifest.write_text(content, encoding="utf-8")
                    result = self.run_audit("--expect-overwrites", manifest,
                                            "examples/vanilla-tint", "examples/night-tint")
                    self.assertEqual(result.returncode, 2)
                    self.assertEqual(result.stdout, "")

    def test_comparison_reversed_order_and_same_order(self):
        args = ("--compare-order", "examples/baseline-order.json")
        same = self.run_audit(*args, "examples/vanilla-tint", "examples/night-tint")
        self.assertEqual(same.returncode, 0, same.stderr)
        self.assertEqual(json.loads(same.stdout)["changed"], 0)
        reversed_order = self.run_audit(*args, "examples/night-tint", "examples/vanilla-tint")
        self.assertEqual(reversed_order.returncode, 1, reversed_order.stderr)
        changes = json.loads(reversed_order.stdout)["changes"]
        self.assertEqual({x["path"].lower() for x in changes}, {"effects/palette.ini", "ui/layout.ini"})
        self.assertTrue(all(x["kind"] == "winner_changed" for x in changes))
        self.assertTrue(all(Path(x["before"]).name == "night-tint" and Path(x["after"]).name == "vanilla-tint"
                            for x in changes))

    def test_comparison_added_removed_single_source_files_and_read_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            a, b = root / "A", root / "B"
            a.mkdir()
            b.mkdir()
            files = {a / "old.ini": b"old", b / "new.ini": b"new", a / "common.ini": b"a", b / "COMMON.ini": b"b"}
            for file, content in files.items():
                file.write_bytes(content)
            baseline = root / "order.json"
            baseline.write_text('["A"]', encoding="utf-8")
            result = self.run_audit("--compare-order", baseline, b)
            self.assertEqual(result.returncode, 1, result.stderr)
            changes = json.loads(result.stdout)["changes"]
            self.assertEqual({x["kind"] for x in changes}, {"added", "removed", "winner_changed"})
            self.assertEqual({file: file.read_bytes() for file in files}, files)
            self.assertEqual(baseline.read_text(encoding="utf-8"), '["A"]')

    def test_comparison_rejects_invalid_orders_and_policy_mix(self):
        with tempfile.TemporaryDirectory() as tmp:
            baseline = Path(tmp) / "order.json"
            for content in ("[]", "{}", "[null]", '[" "]', '["missing"]'):
                with self.subTest(content=content):
                    baseline.write_text(content, encoding="utf-8")
                    self.assertEqual(self.run_audit("--compare-order", baseline, "examples/vanilla-tint").returncode, 2)
        mixed = self.run_audit("--compare-order", "examples/baseline-order.json", "--expect-overwrites",
                               "examples/expected-overwrites.json", "examples/vanilla-tint", "examples/night-tint")
        self.assertEqual(mixed.returncode, 2)

    def test_comparison_refuses_file_directory_ambiguity(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            a, b = root / "A", root / "B"
            a.mkdir()
            b.mkdir()
            (a / "menu").write_bytes(b"ui")
            (b / "menu").mkdir()
            baseline = root / "order.json"
            baseline.write_text('["A"]', encoding="utf-8")
            result = self.run_audit("--compare-order", baseline, a, b)
            self.assertEqual(result.returncode, 2)
            self.assertEqual(result.stdout, "")
            self.assertIn("ambiguous", result.stderr)

    @unittest.skipUnless(os.name == "nt", "Windows junction comparison test")
    def test_comparison_refuses_unscanned_entries(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            a, b = root / "A", root / "B"
            a.mkdir()
            b.mkdir()
            subprocess.run(["cmd", "/c", "mklink", "/J", str(b / "linked"), str(a)], check=True, capture_output=True)
            baseline = root / "order.json"
            baseline.write_text('["A"]', encoding="utf-8")
            result = self.run_audit("--compare-order", baseline, b)
            self.assertEqual(result.returncode, 2)
            self.assertIn("incomplete", result.stderr)


if __name__ == "__main__":
    unittest.main()
