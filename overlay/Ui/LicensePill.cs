using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;

namespace IRacingOverlays.Ui
{
    /// <summary>iRacing-style licence pill: coloured outline, "B3.5" in licence colour, iRating in white.</summary>
    internal sealed class LicensePill
    {
        public readonly Border Root;
        private readonly TextBlock _lic, _ir;

        public LicensePill()
        {
            _lic = Theme.Text("", Theme.Fg, 11, FontWeights.Bold);
            _ir = Theme.Text("", Theme.Fg, 11, FontWeights.SemiBold);
            _ir.Margin = new Thickness(5, 0, 0, 0);
            var row = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };
            row.Children.Add(_lic);
            row.Children.Add(_ir);
            Root = new Border
            {
                CornerRadius = new CornerRadius(8),
                BorderThickness = new Thickness(1.2),
                Padding = new Thickness(5, 0, 5, 0),
                Height = 17,
                HorizontalAlignment = HorizontalAlignment.Left,
                VerticalAlignment = VerticalAlignment.Center,
                Margin = new Thickness(2, 0, 4, 0),
                Child = row,
            };
        }

        public void Set(string license, uint color, string irating, bool show)
        {
            if (!show || license.Length == 0)
            {
                Root.Visibility = Visibility.Collapsed;
                return;
            }
            Root.Visibility = Visibility.Visible;
            Root.BorderBrush = Theme.Rgb(color);
            Root.Background = Theme.Rgb(color, 0x26);
            if (_lic.Text != license) _lic.Text = license;
            _lic.Foreground = Theme.Rgb(color);
            if (_ir.Text != irating) _ir.Text = irating;
        }
    }
}
