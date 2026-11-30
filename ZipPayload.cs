using System.IO.Compression;
using System.Security.Cryptography;

namespace ModOverlayAudit;

internal static class ZipPayload {
    internal const int ChunkSize = 64 * 1024;
    private static readonly uint[] CrcTable = BuildCrcTable();

    internal static string Sha256(ZipArchiveEntry entry) {
        using var stream = entry.Open();
        using var digest = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
        var buffer = new byte[ChunkSize];
        long remaining = entry.Length;
        uint crc = uint.MaxValue;
        while (remaining > 0) {
            var part = buffer.AsSpan(0, (int)Math.Min(buffer.Length, remaining));
            stream.ReadExactly(part);
            crc = ExtendCrc(crc, part);
            digest.AppendData(part);
            remaining -= part.Length;
        }
        VerifyEnd(stream, entry, crc);
        return Convert.ToHexString(digest.GetHashAndReset()).ToLowerInvariant();
    }

    internal static void VerifyEnd(Stream stream, ZipArchiveEntry entry, uint crc) {
        if (stream.ReadByte() != -1)
            throw new InvalidDataException("payload exceeds declared size");
        if (~crc != entry.Crc32)
            throw new InvalidDataException("payload CRC-32 does not match the ZIP directory");
    }

    // ZIP CRC-32 validates each payload against its metadata, not against another layer.
    internal static uint ExtendCrc(uint crc, ReadOnlySpan<byte> bytes) {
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
