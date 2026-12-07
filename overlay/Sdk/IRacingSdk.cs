using System;
using System.Collections.Generic;
using System.IO.MemoryMappedFiles;
using System.Text;
using System.Threading;

namespace IRacingOverlays.Sdk
{
    internal enum VarType { Char = 0, Bool = 1, Int = 2, BitField = 3, Float = 4, Double = 5 }

    internal sealed class VarInfo
    {
        public string Name = "";
        public string Unit = "";
        public VarType Type;
        public int Offset;
        public int Count;
    }

    /// <summary>
    /// Minimal, dependency-free reader for the iRacing telemetry shared memory
    /// (Local\IRSDKMemMapFileName). Layout follows irsdk_defines.h.
    /// </summary>
    internal sealed class IRacingSdk : IDisposable
    {
        private const string MapName = @"Local\IRSDKMemMapFileName";
        private const string EventName = @"Local\IRSDKDataValidEvent";

        // irsdk_header offsets
        private const int OffStatus = 4;
        private const int OffSessionInfoUpdate = 12;
        private const int OffSessionInfoLen = 16;
        private const int OffSessionInfoOffset = 20;
        private const int OffNumVars = 24;
        private const int OffVarHeaderOffset = 28;
        private const int OffNumBuf = 32;
        private const int OffBufLen = 36;
        private const int OffVarBuf = 48;      // irsdk_varBuf[4], 16 bytes each
        private const int VarHeaderSize = 144; // irsdk_varHeader

        private MemoryMappedFile? _mmf;
        private MemoryMappedViewAccessor? _view;
        private EventWaitHandle? _event;
        private readonly Dictionary<string, VarInfo> _vars = new(StringComparer.Ordinal);
        private byte[] _buf = Array.Empty<byte>();
        private int _lastTick = int.MinValue;
        private int _lastSessionInfoUpdate = int.MinValue;
        private bool _headersValid;
        private bool _wasConnected;

        public int VarsVersion { get; private set; }
        public bool IsOpen => _view != null;
        public IReadOnlyDictionary<string, VarInfo> Vars => _vars;

        public bool TryOpen()
        {
            try
            {
                _mmf = MemoryMappedFile.OpenExisting(MapName, MemoryMappedFileRights.Read);
                _view = _mmf.CreateViewAccessor(0, 0, MemoryMappedFileAccess.Read);
                _event = EventWaitHandle.OpenExisting(EventName);
                ResetState();
                return true;
            }
            catch
            {
                Close();
                return false;
            }
        }

        public void Close()
        {
            _view?.Dispose(); _view = null;
            _mmf?.Dispose(); _mmf = null;
            _event?.Dispose(); _event = null;
            ResetState();
        }

        private void ResetState()
        {
            _lastTick = int.MinValue;
            _lastSessionInfoUpdate = int.MinValue;
            _headersValid = false;
            _wasConnected = false;
        }

        public bool IsConnected => _view != null && (_view.ReadInt32(OffStatus) & 1) != 0;

        /// <summary>Waits for the sim to signal new data, then copies the newest buffer. True when a new frame was read.</summary>
        public bool WaitForData(int timeoutMs)
        {
            if (_view == null || _event == null) return false;
            _event.WaitOne(timeoutMs);
            return ReadLatest();
        }

        private bool ReadLatest()
        {
            var v = _view!;
            if ((v.ReadInt32(OffStatus) & 1) == 0) { _wasConnected = false; return false; }
            if (!_wasConnected)
            {
                // (Re)connected: variable layout and session info may have changed.
                _lastTick = int.MinValue;
                _lastSessionInfoUpdate = int.MinValue;
                _headersValid = false;
                _wasConnected = true;
            }
            if (!_headersValid) ParseVarHeaders(v);

            int numBuf = Math.Clamp(v.ReadInt32(OffNumBuf), 1, 4);
            int bufLen = v.ReadInt32(OffBufLen);
            if (bufLen <= 0) return false;
            if (_buf.Length != bufLen) _buf = new byte[bufLen];

            int latest = 0, latestTick = v.ReadInt32(OffVarBuf);
            for (int i = 1; i < numBuf; i++)
            {
                int t = v.ReadInt32(OffVarBuf + i * 16);
                if (t > latestTick) { latestTick = t; latest = i; }
            }
            if (latestTick == _lastTick) return false;

            int pos = OffVarBuf + latest * 16;
            for (int attempt = 0; attempt < 3; attempt++)
            {
                int before = v.ReadInt32(pos);
                int offset = v.ReadInt32(pos + 4);
                v.ReadArray(offset, _buf, 0, bufLen);
                if (v.ReadInt32(pos) == before) { _lastTick = before; return true; }
            }
            return false;
        }

