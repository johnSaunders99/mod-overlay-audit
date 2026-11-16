using System.Text.Json;

namespace ModOverlayAudit;

// Policy is separate from scanning: approving an overwrite never changes files
// or hides the underlying conflict from the report.
internal static class ExpectedOverwrites {
    private static readonly StringComparer Target = StringComparer.OrdinalIgnoreCase;
    private record Rule(string Path, string Winner);

    internal static Report Apply(Report report, string manifest) {
        var file = Path.GetFullPath(manifest);
        var baseDirectory = Path.GetDirectoryName(file)!;
        using var document = JsonDocument.Parse(File.ReadAllText(file));
        if (document.RootElement.ValueKind != JsonValueKind.Array)
            throw new ArgumentException("expected-overwrite manifest must be a JSON array");
        var rules = new Dictionary<string, Rule>(Target);
        foreach (var entry in document.RootElement.EnumerateArray()) {
            if (entry.ValueKind != JsonValueKind.Object)
                throw new ArgumentException("each expected overwrite must contain path and winner");
            var keys = entry.EnumerateObject().Select(x => x.Name).ToArray();
            if (keys.Length != 2 || !keys.Contains("path") || !keys.Contains("winner") ||
                    entry.GetProperty("path").ValueKind != JsonValueKind.String ||
                    entry.GetProperty("winner").ValueKind != JsonValueKind.String)
                throw new ArgumentException("each expected overwrite must contain only string path and winner");
            var path = entry.GetProperty("path").GetString()!.Replace('\\', '/');
            var winner = entry.GetProperty("winner").GetString()!;
            if (path.Split('/').Any(x => x.Length == 0 || x is "." or ".." ||
                    x.Any(c => c < 32 || "<>:\"|?*".Contains(c)) || x.EndsWith(' ') || x.EndsWith('.')))
                throw new ArgumentException("expected path must be an exact relative Windows path without globs or traversal");
            if (string.IsNullOrWhiteSpace(winner))
                throw new ArgumentException("winner must name a mod directory relative to the manifest (or an absolute directory)");
            var rule = new Rule(path, Path.TrimEndingDirectorySeparator(Path.GetFullPath(winner, baseDirectory)));
            if (!rules.TryAdd(path, rule))
                throw new ArgumentException("duplicate expected path: " + path);
        }
        var sourceComparer = OperatingSystem.IsWindows() ? Target : StringComparer.Ordinal;
        var consumed = new HashSet<string>(Target);
        var overlaps = report.Overlaps.Select(hit => {
            if (hit.Kind == "overwrite" && hit.Winner is int winner && rules.TryGetValue(hit.Path, out var rule) &&
                    sourceComparer.Equals(rule.Winner, Path.TrimEndingDirectorySeparator(
                        Path.GetFullPath(report.Layers[winner - 1])))) {
                consumed.Add(rule.Path);
                return hit with { Expected = true };
            }
            return hit;
        }).ToList();
        return report with {
            Overlaps = overlaps,
            UnusedExpectedOverwrites = rules.Keys.Where(x => !consumed.Contains(x)).Order(Target).ToList()
        };
    }
}
