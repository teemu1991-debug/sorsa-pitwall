using System;
using System.Collections.Generic;
using System.Linq;
using System.Text;
using IRacingOverlays.Sdk;
using IRacingOverlays.Settings;

namespace IRacingOverlays.Model
{
    /// <summary>
    /// Runs on the SDK worker thread. Tick() is called for every telemetry frame (60 Hz);
    /// BuildStandings()/BuildWeather() produce immutable snapshots for the UI (10 Hz).
    /// </summary>
    internal sealed class RaceTracker
    {
        private const int MaxCars = 64;
        private const int StateRacing = 4, StateCheckered = 5;
        private const uint FlagCaution = 0x4000, FlagCautionWaving = 0x8000;
        private const int SurfaceNotInWorld = -1, SurfaceInPitStall = 1;
        private static readonly double[] PaceFactors = { 0.997, 1.005 };
        private static readonly string[] WetnessNames = { "Unknown", "Dry", "Mostly dry", "Very lightly wet", "Lightly wet", "Moderately wet", "Very wet", "Extremely wet" };

        private readonly IRacingSdk _sdk;
        private volatile AppSettings _settings;
        private readonly CarState[] _cars = new CarState[MaxCars];
        private readonly WeatherTracker _weather = new();
        private SessionInfoData _info = new();
        private string _lastYaml = "";
        private Vars _v;
        private int _varsVersion = -1;
        private int _sessionNum = int.MinValue;
        private int _prevState = -1;
        private double _lastTime = double.NaN;
        private readonly Dictionary<int, RelTrend> _relTrends = new();
        private int _relFocus = -1;

        public RaceTracker(IRacingSdk sdk, AppSettings settings)
        {
            _sdk = sdk;
            _settings = settings;
            _v = new Vars(sdk);
            for (int i = 0; i < MaxCars; i++) _cars[i] = new CarState(i);
        }

        public AppSettings Settings { get => _settings; set => _settings = value; }
        public bool PlayerInCar => _sdk.GetBool(_v.IsOnTrack);

        public void OnSessionInfo(string yaml)
        {
            _lastYaml = yaml;
            try { _info = SessionInfoData.Parse(yaml); }
            catch (Exception ex) { Log.Error(ex, "Session info parse"); }
        }

        public void Disconnect()
        {
            Reset();
            _sessionNum = int.MinValue;
            _info = new SessionInfoData();
            _lastYaml = "";
        }

        private void Reset()
        {
            for (int i = 0; i < MaxCars; i++) _cars[i] = new CarState(i);
            _weather.Reset();
            _relTrends.Clear();
            _prevState = -1;
            _lastTime = double.NaN;
        }

        // ------------------------------------------------------------------ 60 Hz

        public void Tick()
        {
            if (_sdk.VarsVersion != _varsVersion) { _v = new Vars(_sdk); _varsVersion = _sdk.VarsVersion; }
            var v = _v;
            double t = _sdk.GetDouble(v.SessionTime);
            if (double.IsNaN(t)) return;

            int sessionNum = _sdk.GetInt(v.SessionNum, 0, -1);
            if (sessionNum != _sessionNum) { Reset(); _sessionNum = sessionNum; }

            // Replay seeks / time jumps invalidate timing-line data
            if (!double.IsNaN(_lastTime) && (t < _lastTime - 0.5 || t > _lastTime + 10))
            {
                foreach (var c in _cars) { c.ClearTiming(); c.Pending = null; }
                _weather.Reset();
            }

            var sess = CurrentSession();
            bool isRace = IsRace(sess);
            int state = _sdk.GetInt(v.SessionState);
            uint flags = (uint)_sdk.GetInt(v.SessionFlags);
            bool caution = (flags & (FlagCaution | FlagCautionWaving)) != 0;
            bool firstFrame = _prevState < 0;

            for (int i = 0; i < MaxCars; i++) UpdateCar(_cars[i], t, isRace, state, caution);

            if (isRace && !firstFrame && _prevState < StateRacing && state >= StateRacing) OnRaceStart(t);
            if (isRace && state >= StateCheckered && (firstFrame || _prevState < StateCheckered))
                foreach (var c in _cars) c.LapsAtCheckered = firstFrame ? int.MinValue : c.LapsCompleted;

            _weather.Sample(t, TrackTemperature());
            _prevState = state;
            _lastTime = t;
        }

        private void UpdateCar(CarState c, double t, bool isRace, int state, bool caution)
        {
            var v = _v;
            int i = c.Idx;
            if (!_info.Drivers.TryGetValue(i, out var drv) || drv.IsPaceCar || drv.IsSpectator) return;

            float pct = _sdk.GetFloat(v.CarIdxLapDistPct, i);
            int lap = _sdk.GetInt(v.CarIdxLap, i, -1);
            int lc = _sdk.GetInt(v.CarIdxLapCompleted, i, -1);
            int surf = _sdk.GetInt(v.CarIdxTrackSurface, i, SurfaceNotInWorld);
            bool onPit = _sdk.GetBool(v.CarIdxOnPitRoad, i);
            float lastLap = _sdk.GetFloat(v.CarIdxLastLapTime, i);

            if (lastLap != c.LastLapTime) c.LastLapChangedAt = t;
            c.LastLapTime = lastLap;
            c.BestLapTime = _sdk.GetFloat(v.CarIdxBestLapTime, i);
            c.OfficialPos = _sdk.GetInt(v.CarIdxPosition, i);
            c.OfficialClassPos = _sdk.GetInt(v.CarIdxClassPosition, i);
            c.Surface = surf;
            c.OnPit = onPit;
            bool inWorld = surf != SurfaceNotInWorld && pct >= 0f;

            if (!c.Initialized)
            {
                c.Initialized = true;
                c.LapsCompleted = lc;
                c.WasOnPit = onPit;
                c.LapStartedInPit = onPit;
                c.LastLapChangedAt = double.NegativeInfinity;
                if (isRace && state >= StateRacing && lc <= 0 && !onPit)
                {
                    c.StintKnown = true; c.StintFromPit = false;
                    c.StintStartLaps = Math.Max(0, lc); c.StintStartTime = t;
                }
            }

            // ---- lap completion
            if (lc != c.LapsCompleted)
            {
                if (lc == c.LapsCompleted + 1 && c.LapsCompleted >= 0)
                {
                    var p = new PendingLap
                    {
                        Number = lc,
                        IsOut = c.LapStartedInPit,
                        IsIn = c.LapTouchedPit && !c.LapStartedInPit,
                        Caution = c.LapCaution || caution,
                        FirstRaceLap = isRace && lc == 1,
                        At = t,
                    };
                    // CarIdxLastLapTime may update a frame before, at, or after the line crossing.
                    if (lastLap > 0f && t - c.LastLapChangedAt < 1.0) FinalizeLap(c, p, lastLap);
                    else { p.PrevLast = lastLap; c.Pending = p; }
                    c.TrendSampleDue = true;
                }
                c.LapsCompleted = lc;
                c.LapTouchedPit = onPit;
                c.LapCaution = caution;
                c.LapStartedInPit = onPit;
            }
            else
            {
                if (onPit) c.LapTouchedPit = true;
                if (caution) c.LapCaution = true;
            }

            if (c.Pending is PendingLap pending)
            {
                bool updated = lastLap > 0f && Math.Abs(lastLap - pending.PrevLast) > 0.0001f;
                if (updated || t - pending.At > 3.0)
                {
                    c.Pending = null;
                    FinalizeLap(c, pending, updated ? lastLap : -1f);
                }
            }

            // ---- pit stops & stints (ignore frames where the car is not in the world: garage, tow in progress)
            if (inWorld)
            {
                if (onPit && !c.WasOnPit) { c.PitEntryTime = t; c.PitEntryLaps = Math.Max(0, lc); c.VisitedStall = false; c.PitEntrySeen = true; }
                if (onPit && surf == SurfaceInPitStall) c.VisitedStall = true;
                if (!onPit && c.WasOnPit && c.VisitedStall) OnPitExit(c, t, lc, isRace, state);
                c.WasOnPit = onPit;
            }

            // ---- progress & timing lines
            if (inWorld) UpdateProgress(c, pct, lap, t);
            else { c.Synced = false; c.Pct = -1f; }
        }

