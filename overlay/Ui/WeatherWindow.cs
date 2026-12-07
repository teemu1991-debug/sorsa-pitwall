using System;
using System.Linq;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Documents;
using System.Windows.Media;
using System.Windows.Shapes;
using IRacingOverlays.Model;
using IRacingOverlays.Settings;

namespace IRacingOverlays.Ui
{
    internal sealed class WeatherWindow : OverlayWindow
    {
        private const double CellWidth = 180;
        private const double Pad = 10;
        private const double InnerWidth = CellWidth - 2 * Pad;

        private readonly TextBlock _info;
        private readonly Cell _air, _track, _wind, _hum, _sky, _rain, _wet;
        private readonly Run _trendRun = new();
        private readonly Polyline _spark;
        private readonly RotateTransform _windRot = new();
        private readonly Path _arrow;
        private readonly Border _wetFill;
        private string _sparkKey = "";

        public WeatherWindow(WeatherSettings cfg) : base(cfg, "Weather")
        {
            var stack = new StackPanel { Margin = new Thickness(0, 0, 0, 4) };

            var header = new Grid();
            header.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            header.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            var title = Theme.Text("WEATHER", Theme.Accent, Theme.TitleSize, FontWeights.Bold);
            title.Margin = new Thickness(10, 7, 16, 4);
            _info = Theme.Text("", Theme.FgInfo, Theme.InfoSize, FontWeights.Normal);
            _info.Margin = new Thickness(0, 8, 10, 4);
            _info.HorizontalAlignment = HorizontalAlignment.Right;
            _info.VerticalAlignment = VerticalAlignment.Center;
            Grid.SetColumn(_info, 1);
            header.Children.Add(title);
            header.Children.Add(_info);
            stack.Children.Add(header);

            var grid = new Grid();
            grid.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            grid.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            for (int r = 0; r < 4; r++) grid.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });

            _air = AddCell(grid, "AIR", 0, 0);
            _track = AddCell(grid, "TRACK", 1, 0);
            _wind = AddCell(grid, "WIND", 0, 1);
            _hum = AddCell(grid, "HUMIDITY", 1, 1);
            _sky = AddCell(grid, "SKY", 0, 2);
            _rain = AddCell(grid, "PRECIPITATION", 1, 2);
            _wet = AddCell(grid, "TRACK WETNESS", 0, 3, span: 2);

            // Track: trend next to the label, sparkline instead of the detail line
            _track.Label.Inlines.Clear();
            _track.Label.Inlines.Add(new Run("TRACK  "));
            _track.Label.Inlines.Add(_trendRun);
            _spark = new Polyline { Stroke = Theme.Accent, StrokeThickness = 1.5, Width = InnerWidth, Height = 18, Margin = new Thickness(0, 3, 0, 0) };
            _track.Body.Children.Remove(_track.Detail);
            _track.Body.Children.Add(_spark);

            // Wind: arrow next to the speed (up = car's nose when driving)
            _arrow = new Path
            {
                Data = Geometry.Parse("M 7,0 L 14,8 L 9,8 L 9,18 L 5,18 L 5,8 L 0,8 Z"),
                Fill = Theme.Fg,
                Width = 14,
                Height = 18,
                Margin = new Thickness(0, 0, 8, 0),
                VerticalAlignment = VerticalAlignment.Center,
                RenderTransformOrigin = new Point(0.5, 0.5),
                RenderTransform = _windRot,
            };
            int vi = _wind.Body.Children.IndexOf(_wind.Value);
            _wind.Body.Children.Remove(_wind.Value);
            var windRow = new StackPanel { Orientation = Orientation.Horizontal };
            windRow.Children.Add(_arrow);
            windRow.Children.Add(_wind.Value);
            _wind.Body.Children.Insert(vi, windRow);

            // Wetness: full-width bar instead of a big value
            double barWidth = 2 * CellWidth - 2 * Pad;
            _wetFill = new Border { Background = Theme.Blue, Height = 6, Width = 0, HorizontalAlignment = HorizontalAlignment.Left, CornerRadius = new CornerRadius(3) };
            var bar = new Border
            {
                Background = Theme.Track,
                Height = 6,
                Width = barWidth,
                CornerRadius = new CornerRadius(3),
                Margin = new Thickness(0, 6, 0, 5),
                HorizontalAlignment = HorizontalAlignment.Left,
                Child = _wetFill,
                Tag = barWidth,
            };
            int wi = _wet.Body.Children.IndexOf(_wet.Value);
            _wet.Body.Children.Remove(_wet.Value);
            _wet.Body.Children.Insert(wi, bar);
            _wet.Detail.Foreground = Theme.Fg;

