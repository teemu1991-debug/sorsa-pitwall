using System;
using System.Collections.Generic;
using System.Globalization;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Documents;
using System.Windows.Media;
using System.Windows.Shapes;
using IRacingOverlays.Model;
using IRacingOverlays.Settings;

namespace IRacingOverlays.Ui
{
    internal sealed class RelativeWindow : OverlayWindow
    {
        private const int CPos = 0, CNum = 1, CDriver = 2, CTeam = 3, CTire = 4, CLic = 5, CStint = 6, CTrend = 7, CGap = 8, Cols = 9;
        private static readonly double[] Widths = { 30, 36, 140, 125, 24, 76, 40, 30, 52 };

        private readonly bool[] _enabled;
        private readonly bool[] _visible;
        private readonly List<Grid> _grids = new();
        private readonly TextBlock _info;
        private readonly RowView[] _pool;
        private bool _teamShown;

        public RelativeWindow(RelativeSettings cfg) : base(cfg, "Relative")
        {
            var c = cfg.Columns ?? new RelativeColumns();
            _enabled = new[] { true, true, true, c.Team, c.Tire, c.License, c.Stint, true, true };
            _visible = (bool[])_enabled.Clone();
            _visible[CTeam] = false; // shown once the session is known to be a team event

            var stack = new StackPanel { Margin = new Thickness(0, 0, 0, 5) };

            var header = new Grid();
            header.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            header.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            var title = Theme.Text("RELATIVE", Theme.Accent, Theme.TitleSize, FontWeights.Bold);
            title.Margin = new Thickness(10, 7, 16, 5);
            _info = Theme.Text("", Theme.FgInfo, Theme.InfoSize, FontWeights.Normal);
            _info.Margin = new Thickness(0, 8, 10, 5);
            _info.HorizontalAlignment = HorizontalAlignment.Right;
            _info.VerticalAlignment = VerticalAlignment.Center;
            Grid.SetColumn(_info, 1);
            header.Children.Add(title);
            header.Children.Add(_info);
            stack.Children.Add(header);

            int poolSize = Math.Clamp(cfg.CarsAhead, 0, 10) + Math.Clamp(cfg.CarsBehind, 0, 10) + 1;
            _pool = new RowView[poolSize];
            var rows = new StackPanel();
            for (int i = 0; i < poolSize; i++)
            {
                _pool[i] = new RowView(this);
                rows.Children.Add(_pool[i].Root);
            }
            stack.Children.Add(rows);

            Frame.Child = new Border
            {
                Background = Theme.Background(cfg.BackgroundOpacity),
                CornerRadius = new CornerRadius(6),
                Child = stack,
            };
            Update(null);
        }

        public void Update(RelativeSnapshot? snap)
        {
            if (snap == null)
            {
                SetInfo("Waiting for iRacing…");
                foreach (var r in _pool) r.Hide();
                return;
            }
            SetInfo(snap.Info);
            SetTeamColumn(snap.TeamRacing && _enabled[CTeam]);
            int n = Math.Min(snap.Rows.Count, _pool.Length);
            for (int i = 0; i < n; i++) _pool[i].Set(snap.Rows[i], snap.Multiclass);
            for (int i = n; i < _pool.Length; i++) _pool[i].Hide();
        }

        private void SetInfo(string s)
        {
            if (_info.Text != s) _info.Text = s;
        }

        private void SetTeamColumn(bool show)
        {
            if (show == _teamShown) return;
            _teamShown = show;
            _visible[CTeam] = show;
            var w = new GridLength(show ? Widths[CTeam] : 0);
            foreach (var g in _grids) g.ColumnDefinitions[CTeam].Width = w;
        }

