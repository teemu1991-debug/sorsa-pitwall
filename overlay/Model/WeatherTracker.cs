using System;
using System.Collections.Generic;

namespace IRacingOverlays.Model
{
    /// <summary>Keeps a 30-minute history of track temperature (one sample per 30 s of session time).</summary>
    internal sealed class WeatherTracker
    {
        private const double SampleInterval = 30;
        private const double Window = 30 * 60;
        private readonly List<(double t, float v)> _hist = new();
        private double _last = double.NegativeInfinity;

        public void Reset()
        {
            _hist.Clear();
            _last = double.NegativeInfinity;
        }

        public void Sample(double t, float trackTemp)
        {
            if (float.IsNaN(trackTemp)) return;
            if (t < _last) Reset();
            if (t - _last < SampleInterval) return;
            _last = t;
            _hist.Add((t, trackTemp));
            while (_hist.Count > 0 && t - _hist[0].t > Window + 1) _hist.RemoveAt(0);
        }

        public (double delta, double minutes)? Trend()
        {
            if (_hist.Count < 2) return null;
            var a = _hist[0];
            var b = _hist[^1];
            return (b.v - a.v, (b.t - a.t) / 60.0);
        }

        public float[] History()
        {
            var r = new float[_hist.Count];
            for (int i = 0; i < r.Length; i++) r[i] = _hist[i].v;
            return r;
        }
    }
}