        private void OnPitExit(CarState c, double t, int lc, bool isRace, int state)
        {
            bool racing = isRace && state >= StateRacing;
            if (c.StintKnown)
            {
                c.PrevStintLaps = Math.Max(1, c.PitEntryLaps - c.StintStartLaps + 1);
                c.PrevStintSeconds = Math.Max(0, c.PitEntryTime - c.StintStartTime);
                if (racing)
                {
                    c.CompletedStints.Add(c.PrevStintLaps);
                    if (c.CompletedStints.Count > 20) c.CompletedStints.RemoveAt(0);
                }
            }
            // Pit lane time of this stop (only when we saw the car enter the pit lane)
            double lane = t - c.PitEntryTime;
            if (c.PitEntrySeen && lane > 0 && lane < 900) c.LastPitLaneTime = lane;
            c.PitEntrySeen = false;
            if (racing && !c.SkipNextPitCount) c.PitCount++;
            c.SkipNextPitCount = false;
            c.StintKnown = true;
            c.StintFromPit = true;
            c.StintStartLaps = Math.Max(0, lc);
            c.StintStartTime = t;
            c.PendingPitLoss = racing;
            c.VisitedStall = false;
        }

        private void OnRaceStart(double t)
        {
            foreach (var c in _cars)
            {
                if (!c.Initialized) continue;
                c.PitCount = 0;
                c.CompletedStints.Clear();
                c.PitLosses.Clear();
                c.PrevStintLaps = -1;
                c.PrevStintSeconds = -1;
                c.LastPitLaneTime = -1;
                c.PitEntrySeen = false; // a pit-lane start is not a stop
                c.Laps.Clear();
                c.Avg = null;
                c.Intervals.Clear();
                c.PendingPitLoss = false;
                c.Finished = false;
                if (c.OnPit)
                {
                    // pit lane start: stint begins when the car leaves the pit lane, not counted as a stop
                    c.StintKnown = false;
                    c.VisitedStall = true;
                    c.SkipNextPitCount = true;
                }
                else
                {
                    c.StintKnown = true;
                    c.StintFromPit = false;
                    c.StintStartLaps = Math.Max(0, c.LapsCompleted);
                    c.StintStartTime = t;
                }
                c.LapTouchedPit = c.OnPit;
                c.LapCaution = false;
                c.LapStartedInPit = c.OnPit;
            }
        }

        private static void UpdateProgress(CarState c, float pct, int lap, double t)
        {
            c.Pct = pct;
            if (!c.Synced)
            {
                c.MyLap = lap;
                c.PrevPct = pct;
                c.PrevTime = t;
                c.LastAbsSeg = SegOf(c.MyLap + pct);
                c.Synced = true;
                c.HasProgress = true;
                c.LastProgress = c.MyLap + pct;
                return;
            }

            int lapBefore = c.MyLap;
            if (c.PrevPct > 0.8f && pct < 0.2f) c.MyLap++;
            else if (c.PrevPct < 0.2f && pct > 0.8f) c.MyLap--;

            // Mid-lap, CarIdxLap is unambiguous: correct any drift from line-crossing glitches.
            if (lap >= 0 && pct > 0.25f && pct < 0.75f && c.MyLap != lap)
            {
                int diff = lap - c.MyLap;
                c.MyLap = lap;
                lapBefore += diff;
                c.LastAbsSeg += diff * CarState.Segments;
            }

            double prevAbs = lapBefore + c.PrevPct, abs = c.MyLap + pct;
            int seg = SegOf(abs);
            int delta = seg - c.LastAbsSeg;
            if (delta > 0 && delta <= 30 && abs > prevAbs)
            {
                for (int k = c.LastAbsSeg + 1; k <= seg; k++)
                {
                    double boundary = k / (double)CarState.Segments;
                    double f = Math.Clamp((boundary - prevAbs) / (abs - prevAbs), 0.0, 1.0);
                    c.StoreCross(k, c.PrevTime + f * (t - c.PrevTime));
                }
                c.LastAbsSeg = seg;
            }
            else if (delta > 30 || delta < -3)
            {
                c.LastAbsSeg = seg; // teleport / reset: start over from here
            }
            c.PrevPct = pct;
            c.PrevTime = t;
            c.LastProgress = abs;
        }

        private static int SegOf(double abs) => (int)Math.Floor(abs * CarState.Segments);

        private void FinalizeLap(CarState c, PendingLap p, float time)
        {
            var b = _settings.Behavior;
            var rec = new LapRecord { Number = p.Number, Time = time, IsOut = p.IsOut, IsIn = p.IsIn, Caution = p.Caution, FirstRaceLap = p.FirstRaceLap };

            float best = c.BestLapTime > 0 ? c.BestLapTime : float.MaxValue;
            foreach (var l in c.Laps) if (l.Time > 0 && l.Time < best) best = l.Time;
            if (time > 0 && time < best) best = time;
            rec.Clean = time > 0 && !rec.IsOut && !rec.IsIn && !rec.Caution && !rec.FirstRaceLap && time <= best * b.CleanLapFactor;

            c.Laps.Add(rec);
            if (c.Laps.Count > 40) c.Laps.RemoveAt(0);
            c.Avg = AverageClean(c, b.Avg5MinLaps);

            if (c.PendingPitLoss)
            {
                c.PendingPitLoss = false;
                if (c.Avg is double avg && time > 0)
                {
                    double loss = double.NaN;
                    var prev = c.Laps.Count >= 2 ? c.Laps[^2] : null;
                    if (rec.IsOut && prev != null && prev.IsIn && prev.Time > 0 && prev.Number == rec.Number - 1)
                        loss = prev.Time + time - 2 * avg;       // in-lap + out-lap
                    else if (rec.IsIn)
                        loss = time - avg;                        // pit lane fully inside one lap
                    if (loss > 3 && loss < 600)
                    {
                        c.PitLosses.Add(loss);
                        if (c.PitLosses.Count > 10) c.PitLosses.RemoveAt(0);
                    }
                }
            }
        }

        private static double? AverageClean(CarState c, int minLaps)
        {
            double sum = 0;
            int n = 0;
            for (int i = c.Laps.Count - 1; i >= 0 && n < 5; i--)
            {
                if (!c.Laps[i].Clean) continue;
                sum += c.Laps[i].Time;
                n++;
            }
            return n >= Math.Max(1, minLaps) ? sum / n : null;
        }

        // ------------------------------------------------------------------ standings snapshot

