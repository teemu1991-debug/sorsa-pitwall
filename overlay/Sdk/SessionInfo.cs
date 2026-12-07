using System;
using System.Collections.Generic;
using System.Globalization;

namespace IRacingOverlays.Sdk
{
    internal sealed class DriverEntry
    {
        public int CarIdx = -1;
        public string UserName = "";
        public string TeamName = "";
        public string CarNumber = "";
        public string CarScreenName = "";
        public string CarScreenNameShort = "";
        public int CarClassId;
        public string CarClassShortName = "";
        public uint CarClassColor = 0xFFFFFF;
        public string LicString = "";
        public uint LicColor = 0xFFFFFF;
        public string IRating = "";
        public double CarClassEstLapTime;
        public bool IsPaceCar;
        public bool IsSpectator;
    }

    internal sealed class SessionEntry
    {
        public int SessionNum;
        public string SessionType = "";
        public string SessionName = "";
        public int? Laps;            // null = unlimited
        public double? TimeSeconds;  // null = unlimited
    }

    internal sealed class SessionInfoData
    {
        public string TrackDisplayName = "";
        public string WeatherType = "";
        public bool TeamRacing;
        public int DriverCarIdx = -1;
        public Dictionary<int, DriverEntry> Drivers = new();
        /// <summary>Tyre compounds of the player's car: index -> type ("Hard", "Wet", ...).</summary>
        public Dictionary<int, string> Tires = new();
        public List<SessionEntry> Sessions = new();
        /// <summary>Sector start points as lap fractions (SplitTimeInfo), sorted, first is 0.</summary>
        public List<double> SectorStarts = new();

        public static SessionInfoData Parse(string yaml)
        {
            var root = MiniYaml.Parse(yaml);
            var d = new SessionInfoData();

            if (root.TryGetValue("WeekendInfo", out var wo) && wo is Dictionary<string, object> wi)
            {
                d.TrackDisplayName = MiniYaml.Str(wi, "TrackDisplayName");
                d.WeatherType = MiniYaml.Str(wi, "TrackWeatherType");
                d.TeamRacing = MiniYaml.Str(wi, "TeamRacing") == "1";
            }

            if (root.TryGetValue("DriverInfo", out var dio) && dio is Dictionary<string, object> di)
            {
                d.DriverCarIdx = MiniYaml.Int(MiniYaml.Str(di, "DriverCarIdx"), -1);
                if (di.TryGetValue("DriverTires", out var to) && to is List<object> tires)
                {
                    foreach (var o in tires)
                    {
                        if (o is not Dictionary<string, object> m) continue;
                        int idx = MiniYaml.Int(MiniYaml.Str(m, "TireIndex"), -1);
                        if (idx >= 0) d.Tires[idx] = MiniYaml.Str(m, "TireCompoundType");
                    }
                }
                if (di.TryGetValue("Drivers", out var lo) && lo is List<object> list)
                {
                    foreach (var o in list)
                    {
                        if (o is not Dictionary<string, object> m) continue;
                        var e = new DriverEntry
                        {
                            CarIdx = MiniYaml.Int(MiniYaml.Str(m, "CarIdx"), -1),
                            UserName = MiniYaml.Str(m, "UserName"),
                            TeamName = MiniYaml.Str(m, "TeamName"),
                            CarNumber = MiniYaml.Str(m, "CarNumber"),
                            CarScreenName = MiniYaml.Str(m, "CarScreenName"),
                            CarScreenNameShort = MiniYaml.Str(m, "CarScreenNameShort"),
                            CarClassId = MiniYaml.Int(MiniYaml.Str(m, "CarClassID"), 0),
                            CarClassShortName = MiniYaml.Str(m, "CarClassShortName"),
                            CarClassColor = ParseColor(MiniYaml.Str(m, "CarClassColor")),
                            LicString = MiniYaml.Str(m, "LicString"),
                            LicColor = ParseColor(MiniYaml.Str(m, "LicColor")),
                            IRating = MiniYaml.Str(m, "IRating"),
                            CarClassEstLapTime = double.TryParse(MiniYaml.Str(m, "CarClassEstLapTime"), NumberStyles.Float, CultureInfo.InvariantCulture, out double est) ? est : 0,
                            IsPaceCar = MiniYaml.Str(m, "CarIsPaceCar") == "1",
                            IsSpectator = MiniYaml.Str(m, "IsSpectator") == "1",
                        };
                        if (e.CarIdx >= 0 && e.CarIdx < 64) d.Drivers[e.CarIdx] = e;
                    }
                }
            }

            if (root.TryGetValue("SplitTimeInfo", out var spo) && spo is Dictionary<string, object> sp
                && sp.TryGetValue("Sectors", out var seco) && seco is List<object> sectors)
            {
                foreach (var o in sectors)
                {
                    if (o is Dictionary<string, object> m
                        && double.TryParse(MiniYaml.Str(m, "SectorStartPct"), NumberStyles.Float, CultureInfo.InvariantCulture, out double pct)
                        && pct >= 0 && pct < 1)
                        d.SectorStarts.Add(pct);
                }
                d.SectorStarts.Sort();
            }

            if (root.TryGetValue("SessionInfo", out var sio) && sio is Dictionary<string, object> si
                && si.TryGetValue("Sessions", out var so) && so is List<object> sessions)
            {
                foreach (var o in sessions)
                {
                    if (o is not Dictionary<string, object> m) continue;
                    var s = new SessionEntry
                    {
                        SessionNum = MiniYaml.Int(MiniYaml.Str(m, "SessionNum"), -1),
                        SessionType = MiniYaml.Str(m, "SessionType"),
                        SessionName = MiniYaml.Str(m, "SessionName"),
                    };
                    var laps = MiniYaml.Str(m, "SessionLaps");
                    if (int.TryParse(laps, NumberStyles.Integer, CultureInfo.InvariantCulture, out int l) && l > 0 && l < 32767) s.Laps = l;
                    var time = MiniYaml.Str(m, "SessionTime").Split(' ', StringSplitOptions.RemoveEmptyEntries);
                    if (time.Length > 0 && double.TryParse(time[0], NumberStyles.Float, CultureInfo.InvariantCulture, out double t)
                        && t > 0 && t < 5 * 86400) s.TimeSeconds = t;
                    d.Sessions.Add(s);
                }
            }
            return d;
        }

