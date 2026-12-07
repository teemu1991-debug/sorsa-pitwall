using System;
using System.Collections.Generic;
using System.IO;
using System.Text.Json;
using System.Text.Json.Serialization;

namespace SorsaOverlay.Settings
{
    public enum RowMode { All, LeaderAndNearby, Nearby }

    public class OverlayWindowSettings
    {
        public bool Enabled { get; set; } = true;
        public double Left { get; set; } = 100;
        public double Top { get; set; } = 100;
        public double Scale { get; set; } = 1.0;
        public double BackgroundOpacity { get; set; } = 0.85;
    }

    public sealed class StandingsColumns
    {
        /// <summary>Team name column; only shown in team sessions.</summary>
        public bool Team { get; set; } = true;
        /// <summary>License + iRating pill like iRacing's own standings.</summary>
        public bool License { get; set; } = false;
        public bool Gap { get; set; } = true;
        public bool Interval { get; set; } = true;
        public bool Best { get; set; } = true;
        public bool Last { get; set; } = true;
        public bool Avg5 { get; set; } = true;
        public bool Stint { get; set; } = true;
        public bool Pits { get; set; } = true;
        /// <summary>Pit lane time (entry to exit) of the latest stop.</summary>
        public bool PitLane { get; set; } = true;
        public bool PrevStint { get; set; } = true;
    }

    public sealed class StandingsSettings : OverlayWindowSettings
    {
        public RowMode RowMode { get; set; } = RowMode.LeaderAndNearby;
        public int NearbyCount { get; set; } = 2;
        public int MaxRows { get; set; } = 40;
        public StandingsColumns Columns { get; set; } = new();
    }

    public sealed class RelativeColumns
    {
        /// <summary>Team name; only shown in team sessions.</summary>
        public bool Team { get; set; } = true;
        public bool Tire { get; set; } = true;
        public bool License { get; set; } = true;
        public bool Stint { get; set; } = true;
    }

    public sealed class RelativeSettings : OverlayWindowSettings
    {
        public int CarsAhead { get; set; } = 5;
        public int CarsBehind { get; set; } = 5;
        /// <summary>While you are driving, hide cars that have been on pit road longer than this (s). 0 = always show.</summary>
        public double HideParkedAfterSeconds { get; set; } = 60;
        /// <summary>"Measured" = real time since the car ahead passed your spot (timing lines), "Estimated" = iRacing CarIdxEstTime.</summary>
        public string GapSource { get; set; } = "Measured";
        public RelativeColumns Columns { get; set; } = new();
        /// <summary>"Sector" = compare the latest sector both cars have driven, "Lap" = change in gap over the last lap.</summary>
        public string TrendMode { get; set; } = "Sector";
        /// <summary>Time gained or lost (s) for 1, 2 and 3 arrows.</summary>
        public double[] TrendLevels { get; set; } = { 0.1, 0.3, 0.5 };
        /// <summary>An arrow level drops only when the change falls this much (s) below its threshold, so arrows don't flicker.</summary>
        public double TrendHysteresis { get; set; } = 0.04;
    }

    public sealed class WeatherSettings : OverlayWindowSettings
    {
        /// <summary>"C" or "F"</summary>
        public string TemperatureUnit { get; set; } = "C";
        /// <summary>"m/s" or "km/h"</summary>
        public string WindUnit { get; set; } = "km/h";
        /// <summary>Calibration: added to the wind direction (use 180 if the arrow is reversed).</summary>
        public double WindDirectionOffsetDeg { get; set; } = 0;
        /// <summary>Calibration: flip car heading sign if left/right appear mirrored.</summary>
        public bool InvertYaw { get; set; } = false;
    }

    public sealed class HotkeySettings
    {
        public string ToggleEditMode { get; set; } = "Ctrl+Shift+L";
        public string CycleRowMode { get; set; } = "Ctrl+Shift+R";
        public string ToggleVisible { get; set; } = "Ctrl+Shift+H";
    }

    public sealed class BehaviorSettings
    {
        public bool ShowWhenNotInCar { get; set; } = false;
        public int Avg5MinLaps { get; set; } = 3;
        public int TrendLaps { get; set; } = 3;
        public double TrendThresholdSeconds { get; set; } = 0.1;
        public double CleanLapFactor { get; set; } = 1.07;
    }