        public StandingsSnapshot BuildStandings()
        {
            var snap = new StandingsSnapshot();
            var info = _info;
            var st = _settings;
            if (info.Drivers.Count == 0) { snap.Info = "Waiting for session…"; return snap; }

            var sess = CurrentSession();
            bool isRace = IsRace(sess);
            int state = _sdk.GetInt(_v.SessionState);
            double timeRemain = _sdk.GetDouble(_v.SessionTimeRemain);
            int focus = FocusCar();
            snap.Multiclass = info.Drivers.Values.Where(d => !d.IsPaceCar && !d.IsSpectator).Select(d => d.CarClassId).Distinct().Count() > 1;
            snap.TeamRacing = info.TeamRacing;

            int classId;
            if (focus >= 0 && info.Drivers.TryGetValue(focus, out var fd)) classId = fd.CarClassId;
            else classId = info.Drivers.Values
                .Where(d => !d.IsPaceCar && !d.IsSpectator)
                .OrderBy(d => _cars[d.CarIdx].OfficialPos > 0 ? _cars[d.CarIdx].OfficialPos : int.MaxValue)
                .Select(d => d.CarClassId)
                .FirstOrDefault();

            var cls = new List<CarState>();
            foreach (var d in info.Drivers.Values)
            {
                if (d.IsPaceCar || d.IsSpectator || d.CarClassId != classId) continue;
                var car = _cars[d.CarIdx];
                if (!car.Initialized) continue;
                // Practice/qualifying: like iRacing, list only cars that have been on track
                if (!isRace && car.BestLapTime <= 0 && !car.HasProgress && car.Idx != focus) continue;
                cls.Add(car);
            }
            if (cls.Count == 0) { snap.Info = "No cars"; return snap; }

            SortCars(cls, isRace && state == StateRacing);
            var leader = cls[0];
            float classBest = float.MaxValue;
            foreach (var c in cls) if (c.BestLapTime > 0 && c.BestLapTime < classBest) classBest = c.BestLapTime;
            if (classBest == float.MaxValue) classBest = -1f;
            var profile = ResolveProfile(classId);

            var all = new List<StandingsRow>(cls.Count);
            for (int j = 0; j < cls.Count; j++)
            {
                var c = cls[j];
                var d = info.Drivers[c.Idx];
                var r = new StandingsRow
                {
                    Position = j + 1,
                    CarNumber = d.CarNumber.Length > 0 ? "#" + d.CarNumber : "",
                    Driver = Fmt.Clip(d.UserName, 26),
                    Team = Fmt.Clip(d.TeamName, 30),
                    License = Fmt.License(d.LicString),
                    LicenseColor = d.LicColor,
                    IRating = Fmt.IRating(d.IRating),
                    ClassColor = d.CarClassColor,
                    IsFocus = c.Idx == focus,
                    Dim = c.Surface == SurfaceNotInWorld,
                };
                FillGaps(r, c, j, cls, isRace, state);
                c.TrendSampleDue = false;

                // Lap times
                r.Best = Fmt.Lap(c.BestLapTime);
                r.BestPurple = classBest > 0 && c.BestLapTime > 0 && Math.Abs(c.BestLapTime - classBest) < 0.0005f;
                r.Last = Fmt.Lap(c.LastLapTime);
                var lastRec = c.Laps.Count > 0 ? c.Laps[^1] : null;
                if (c.LastLapTime <= 0) r.LastColor = LapColor.Normal;
                else if (classBest > 0 && Math.Abs(c.LastLapTime - classBest) < 0.0005f) r.LastColor = LapColor.Purple;
                else if (c.BestLapTime > 0 && Math.Abs(c.LastLapTime - c.BestLapTime) < 0.0005f) r.LastColor = LapColor.Green;
                else if (lastRec != null && lastRec.Number == c.LapsCompleted && (lastRec.IsIn || lastRec.IsOut)) r.LastColor = LapColor.Dim;
                r.Avg5 = c.Avg is double a ? Fmt.Lap(a) : "–";

                // Stint
                if (c.OnPit && c.Surface != SurfaceNotInWorld) { r.Stint = "PIT"; r.StintKind = StintKind.Pit; }
                else if (c.OnOutlap) { r.Stint = "OUT"; r.StintKind = StintKind.Out; }
                else if (c.StintKnown) { r.Stint = c.TimedStintLap.ToString(); r.StintKind = StintKind.Number; }
                else { r.Stint = "–"; r.StintKind = StintKind.Unknown; }

                r.Pits = !isRace ? "–" : profile.MinPitStops > 0 ? $"{c.PitCount}/{profile.MinPitStops}" : c.PitCount.ToString();
                r.PitLane = c.LastPitLaneTime > 0 ? Fmt.Seconds(c.LastPitLaneTime, false) : "–";
                r.PrevStint = c.PrevStintLaps > 0 ? $"{c.PrevStintLaps}L {(int)Math.Round(c.PrevStintSeconds / 60.0)}m" : "–";
                all.Add(r);
            }

            // Row selection
            var mode = st.Standings.RowMode;
            snap.RowMode = (int)mode;
            int n = Math.Clamp(st.Standings.NearbyCount, 0, 10);
            int fi = cls.FindIndex(c => c.Idx == focus);
            if (mode == RowMode.All)
            {
                snap.Rows.AddRange(all.Take(Math.Max(1, st.Standings.MaxRows)));
            }
            else
            {
                if (fi < 0) fi = 0;
                int start = Math.Max(0, fi - n);
                int end = Math.Min(all.Count - 1, start + 2 * n);
                start = Math.Max(0, end - 2 * n);
                if (mode == RowMode.LeaderAndNearby && start > 0)
                {
                    snap.Rows.Add(all[0]);
                    if (start > 1) snap.Rows.Add(new StandingsRow { IsSeparator = true });
                }
                for (int k = start; k <= end; k++) snap.Rows.Add(all[k]);
            }

            // Header info (right side): [class ·] session · laps · time
            var d0 = info.Drivers[leader.Idx];
            string className = d0.CarClassShortName.Length > 0 ? d0.CarClassShortName : d0.CarScreenNameShort;
            string sessName = sess == null ? "" : Fmt.Title(sess.SessionName.Length > 0 ? sess.SessionName : sess.SessionType);
            var parts = new List<string>();
            if (snap.Multiclass && className.Length > 0) parts.Add(className);
            if (sessName.Length > 0) parts.Add(sessName);
            string rest = HeaderRight(sess, isRace, state, timeRemain, leader, profile);
            if (rest.Length > 0) parts.Add(rest);
            snap.Info = string.Join(" · ", parts);
            return snap;
        }

        private void FillGaps(StandingsRow r, CarState c, int j, List<CarState> cls, bool isRace, int state)
        {
            if (j == 0) { r.Gap = "–"; r.Interval = "–"; return; }
            var ahead = cls[j - 1];
            var leader = cls[0];
            if (isRace)
            {
                // Measure against cars that are actually on track
                if (!c.Synced) { r.Gap = "–"; r.Interval = "–"; return; }
                leader = cls.FirstOrDefault(x => x.Synced) ?? leader;
                for (int k = j - 1; k >= 0; k--) if (cls[k].Synced) { ahead = cls[k]; break; }
                if (ReferenceEquals(leader, c)) { r.Gap = "–"; r.Interval = "–"; return; }
            }

            if (!isRace)
            {
                r.Gap = BestDiff(c, leader);
                r.Interval = BestDiff(c, ahead);
                return;
            }
            if (state < StateRacing) { r.Gap = "–"; r.Interval = "–"; return; }
            if (state >= StateCheckered && c.Finished) { r.Gap = c.FrozenGap; r.Interval = c.FrozenInterval; return; }

            var g = Gap(c, leader);
            var iv = Gap(c, ahead);
            r.Gap = Fmt.Gap(g);
            r.Interval = iv.Kind == GapKind.Seconds ? Fmt.Seconds(iv.Seconds, false) : Fmt.Gap(iv);

            if (state == StateRacing && iv.Kind == GapKind.Seconds)
            {
                if (c.TrendSampleDue)
                {
                    c.Intervals.Add(new IntervalSample(c.LapsCompleted, ahead.Idx, iv.Seconds));
                    if (c.Intervals.Count > 12) c.Intervals.RemoveAt(0);
                }
                r.Trend = TrendOf(c, ahead.Idx);
            }

            if (state >= StateCheckered && !c.Finished && c.LapsCompleted > c.LapsAtCheckered)
            {
                c.Finished = true;
                c.FrozenGap = r.Gap;
                c.FrozenInterval = r.Interval;
            }
        }

        private static string BestDiff(CarState c, CarState other) =>
            c.BestLapTime > 0 && other.BestLapTime > 0 ? Fmt.Seconds(c.BestLapTime - other.BestLapTime, true) : "–";

        private TrendKind TrendOf(CarState c, int aheadIdx)
        {
            var h = c.Intervals;
            if (h.Count < 2) return TrendKind.None;
            var last = h[^1];
            if (last.Ahead != aheadIdx) return TrendKind.None;
            var b = _settings.Behavior;
            for (int k = 0; k < h.Count - 1; k++)
            {
                var e = h[k];
                if (e.Ahead != aheadIdx || e.Lap < last.Lap - Math.Max(1, b.TrendLaps)) continue;
                double diff = last.Interval - e.Interval;
                if (diff < -b.TrendThresholdSeconds) return TrendKind.Closing;
                if (diff > b.TrendThresholdSeconds) return TrendKind.Losing;
                return TrendKind.None;
            }
            return TrendKind.None;
        }