        private static uint ParseColor(string s)
        {
            s = s.Trim();
            if (s.StartsWith("0x", StringComparison.OrdinalIgnoreCase)) s = s.Substring(2);
            if (uint.TryParse(s, NumberStyles.HexNumber, CultureInfo.InvariantCulture, out uint c) && c != 0) return c & 0xFFFFFF;
            return 0xFFFFFF;
        }
    }

    /// <summary>
    /// Tolerant, line-based parser for the subset of YAML iRacing writes
    /// (block maps, block lists incl. "- key: value" items, plain scalars).
    /// iRacing's YAML is not always strictly valid, so a real YAML library often chokes on it.
    /// </summary>
    internal static class MiniYaml
    {
        private sealed class Line
        {
            public int Indent;
            public bool Marker;   // a "-" list item marker
            public string? Key;   // null = bare scalar
            public string Value = "";
        }

        public static Dictionary<string, object> Parse(string text)
        {
            var lines = Tokenize(text);
            var root = new Dictionary<string, object>(StringComparer.Ordinal);
            int idx = 0;
            while (idx < lines.Count)
            {
                var l = lines[idx];
                if (l.Marker || l.Key == null) { idx++; continue; }
                var map = ParseMap(lines, ref idx, l.Indent);
                foreach (var kv in map) root[kv.Key] = kv.Value;
            }
            return root;
        }

        public static string Str(Dictionary<string, object> m, string key) =>
            m.TryGetValue(key, out var v) && v is string s ? s : "";

        public static int Int(string s, int fallback) =>
            int.TryParse(s, NumberStyles.Integer, CultureInfo.InvariantCulture, out int r) ? r : fallback;

        private static List<Line> Tokenize(string text)
        {
            var result = new List<Line>();
            foreach (var raw in text.Split('\n'))
            {
                var line = raw.TrimEnd('\r', ' ', '\t');
                if (line.Length == 0) continue;
                int indent = 0;
                while (indent < line.Length && line[indent] == ' ') indent++;
                var content = line.Substring(indent);
                if (content == "---" || content == "..." || content.StartsWith('#')) continue;
                if (content == "-" || content.StartsWith("- ", StringComparison.Ordinal))
                {
                    result.Add(new Line { Indent = indent, Marker = true });
                    content = content.Length > 2 ? content.Substring(2).TrimStart() : "";
                    if (content.Length == 0) continue;
                    indent += 2;
                }
                result.Add(Split(indent, content));
            }
            return result;
        }

        private static Line Split(int indent, string content)
        {
            int c = content.IndexOf(": ", StringComparison.Ordinal);
            if (c < 0 && content.EndsWith(':')) c = content.Length - 1;
            if (c < 0) return new Line { Indent = indent, Key = null, Value = Unquote(content) };
            string key = content.Substring(0, c).Trim();
            string val = c + 1 < content.Length ? content.Substring(c + 1).Trim() : "";
            return new Line { Indent = indent, Key = key, Value = Unquote(val) };
        }

        private static string Unquote(string s)
        {
            if (s.Length >= 2 && ((s[0] == '"' && s[^1] == '"') || (s[0] == '\'' && s[^1] == '\'')))
                return s.Substring(1, s.Length - 2);
            return s;
        }

        private static Dictionary<string, object> ParseMap(List<Line> lines, ref int idx, int indent)
        {
            var map = new Dictionary<string, object>(StringComparer.Ordinal);
            while (idx < lines.Count)
            {
                var l = lines[idx];
                if (l.Indent < indent) break;
                if (l.Marker)
                {
                    if (l.Indent <= indent) break; // belongs to a parent list
                    idx++;                          // stray marker, skip
                    continue;
                }
                if (l.Indent > indent || l.Key == null) { idx++; continue; }

                idx++;
                if (l.Value.Length == 0 && idx < lines.Count)
                {
                    var n = lines[idx];
                    if (n.Marker && n.Indent >= indent) { map[l.Key] = ParseList(lines, ref idx, n.Indent); continue; }
                    if (!n.Marker && n.Indent > indent && n.Key != null) { map[l.Key] = ParseMap(lines, ref idx, n.Indent); continue; }
                }
                map[l.Key] = l.Value;
            }
            return map;
        }

        private static List<object> ParseList(List<Line> lines, ref int idx, int indent)
        {
            var list = new List<object>();
            while (idx < lines.Count)
            {
                var l = lines[idx];
                if (!l.Marker || l.Indent != indent) break;
                idx++;
                if (idx < lines.Count && !lines[idx].Marker && lines[idx].Indent > indent)
                {
                    var n = lines[idx];
                    if (n.Key == null) { list.Add(n.Value); idx++; }
                    else list.Add(ParseMap(lines, ref idx, n.Indent));
                }
                else list.Add("");
            }
            return list;
        }
    }
}
