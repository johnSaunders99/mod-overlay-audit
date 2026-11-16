using System.Text.Json;
using ModOverlayAudit;

const string usage = "Usage: mod-overlay-audit [--json] [--expect-overwrites FILE] BASE_MOD NEXT_MOD [MORE_MODS...]";
if (args is ["--help"]) { Console.WriteLine(usage); return 0; }
try {
    var json = false;
    string? manifest = null;
    var roots = new List<string>();
    for (var i = 0; i < args.Length; i++) {
        if (args[i] == "--json" && !json) json = true;
        else if (args[i] == "--expect-overwrites" && manifest is null && i + 1 < args.Length &&
                !args[i + 1].StartsWith("--", StringComparison.Ordinal)) manifest = args[++i];
        else if (args[i].StartsWith("--", StringComparison.Ordinal)) throw new ArgumentException(usage);
        else roots.Add(args[i]);
    }
    if (roots.Count < 2) throw new ArgumentException(usage);
    var result = Overlay.Scan(roots.ToArray());
    if (manifest is not null) result = ExpectedOverwrites.Apply(result, manifest);
    if (json) {
        Console.WriteLine(JsonSerializer.Serialize(result, new JsonSerializerOptions {
            PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower, WriteIndented = true
        }));
    } else {
        foreach (var hit in result.Overlaps) {
            var winner = hit.Winner is int w ? $" | winner #{w}: {result.Layers[w - 1]}" : "";
            Console.WriteLine($"{hit.Kind,-15} {hit.Path} | layers {string.Join(", ", hit.Layers)}{winner}{(hit.Expected ? " | expected" : "")}");
        }
        foreach (var skip in result.Unscanned)
            Console.WriteLine($"UNSCANNED       {skip.Path} | layer #{skip.Layer} | {skip.Reason}");
        foreach (var path in result.UnusedExpectedOverwrites)
            Console.WriteLine($"UNUSED EXPECTED {path} | missing overwrite or changed winner");
        Console.WriteLine($"{result.Conflicts} conflicts ({result.ExpectedOverwrites} expected, {result.UnexpectedConflicts} unexpected) | {result.Identical} identical | {result.Unscanned.Count} unscanned");
    }
    return result.Unscanned.Count > 0 ? 2 : result.UnexpectedConflicts > 0 || result.UnusedExpectedOverwrites.Count > 0 ? 1 : 0;
} catch (Exception e) when (e is IOException or UnauthorizedAccessException or ArgumentException or NotSupportedException or JsonException) {
    Console.Error.WriteLine("mod-overlay-audit: " + e.Message);
    return 2;
}