        /// <summary>Gap of b behind a. Uses per-car timing lines (100 per lap) for accuracy.</summary>
        private static GapValue Gap(CarState b, CarState a)
        {
            if (!a.HasProgress || !b.HasProgress) return GapValue.Empty;
            double d = a.LastProgress - b.LastProgress;
            if (d >= 1.0) return new GapValue(GapKind.Laps, 0, (int)Math.Floor(d));
            if (d <= -1.0) return new GapValue(GapKind.Laps, 0, -(int)Math.Floor(-d));
            if (d >= 0)
            {
                if (b.TryGetCross(b.LastAbsSeg, out double tb) && a.TryGetCross(b.LastAbsSeg, out double ta))
                    return new GapValue(GapKind.Seconds, tb - ta, 0);
            }
            else if (a.TryGetCross(a.LastAbsSeg, out double ta2) && b.TryGetCross(a.LastAbsSeg, out double tb2))
            {
                return new GapValue(GapKind.Seconds, -(ta2 - tb2), 0);
            }
            double pace = b.Avg ?? (b.BestLapTime > 0 ? b.BestLapTime : a.BestLapTime > 0 ? a.BestLapTime : 0);
            return pace > 0 ? new GapValue(GapKind.Seconds, d * pace, 0) : GapValue.Empty;
        }

        private static void SortCars(List<CarState> list, bool live)
        {
            if (!live)
            {
                list.Sort(OfficialCompare);
                return;
            }
            // Live race order for cars on track; cars not in the world (garage, disconnected, towing)
            // keep their official position instead of a frozen track position.
            var onTrack = list.Where(c => c.Synced && c.HasProgress).ToList();
            var off = list.Where(c => !(c.Synced && c.HasProgress)).ToList();
            onTrack.Sort((a, b) =>
            {
                int cmp = b.LastProgress.CompareTo(a.LastProgress);
                return cmp != 0 ? cmp : OfficialCompare(a, b);
            });
            off.Sort(OfficialCompare);
            list.Clear();
            list.AddRange(onTrack);
            foreach (var c in off)
            {
                int at = c.OfficialClassPos > 0 ? c.OfficialClassPos - 1 : list.Count;
                list.Insert(Math.Clamp(at, 0, list.Count), c);
            }
        }

        private static int OfficialCompare(CarState a, CarState b)
        {
            int pa = a.OfficialClassPos > 0 ? a.OfficialClassPos : int.MaxValue;
            int pb = b.OfficialClassPos > 0 ? b.OfficialClassPos : int.MaxValue;
            if (pa != pb) return pa.CompareTo(pb);
            float ba = a.BestLapTime > 0 ? a.BestLapTime : float.MaxValue;
            float bb = b.BestLapTime > 0 ? b.BestLapTime : float.MaxValue;
            if (ba != bb) return ba.CompareTo(bb);
            return a.Idx.CompareTo(b.Idx);
        }

        private string HeaderRight(SessionEntry? sess, bool isRace, int state, double timeRemain, CarState leader, EstimateProfile profile)
        {
            bool timed = sess?.TimeSeconds != null;
            string time = timed && state <= StateRacing && !double.IsNaN(timeRemain) && timeRemain >= 0
                ? $"{Fmt.Clock(timeRemain)} left" : "";
            if (!isRace || sess == null) return time;

            string lapPart;
            int lapNow = Math.Max(1, leader.LapsCompleted + 1);
            if (state >= StateCheckered) lapPart = $"Lap {Math.Max(1, leader.LapsCompleted)} · Finished";
            else if (state < StateRacing) lapPart = sess.Laps is int l0 && !timed ? $"{l0} laps" : "Pre-race";
            else
            {
                var est = EstimateClassLaps(sess, timeRemain, leader, profile);
                if (est == null) lapPart = $"Lap {lapNow}";
                else
                {
                    var (lo, hi, exact) = est.Value;
                    lapPart = exact ? $"Lap {lapNow} / {hi}" : lo == hi ? $"Lap {lapNow} / ~{hi}" : $"Lap {lapNow} / ~{lo}–{hi}";
                }
            }
            return time.Length > 0 ? $"{lapPart} · {time}" : lapPart;
        }

        // ------------------------------------------------------------------ race length estimate

        private (int lo, int hi, bool exact)? EstimateClassLaps(SessionEntry sess, double timeRemain, CarState classLeader, EstimateProfile p)
        {
            bool timed = sess.TimeSeconds != null;
            int? lapLimit = sess.Laps;
            if (!timed && lapLimit == null) return null;

            CarState? overall = null;
            foreach (var d in _info.Drivers.Values)
            {
                if (d.IsPaceCar || d.IsSpectator) continue;
                var c = _cars[d.CarIdx];
                if (!c.HasProgress) continue;
                if (overall == null || c.LastProgress > overall.LastProgress) overall = c;
            }
            if (overall == null) return null;

            bool sameCar = overall.Idx == classLeader.Idx;
            if (!timed && sameCar) return (lapLimit!.Value, lapLimit.Value, true);

            double? pl = Pace(overall), pc = Pace(classLeader);
            if (pl == null || pc == null) return null;
            var pOverall = ResolveProfile(ClassOf(overall));

            int lo = int.MaxValue, hi = int.MinValue;
            foreach (double f in PaceFactors)
            {
                int totalOverall = timed ? OverallLapsTimed(overall, pl.Value * f, timeRemain, pOverall) : lapLimit!.Value;
                if (timed && lapLimit is int lim) totalOverall = Math.Min(totalOverall, lim);
                int total = sameCar ? totalOverall : ClassLaps(classLeader, pc.Value * f, overall, pl.Value * f, totalOverall, p, pOverall);
                lo = Math.Min(lo, total);
                hi = Math.Max(hi, total);
            }
            return (lo, hi, false);
        }

        private static double? Pace(CarState c)
        {
            if (c.Avg is double avg) return avg;
            return c.BestLapTime > 0 ? c.BestLapTime * 1.01 : null;
        }

        /// <summary>Total laps the overall leader will complete in a timed race (they finish the lap in progress when time runs out).</summary>
        private int OverallLapsTimed(CarState c, double pace, double timeRemain, EstimateProfile p)
        {
            double x = Math.Max(0, c.LastProgress - 1); // completed laps incl. fraction (CarIdxLap = lap being driven)
            int completed = (int)Math.Floor(x);
            double f = 1 - (x - completed);
            if (double.IsNaN(timeRemain) || timeRemain <= 0) return completed + 1;
            int laps0 = LapsInTime(completed, f, pace, timeRemain);
            int stops = RemainingStops(c, laps0 - completed, p);
            return LapsInTime(completed, f, pace, timeRemain - stops * PitLoss(c, p));
        }

        private static int LapsInTime(int completed, double f, double pace, double time) =>
            time <= f * pace ? completed + 1 : completed + 1 + (int)Math.Ceiling((time - f * pace) / pace);

        /// <summary>Laps the class leader will complete: they take the flag at their first line crossing after the overall leader finishes.</summary>
        private int ClassLaps(CarState cl, double pc, CarState leader, double pl, int totalOverall, EstimateProfile p, EstimateProfile pLeader)
        {
            double xl = Math.Max(0, leader.LastProgress - 1);
            double distLeft = Math.Max(0, totalOverall - xl);
            int stopsL = RemainingStops(leader, (int)Math.Ceiling(distLeft), pLeader);
            double tf = distLeft * pl + stopsL * PitLoss(leader, pLeader);
            int stopsC = RemainingStops(cl, (int)Math.Ceiling(tf / pc), p);
            double d = Math.Max(0, (tf - stopsC * PitLoss(cl, p)) / pc);
            double xc = Math.Max(0, cl.LastProgress - 1);
            return (int)Math.Ceiling(xc + d - 1e-6);
        }

        private int RemainingStops(CarState c, int lapsToGo, EstimateProfile p)
        {
            int stops = 0;
            int len = StintLaps(c, p);
            if (len > 0 && lapsToGo > 0)
            {
                int cur = c.OnPit ? 0 : c.StintKnown ? c.CurrentStintLap : len / 2;
                int left = Math.Max(0, len - cur);
                if (lapsToGo > left) stops = (int)Math.Ceiling((lapsToGo - left) / (double)len);
            }
            if (p.MinPitStops > 0)
            {
                int done = c.PitCount + (c.OnPit && c.VisitedStall ? 1 : 0);
                stops = Math.Max(stops, p.MinPitStops - done);
            }
            return Math.Max(0, stops);
        }

        private int StintLaps(CarState c, EstimateProfile p)
        {
            int own = TypicalStint(c.CompletedStints);
            if (own > 0) return own;
            int cid = ClassOf(c);
            var classStints = new List<int>();
            foreach (var d in _info.Drivers.Values)
                if (d.CarClassId == cid && !d.IsPaceCar && !d.IsSpectator) classStints.AddRange(_cars[d.CarIdx].CompletedStints);
            int cls = TypicalStint(classStints);
            return cls > 0 ? cls : p.StintLaps;
        }

