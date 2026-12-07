using System;
using System.Collections.Generic;

namespace IRacingOverlays.Model
{
    internal enum LapColor { Normal, Purple, Green, Dim }
    internal enum StintKind { Number, Out, Pit, Unknown }
    internal enum TrendKind { None, Closing, Losing }
    internal enum GapKind { None, Seconds, Laps }
    internal enum GainKind { None, Gaining, Losing }
    internal enum LapRelation { Same, LapAhead, LapBehind }

    internal readonly record struct GapValue(GapKind Kind, double Seconds, int Laps)
    {
        public static GapValue Empty => new(GapKind.None, 0, 0);
    }

    /// <summary>One display row. All strings are preformatted on the worker thread.</summary>
    internal sealed class StandingsRow
    {
        public bool IsSeparator;
        public int Position;
        public string CarNumber = "";
        public string Driver = "";
        public string Team = "";
        public string License = "";
        public uint LicenseColor = 0xFFFFFF;
        public string IRating = "";
        public uint ClassColor = 0xFFFFFF;
        public bool IsFocus, Dim;
        public string Gap = "–", Interval = "–";
        public TrendKind Trend;
        public string Best = "–";
        public bool BestPurple;
        public string Last = "–";
        public LapColor LastColor;
        public string Avg5 = "–";
        public string Stint = "–";
        public StintKind StintKind = StintKind.Unknown;
        public string Pits = "–";
        public string PitLane = "–";
        public string PrevStint = "–";
    }

    internal sealed class StandingsSnapshot
    {
        public string Info = "";
        public bool Multiclass;
        public bool TeamRacing;
        public int RowMode;
        public List<StandingsRow> Rows = new();
    }

    internal sealed class RelativeRow
    {
        public bool IsEmpty; // keeps your own row in the middle when there are fewer cars ahead
        public int Position;
        public string CarNumber = "";
        public string Driver = "";
        public string Team = "";
        public string License = "";
        public uint LicenseColor = 0xFFFFFF;
        public string IRating = "";
        public uint ClassColor = 0xFFFFFF;
        public bool IsFocus, InPit;
        public LapRelation LapRelation;
        public string Tire = "";
        public bool TireWet;
        public string Stint = "";
        public StintKind StintKind = StintKind.Unknown;
        public string Gap = "";
        public GainKind Gain;
        public int GainLevel; // 1-3 arrows
    }

    internal sealed class RelativeSnapshot
    {
        public bool Multiclass;
        public bool TeamRacing;
        public string Info = "";
        public List<RelativeRow> Rows = new();
    }

    internal sealed class WeatherSnapshot
    {
        public string Info = "";
        public string Air = "–", Track = "–", TrackTrend = "";
        public int TrendDir;
        public float[] TrackHistory = Array.Empty<float>();
        public string WindSpeed = "–", WindDetail = "";
        public double WindArrowDeg;
        public bool WindRelative;
        public string Humidity = "–", HumidityDetail = "";
        public string Sky = "–", SkyDetail = "";
        public string Rain = "–";
        public double Wetness01;
        public string WetnessText = "–";
    }
}
