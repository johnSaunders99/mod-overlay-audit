using System.IO.Compression;
using System.Text.Json;

namespace ModOverlayAudit;

internal record ZipOverlap(string LeftPath, string RightPath, string Kind);
internal record ZipComparison(string LeftArchive, string RightArchive, List<ZipOverlap> Overlaps) {
    public int Identical => Overlaps.Count(x => x.Kind == "identical");
    public int Conflicts => Overlaps.Count - Identical;
}

internal static class ZipCompare {
    private static readonly StringComparer Paths = StringComparer.OrdinalIgnoreCase;
    private static readonly uint[] CrcTable = BuildCrcTable();

    internal static ZipComparison Run(string before, string after, long maxBytes) {
        using var a = ZipFile.OpenRead(before);
        using var b = ZipFile.OpenRead(after);
        CheckMetadata(a, before, "first", maxBytes);
        CheckMetadata(b, after, "second", maxBytes);
        var later = b.Entries.Select(entry => (Name: ZipAudit.TargetPath(entry), Entry: entry))
            .Where(item => !item.Name.EndsWith('/')).ToDictionary(item => item.Name, item => item.Entry, Paths);
        var hits = new List<ZipOverlap>();
        var leftBuffer = new byte[64 * 1024];
        var rightBuffer = new byte[leftBuffer.Length];
        foreach (var entry in a.Entries.OrderBy(ZipAudit.TargetPath, Paths)) {
            string name = ZipAudit.TargetPath(entry);
            if (name.EndsWith('/') || !later.TryGetValue(name, out var other)) continue;
            bool same;
            try {
                same = SameContent(entry, other, leftBuffer, rightBuffer);
            } catch (Exception e) when (e is IOException or InvalidDataException or NotSupportedException) {
                throw new InvalidDataException($"cannot verify member {JsonSerializer.Serialize(name)}: {e.Message}", e);
            }
            hits.Add(new ZipOverlap(name, ZipAudit.TargetPath(other), same ? "identical" : "overwrite"));
        }
        return new ZipComparison(before, after, hits);
    }

    private static void CheckMetadata(ZipArchive archive, string path, string side, long maximum) {
        var audit = ZipAudit.Scan(archive, path, maximum);
        if (!audit.Passed) {
            var first = audit.Issues[0];
            throw new InvalidDataException($"{side} ZIP failed metadata checks: {first.Kind} at {JsonSerializer.Serialize(first.Path)}; inspect with --zip");
        }
    }

    private static bool SameContent(ZipArchiveEntry left, ZipArchiveEntry right, byte[] x, byte[] y) {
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
            crcLeft = ExtendCrc(crcLeft, leftPart);
            crcRight = ExtendCrc(crcRight, rightPart);
            if (same && !leftPart.SequenceEqual(rightPart)) same = false;
        }
        if (a.ReadByte() != -1 || b.ReadByte() != -1)
            throw new InvalidDataException("payload exceeds declared size");
        if (~crcLeft != left.Crc32 || ~crcRight != right.Crc32)
            throw new InvalidDataException("payload CRC-32 does not match the ZIP directory");
        return same;
    }

    // ZIP CRC-32 validates each payload against its metadata, never against the other layer.
    private static uint ExtendCrc(uint crc, ReadOnlySpan<byte> bytes) {
        foreach (byte value in bytes) crc = CrcTable[(crc ^ value) & 0xff] ^ (crc >> 8);
        return crc;
    }

    private static uint[] BuildCrcTable() {
        var table = new uint[256];
        for (uint index = 0; index < table.Length; index++) {
            uint word = index;
            for (int bit = 0; bit < 8; bit++)
                word = (word >> 1) ^ ((word & 1) == 1 ? 0xedb88320u : 0u);
            table[index] = word;
        }
        return table;
    }
}
