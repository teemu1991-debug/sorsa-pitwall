using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Threading;
using System.Windows;
using System.Windows.Threading;
using IRacingOverlays.Model;
using IRacingOverlays.Native;
using IRacingOverlays.Sdk;
using IRacingOverlays.Settings;
using IRacingOverlays.Ui;

namespace IRacingOverlays
{
    internal static class Program
    {
        [STAThread]
        private static void Main()
        {
            CultureInfo.DefaultThreadCurrentCulture = CultureInfo.InvariantCulture;
            CultureInfo.DefaultThreadCurrentUICulture = CultureInfo.InvariantCulture;
            CultureInfo.CurrentCulture = CultureInfo.InvariantCulture;
            CultureInfo.CurrentUICulture = CultureInfo.InvariantCulture;

            using var mutex = new Mutex(true, @"Local\IRacingOverlays.SingleInstance", out bool created);
            if (!created) return;
            new App().Run();
        }
    }

    internal sealed class App : Application
    {
        private AppSettings _settings = null!;
        private readonly IRacingSdk _sdk = new();
        private RaceTracker _tracker = null!;
        private Thread? _worker;
        private volatile bool _running = true;
        private volatile bool _connected, _inCar, _diagRequested;
        private volatile StandingsSnapshot? _standings;
        private volatile WeatherSnapshot? _weather;
        private volatile RelativeSnapshot? _relative;

        private StandingsWindow? _standingsWin;
        private WeatherWindow? _weatherWin;
        private RelativeWindow? _relativeWin;
        private HotkeyManager? _hotkeys;
        private TrayIcon? _tray;
        private DispatcherTimer? _timer;
        private bool _edit, _hidden, _wasShown;
        private int _ticks;
        private StandingsSnapshot? _lastStandings;
        private WeatherSnapshot? _lastWeather;
        private RelativeSnapshot? _lastRelative;

        protected override void OnStartup(StartupEventArgs e)
        {
            base.OnStartup(e);
            ShutdownMode = ShutdownMode.OnExplicitShutdown;
            DispatcherUnhandledException += (_, a) => { Log.Error(a.Exception, "UI"); a.Handled = true; };
            AppDomain.CurrentDomain.UnhandledException += (_, a) => Log.Error(a.ExceptionObject as Exception, "Unhandled");
            Log.Info("Starting");

            _settings = AppSettings.Load(true, out var settingsError);
            _tracker = new RaceTracker(_sdk, _settings);

            CreateWindows();
            _tray = new TrayIcon(ToggleEdit, ToggleHidden, SetRowMode, OpenSettings, ReloadSettings, RequestDiagnostics, ExitApp);
            _hotkeys = new HotkeyManager();
            var hotkeyErrors = RegisterHotkeys();
            SyncTray();

            _worker = new Thread(WorkerLoop) { IsBackground = true, Name = "iRacing SDK", Priority = ThreadPriority.BelowNormal };
            _worker.Start();

            _timer = new DispatcherTimer(DispatcherPriority.Normal) { Interval = TimeSpan.FromMilliseconds(100) };
            _timer.Tick += OnUiTick;
            _timer.Start();

            if (settingsError != null) _tray.ShowMessage("Settings file error", "Using defaults. Your file was copied to settings.broken.json.\n" + settingsError);
            else if (hotkeyErrors.Count > 0) _tray.ShowMessage("Hotkeys", string.Join("\n", hotkeyErrors));
            else _tray.ShowMessage("iRacing Overlays", $"Running. {_settings.Hotkeys.ToggleEditMode} = edit mode, {_settings.Hotkeys.CycleRowMode} = rows, {_settings.Hotkeys.ToggleVisible} = hide.");
        }

        // ------------------------------------------------------------------ worker (SDK, 60 Hz)