        private static int TypicalStint(List<int> stints)
        {
            if (stints.Count == 0) return 0;
            int max = stints.Max();
            var full = stints.Where(s => s >= max * 0.7).ToList(); // ignore splash-and-dash / damage stops
            return (int)Math.Round(full.Average());
        }

        private double PitLoss(CarState c, EstimateProfile p)
        {
            if (c.PitLosses.Count > 0) return c.PitLosses.Average();
            int cid = ClassOf(c);
            double sum = 0;
            int n = 0;
            foreach (var d in _info.Drivers.Values)
            {
                if (d.CarClassId != cid || d.IsPaceCar || d.IsSpectator) continue;
                foreach (var l in _cars[d.CarIdx].PitLosses) { sum += l; n++; }
            }
            return n > 0 ? sum / n : p.PitLossSeconds;
        }

        private EstimateProfile ResolveProfile(int classId)
        {
            var est = _settings.Estimate;
            var result = new EstimateProfile
            {
                StintLaps = est.DefaultStintLaps,
                PitLossSeconds = est.DefaultPitLossSeconds,
                MinPitStops = est.DefaultMinPitStops,
            };
            string track = _info.TrackDisplayName;
            var d = _info.Drivers.Values.FirstOrDefault(x => x.CarClassId == classId && !x.IsPaceCar && !x.IsSpectator);
            foreach (var pr in est.Profiles)
            {
                bool trackOk = string.IsNullOrWhiteSpace(pr.Track) || track.Contains(pr.Track, StringComparison.OrdinalIgnoreCase);
                bool classOk = string.IsNullOrWhiteSpace(pr.CarClass) || (d != null &&
                    (d.CarClassShortName.Contains(pr.CarClass, StringComparison.OrdinalIgnoreCase)
                     || d.CarScreenName.Contains(pr.CarClass, StringComparison.OrdinalIgnoreCase)
                     || d.CarScreenNameShort.Contains(pr.CarClass, StringComparison.OrdinalIgnoreCase)));
                if (!trackOk || !classOk) continue;
                if (pr.StintLaps > 0) result.StintLaps = pr.StintLaps;
                if (pr.PitLossSeconds > 0) result.PitLossSeconds = pr.PitLossSeconds;
                if (pr.MinPitStops > 0) result.MinPitStops = pr.MinPitStops;
                break;
            }
            return result;
        }

        // ------------------------------------------------------------------ relative snapshot

        public RelativeSnapshot BuildRelative()
        {
            var snap = new RelativeSnapshot();
            var info = _info;
            var rs = _settings.Relative;
            if (info.Drivers.Count == 0) { snap.Info = "Waiting for session…"; return snap; }
            int focus = FocusCar();
            if (focus < 0 || !info.Drivers.TryGetValue(focus, out var meD)) return snap;
            var me = _cars[focus];
            if (!me.Synced) return snap;

            var sess = CurrentSession();
            bool isRace = IsRace(sess);
            int state = _sdk.GetInt(_v.SessionState);
            bool racing = isRace && state == StateRacing;
            snap.Multiclass = info.Drivers.Values.Where(d => !d.IsPaceCar && !d.IsSpectator).Select(d => d.CarClassId).Distinct().Count() > 1;
            snap.TeamRacing = info.TeamRacing;

            if (_relFocus != focus) { _relTrends.Clear(); _relFocus = focus; }
            double refLap = meD.CarClassEstLapTime > 0 ? meD.CarClassEstLapTime
                : me.Avg ?? (me.BestLapTime > 0 ? me.BestLapTime : 100);
            float myEst = _sdk.GetFloat(_v.CarIdxEstTime, focus);
            double now = _sdk.GetDouble(_v.SessionTime);
            bool measured = !rs.GapSource.Equals("Estimated", StringComparison.OrdinalIgnoreCase);
            var positions = ClassPositions(racing);

            var entries = new List<(CarState c, DriverEntry d, double dp, double g)>();
            foreach (var d in info.Drivers.Values)
            {
                if (d.IsPaceCar || d.IsSpectator) continue;
                var c = _cars[d.CarIdx];
                if (!c.Synced || c.Surface == SurfaceNotInWorld) continue;
                if (c.Idx == focus) { entries.Add((c, d, 0, 0)); continue; }
                // While driving, leave out cars parked in the pits for a long time
                if (!me.OnPit && c.OnPit && rs.HideParkedAfterSeconds > 0 && now - c.PitEntryTime > rs.HideParkedAfterSeconds) continue;
                double dp = WrapHalf(c.Pct - me.Pct);
                double est = EstGap(c, dp, myEst, refLap);
                double g = measured ? ProfileGap(me, c, dp, refLap) ?? ScaleByPace(est, dp >= 0 ? me : c, refLap) : est;
                entries.Add((c, d, dp, g));
                if (d.CarClassId == meD.CarClassId) UpdateRelTrend(me, c, rs);
            }

            int nAhead = Math.Clamp(rs.CarsAhead, 0, 10), nBehind = Math.Clamp(rs.CarsBehind, 0, 10);
            var ahead = entries.Where(e => e.c.Idx != focus && e.dp >= 0).OrderBy(e => e.dp).Take(nAhead).Reverse().ToList();
            var behind = entries.Where(e => e.c.Idx != focus && e.dp < 0).OrderByDescending(e => e.dp).Take(nBehind);
            var rows = ahead.Concat(entries.Where(e => e.c.Idx == focus)).Concat(behind);
            for (int i = ahead.Count; i < nAhead; i++) snap.Rows.Add(new RelativeRow { IsEmpty = true }); // own row stays in the middle

            foreach (var (c, d, dp, g) in rows)
            {
                bool isMe = c.Idx == focus;
                var r = new RelativeRow
                {
                    Position = positions.TryGetValue(c.Idx, out int p) ? p : 0,
                    CarNumber = d.CarNumber.Length > 0 ? "#" + d.CarNumber : "",
                    Driver = Fmt.Clip(d.UserName, 26),
                    Team = Fmt.Clip(d.TeamName, 30),
                    License = Fmt.License(d.LicString),
                    LicenseColor = d.LicColor,
                    IRating = Fmt.IRating(d.IRating),
                    ClassColor = d.CarClassColor,
                    IsFocus = isMe,
                    InPit = c.OnPit,
                    Gap = isMe ? "0.0" : g.ToString("0.0"),
                };

                // iRacing colouring: red = car that is lapping you, blue = car you are lapping
                if (racing && !isMe && !c.OnPit)
                {
                    int lapDiff = (int)Math.Round(c.LastProgress - me.LastProgress - dp);
                    r.LapRelation = lapDiff > 0 ? LapRelation.LapAhead : lapDiff < 0 ? LapRelation.LapBehind : LapRelation.Same;
                }

                int comp = _sdk.GetInt(_v.CarIdxTireCompound, c.Idx, -1);
                (r.Tire, r.TireWet) = TireLabel(comp);

                if (c.OnPit) { r.Stint = "PIT"; r.StintKind = StintKind.Pit; }
                else if (c.OnOutlap) { r.Stint = "OUT"; r.StintKind = StintKind.Out; }
                else if (c.StintKnown) { r.Stint = "L" + c.TimedStintLap; r.StintKind = StintKind.Number; }

                if (!isMe && d.CarClassId == meD.CarClassId && _relTrends.TryGetValue(c.Idx, out var tr) && tr.Level > 0)
                {
                    r.Gain = tr.State;
                    r.GainLevel = tr.Level;
                }
                snap.Rows.Add(r);
            }
            return snap;
        }

        private static double WrapHalf(double d)
        {
            d %= 1.0;
            if (d > 0.5) d -= 1.0;
            else if (d <= -0.5) d += 1.0;
            return d;
        }

        /// <summary>iRacing-style relative gap from CarIdxEstTime (positive = ahead on track).</summary>
        private double EstGap(CarState o, double dp, float myEst, double refLap)
        {
            float oe = _sdk.GetFloat(_v.CarIdxEstTime, o.Idx);
            if (float.IsNaN(oe) || float.IsNaN(myEst) || oe <= 0 || myEst <= 0) return dp * refLap;
            double g = oe - myEst;
            if (dp >= 0 && g < 0) g += refLap;
            else if (dp < 0 && g > 0) g -= refLap;
            return Math.Abs(g) > refLap * 0.6 ? dp * refLap : g;
        }

