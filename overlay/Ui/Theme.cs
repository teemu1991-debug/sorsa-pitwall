using System;
using System.Collections.Generic;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Documents;
using System.Windows.Media;

namespace IRacingOverlays.Ui
{
    /// <summary>All colours, fonts and sizes in one place (styled after iRacing's own UI boxes).</summary>
    internal static class Theme
    {
        public static readonly FontFamily Font = new("Roboto, Segoe UI");

        public const double FontSize = 13;
        public const double TitleSize = 13;
        public const double InfoSize = 11;
        public const double LabelSize = 10;
        public const double ValueSize = 18;
        public const double RowHeight = 22;
        public const double SeparatorHeight = 10;

        public static readonly SolidColorBrush
            Fg = Make(0xFFF2F2F2),
            FgInfo = Make(0xFFA9AEB4),
            FgLabel = Make(0xFF858B92),
            FgDim = Make(0xFF6A7076),
            Accent = Make(0xFFF5B800),      // iRacing yellow: titles, own car
            OnAccent = Make(0xFF141414),
            Purple = Make(0xFFB97CFF),
            Green = Make(0xFF4CD964),
            Red = Make(0xFFFF5A5A),
            Blue = Make(0xFF4FA3FF),
            LapAhead = Make(0xFFFF8A80),    // relative: car that is lapping you
            LapBehind = Make(0xFF7DB9FF),   // relative: car you are lapping
            Divider = Make(0x22FFFFFF),
            Track = Make(0x33FFFFFF),
            EditBorder = Make(0xFF4FA3FF);

        private static readonly Dictionary<ulong, SolidColorBrush> Cache = new();

        public static SolidColorBrush Make(uint argb)
        {
            var b = new SolidColorBrush(Color.FromArgb((byte)(argb >> 24), (byte)(argb >> 16), (byte)(argb >> 8), (byte)argb));
            b.Freeze();
            return b;
        }

        /// <summary>Dark slate panel like iRacing's boxes.</summary>
        public static SolidColorBrush Background(double opacity) =>
            Make(((uint)Math.Round(Math.Clamp(opacity, 0.0, 1.0) * 255) << 24) | 0x00191D22u);

        /// <summary>Cached brush for an RGB colour from the session info (class / license colours).</summary>
        public static SolidColorBrush Rgb(uint rgb, byte alpha = 0xFF)
        {
            ulong key = ((ulong)alpha << 32) | (rgb & 0xFFFFFFu);
            if (!Cache.TryGetValue(key, out var b))
            {
                b = Make(((uint)alpha << 24) | (rgb & 0xFFFFFFu));
                Cache[key] = b;
            }
            return b;
        }

        public static TextBlock Text(string text, Brush fg, double size, FontWeight weight)
        {
            var tb = new TextBlock { Text = text, Foreground = fg, FontFamily = Font, FontSize = size, FontWeight = weight };
            Typography.SetNumeralAlignment(tb, FontNumeralAlignment.Tabular); // digits don't jump around
            return tb;
        }
    }
}