        private void WorkerLoop()
        {
            int frame = 0;
            DateTime disconnectedSince = DateTime.MinValue;
            while (_running)
            {
                try
                {
                    if (!_sdk.IsOpen)
                    {
                        _connected = false;
                        if (!_sdk.TryOpen()) { Thread.Sleep(1000); continue; }
                        Log.Info("Shared memory opened");
                    }

                    bool fresh = _sdk.WaitForData(200);
                    if (!_sdk.IsConnected)
                    {
                        if (_connected)
                        {
                            _connected = false;
                            _standings = null;
                            _weather = null;
                            _relative = null;
                            _tracker.Disconnect();
                            Log.Info("iRacing disconnected");
                        }
                        if (disconnectedSince == DateTime.MinValue) disconnectedSince = DateTime.UtcNow;
                        else if (DateTime.UtcNow - disconnectedSince > TimeSpan.FromSeconds(5))
                        {
                            _sdk.Close();
                            disconnectedSince = DateTime.MinValue;
                        }
                        continue;
                    }
                    disconnectedSince = DateTime.MinValue;
                    if (!fresh) continue;

                    var yaml = _sdk.ReadSessionInfoIfChanged();
                    if (yaml != null) _tracker.OnSessionInfo(yaml);
                    _tracker.Tick();
                    if (!_connected) { _connected = true; Log.Info("iRacing connected"); }

                    if (++frame % 6 == 0) // 60 Hz -> 10 Hz snapshots
                    {
                        _standings = _tracker.BuildStandings();
                        _weather = _tracker.BuildWeather();
                        _relative = _tracker.BuildRelative();
                        _inCar = _tracker.PlayerInCar;
                    }

                    if (_diagRequested)
                    {
                        _diagRequested = false;
                        WriteDiagnostics(_tracker.BuildDiagnostics());
                    }
                }
                catch (Exception ex)
                {
                    Log.Error(ex, "Worker");
                    Thread.Sleep(1000);
                }
            }
            _sdk.Dispose();
        }

        // ------------------------------------------------------------------ UI (10 Hz)

        private void OnUiTick(object? sender, EventArgs e)
        {
            _ticks++;
            bool connected = _connected;
            bool show = !_hidden && (_edit || (connected && (_inCar || _settings.Behavior.ShowWhenNotInCar)));
            _standingsWin?.SetOverlayVisible(show && _settings.Standings.Enabled);
            _weatherWin?.SetOverlayVisible(show && _settings.Weather.Enabled);
            _relativeWin?.SetOverlayVisible(show && _settings.Relative.Enabled);

            if (!show) { _wasShown = false; return; }
            bool justShown = !_wasShown;
            _wasShown = true;

            var s = connected ? _standings : null;
            if (justShown || !ReferenceEquals(s, _lastStandings))
            {
                _standingsWin?.Update(s);
                _lastStandings = s;
            }

            var rel = connected ? _relative : null;
            if (justShown || !ReferenceEquals(rel, _lastRelative))
            {
                _relativeWin?.Update(rel);
                _lastRelative = rel;
            }

            var w = connected ? _weather : null;
            bool full = justShown || _ticks % 10 == 0 || (w == null) != (_lastWeather == null); // weather 1 Hz, wind 10 Hz
            if (full || !ReferenceEquals(w, _lastWeather))
            {
                _weatherWin?.Update(w, full);
                _lastWeather = w;
            }

            if (_ticks % 20 == 0)
            {
                _standingsWin?.ReassertTopmost();
                _weatherWin?.ReassertTopmost();
                _relativeWin?.ReassertTopmost();
            }
        }

        // ------------------------------------------------------------------ actions

        private void CreateWindows()
        {
            _standingsWin = new StandingsWindow(_settings.Standings);
            _weatherWin = new WeatherWindow(_settings.Weather);
            _relativeWin = new RelativeWindow(_settings.Relative);
            _standingsWin.SetEditMode(_edit);
            _weatherWin.SetEditMode(_edit);
            _relativeWin.SetEditMode(_edit);
            _wasShown = false;
        }

