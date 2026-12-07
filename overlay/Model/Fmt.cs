using System;
using System.Globalization;
using IRacingOverlays.Sdk;

namespace IRacingOverlays.Model
{
    internal static class Fmt
    {
        private static readonly CultureInfo CI = CultureInfo.InvariantCulture;
        private static readonly string[] Compass8 = { "N", "NE", "E", "SE", "S", "SW", "W", "NW" };

        public static string Lap(double s)
        {
            if (double.IsNaN(s) || s <= 0) return "–";
            long ms = (long)Math.Round(s * 1000);
            long m = ms / 60000, rest = ms % 60000;
            string secPart = (rest / 1000).ToString(m > 0 ? "00" : "0", CI) + "." + (rest % 1000).ToString("000", CI);
            return m > 0 ? $"{m}:{secPart}" : secPart;
        }

        public static string Seconds(double s, bool sign)
        {
            string sg = s < 0 ? "-" : (sign ? "+" : "");
            s = Math.Abs(s);
            if (s < 59.95) return sg + s.ToString("0.0", CI);
            long t = (long)Math.Round(s * 10);
            return $"{sg}{t / 600}:{(t % 600) / 10:00}.{t % 10}";
        }

        public static string Gap(GapValue g) => g.Kind switch
        {
            GapKind.Laps => g.Laps >= 0 ? $"+{g.Laps}L" : $"-{-g.Laps}L",
            GapKind.Seconds => Seconds(g.Seconds, true),
            _ => "–",
        };

        public static string Clock(double s)
        {
            if (double.IsNaN(s) || s < 0) s = 0;
            long t = (long)s;
            return $"{t / 3600}:{(t / 60) % 60:00}:{t % 60:00}";
        }

        /// <summary>"B 3.50" -> "B3.5"</summary>
        public static string License(string lic)
        {
            var parts = lic.Split(' ', StringSplitOptions.RemoveEmptyEntries);
            if (parts.Length == 2 && double.TryParse(parts[1], NumberStyles.Float, CI, out double sr))
                return parts[0] + (Math.Floor(sr * 10) / 10).ToString("0.0", CI);
            return lic;
        }

        /// <summary>"3993" -> "4.0k", "796" -> "796"</summary>
        public static string IRating(string ir)
        {
            if (!int.TryParse(ir, NumberStyles.Integer, CI, out int v) || v <= 0) return "";
            return v >= 1000 ? (v / 1000.0).ToString("0.0", CI) + "k" : v.ToString(CI);
        }

        public static string Clip(string s, int max) => s.Length > max ? s.Substring(0, max - 1).TrimEnd() + "…" : s;

        public static string Title(string s)
        {
            if (string.IsNullOrWhiteSpace(s)) return "";
            s = s.Trim().ToLowerInvariant();
            return char.ToUpperInvariant(s[0]) + s.Substring(1);
        }

        public static bool IsFahrenheit(string unit) => unit.StartsWith("F", StringComparison.OrdinalIgnoreCase);

        public static string Temp(double c, string unit)
        {
            if (double.IsNaN(c)) return "–";
            return IsFahrenheit(unit) ? $"{c * 1.8 + 32:0.0}°F" : $"{c:0.0}°C";
        }

        public static double Norm360(double deg) { deg %= 360; return deg < 0 ? deg + 360 : deg; }

        public static double Norm180(double deg) { deg = Norm360(deg); return deg > 180 ? deg - 360 : deg; }

        public static string Compass(double deg) => Compass8[(int)Math.Round(Norm360(deg) / 45.0) % 8];

        /// <summary>Magnus formula.</summary>
        public static double DewPoint(double tempC, double rhPercent)
        {
            double g = Math.Log(Math.Max(rhPercent, 0.1) / 100.0) + 17.62 * tempC / (243.12 + tempC);
            return 243.12 * g / (17.62 - g);
        }
    }
}
