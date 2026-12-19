import hashlib
import json
import os
import struct
import subprocess
import tempfile
import unittest
import zipfile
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

    def test_zip_paths_aliases_and_no_extraction(self):
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "synthetic.zip"
            with zipfile.ZipFile(file, "w") as archive:
                for path in ("../escape.ini", "/rooted.ini", "C:drive.ini", "NUL.txt", "COM¹.ini",
                             "trailing./file.ini", "effects/a.ini", "EFFECTS/A.ini"):
                    archive.writestr(path, "synthetic")
            original = file.read_bytes()
            result = self.run_audit("--zip", file)
            self.assertEqual(result.returncode, 1, result.stderr)
            issues = json.loads(result.stdout)["issues"]
            self.assertEqual(sum(x["kind"] == "unsafe_path" for x in issues), 6)
            self.assertEqual(sum(x["kind"] == "duplicate_path" for x in issues), 1)
            self.assertEqual(file.read_bytes(), original)
            self.assertEqual(list(Path(tmp).iterdir()), [file])

    def test_zip_file_directory_conflict_in_both_entry_orders(self):
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "synthetic.zip"
            for paths in (("menu", "menu/layout.ini"), ("menu/layout.ini", "menu")):
                with self.subTest(paths=paths):
                    with zipfile.ZipFile(file, "w") as archive:
                        for path in paths:
                            archive.writestr(path, "synthetic")
                    result = self.run_audit("--zip", file)
                    self.assertEqual(result.returncode, 1, result.stderr)
                    self.assertIn("file_directory", {x["kind"] for x in json.loads(result.stdout)["issues"]})

    def test_zip_size_limit_equal_then_over_and_unix_link(self):
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "synthetic.zip"
            for size, code in ((1048576, 0), (1048577, 1)):
                with self.subTest(size=size):
                    with zipfile.ZipFile(file, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                        archive.writestr("data.bin", b"x" * size)
                    result = self.run_audit("--zip", file, "--max-unpacked-mib", "1")
                    self.assertEqual(result.returncode, code, result.stderr)
                    self.assertEqual(json.loads(result.stdout)["declared_unpacked_bytes"], size)
            with zipfile.ZipFile(file, "w") as archive:
                info = zipfile.ZipInfo("linked.ini")
                info.create_system = 3
                info.external_attr = 0o120777 << 16
                archive.writestr(info, "target.ini")
            self.assertEqual(json.loads(self.run_audit("--zip", file).stdout)["issues"][0]["kind"], "unix_symlink")

    def test_zip_invalid_archive_and_mode_options(self):
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "not.zip"
            file.write_bytes(b"not a ZIP")
            self.assertEqual(self.run_audit("--zip", file).returncode, 2)
            for value in ("0", "-1", "1.5", "999999999999999"):
                with self.subTest(value=value):
                    self.assertEqual(self.run_audit("--zip", file, "--max-unpacked-mib", value).returncode, 2)
            self.assertEqual(self.run_audit("--zip", file, "examples/vanilla-tint").returncode, 2)
            self.assertEqual(self.run_audit("--max-unpacked-mib", "1", "examples/vanilla-tint", "examples/night-tint").returncode, 2)

    def test_zip_entry_count_boundaries(self):
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "entries.zip"
            for count, code in ((0, 2), (10000, 0), (10001, 2)):
                with self.subTest(count=count):
                    with zipfile.ZipFile(file, "w") as archive:
                        for index in range(count):
                            archive.writestr(f"data/{index}.ini", "")
                    result = self.run_audit("--zip", file)
                    self.assertEqual(result.returncode, code, result.stderr)

    def test_zip_text_output_escapes_untrusted_control_characters(self):
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "controls.zip"
            with zipfile.ZipFile(file, "w") as archive:
                archive.writestr("\x1b[2Jhidden.ini", "synthetic")
            result = subprocess.run(["dotnet", self.dll, "--zip", str(file)], capture_output=True, text=True)
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertNotIn("\x1b", result.stdout)
            self.assertIn("\\u001b", result.stdout.lower())

    def test_compare_zips_streams_common_files_only_and_does_not_extract(self):
        with tempfile.TemporaryDirectory() as tmp:
            a, b = [Path(tmp) / name for name in ("base.zip", "overlay.zip")]
            payload = b"z" * (64 * 1024 + 7)
            with zipfile.ZipFile(a, "w") as archive:
                archive.writestr("Effects/palette.ini", payload + b"x")
                archive.writestr("ui/layout.ini", payload)
                archive.writestr("empty.ini", b"")
                archive.writestr("notes.txt", b"base note")
                archive.writestr("first-only.ini", b"1")
            with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as archive:
                archive.writestr("effects/palette.ini", payload + b"y")
                archive.writestr("ui/layout.ini", payload)
                archive.writestr("empty.ini", b"")
                archive.writestr("notes.txt", b"longer overlay note")
                archive.writestr("second-only.ini", b"2")
            original = [path.read_bytes() for path in (a, b)]
            result = self.run_audit("--compare-zips", a, b)
            self.assertEqual(result.returncode, 1, result.stderr)
            report = json.loads(result.stdout)
            self.assertEqual((report["conflicts"], report["identical"]), (2, 2))
            self.assertIn(dict(left_path="Effects/palette.ini", right_path="effects/palette.ini", kind="overwrite"),
                          report["overlaps"])
            same = self.run_audit("--compare-zips", a, a)
            self.assertEqual(same.returncode, 0, same.stderr)
            self.assertEqual(json.loads(same.stdout)["identical"], 5)
            self.assertEqual([path.read_bytes() for path in (a, b)], original)
            self.assertEqual(set(Path(tmp).iterdir()), {a, b})

    def test_compare_zips_finds_explicit_and_implied_directory_conflicts_in_both_orders(self):
        with tempfile.TemporaryDirectory() as tmp:
            a, b = [Path(tmp) / name for name in ("file.zip", "dir.zip")]
            with zipfile.ZipFile(a, "w") as archive:
                archive.writestr("Menu", b"file")
                archive.writestr("Themes/empty", b"file")
            with zipfile.ZipFile(b, "w") as archive:
                archive.writestr("menu/items/start.ini", b"child")
                archive.writestr("themes/EMPTY/", b"")
            for first, second in ((a, b), (b, a)):
                with self.subTest(first=first.name):
                    result = self.run_audit("--compare-zips", first, second)
                    self.assertEqual(result.returncode, 1, result.stderr)
                    report = json.loads(result.stdout)
                    self.assertEqual((report["conflicts"], report["identical"]), (2, 0))
                    names1, names2 = ("Menu", "Themes/empty"), ("menu/", "themes/EMPTY/")
                    if first == b:
                        names1, names2 = names2, names1
                    self.assertEqual(report["overlaps"], [dict(left_path=x, right_path=y, kind="file_directory")
                                                         for x, y in zip(names1, names2)])
            identical = self.run_audit("--compare-zips", b, b)
            self.assertEqual(identical.returncode, 0, identical.stderr)
            self.assertEqual(json.loads(identical.stdout)["identical"], 1)
            self.assertEqual(set(Path(tmp).iterdir()), {a, b})

    def test_compare_zips_unique_lists_are_opt_in_and_do_not_fail_a_clean_comparison(self):
        with tempfile.TemporaryDirectory() as tmp:
            a, b = [Path(tmp) / name for name in ("left.zip", "right.zip")]
            with zipfile.ZipFile(a, "w") as archive:
                archive.writestr("UI/Shared.ini", b"same")
                archive.writestr("old/z.ini", b"old")
                archive.writestr("old/a.ini", b"old")
                archive.writestr("left-empty/", b"")
            with zipfile.ZipFile(b, "w") as archive:
                archive.writestr("ui/shared.ini", b"same")
                archive.writestr("new/q.ini", b"new")
            original = self.run_audit("--compare-zips", a, b)
            self.assertEqual(original.returncode, 0, original.stderr)
            self.assertNotIn("left_only", json.loads(original.stdout))
            self.assertNotIn("right_only", json.loads(original.stdout))
            for first, second, expected_left, expected_right in (
                (a, b, ["old/a.ini", "old/z.ini"], ["new/q.ini"]),
                (b, a, ["new/q.ini"], ["old/a.ini", "old/z.ini"]),
                (b, b, [], []),
            ):
                with self.subTest(first=first.name, second=second.name):
                    result = self.run_audit("--compare-zips", first, second, "--show-unique")
                    self.assertEqual(result.returncode, 0, result.stderr)
                    report = json.loads(result.stdout)
                    self.assertEqual((report["conflicts"], report["identical"]), (0, 1 if first != second else 2))
                    self.assertEqual(report["left_only"], expected_left)
                    self.assertEqual(report["right_only"], expected_right)
            self.assertEqual(self.run_audit("--zip", a, "--show-unique").returncode, 2)
            self.assertEqual(set(Path(tmp).iterdir()), {a, b})

    def test_compare_zips_can_require_matching_file_sets_without_changing_conflict_count(self):
        with tempfile.TemporaryDirectory() as tmp:
            a, b, c = [Path(tmp) / name for name in ("left.zip", "right.zip", "same.zip")]
            for path, shared, unique in ((a, "UI/same.ini", "old.ini"),
                                         (b, "ui/SAME.ini", "new.ini"),
                                         (c, "ui/SAME.ini", "OLD.ini")):
                with zipfile.ZipFile(path, "w") as archive:
                    archive.writestr(shared, b"same")
                    archive.writestr(unique, b"same bytes")
                    if path == a:
                        archive.writestr("empty/", b"")
            original = self.run_audit("--compare-zips", a, b, "--show-unique")
            strict = self.run_audit("--compare-zips", a, b, "--require-same-files")
            self.assertEqual(original.returncode, 0, original.stderr)
            self.assertEqual(strict.returncode, 1, strict.stderr)
            report = json.loads(strict.stdout)
            self.assertEqual(report, json.loads(original.stdout))
            self.assertEqual((report["conflicts"], report["left_only"], report["right_only"]),
                             (0, ["old.ini"], ["new.ini"]))
            same = self.run_audit("--compare-zips", a, c, "--require-same-files")
            self.assertEqual(same.returncode, 0, same.stderr)
            self.assertEqual(json.loads(same.stdout)["left_only"], [])
            text = subprocess.run(["dotnet", self.dll, "--compare-zips", str(a), str(b), "--require-same-files"],
                                  cwd=ROOT, capture_output=True, text=True)
            self.assertEqual(text.returncode, 1, text.stderr)
            self.assertIn("file path sets differ", text.stdout)
            self.assertEqual(self.run_audit("--zip", a, "--require-same-files").returncode, 2)
            self.assertEqual(set(Path(tmp).iterdir()), {a, b, c})

    def test_compare_zips_matches_expected_directional_file_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            a, b, policy = [Path(tmp) / name for name in ("base.zip", "current.zip", "changes.json")]
            with zipfile.ZipFile(a, "w") as archive:
                archive.writestr("shared.ini", b"same")
                archive.writestr("effects/old.ini", b"old")
            with zipfile.ZipFile(b, "w") as archive:
                archive.writestr("SHARED.ini", b"same")
                archive.writestr("effects/new.ini", b"new")
            args = ("--compare-zips", a, b, "--expect-file-changes", policy)
            originals = (a.read_bytes(), b.read_bytes())
            policy.write_text(json.dumps({"removed": ["EFFECTS\\OLD.ini"], "added": []}), encoding="utf-8")
            partial = self.run_audit(*args)
            self.assertEqual(partial.returncode, 1, partial.stderr)
            result = json.loads(partial.stdout)
            self.assertEqual(result["conflicts"], 0)
            self.assertEqual(result["file_changes"], {
                "passed": False, "unexpected_added": ["effects/new.ini"], "unexpected_removed": [],
                "missing_added": [], "missing_removed": [],
            })
            policy.write_text(json.dumps({"removed": ["effects/old.ini"], "added": ["EFFECTS/New.ini"]}),
                              encoding="utf-8")
            exact = self.run_audit(*args)
            self.assertEqual(exact.returncode, 0, exact.stderr)
            self.assertTrue(json.loads(exact.stdout)["file_changes"]["passed"])
            same = self.run_audit("--compare-zips", a, a, "--expect-file-changes", policy)
            self.assertEqual(same.returncode, 1, same.stderr)
            self.assertEqual(json.loads(same.stdout)["file_changes"]["missing_removed"], ["effects/old.ini"])
            self.assertEqual(json.loads(same.stdout)["file_changes"]["missing_added"], ["EFFECTS/New.ini"])
            self.assertNotIn("file_changes", json.loads(self.run_audit("--compare-zips", a, b).stdout))
            self.assertEqual((a.read_bytes(), b.read_bytes()), originals)
            self.assertEqual(set(Path(tmp).iterdir()), {a, b, policy})
            with zipfile.ZipFile(b, "w") as archive:
                archive.writestr("shared.ini", b"changed")
                archive.writestr("effects/new.ini", b"new")
            conflict = self.run_audit(*args)
            self.assertEqual(conflict.returncode, 1, conflict.stderr)
            self.assertTrue(json.loads(conflict.stdout)["file_changes"]["passed"])
            self.assertEqual(json.loads(conflict.stdout)["conflicts"], 1)

    def test_compare_zips_overwrite_policy_rejects_unlisted_unused_and_type_conflicts(self):
        with tempfile.TemporaryDirectory() as tmp:
            a, b, policy, additions = [Path(tmp) / name for name in ("base.zip", "current.zip", "overwrite.json", "changes.json")]
            with zipfile.ZipFile(a, "w") as archive:
                archive.writestr("effects/palette.ini", b"old")
                archive.writestr("effects/unchanged.ini", b"same")
            with zipfile.ZipFile(b, "w") as archive:
                archive.writestr("EFFECTS/PALETTE.ini", b"new")
                archive.writestr("effects/unchanged.ini", b"same")
                archive.writestr("new.ini", b"new file")
            original = (a.read_bytes(), b.read_bytes())
            default = self.run_audit("--compare-zips", a, b)
            self.assertEqual(default.returncode, 1, default.stderr)
            self.assertNotIn("overwrite_policy", json.loads(default.stdout))
            args = ("--compare-zips", a, b, "--expect-zip-overwrites", policy)
            policy.write_text(json.dumps(["Effects\\palette.ini"]), encoding="utf-8")
            r = self.run_audit(*args)
            self.assertEqual(r.returncode, 0, r.stderr)
            report = json.loads(r.stdout)
            self.assertEqual(report["conflicts"], 1)
            expected = ["effects/palette.ini"]
            self.assertEqual(report["overwrite_policy"], {
                "expected": expected, "unexpected": [], "unused": [], "passed": True
            })
            additions.write_text('{"added":[],"removed":[]}', encoding="utf-8")
            blocked = self.run_audit(*args, "--expect-file-changes", additions)
            self.assertEqual(blocked.returncode, 1, blocked.stderr)
            self.assertEqual(json.loads(blocked.stdout)["file_changes"]["unexpected_added"], ["new.ini"])
            policy.write_text('["effects/unchanged.ini"]', encoding="utf-8")
            r = self.run_audit(*args)
            self.assertEqual(r.returncode, 1, r.stderr)
            self.assertEqual(json.loads(r.stdout)["overwrite_policy"], {
                "expected": [], "unexpected": expected, "unused": ["effects/unchanged.ini"], "passed": False
            })
            self.assertEqual((a.read_bytes(), b.read_bytes()), original)
            self.assertEqual(set(Path(tmp).iterdir()), {a, b, policy, additions})
            with zipfile.ZipFile(a, "a") as archive:
                archive.writestr("menu", b"file")
            with zipfile.ZipFile(b, "a") as archive:
                archive.writestr("menu/child.ini", b"directory")
            policy.write_text('["effects/palette.ini"]', encoding="utf-8")
            r = self.run_audit(*args)
            self.assertEqual(r.returncode, 1, r.stderr)
            report = json.loads(r.stdout)
            self.assertTrue(report["overwrite_policy"]["passed"])
            self.assertIn("file_directory", [x["kind"] for x in report["overlaps"]])

    def test_compare_zips_pinned_overwrite_hashes_the_verified_right_payload(self):
        with tempfile.TemporaryDirectory() as tmp:
            a, b, policy = [Path(tmp) / name for name in ("base.zip", "current.zip", "policy.json")]
            approved = b"approved" * 10000
            digest = hashlib.sha256(approved).hexdigest().upper()
            policy.write_text(json.dumps({"EFFECTS\\Palette.ini": digest}), encoding="utf-8")
            with zipfile.ZipFile(a, "w") as archive:
                archive.writestr("effects/palette.ini", b"previous")
            args = ("--compare-zips", a, b, "--expect-zip-overwrites", policy)
            for payload, code in ((approved, 0), (approved[:-1] + b"X", 1)):
                with self.subTest(code=code):
                    with zipfile.ZipFile(b, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                        archive.writestr("effects/PALETTE.ini", payload)
                    original = (a.read_bytes(), b.read_bytes())
                    result = self.run_audit(*args)
                    self.assertEqual(result.returncode, code, result.stderr)
                    report = json.loads(result.stdout)
                    detail = report["overwrite_policy"]
                    self.assertEqual(detail["passed"], code == 0)
                    self.assertEqual(detail["expected"], ["effects/palette.ini"] if code == 0 else [])
                    self.assertEqual(detail["digest_mismatches"], [] if code == 0 else ["effects/palette.ini"])
                    self.assertEqual(detail["unused"], [])
                    self.assertEqual(detail["unexpected"], [])
                    self.assertEqual(report["conflicts"], 1)
                    self.assertEqual((a.read_bytes(), b.read_bytes()), original)
            self.assertEqual(set(Path(tmp).iterdir()), {a, b, policy})

    def test_compare_zips_pinned_overwrite_rejects_malformed_and_duplicate_rules(self):
        with tempfile.TemporaryDirectory() as tmp:
            a, policy = [Path(tmp) / name for name in ("base.zip", "policy.json")]
            with zipfile.ZipFile(a, "w") as archive:
                archive.writestr("a.ini", b"previous")
            for rules in ({"a.ini": "0" * 63}, {"a.ini": "g" * 64}, {"a.ini": 1}, {"../a.ini": "0" * 64},
                          {"a.ini": "0" * 64, "A.INI": "1" * 64}):
                with self.subTest(rules=rules):
                    policy.write_text(json.dumps(rules), encoding="utf-8")
                    result = self.run_audit("--compare-zips", a, a, "--expect-zip-overwrites", policy)
                    self.assertEqual(result.returncode, 2, result.stderr)
                    self.assertEqual(result.stdout, "")

    def test_compare_zips_overwrite_policy_requires_exact_relative_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            a, policy = [Path(tmp) / name for name in ("archive.zip", "overwrite.json")]
            with zipfile.ZipFile(a, "w") as archive:
                archive.writestr("s.ini", b"same")
            for invalid in ('null', '[23]', '["*.ini"]', '["../s.ini"]', '["s.ini","S.INI"]'):
                with self.subTest(invalid=invalid):
                    policy.write_text(invalid, encoding="utf-8")
                    r = self.run_audit("--compare-zips", a, a, "--expect-zip-overwrites", policy)
                    self.assertEqual(r.returncode, 2, r.stderr)
                    self.assertEqual(r.stdout, "")
            policy.write_text('[]', encoding="utf-8")
            self.assertEqual(self.run_audit("--zip", a, "--expect-zip-overwrites", policy).returncode, 2)

    def test_compare_zips_expected_changes_rejects_invalid_manifest_or_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            a, policy = [Path(tmp) / name for name in ("base.zip", "changes.json")]
            with zipfile.ZipFile(a, "w") as archive:
                archive.writestr("shared.ini", b"same")
            args = ("--compare-zips", a, a, "--expect-file-changes", policy)
            for contents in (
                '{"added":[]}', '{"added":[],"added":[],"removed":[]}',
                '{"added":["../x"],"removed":[]}', '{"added":["AUX.ini"],"removed":[]}',
                '{"added":["dir/"],"removed":[]}', '{"added":["a","A"],"removed":[]}',
                '{"added":["x"],"removed":["X"]}',
            ):
                with self.subTest(contents=contents):
                    policy.write_text(contents, encoding="utf-8")
                    run = self.run_audit(*args)
                    self.assertEqual(run.returncode, 2, run.stderr)
                    self.assertEqual(run.stdout, "")
            policy.write_text('{"added":[],"removed":[]}', encoding="utf-8")
            self.assertEqual(self.run_audit(*args, "--require-same-files").returncode, 2)
            self.assertEqual(self.run_audit("--zip", a, "--expect-file-changes", policy).returncode, 2)

    def test_zip_member_sha256_is_read_only_and_matches_independent_digest(self):
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "test.zip"
            data = b"abc" * 40000
            with zipfile.ZipFile(file, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                archive.writestr("effects/palette.ini", data)
                archive.writestr("empty.ini", b"")
            original = file.read_bytes()
            for requested, path, raw in (("EFFECTS\\PALETTE.INI", "effects/palette.ini", data),
                                         ("empty.ini", "empty.ini", b"")):
                with self.subTest(path=path):
                    report = self.run_audit("--zip", file, "--zip-member-sha256", requested)
                    self.assertEqual(report.returncode, 0, report.stderr)
                    self.assertEqual(json.loads(report.stdout), {
                        "archive": str(file), "member": path, "bytes": len(raw),
                        "sha256": hashlib.sha256(raw).hexdigest(),
                    })
            self.assertEqual(set(Path(tmp).iterdir()), {file})
            self.assertEqual(file.read_bytes(), original)
            self.assertNotIn("sha256", json.loads(self.run_audit("--zip", file).stdout))

    def test_zip_member_sha256_batch_preserves_order_and_never_prints_partial_results(self):
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "test.zip"
            with zipfile.ZipFile(file, "w") as archive:
                archive.writestr("dir/a.ini", b"first")
                archive.writestr("dir/b.ini", b"last")
            original = file.read_bytes()
            args = ("--zip", file, "--zip-member-sha256", "DIR\\B.ini", "--zip-member-sha256", "dir/a.ini")
            result = self.run_audit(*args)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout), {
                "archive": str(file), "members": [
                    {"member": path, "bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}
                    for path, raw in (("dir/b.ini", b"last"), ("dir/a.ini", b"first"))
                ]
            })
            for member in ("dir/missing.ini", "DIR\\A.INI"):
                with self.subTest(member=member):
                    blocked = self.run_audit(*args, "--zip-member-sha256", member)
                    self.assertEqual(blocked.returncode, 2, blocked.stderr)
                    self.assertEqual(blocked.stdout, "")
            self.assertEqual(file.read_bytes(), original)
            self.assertEqual(set(Path(tmp).iterdir()), {file})
            file.write_bytes(original.replace(b"first", b"First"))
            broken_later = self.run_audit(*args)
            self.assertEqual(broken_later.returncode, 2, broken_later.stderr)
            self.assertIn("CRC-32", broken_later.stderr)
            self.assertEqual(broken_later.stdout, "")

    def test_zip_expected_member_digest_distinguishes_mismatch_from_unverifiable(self):
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "members.zip"
            with zipfile.ZipFile(file, "w", compression=zipfile.ZIP_STORED) as archive:
                archive.writestr("dir/a.ini", b"approved")
                archive.writestr("dir/b.ini", b"changed")
            original = file.read_bytes()
            approved, changed = (hashlib.sha256(data).hexdigest() for data in (b"approved", b"changed"))
            first = ("--expect-zip-member-sha256", "DIR\\A.ini", approved.upper())
            second = ("--expect-zip-member-sha256", "dir/b.ini")
            for expected, code in ((changed, 0), (approved, 1)):
                with self.subTest(code=code):
                    result = self.run_audit("--zip", file, *first, *second, expected)
                    self.assertEqual(result.returncode, code, result.stderr)
                    report = json.loads(result.stdout)
                    self.assertEqual(report["passed"], code == 0)
                    self.assertEqual([(row["member"], row["expected_sha256"], row["sha256"], row["matches"])
                                      for row in report["members"]], [
                        ("dir/a.ini", approved, approved, True), ("dir/b.ini", expected, changed, code == 0)
                    ])
            invalid = (
                (*first, "--zip-member-sha256", "dir/a.ini"), (*first, *first), (*second, "z" * 64),
                (*first, "--expect-zip-member-sha256", "missing.ini", approved),
            )
            for flags in invalid:
                result = self.run_audit("--zip", file, *flags)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertEqual(result.stdout, "")
            self.assertEqual(self.run_audit(*first).returncode, 2)
            self.assertEqual(file.read_bytes(), original)
            file.write_bytes(original.replace(b"changed", b"corrupt", 1))
            failure = self.run_audit("--zip", file, *first, *second, changed)
            self.assertEqual(failure.returncode, 2, failure.stderr)
            self.assertEqual(failure.stdout, "")
            self.assertIn("payload CRC-32", failure.stderr)

    def test_zip_digest_manifest_reuses_query_output_and_rejects_ambiguous_rules(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            baseline, changed, manifest = (folder / name for name in ("baseline.zip", "changed.zip", "approved.json"))
            for file, content in ((baseline, b"approved"), (changed, b"changed")):
                with zipfile.ZipFile(file, "w") as archive:
                    archive.writestr("dir/a.ini", b"read-only")
                    archive.writestr("dir/b.ini", content)
            command = ("--zip", baseline, "--zip-member-sha256", "dir/b.ini")
            original = changed.read_bytes()
            for members in ((), ("--zip-member-sha256", "dir/a.ini")):
                with self.subTest(members=members):
                    generated = self.run_audit(*command, *members)
                    self.assertEqual(generated.returncode, 0, generated.stderr)
                    manifest.write_text(generated.stdout, encoding="utf-8-sig")
                    approved = manifest.read_bytes()
                    for file, code in ((baseline, 0), (changed, 1)):
                        result = self.run_audit("--zip", file, "--expect-zip-digests", manifest)
                        self.assertEqual(result.returncode, code, result.stderr)
                        rows = json.loads(result.stdout)["members"]
                        self.assertEqual([row["matches"] for row in rows], [code == 0] + ([True] if members else []))
                    self.assertEqual(manifest.read_bytes(), approved)
            digest = hashlib.sha256(b"approved").hexdigest()
            row = {"member": "dir/b.ini", "sha256": digest}
            for label, contents in (
                ("duplicate path", json.dumps({"members": [row, {**row, "member": "DIR\\B.INI"}]})),
                ("duplicate field", '{"member":"dir/b.ini","member":"dir/a.ini","sha256":"' + digest + '"}'),
                ("empty list", '{"members":[]}'),
                ("verification report", json.dumps({**row, "matches": False})),
                ("missing member", json.dumps({"members": [row, {**row, "member": "dir/absent.ini"}]})),
                ("invalid digest", json.dumps({**row, "sha256": "invalid"})),
            ):
                with self.subTest(label=label):
                    manifest.write_text(contents, encoding="utf-8")
                    result = self.run_audit("--zip", changed, "--expect-zip-digests", manifest)
                    self.assertEqual(result.returncode, 2, result.stderr)
                    self.assertEqual(result.stdout, "")
            for flags in (("--expect-zip-digests", manifest),
                          (*command, "--expect-zip-digests", manifest),
                          ("--zip", baseline, "--expect-zip-digests", manifest,
                           "--expect-zip-member-sha256", "dir/b.ini", digest)):
                invalid = self.run_audit(*flags)
                self.assertEqual(invalid.returncode, 2)
                self.assertEqual(invalid.stdout, "")
            self.assertEqual(changed.read_bytes(), original)

    def test_zip_digest_manifest_can_require_exact_file_members(self):
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "mod.zip"
            manifest = Path(tmp) / "approved.json"
            for with_extra in (False, True):
                with zipfile.ZipFile(file, "w") as archive:
                    archive.writestr("dir/", b"")
                    archive.writestr("dir/known.ini", b"approved")
                    if with_extra:
                        archive.writestr("extra.ini", b"unapproved")
                original = file.read_bytes()
                query = self.run_audit("--zip", file, "--zip-member-sha256", "dir/known.ini")
                self.assertEqual(query.returncode, 0, query.stderr)
                manifest.write_text(query.stdout, encoding="utf-8")
                flags = ("--zip", file, "--expect-zip-digests", manifest)
                ordinary = self.run_audit(*flags)
                self.assertEqual(ordinary.returncode, 0, ordinary.stderr)
                self.assertNotIn("unexpected_members", json.loads(ordinary.stdout))
                exact = self.run_audit(*flags, "--require-exact-zip-members")
                self.assertEqual(exact.returncode, int(with_extra), exact.stderr)
                report = json.loads(exact.stdout)
                self.assertTrue(report["members"][0]["matches"])
                self.assertEqual(report["unexpected_members"], ["extra.ini"] if with_extra else [])
                self.assertEqual(file.read_bytes(), original)
            invalid = self.run_audit("--zip", file, "--require-exact-zip-members")
            self.assertEqual(invalid.returncode, 2)

    def test_exact_manifest_accepts_case_only_filename_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            baseline, changed, approval = (folder / name for name in ("base.zip", "after.zip", "approval.json"))
            for file, name in ((baseline, "dir/known.ini"), (changed, "DIR/KNOWN.INI")):
                with zipfile.ZipFile(file, "w") as archive:
                    archive.writestr(name, b"approved")
            query = self.run_audit("--zip", baseline, "--zip-member-sha256", "dir/known.ini")
            self.assertEqual(query.returncode, 0, query.stderr)
            approval.write_text(query.stdout, encoding="utf-8")
            before = changed.read_bytes()
            verified = self.run_audit("--zip", changed, "--expect-zip-digests", approval, "--require-exact-zip-members")
            self.assertEqual(verified.returncode, 0, verified.stderr)
            payload = json.loads(verified.stdout)
            self.assertEqual(payload["unexpected_members"], [])
            self.assertEqual(payload["members"][0]["member"], "DIR/KNOWN.INI")
            self.assertTrue(payload["members"][0]["matches"])
            self.assertEqual(changed.read_bytes(), before)

    def test_exact_manifest_accepts_single_backslash_spelling(self):
        with tempfile.TemporaryDirectory() as tmp:
            file, manifest = Path(tmp) / "single.zip", Path(tmp) / "approval.json"
            with zipfile.ZipFile(file, "w") as archive:
                archive.writestr("dir!known.ini", b"approved")
            file.write_bytes(file.read_bytes().replace(b"dir!known.ini", b"dir\\known.ini"))
            before = file.read_bytes()
            manifest.write_text(json.dumps({"member": "dir/known.ini", "sha256": hashlib.sha256(b"approved").hexdigest()}),
                                encoding="utf-8")
            result = self.run_audit("--zip", file, "--expect-zip-digests", manifest, "--require-exact-zip-members")
            self.assertEqual(result.returncode, 0, result.stderr)
            data = json.loads(result.stdout)
            self.assertEqual(data["unexpected_members"], [])
            self.assertTrue(data["members"][0]["matches"])
            self.assertEqual(file.read_bytes(), before)

    def test_zip_mixed_separators_report_original_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "mixed.zip"
            first, second = "dir/known.ini", "dir\\known.ini"
            for order, earlier, later in (
                ((first, "dir!known.ini"), first, second),
                (("dir!known.ini", first), second, first),
            ):
                with zipfile.ZipFile(file, "w") as archive:
                    for name in order:
                        archive.writestr(name, b"synthetic")
                # zipfile normalizes separators on Windows; patch both ZIP headers.
                file.write_bytes(file.read_bytes().replace(b"dir!known.ini", second.encode()))
                before = file.read_bytes()
                run = self.run_audit("--zip", file)
                self.assertEqual(run.returncode, 1, run.stderr)
                self.assertEqual(json.loads(run.stdout)["issues"], [
                    {"kind": "duplicate_path", "path": later, "conflicts_with": earlier}])
                self.assertEqual(file.read_bytes(), before)

                manifest = Path(tmp) / "approval.json"
                manifest.write_text(json.dumps({"member": first, "sha256": hashlib.sha256(b"synthetic").hexdigest()}),
                                    encoding="utf-8")
                run = self.run_audit("--zip", file, "--expect-zip-digests", manifest, "--require-exact-zip-members")
                self.assertEqual((run.returncode, run.stdout), (2, ""))
                for spelling in (first, second):
                    self.assertIn(json.dumps(spelling), run.stderr)
                self.assertEqual(file.read_bytes(), before)

    def test_exact_manifest_rejects_zip_case_aliases_even_with_identical_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            file, manifest = Path(tmp) / "aliases.zip", Path(tmp) / "approval.json"
            first, second = "dir/known.ini", "DIR/KNOWN.INI"
            digest = hashlib.sha256(b"approved").hexdigest()
            manifest.write_text(json.dumps({"member": first, "sha256": digest}), encoding="utf-8")
            for content in (b"approved", b"other"):
                with self.subTest(content=content):
                    with zipfile.ZipFile(file, "w") as archive:
                        archive.writestr(first, b"approved")
                        archive.writestr(second, content)
                    before = file.read_bytes(), manifest.read_bytes()
                    scan = self.run_audit("--zip", file)
                    self.assertEqual(scan.returncode, 1, scan.stderr)
                    self.assertEqual(json.loads(scan.stdout)["issues"], [
                        {"kind": "duplicate_path", "path": second, "conflicts_with": first}])
                    check = self.run_audit("--zip", file, "--expect-zip-digests", manifest,
                                           "--require-exact-zip-members")
                    self.assertEqual(check.returncode, 2)
                    self.assertEqual(check.stdout, "")
                    for detail in ("duplicate_path", first, second):
                        self.assertIn(detail, check.stderr)
                    self.assertEqual((file.read_bytes(), manifest.read_bytes()), before)
                    self.assertCountEqual(Path(tmp).iterdir(), [file, manifest])

    def test_zip_member_sha256_rejects_unverifiable_member_or_archive(self):
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "test.zip"
            payload = b"synthetic payload"
            with zipfile.ZipFile(file, "w") as archive:
                archive.writestr("dir/a.ini", payload)
            for member in ("dir", "missing.ini", "../dir/a.ini"):
                with self.subTest(member=member):
                    result = self.run_audit("--zip", file, "--zip-member-sha256", member)
                    self.assertEqual(result.returncode, 2, result.stderr)
                    self.assertEqual(result.stdout, "")
            self.assertEqual(self.run_audit("--zip-member-sha256", "dir/a.ini").returncode, 2)
            file.write_bytes(file.read_bytes().replace(payload, b"synthetic Payload"))
            result = self.run_audit("--zip", file, "--zip-member-sha256", "dir/a.ini")
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertIn("CRC-32", result.stderr)
            self.assertEqual(result.stdout, "")
            with zipfile.ZipFile(file, "w") as archive:
                archive.writestr("dir/a.ini", payload)
                archive.writestr("../unsafe.ini", b"unsafe")
            result = self.run_audit("--zip", file, "--zip-member-sha256", "dir/a.ini")
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertIn("unsafe_path", result.stderr)
            self.assertEqual(result.stdout, "")

    def test_compare_zips_rejects_metadata_or_payload_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            a, b = [Path(tmp) / name for name in ("base.zip", "overlay.zip")]
            payload = b"synthetic sample"
            with zipfile.ZipFile(a, "w") as archive:
                archive.writestr("data.ini", payload)
            for size, error in ((len(payload) - 1, "exceeds declared size"),
                                (len(payload) + 1, "cannot verify member")):
                with self.subTest(size=size):
                    damaged = bytearray(a.read_bytes())
                    index = damaged.index(b"PK\x01\x02")
                    struct.pack_into("<I", damaged, index + 24, size)
                    b.write_bytes(damaged)
                    result = self.run_audit("--compare-zips", a, b)
                    self.assertEqual(result.returncode, 2, result.stderr)
                    self.assertIn(error, result.stderr)
                    self.assertEqual(result.stdout, "")
            b.write_bytes(a.read_bytes().replace(payload, b"synthetic Sample"))
            result = self.run_audit("--compare-zips", a, b)
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertIn("CRC-32", result.stderr)
            with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as archive:
                archive.writestr("data.ini", b"x" * 1048577)
            result = self.run_audit("--compare-zips", a, b, "--max-unpacked-mib", "1")
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertIn("unpacked_size_limit", result.stderr)
            with zipfile.ZipFile(b, "w") as archive:
                archive.writestr("../synthetic.ini", "test")
            self.assertEqual(self.run_audit("--compare-zips", a, b).returncode, 2)
            self.assertEqual(self.run_audit("--compare-zips", a, b, "--zip", a).returncode, 2)


if __name__ == "__main__":
    unittest.main()