        /// <summary>
        /// Gap as the time the trailing car needed for this stretch of track on its latest pass, i.e. its real speed
        /// (positive = other car ahead). Works while you are parked in the pits, too.
        /// </summary>
        private static double? ProfileGap(CarState me, CarState o, double dp, double refLap)
        {
            if (dp >= 0) return Traverse(me, me.Pct, dp, refLap);         // I trail: my time from my spot to theirs
            double? t = Traverse(o, o.Pct, -dp, refLap);                  // they trail: their time from their spot to mine
            return t.HasValue ? -t.Value : null;
        }

        /// <summary>Time car c took on its most recent complete pass from fromPct over dist (fraction of a lap).</summary>
        private static double? Traverse(CarState c, float fromPct, double dist, double refLap)
        {
            const int n = CarState.Segments;
            if (c.LastAbsSeg == int.MinValue || fromPct < 0 || dist <= 0) return null;
            if (dist < 1.0 / n) return dist * refLap;                     // same timing segment: too short to measure
            double lastDone = (c.LastAbsSeg - 1) / (double)n;              // the end point needs both its boundaries crossed
            double start = Math.Floor(lastDone - dist - fromPct) + fromPct; // latest start at fromPct that is complete
            double? t0 = TimeAt(c, start), t1 = TimeAt(c, start + dist);
            if (t0 == null || t1 == null) return null;
            double t = t1.Value - t0.Value;
            return t > 0 && t < dist * refLap * 1.6 ? t : null;           // reject passes that included a stop or an incident
        }

        private static double? TimeAt(CarState c, double abs)
        {
            double x = abs * CarState.Segments;
            int k = (int)Math.Floor(x);
            if (!c.TryGetCross(k, out double a) || !c.TryGetCross(k + 1, out double b)) return null;
            return a + (x - k) * (b - a);
        }

        /// <summary>Fallback: iRacing's estimate scaled from the class reference lap to the trailing car's real pace.</summary>
        private static double ScaleByPace(double estGap, CarState trailing, double refLap)
        {
            double pace = trailing.Avg ?? (trailing.LastLapTime > 0 ? trailing.LastLapTime : trailing.BestLapTime > 0 ? trailing.BestLapTime : refLap);
            if (pace < refLap * 0.8 || pace > refLap * 1.3) pace = refLap;
            return estGap * pace / refLap;
        }

        /// <summary>Measured on-track gap from the timing lines (positive = other is ahead of me on track).</summary>
        private static double? TrackGap(CarState me, CarState o)
        {
            if (!me.Synced || !o.Synced || me.LastAbsSeg == int.MinValue || o.LastAbsSeg == int.MinValue) return null;
            const int n = CarState.Segments;
            if (WrapHalf(o.Pct - me.Pct) >= 0)
            {
                // when did the other car pass the point I just passed?
                if (!me.TryGetCross(me.LastAbsSeg, out double tm)) return null;
                int k = o.LastAbsSeg - Mod(o.LastAbsSeg - Mod(me.LastAbsSeg, n), n);
                return o.TryGetCross(k, out double to) ? tm - to : null;
            }
            else
            {
                // when did I pass the point the other car just passed?
                if (!o.TryGetCross(o.LastAbsSeg, out double to)) return null;
                int k = me.LastAbsSeg - Mod(me.LastAbsSeg - Mod(o.LastAbsSeg, n), n);
                return me.TryGetCross(k, out double tm) ? -(to - tm) : null;
            }
        }

        private static int Mod(int x, int m) => ((x % m) + m) % m;

        /// <summary>
        /// Gaining/losing vs a same-class car: compares the gap now with the gap at the same track position one lap ago,
        /// so corner-vs-straight differences cancel out. 1-3 arrows at TrendLevels, with TrendHysteresis before a level drops.
        /// </summary>
        private void UpdateRelTrend(CarState me, CarState o, RelativeSettings rs)
        {
            if (!_relTrends.TryGetValue(o.Idx, out var tr)) { tr = new RelTrend(); _relTrends[o.Idx] = tr; }
            if (me.OnPit || o.OnPit) { tr.Clear(); return; }

            bool sectorMode = !rs.TrendMode.Equals("Lap", StringComparison.OrdinalIgnoreCase) && _info.SectorStarts.Count >= 2;
            if (sectorMode)
            {
                // Latest sector both cars have driven = the sector the trailing car completed last
                bool otherAhead = WrapHalf(o.Pct - me.Pct) >= 0;
                var trailing = otherAhead ? me : o;
                var leading = otherAhead ? o : me;
                if (!LastSector(trailing, out int kStart, out int kEnd)) return;
                long key = (long)trailing.Idx * 100_000_000L + kEnd;
                if (key == tr.LastSectorKey) return;   // nothing new yet
                tr.LastSectorKey = key;

                const int n = CarState.Segments;
                int lEnd = leading.LastAbsSeg - Mod(leading.LastAbsSeg - Mod(kEnd, n), n); // leading car's latest pass of the same point
                int lStart = lEnd - (kEnd - kStart);
                if (!trailing.TryGetCross(kStart, out double ts0) || !trailing.TryGetCross(kEnd, out double ts1)) return;
                if (!leading.TryGetCross(lStart, out double ls0) || !leading.TryGetCross(lEnd, out double ls1)) return;
                double tTrail = ts1 - ts0, tLead = ls1 - ls0;
                double refSector = (kEnd - kStart) / (double)n * (me.Avg ?? 100);
                if (tTrail <= 0 || tLead <= 0 || tTrail > refSector * 1.6 || tLead > refSector * 1.6) { tr.State = GainKind.None; tr.Level = 0; return; }
                double myTime = otherAhead ? tTrail : tLead, theirTime = otherAhead ? tLead : tTrail;
                ApplyTrendLevel(tr, theirTime - myTime, rs); // > 0: I was faster in that sector
                return;
            }

            double? g = TrackGap(me, o);
            if (g == null) return;
            int seg = me.LastAbsSeg;
            tr.Store(seg, g.Value);
            if (!tr.TryGet(seg - CarState.Segments, out double lapAgo)) return;
            ApplyTrendLevel(tr, lapAgo - g.Value, rs); // > 0: closer to the car ahead / further from the car behind than a lap ago
        }

        /// <summary>Last completed sector of car c in its own absolute timing-line numbering (boundaries snapped to timing lines).</summary>
        private bool LastSector(CarState c, out int kStart, out int kEnd)
        {
            kStart = kEnd = 0;
            if (c.LastAbsSeg == int.MinValue) return false;
            const int n = CarState.Segments;
            var bounds = _info.SectorStarts.Select(p => Math.Clamp((int)Math.Round(p * n), 0, n - 1)).Distinct().OrderBy(x => x).ToList();
            if (bounds.Count < 2) return false;
            int lap = (int)Math.Floor(c.LastAbsSeg / (double)n);
            int r = c.LastAbsSeg - lap * n;
            int i = bounds.FindLastIndex(b => b <= r);
            if (i < 0) { lap--; i = bounds.Count - 1; }
            kEnd = lap * n + bounds[i];
            kStart = i > 0 ? lap * n + bounds[i - 1] : (lap - 1) * n + bounds[^1];
            return true;
        }

        /// <summary>1-3 arrows at TrendLevels; a level drops only TrendHysteresis below its threshold.</summary>
        private static void ApplyTrendLevel(RelTrend tr, double gain, RelativeSettings rs)
        {
            double a = Math.Abs(gain);
            var levels = rs.TrendLevels is { Length: > 0 } l ? l : new[] { 0.1, 0.3, 0.5 };
            int target = 0;
            for (int i = 0; i < Math.Min(levels.Length, 3); i++) if (a >= levels[i]) target = i + 1;
            var dir = gain > 0 ? GainKind.Gaining : GainKind.Losing;

            if (target > 0 && (dir != tr.State || target > tr.Level))
            {
                tr.State = dir;          // direction flip or stronger trend: apply at once
                tr.Level = target;
            }
            else
            {
                while (tr.Level > 0 && a < levels[Math.Min(tr.Level, levels.Length) - 1] - rs.TrendHysteresis) tr.Level--;
                if (tr.Level == 0) tr.State = GainKind.None;
            }
        }

