using System;
using System.IO;
using IRacingOverlays.Settings;

namespace IRacingOverlays
{
    internal static class Log
    {
        private static readonly object Gate = new();
        private static string FilePath => Path.Combine(AppSettings.Folder, "log.txt");

        public static void Info(string message) => Write("INFO  " + message);

        public static void Error(Exception? ex, string context = "")
        {
            if (ex != null) Write($"ERROR {context}: {ex}");
        }

        private static void Write(string line)
        {
            try
            {
                lock (Gate)
                {
                    Directory.CreateDirectory(AppSettings.Folder);
                    var fi = new FileInfo(FilePath);
                    if (fi.Exists && fi.Length > 1_000_000) fi.Delete();
                    File.AppendAllText(FilePath, $"{DateTime.Now:yyyy-MM-dd HH:mm:ss} {line}{Environment.NewLine}");
                }
            }
            catch
            {
                // logging must never crash the app
            }
        }
    }
}
