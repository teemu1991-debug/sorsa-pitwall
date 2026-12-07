using System;
using IRacingOverlays.Native;
using IRacingOverlays.Settings;
using Drawing = System.Drawing;
using Forms = System.Windows.Forms;

namespace IRacingOverlays.Ui
{
    internal sealed class TrayIcon : IDisposable
    {
        private readonly Forms.NotifyIcon _icon;
        private readonly Drawing.Icon _ico;
        private readonly Forms.ToolStripMenuItem _edit, _hide, _all, _lead, _near;

        public TrayIcon(Action toggleEdit, Action toggleHidden, Action<RowMode> setRowMode,
                        Action openSettings, Action reloadSettings, Action saveDiagnostics, Action exit)
        {
            _ico = CreateIcon();

            _edit = new Forms.ToolStripMenuItem("Edit mode (drag to move, wheel to scale)", null, (_, _) => toggleEdit());
            _hide = new Forms.ToolStripMenuItem("Hide overlays", null, (_, _) => toggleHidden());
            _all = new Forms.ToolStripMenuItem("All", null, (_, _) => setRowMode(RowMode.All));
            _lead = new Forms.ToolStripMenuItem("Leader + nearby", null, (_, _) => setRowMode(RowMode.LeaderAndNearby));
            _near = new Forms.ToolStripMenuItem("Nearby only", null, (_, _) => setRowMode(RowMode.Nearby));
            var rows = new Forms.ToolStripMenuItem("Standings rows");
            rows.DropDownItems.AddRange(new Forms.ToolStripItem[] { _all, _lead, _near });

            var menu = new Forms.ContextMenuStrip();
            menu.Items.AddRange(new Forms.ToolStripItem[]
            {
                _edit,
                _hide,
                rows,
                new Forms.ToolStripSeparator(),
                new Forms.ToolStripMenuItem("Open settings file", null, (_, _) => openSettings()),
                new Forms.ToolStripMenuItem("Reload settings", null, (_, _) => reloadSettings()),
                new Forms.ToolStripMenuItem("Save diagnostics", null, (_, _) => saveDiagnostics()),
                new Forms.ToolStripSeparator(),
                new Forms.ToolStripMenuItem("Exit", null, (_, _) => exit()),
            });

            _icon = new Forms.NotifyIcon
            {
                Icon = _ico,
                Text = "iRacing Overlays",
                ContextMenuStrip = menu,
                Visible = true,
            };
            _icon.DoubleClick += (_, _) => toggleEdit();
        }

        public void Sync(bool edit, bool hidden, RowMode mode)
        {
            _edit.Checked = edit;
            _hide.Checked = hidden;
            _all.Checked = mode == RowMode.All;
            _lead.Checked = mode == RowMode.LeaderAndNearby;
            _near.Checked = mode == RowMode.Nearby;
        }

        public void ShowMessage(string title, string text) =>
            _icon.ShowBalloonTip(5000, title, text, Forms.ToolTipIcon.Info);

        private static Drawing.Icon CreateIcon()
        {
            using var bmp = new Drawing.Bitmap(32, 32);
            using (var g = Drawing.Graphics.FromImage(bmp))
            {
                g.Clear(Drawing.Color.Transparent);
                using var bg = new Drawing.SolidBrush(Drawing.Color.FromArgb(255, 20, 20, 24));
                using var bar = new Drawing.SolidBrush(Drawing.Color.FromArgb(255, 255, 180, 0));
                using var line = new Drawing.SolidBrush(Drawing.Color.FromArgb(255, 232, 232, 232));
                g.FillRectangle(bg, 1, 1, 30, 30);
                g.FillRectangle(bar, 5, 6, 4, 20);
                g.FillRectangle(line, 12, 7, 15, 4);
                g.FillRectangle(line, 12, 14, 15, 4);
                g.FillRectangle(line, 12, 21, 10, 4);
            }
            IntPtr h = bmp.GetHicon();
            try
            {
                using var tmp = Drawing.Icon.FromHandle(h);
                return (Drawing.Icon)tmp.Clone();
            }
            finally
            {
                Win32.DestroyIcon(h);
            }
        }

        public void Dispose()
        {
            _icon.Visible = false;
            _icon.ContextMenuStrip?.Dispose();
            _icon.Dispose();
            _ico.Dispose();
        }
    }
}
