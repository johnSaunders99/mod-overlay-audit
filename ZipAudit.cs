using System.IO.Compression;
using System.Text.Json;
using System.Text.Json.Serialization;
using System.Text.RegularExpressions;

namespace ModOverlayAudit;

internal record ZipIssue(string Path, string Kind,
    [property: JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)] string? ConflictsWith = null) {
    public string DescribePaths() => JsonSerializer.Serialize(Path) +
        (ConflictsWith is null ? "" : $" conflicts with {JsonSerializer.Serialize(ConflictsWith)}");
}
internal record ZipMember(string Path, ZipArchiveEntry? File) {
    public string DisplayPath => File is null ? Path + "/" : Path;
}
internal record ZipReport(string Archive, int Entries, long DeclaredUnpackedBytes, long MaxUnpackedBytes, List<ZipIssue> Issues) {
    public bool Passed => Issues.Count == 0;
}
internal record ZipMemberDigest(string Member, long Bytes, string Sha256);

internal static class ZipAudit {
    private static readonly Regex Device = new("^(CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])(?:\\.|$)",
                                               RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);

    internal static ZipReport Scan(string path, long maximum) {
        using var archive = ZipFile.OpenRead(path);
        return Inspect(archive, path, maximum).Report;
    }

    internal static (ZipMemberDigest[] Digests, string[] Unexpected) DigestMembers(
        string path, IReadOnlyList<string> requested, long maximum, bool exact = false) {
        var normalized = requested.Select(name => name.Replace('\\', '/')).ToArray();
        var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        foreach (string name in normalized) {
            if (!IsSafeRelativePath(name))
                throw new ArgumentException("member must be a safe relative Windows file path");
            if (!seen.Add(name))
                throw new ArgumentException($"ZIP file member requested more than once: {JsonSerializer.Serialize(name)}");
        }
        using var archive = ZipFile.OpenRead(path);
        var (report, members) = Inspect(archive, path, maximum);
        if (!report.Passed) {
            var issue = report.Issues[0];
            throw new InvalidDataException($"ZIP failed metadata checks: {issue.Kind} at {issue.DescribePaths()}; inspect with --zip");
        }
        var selected = new List<(string Path, ZipArchiveEntry Entry)>();
        foreach (string name in normalized) {
            if (!members.TryGetValue(name, out var member) || member.File is null)
                throw new ArgumentException($"ZIP file member not found: {JsonSerializer.Serialize(name)}");
            selected.Add((member.Path, member.File));
        }
        var unexpected = exact ? members.Values.Where(member => member.File is not null && !seen.Contains(member.Path))
            .Select(member => member.Path).OrderBy(name => name, StringComparer.Ordinal).ToArray() : Array.Empty<string>();
        var digests = selected.Select(member => new ZipMemberDigest(member.Path, member.Entry.Length,
                                                                  ZipPayload.Sha256(member.Entry))).ToArray();
        return (digests, unexpected);
    }

    internal static (ZipReport Report, IReadOnlyDictionary<string, ZipMember> Members) Inspect(
        ZipArchive archive, string path, long maximum) {
        if (archive.Entries.Count == 0 || archive.Entries.Count > 10000)
            throw new InvalidDataException("ZIP must contain 1..10000 entries for this metadata check");
        var members = new Dictionary<string, ZipMember>(StringComparer.OrdinalIgnoreCase);
        var issues = new List<ZipIssue>();
        long total = 0;
        void Register(string name, ZipArchiveEntry? file) {
            if (members.TryGetValue(name, out var prior)) {
                if ((file is null) != (prior.File is null)) issues.Add(new ZipIssue(name, "file_directory"));
                else if (file is not null) issues.Add(new ZipIssue(file.FullName, "duplicate_path", prior.File!.FullName));
            } else members[name] = new ZipMember(name, file);
        }
        foreach (var entry in archive.Entries) {
            if (entry.Length < 0 || entry.Length > long.MaxValue - total)
                throw new InvalidDataException("ZIP declared size exceeds the supported integer range");
            total += entry.Length;
            string name = TargetPath(entry);
            bool directory = name.EndsWith('/');
            string relative = name.TrimEnd('/');
            if (!IsSafeRelativePath(relative)) {
                issues.Add(new ZipIssue(entry.FullName, "unsafe_path"));
                continue;
            }
            if (((entry.ExternalAttributes >> 16) & 0xF000) == 0xA000)
                issues.Add(new ZipIssue(relative, "unix_symlink"));
            Register(relative, directory ? null : entry);
            for (int slash = relative.IndexOf('/'); slash >= 0; slash = relative.IndexOf('/', slash + 1))
                Register(relative[..slash], null);
        }
        if (total > maximum) issues.Add(new ZipIssue("(archive)", "unpacked_size_limit"));
        return (new ZipReport(path, archive.Entries.Count, total, maximum, issues), members);
    }

    internal static bool IsSafeRelativePath(string path) =>
        path.Split('/').All(part => part.Length != 0 && part is not ("." or "..") &&
            !part.Any(c => c < 32 || "<>:\"|?*".Contains(c)) && !part.EndsWith('.') && !part.EndsWith(' ') &&
            !Device.IsMatch(part));

    private static string TargetPath(ZipArchiveEntry entry) => entry.FullName.Replace('\\', '/');
}