    public sealed class EstimateProfile
    {
        /// <summary>Matched against the track name (contains, case-insensitive). Empty = any.</summary>
        public string Track { get; set; } = "";
        /// <summary>Matched against the car class / car name (contains). Empty = any.</summary>
        public string CarClass { get; set; } = "";
        public int StintLaps { get; set; } = 0;
        public double PitLossSeconds { get; set; } = 0;
        public int MinPitStops { get; set; } = 0;
    }

    public sealed class EstimateSettings
    {
        /// <summary>Laps per stint before real stints have been measured. 0 = assume no stops.</summary>
        public int DefaultStintLaps { get; set; } = 0;
        public double DefaultPitLossSeconds { get; set; } = 60;
        public int DefaultMinPitStops { get; set; } = 0;
        public List<EstimateProfile> Profiles { get; set; } = new();
    }

    public sealed class AppSettings
    {
        private const int CurrentVersion = 2;

        /// <summary>Used to upgrade older settings files once.</summary>
        public int SettingsVersion { get; set; }
        public StandingsSettings Standings { get; set; } = new() { Left = 40, Top = 220 };
        public RelativeSettings Relative { get; set; } = new() { Left = 760, Top = 220 };
        public WeatherSettings Weather { get; set; } = new() { Left = 40, Top = 640 };
        public HotkeySettings Hotkeys { get; set; } = new();
        public BehaviorSettings Behavior { get; set; } = new();
        public EstimateSettings Estimate { get; set; } = new();

        public static string Folder
        {
            get
            {
                var app = Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData);
                var dir = Path.Combine(app, "SorsaOverlay");
                // Nimi vaihtui (IRacingOverlays -> Sorsa Overlay): vanhat asetukset siirtyvät kerran mukaan.
                try
                {
                    var old = Path.Combine(app, "IRacingOverlays", "settings.json");
                    if (!File.Exists(Path.Combine(dir, "settings.json")) && File.Exists(old))
                    {
                        Directory.CreateDirectory(dir);
                        File.Copy(old, Path.Combine(dir, "settings.json"));
                    }
                }
                catch { }
                return dir;
            }
        }
        public static string FilePath => Path.Combine(Folder, "settings.json");

        private static readonly JsonSerializerOptions Options = new()
        {
            WriteIndented = true,
            ReadCommentHandling = JsonCommentHandling.Skip,
            AllowTrailingCommas = true,
            PropertyNameCaseInsensitive = true,
            Converters = { new JsonStringEnumConverter() },
        };

        public static AppSettings Load(bool backupOnError, out string? error)
        {
            error = null;
            try
            {
                if (!File.Exists(FilePath))
                {
                    var fresh = new AppSettings { SettingsVersion = CurrentVersion };
                    fresh.Save();
                    return fresh;
                }
                var s = JsonSerializer.Deserialize<AppSettings>(File.ReadAllText(FilePath), Options) ?? new AppSettings();
                s.Normalize();
                if (s.SettingsVersion < 2)
                {
                    // v2: relative shows 5 cars ahead and behind
                    s.Relative.CarsAhead = 5;
                    s.Relative.CarsBehind = 5;
                }
                if (s.SettingsVersion < CurrentVersion)
                {
                    s.SettingsVersion = CurrentVersion;
                    try { s.Save(); } catch { }
                }
                return s;
            }
            catch (Exception ex)
            {
                error = ex.Message;
                if (backupOnError)
                {
                    try { File.Copy(FilePath, Path.Combine(Folder, "settings.broken.json"), true); } catch { }
                }
                return new AppSettings();
            }
        }

        public void Save()
        {
            Directory.CreateDirectory(Folder);
            File.WriteAllText(FilePath, JsonSerializer.Serialize(this, Options));
        }

        private void Normalize()
        {
            Standings ??= new StandingsSettings();
            Weather ??= new WeatherSettings();
            Relative ??= new RelativeSettings();
            Relative.Columns ??= new RelativeColumns();
            Hotkeys ??= new HotkeySettings();
            Behavior ??= new BehaviorSettings();
            Estimate ??= new EstimateSettings();
            Standings.Columns ??= new StandingsColumns();
            Estimate.Profiles ??= new List<EstimateProfile>();
        }
    }
}
