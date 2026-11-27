using System.Text.Json;
using System.Text.Json.Serialization;

namespace ModOverlayAudit;

internal record ZipOverwritePolicy(string[] Expected, string[] Unexpected, string[] Unused) {
    [JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]
    public string[]? DigestMismatches { get; init; }
    public bool Passed => Unexpected.Length == 0 && Unused.Length == 0 && DigestMismatches is not { Length: > 0 };
}

internal sealed class ZipOverwriteRules {
    private static readonly StringComparer Paths = StringComparer.OrdinalIgnoreCase;
    private readonly HashSet<string> expected;
    private readonly Dictionary<string, string>? pinned;

    private ZipOverwriteRules(HashSet<string> expected, Dictionary<string, string>? pinned = null) {
        this.expected = expected;
        this.pinned = pinned;
    }

    internal static ZipOverwriteRules Load(string manifest) {
        using var document = JsonDocument.Parse(File.ReadAllText(manifest));
        var root = document.RootElement;
        if (root.ValueKind != JsonValueKind.Object)
            return new ZipOverwriteRules(ZipFileChanges.ReadPaths(root, "ZIP overwrite manifest"));
        var digests = new Dictionary<string, string>(Paths);
        foreach (var entry in root.EnumerateObject()) {
            string path = entry.Name.Replace('\\', '/');
            if (!ZipAudit.IsSafeRelativePath(path))
                throw new ArgumentException("pinned overwrite must use a safe relative Windows file path");
            if (entry.Value.ValueKind != JsonValueKind.String ||
                    entry.Value.GetString() is not { Length: 64 } digest || !digest.All(Uri.IsHexDigit))
                throw new ArgumentException("pinned overwrite must have a 64-digit SHA-256 hex digest");
            if (!digests.TryAdd(path, digest))
                throw new ArgumentException("pinned overwrite manifest contains a duplicate path");
        }
        return new ZipOverwriteRules(new HashSet<string>(digests.Keys, Paths), digests);
    }

    internal bool NeedsDigest(string path) => pinned?.ContainsKey(path) == true;

    internal ZipOverwritePolicy Check(IEnumerable<ZipOverlap> overlaps) {
        var actual = overlaps.Where(hit => hit.Kind == "overwrite").ToArray();
        var actualPaths = actual.Select(hit => hit.LeftPath);
        var mismatches = pinned is null ? null : actual
            .Where(hit => pinned.TryGetValue(hit.LeftPath, out var digest) &&
                          !StringComparer.OrdinalIgnoreCase.Equals(digest, hit.RightSha256))
            .Select(hit => hit.LeftPath).Order(Paths).ToArray();
        var approved = actualPaths.Intersect(expected, Paths)
            .Except(mismatches ?? Array.Empty<string>(), Paths).Order(Paths).ToArray();
        return new ZipOverwritePolicy(approved, actualPaths.Except(expected, Paths).Order(Paths).ToArray(),
                                      expected.Except(actualPaths, Paths).Order(Paths).ToArray()) {
            DigestMismatches = mismatches
        };
    }
}
