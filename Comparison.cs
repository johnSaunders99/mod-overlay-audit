using System.Text.Json;

namespace ModOverlayAudit;

internal record SourceChange(string Path, string Kind, string? Before, string? After);
internal record OrderComparison(string[] BeforeLayers, string[] AfterLayers, List<SourceChange> Changes) {
    public int Changed => Changes.Count;
}

internal static class Comparison {
    internal static OrderComparison Run(string manifest, string[] current) {
        var file = Path.GetFullPath(manifest);
        using var document = JsonDocument.Parse(File.ReadAllText(file));
        if (document.RootElement.ValueKind != JsonValueKind.Array || document.RootElement.GetArrayLength() == 0)
            throw new ArgumentException("baseline order must be a non-empty JSON array of mod directories");
        var beforePaths = document.RootElement.EnumerateArray().Select(entry => {
            if (entry.ValueKind != JsonValueKind.String || string.IsNullOrWhiteSpace(entry.GetString()))
                throw new ArgumentException("baseline order entries must be non-empty directory strings");
            return Path.GetFullPath(entry.GetString()!, Path.GetDirectoryName(file)!);
        }).ToArray();
        var before = Overlay.Scan(beforePaths);
        var after = Overlay.Scan(current);
        foreach (var report in new[] { before, after }) {
            if (report.Unscanned.Count != 0 || report.Overlaps.Any(x => x.Kind is "file_directory" or "ambiguous_case"))
                throw new ArgumentException("cannot compare incomplete or ambiguous overlays; resolve links and path-shape conflicts first");
        }
        var target = StringComparer.OrdinalIgnoreCase;
        var sources = OperatingSystem.IsWindows() ? target : StringComparer.Ordinal;
        var changes = new List<SourceChange>();
        foreach (var path in before.EffectiveSources.Keys.Union(after.EffectiveSources.Keys, target).Order(target)) {
            before.EffectiveSources.TryGetValue(path, out var oldSource);
            after.EffectiveSources.TryGetValue(path, out var newSource);
            if (sources.Equals(oldSource, newSource)) continue;
            changes.Add(new SourceChange(path, oldSource is null ? "added" : newSource is null ? "removed" : "winner_changed",
                                         oldSource, newSource));
        }
        return new OrderComparison(beforePaths, current, changes);
    }
}