        private void CloseWindows()
        {
            _standingsWin?.Close();
            _weatherWin?.Close();
            _relativeWin?.Close();
            _standingsWin = null;
            _weatherWin = null;
            _relativeWin = null;
        }

        private List<string> RegisterHotkeys()
        {
            var errors = new List<string>();
            if (_hotkeys == null) return errors;
            _hotkeys.UnregisterAll();
            var h = _settings.Hotkeys;
            foreach (var err in new[]
            {
                _hotkeys.Register(h.ToggleEditMode, ToggleEdit),
                _hotkeys.Register(h.CycleRowMode, CycleRowMode),
                _hotkeys.Register(h.ToggleVisible, ToggleHidden),
            })
            {
                if (err != null) { errors.Add(err); Log.Info(err); }
            }
            return errors;
        }

        private void ToggleEdit()
        {
            _edit = !_edit;
            _standingsWin?.SetEditMode(_edit);
            _weatherWin?.SetEditMode(_edit);
            _relativeWin?.SetEditMode(_edit);
            if (!_edit) SaveSettings(); // positions and scale
            SyncTray();
        }

        private void CycleRowMode() => SetRowMode(_settings.Standings.RowMode switch
        {
            RowMode.All => RowMode.LeaderAndNearby,
            RowMode.LeaderAndNearby => RowMode.Nearby,
            _ => RowMode.All,
        });

        private void SetRowMode(RowMode mode)
        {
            _settings.Standings.RowMode = mode;
            SaveSettings();
            SyncTray();
        }

        private void ToggleHidden()
        {
            _hidden = !_hidden;
            SyncTray();
        }

        private void SyncTray() => _tray?.Sync(_edit, _hidden, _settings.Standings.RowMode);

        private void SaveSettings()
        {
            try { _settings.Save(); }
            catch (Exception ex) { Log.Error(ex, "Save settings"); }
        }

        private void OpenSettings()
        {
            try
            {
                if (!File.Exists(AppSettings.FilePath)) SaveSettings();
                Process.Start(new ProcessStartInfo("notepad.exe", $"\"{AppSettings.FilePath}\"") { UseShellExecute = true });
            }
            catch (Exception ex) { Log.Error(ex, "Open settings"); }
        }

        private void ReloadSettings()
        {
            var s = AppSettings.Load(false, out var err);
            if (err != null)
            {
                _tray?.ShowMessage("Settings file error", "Kept the current settings.\n" + err);
                return;
            }
            _settings = s;
            _tracker.Settings = s;
            CloseWindows();
            CreateWindows();
            var hotkeyErrors = RegisterHotkeys();
            _lastStandings = null;
            _lastWeather = null;
            _lastRelative = null;
            SyncTray();
            _tray?.ShowMessage("Settings reloaded", hotkeyErrors.Count > 0 ? string.Join("\n", hotkeyErrors) : "OK");
        }

        private void RequestDiagnostics()
        {
            if (_connected) _diagRequested = true;
            else WriteDiagnostics($"Generated {DateTime.Now:yyyy-MM-dd HH:mm:ss}\niRacing not connected (shared memory open: {_sdk.IsOpen}).\n");
        }

        private void WriteDiagnostics(string text)
        {
            try
            {
                Directory.CreateDirectory(AppSettings.Folder);
                string path = Path.Combine(AppSettings.Folder, $"diagnostics-{DateTime.Now:yyyyMMdd-HHmmss}.txt");
                File.WriteAllText(path, text);
                Dispatcher.InvokeAsync(() => _tray?.ShowMessage("Diagnostics saved", path));
            }
            catch (Exception ex) { Log.Error(ex, "Diagnostics"); }
        }

        private void ExitApp()
        {
            _running = false;
            _timer?.Stop();
            SaveSettings();
            _hotkeys?.Dispose();
            _hotkeys = null;
            _tray?.Dispose();
            _tray = null;
            CloseWindows();
            Log.Info("Exit");
            Shutdown();
        }
    }
}
