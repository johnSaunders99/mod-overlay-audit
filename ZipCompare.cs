using System.IO.Compression;
using System.Security.Cryptography;
using System.Text.Json;
using System.Text.Json.Serialization;

namespace ModOverlayAudit;

internal record ZipOverlap(string LeftPath, string RightPath, string Kind) {
    internal string? RightSha256 { get; init; }
}
internal record ZipComparison(string LeftArchive, string RightArchive, List<ZipOverlap> Overlaps) {
    public int Identical => Overlaps.Count(x => x.Kind == "identical");
    public int Conflicts => Overlaps.Count - Identical;
    [JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]
    public string[]? LeftOnly { get; init; }
    [JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]
    public string[]? RightOnly { get; init; }
    [JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]
    public ZipFileChangeResult? FileChanges { get; init; }
    [JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]
    public ZipOverwritePolicy? OverwritePolicy { get; init; }
}

internal static class ZipCompare {
    private static readonly StringComparer Paths = StringComparer.OrdinalIgnoreCase;

    internal static ZipComparison Run(string before, string after, long maxBytes, bool showUnique = false,
                                      ZipOverwriteRules? overwriteRules = null) {
        using var a = ZipFile.OpenRead(before);
        using var b = ZipFile.OpenRead(after);
        var earlier = CheckMetadata(a, before, "first", maxBytes);
        var later = CheckMetadata(b, after, "second", maxBytes);
        var hits = new List<ZipOverlap>();
        var leftBuffer = new byte[ZipPayload.ChunkSize];
        var rightBuffer = new byte[leftBuffer.Length];
        foreach (var first in earlier.Values.OrderBy(member => member.Path, Paths)) {
            if (!later.TryGetValue(first.Path, out var second)) continue;
            if (first.File is null || second.File is null) {
                if (first.File is not null || second.File is not null)
                    hits.Add(new ZipOverlap(first.DisplayPath, second.DisplayPath, "file_directory"));
                continue;
            }
            bool same;
            using var digest = overwriteRules?.NeedsDigest(first.Path) == true
                ? IncrementalHash.CreateHash(HashAlgorithmName.SHA256) : null;
            try {
                same = SameContent(first.File, second.File, leftBuffer, rightBuffer, digest);
            } catch (Exception e) when (e is IOException or InvalidDataException or NotSupportedException) {
                throw new InvalidDataException($"cannot verify member {JsonSerializer.Serialize(first.Path)}: {e.Message}", e);
            }
            hits.Add(new ZipOverlap(first.Path, second.Path, same ? "identical" : "overwrite") {
                RightSha256 = !same && digest is not null ? Convert.ToHexString(digest.GetHashAndReset()) : null
            });
        }
        return new ZipComparison(before, after, hits) {
            LeftOnly = showUnique ? UniqueFiles(earlier, later) : null,
            RightOnly = showUnique ? UniqueFiles(later, earlier) : null,
            OverwritePolicy = overwriteRules?.Check(hits),
        };
    }

    private static string[] UniqueFiles(IReadOnlyDictionary<string, ZipMember> from,
        IReadOnlyDictionary<string, ZipMember> other) =>
        from.Values.Where(member => member.File is not null && !other.ContainsKey(member.Path))
            .Select(member => member.Path).OrderBy(path => path, Paths).ToArray();

    private static IReadOnlyDictionary<string, ZipMember> CheckMetadata(
        ZipArchive archive, string path, string side, long maximum) {
        var (audit, members) = ZipAudit.Inspect(archive, path, maximum);
        if (!audit.Passed) {
            var first = audit.Issues[0];
            throw new InvalidDataException($"{side} ZIP failed metadata checks: {first.Kind} at {JsonSerializer.Serialize(first.Path)}; inspect with --zip");
        }
        return members;
    }

    private static bool SameContent(ZipArchiveEntry left, ZipArchiveEntry right, byte[] x, byte[] y,
                                    IncrementalHash? rightDigest) {
        using var a = left.Open();
        using var b = right.Open();
        long remainingLeft = left.Length, remainingRight = right.Length;
        uint crcLeft = uint.MaxValue, crcRight = uint.MaxValue;
        bool same = remainingLeft == remainingRight;
        while (remainingLeft > 0 || remainingRight > 0) {
            var leftPart = x.AsSpan(0, (int)Math.Min(x.Length, remainingLeft));
            var rightPart = y.AsSpan(0, (int)Math.Min(y.Length, remainingRight));
            a.ReadExactly(leftPart);
            b.ReadExactly(rightPart);
            remainingLeft -= leftPart.Length;
            remainingRight -= rightPart.Length;
            crcLeft = ZipPayload.ExtendCrc(crcLeft, leftPart);
            crcRight = ZipPayload.ExtendCrc(crcRight, rightPart);
            rightDigest?.AppendData(rightPart);
            if (same && !leftPart.SequenceEqual(rightPart)) same = false;
        }
        ZipPayload.VerifyEnd(a, left, crcLeft);
        ZipPayload.VerifyEnd(b, right, crcRight);
        return same;
    }
}
