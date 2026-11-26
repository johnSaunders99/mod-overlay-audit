using System.Text.Json;

namespace ModOverlayAudit;

internal record ZipFileChangeResult(string[] UnexpectedAdded, string[] UnexpectedRemoved,
                                    string[] MissingAdded, string[] MissingRemoved) {
    public bool Passed => UnexpectedAdded.Length + UnexpectedRemoved.Length +
                          MissingAdded.Length + MissingRemoved.Length == 0;
}

internal static class ZipFileChanges {
    private static readonly StringComparer Paths = StringComparer.OrdinalIgnoreCase;

    internal static ZipFileChangeResult Check(string manifest, string[] added, string[] removed) {
        using var document = JsonDocument.Parse(File.ReadAllText(manifest));
        var root = document.RootElement;
        if (root.ValueKind != JsonValueKind.Object ||
            !root.EnumerateObject().Select(p => p.Name).Order(StringComparer.Ordinal).SequenceEqual(new[] {"added", "removed"}))
            throw new ArgumentException("file-change manifest must contain only added and removed arrays");

        var expectedAdded = ReadPaths(root.GetProperty("added"), "added");
        var expectedRemoved = ReadPaths(root.GetProperty("removed"), "removed");
        if (expectedAdded.Overlaps(expectedRemoved))
            throw new ArgumentException("file-change manifest cannot add and remove the same path");
        return new ZipFileChangeResult(Difference(added, expectedAdded), Difference(removed, expectedRemoved),
                                       Difference(expectedAdded, added), Difference(expectedRemoved, removed));
    }

    internal static HashSet<string> ReadPaths(JsonElement entries, string label) {
        if (entries.ValueKind != JsonValueKind.Array)
            throw new ArgumentException($"{label} must be an array of exact relative file paths");
        var paths = new HashSet<string>(Paths);
        foreach (var entry in entries.EnumerateArray()) {
            if (entry.ValueKind != JsonValueKind.String)
                throw new ArgumentException("each expected change must be an exact relative file path");
            string path = entry.GetString()!.Replace('\\', '/');
            if (!ZipAudit.IsSafeRelativePath(path))
                throw new ArgumentException("expected change must be a safe relative Windows file path");
            if (!paths.Add(path))
                throw new ArgumentException($"{label} contains a duplicate path");
        }
        return paths;
    }

    private static string[] Difference(IEnumerable<string> paths, IEnumerable<string> other) =>
        paths.Except(other, Paths).Order(Paths).ToArray();
}
