using System;
using System.Collections.Generic;
using System.Windows.Input;
using System.Windows.Interop;

namespace IRacingOverlays.Native
{
    /// <summary>Global hotkeys via RegisterHotKey on a message-only window (works while iRacing has focus).</summary>
    internal sealed class HotkeyManager : IDisposable
    {
        private readonly HwndSource _source;
        private readonly Dictionary<int, Action> _actions = new();
        private int _nextId = 0x5100;

        public HotkeyManager()
        {
            // Invisible top-level window (no WS_VISIBLE) that only receives WM_HOTKEY.
            _source = new HwndSource(0, 0, 0, 0, 0, "IRacingOverlays.Hotkeys", IntPtr.Zero);
            _source.AddHook(WndProc);
        }

        /// <summary>Registers e.g. "Ctrl+Shift+L". Returns an error message or null.</summary>
        public string? Register(string? gesture, Action action)
        {
            if (string.IsNullOrWhiteSpace(gesture)) return null;
            if (!TryParse(gesture, out uint mods, out uint vk)) return $"Invalid hotkey '{gesture}'";
            int id = _nextId++;
            if (!Win32.RegisterHotKey(_source.Handle, id, mods | Win32.MOD_NOREPEAT, vk)) return $"Hotkey '{gesture}' is already in use";
            _actions[id] = action;
            return null;
        }

        public void UnregisterAll()
        {
            foreach (var id in _actions.Keys) Win32.UnregisterHotKey(_source.Handle, id);
            _actions.Clear();
        }

        private static bool TryParse(string gesture, out uint mods, out uint vk)
        {
            mods = 0;
            vk = 0;
            foreach (var part in gesture.Split('+', StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries))
            {
                switch (part.ToLowerInvariant())
                {
                    case "ctrl": case "control": mods |= Win32.MOD_CONTROL; break;
                    case "shift": mods |= Win32.MOD_SHIFT; break;
                    case "alt": mods |= Win32.MOD_ALT; break;
                    case "win": mods |= Win32.MOD_WIN; break;
                    default:
                        if (!Enum.TryParse<Key>(part, true, out var key)) return false;
                        vk = (uint)KeyInterop.VirtualKeyFromKey(key);
                        break;
                }
            }
            return vk != 0;
        }

        private IntPtr WndProc(IntPtr hwnd, int msg, IntPtr wParam, IntPtr lParam, ref bool handled)
        {
            if (msg == Win32.WM_HOTKEY && _actions.TryGetValue(wParam.ToInt32(), out var action))
            {
                handled = true;
                action();
            }
            return IntPtr.Zero;
        }

        public void Dispose()
        {
            UnregisterAll();
            _source.RemoveHook(WndProc);
            _source.Dispose();
        }
    }
}