        private (string label, bool wet) TireLabel(int compound)
        {
            if (compound < 0 || !_info.Tires.TryGetValue(compound, out var type)) return ("", false);
            static bool IsWet(string t) => t.Contains("wet", StringComparison.OrdinalIgnoreCase) || t.Contains("rain", StringComparison.OrdinalIgnoreCase);
            if (IsWet(type)) return ("W", true);
            int dry = _info.Tires.Values.Count(t => !IsWet(t));
            return (dry <= 1 || type.Length == 0 ? "D" : type.Substring(0, 1).ToUpperInvariant(), false);
        }

        private Dictionary<int, int> ClassPositions(bool live)
        {
            var result = new Dictionary<int, int>();
            var groups = _info.Drivers.Values
                .Where(d => !d.IsPaceCar && !d.IsSpectator && _cars[d.CarIdx].Initialized)
                .GroupBy(d => d.CarClassId);
            foreach (var grp in groups)
            {
                var list = grp.Select(d => _cars[d.CarIdx]).ToList();
                SortCars(list, live);
                for (int i = 0; i < list.Count; i++) result[list[i].Idx] = i + 1;
            }
            return result;
        }

        private sealed class RelTrend
        {
            private const int Ring = CarState.Segments * 2;
            private readonly double[] _gap = new double[Ring];
            private readonly int[] _id = new int[Ring];
            public GainKind State;
            public int Level;
            public long LastSectorKey = long.MinValue;

            public RelTrend() => Array.Fill(_id, int.MinValue);

            public void Store(int seg, double gap) { int i = Mod(seg, Ring); _id[i] = seg; _gap[i] = gap; }

            public bool TryGet(int seg, out double gap)
            {
                int i = Mod(seg, Ring);
                if (seg != int.MinValue && _id[i] == seg) { gap = _gap[i]; return true; }
                gap = 0;
                return false;
            }

            public void Clear() { Array.Fill(_id, int.MinValue); State = GainKind.None; Level = 0; LastSectorKey = long.MinValue; }
        }

        // ------------------------------------------------------------------ weather snapshot

        public WeatherSnapshot BuildWeather()
        {
            var v = _v;
            var ws = _settings.Weather;
            var w = new WeatherSnapshot();

            float air = _sdk.GetFloat(v.AirTemp), track = TrackTemperature();
            w.Air = Fmt.Temp(air, ws.TemperatureUnit);
            w.Track = Fmt.Temp(track, ws.TemperatureUnit);
            var trend = _weather.Trend();
            if (trend.HasValue && trend.Value.minutes >= 1)
            {
                var (delta, minutes) = trend.Value;
                double dd = Fmt.IsFahrenheit(ws.TemperatureUnit) ? delta * 1.8 : delta;
                w.TrendDir = Math.Abs(dd) < 0.05 ? 0 : Math.Sign(dd);
                string arrow = w.TrendDir > 0 ? "▲" : w.TrendDir < 0 ? "▼" : "■";
                w.TrackTrend = $"{arrow} {dd:+0.0;-0.0;0.0} / {Math.Round(minutes):0} min";
            }
            w.TrackHistory = _weather.History();

            // Wind
            float vel = _sdk.GetFloat(v.WindVel), dir = _sdk.GetFloat(v.WindDir), yaw = _sdk.GetFloat(v.YawNorth);
            if (!float.IsNaN(vel))
            {
                w.WindSpeed = ws.WindUnit.Equals("km/h", StringComparison.OrdinalIgnoreCase) ? $"{vel * 3.6:0} km/h" : $"{vel:0.0} m/s";
                if (!float.IsNaN(dir))
                {
                    double fromDeg = Fmt.Norm360(dir * 180.0 / Math.PI + ws.WindDirectionOffsetDeg);
                    string compass = Fmt.Compass(fromDeg);
                    if (PlayerInCar && !float.IsNaN(yaw))
                    {
                        double yawDeg = (ws.InvertYaw ? -1 : 1) * yaw * 180.0 / Math.PI;
                        double rel = Fmt.Norm180(fromDeg - yawDeg); // where the wind comes from, relative to the car's nose (+ = right)
                        w.WindRelative = true;
                        w.WindArrowDeg = rel + 180;                 // arrow shows where the wind blows to
                        double a = Math.Abs(rel);
                        string side = rel > 0 ? "right" : "left";
                        string kind = a <= 22.5 ? "Headwind"
                            : a >= 157.5 ? "Tailwind"
                            : a < 67.5 ? $"Head/cross from {side}"
                            : a <= 112.5 ? $"Crosswind from {side}"
                            : $"Tail/cross from {side}";
                        w.WindDetail = $"{kind} · from {compass}";
                    }
                    else
                    {
                        w.WindArrowDeg = fromDeg + 180;
                        w.WindDetail = $"From {compass}";
                    }
                }
                if (vel < 0.3f) w.WindDetail = "Calm";
            }

            // Humidity & dew point
            float rh = _sdk.GetFloat(v.RelativeHumidity);
            if (!float.IsNaN(rh))
            {
                double pct = rh <= 1.0001f ? rh * 100 : rh;
                w.Humidity = $"{pct:0}%";
                if (!float.IsNaN(air) && pct > 0) w.HumidityDetail = $"Dew point {Fmt.Temp(Fmt.DewPoint(air, pct), ws.TemperatureUnit)}";
            }

            // Sky & fog
            int skies = _sdk.GetInt(v.Skies, 0, -1);
            w.Sky = skies switch { 0 => "Clear", 1 => "Partly cloudy", 2 => "Mostly cloudy", 3 => "Overcast", _ => "–" };
            float fog = _sdk.GetFloat(v.FogLevel);
            if (!float.IsNaN(fog)) w.SkyDetail = $"Fog {(fog <= 1.0001f ? fog * 100 : fog):0}%";

            // Rain & track wetness
            float precip = _sdk.GetFloat(v.Precipitation);
            if (!float.IsNaN(precip)) w.Rain = $"{(precip <= 1.0001f ? precip * 100 : precip):0}%";
            if (v.TrackWetness != null)
            {
                int wet = _sdk.GetInt(v.TrackWetness);
                w.Wetness01 = wet <= 1 ? 0 : Math.Clamp((wet - 1) / 6.0, 0, 1);
                string name = wet >= 0 && wet < WetnessNames.Length ? WetnessNames[wet] : "Unknown";
                bool declared = _sdk.GetBool(v.WeatherDeclaredWet);
                w.WetnessText = v.WeatherDeclaredWet != null ? $"{name} · {(declared ? "Declared wet" : "Not declared wet")}" : name;
            }

            // Header info: weather type · time of day
            var parts = new List<string>();
            if (_info.WeatherType.Length > 0) parts.Add(_info.WeatherType);
            float tod = _sdk.GetFloat(v.SessionTimeOfDay);
            if (!float.IsNaN(tod) && tod >= 0) parts.Add($"{(int)(tod / 3600) % 24:00}:{(int)(tod / 60) % 60:00}");
            w.Info = string.Join(" · ", parts);
            return w;
        }

        // ------------------------------------------------------------------ helpers

        private float TrackTemperature()
        {
            float t = _sdk.GetFloat(_v.TrackTempCrew);
            return float.IsNaN(t) ? _sdk.GetFloat(_v.TrackTemp) : t;
        }

        private SessionEntry? CurrentSession()
        {
            foreach (var s in _info.Sessions) if (s.SessionNum == _sessionNum) return s;
            return null;
        }

        private static bool IsRace(SessionEntry? s) => s != null && s.SessionType.Contains("Race", StringComparison.OrdinalIgnoreCase);

        private int ClassOf(CarState c) => _info.Drivers.TryGetValue(c.Idx, out var d) ? d.CarClassId : -1;

        private int FocusCar()
        {
            int player = _sdk.GetInt(_v.PlayerCarIdx, 0, -1), cam = _sdk.GetInt(_v.CamCarIdx, 0, -1);
            bool onTrack = _sdk.GetBool(_v.IsOnTrack), replay = _sdk.GetBool(_v.IsReplayPlaying);
            if (onTrack && !replay && ValidCar(player)) return player;
            if (ValidCar(cam)) return cam;
            return ValidCar(player) ? player : -1;
        }

