using System.Text.Json;

namespace ModOverlayAudit;

internal record ZipOverwritePolicy(string[] Expected, string[] Unexpected, string[] Unused) {
    public bool Passed => Unexpected.Length == 0 && Unused.Length == 0;

    internal static ZipOverwritePolicy Check(string manifest, IEnumerable<ZipOverlap> overlaps) {
        using var document = JsonDocument.Parse(File.ReadAllText(manifest));
        var expected = ZipFileChanges.ReadPaths(document.RootElement, "ZIP overwrite manifest");
        var paths = StringComparer.OrdinalIgnoreCase;
        var actual = overlaps.Where(hit => hit.Kind == "overwrite").Select(hit => hit.LeftPath).ToArray();
        return new ZipOverwritePolicy(actual.Intersect(expected, paths).Order(paths).ToArray(),
                                      actual.Except(expected, paths).Order(paths).ToArray(),
                                      expected.Except(actual, paths).Order(paths).ToArray());
    }
}
