using System;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Interop;
using System.Windows.Media;
using IRacingOverlays.Native;
using IRacingOverlays.Settings;

namespace IRacingOverlays.Ui
{
    /// <summary>
    /// Transparent, always-on-top, click-through window that never takes focus.
    /// In edit mode it becomes clickable: drag to move, mouse wheel to scale.
    /// </summary>
    internal abstract class OverlayWindow : Window
    {
        private readonly OverlayWindowSettings _cfg;
        private readonly ScaleTransform _scale = new(1, 1);
        private IntPtr _hwnd;
        private bool _edit, _dragging;
        private Point _dragStart;

        protected readonly Border Frame;

        protected OverlayWindow(OverlayWindowSettings cfg, string title)
        {
            _cfg = cfg;
            ClampToScreen(cfg);

            Title = title;
            WindowStyle = WindowStyle.None;
            AllowsTransparency = true;
            Background = Brushes.Transparent;
            Topmost = true;
            ShowInTaskbar = false;
            ShowActivated = false;
            Focusable = false;
            ResizeMode = ResizeMode.NoResize;
            SizeToContent = SizeToContent.WidthAndHeight;
            WindowStartupLocation = WindowStartupLocation.Manual;
            Left = cfg.Left;
            Top = cfg.Top;
            UseLayoutRounding = true;
            TextOptions.SetTextFormattingMode(this, TextFormattingMode.Display);

            Frame = new Border { BorderThickness = new Thickness(2), BorderBrush = Brushes.Transparent, LayoutTransform = _scale };
            Content = Frame;
            SetScale(cfg.Scale);

            SourceInitialized += (_, _) =>
            {
                _hwnd = new WindowInteropHelper(this).Handle;
                ApplyStyles();
            };
            MouseLeftButtonDown += OnMouseDown;
            MouseMove += OnMouseMove;
            MouseLeftButtonUp += OnMouseUp;
            MouseWheel += OnWheel;
        }

        public void SetEditMode(bool on)
        {
            _edit = on;
            Frame.BorderBrush = on ? Theme.EditBorder : Brushes.Transparent;
            Cursor = on ? Cursors.SizeAll : null;
            if (_hwnd != IntPtr.Zero) ApplyStyles();
        }

        public void SetOverlayVisible(bool visible)
        {
            if (visible) { if (!IsVisible) Show(); }
            else if (IsVisible) Hide();
        }

        /// <summary>Borderless games sometimes push themselves above other topmost windows.</summary>
        public void ReassertTopmost()
        {
            if (_hwnd == IntPtr.Zero || !IsVisible) return;
            Win32.SetWindowPos(_hwnd, Win32.HWND_TOPMOST, 0, 0, 0, 0,
                Win32.SWP_NOMOVE | Win32.SWP_NOSIZE | Win32.SWP_NOACTIVATE | Win32.SWP_NOOWNERZORDER);
        }

        private void ApplyStyles()
        {
            long ex = Win32.GetExStyle(_hwnd) | Win32.WS_EX_TOOLWINDOW | Win32.WS_EX_NOACTIVATE;
            ex = _edit ? ex & ~Win32.WS_EX_TRANSPARENT : ex | Win32.WS_EX_TRANSPARENT;
            Win32.SetExStyle(_hwnd, ex);
        }

        private void SetScale(double value)
        {
            value = Math.Round(Math.Clamp(value, 0.5, 3.0), 2);
            _cfg.Scale = value;
            _scale.ScaleX = value;
            _scale.ScaleY = value;
        }

        private void OnMouseDown(object sender, MouseButtonEventArgs e)
        {
            if (!_edit) return;
            _dragStart = e.GetPosition(this);
            _dragging = true;
            CaptureMouse();
        }

        private void OnMouseMove(object sender, MouseEventArgs e)
        {
            if (!_dragging) return;
            var p = e.GetPosition(this);
            Left += p.X - _dragStart.X;
            Top += p.Y - _dragStart.Y;
        }

        private void OnMouseUp(object sender, MouseButtonEventArgs e)
        {
            if (!_dragging) return;
            _dragging = false;
            ReleaseMouseCapture();
            _cfg.Left = Math.Round(Left);
            _cfg.Top = Math.Round(Top);
        }

        private void OnWheel(object sender, MouseWheelEventArgs e)
        {
            if (!_edit) return;
            SetScale(_cfg.Scale + (e.Delta > 0 ? 0.05 : -0.05));
        }

        private static void ClampToScreen(OverlayWindowSettings cfg)
        {
            double l = SystemParameters.VirtualScreenLeft, t = SystemParameters.VirtualScreenTop;
            double w = SystemParameters.VirtualScreenWidth, h = SystemParameters.VirtualScreenHeight;
            if (cfg.Left < l - 50 || cfg.Left > l + w - 60 || cfg.Top < t - 20 || cfg.Top > t + h - 40)
            {
                cfg.Left = l + 100;
                cfg.Top = t + 100;
            }
        }
    }
}
