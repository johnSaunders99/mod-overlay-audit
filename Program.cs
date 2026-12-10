using System.Text.Json;
using ModOverlayAudit;

const string usage = "Usage: mod-overlay-audit [--json] [--expect-overwrites FILE | --compare-order FILE] MOD [MORE_MODS...] (normal scan requires 2+ mods)\nZIP metadata: mod-overlay-audit [--json] --zip ARCHIVE [--max-unpacked-mib N] [--zip-member-sha256 PATH | --expect-zip-member-sha256 PATH HEX | --expect-zip-digests FILE [--require-exact-zip-members]]\nZIP contents: mod-overlay-audit [--json] --compare-zips FIRST SECOND [--max-unpacked-mib N] [--show-unique] [--require-same-files | --expect-file-changes FILE] [--expect-zip-overwrites FILE]";
if (args is ["--help"]) { Console.WriteLine(usage); return 0; }
try {
    var json = false;
    string? manifest = null;
    string? baselineOrder = null;
    string? zip = null;
    var zipMembers = new List<string>();
    var expectedMembers = new List<(string Path, string Sha256)>();
    string? expectedDigests = null;
    bool exactZipMembers = false;
    bool compareZips = false;
    bool showUnique = false;
    bool requireSameFiles = false;
    string? fileChanges = null;
    string? zipOverwrites = null;
    long? maxUnpackedMiB = null;
    var roots = new List<string>();
    for (var i = 0; i < args.Length; i++) {
        if (args[i] == "--json" && !json) json = true;
        else if (args[i] == "--compare-zips" && !compareZips) compareZips = true;
        else if (args[i] == "--show-unique" && !showUnique) showUnique = true;
        else if (args[i] == "--require-same-files" && !requireSameFiles) requireSameFiles = true;
        else if (args[i] == "--expect-file-changes" && fileChanges is null && i + 1 < args.Length &&
                !args[i + 1].StartsWith("--", StringComparison.Ordinal)) fileChanges = args[++i];
        else if (args[i] == "--expect-zip-overwrites" && zipOverwrites is null && i + 1 < args.Length &&
                !args[i + 1].StartsWith("--", StringComparison.Ordinal)) zipOverwrites = args[++i];
        else if (args[i] == "--zip" && zip is null && i + 1 < args.Length &&
                !args[i + 1].StartsWith("--", StringComparison.Ordinal)) zip = args[++i];
        else if (args[i] == "--zip-member-sha256" && i + 1 < args.Length &&
                !args[i + 1].StartsWith("--", StringComparison.Ordinal)) zipMembers.Add(args[++i]);
        else if (args[i] == "--require-exact-zip-members" && !exactZipMembers) exactZipMembers = true;
        else if (args[i] == "--expect-zip-digests" && expectedDigests is null && i + 1 < args.Length &&
                !args[i + 1].StartsWith("--", StringComparison.Ordinal)) expectedDigests = args[++i];
        else if (args[i] == "--expect-zip-member-sha256") {
            if (i + 2 >= args.Length || args[i + 1].StartsWith("--", StringComparison.Ordinal) ||
                args[i + 2].Length != 64 || !args[i + 2].All(Uri.IsHexDigit))
                throw new ArgumentException("--expect-zip-member-sha256 requires a path and a 64-digit SHA-256 hex digest");
            expectedMembers.Add((args[i + 1], args[i + 2].ToLowerInvariant()));
            i += 2;
        }
        else if (args[i] == "--max-unpacked-mib" && maxUnpackedMiB is null && i + 1 < args.Length) {
            if (!long.TryParse(args[++i], out long n) || n <= 0 || n > long.MaxValue / (1024 * 1024))
                throw new ArgumentException("--max-unpacked-mib expects a positive integer within the supported byte range");
            maxUnpackedMiB = n;
        }
        else if (args[i] == "--compare-order" && baselineOrder is null && i + 1 < args.Length &&
                !args[i + 1].StartsWith("--", StringComparison.Ordinal)) baselineOrder = args[++i];
        else if (args[i] == "--expect-overwrites" && manifest is null && i + 1 < args.Length &&
                !args[i + 1].StartsWith("--", StringComparison.Ordinal)) manifest = args[++i];
        else if (args[i].StartsWith("--", StringComparison.Ordinal)) throw new ArgumentException(usage);
        else roots.Add(args[i]);
    }
    if (showUnique && !compareZips) throw new ArgumentException("--show-unique requires --compare-zips");
    if (requireSameFiles && !compareZips) throw new ArgumentException("--require-same-files requires --compare-zips");
    if (fileChanges is not null && (!compareZips || requireSameFiles))
        throw new ArgumentException("--expect-file-changes requires --compare-zips without --require-same-files");
    if (zipOverwrites is not null && !compareZips)
        throw new ArgumentException("--expect-zip-overwrites requires --compare-zips");
    if (zipMembers.Count != 0 && zip is null)
        throw new ArgumentException("--zip-member-sha256 requires --zip");
    if (expectedMembers.Count != 0 && (zip is null || zipMembers.Count != 0))
        throw new ArgumentException("--expect-zip-member-sha256 requires --zip without --zip-member-sha256");
    if (exactZipMembers && expectedDigests is null)
        throw new ArgumentException("--require-exact-zip-members requires --expect-zip-digests");
    if (expectedDigests is not null && (zip is null || zipMembers.Count != 0 || expectedMembers.Count != 0))
        throw new ArgumentException("--expect-zip-digests requires --zip without other member digest options");
    if (compareZips) {
        if (roots.Count != 2 || zip is not null || manifest is not null || baselineOrder is not null)
            throw new ArgumentException(usage);
        var overwriteRules = zipOverwrites is null ? null : ZipOverwriteRules.Load(zipOverwrites);
        var comparison = ZipCompare.Run(roots[0], roots[1], (maxUnpackedMiB ?? 512) * 1024 * 1024,
                                        showUnique || requireSameFiles || fileChanges is not null, overwriteRules);
        if (fileChanges is not null)
            comparison = comparison with {
                FileChanges = ZipFileChanges.Check(fileChanges, comparison.RightOnly!, comparison.LeftOnly!)
            };
        var failsOverlaps = comparison.OverwritePolicy is { } policy
            ? !policy.Passed || comparison.Overlaps.Any(hit => hit.Kind is not ("identical" or "overwrite"))
            : comparison.Conflicts != 0;
        var failsFileSet = requireSameFiles && (comparison.LeftOnly is { Length: > 0 } ||
                                               comparison.RightOnly is { Length: > 0 });
        if (json) Console.WriteLine(JsonSerializer.Serialize(comparison, new JsonSerializerOptions {
            PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower, WriteIndented = true
        }));
        else {
            foreach (var hit in comparison.Overlaps)
                Console.WriteLine($"{hit.Kind,-20} {JsonSerializer.Serialize(hit.LeftPath)} -> {JsonSerializer.Serialize(hit.RightPath)}");
            if (comparison.LeftOnly is { } leftOnly && comparison.RightOnly is { } rightOnly) {
                foreach (var path in leftOnly)
                    Console.WriteLine($"left_only            {JsonSerializer.Serialize(path)}");
                foreach (var path in rightOnly)
                    Console.WriteLine($"right_only           {JsonSerializer.Serialize(path)}");
                Console.WriteLine($"{leftOnly.Length} left only | {rightOnly.Length} right only");
            }
            Console.WriteLine($"{comparison.Conflicts} conflicts | {comparison.Identical} identical");
            if (failsFileSet) Console.WriteLine("file path sets differ (--require-same-files)");
            void ShowPaths(string kind, string[] paths) {
                foreach (var path in paths) Console.WriteLine($"{kind,-20} {JsonSerializer.Serialize(path)}");
            }
            if (comparison.FileChanges is { } changes) {
                ShowPaths("unexpected_added", changes.UnexpectedAdded);
                ShowPaths("unexpected_removed", changes.UnexpectedRemoved);
                ShowPaths("missing_added", changes.MissingAdded);
                ShowPaths("missing_removed", changes.MissingRemoved);
                Console.WriteLine(changes.Passed ? "file changes match manifest" : "file changes differ from manifest");
            }
            if (comparison.OverwritePolicy is { } overwrites) {
                ShowPaths("expected_overwrite", overwrites.Expected);
                ShowPaths("unexpected_overwrite", overwrites.Unexpected);
                ShowPaths("unused_overwrite", overwrites.Unused);
                if (overwrites.DigestMismatches is { } mismatches)
                    ShowPaths("digest_mismatch", mismatches);
            }
        }
        return !failsOverlaps && !failsFileSet && comparison.FileChanges?.Passed != false ? 0 : 1;
    }
    if (zip is not null) {
        if (roots.Count != 0 || manifest is not null || baselineOrder is not null) throw new ArgumentException(usage);
        if (expectedDigests is not null) expectedMembers.AddRange(ZipDigestManifest.Load(expectedDigests));
        if (expectedMembers.Count != 0) {
            var (digests, unexpected) = ZipAudit.DigestMembers(zip, expectedMembers.Select(member => member.Path).ToArray(),
                                                               (maxUnpackedMiB ?? 512) * 1024 * 1024, exactZipMembers);
            var members = digests.Zip(expectedMembers, (actual, expected) => new {
                actual.Member, actual.Bytes, actual.Sha256, ExpectedSha256 = expected.Sha256,
                Matches = actual.Sha256 == expected.Sha256
            }).ToArray();
            bool passed = unexpected.Length == 0 && members.All(member => member.Matches);
            if (json) {
                object report = exactZipMembers
                    ? new { Archive = zip, Passed = passed, Members = members, UnexpectedMembers = unexpected }
                    : new { Archive = zip, Passed = passed, Members = members };
                Console.WriteLine(JsonSerializer.Serialize(report, new JsonSerializerOptions {
                    PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower, WriteIndented = true
                }));
            } else {
                foreach (var member in members)
                    Console.WriteLine($"{(member.Matches ? "MATCH" : "MISMATCH")} {JsonSerializer.Serialize(member.Member)} | " +
                                      $"expected {member.ExpectedSha256} | actual {member.Sha256}");
                foreach (var path in unexpected) Console.WriteLine($"UNEXPECTED {JsonSerializer.Serialize(path)}");
            }
            return passed ? 0 : 1;
        }
        if (zipMembers.Count != 0) {
            var (digests, _) = ZipAudit.DigestMembers(zip, zipMembers, (maxUnpackedMiB ?? 512) * 1024 * 1024);
            if (json) {
                var first = digests[0];
                object response = digests.Length == 1
                    ? new { Archive = zip, first.Member, first.Bytes, first.Sha256 }
                    : new { Archive = zip, Members = digests };
                Console.WriteLine(JsonSerializer.Serialize(response, new JsonSerializerOptions {
                    PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower, WriteIndented = true
                }));
            } else foreach (var digest in digests)
                Console.WriteLine($"{digest.Sha256}  {JsonSerializer.Serialize(digest.Member)} ({digest.Bytes} bytes)");
            return 0;
        }
        var audit = ZipAudit.Scan(zip, (maxUnpackedMiB ?? 512) * 1024 * 1024);
        if (json) Console.WriteLine(JsonSerializer.Serialize(audit, new JsonSerializerOptions {
            PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower, WriteIndented = true
        }));
        else {
            foreach (var issue in audit.Issues) Console.WriteLine($"{issue.Kind,-20} {JsonSerializer.Serialize(issue.Path)}");
            Console.WriteLine($"{audit.Entries} ZIP entries | {audit.DeclaredUnpackedBytes} declared unpacked bytes | {audit.Issues.Count} issues");
        }
        return audit.Passed ? 0 : 1;
    }
    if (maxUnpackedMiB is not null) throw new ArgumentException(usage);
    if (roots.Count < (baselineOrder is null ? 2 : 1) || (baselineOrder is not null && manifest is not null))
        throw new ArgumentException(usage);
    if (baselineOrder is not null) {
        var comparison = Comparison.Run(baselineOrder, roots.ToArray());
        if (json) Console.WriteLine(JsonSerializer.Serialize(comparison, new JsonSerializerOptions {
            PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower, WriteIndented = true
        }));
        else {
            foreach (var change in comparison.Changes)
                Console.WriteLine($"{change.Kind,-15} {change.Path} | {change.Before ?? "(absent)"} -> {change.After ?? "(absent)"}");
            Console.WriteLine($"{comparison.Changed} effective source changes");
        }
        return comparison.Changed == 0 ? 0 : 1;
    }
    var result = Overlay.Scan(roots.ToArray());
    if (manifest is not null) result = ExpectedOverwrites.Apply(result, manifest);
    if (json) {
        Console.WriteLine(JsonSerializer.Serialize(result, new JsonSerializerOptions {
            PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower, WriteIndented = true
        }));
    } else {
        foreach (var hit in result.Overlaps) {
            var winner = hit.Winner is int w ? $" | winner #{w}: {result.Layers[w - 1]}" : "";
            Console.WriteLine($"{hit.Kind,-15} {hit.Path} | layers {string.Join(", ", hit.Layers)}{winner}{(hit.Expected ? " | expected" : "")}");
        }
        foreach (var skip in result.Unscanned)
            Console.WriteLine($"UNSCANNED       {skip.Path} | layer #{skip.Layer} | {skip.Reason}");
        foreach (var path in result.UnusedExpectedOverwrites)
            Console.WriteLine($"UNUSED EXPECTED {path} | missing overwrite or changed winner");
        Console.WriteLine($"{result.Conflicts} conflicts ({result.ExpectedOverwrites} expected, {result.UnexpectedConflicts} unexpected) | {result.Identical} identical | {result.Unscanned.Count} unscanned");
    }
    return result.Unscanned.Count > 0 ? 2 : result.UnexpectedConflicts > 0 || result.UnusedExpectedOverwrites.Count > 0 ? 1 : 0;
} catch (Exception e) when (e is IOException or UnauthorizedAccessException or ArgumentException or NotSupportedException or JsonException or InvalidDataException) {
    Console.Error.WriteLine("mod-overlay-audit: " + e.Message);
    return 2;
}
