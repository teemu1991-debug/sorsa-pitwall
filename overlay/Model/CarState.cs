using System;
using System.Collections.Generic;

namespace IRacingOverlays.Model
{
    internal sealed class LapRecord
    {
        public int Number;
        public float Time;
        public bool IsOut, IsIn, Caution, FirstRaceLap, Clean;
    }

    internal sealed class PendingLap
    {
        public int Number;
        public bool IsOut, IsIn, Caution, FirstRaceLap;
        public double At;
        public float PrevLast;
    }

    internal readonly record struct IntervalSample(int Lap, int Ahead, double Interval);

    /// <summary>Everything the tracker knows about one car index.</summary>
    internal sealed class CarState
    {
        public const int Segments = 100;      // timing lines per lap
        private const int Ring = Segments * 4; // keep ~4 laps of crossings

        public readonly int Idx;
        public bool Initialized;

        // Telemetry copies
        public int LapsCompleted = -1;
        public float Pct = -1f;
        public int Surface = -1;
        public bool OnPit;
        public int OfficialPos, OfficialClassPos;
        public float LastLapTime = -1f, BestLapTime = -1f;
        public double LastLapChangedAt = double.NegativeInfinity;

        // Progress & timing lines
        public bool Synced, HasProgress;
        public int MyLap;
        public float PrevPct;
        public double PrevTime;
        public int LastAbsSeg = int.MinValue;
        public double LastProgress;
        private readonly double[] _segTime = new double[Ring];
        private readonly int[] _segId = new int[Ring];

        // Pit stops & stints
        public bool WasOnPit, VisitedStall, StintKnown, StintFromPit, SkipNextPitCount, PendingPitLoss;
        public int StintStartLaps, PitEntryLaps, PitCount;
        public double StintStartTime, PitEntryTime;
        public int PrevStintLaps = -1;
        public double LastPitLaneTime = -1; // pit entry -> pit exit of the latest stop, s
        public bool PitEntrySeen;            // entry happened while we were watching
        public double PrevStintSeconds = -1;
        public readonly List<int> CompletedStints = new();
        public readonly List<double> PitLosses = new();

        // Laps
        public bool LapTouchedPit, LapCaution, LapStartedInPit;
        public PendingLap? Pending;
        public readonly List<LapRecord> Laps = new();
        public double? Avg;

        // Trend & finish
        public bool TrendSampleDue;
        public readonly List<IntervalSample> Intervals = new();
        public int LapsAtCheckered = int.MinValue;
        public bool Finished;
        public string FrozenGap = "–", FrozenInterval = "–";

        public CarState(int idx)
        {
            Idx = idx;
            Array.Fill(_segId, int.MinValue);
        }

        /// <summary>Lap number within the current stint (outlap / race lap 1 = 1).</summary>
        public int CurrentStintLap => Math.Max(1, LapsCompleted - StintStartLaps + 1);

        /// <summary>Timed laps in the stint: the out-lap is not counted (L1 = first flying lap).</summary>
        public int TimedStintLap => Math.Max(1, CurrentStintLap - (StintFromPit ? 1 : 0));

        public bool OnOutlap => StintKnown && StintFromPit && !OnPit && LapsCompleted == StintStartLaps;

        public void StoreCross(int absSeg, double time)
        {
            int i = Index(absSeg);
            _segId[i] = absSeg;
            _segTime[i] = time;
        }

        public bool TryGetCross(int absSeg, out double time)
        {
            int i = Index(absSeg);
            if (absSeg != int.MinValue && _segId[i] == absSeg) { time = _segTime[i]; return true; }
            time = 0;
            return false;
        }

        public void ClearTiming()
        {
            Array.Fill(_segId, int.MinValue);
            Synced = false;
            LastAbsSeg = int.MinValue;
        }

        private static int Index(int absSeg) => ((absSeg % Ring) + Ring) % Ring;
    }
}
