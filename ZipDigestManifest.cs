using System.Text.Json;

namespace ModOverlayAudit;

internal static class ZipDigestManifest {
    private const int MaxBytes = 4 * 1024 * 1024;

    internal static (string Path, string Sha256)[] Load(string path) {
        using var input = File.OpenRead(path);
        if (input.Length is 0 or > MaxBytes)
            throw new ArgumentException("ZIP digest manifest must contain 1 byte to 4 MiB");
        var bytes = new byte[input.Length];
        input.ReadExactly(bytes);
        if (input.ReadByte() != -1) throw new IOException("ZIP digest manifest changed while reading");
        // Windows tools may emit an optional UTF-8 BOM.
        int offset = bytes.AsSpan().StartsWith(new byte[] { 0xef, 0xbb, 0xbf }) ? 3 : 0;
        using var json = JsonDocument.Parse(bytes.AsMemory(offset));
        var root = json.RootElement;
        if (root.ValueKind == JsonValueKind.Object && root.TryGetProperty("members", out var members)) {
            CheckProperties(root, "archive", "members");
            if (members.ValueKind != JsonValueKind.Array || members.GetArrayLength() is < 1 or > 10000)
                throw new ArgumentException("ZIP digest manifest must list 1..10000 members");
            return members.EnumerateArray().Select(row => ReadMember(row, false)).ToArray();
        }
        return new[] { ReadMember(root, true) };
    }

    private static (string Path, string Sha256) ReadMember(JsonElement row, bool single) {
        if (single) CheckProperties(row, "member", "sha256", "bytes", "archive");
        else CheckProperties(row, "member", "sha256", "bytes");
        if (!row.TryGetProperty("member", out var member) || member.ValueKind != JsonValueKind.String ||
            member.GetString() is not { Length: > 0 } relative ||
            !row.TryGetProperty("sha256", out var digest) || digest.ValueKind != JsonValueKind.String ||
            digest.GetString() is not { Length: 64 } hex || !hex.All(Uri.IsHexDigit))
            throw new ArgumentException("ZIP digest manifest member needs a path and a 64-digit SHA-256 hex digest");
        return (relative, hex.ToLowerInvariant());
    }

    private static void CheckProperties(JsonElement value, params string[] allowed) {
        if (value.ValueKind != JsonValueKind.Object)
            throw new ArgumentException("ZIP digest manifest expects JSON objects with member digests");
        var seen = new HashSet<string>(StringComparer.Ordinal);
        foreach (var field in value.EnumerateObject())
            if (!allowed.Contains(field.Name, StringComparer.Ordinal) || !seen.Add(field.Name))
                throw new ArgumentException("ZIP digest manifest has an unexpected or duplicate field");
    }
}
