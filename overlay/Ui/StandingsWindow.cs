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
    internal sealed class StandingsWindow : OverlayWindow
    {
        private const int PoolSize = 64;

        private const int CPos = 0, CNum = 1, CDriver = 2, CTeam = 3, CLicense = 4, CGap = 5, CInt = 6,
                          CBest = 7, CLast = 8, CAvg = 9, CStint = 10, CPits = 11, CLane = 12, CPrev = 13, Cols = 14;

        private static readonly string[] Headers = { "", "", "DRIVER", "TEAM", "LIC", "GAP", "INT", "BEST", "LAST", "AVG5", "STINT", "PITS", "PIT LANE", "PREV" };
        private static readonly double[] Widths = { 30, 36, 140, 125, 76, 56, 60, 66, 66, 66, 42, 34, 58, 60 };

        private readonly bool[] _enabled;        // from settings
        private readonly bool[] _visible;        // enabled and applicable to this session
        private readonly List<Grid> _grids = new();
        private readonly List<TextBlock> _headerCells = new();
        private readonly TextBlock _info;
        private readonly RowView[] _pool = new RowView[PoolSize];
        private bool _teamShown, _classBars;
        private readonly StackPanel _rows;
        private int _rowMode = -1;

        public StandingsWindow(StandingsSettings cfg) : base(cfg, "Standings")
        {
            var c = cfg.Columns ?? new StandingsColumns();
            _enabled = new[] { true, true, true, c.Team, c.License, c.Gap, c.Interval, c.Best, c.Last, c.Avg5, c.Stint, c.Pits, c.PitLane, c.PrevStint };
            _visible = (bool[])_enabled.Clone();
            _visible[CTeam] = false; // shown once the session is known to be a team event

            var stack = new StackPanel { Margin = new Thickness(0, 0, 0, 5) };

            var header = new Grid();
            header.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            header.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            var title = Theme.Text("STANDINGS", Theme.Accent, Theme.TitleSize, FontWeights.Bold);
            title.Margin = new Thickness(10, 7, 16, 4);
            _info = Theme.Text("", Theme.FgInfo, Theme.InfoSize, FontWeights.Normal);
            _info.Margin = new Thickness(0, 8, 10, 4);
            _info.HorizontalAlignment = HorizontalAlignment.Right;
            _info.VerticalAlignment = VerticalAlignment.Center;
            _info.TextTrimming = TextTrimming.CharacterEllipsis;
            Grid.SetColumn(_info, 1);
            header.Children.Add(title);
            header.Children.Add(_info);
            stack.Children.Add(header);

            var colHeader = MakeRowGrid(16);
            for (int i = 0; i < Cols; i++)
            {
                var tb = Theme.Text(Headers[i], Theme.FgLabel, Theme.LabelSize, FontWeights.SemiBold);
                tb.TextAlignment = IsLeft(i) ? TextAlignment.Left : TextAlignment.Right;
                tb.VerticalAlignment = VerticalAlignment.Center;
                tb.Margin = CellMargin(i);
                tb.Visibility = _visible[i] ? Visibility.Visible : Visibility.Collapsed;
                Grid.SetColumn(tb, i);
                colHeader.Children.Add(tb);
                _headerCells.Add(tb);
            }
            stack.Children.Add(new Border { Child = colHeader, BorderBrush = Theme.Divider, BorderThickness = new Thickness(0, 0, 0, 1), Margin = new Thickness(0, 0, 0, 2) });

            _rows = new StackPanel();
            for (int i = 0; i < PoolSize; i++)
            {
                _pool[i] = new RowView(this);
                _rows.Children.Add(_pool[i].Root);
            }
            // Keep the box height steady: it may grow, but never shrinks until the row mode changes.
            _rows.SizeChanged += (_, e) => { if (e.NewSize.Height > _rows.MinHeight) _rows.MinHeight = e.NewSize.Height; };
            stack.Children.Add(_rows);

            Frame.Child = new Border
            {
                Background = Theme.Background(cfg.BackgroundOpacity),
                CornerRadius = new CornerRadius(6),
                Child = stack,
            };
            Update(null);
        }

        public void Update(StandingsSnapshot? snap)
        {
            if (snap == null)
            {
                SetInfo("Waiting for iRacing…");
                for (int i = 0; i < PoolSize; i++) _pool[i].Hide();
                return;
            }
            if (snap.RowMode != _rowMode) { _rowMode = snap.RowMode; _rows.MinHeight = 0; }
            SetTeamColumn(snap.TeamRacing && _enabled[CTeam]);
            _classBars = snap.Multiclass;
            SetInfo(snap.Info);
            int n = Math.Min(snap.Rows.Count, PoolSize);
            for (int i = 0; i < n; i++) _pool[i].Set(snap.Rows[i], _classBars);
            for (int i = n; i < PoolSize; i++) _pool[i].Hide();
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
            _headerCells[CTeam].Visibility = show ? Visibility.Visible : Visibility.Collapsed;
        }

        private Grid MakeRowGrid(double height)
        {
            var g = new Grid { Height = height };
            for (int i = 0; i < Cols; i++)
                g.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(_visible[i] ? Widths[i] : 0) });
            _grids.Add(g);
            return g;
        }

        private static bool IsLeft(int i) => i == CDriver || i == CTeam || i == CLicense;

        private static Thickness CellMargin(int i) => i switch
        {
            CPos => new Thickness(4, 0, 0, 0),
            CNum => new Thickness(0, 0, 6, 0),
            CDriver => new Thickness(0, 0, 6, 0),
            _ => new Thickness(4, 0, 6, 0),
        };

        private sealed class RowView
        {
            public readonly Border Root;
            private readonly StandingsWindow _owner;
            private readonly Grid _grid;
            private readonly Rectangle _bar;
            private readonly Border _posBox;
            private readonly TextBlock _pos;
            private readonly TextBlock[] _cells = new TextBlock[Cols];
            private readonly Run _arrow = new(), _interval = new();
            private readonly Border _licBox;
            private readonly TextBlock _licText, _licIr;
            private readonly TextBlock _sep;

            public RowView(StandingsWindow owner)
            {
                _owner = owner;
                _grid = owner.MakeRowGrid(Theme.RowHeight);

                _bar = new Rectangle { Width = 3, Height = 16, HorizontalAlignment = HorizontalAlignment.Left, Visibility = Visibility.Collapsed };
                _grid.Children.Add(_bar);

                _pos = Theme.Text("", Theme.Fg, Theme.FontSize, FontWeights.Bold);
                _pos.HorizontalAlignment = HorizontalAlignment.Center;
                _pos.VerticalAlignment = VerticalAlignment.Center;
                _posBox = new Border
                {
                    Width = 22,
                    Height = 18,
                    CornerRadius = new CornerRadius(3),
                    HorizontalAlignment = HorizontalAlignment.Center,
                    VerticalAlignment = VerticalAlignment.Center,
                    Margin = new Thickness(4, 0, 0, 0),
                    Child = _pos,
                };
                _grid.Children.Add(_posBox);

                for (int i = CNum; i < Cols; i++)
                {
                    if (i == CLicense) continue;
                    var weight = i == CTeam ? FontWeights.Normal : FontWeights.SemiBold;
                    var tb = Theme.Text("", i == CTeam ? Theme.FgInfo : Theme.Fg, Theme.FontSize, weight);
                    tb.TextAlignment = IsLeft(i) ? TextAlignment.Left : TextAlignment.Right;
                    tb.VerticalAlignment = VerticalAlignment.Center;
                    tb.Margin = CellMargin(i);
                    tb.TextTrimming = TextTrimming.CharacterEllipsis;
                    Grid.SetColumn(tb, i);
                    _grid.Children.Add(tb);
                    _cells[i] = tb;
                }
                _cells[CInt].Inlines.Clear();
                _cells[CInt].Inlines.Add(_arrow);
                _cells[CInt].Inlines.Add(_interval);

                // License pill: "B 3.50  3993"
                _licText = Theme.Text("", Theme.Fg, 11, FontWeights.Bold);
                _licIr = Theme.Text("", Theme.Fg, 11, FontWeights.SemiBold);
                _licIr.Margin = new Thickness(5, 0, 0, 0);
                var licRow = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };
                licRow.Children.Add(_licText);
                licRow.Children.Add(_licIr);
                _licBox = new Border
                {
                    CornerRadius = new CornerRadius(8),
                    BorderThickness = new Thickness(1.2),
                    Padding = new Thickness(5, 0, 5, 0),
                    Height = 17,
                    HorizontalAlignment = HorizontalAlignment.Left,
                    VerticalAlignment = VerticalAlignment.Center,
                    Margin = new Thickness(2, 0, 4, 0),
                    Child = licRow,
                };
                Grid.SetColumn(_licBox, CLicense);
                _grid.Children.Add(_licBox);

                _sep = Theme.Text("···", Theme.FgDim, 11, FontWeights.Bold);
                _sep.HorizontalAlignment = HorizontalAlignment.Center;
                _sep.VerticalAlignment = VerticalAlignment.Center;
                _sep.Visibility = Visibility.Collapsed;
                Grid.SetColumnSpan(_sep, Cols);
                _grid.Children.Add(_sep);

                Root = new Border { Child = _grid, Visibility = Visibility.Collapsed };
            }

            public void Set(StandingsRow r, bool classBars)
            {
                Root.Visibility = Visibility.Visible;
                var vis = _owner._visible;

                if (r.IsSeparator)
                {
                    _grid.Height = Theme.SeparatorHeight;
                    _sep.Visibility = Visibility.Visible;
                    _bar.Visibility = Visibility.Collapsed;
                    _posBox.Visibility = Visibility.Collapsed;
                    _licBox.Visibility = Visibility.Collapsed;
                    for (int i = CNum; i < Cols; i++) if (_cells[i] != null) _cells[i].Visibility = Visibility.Collapsed;
                    return;
                }

                _grid.Height = Theme.RowHeight;
                _sep.Visibility = Visibility.Collapsed;
                _posBox.Visibility = Visibility.Visible;
                for (int i = CNum; i < Cols; i++)
                    if (_cells[i] != null) _cells[i].Visibility = vis[i] ? Visibility.Visible : Visibility.Collapsed;

                _bar.Visibility = classBars ? Visibility.Visible : Visibility.Collapsed;
                if (classBars) _bar.Fill = Theme.Rgb(r.ClassColor);

                // Own car: yellow position box and yellow name, like iRacing
                Brush nameFg = r.IsFocus ? Theme.Accent : r.Dim ? Theme.FgDim : Theme.Fg;
                _posBox.Background = r.IsFocus ? Theme.Accent : Brushes.Transparent;
                SetText(_pos, r.Position.ToString(CultureInfo.InvariantCulture), r.IsFocus ? Theme.OnAccent : Theme.Fg);

                Put(CNum, r.CarNumber, nameFg);
                Put(CDriver, r.Driver, nameFg);
                Put(CTeam, r.Team, r.IsFocus ? Theme.Accent : Theme.FgInfo);

                if (vis[CLicense] && r.License.Length > 0)
                {
                    _licBox.Visibility = Visibility.Visible;
                    _licBox.BorderBrush = Theme.Rgb(r.LicenseColor);
                    _licBox.Background = Theme.Rgb(r.LicenseColor, 0x26);
                    SetText(_licText, r.License, Theme.Rgb(r.LicenseColor));
                    SetText(_licIr, r.IRating, Theme.Fg);
                }
                else _licBox.Visibility = Visibility.Collapsed;

                Put(CGap, r.Gap, r.Gap == "–" ? Theme.FgDim : Theme.Fg);

                // Same convention as the relative: ▲ green = gaining on the car ahead, ▼ red = losing
                string arrow = r.Trend == TrendKind.Closing ? "▲ " : r.Trend == TrendKind.Losing ? "▼ " : "";
                if (_arrow.Text != arrow) _arrow.Text = arrow;
                _arrow.Foreground = r.Trend == TrendKind.Closing ? Theme.Green : Theme.Red;
                if (_interval.Text != r.Interval) _interval.Text = r.Interval;
                _interval.Foreground = r.Interval == "–" ? Theme.FgDim : Theme.Fg;

                Put(CBest, r.Best, r.BestPurple ? Theme.Purple : r.Best == "–" ? Theme.FgDim : Theme.Fg);
                Put(CLast, r.Last, r.LastColor switch
                {
                    LapColor.Purple => Theme.Purple,
                    LapColor.Green => Theme.Green,
                    LapColor.Dim => Theme.FgDim,
                    _ => r.Last == "–" ? Theme.FgDim : Theme.Fg,
                });
                Put(CAvg, r.Avg5, r.Avg5 == "–" ? Theme.FgDim : Theme.Fg);
                Put(CStint, r.Stint, r.StintKind switch
                {
                    StintKind.Out => Theme.Accent,
                    StintKind.Pit => Theme.Blue,
                    StintKind.Unknown => Theme.FgDim,
                    _ => Theme.Fg,
                });
                Put(CPits, r.Pits, r.Pits == "–" ? Theme.FgDim : Theme.Fg);
                Put(CLane, r.PitLane, r.PitLane == "–" ? Theme.FgDim : Theme.FgInfo);
                Put(CPrev, r.PrevStint, Theme.FgInfo);
            }

            public void Hide()
            {
                if (Root.Visibility != Visibility.Collapsed) Root.Visibility = Visibility.Collapsed;
            }

            private void Put(int i, string text, Brush fg) => SetText(_cells[i], text, fg);

            private static void SetText(TextBlock tb, string text, Brush fg)
            {
                if (tb.Text != text) tb.Text = text;
                if (!ReferenceEquals(tb.Foreground, fg)) tb.Foreground = fg;
            }
        }
    }
}