        private Grid MakeRowGrid()
        {
            var g = new Grid { Height = Theme.RowHeight };
            for (int i = 0; i < Cols; i++)
                g.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(_visible[i] ? Widths[i] : 0) });
            _grids.Add(g);
            return g;
        }

        private static TextBlock Cell(Grid g, int col, TextAlignment align, FontWeight weight, Thickness margin)
        {
            var tb = Theme.Text("", Theme.Fg, Theme.FontSize, weight);
            tb.TextAlignment = align;
            tb.VerticalAlignment = VerticalAlignment.Center;
            tb.Margin = margin;
            tb.TextTrimming = TextTrimming.CharacterEllipsis;
            Grid.SetColumn(tb, col);
            g.Children.Add(tb);
            return tb;
        }

        private sealed class RowView
        {
            public readonly Border Root;
            private readonly RelativeWindow _owner;
            private readonly Rectangle _bar;
            private readonly Border _posBox, _tireBox;
            private readonly TextBlock _pos, _num, _driver, _team, _tire, _stint, _arrows, _gap;
            private readonly LicensePill _pill = new();

            public RowView(RelativeWindow owner)
            {
                _owner = owner;
                var g = owner.MakeRowGrid();

                _bar = new Rectangle { Width = 3, Height = 16, HorizontalAlignment = HorizontalAlignment.Left, Visibility = Visibility.Collapsed };
                g.Children.Add(_bar);

                _pos = Theme.Text("", Theme.Fg, Theme.FontSize, FontWeights.Bold);
                _pos.HorizontalAlignment = HorizontalAlignment.Center;
                _pos.VerticalAlignment = VerticalAlignment.Center;
                _posBox = new Border
                {
                    Width = 22, Height = 18, CornerRadius = new CornerRadius(3),
                    HorizontalAlignment = HorizontalAlignment.Center, VerticalAlignment = VerticalAlignment.Center,
                    Margin = new Thickness(4, 0, 0, 0), Child = _pos,
                };
                g.Children.Add(_posBox);

                _num = Cell(g, CNum, TextAlignment.Right, FontWeights.SemiBold, new Thickness(0, 0, 6, 0));
                _driver = Cell(g, CDriver, TextAlignment.Left, FontWeights.SemiBold, new Thickness(0, 0, 6, 0));
                _team = Cell(g, CTeam, TextAlignment.Left, FontWeights.Normal, new Thickness(0, 0, 6, 0));

                // Tyre compound in a circle, like iRacing ("D" dry, "W" wet, S/M/H when the car has several dry compounds)
                _tire = Theme.Text("", Theme.Fg, 10, FontWeights.Bold);
                _tire.HorizontalAlignment = HorizontalAlignment.Center;
                _tire.VerticalAlignment = VerticalAlignment.Center;
                _tireBox = new Border
                {
                    Width = 17, Height = 17, CornerRadius = new CornerRadius(8.5), BorderThickness = new Thickness(1.4),
                    HorizontalAlignment = HorizontalAlignment.Center, VerticalAlignment = VerticalAlignment.Center, Child = _tire,
                };
                Grid.SetColumn(_tireBox, CTire);
                g.Children.Add(_tireBox);

                Grid.SetColumn(_pill.Root, CLic);
                g.Children.Add(_pill.Root);

                _stint = Cell(g, CStint, TextAlignment.Right, FontWeights.SemiBold, new Thickness(2, 0, 4, 0));
                _arrows = Cell(g, CTrend, TextAlignment.Right, FontWeights.Normal, new Thickness(0, 0, 0, 0));
                _arrows.FontSize = 9;
                _arrows.TextTrimming = TextTrimming.None;
                _gap = Cell(g, CGap, TextAlignment.Right, FontWeights.SemiBold, new Thickness(2, 0, 10, 0));

                Root = new Border { Child = g, Visibility = Visibility.Hidden }; // hidden rows keep their space: fixed height
            }

            public void Set(RelativeRow r, bool multiclass)
            {
                if (r.IsEmpty) { Hide(); return; }
                Root.Visibility = Visibility.Visible;
                var vis = _owner._visible;

                Brush nameFg = r.IsFocus ? Theme.Accent
                    : r.InPit ? Theme.FgDim
                    : r.LapRelation == LapRelation.LapAhead ? Theme.LapAhead
                    : r.LapRelation == LapRelation.LapBehind ? Theme.LapBehind
                    : Theme.Fg;

                _bar.Visibility = multiclass ? Visibility.Visible : Visibility.Collapsed;
                if (multiclass) _bar.Fill = Theme.Rgb(r.ClassColor);

                _posBox.Background = r.IsFocus ? Theme.Accent : Brushes.Transparent;
                Brush posFg = r.IsFocus ? Theme.OnAccent : r.InPit ? Theme.FgDim : multiclass ? Theme.Rgb(r.ClassColor) : Theme.Fg;
                Set(_pos, r.Position > 0 ? r.Position.ToString(CultureInfo.InvariantCulture) : "", posFg);

                Set(_num, r.CarNumber, nameFg);
                Set(_driver, r.Driver, nameFg);
                _team.Visibility = vis[CTeam] ? Visibility.Visible : Visibility.Collapsed;
                Set(_team, r.Team, r.IsFocus ? Theme.Accent : r.InPit ? Theme.FgDim : Theme.FgInfo);

                if (vis[CTire] && r.Tire.Length > 0)
                {
                    _tireBox.Visibility = Visibility.Visible;
                    Brush tireFg = r.TireWet ? Theme.Blue : r.InPit ? Theme.FgDim : Theme.Fg;
                    _tireBox.BorderBrush = tireFg;
                    Set(_tire, r.Tire, tireFg);
                }
                else _tireBox.Visibility = Visibility.Collapsed;

                _pill.Set(r.License, r.LicenseColor, r.IRating, vis[CLic]);

                _stint.Visibility = vis[CStint] ? Visibility.Visible : Visibility.Collapsed;
                Set(_stint, r.Stint, r.StintKind switch
                {
                    StintKind.Out => Theme.Accent,
                    StintKind.Pit => Theme.Blue,
                    _ => r.InPit ? Theme.FgDim : Theme.FgInfo,
                });

                // 1-3 arrows: ▲ green = gaining, ▼ red = losing
                int level = Math.Clamp(r.GainLevel, 0, 3);
                string arrows = r.Gain == GainKind.None || level == 0 ? "" : new string(r.Gain == GainKind.Gaining ? '▲' : '▼', level);
                Set(_arrows, arrows, r.Gain == GainKind.Gaining ? Theme.Green : Theme.Red);
                Set(_gap, r.Gap, r.IsFocus ? Theme.Accent : r.InPit ? Theme.FgDim : Theme.Fg);
            }

            public void Hide()
            {
                if (Root.Visibility != Visibility.Hidden) Root.Visibility = Visibility.Hidden;
            }

            private static void Set(TextBlock tb, string text, Brush fg)
            {
                if (tb.Text != text) tb.Text = text;
                if (!ReferenceEquals(tb.Foreground, fg)) tb.Foreground = fg;
            }
        }
    }
}
