namespace ModOverlayAudit;

internal record Entry(int Layer, string Relative, string Full, bool Directory);
internal record Overlap(string Path, string Kind, int[] Layers, int? Winner, bool Expected = false);
internal record Skipped(int Layer, string Path, string Reason);
internal record Report(string[] Layers, List<Overlap> Overlaps, List<Skipped> Unscanned) {
    // Internal inventory for comparing load orders; keep the existing scan JSON compact.
    internal Dictionary<string, string> EffectiveSources { get; init; } = new(StringComparer.OrdinalIgnoreCase);
    public List<string> UnusedExpectedOverwrites { get; init; } = new();
    public int Identical => Overlaps.Count(x => x.Kind == "identical");
    public int Conflicts => Overlaps.Count - Identical;
    public int ExpectedOverwrites => Overlaps.Count(x => x.Expected);
    public int UnexpectedConflicts => Overlaps.Count(x => x.Kind != "identical" && !x.Expected);
}

internal static class Overlay {
    // Simulate a typical case-insensitive Windows target, even on a Linux build host.
    private static readonly StringComparer Target = StringComparer.OrdinalIgnoreCase;

    internal static Report Scan(string[] paths) {
        var roots = paths.Select(p => Path.TrimEndingDirectorySeparator(Path.GetFullPath(p))).ToArray();
        if (roots.Distinct(OperatingSystem.IsWindows() ? Target : StringComparer.Ordinal).Count() != roots.Length)
            throw new ArgumentException("each layer must have a distinct source directory");
        var groups = new Dictionary<string, List<Entry>>(Target);
        var skipped = new List<Skipped>();
        for (var i = 0; i < roots.Length; i++) {
            var root = new DirectoryInfo(roots[i]);
            if (!root.Exists) throw new DirectoryNotFoundException("cannot open mod directory: " + paths[i]);
            // A plain child of a junction has no ReparsePoint flag itself.
            // Check every lexical ancestor before enumerating this layer.
            for (DirectoryInfo? cursor = root; cursor is not null; cursor = cursor.Parent) {
                if (cursor.Attributes.HasFlag(FileAttributes.ReparsePoint))
                    throw new ArgumentException("choose an extracted directory, not a linked root or ancestor: " + cursor.FullName);
            }
            var pending = new Stack<DirectoryInfo>();
            pending.Push(root);
            while (pending.TryPop(out var directory)) {
                foreach (var item in directory.EnumerateFileSystemInfos()) {
                    var relative = Path.GetRelativePath(root.FullName, item.FullName)
                                       .Replace(Path.DirectorySeparatorChar, '/');
                    if (item.Attributes.HasFlag(FileAttributes.ReparsePoint)) {
                        skipped.Add(new Skipped(i + 1, relative, "link or reparse point"));
                        continue;
                    }
                    bool folder = item is DirectoryInfo;
                    if (!groups.TryGetValue(relative, out var entries)) groups[relative] = entries = new();
                    entries.Add(new Entry(i + 1, relative, item.FullName, folder));
                    if (item is DirectoryInfo d) pending.Push(d);
                }
            }
        }
        var overlaps = new List<Overlap>();
        var effective = new Dictionary<string, string>(Target);
        foreach (var group in groups.OrderBy(kv => kv.Key, Target)) {
            var items = group.Value;
            var layers = items.Select(x => x.Layer).Distinct().ToArray();
            if (items.All(x => !x.Directory) && layers.Length == items.Count)
                effective[group.Key] = roots[items[^1].Layer - 1];
            if (items.Count < 2) continue;
            string kind;
            int? winner = null;
            if (layers.Length < items.Count) kind = "ambiguous_case";
            else if (items.All(x => x.Directory)) continue;
            else if (items.Any(x => x.Directory)) kind = "file_directory";
            else {
                kind = items.Skip(1).All(x => SameBytes(items[0].Full, x.Full)) ? "identical" : "overwrite";
                winner = layers[^1];
            }
            var display = items.Select(x => x.Relative).Order(StringComparer.Ordinal).First();
            overlaps.Add(new Overlap(display, kind, layers, winner));
        }
        var skips = skipped.OrderBy(x => x.Layer).ThenBy(x => x.Path, StringComparer.Ordinal).ToList();
        return new Report(paths, overlaps, skips) { EffectiveSources = effective };
    }

    private static bool SameBytes(string left, string right) {
        using var a = File.OpenRead(left);
        using var b = File.OpenRead(right);
        if (a.Length != b.Length) return false;
        var x = new byte[64 * 1024];
        var y = new byte[x.Length];
        int n;
        do {
            n = a.ReadAtLeast(x, x.Length, throwOnEndOfStream: false);
            int m = b.ReadAtLeast(y, y.Length, throwOnEndOfStream: false);
            if (m != n || !x.AsSpan(0, n).SequenceEqual(y.AsSpan(0, m))) return false;
        } while (n != 0);
        return true;
    }
}