        private void ParseVarHeaders(MemoryMappedViewAccessor v)
        {
            _vars.Clear();
            int numVars = v.ReadInt32(OffNumVars);
            int offset = v.ReadInt32(OffVarHeaderOffset);
            var h = new byte[VarHeaderSize];
            for (int i = 0; i < numVars; i++)
            {
                v.ReadArray(offset + i * VarHeaderSize, h, 0, VarHeaderSize);
                var info = new VarInfo
                {
                    Type = (VarType)BitConverter.ToInt32(h, 0),
                    Offset = BitConverter.ToInt32(h, 4),
                    Count = BitConverter.ToInt32(h, 8),
                    Name = CString(h, 16, 32),
                    Unit = CString(h, 112, 32),
                };
                if (info.Name.Length > 0) _vars[info.Name] = info;
            }
            _headersValid = true;
            VarsVersion++;
        }

        /// <summary>Returns the session info YAML when it changed since the last call, otherwise null.</summary>
        public string? ReadSessionInfoIfChanged()
        {
            var v = _view;
            if (v == null) return null;
            int update = v.ReadInt32(OffSessionInfoUpdate);
            if (update == _lastSessionInfoUpdate) return null;
            int len = v.ReadInt32(OffSessionInfoLen), offset = v.ReadInt32(OffSessionInfoOffset);
            if (len <= 0 || offset <= 0) return null;
            var bytes = new byte[len];
            v.ReadArray(offset, bytes, 0, len);
            if (v.ReadInt32(OffSessionInfoUpdate) != update) return null; // rewritten while reading, try next frame
            _lastSessionInfoUpdate = update;
            int end = Array.IndexOf(bytes, (byte)0);
            if (end < 0) end = len;
            try { return new UTF8Encoding(false, true).GetString(bytes, 0, end); }
            catch (DecoderFallbackException) { return Encoding.Latin1.GetString(bytes, 0, end); }
        }

        public VarInfo? Var(string name) => _vars.TryGetValue(name, out var v) ? v : null;

        private static int Size(VarType t) => t switch
        {
            VarType.Char or VarType.Bool => 1,
            VarType.Double => 8,
            _ => 4,
        };

        private bool Locate(VarInfo? v, int idx, out int pos)
        {
            pos = 0;
            if (v == null || idx < 0 || idx >= v.Count) return false;
            pos = v.Offset + idx * Size(v.Type);
            return pos >= 0 && pos + Size(v.Type) <= _buf.Length;
        }

        public double GetDouble(VarInfo? v, int idx = 0)
        {
            if (!Locate(v, idx, out int p)) return double.NaN;
            return v!.Type switch
            {
                VarType.Double => BitConverter.ToDouble(_buf, p),
                VarType.Float => BitConverter.ToSingle(_buf, p),
                VarType.Int or VarType.BitField => BitConverter.ToInt32(_buf, p),
                _ => _buf[p],
            };
        }

        public float GetFloat(VarInfo? v, int idx = 0) => (float)GetDouble(v, idx);

        public int GetInt(VarInfo? v, int idx = 0, int fallback = 0)
        {
            if (!Locate(v, idx, out int p)) return fallback;
            return v!.Type switch
            {
                VarType.Int or VarType.BitField => BitConverter.ToInt32(_buf, p),
                VarType.Float => (int)BitConverter.ToSingle(_buf, p),
                VarType.Double => (int)BitConverter.ToDouble(_buf, p),
                _ => _buf[p],
            };
        }

        public bool GetBool(VarInfo? v, int idx = 0) => GetInt(v, idx, 0) != 0;

        private static string CString(byte[] b, int start, int max)
        {
            int n = 0;
            while (n < max && b[start + n] != 0) n++;
            return Encoding.ASCII.GetString(b, start, n);
        }

        public void Dispose() => Close();
    }
}
