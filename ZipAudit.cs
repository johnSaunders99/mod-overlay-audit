using System.IO.Compression;
using System.Text.RegularExpressions;

namespace ModOverlayAudit;

internal record ZipIssue(string Path, string Kind);
internal record ZipReport(string Archive, int Entries, long DeclaredUnpackedBytes, long MaxUnpackedBytes, List<ZipIssue> Issues) {
    public bool Passed => Issues.Count == 0;
}

internal static class ZipAudit {
    private static readonly Regex Device = new("^(CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])(?:\\.|$)",
                                               RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);

    internal static ZipReport Scan(string path, long maximum) {
        using var archive = ZipFile.OpenRead(path);
        return Scan(archive, path, maximum);
    }

    internal static ZipReport Scan(ZipArchive archive, string path, long maximum) {
        if (archive.Entries.Count == 0 || archive.Entries.Count > 10000)
            throw new InvalidDataException("ZIP must contain 1..10000 entries for this metadata check");
        var seen = new Dictionary<string, bool>(StringComparer.OrdinalIgnoreCase);
        var issues = new List<ZipIssue>();
        long total = 0;
        void Register(string name, bool directory) {
            if (seen.TryGetValue(name, out var priorDirectory)) {
                if (directory != priorDirectory) issues.Add(new ZipIssue(name, "file_directory"));
                else if (!directory) issues.Add(new ZipIssue(name, "duplicate_path"));
            } else seen[name] = directory;
        }
        foreach (var entry in archive.Entries) {
            if (entry.Length < 0 || entry.Length > long.MaxValue - total)
                throw new InvalidDataException("ZIP declared size exceeds the supported integer range");
            total += entry.Length;
            string name = TargetPath(entry);
            bool directory = name.EndsWith('/');
            string relative = name.TrimEnd('/');
            var parts = relative.Split('/');
            bool unsafePath = name.StartsWith('/') || parts.Any(part => part.Length == 0 || part is "." or ".." ||
                part.Any(c => c < 32 || "<>:\"|?*".Contains(c)) || part.EndsWith('.') || part.EndsWith(' ') || Device.IsMatch(part));
            if (unsafePath) {
                issues.Add(new ZipIssue(entry.FullName, "unsafe_path"));
                continue;
            }
            if (((entry.ExternalAttributes >> 16) & 0xF000) == 0xA000)
                issues.Add(new ZipIssue(relative, "unix_symlink"));
            Register(relative, directory);
            for (int slash = relative.IndexOf('/'); slash >= 0; slash = relative.IndexOf('/', slash + 1))
                Register(relative[..slash], true);
        }
        if (total > maximum) issues.Add(new ZipIssue("(archive)", "unpacked_size_limit"));
        return new ZipReport(path, archive.Entries.Count, total, maximum, issues);
    }

    internal static string TargetPath(ZipArchiveEntry entry) => entry.FullName.Replace('\\', '/');
}