        private bool ValidCar(int i) =>
            i >= 0 && i < MaxCars && _info.Drivers.TryGetValue(i, out var d) && !d.IsPaceCar && !d.IsSpectator;

        public string BuildDiagnostics()
        {
            var sb = new StringBuilder();
            sb.AppendLine($"Generated {DateTime.Now:yyyy-MM-dd HH:mm:ss}");
            sb.AppendLine($"SessionNum={_sessionNum} State={_sdk.GetInt(_v.SessionState)} SessionTime={_sdk.GetDouble(_v.SessionTime):0.0} Remain={_sdk.GetDouble(_v.SessionTimeRemain):0.0} Track={_info.TrackDisplayName}");
            sb.AppendLine($"Player={_sdk.GetInt(_v.PlayerCarIdx, 0, -1)} Cam={_sdk.GetInt(_v.CamCarIdx, 0, -1)} OnTrack={PlayerInCar} Focus={FocusCar()}");
            sb.AppendLine();
            sb.AppendLine("== Cars ==");
            foreach (var d in _info.Drivers.Values.OrderBy(x => x.CarIdx))
            {
                var c = _cars[d.CarIdx];
                sb.AppendLine($"{d.CarIdx,2} {d.UserName,-26} cls={d.CarClassId} pos={c.OfficialPos}/{c.OfficialClassPos} lap={c.MyLap} pct={c.Pct:0.000} prog={c.LastProgress:0.000} lc={c.LapsCompleted} " +
                              $"pit={c.OnPit} surf={c.Surface} stint={(c.StintKnown ? c.CurrentStintLap.ToString() : "?")} stintStart={c.StintStartLaps} pits={c.PitCount} " +
                              $"prev={c.PrevStintLaps}L/{c.PrevStintSeconds:0}s lane={c.LastPitLaneTime:0.0}s avg={c.Avg:0.000} last={c.LastLapTime:0.000} best={c.BestLapTime:0.000} " +
                              $"losses=[{string.Join(",", c.PitLosses.Select(x => x.ToString("0.0")))}] stints=[{string.Join(",", c.CompletedStints)}]");
            }
            sb.AppendLine();
            sb.AppendLine("== Wind calibration ==");
            {
                var ws = _settings.Weather;
                double yawRad = _sdk.GetDouble(_v.YawNorth), windRad = _sdk.GetDouble(_v.WindDir), sunRad = _sdk.GetDouble(_sdk.Var("SolarAzimuth"));
                double yawDeg = (ws.InvertYaw ? -1 : 1) * yawRad * 180 / Math.PI;
                double fromDeg = Fmt.Norm360(windRad * 180 / Math.PI + ws.WindDirectionOffsetDeg);
                double rel = Fmt.Norm180(fromDeg - yawDeg);
                double sunRel = Fmt.Norm180(sunRad * 180 / Math.PI - yawDeg);
                string Side(double r) => Math.Abs(r) <= 45 ? "ahead" : Math.Abs(r) >= 135 ? "behind" : r > 0 ? "right" : "left";
                sb.AppendLine($"Settings: WindDirectionOffsetDeg={ws.WindDirectionOffsetDeg} InvertYaw={ws.InvertYaw}");
                sb.AppendLine($"YawNorth={yawRad:0.0000} rad -> car heading used {Fmt.Norm360(yawDeg):0}° ({Fmt.Compass(yawDeg)})  Yaw={_sdk.GetDouble(_sdk.Var("Yaw")):0.0000} rad");
                sb.AppendLine($"WindDir={windRad:0.0000} rad -> wind from {fromDeg:0}° ({Fmt.Compass(fromDeg)}), relative to car {rel:0}° ({Side(rel)})");
                sb.AppendLine($"SolarAzimuth={sunRad:0.0000} rad = {Fmt.Norm360(sunRad * 180 / Math.PI):0}° -> sun predicted {Side(sunRel)} of the car ({sunRel:0}°)");
                sb.AppendLine($"Speed={_sdk.GetDouble(_sdk.Var("Speed")):0.0} m/s  LapDistPct={_sdk.GetDouble(_sdk.Var("LapDistPct")):0.000}");
            }
            sb.AppendLine();
            sb.AppendLine("== Weather variables ==");
            foreach (var name in new[] { "AirTemp", "TrackTempCrew", "TrackTemp", "AirPressure", "AirDensity", "RelativeHumidity", "WindVel", "WindDir", "YawNorth",
                                         "FogLevel", "Skies", "Precipitation", "TrackWetness", "WeatherDeclaredWet", "SolarAltitude", "SolarAzimuth", "SessionTimeOfDay" })
            {
                var vi = _sdk.Var(name);
                sb.AppendLine(vi == null ? $"{name}: (missing)" : $"{name}: {_sdk.GetDouble(vi):0.####} [{vi.Unit}] {vi.Type}");
            }
            sb.AppendLine();
            sb.AppendLine("== All variables ==");
            foreach (var vi in _sdk.Vars.Values.OrderBy(x => x.Name)) sb.AppendLine($"{vi.Name} {vi.Type}[{vi.Count}] {vi.Unit}");
            sb.AppendLine();
            sb.AppendLine("== Session info ==");
            sb.AppendLine(_lastYaml);
            return sb.ToString();
        }

        private sealed class Vars
        {
            public readonly VarInfo? SessionTime, SessionNum, SessionState, SessionFlags, SessionTimeRemain, PlayerCarIdx, CamCarIdx, IsOnTrack, IsReplayPlaying,
                CarIdxLap, CarIdxLapCompleted, CarIdxLapDistPct, CarIdxOnPitRoad, CarIdxTrackSurface, CarIdxLastLapTime, CarIdxBestLapTime,
                CarIdxClassPosition, CarIdxPosition, CarIdxEstTime, CarIdxTireCompound,
                AirTemp, TrackTempCrew, TrackTemp, AirPressure, AirDensity, RelativeHumidity, WindVel, WindDir, YawNorth,
                FogLevel, Skies, Precipitation, TrackWetness, WeatherDeclaredWet, SolarAltitude, SessionTimeOfDay;

            public Vars(IRacingSdk s)
            {
                SessionTime = s.Var("SessionTime");
                SessionNum = s.Var("SessionNum");
                SessionState = s.Var("SessionState");
                SessionFlags = s.Var("SessionFlags");
                SessionTimeRemain = s.Var("SessionTimeRemain");
                PlayerCarIdx = s.Var("PlayerCarIdx");
                CamCarIdx = s.Var("CamCarIdx");
                IsOnTrack = s.Var("IsOnTrack");
                IsReplayPlaying = s.Var("IsReplayPlaying");
                CarIdxLap = s.Var("CarIdxLap");
                CarIdxLapCompleted = s.Var("CarIdxLapCompleted");
                CarIdxLapDistPct = s.Var("CarIdxLapDistPct");
                CarIdxOnPitRoad = s.Var("CarIdxOnPitRoad");
                CarIdxTrackSurface = s.Var("CarIdxTrackSurface");
                CarIdxLastLapTime = s.Var("CarIdxLastLapTime");
                CarIdxBestLapTime = s.Var("CarIdxBestLapTime");
                CarIdxClassPosition = s.Var("CarIdxClassPosition");
                CarIdxPosition = s.Var("CarIdxPosition");
                CarIdxEstTime = s.Var("CarIdxEstTime");
                CarIdxTireCompound = s.Var("CarIdxTireCompound");
                AirTemp = s.Var("AirTemp");
                TrackTempCrew = s.Var("TrackTempCrew");
                TrackTemp = s.Var("TrackTemp");
                AirPressure = s.Var("AirPressure");
                AirDensity = s.Var("AirDensity");
                RelativeHumidity = s.Var("RelativeHumidity");
                WindVel = s.Var("WindVel");
                WindDir = s.Var("WindDir");
                YawNorth = s.Var("YawNorth");
                FogLevel = s.Var("FogLevel");
                Skies = s.Var("Skies");
                Precipitation = s.Var("Precipitation");
                TrackWetness = s.Var("TrackWetness");
                WeatherDeclaredWet = s.Var("WeatherDeclaredWet");
                SolarAltitude = s.Var("SolarAltitude");
                SessionTimeOfDay = s.Var("SessionTimeOfDay");
            }
        }
    }
}