            stack.Children.Add(grid);
            Frame.Child = new Border
            {
                Background = Theme.Background(cfg.BackgroundOpacity),
                CornerRadius = new CornerRadius(6),
                Child = stack,
            };
            Update(null, true);
        }

        /// <summary>Wind updates on every call (arrow follows the car); the rest only when <paramref name="full"/>.</summary>
        public void Update(WeatherSnapshot? w, bool full)
        {
            if (w == null)
            {
                Put(_info, "Waiting for iRacing…");
                foreach (var c in new[] { _air, _track, _wind, _hum, _sky, _rain })
                {
                    Put(c.Value, "–");
                    Put(c.Detail, "");
                }
                _trendRun.Text = "";
                _spark.Points = new PointCollection();
                _sparkKey = "";
                _wetFill.Width = 0;
                Put(_wet.Detail, "–");
                _windRot.Angle = 0;
                _arrow.Visibility = Visibility.Hidden;
                return;
            }

            Put(_wind.Label, w.WindRelative ? "WIND (RELATIVE TO CAR)" : "WIND");
            Put(_wind.Value, w.WindSpeed);
            Put(_wind.Detail, w.WindDetail);
            _windRot.Angle = w.WindArrowDeg;
            _arrow.Visibility = w.WindSpeed == "–" || w.WindDetail == "Calm" ? Visibility.Hidden : Visibility.Visible;
            if (!full) return;

            Put(_info, w.Info);
            Put(_air.Value, w.Air);
            Put(_track.Value, w.Track);
            if (_trendRun.Text != w.TrackTrend) _trendRun.Text = w.TrackTrend;
            _trendRun.Foreground = w.TrendDir > 0 ? Theme.Accent : w.TrendDir < 0 ? Theme.Blue : Theme.FgLabel;
            UpdateSpark(w.TrackHistory);
            Put(_hum.Value, w.Humidity);
            Put(_hum.Detail, w.HumidityDetail);
            Put(_sky.Value, w.Sky);
            Put(_sky.Detail, w.SkyDetail);
            Put(_rain.Value, w.Rain);
            _wetFill.Width = Math.Clamp(w.Wetness01, 0, 1) * (2 * CellWidth - 2 * Pad);
            Put(_wet.Detail, w.WetnessText);
        }

        private void UpdateSpark(float[] h)
        {
            string key = h.Length + ":" + (h.Length > 0 ? h[^1].ToString("0.00") : "");
            if (key == _sparkKey) return;
            _sparkKey = key;
            var pts = new PointCollection();
            if (h.Length >= 2)
            {
                float min = h.Min(), max = h.Max();
                double range = Math.Max(0.5, max - min); // don't magnify tiny noise
                for (int i = 0; i < h.Length; i++)
                    pts.Add(new Point(i * InnerWidth / (h.Length - 1), 16 - (h[i] - min) / range * 14));
            }
            pts.Freeze();
            _spark.Points = pts;
        }

        private static void Put(TextBlock tb, string s)
        {
            if (tb.Text != s) tb.Text = s;
        }

        private static Cell AddCell(Grid g, string label, int col, int row, int span = 1)
        {
            var c = new Cell(label, span);
            c.Root.BorderThickness = new Thickness(col == 1 ? 1 : 0, 1, 0, 0);
            Grid.SetColumn(c.Root, col);
            Grid.SetRow(c.Root, row);
            Grid.SetColumnSpan(c.Root, span);
            g.Children.Add(c.Root);
            return c;
        }

        private sealed class Cell
        {
            public readonly Border Root;
            public readonly StackPanel Body;
            public readonly TextBlock Label, Value, Detail;

            public Cell(string label, int span)
            {
                Label = Theme.Text(label, Theme.FgLabel, Theme.LabelSize, FontWeights.SemiBold);
                Value = Theme.Text("–", Theme.Fg, Theme.ValueSize, FontWeights.SemiBold);
                Detail = Theme.Text("", Theme.FgInfo, 11, FontWeights.Normal);
                Label.TextTrimming = TextTrimming.CharacterEllipsis;
                Detail.TextTrimming = TextTrimming.CharacterEllipsis;
                Body = new StackPanel();
                Body.Children.Add(Label);
                Body.Children.Add(Value);
                Body.Children.Add(Detail);
                Root = new Border { Width = CellWidth * span, Padding = new Thickness(Pad, 6, Pad, 6), Child = Body, BorderBrush = Theme.Divider };
            }
        }
    }
}
