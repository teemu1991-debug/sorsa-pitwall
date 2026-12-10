"""Sorsa Bridge (v3.6): iRacing-silta Bensalaskurille ja Sorsa Pitwallille.

Lukee iRacingin live-datan ja avaa Bensalaskurin osoitteeseen http://localhost:8765,
jossa laskuri saa live-arvot automaattisesti.

Asennus kerran:  pip install pyirsdk
Käyttö:          python sorsa_bridge.py
Testi ilman iRacingia:  python sorsa_bridge.py --replay tiedosto.ibt --speed 20
Lopetus:         Ctrl+C
"""
import argparse
import base64
import hashlib
import json
import math
import mmap
import os
import re
import socket
import statistics
import struct
import sys
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = 8765
if getattr(sys, "frozen", False):          # exe: lokit ja asetukset exen viereen
    HERE = os.path.dirname(os.path.abspath(sys.executable))
    BUNDLE = getattr(sys, "_MEIPASS", HERE)
else:
    HERE = os.path.dirname(os.path.abspath(__file__))
    BUNDLE = HERE
DB_URL = os.environ.get("SORSA_DB", "https://sorsa-pitwall-default-rtdb.europe-west1.firebasedatabase.app")   # SORSA_DB vain testaukseen
CONFIG_FILE = os.path.join(HERE, "sorsa_bridge_asetukset.json")
WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
CAUTION = 0x4000 | 0x8000
CORNERS = ("LF", "RF", "LR", "RR")   # PitSvFlags-bitit 0x01, 0x02, 0x04, 0x08

try:
    import irsdk
except ImportError:
    irsdk = None


def log(msg):
    print(f"[{datetime.now():%H:%M:%S}] {msg}", flush=True)


# ---------------------------------------------------------------- lähteet
class LiveSource:
    name = "live"

    def __init__(self):
        self.ir = irsdk.IRSDK()
        self._info_upd = None
        self._info = {}

    def ok(self):
        ir = self.ir
        if not (ir.is_initialized and ir.is_connected):
            if ir.is_initialized:
                ir.shutdown()
            ir.startup()
        return bool(ir.is_initialized and ir.is_connected)

    def freeze(self):
        self.ir.freeze_var_buffer_latest()

    def get(self, k, d=None):
        try:
            v = self.ir[k]
            return d if v is None else v
        except Exception:
            return d

    def info(self):
        upd = self.ir._header.session_info_update
        if upd != self._info_upd:
            self._info_upd = upd
            self._info = {}
            for key in ("WeekendInfo", "SessionInfo", "DriverInfo"):
                try:
                    self._info[key] = self.ir[key] or {}
                except Exception:
                    self._info[key] = {}
        return self._info


class ReplaySource:
    """Toistaa .ibt-tiedostoa kuin live-dataa (testausta varten)."""
    name = "replay"

    def __init__(self, path, speed, loop=True, start_s=0):
        import yaml
        self.ibt = irsdk.IBT()
        self.ibt.open(path)
        self.n = self.ibt._disk_header.session_record_count
        self.rate = self.ibt._header.tick_rate or 60
        self.speed = speed
        self.loop = loop                        # lähettäessä ei aloiteta alusta, ettei kisan data mene sekaisin
        self.start = int(max(0, start_s) * self.rate)
        self.t0 = time.time()
        self.i = 0
        self.done = False
        self.names = set(self.ibt.var_headers_names)
        with open(path, "rb") as f:
            mm = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)
            h = self.ibt._header
            raw = mm[h.session_info_offset:h.session_info_offset + h.session_info_len].rstrip(b"\x00").decode("cp1252", "replace")
        self._info = yaml.load(raw.replace("\t", "  "), Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader)) or {}

    def ok(self):
        return True

    def freeze(self):
        self.i = min(self.n - 1, self.start + int((time.time() - self.t0) * self.rate * self.speed))
        if self.i >= self.n - 1:
            if self.loop:
                self.t0, self.start = time.time(), 0  # aloita alusta
            elif not self.done:
                self.done = True
                print(" Toisto päättyi. Data jää kisaan; sulje ikkuna.", flush=True)

    def get(self, k, d=None):
        if k not in self.names:
            return d
        try:
            v = self.ibt.get(self.i, k)
            return d if v is None else v
        except Exception:
            return d

    def info(self):
        return self._info


class LogSource:
    """Toistaa Bridgen omaa lokia (lokit/*.jsonl). Lokissa on koko kenttä 1 kerta sekunnissa, joten
    Pitwall, Standings, Coach ja kuskinäkymä saavat saman datan kuin kisassa. IBT:ssä on vain oma auto."""
    name = "replay"

    def __init__(self, path, speed, loop=True, start_s=0):
        import glob
        self.f = open(path, encoding="utf-8")
        base = path[:-len(".jsonl")]
        ss = sorted(glob.glob(glob.escape(base) + "_session_*.json"))
        self._info = json.load(open(ss[-1], encoding="utf-8")) if ss else {}
        self.speed, self.loop, self.path = speed, loop, path
        self.row, self.nxt, self.done = {}, None, False
        self.skip = max(0, start_s)
        self._start()

    def _start(self):
        self.f.seek(0)
        self.nxt = self._read()
        first = self.nxt.get("_t", 0) if self.nxt else 0
        while self.nxt and self.nxt.get("_t", 0) - first < self.skip:
            self.nxt = self._read()
        self.t_row0 = self.nxt.get("_t", 0) if self.nxt else 0
        self.t0 = time.time()

    def _read(self):
        for line in self.f:
            try:
                return json.loads(line)
            except ValueError:
                continue
        return None

    def ok(self):
        return True

    def freeze(self):
        target = self.t_row0 + (time.time() - self.t0) * self.speed
        while self.nxt and self.nxt.get("_t", 0) <= target:
            self.row, self.nxt = self.nxt, self._read()
        if self.nxt is None:
            if self.loop:
                self.skip = 0
                self._start()
            elif not self.done:
                self.done = True
                print(" Toisto päättyi. Data jää kisaan; sulje ikkuna.", flush=True)

    def get(self, k, d=None):
        v = self.row.get(k)
        return d if v is None else v

    def info(self):
        return self._info


# ---------------------------------------------------------------- tila
def num(s):
    try:
        return float(str(s).split()[0])
    except Exception:
        return None


def yesno(v):
    """YAML lukee 'off'/'on' totuusarvoiksi: palautetaan teksteiksi."""
    return "off" if v is False else ("on" if v is True else v)


class Tracker:
    def __init__(self):
        self.reset()

    def reset(self):
        self.laps = []           # {n,t,fuel,valid,pit,caution}
        self.prev_done = None
        self.lap_start_t = None
        self.lap_start_fuel = None
        self.lap_pit = False
        self.lap_caution = False
        self.wear_readings = []  # {age,w}
        self.tire_age_start = 0  # LapCompleted, kun renkaat vaihdettiin
        self.in_stall = False
        self.stall_min = None
        self.tyres_changed = False
        self.chg_bits = 0
        self.used0 = {}          # renkaiden käyttölaskurit ruutuun tullessa (LFTiresUsed…)
        self.corrections = []    # jälkikäteen havaitut renkaanvaihdot: {lap, corners}
        self.stall_min_c = {}
        self.corner_start = {c: 0 for c in CORNERS}   # LapCompleted, kun rengas vaihdettiin
        self.corner_readings = []                     # {age:{LF..}, w:{LF..}}
        self.track_id = None

    def wear_now(self, src):
        out = {}
        for c in ("LF", "RF", "LR", "RR"):
            vals = [src.get(f"{c}wear{p}") for p in "LMR"]
            vals = [v for v in vals if isinstance(v, (int, float))]
            out[c] = round(sum(vals) / len(vals) * 100, 1) if vals else None
        return out

    def step(self, src):
        info = src.info()
        wk = info.get("WeekendInfo") or {}
        tid = (wk.get("TrackID"), wk.get("SessionID"), wk.get("SubSessionID"))
        if tid != self.track_id:
            self.reset()
            self.track_id = tid
        t = src.get("SessionTime", 0.0)
        done = src.get("LapCompleted", 0)
        fuel = src.get("FuelLevel", 0.0)
        onpit = bool(src.get("OnPitRoad", False))
        stall = bool(src.get("PlayerCarInPitStall", False))
        flags = int(src.get("SessionFlags", 0) or 0)
        caution = bool(flags & CAUTION)
        if onpit:
            self.lap_pit = True
        if caution:
            self.lap_caution = True
        # kierroksen vaihtuminen
        if self.prev_done is None or done < self.prev_done:
            if self.prev_done is not None:
                self.laps, self.wear_readings, self.tire_age_start = [], [], 0
                self.corner_start, self.corner_readings = {c: 0 for c in CORNERS}, []
            self.prev_done = done
            self.lap_start_t, self.lap_start_fuel = t, fuel
            self.lap_pit, self.lap_caution = onpit, caution
        elif done > self.prev_done:
            if self.lap_start_t is not None and done == self.prev_done + 1:
                lt = t - self.lap_start_t
                used = self.lap_start_fuel - fuel
                valid = (not self.lap_pit) and (not self.lap_caution) and used > 0 and 20 < lt < 1200
                self.laps.append({"n": int(done), "t": round(lt, 3), "fuel": round(used, 3), "valid": valid,
                                  "pit": self.lap_pit, "caution": self.lap_caution})
                self.laps = self.laps[-200:]
            self.prev_done = done
            self.lap_start_t, self.lap_start_fuel = t, fuel
            self.lap_pit, self.lap_caution = onpit, caution
        # tankkaus kesken kierroksen: nollaa bensan lähtöpiste
        if self.lap_start_fuel is not None and fuel > self.lap_start_fuel + 0.3:
            self.lap_start_fuel = fuel
            self.lap_pit = True
        # rengaskuluma luetaan pittipaikalla
        w = self.wear_now(src)
        vals = [v for v in w.values() if v is not None]
        avg = sum(vals) / len(vals) if vals else None
        if stall and avg is not None:
            if not self.in_stall:
                self.in_stall, self.stall_min, self.tyres_changed, self.chg_bits = True, avg, False, 0
                self.stall_min_c = {c: v for c, v in w.items() if v is not None}
                self.used0 = {c: src.get(f"{c}TiresUsed") for c in CORNERS}
            else:
                self.stall_min = min(self.stall_min, avg)
                for c, v in w.items():
                    if v is not None:
                        self.stall_min_c[c] = min(self.stall_min_c.get(c, v), v)
            bits = int(src.get("PitSvFlags", 0) or 0) & 0x0F
            if src.get("PitstopActive", False) and bits:
                self.tyres_changed = True
                self.chg_bits |= bits
        elif self.in_stall and not stall:
            self.in_stall = False
            # Jälkikorjaus: jos renkaassa on nyt enemmän pintaa kuin edellisessä pitissä, se vaihdettiin siellä, vaikka vaihtoa ei nähty
            # (osittainen vaihto ei näy PitSvFlagsissa luotettavasti; 29.11. eturenkaat jäivät kirjaamatta).
            prev = self.corner_readings[-1] if self.corner_readings else None
            if prev and prev.get("lap") is not None and self.stall_min_c:
                fix = [c for c in CORNERS if self.stall_min_c.get(c) is not None and prev["w"].get(c) is not None
                       and self.stall_min_c[c] > prev["w"][c] + 1.0 and self.corner_start[c] < prev["lap"]]
                if fix:
                    for c in fix:
                        self.corner_start[c] = prev["lap"]
                    self.corrections.append({"lap": prev["lap"], "corners": fix})
            ages = {c: int(done) - self.corner_start[c] for c in CORNERS}
            # rengaskohtainen lukema (kuluman jakautuminen renkaille)
            if self.stall_min_c and min(self.stall_min_c.values()) < 99.5 and max(ages.values()) > 0:
                self.corner_readings.append({"age": ages, "w": {c: round(v, 1) for c, v in self.stall_min_c.items()}, "lap": int(done)})
                self.corner_readings = self.corner_readings[-8:]
            # keskiarvolukema vain, kun kaikki renkaat ovat yhtä vanhoja
            age = int(done) - self.tire_age_start
            if self.stall_min is not None and self.stall_min < 99.5 and age > 0 and len(set(ages.values())) == 1:
                self.wear_readings.append({"age": age, "w": round(self.stall_min, 1)})
                self.wear_readings = self.wear_readings[-8:]
            bits = self.chg_bits
            for i, c in enumerate(CORNERS):   # renkaiden käyttölaskuri kasvoi = rengas vaihdettiin (luotettavin tieto, kun iRacing antaa sen)
                u0, u1 = self.used0.get(c), src.get(f"{c}TiresUsed")
                if isinstance(u0, (int, float)) and isinstance(u1, (int, float)) and u1 > u0:
                    bits |= 1 << i
            if not bits and avg is not None and avg > 99.5:   # kaikki uudet, vaikka bittejä ei nähty
                bits = 0x0F
            for i, c in enumerate(CORNERS):
                if bits & (1 << i):
                    self.corner_start[c] = int(done)
            self.tire_age_start = min(self.corner_start.values())
        return info, w

    def averages(self):
        v = [l for l in self.laps if l["valid"] and l["n"] > 1][-10:]   # kisan 1. kierros (lähtö) antaa liian pienen kulutuksen
        if not v:
            return None, None, 0
        clean = v   # kaikki kierrokset mukana, myös offtrack/incident (vain pitti- ja keltaisen lipun kierrokset pois)
        return (round(sum(l["t"] for l in clean) / len(clean), 3),
                round(sum(l["fuel"] for l in v) / len(v), 3), len(v))


CARIDX = ["CarIdxLap", "CarIdxLapCompleted", "CarIdxLapDistPct", "CarIdxPosition", "CarIdxClassPosition", "CarIdxClass",
          "CarIdxOnPitRoad", "CarIdxTrackSurface", "CarIdxLastLapTime", "CarIdxBestLapTime", "CarIdxF2Time", "CarIdxEstTime",
          "CarIdxFastRepairsUsed", "CarIdxTireCompound", "CarIdxSessionFlags"]
PLAYER = ["DriverMarker", "SessionTime", "SessionNum", "SessionState", "SessionFlags", "SessionTimeRemain", "SessionLapsRemainEx", "PlayerCarIdx",
          "CamCarIdx", "FuelLevel", "FuelUsePerHour", "Lap", "LapCompleted", "LapDistPct", "OnPitRoad", "PlayerCarInPitStall",
          "PlayerCarTeamIncidentCount", "PitSvFuel", "PitSvFlags", "IsOnTrack", "IsSpectator", "AirTemp", "TrackTempCrew", "TrackWetness",
          "Precipitation", "WeatherDeclaredWet", "PitstopActive", "PitRepairLeft", "PitOptRepairLeft", "PlayerCarPitSvStatus",
          "FastRepairUsed", "FastRepairAvailable", "PlayerCarDriverIncidentCount", "PlayerTrackSurface",
          "LFwearM", "RFwearM", "LRwearM", "RRwearM", "LFTiresUsed", "RFTiresUsed", "LRTiresUsed", "RRTiresUsed"]


class Field:
    """Seuraa kaikkia autoja: pitit, stintin pituus, kierrosajat."""
    def __init__(self):
        self.reset()

    def reset(self):
        self.pits, self.inpit, self.exit_lap, self.lastlaps, self.prev_last = {}, {}, {}, {}, {}
        self.prev_stint, self.lap_pit, self.pit_laps, self.prev_lc, self.clean = {}, {}, {}, {}, {}
        self.laptimes, self.pit_t0, self.stall_t0, self.stall_s, self.pending, self.stops = {}, {}, {}, {}, {}, []

    def step(self, src):
        onpit = src.get("CarIdxOnPitRoad") or []
        laps = src.get("CarIdxLapCompleted") or []
        last = src.get("CarIdxLastLapTime") or []
        surf = src.get("CarIdxTrackSurface") or []
        st = src.get("SessionTime") or 0.0
        for i in range(min(len(onpit), len(laps))):
            if laps[i] is None or laps[i] < 0:
                continue
            p = bool(onpit[i])
            if i in self.pit_t0 and st < self.pit_t0[i]:      # SessionTime hyppäsi (uudelleenkäynnistys)
                self.pit_t0.pop(i, None); self.stall_t0.pop(i, None)
            if p and not self.inpit.get(i):
                self.pits[i] = self.pits.get(i, 0) + 1
                self.prev_stint[i] = laps[i] - self.exit_lap.get(i, 0)
                self.pit_t0[i], self.stall_s[i] = st, 0.0
            # pysähdysaika ruudussa (TrackSurface 1 = InPitStall)
            ins = i < len(surf) and surf[i] == 1
            if ins and i not in self.stall_t0:
                self.stall_t0[i] = st
            elif not ins and i in self.stall_t0:
                self.stall_s[i] = self.stall_s.get(i, 0.0) + st - self.stall_t0.pop(i)
            if not p and self.inpit.get(i):
                self.exit_lap[i] = laps[i]
                if i in self.pit_t0 and st - self.pit_t0[i] > 0 and self.stall_s.get(i, 0.0) >= 0:
                    # pit lane loss lasketaan, kun sisään- ja ulosajokierros ovat valmiit
                    cl = self.clean.get(i, [])
                    self.pending[i] = {"lap": self.prev_lc.get(i, laps[i]), "pitroad": round(st - self.pit_t0.pop(i), 1),
                                       "stall": round(self.stall_s.get(i, 0.0), 1), "ref": sum(cl[-3:]) / len(cl[-3:]) if cl else None,
                                       "entry_lap": laps[i]}
            self.inpit[i] = p
            # merkitään kierrokset, joilla auto kävi varikolla (ei mukaan keskiarvoon)
            if laps[i] != self.prev_lc.get(i):
                if i in self.prev_lc:
                    self.pit_laps.setdefault(i, {})[laps[i]] = self.lap_pit.get(i, False)
                    if len(self.pit_laps[i]) > 20:
                        self.pit_laps[i].pop(min(self.pit_laps[i]))
                self.prev_lc[i] = laps[i]
                self.lap_pit[i] = p
            elif p:
                self.lap_pit[i] = True
            if i < len(last) and last[i] and last[i] > 0 and last[i] != self.prev_last.get(i):
                self.prev_last[i] = last[i]
                lt_ = self.laptimes.setdefault(i, {})
                lt_[laps[i]] = last[i]
                if len(lt_) > 30:
                    lt_.pop(min(lt_))
                pd = self.pending.get(i)
                if pd:
                    a, b = lt_.get(pd["entry_lap"]), lt_.get(pd["entry_lap"] + 1)
                    if a is None and pd["entry_lap"] - 1 in lt_ and laps[i] >= pd["entry_lap"] + 1:
                        a, b = lt_.get(pd["entry_lap"] - 1), lt_.get(pd["entry_lap"])
                    if a and b and pd["ref"]:
                        loss = a + b - 2 * pd["ref"] - pd["stall"]
                        self.stops.append({"idx": i, "lap": pd["entry_lap"], "pitroad": pd["pitroad"], "stall": pd["stall"],
                                           "loss": round(loss, 1) if 5 < loss < 200 else None})
                        del self.pending[i]
                    elif laps[i] > pd["entry_lap"] + 2:
                        self.stops.append({"idx": i, "lap": pd["entry_lap"], "pitroad": pd["pitroad"], "stall": pd["stall"], "loss": None})
                        del self.pending[i]
                self.lastlaps.setdefault(i, []).append(round(last[i], 3))
                self.lastlaps[i] = self.lastlaps[i][-10:]
                if not self.pit_laps.get(i, {}).get(laps[i], False) and not p:
                    self.clean.setdefault(i, []).append(round(last[i], 3))
                    self.clean[i] = self.clean[i][-5:]

    def others(self, src, info, team_idx):
        """Muiden luokkien autot: luokka, sijainti radalla, varikolla."""
        drv = (info.get("DriverInfo") or {}).get("Drivers") or []
        cls = src.get("CarIdxClass") or []
        pct = src.get("CarIdxLapDistPct") or []
        onpit = src.get("CarIdxOnPitRoad") or []
        surf = src.get("CarIdxTrackSurface") or []
        tcls = cls[team_idx] if team_idx is not None and team_idx < len(cls) else None
        out = []
        for d in drv:
            i = d.get("CarIdx")
            if i is None or d.get("CarIsPaceCar") or d.get("IsSpectator") or i >= len(pct) or i >= len(cls):
                continue
            if cls[i] == tcls or pct[i] is None or pct[i] < 0:
                continue
            if i < len(surf) and surf[i] is not None and surf[i] < 0:
                continue
            out.append({"cls": d.get("CarClassShortName"), "pct": round(pct[i], 4), "onPit": bool(onpit[i]) if i < len(onpit) else False})
        return out

    def table(self, src, info, team_idx):
        drv = (info.get("DriverInfo") or {}).get("Drivers") or []
        cls = src.get("CarIdxClass") or []
        pos = src.get("CarIdxClassPosition") or []
        opos = src.get("CarIdxPosition") or []
        laps = src.get("CarIdxLapCompleted") or []
        pct = src.get("CarIdxLapDistPct") or []
        best = src.get("CarIdxBestLapTime") or []
        comp = src.get("CarIdxTireCompound") or []
        tires = {}
        for t in (info.get("DriverInfo") or {}).get("DriverTires") or []:
            tires[t.get("TireIndex")] = t.get("TireCompoundType")
        tcls = cls[team_idx] if team_idx is not None and team_idx < len(cls) else None
        rows = []
        for d in drv:
            i = d.get("CarIdx")
            if i is None or d.get("CarIsPaceCar") or d.get("IsSpectator") or i >= len(laps):
                continue
            if tcls is not None and i < len(cls) and cls[i] != tcls:
                continue
            ll = self.lastlaps.get(i, [])
            prog = (laps[i] if laps[i] is not None and laps[i] >= 0 else 0) + (pct[i] if i < len(pct) and pct[i] and pct[i] > 0 else 0)
            rows.append({"idx": i, "num": d.get("CarNumber"), "team": d.get("TeamName") or d.get("UserName"), "driver": d.get("UserName"),
                         "cls": d.get("CarClassShortName"), "pos": pos[i] if i < len(pos) else 0, "opos": opos[i] if i < len(opos) else 0,
                         "laps": laps[i], "prog": round(prog, 4), "last": ll[-1] if ll else None,
                         "avg5": round(sum(ll[-5:]) / len(ll[-5:]), 3) if ll else None,
                         "best": round(best[i], 3) if i < len(best) and best[i] and best[i] > 0 else None,
                         "onPit": bool(self.inpit.get(i)), "pits": self.pits.get(i, 0),
                         "tire": tires.get(comp[i], comp[i]) if i < len(comp) and comp[i] is not None and comp[i] >= 0 else None,
                         "stint": (laps[i] - self.exit_lap[i]) if i in self.exit_lap and laps[i] is not None else None,
                         "team_car": i == team_idx})
        rows.sort(key=lambda r: (r["pos"] if r["pos"] and r["pos"] > 0 else 999, -r["prog"]))
        return rows


class TrackMap:
    """Ratakartta ajavan auton telemetriasta: nopeus × suunta (YawNorth) integroidaan yhden puhtaan kierroksen yli,
    suunta- ja paikkavirhe korjataan sulkemalla kierros. Validoitu IBT:n Lat/Lon-dataa vasten: n. 4 m keskivirhe 10 Hz:llä."""
    N = 1000

    def __init__(self):
        self.buf, self.last_pct, self.yaw_int, self.done = [], None, 0.0, set()

    def step(self, src):
        """Palauttaa valmiin kartan {pts, len} kun puhdas kierros on ajettu, muuten None."""
        p, v, yaw, t = src.get("LapDistPct"), src.get("Speed"), src.get("YawNorth"), src.get("SessionTime")
        if not all(isinstance(x, (int, float)) for x in (p, v, yaw, t)):
            return None
        out = None
        if self.last_pct is not None and self.last_pct > 0.9 and p < 0.1:          # lähtöviiva ylitetty
            out = self.build(self.buf)
            self.buf, self.yaw_int = [], 0.0
        elif self.last_pct is not None and (p < self.last_pct - 0.02 or p - self.last_pct > 0.1):
            self.buf = [None]                                                        # hyppy (reset, tow): kierros hylätään
        if src.get("OnPitRoad", False) or not src.get("IsOnTrack", False):
            self.buf = [None]
        yr = src.get("YawRate")
        if self.buf and self.buf[-1] is not None and isinstance(yr, (int, float)):
            self.yaw_int += yr * (t - self.buf[-1][0])
        self.buf.append((t, p, v, yaw))
        self.last_pct = p
        return out

    def build(self, buf):
        import math
        if not buf or any(b is None for b in buf) or len(buf) < 150:
            return None
        if any(b[0] - a[0] > 0.6 for a, b in zip(buf, buf[1:])) or buf[0][1] > 0.05 or buf[-1][1] < 0.95:
            return None
        # YawNorthin kiertosuunta tarkistetaan YawRatesta, jotta kartta ei peilaudu
        h, prev = [], None
        for _, _, _, y in buf:
            if prev is not None:
                d = (y - prev[1] + math.pi) % (2 * math.pi) - math.pi
                h.append(h[-1] + d)
            else:
                h.append(y)
            prev = (None, y)
        tot = h[-1] - h[0]
        if abs(abs(tot) - 2 * math.pi) > 0.8:
            return None
        sign = -1.0 if self.yaw_int and (self.yaw_int > 0) != (tot > 0) else 1.0
        n = len(buf)
        corr = tot - math.copysign(2 * math.pi, tot)
        x = y = 0.0
        X, Y = [], []
        for k in range(n):
            dt = buf[k][0] - buf[k - 1][0] if k else 0.0
            a = sign * (h[k] - corr * k / (n - 1))
            x += buf[k][2] * math.cos(a) * dt
            y += buf[k][2] * math.sin(a) * dt
            X.append(x); Y.append(y)
        ex, ey = X[-1] - X[0], Y[-1] - Y[0]
        X = [X[k] - ex * k / (n - 1) for k in range(n)]
        Y = [Y[k] - ey * k / (n - 1) for k in range(n)]
        length = sum(buf[k][2] * (buf[k][0] - buf[k - 1][0]) for k in range(1, n))
        P = [b[1] for b in buf]
        def interp(g, arr):
            lo, hi = 0, n - 1
            while hi - lo > 1:
                mid = (lo + hi) // 2
                if P[mid] <= g: lo = mid
                else: hi = mid
            span = P[hi] - P[lo]
            f = (g - P[lo]) / span if span > 0 else 0
            return arr[lo] + (arr[hi] - arr[lo]) * max(0, min(1, f))
        g = [i / self.N for i in range(self.N)]
        gx, gy = [interp(v, X) for v in g], [interp(v, Y) for v in g]
        mnx, mxx, mny, mxy = min(gx), max(gx), min(gy), max(gy)
        sc = 900 / max(mxx - mnx, mxy - mny, 1)
        ox, oy = (1000 - (mxx - mnx) * sc) / 2, (1000 - (mxy - mny) * sc) / 2
        # SVG:n y kasvaa alaspäin
        pts = [[round(ox + (a - mnx) * sc, 1), round(1000 - (oy + (b - mny) * sc), 1)] for a, b in zip(gx, gy)]
        return {"pts": pts, "len": round(length)}


class Drivers:
    """Seuraa tiimiauton kuljettajia: ajoaika ja kierrokset kuskeittain."""
    def __init__(self):
        self.cur, self.since, self.since_lap, self.time, self.laps, self.sn = None, None, None, {}, {}, None

    def step(self, src, info, team_idx, sn):
        if sn != self.sn:
            self.__init__()
            self.sn = sn
        name = None
        for d in (info.get("DriverInfo") or {}).get("Drivers") or []:
            if d.get("CarIdx") == team_idx:
                name = d.get("UserName")
        t = src.get("SessionTime") or 0.0
        laps = src.get("CarIdxLapCompleted") or []
        lap = laps[team_idx] if team_idx is not None and team_idx < len(laps) and laps[team_idx] is not None else 0
        lap = max(0, lap)
        if name != self.cur:
            if self.cur is not None and self.since is not None:
                self.time[self.cur] = self.time.get(self.cur, 0) + (t - self.since)
                self.laps[self.cur] = self.laps.get(self.cur, 0) + (lap - self.since_lap)
            self.cur, self.since, self.since_lap = name, t, lap
        tot = dict(self.time)
        lp = dict(self.laps)
        if self.cur is not None and self.since is not None:
            tot[self.cur] = tot.get(self.cur, 0) + (t - self.since)
            lp[self.cur] = lp.get(self.cur, 0) + (lap - self.since_lap)
        return {"current": self.cur, "stintTime": round(t - self.since, 1) if self.since is not None else None,
                "times": {k: round(v, 1) for k, v in tot.items()}, "laps": lp}


VERSION = "3.10"
TRK = {-1: "NotInWorld", 0: "OffTrack", 1: "InPitStall", 2: "AproachingPits", 3: "OnTrack"}
CAR_FLAG_MASK = 0x003F0000   # black, disqualify, servicible, furled, repair (meatball)


def r3(v):
    return round(v, 3) if isinstance(v, float) else v


def at(arr, i):
    return arr[i] if arr is not None and i < len(arr) else None


class Events:
    """Tapahtumaloki: kirjaa muutokset heti kun ne tapahtuvat (10 kertaa sekunnissa).

    Aika on iRacingin SessionTime (kenttä "st"), joten se pysyy oikeana myös yhteyskatkojen yli.
    """

    def __init__(self, base):
        self.f = open(base + "_events.jsonl", "a", encoding="utf-8")
        self.sn = object()
        self.sub = None
        self.reset()

    def reset(self):
        self.prev = {}        # CarIdx -> edellinen tila
        self.niw = {}         # CarIdx -> (pinta ja varikkotila ennen NotInWorldia, aika)
        self.stall_t = {}     # CarIdx -> ruutuun pysähtymisen aika
        self.pit_t = {}       # CarIdx -> pitlanelle tulon aika
        self.roster = {}
        self.state = self.flags = None
        self.own = None
        self.last_st = None

    def w(self, st, ev, **kw):
        row = {"st": round(st, 3), "sn": self.sn, "ev": ev}
        row.update({k: r3(v) for k, v in kw.items()})
        row["_t"] = round(time.time(), 2)
        self.f.write(json.dumps(row, separators=(",", ":"), ensure_ascii=False, default=str) + "\n")
        self.f.flush()

    def step(self, src, info):
        st = src.get("SessionTime")
        if not isinstance(st, (int, float)):
            return
        wk = info.get("WeekendInfo") or {}
        sn = src.get("SessionNum", 0) or 0
        sub = wk.get("SubSessionID")
        if sn != self.sn or sub != self.sub:
            self.sn, self.sub = sn, sub
            self.reset()
            sess = (info.get("SessionInfo") or {}).get("Sessions") or []
            cur = sess[sn] if 0 <= sn < len(sess) else {}
            drv = info.get("DriverInfo") or {}
            me = drv.get("DriverCarIdx")
            user = next((d.get("UserName") for d in drv.get("Drivers") or [] if d.get("CarIdx") == me), None)
            self.w(st, "session", version=VERSION, type=cur.get("SessionType"), subsession=sub,
                   session_id=wk.get("SessionID"), track=wk.get("TrackDisplayName"), own_idx=me, logger_user=user,
                   spectator=bool(src.get("IsSpectator", False)))
        if self.last_st is not None and st < self.last_st - 5:
            # SessionTime hyppäsi taaksepäin: kisa käynnistettiin uudelleen
            self.w(st, "restart", prev_st=self.last_st)
            roster = self.roster
            self.reset()
            self.roster = roster
        self.last_st = st
        self._roster(st, info)
        ss = src.get("SessionState")
        if ss != self.state:
            self.state = ss
            self.w(st, "state", value=ss)
        fl = int(src.get("SessionFlags", 0) or 0) & 0xFFFF
        if fl != self.flags:
            self.flags = fl
            self.w(st, "flags", value=fl, caution=bool(fl & CAUTION))
        self._cars(src, st)
        self._own(src, st)

    def _roster(self, st, info):
        cur = {}
        for d in (info.get("DriverInfo") or {}).get("Drivers") or []:
            i = d.get("CarIdx")
            if i is None or d.get("CarIsPaceCar") or d.get("IsSpectator"):
                continue
            cur[i] = (d.get("UserName"), d.get("TeamName"), d.get("CarNumber"), d.get("UserID"))
        if not self.roster:
            self.w(st, "roster", cars=[{"car": i, "num": v[2], "team": v[1], "driver": v[0], "uid": v[3]} for i, v in sorted(cur.items())])
        else:
            for i, v in cur.items():
                old = self.roster.get(i)
                if old is None or old[0] != v[0]:
                    self.w(st, "driver", car=i, num=v[2], team=v[1], driver=v[0], uid=v[3], prev=old[0] if old else None)
        self.roster = cur

    def _cars(self, src, st):
        lc_a = src.get("CarIdxLapCompleted") or []
        pct_a = src.get("CarIdxLapDistPct")
        pit_a = src.get("CarIdxOnPitRoad")
        surf_a = src.get("CarIdxTrackSurface")
        fr_a = src.get("CarIdxFastRepairsUsed")
        last_a = src.get("CarIdxLastLapTime")
        pos_a = src.get("CarIdxPosition")
        cpos_a = src.get("CarIdxClassPosition")
        cfl_a = src.get("CarIdxSessionFlags")
        for i in range(len(lc_a)):
            lc, pct, surf = lc_a[i], at(pct_a, i), at(surf_a, i)
            if i not in self.roster:
                continue
            pit = bool(at(pit_a, i))
            fr, last, cfl = at(fr_a, i), at(last_a, i), at(cfl_a, i)
            cur = {"lc": lc, "pct": pct, "st": st, "pit": pit, "surf": surf, "fr": fr, "last": last, "cfl": cfl}
            p = self.prev.get(i)
            self.prev[i] = cur
            if p is None:
                continue
            # maaliviivan ylitys, aika interpoloituna LapDistPct:n avulla
            if isinstance(lc, int) and isinstance(p["lc"], int) and lc > p["lc"] and lc >= 0:
                tx, exact = st, False
                p0 = p["pct"]
                if isinstance(p0, float) and isinstance(pct, float) and 0 <= pct < p0 and lc == p["lc"] + 1:
                    d = (1 - p0) + pct
                    if d > 0:
                        tx, exact = p["st"] + (st - p["st"]) * (1 - p0) / d, True
                self.w(tx, "cross", car=i, lap=lc, pos=at(pos_a, i), cpos=at(cpos_a, i), pit=pit, exact=exact,
                       window=st - p["st"])
            if pit != p["pit"]:
                if pit:
                    self.pit_t[i] = st
                    self.w(st, "pit_in", car=i, lap=lc, pct=pct, surf=TRK.get(surf, surf))
                else:
                    t0 = self.pit_t.pop(i, None)
                    self.w(st, "pit_out", car=i, lap=lc, pct=pct, pitroad_s=(st - t0) if t0 is not None else None)
            if surf != p["surf"]:
                self.w(st, "surf", car=i, lap=lc, pct=pct, frm=TRK.get(p["surf"], p["surf"]), to=TRK.get(surf, surf), pit=pit)
                if surf == -1:
                    self.niw[i] = (p["surf"], p["pit"], st)
                elif p["surf"] == -1:
                    before = self.niw.pop(i, None)
                    if surf == 1 and before is not None and not before[1] and before[0] in (0, 2, 3):
                        # hävisi radalta ja ilmestyi suoraan ruutuun ilman pitlanelle ajoa = hinaus
                        self.w(st, "tow", car=i, lap=lc, from_surf=TRK.get(before[0], before[0]), niw_s=st - before[2])
                if surf == 1:
                    self.stall_t[i] = st
                    self.w(st, "stall_in", car=i, lap=lc)
                elif p["surf"] == 1:
                    t0 = self.stall_t.pop(i, None)
                    self.w(st, "stall_out", car=i, lap=lc, stall_s=(st - t0) if t0 is not None else None)
            if isinstance(fr, int) and isinstance(p["fr"], int) and fr > p["fr"]:
                self.w(st, "fast_repair", car=i, lap=lc, used=fr)
            if isinstance(last, float) and last > 0 and last != p["last"]:
                self.w(st, "lap_time", car=i, lap=lc, t=last)
            if isinstance(cfl, int) and isinstance(p["cfl"], int) and (cfl ^ p["cfl"]) & CAR_FLAG_MASK:
                self.w(st, "car_flags", car=i, lap=lc, value=cfl & CAR_FLAG_MASK)

    def _own(self, src, st):
        """Oman auton pitin erittely: tankkaus, renkaat, pakollinen ja vapaaehtoinen korjaus."""
        stall = bool(src.get("PlayerCarInPitStall", False))
        fuel = src.get("FuelLevel")
        rep = src.get("PitRepairLeft") or 0.0
        opt = src.get("PitOptRepairLeft") or 0.0
        active = bool(src.get("PitstopActive", False))
        bits = int(src.get("PitSvFlags", 0) or 0)
        lap = src.get("LapCompleted")
        o = self.own
        if stall and o is None:
            self.own = o = {"t0": st, "last": st, "fuel0": fuel, "fuel1": fuel, "lastfuel": fuel, "rep_max": rep, "opt_max": opt,
                            "active_s": 0.0, "fuel_s": 0.0, "tyre_end": None, "fuel_end": None, "rep_s": 0.0, "opt_s": 0.0, "tyres": 0,
                            "fr0": src.get("FastRepairUsed"), "lap": lap, "first_active": None, "last_active": None}
            self.w(st, "own_stall_in", lap=lap, fuel=fuel, repair_left=rep, opt_repair_left=opt, sv_flags=bits)
            return
        if o is None:
            return
        if stall:
            dt = max(0.0, min(1.0, st - o["last"]))
            o["last"] = st
            o["rep_max"], o["opt_max"] = max(o["rep_max"], rep), max(o["opt_max"], opt)
            if active:
                o["active_s"] += dt
                o["first_active"] = o["first_active"] if o["first_active"] is not None else st
                o["last_active"] = st
                if bits & 0x0F:
                    o["tyre_end"] = st
                    o["tyres"] |= bits & 0x0F
            if isinstance(fuel, float) and isinstance(o["lastfuel"], float) and fuel > o["lastfuel"] + 0.0005:
                o["fuel_s"] += dt
                o["fuel_end"] = st
            if isinstance(fuel, float):
                o["fuel1"] = max(o["fuel1"] or 0.0, fuel)
                o["lastfuel"] = fuel
            if rep > 0:
                o["rep_s"] += dt
            elif opt > 0:
                o["opt_s"] += dt
            return
        fr1 = src.get("FastRepairUsed")
        fa = o["first_active"]
        added = (o["fuel1"] - o["fuel0"]) if isinstance(o["fuel1"], float) and isinstance(o["fuel0"], float) else None
        self.w(st, "own_pit", lap=o["lap"], stall_s=st - o["t0"], service_active_s=o["active_s"],
               wait_before_service_s=(o["first_active"] - o["t0"]) if o["first_active"] is not None else None,
               fuel_added=added, fuel_s=o["fuel_s"],
               fuel_done_s=(o["fuel_end"] - fa) if fa is not None and o["fuel_end"] is not None else None,
               tyres_done_s=(o["tyre_end"] - fa) if fa is not None and o["tyre_end"] is not None else None,
               tyres=[c for k, c in enumerate(CORNERS) if o["tyres"] & (1 << k)],
               repair_s=o["rep_max"], repair_counted_s=o["rep_s"], opt_repair_s=o["opt_max"], opt_repair_counted_s=o["opt_s"],
               fast_repair=bool(isinstance(fr1, int) and isinstance(o["fr0"], int) and fr1 > o["fr0"]),
               sv_status=src.get("PlayerCarPitSvStatus"))
        self.own = None


class Logger:
    def __init__(self):
        os.makedirs(os.path.join(HERE, "lokit"), exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M")
        self.base = os.path.join(HERE, "lokit", f"iracing_{stamp}")
        self.f = open(self.base + ".jsonl", "a", encoding="utf-8")
        self.last = 0
        self.info_upd = None
        self.info_n = 0
        self.events = Events(self.base)
        log(f"Loki: {self.base}.jsonl (+ _events.jsonl)")

    def step(self, src, info):
        try:
            self.events.step(src, info)
        except Exception as e:
            log(f"Tapahtumalokin virhe: {e}")
        now = time.time()
        if now - self.last < 1.0:
            return
        self.last = now
        upd = getattr(getattr(src, "ir", None), "_header", None)
        upd = upd.session_info_update if upd is not None else id(info)
        if upd != self.info_upd:
            self.info_upd = upd
            self.info_n += 1
            with open(f"{self.base}_session_{self.info_n:03d}.json", "w", encoding="utf-8") as g:
                json.dump(info, g, ensure_ascii=False, default=str)
        row = {"_t": round(now, 2)}
        for k in PLAYER + CARIDX:
            v = src.get(k)
            if isinstance(v, float):
                v = round(v, 4)
            elif isinstance(v, (list, tuple)):
                v = [round(x, 4) if isinstance(x, float) else x for x in v]
            row[k] = v
        self.f.write(json.dumps(row, separators=(",", ":"), default=str) + "\n")
        self.f.flush()


def build_payload(src, tr, seq, field=None, logger=None, pusher=None):
    if not src.ok():
        return {"seq": seq, "connected": False, "src": src.name}
    src.freeze()
    info, wear = tr.step(src)
    wk = info.get("WeekendInfo") or {}
    opts = wk.get("WeekendOptions") or {}
    drv = info.get("DriverInfo") or {}
    sess = (info.get("SessionInfo") or {}).get("Sessions") or []
    sn = src.get("SessionNum", 0) or 0
    cur = sess[sn] if 0 <= sn < len(sess) else (sess[-1] if sess else {})
    idx = drv.get("DriverCarIdx")
    car = ""
    for d in drv.get("Drivers") or []:
        if d.get("CarIdx") == idx:
            car = d.get("CarScreenName") or ""
    fmax = num(drv.get("DriverCarFuelMaxLtr"))
    fpct = num(drv.get("DriverCarMaxFuelPct")) or 1.0
    tank = round(fmax * fpct, 2) if fmax else None
    race_s = num(cur.get("SessionTime"))
    avg_lap, avg_fuel, n_avg = tr.averages()
    remain = src.get("SessionTimeRemain")
    if isinstance(remain, (int, float)) and (remain < 0 or remain >= 604000):
        remain = None
    laps_ex = src.get("SessionLapsRemainEx")
    if not isinstance(laps_ex, int) or laps_ex >= 32767:
        laps_ex = None
    fl = src.get("FuelLevel")
    fld, oth, drvs = [], [], None
    if field is not None:
        if getattr(field, "sn", None) != sn:
            field.reset()
            field.sn = sn
        field.step(src)
        fld = field.table(src, info, idx)
        oth = field.others(src, info, idx)
        if not hasattr(field, "drivers"):
            field.drivers = Drivers()
        drvs = field.drivers.step(src, info, idx, sn)
    if logger is not None:
        logger.step(src, info)
    if pusher is not None and field is not None:
        try:
            pusher.step(src, info, tr, field, sn)
        except Exception as e:
            log(f"Pitwall-datan koonti epäonnistui: {e}"); __import__("traceback").print_exc() if os.environ.get("SORSA_DEBUG") else None
    out = {
        "weather": {"wet": src.get("TrackWetness"), "declaredWet": bool(src.get("WeatherDeclaredWet", False)),
                    "rain": round(src.get("Precipitation", 0) or 0, 3), "air": round(src.get("AirTemp", 0) or 0, 1),
                    "track": round(src.get("TrackTempCrew", 0) or 0, 1)},
        "field": fld, "others": oth, "teamDrivers": drvs, "teamIdx": idx, "camIdx": src.get("CamCarIdx"), "spectator": bool(src.get("IsSpectator", False)),
        "onTrack": bool(src.get("IsOnTrack", False)),
        "seq": seq, "connected": True, "src": src.name,
        "track": wk.get("TrackDisplayName"), "car": car, "sessionType": cur.get("SessionType"),
        "tank": tank, "raceMin": round(race_s / 60, 1) if race_s and race_s < 1e6 else None,
        "cautions": yesno(opts.get("CourseCautions")), "incLimit": yesno(opts.get("IncidentLimit")),
        "timeRemain": round(remain, 1) if isinstance(remain, (int, float)) else None, "lapsRemainEx": laps_ex,
        "fuel": round(fl, 2) if isinstance(fl, (int, float)) else None,
        "lap": src.get("Lap"), "lapDone": src.get("LapCompleted"), "lapPct": round(src.get("LapDistPct", 0) or 0, 4),
        "onPit": bool(src.get("OnPitRoad", False)), "inStall": bool(src.get("PlayerCarInPitStall", False)),
        "caution": bool(int(src.get("SessionFlags", 0) or 0) & CAUTION),
        "inc": src.get("PlayerCarTeamIncidentCount"),
        "avgLap": avg_lap, "avgFuel": avg_fuel, "nAvg": n_avg,
        "laps": tr.laps[-40:], "wear": wear, "wearReadings": tr.wear_readings,
        "tireAge": (src.get("LapCompleted", 0) or 0) - tr.tire_age_start,
        "tireAges": {c: (src.get("LapCompleted", 0) or 0) - tr.corner_start[c] for c in CORNERS},
        "cornerReadings": tr.corner_readings,
    }
    # Sorsa Planner verkossa: ajavan koneen koko live-data kisan p-osaan 5 s välein
    # 10 s välein ja vain viimeiset kierrokset: jokainen avoin Planner lataa tämän, joten pidetään pienenä (Firebasen siirtokiintiö)
    if pusher is not None and src.get("IsOnTrack", False) and not src.get("IsSpectator", False) and pusher.due("live", 10):
        cn = next((str(d.get("CarNumber")) for d in drv.get("Drivers") or [] if d.get("CarIdx") == idx), None)
        if cn:
            pusher.put(f"live/{cn}", {**out, "laps": (out.get("laps") or [])[-10:], "ts": time.time()})
    return out



def class_of(rules, num, iracing_cls):
    """Luokka kisan säännöistä (Pitwallin Asetukset): numerovälit tai iRacingin oma luokka. Ei kovakoodattuja luokkia."""
    c = (rules or {}).get("classes") or {}
    if c.get("source") == "numbers":
        try:
            n = int(num)
        except (TypeError, ValueError):
            n = None
        for x in c.get("list") or []:
            try:
                if n is not None and int(x.get("from")) <= n <= int(x.get("to")):
                    return x.get("name")
            except (TypeError, ValueError):
                continue
    return iracing_cls


KEY_RE = __import__("re").compile(r"^[a-z0-9-]{3,40}-[a-z0-9]{10}$")


def key_from(text):
    """Kisan avain linkistä tai pelkkänä avaimena."""
    t = str(text or "").strip()
    m = __import__("re").search(r"k=([a-z0-9-]+)", t)
    k = m.group(1) if m else t
    return k if KEY_RE.match(k) else ""


def event_name(key):
    """Kisan nimi Firebasesta; None jos kisaa ei ole tai avain on väärä."""
    import urllib.request
    try:
        with urllib.request.urlopen(f"{DB_URL}/e/{key}/d/config.json", timeout=8) as r:
            cfg = json.loads(r.read() or b"null")
        return (cfg or {}).get("name") or "nimetön kisa" if cfg else None
    except Exception:
        return None


def save_config(cfg):
    try:
        out = {k: v for k, v in cfg.items() if k != "key"}
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=2)
    except OSError as e:
        log(f"Asetusten tallennus ei onnistunut: {e}")


def ask_key():
    while True:
        try:
            t = input(" Liitä kisan linkki tai avain (tyhjä = ilman Pitwallia): ").strip()
        except EOFError:
            return ""
        if not t:
            return ""
        k = key_from(t)
        if not k:
            print(" Linkistä ei löytynyt kisan avainta. Kopioi linkki Pitwallin Jaa kisa -ikkunasta.")
            continue
        name = event_name(k)
        if name is None:
            print(" Kisaa ei löytynyt tällä avaimella, tai verkkoyhteys puuttuu. Yritä uudelleen.")
            continue
        print(f" Kisa löytyi: {name}")
        return k


def choose_event(cfg):
    """Ensimmäisellä käynnistyksellä kysytään kisa. Myöhemmin Enter 5 s sisällä vaihtaa kisan."""
    if not sys.stdin or not sys.stdin.isatty():
        return cfg
    key = cfg.get("key")
    if key:
        name = event_name(key)
        print(f" Kisa: {name or 'ei löytynyt (' + key + ')'}")
        print(" Paina Enter 5 sekunnin sisällä vaihtaaksesi kisan.", flush=True)
        change = name is None
        if not change:
            try:
                import msvcrt
                end = time.time() + 5
                while time.time() < end:
                    if msvcrt.kbhit() and msvcrt.getwch() in ("\r", "\n"):
                        change = True
                        break
                    time.sleep(0.05)
            except ImportError:
                pass
        if not change:
            return cfg
    new = ask_key()
    cfg["avain"] = new
    cfg["key"] = new
    cfg.pop("pitwall_avain", None)
    save_config(cfg)
    return cfg


def load_config():
    cfg = {"avain": "", "lahetys": True, "kentta_vali_s": 10, "kartta_vali_s": 2}
    try:
        with open(CONFIG_FILE, encoding="utf-8") as f:
            cfg.update(json.load(f))
    except FileNotFoundError:
        try:
            with open(CONFIG_FILE, "w", encoding="utf-8") as f:
                json.dump(cfg, f, ensure_ascii=False, indent=2)
        except OSError:
            pass
    except Exception as e:
        log(f"Asetustiedosto virheellinen ({e}), Pitwall-lähetys pois päältä.")
    cfg["key"] = key_from(cfg.get("avain"))          # koko linkin voi liittää; vanha pitwall_avain ei enää kelpaa
    return cfg


# ---------------------------------------------------------------- osuusajat (v2.0)
# Osuusrajat metreinä radan alusta. Jokainen osuus alkaa suoran huippunopeudesta ja päättyy seuraavan
# jarrutuksen alkuun. Muille radoille rajat tunnistetaan ajavan auton ensimmäisestä puhtaasta kierroksesta.
SECTOR_PRESETS = {
    166: [106, 418, 990, 1892, 2140, 2278, 2576, 2758, 3124],                                 # Okayama Full Course
    # Nürburgring Combined, Gesamtstrecke 24h (RT24h): 12 osuutta noin 2 km välein, rajat nopeushuippujen kohdalla (IBT 25.12.2025)
    252: [1771, 3849, 5413, 7678, 10117, 12003, 14940, 16856, 18506, 20545, 24193],
}


def _median(a):
    a = sorted(a)
    n = len(a)
    return None if not n else (a[n // 2] if n % 2 else (a[n // 2 - 1] + a[n // 2]) / 2)


def detect_sectors(samples, tl):
    """Osuusrajat yhden kierroksen nopeuskäyrästä: rajat ovat huippunopeudet jarrutusten välissä.
    samples = [(pct, km/h)], tl = radan pituus metreinä. Palauttaa rajat metreinä tai None."""
    pts = sorted(samples)
    if len(pts) < 200 or not tl:
        return None
    n = len(pts)
    v = [p[1] for p in pts]
    sm = [sum(v[(i + k) % n] for k in range(-3, 4)) / 7 for i in range(n)]
    win = max(3, int(n * 120 / tl))                       # ±120 m
    mins = []
    for i in range(n):
        seg = [sm[(i + k) % n] for k in range(-win, win + 1)]
        if sm[i] == min(seg) and max(seg) - sm[i] > 8:
            if not mins or i - mins[-1] > win:
                mins.append(i)
    if len(mins) < 3:
        return None
    b = []
    for a, c in zip(mins, mins[1:] + [mins[0] + n]):
        j = max(range(a, c), key=lambda k: sm[k % n]) % n
        b.append(round(pts[j][0] * tl))
    return sorted(b)


class Sectors:
    """Osuus- ja kierrosajat jokaiselle autolle kenttädatasta (CarIdxLapDistPct, 10 Hz) sekä ajavan auton
    understeer-suhde. Tarkkuus noin 0,005 s (testattu IBT:tä vastaan)."""

    def __init__(self):
        self.reset(None, None)

    def reset(self, tid, tl):
        self.tid, self.tl = tid, tl
        self.bm = SECTOR_PRESETS.get(tid)                 # rajat metreinä
        self.src = "preset" if self.bm else None
        self.prev, self.cross, self.pit, self.traf, self.ticks = {}, {}, {}, {}, {}
        self.lastn, self.pending, self.out, self.carry = {}, [], [], {}
        self.own, self.ownu = [], []
        self.fetched = 0

    def bounds(self):
        return [m / self.tl for m in self.bm] if self.bm and self.tl else None

    def set_bounds(self, bm, src):
        if not self.bm and bm and len(bm) >= 3:
            self.bm, self.src = sorted(bm), src
            self.cross = {}                               # kesken oleva kierros ilman osuuksia
            log(f"Osuusrajat käytössä ({src}): {len(bm)} osuutta.")

    def step(self, src, drivers, me, driving):
        t1 = src.get("SessionTime")
        pct = src.get("CarIdxLapDistPct") or []
        onpit = src.get("CarIdxOnPitRoad") or []
        done = src.get("CarIdxLapCompleted") or []
        if not isinstance(t1, (int, float)):
            return
        b = self.bounds()
        marks = [0.0] + (b or [])
        names = {d.get("CarIdx"): d for d in drivers}
        live = [(i, p) for i, p in enumerate(pct) if i in names and isinstance(p, (int, float)) and p >= 0]
        tlm = self.tl or 0
        for i, p1 in live:
            if i < len(onpit) and onpit[i]:
                self.pit[i] = True
            if tlm:                                        # liikenne: toinen auto alle 30 m edellä
                self.ticks[i] = self.ticks.get(i, 0) + 1
                if any(0 < ((q - p1) % 1.0) * tlm < 30 for j, q in live if j != i):
                    self.traf[i] = self.traf.get(i, 0) + 1
            pv = self.prev.get(i)
            self.prev[i] = (p1, t1)
            if pv is None:
                continue
            p0, t0 = pv
            if t1 - t0 > 3 or t1 <= t0:
                self.cross.pop(i, None)
                continue
            p1u = p1 + 1 if p1 - p0 < -0.5 else p1
            if p1u < p0 or p1u - p0 > 0.5:                 # hinaus tai hyppy
                self.cross.pop(i, None)
                continue
            for j, x in enumerate(marks):
                for xx in (x, x + 1):
                    if p0 < xx <= p1u:
                        tc = t0 + (xx - p0) / (p1u - p0) * (t1 - t0)
                        if j == 0:
                            self._lap(i, tc, names[i], len(marks) - 1, bool(i < len(onpit) and onpit[i]))
                        self.cross.setdefault(i, {})[j] = tc
        if driving and me is not None and me < len(pct):
            v = src.get("Speed")
            if isinstance(v, (int, float)) and isinstance(pct[me], (int, float)) and pct[me] >= 0:
                self.own.append((pct[me], v, src.get("SteeringWheelAngle") or 0, src.get("YawRate") or 0))
        now = time.time()
        keep = []
        for rec in self.pending:                           # LapCompleted päivittyy hetken viiveellä
            if now - rec["_ts"] < 0.6:
                keep.append(rec)
                continue
            i = rec.pop("_i")
            rec.pop("_ts")
            n = done[i] if i < len(done) and isinstance(done[i], int) and done[i] > 0 else (self.lastn.get(i, 0) + 1)
            if n <= self.lastn.get(i, 0):
                n = self.lastn.get(i, 0) + 1
            self.lastn[i] = rec["n"] = n
            self.out.append((str(names[i].get("CarNumber")) if i in names else None, rec, i == me))
        self.pending = keep

    def _lap(self, i, tc, drv, nb, pit_now):
        cr = self.cross.get(i, {})
        t0 = cr.get(0)
        self.cross[i] = {}
        pit, tr, tk = self.pit.pop(i, False) or self.carry.pop(i, False), self.traf.pop(i, 0), self.ticks.pop(i, 0)
        self.carry[i] = pit_now          # varikkosuoralla ylitetty maaliviiva: myös ulostulokierros on pittikierros
        if t0 is None:
            return
        lt = tc - t0
        if not 20 < lt < 3600:
            return
        seg = None
        if nb and all(j in cr for j in range(1, nb + 1)):
            seg = [round(cr[k + 2] - cr[k + 1], 3) for k in range(nb - 1)] + [round(tc - cr[nb] + cr[1] - t0, 3)]
            if any(x <= 0 for x in seg):
                seg = None
        rec = {"_i": i, "_ts": time.time(), "te": round(tc, 2), "lt": round(lt, 3), "s": seg, "pit": bool(pit),
               "tr": round(tr / tk, 2) if tk else 0, "d": drv.get("UserName")}
        self.pending.append(rec)

    def own_lap(self, clean):
        """Ajavan auton kierroksen understeer-suhde ja tarvittaessa osuusrajojen tunnistus."""
        smp, self.own = self.own, []
        if not smp or not self.tl:
            return None
        if not self.bm and clean:
            bm = detect_sectors([(p, v * 3.6) for p, v, _, _ in smp], self.tl)
            if bm:
                self.set_bounds(bm, "auto")
        b = self.bounds()
        if not b:
            return None
        w = 40 / self.tl
        meds = []
        edges = b + [b[0] + 1]
        for a, c in zip(edges, edges[1:]):
            inside = [x for x in smp if a <= x[0] < c or a <= x[0] + 1 < c]
            if len(inside) < 5:
                continue
            pm = min(inside, key=lambda x: x[1])[0]
            near = [x for x in smp if min(abs(x[0] - pm), 1 - abs(x[0] - pm)) < w and x[1] > 5]
            r = [abs(st) / max(abs(yw) / x, 1e-3) for _, x, st, yw in near if abs(yw) > 0.02]
            if len(r) >= 3:
                meds.append(_median(r))
        return round(_median(meds), 2) if len(meds) >= 3 else None


class Pusher:
    """Lähettää datan Sorsa Pitwalliin (Firebase). Oma auto 2 s, kenttä 5 s, sessio 10 s välein."""

    def __init__(self, key, field_s=10, pos_s=2):
        self.base = f"{DB_URL}/e/{key}/d"       # Pitwallin data
        self.sbase = f"{DB_URL}/e/{key}/s"      # osuusajat (Coach), erillään jotta Pitwall ei lataa niitä
        self.pbase = f"{DB_URL}/e/{key}/p"      # ajavan auton koko live-data Sorsa Plannerille
        self.rules, self.machine = {}, (os.environ.get("COMPUTERNAME") or __import__("socket").gethostname() or "kone")[:40]
        self.field_s, self.pos_s = max(3, float(field_s)), max(1, float(pos_s))
        self.q, self.lock, self.last = {}, threading.Lock(), {}
        self.ok, self.fail = 0, 0
        self.stall, self.stint, self.pit_entries = False, None, {}     # oman auton pittihistoria
        self.sent_lap = None                     # oman auton kierrokset kuskitilastoihin
        self.sess = None                         # uusi sessio tyhjentää oman auton historian
        self.fuph = None                         # tasoitettu FuelUsePerHour ennen ensimmäisiä kierroksia
        self.sec, self.secsess = Sectors(), None  # osuusajat kaikille autoille (Sorsa Coach)
        self.cache, self.bgq = {}, __import__("queue").Queue()   # Firebase-haut taustalla: lukusilmukka ei koskaan odota verkkoa
        self.leader = True                        # kirjoittaako tämä Bridge kentän (vain yksi kerrallaan)
        threading.Thread(target=self.loop, daemon=True).start()
        threading.Thread(target=self.bg_loop, daemon=True).start()

    def bg(self, fn):
        """Aja verkkoa odottava työ taustasäikeessä."""
        self.bgq.put(fn)

    def bg_loop(self):
        while True:
            fn = self.bgq.get()
            try:
                fn()
            except Exception as e:
                log(f"Taustatyö epäonnistui: {e}")

    def fetch(self, path, every):
        """Viimeisin taustalla haettu arvo; uusi haku käynnistyy every sekunnin välein. Ei odota."""
        if self.due("f:" + path, every):
            self.bg(lambda p=path: self.cache.__setitem__(p, self.get(p)))
        return self.cache.get(path)

    def elect(self, now):
        """Vain yksi Bridge kirjoittaa kentän, paikat, pysähdykset, osuusajat ja session: ajava kone ensin,
        sitten koneen nimen mukaan. Jos johtaja hiljenee 30 s, seuraava jatkaa. Vanhat Bridget kirjoittavat aina."""
        br = self.fetch("bridges", 10)
        if not isinstance(br, dict):
            self.leader = True
            return
        me = "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in self.machine)
        live = [(not b.get("driving"), k) for k, b in br.items() if isinstance(b, dict) and b.get("elect") and now - (b.get("ts") or 0) < 30]
        self.leader = not live or min(live)[1] == me or me not in [k for _, k in live]

    def due(self, name, every):
        now = time.time()
        if now - self.last.get(name, 0) >= every:
            self.last[name] = now
            return True
        return False

    PUBLIC = ("field", "session", "temps", "pos", "trackmap")   # järjestäjän julkiseen näyttöön kopioitava ajanotto

    def put(self, path, data):
        with self.lock:
            self.q[path] = data       # uusin korvaa vanhan, jos verkko on hidas
            pub = getattr(self, "pub", None)
            if pub and path.split("/")[0] in self.PUBLIC:
                self.q["pub:" + path] = data   # vain ajanotto, ei tiimin bensaa, renkaita, suunnitelmia eikä viestejä

    SPLIT = ("sec", "secu", "secsess", "secmeta", "track")

    def track_map(self, src, wk):
        """Ratakartta Pitwalliin, jos kisan tietokannassa ei vielä ole karttaa tälle radalle."""
        tid = wk.get("TrackID")
        if tid is None:
            return
        if getattr(self, "tm_tid", None) != tid:
            self.tm_tid, self.tm, self.tm_need, self.tm_ready = tid, TrackMap(), None, None
            self.bg(lambda: setattr(self, "tm_need", self.get(f"trackmap/{tid}/len") is None))
        if self.tm_need is False:
            return
        m = self.tm.step(src) if self.tm_ready is None else None
        if m:
            self.tm_ready = m
        if self.tm_ready and self.tm_need:
            m = self.tm_ready
            self.put(f"trackmap/{tid}", {**m, "tid": tid, "name": wk.get("TrackDisplayName"), "v": VERSION, "ts": time.time()})
            self.tm_need = False
            log(f"Ratakartta tallennettu Pitwalliin ({wk.get('TrackDisplayName')}, {m['len']} m).")

    def new_session(self, num0, sess, known):
        mark = {"sub": sess[0], "sn": sess[1]}
        old = self.get(f"carsess/{num0}")
        if isinstance(old, dict) and old.get("sub") == mark["sub"] and old.get("sn") == mark["sn"]:
            return                                    # sama sessio: Bridge vain käynnistettiin uudelleen
        if known or isinstance(old, dict):
            # kuskinvaihdot talteen session mukaan, jotta Sorsa Coach tietää Practicen kuskit myöhemmin
            prev = self.get(f"drivers/{num0}")
            if prev and isinstance(old, dict):
                self.put(f"drivershist/{old.get('sn')}/{num0}", prev)
            # harjoituksen/aika-ajon pitit, kierrokset ja kuskinvaihdot eivät sekoitu kisaan
            for path in (f"pits/{num0}", f"laps/{num0}", f"drivers/{num0}", f"events/{num0}", f"fb/{num0}", "stops"):
                self.put(path, None)
            log("Uusi sessio: oman auton pittihistoria, kierrokset ja kuskinvaihdot nollattiin Pitwallissa.")
        self.put(f"carsess/{num0}", mark)

    def swap_mode(self):
        m = (self.rules or {}).get("swapMode")
        return m if m in ("auto", "manual") else ("auto" if getattr(self, "etype", "lan") == "online" else "manual")

    def auto_swaps(self, src, drivers, sn):
        """Online-kisa: tiimiauton kuljettajanimi vaihtuu iRacingissa, kun kuski vaihtuu. Kirjataan drivers/{auto}/swaps.
        Mikä tahansa tiimin Bridge (kuski tai katsoja) voi kirjata; sama vaihto ei tallennu kahdesti."""
        if self.swap_mode() != "auto" or not getattr(self, "team", None):
            return
        if getattr(self, "sw_sn", None) != sn:
            self.sw_sn, self.sw_seen = sn, {}
        laps = src.get("CarIdxLapCompleted") or []
        for d in drivers:
            num, name, i = str(d.get("CarNumber")), d.get("UserName"), d.get("CarIdx")
            if num not in self.team or not name or self.sw_seen.get(num) == name:
                continue
            lap = laps[i] if i is not None and i < len(laps) and isinstance(laps[i], int) and laps[i] > 0 else 0
            self.sw_seen[num] = name
            self.bg(lambda num=num, name=name, lap=lap: self.record_swap(num, name, lap))

    def record_swap(self, num, name, lap):
        sw = self.get(f"drivers/{num}/swaps")
        sw = sw if isinstance(sw, list) else [x for x in (sw or {}).values()] if isinstance(sw, dict) else []
        sw = sorted([x for x in sw if isinstance(x, dict)], key=lambda x: x.get("lap", 0))
        if not sw or sw[-1].get("name") != name:
            sw.append({"lap": lap if sw else 0, "name": name, "ts": int(time.time() * 1000), "auto": True})
            self.put(f"drivers/{num}/swaps", sw)
            log(f"Kuskinvaihto #{num}: {name} (kierros {lap})")

    def url(self, path):
        if path.startswith("pub:"):                  # järjestäjän julkinen kisa (eri avain)
            return f"{DB_URL}/e/{self.pub}/d/{path[4:]}.json"
        if path.startswith("live/"):                 # Sorsa Plannerin live-data: p/{auto}
            return f"{self.pbase}/{path[5:]}.json"
        return f"{self.sbase if path.split('/')[0] in self.SPLIT else self.base}/{path}.json"

    def get(self, path):
        import urllib.request
        try:
            with urllib.request.urlopen(self.url(path), timeout=8) as r:
                return json.loads(r.read() or b"null")
        except Exception:
            return None

    def sectors(self, src, info, sn, drivers):
        """Osuusajat session mukaan: sec/{sessio}/{numero}/l{kierros} kaikille autoille ja
        secu/{sessio}/{numero}/l{kierros} ajavan auton understeer. Practice ja Qualify säilyvät kuskivertailua varten;
        tyhjennys vain, kun alkaa kokonaan uusi tapahtuma (SubSessionID)."""
        wk = info.get("WeekendInfo") or {}
        sess = (wk.get("SubSessionID"), wk.get("SessionID"), sn)
        tid, tl = wk.get("TrackID"), num(wk.get("TrackLength"))
        if sess != self.secsess:
            self.secsess = sess
            self.sec.reset(tid, tl * 1000 if tl else None)
            meta = {"sub": wk.get("SubSessionID"), "sid": wk.get("SessionID")}

            def clear_if_new(meta=meta):
                if self.get("secmeta") != meta:   # uusi tapahtuma: tyhjennä vain kerran, myöhemmin käynnistyvä Bridge ei poista dataa
                    self.put("sec", None)
                    self.put("secu", None)
                    self.put("secsess", None)
                    self.put("secmeta", meta)
            self.bg(clear_if_new)
            ses = (info.get("SessionInfo") or {}).get("Sessions") or []
            cur = ses[sn] if 0 <= sn < len(ses) else {}
            self.put(f"secsess/{sn}", {"type": cur.get("SessionType"), "name": cur.get("SessionName")})
            if self.sec.bm:
                self.put(f"track/{tid}", {"b": self.sec.bm, "src": "preset", "tl": self.sec.tl})
        s = self.sec
        if not s.bm:                                         # toinen Bridge on ehkä jo tunnistanut rajat
            got = self.fetch(f"track/{tid}", 30)
            if isinstance(got, dict) and got.get("b"):
                s.set_bounds(got["b"], "jaettu")
        me = (info.get("DriverInfo") or {}).get("DriverCarIdx")
        driving = bool(src.get("IsOnTrack", False)) and not src.get("IsSpectator", False)
        had = s.bm
        s.step(src, drivers, me, driving)
        for carnum, rec, own in s.out:
            if not carnum:
                continue
            if self.leader or own:
                self.put(f"sec/{sn}/{carnum}/l{rec['n']}", rec)
            if own and driving:
                u = s.own_lap(clean=not rec["pit"] and rec["tr"] < 0.1)
                if u:
                    self.put(f"secu/{sn}/{carnum}/l{rec['n']}", u)
        s.out = []
        if s.bm and not had and s.src == "auto":
            self.put(f"track/{tid}", {"b": s.bm, "src": "auto", "tl": s.tl})

    def loop(self):
        import urllib.request
        while True:
            with self.lock:
                items, self.q = list(self.q.items()), {}
            failed = False
            for k, (path, data) in enumerate(items):
                try:
                    req = urllib.request.Request(self.url(path), data=json.dumps(data, default=str).encode(),
                                                 method="PUT", headers={"Content-Type": "application/json"})
                    urllib.request.urlopen(req, timeout=8).read()
                    if self.fail:
                        log(f"Pitwall-yhteys palasi. Jonossa olleet tiedot lähetetty.")
                    self.ok, self.fail = self.ok + 1, 0
                except Exception as e:
                    self.fail += 1
                    if self.fail in (1, 10) or self.fail % 100 == 0:
                        log(f"Pitwall-lähetys epäonnistui ({e}). Tiedot odottavat jonossa ja lähtevät, kun yhteys palaa.")
                    # epäonnistunut ja lähettämättömät takaisin jonoon, ellei samaan polkuun ole jo tullut uudempaa arvoa
                    with self.lock:
                        for p_, d_ in items[k:]:
                            self.q.setdefault(p_, d_)
                    failed = True
                    break
            time.sleep(3 if failed else 0.5)

    def pit_history(self, src, tr, drivers, me, now):
        """Kirjaa jokaisesta omasta pitistä kuluman, renkaat, bensan ja stintin olosuhteet."""
        lc = max(0, src.get("LapCompleted", 0) or 0)   # lähtöruudussa iRacing antaa -1
        stall = bool(src.get("PlayerCarInPitStall", False))
        fuel = src.get("FuelLevel")
        if self.stint is None:
            self.stint = {"start": lc, "tt": [], "air": [], "fuel_in": None, "cs": None, "nread": len(tr.corner_readings)}
        s = self.stint
        if not stall and self.due("stintsample", 10):
            s["tt"].append(src.get("TrackTempCrew") or 0)
            s["air"].append(src.get("AirTemp") or 0)
        if stall and not self.stall:
            s["fuel_in"], s["cs"] = fuel, dict(tr.corner_start)
        if self.stall and not stall:
            num = next((str(d.get("CarNumber")) for d in drivers if d.get("CarIdx") == me), None)
            rd = tr.corner_readings[-1] if len(tr.corner_readings) > s["nread"] else None
            laps = [l["t"] for l in tr.laps if l["valid"] and s["start"] < l["n"] <= lc]
            changed = [c for c in CORNERS if s["cs"] and tr.corner_start[c] != s["cs"].get(c) and tr.corner_start[c] >= lc - 1]   # jälkikorjaus (edellinen pitti) ei ole tämän pitin vaihto
            entry = {"ts": now, "lap": lc, "stintStart": s["start"], "stintLaps": lc - s["start"],
                     "wear": rd["w"] if rd else None, "age": rd["age"] if rd else None, "changed": changed,
                     "fuelAdded": round(fuel - s["fuel_in"], 2) if isinstance(fuel, (int, float)) and isinstance(s["fuel_in"], (int, float)) else None,
                     "avgLap": round(sorted(laps)[len(laps) // 2], 3) if laps else None,
                     "track": round(sum(s["tt"]) / len(s["tt"]), 1) if s["tt"] else src.get("TrackTempCrew"),
                     "air": round(sum(s["air"]) / len(s["air"]), 1) if s["air"] else src.get("AirTemp"),
                     "tod": src.get("SessionTimeOfDay")}
            if num and entry["stintLaps"] > 0:
                self.put(f"pits/{num}/l{lc}", entry)
                self.pit_entries[lc] = entry
                log(f"Pitti kirjattu Pitwalliin: kierros {lc}, renkaat {', '.join(changed) or 'ei vaihdettu'}.")
            while num and tr.corrections:
                cor = tr.corrections.pop(0)
                old = self.pit_entries.get(cor["lap"])
                if old is not None:
                    old["changed"] = sorted(set(old.get("changed") or []) | set(cor["corners"]), key=CORNERS.index)
                    self.put(f"pits/{num}/l{cor['lap']}", old)
                    log(f"Pitti kierroksella {cor['lap']}: renkaat {', '.join(cor['corners'])} vaihdettiin (kuluma parani), korjattu.")
            self.stint = {"start": lc, "tt": [], "air": [], "fuel_in": None, "cs": None, "nread": len(tr.corner_readings)}
        self.stall = stall

    def step(self, src, info, tr, field, sn):
        if not field.__dict__.get("sn") == sn:
            return
        wk = info.get("WeekendInfo") or {}
        drv = info.get("DriverInfo") or {}
        drivers = [d for d in drv.get("Drivers") or [] if not d.get("CarIsPaceCar") and not d.get("IsSpectator")]
        got = self.fetch("config/rules", 60)              # kisan säännöt Pitwallin Asetuksista (haku taustalla)
        if isinstance(got, dict):
            self.rules = got
        self.etype = self.fetch("config/type", 60) or "lan"
        pub = self.fetch("config/pub", 60)                 # järjestäjän julkinen kisa (Pitwallin Jaa kisa -ikkunasta)
        self.pub = pub if isinstance(pub, str) and re.match(r"^[a-z0-9-]{3,40}-[a-z0-9]{10}$", pub) else None
        cars = self.fetch("config/cars", 60)
        self.team = set(cars.keys()) if isinstance(cars, dict) else getattr(self, "team", set())
        self.elect(time.time())
        try:
            self.auto_swaps(src, drivers, sn)
        except Exception as e:
            if self.due("swaperr", 60):
                log(f"Kuskinvaihtojen kirjaus epäonnistui: {e}")
        if self.due("hb", 10):                            # Bridge-tilanäkymä
            me_d = next((d for d in drivers if d.get("CarIdx") == drv.get("DriverCarIdx")), {})
            self.put(f"bridges/{''.join(ch if ch.isalnum() or ch in '-_' else '-' for ch in self.machine)}", {
                "v": VERSION, "machine": self.machine, "ts": time.time(),
                "car": str(me_d.get("CarNumber") or ""), "user": me_d.get("UserName"),
                "driving": bool(src.get("IsOnTrack", False)) and not src.get("IsSpectator", False),
                "spectator": bool(src.get("IsSpectator", False)), "elect": True, "lead": self.leader, "queue": len(self.q)})
        try:
            self.sectors(src, info, sn, drivers)
        except Exception as e:
            if self.due("secerr", 60):
                log(f"Osuusaikavirhe: {e}")
        laps = src.get("CarIdxLapCompleted") or []
        pct = src.get("CarIdxLapDistPct") or []
        f2 = src.get("CarIdxF2Time") or []
        best = src.get("CarIdxBestLapTime") or []
        comp = src.get("CarIdxTireCompound") or []
        wetidx = {t.get("TireIndex") for t in (drv.get("DriverTires") or []) if "wet" in str(t.get("TireCompoundType", "")).lower()}
        now = round(time.time(), 1)
        # incidentit kaikille autoille (iRacingin tulostaulukko), pit lanen kesto ajantasaisena
        ses_l = (info.get("SessionInfo") or {}).get("Sessions") or []
        resp = {r.get("CarIdx"): r for r in (((ses_l[sn] if isinstance(sn, int) and 0 <= sn < len(ses_l) else {}) or {}).get("ResultsPositions") or []) if isinstance(r, dict)}
        stime = src.get("SessionTime")
        rows = []
        for d in drivers:
            i = d.get("CarIdx")
            if i is None or i >= len(laps) or laps[i] is None or laps[i] < 0:
                continue
            ll, cl = field.lastlaps.get(i, []), field.clean.get(i, [])
            rows.append({"idx": i, "num": str(d.get("CarNumber")), "team": d.get("TeamName") or d.get("UserName"), "driver": d.get("UserName"),
                         "cls": class_of(self.rules, d.get("CarNumber"), d.get("CarClassShortName")), "laps": laps[i],
                         "car": d.get("CarScreenNameShort") or d.get("CarScreenName"),   # automalli: pittiennuste saman auton stinteistä
                         "ir": d.get("IRating"), "lic": d.get("LicString"), "inc": (resp.get(i) or {}).get("Incidents"),
                         "pitT": round(stime - field.pit_t0[i], 1) if field.inpit.get(i) and i in field.pit_t0 and isinstance(stime, (int, float)) else None,
                         "prog": round(laps[i] + (pct[i] if i < len(pct) and pct[i] and pct[i] > 0 else 0), 4),
                         "f2": round(f2[i], 2) if i < len(f2) and f2[i] and f2[i] > 0 else None,
                         "last": ll[-1] if ll else None, "avg3": round(sum(cl[-3:]) / len(cl[-3:]), 3) if len(cl) >= 1 else None,
                         "best": round(best[i], 3) if i < len(best) and best[i] and best[i] > 0 else None,
                         "pits": field.pits.get(i, 0), "onPit": bool(field.inpit.get(i)),
                         "stint": laps[i] - field.exit_lap.get(i, 0), "prevStint": field.prev_stint.get(i),
                         "wet": (comp[i] in wetidx) if wetidx and i < len(comp) and isinstance(comp[i], int) and comp[i] >= 0 else None})
        rows.sort(key=lambda r: -r["prog"])
        for k, r in enumerate(rows):
            r["pos"] = k + 1
        if rows and self.leader and self.due("field", self.field_s):
            self.put("field", {"ts": now, "rows": rows})
        if field.stops and not self.leader:
            field.stops = []
        if field.stops:
            nums = {d.get("CarIdx"): str(d.get("CarNumber")) for d in drivers}
            for sp in field.stops:
                if sp["idx"] in nums:
                    self.put(f"stops/{nums[sp['idx']]}/l{sp['lap']}", {**{k: v for k, v in sp.items() if k != "idx"}, "tod": src.get("SessionTimeOfDay"), "ts": now})
            field.stops = []
        if rows and self.leader and self.due("pos", self.pos_s):      # ratakartta
            self.put("pos", {"ts": now, "cars": [[r["num"], round(r["prog"] % 1, 4), 1 if r["onPit"] else 0] for r in rows]})
        st_ = src.get("SessionTime") or 0
        if self.leader and self.due("temps", 60):           # lämpötilahistoria minuutin välein
            self.put(f"temps/m{int(st_ // 60)}", {"tod": src.get("SessionTimeOfDay"), "track": src.get("TrackTempCrew"), "air": src.get("AirTemp"),
                                                 "wet": src.get("TrackWetness"), "rain": src.get("Precipitation"), "ts": now})
        ses_ = (info.get("SessionInfo") or {}).get("Sessions") or []
        scur = ses_[sn] if 0 <= sn < len(ses_) else {}
        if self.leader and self.due("session", 10):
            remain = src.get("SessionTimeRemain")
            self.put("session", {"ts": now, "remain": remain if isinstance(remain, (int, float)) and 0 <= remain < 604000 else None,
                                 "tod": src.get("SessionTimeOfDay"), "air": src.get("AirTemp"), "track": src.get("TrackTempCrew"),
                                 "sky": {0: "Clear", 1: "Partly Cloudy", 2: "Mostly Cloudy", 3: "Overcast"}.get(src.get("Skies"), wk.get("TrackSkies")),
                                 "wet": src.get("TrackWetness"), "track_name": wk.get("TrackDisplayName"),
                                 "sn": sn, "type": scur.get("SessionType"), "sname": scur.get("SessionName"),
                                 "tid": wk.get("TrackID"),
                                 "len": num(scur.get("SessionTime")),          # session pituus sekunteina iRacingista (None = rajaton)
                                 "flags": src.get("SessionFlags"),             # turva-auto (caution) ja liput Pitwallin päätöstukeen
                                 "state": src.get("SessionState"),             # 4 = kisa käynnissä (ennen sitä Pitwall suunnittelee kisan alusta)
                                 "lapsTotal": num(scur.get("SessionLaps"))})
        # oma auto vain ajavalta koneelta: katsoja tai crew ei näe bensaa, joten se ei saa ylikirjoittaa rigin dataa
        me = drv.get("DriverCarIdx")
        if src.get("IsSpectator", False) or me is None or not src.get("IsOnTrack", False):
            return
        sess = (wk.get("SubSessionID"), sn)
        if sess != self.sess:
            num0 = next((str(d.get("CarNumber")) for d in drivers if d.get("CarIdx") == me), None)
            if num0:
                getattr(self, "sw_seen", {}).pop(num0, None)   # automaattinen kuskikirjaus alkaa alusta
                # session tunniste on Firebasessa, joten myös uudelleen käynnistetty Bridge tunnistaa uuden session
                self.bg(lambda num0=num0, sess=sess, known=self.sess is not None: self.new_session(num0, sess, known))
            self.sess, self.stint, self.stall, self.sent_lap, self.pit_entries = sess, None, False, None, {}
        self.track_map(src, wk)
        self.pit_history(src, tr, drivers, me, now)
        if tr.laps and tr.laps[-1]["n"] != self.sent_lap:
            l = tr.laps[-1]
            lnum = next((str(d.get("CarNumber")) for d in drivers if d.get("CarIdx") == me), None)
            if lnum:
                self.put(f"laps/{lnum}/l{l['n']}", {"t": l["t"], "ok": bool(l["valid"]), "fuel": l["fuel"],
                                                   "tod": src.get("SessionTimeOfDay"), "tt": src.get("TrackTempCrew")})
            self.sent_lap = l["n"]
        mk = bool(src.get("DriverMarker"))        # iRacingin "Mark Event In Telemetry" -nappi (ratissa) kuittaa Pitwallin viestin
        if mk and not getattr(self, "mk_prev", False):
            mnum = next((str(d.get("CarNumber")) for d in drivers if d.get("CarIdx") == me), None)
            if mnum:
                self.put(f"msg/{mnum}/ack", now)
                log("Pitwallin viesti kuitattu ratin napilla (Mark Event In Telemetry).")
        self.mk_prev = mk
        if not self.due("car", 2):
            return
        r = next((x for x in rows if x["idx"] == me), None)
        if r is None:
            return
        cls_rows = [x for x in rows if x["cls"] == r["cls"]]
        k = cls_rows.index(r)
        def gap(a, b):
            if a and b and a.get("f2") is not None and b.get("f2") is not None and a["laps"] == b["laps"]:
                return round(b["f2"] - a["f2"], 1)
            return round((a["prog"] - b["prog"]) * (r["last"] or 0), 1) if a and b and r["last"] else None
        avg_lap, avg_fuel, n_avg = tr.averages()
        lc = src.get("LapCompleted", 0) or 0
        fl = src.get("FuelLevel")
        # auton ja radan omat arvot iRacingista, jotta Pitwall ei tarvitse oletuksia
        fmax, fpct, kgl = num(drv.get("DriverCarFuelMaxLtr")), num(drv.get("DriverCarMaxFuelPct")) or 1.0, num(drv.get("DriverCarFuelKgPerLtr")) or 0.75
        est = num(drv.get("DriverCarEstLapTime"))
        fu = src.get("FuelUsePerHour")
        if isinstance(fu, (int, float)) and fu > 0 and not src.get("OnPitRoad", False):
            self.fuph = fu if self.fuph is None else self.fuph * 0.98 + fu * 0.02
        fpl_est = round(self.fuph / kgl * est / 3600, 3) if self.fuph and est else None
        # tapahtumaloki: incidentit ja fast repairit oman auton kohdalle (Pitwallin tapahtumaloki ja raportti)
        inc, frp = src.get("PlayerCarTeamIncidentCount"), src.get("FastRepairUsed")
        prev = getattr(self, "ev_prev", None)
        if prev and prev[0] == r["num"]:
            if isinstance(inc, int) and isinstance(prev[1], int) and inc > prev[1]:
                self.put(f"events/{r['num']}/e{int(now * 1000)}", {"t": "inc", "d": inc - prev[1], "tot": inc, "lap": r["laps"], "ts": now, "tod": src.get("SessionTimeOfDay")})
            if isinstance(frp, int) and isinstance(prev[2], int) and frp > prev[2]:
                self.put(f"events/{r['num']}/f{int(now * 1000)}", {"t": "fr", "tot": frp, "lap": r["laps"], "ts": now, "tod": src.get("SessionTimeOfDay")})
        self.ev_prev = (r["num"], inc, frp)
        self.put(f"cars/{r['num']}", {"ts": now, "src": "rigi", "num": r["num"], "team": r["team"], "cls": r["cls"],
                                      "pos": r["pos"], "cpos": k + 1, "laps": r["laps"], "last": r["last"],
                                      "avg5": avg_lap, "avg3": r["avg3"], "best": r["best"], "fuel": round(fl, 2) if isinstance(fl, (int, float)) else None,
                                      "fpl": avg_fuel, "nFpl": n_avg, "fplEst": fpl_est, "estLap": est,
                                      "tank": round(fmax * fpct, 1) if fmax else None, "tyres": {c: lc - tr.corner_start[c] for c in CORNERS},
                                      "wearPit": tr.corner_readings[-1] if tr.corner_readings else None,
                                      "stint": r["stint"], "prevStint": r["prevStint"], "pits": r["pits"], "onPit": r["onPit"],
                                      "inc": src.get("PlayerCarTeamIncidentCount"), "fr": src.get("FastRepairUsed"),
                                      "gapA": gap(cls_rows[k - 1], r) if k > 0 else None,
                                      "gapB": -gap(r, cls_rows[k + 1]) if k + 1 < len(cls_rows) and gap(r, cls_rows[k + 1]) is not None else None})


# ---------------------------------------------------------------- palvelin
STATE = {"payload": {"connected": False}, "lock": threading.Lock()}


def reader(src, force_log=False, pusher=None):
    tr = Tracker()
    field = Field()
    logger = Logger() if (force_log or getattr(src, "name", "") != "replay") else None
    seq, was = 0, None
    while True:
        try:
            seq += 1
            p = build_payload(src, tr, seq, field, logger, pusher)
            with STATE["lock"]:
                STATE["payload"] = p
            if p.get("connected") != was:
                was = p.get("connected")
                log("iRacing yhdistetty." if was else "Odotetaan iRacingia…")
        except Exception as e:
            log(f"Lukuvirhe: {e}")
        time.sleep(0.1)


ALLOWED = {f"http://localhost:{PORT}", f"http://127.0.0.1:{PORT}"}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "SorsaBridge/" + VERSION

    def log_message(self, *a):
        pass

    def send_body(self, code, body, ctype):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = self.path.split("?")[0]
        origin = self.headers.get("Origin")
        if path == "/ws" and self.headers.get("Upgrade", "").lower() == "websocket":
            if origin and origin not in ALLOWED:
                return self.send_body(403, b"forbidden", "text/plain")
            return self.websocket()
        if path == "/data":
            with STATE["lock"]:
                body = json.dumps(STATE["payload"]).encode()
            return self.send_body(200, body, "application/json")
        if path.startswith("/core/"):                  # Sorsa-ydin Plannerille (vain tunnetut tiedostot)
            rel = path[len("/core/"):]
            if re.fullmatch(r"(sorsa-core\.js|sorsa-models\.js|sorsa-plan\.js|ibt\.js|sorsa\.css|tracks/\d+\.json)", rel):
                for base in (os.path.join(BUNDLE, "core"), os.path.join(HERE, "..", "core"), os.path.join(HERE, "core")):
                    f = os.path.join(base, *rel.split("/"))
                    if os.path.exists(f):
                        with open(f, "rb") as fh:
                            ct = {"js": "application/javascript", "css": "text/css", "json": "application/json"}[rel.rsplit(".", 1)[1]]
                            return self.send_body(200, fh.read(), ct + "; charset=utf-8")
            return self.send_body(404, b"not found", "text/plain")
        if path in ("/", "/index.html", "/planner/", "/planner/index.html"):
            try:
                # Sorsa Planner: exen vieressä oleva planner.html korvaa sisäänrakennetun
                cands = [os.path.join(HERE, "planner.html"), os.path.join(BUNDLE, "planner", "index.html"),
                         os.path.join(HERE, "..", "planner", "index.html")]
                path = next((c for c in cands if os.path.exists(c)), cands[-1])
                with open(path, "rb") as f:
                    return self.send_body(200, f.read(), "text/html; charset=utf-8")
            except OSError:
                return self.send_body(500, "Sorsa Planner (planner/index.html) puuttuu".encode(), "text/plain; charset=utf-8")
        self.send_body(404, b"not found", "text/plain")

    def websocket(self):
        key = self.headers.get("Sec-WebSocket-Key", "")
        accept = base64.b64encode(hashlib.sha1((key + WS_GUID).encode()).digest()).decode()
        self.send_response(101, "Switching Protocols")
        self.send_header("Upgrade", "websocket")
        self.send_header("Connection", "Upgrade")
        self.send_header("Sec-WebSocket-Accept", accept)
        self.end_headers()
        self.close_connection = True
        log("Laskuri yhdistetty.")
        try:
            while True:
                with STATE["lock"]:
                    data = json.dumps(STATE["payload"]).encode()
                n = len(data)
                head = struct.pack("!BB", 0x81, n) if n < 126 else (struct.pack("!BBH", 0x81, 126, n) if n < 65536 else struct.pack("!BBQ", 0x81, 127, n))
                self.wfile.write(head + data)
                self.wfile.flush()
                time.sleep(0.5)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, socket.error):
            log("Laskuri sulki yhteyden.")


def start_overlay(cfg):
    """Sorsa Overlay (valinnainen): käynnistetään, jos SorsaOverlay.exe on Bridgen vieressä.
    Asetus "overlay": false sorsa_bridge_config.json:ssa estää. Overlayn näkymät valitaan sen omasta ilmaisinalueen valikosta."""
    if cfg.get("overlay", True) is False or os.name != "nt":
        return
    exe = next((p for p in (os.path.join(HERE, "SorsaOverlay.exe"), os.path.join(HERE, "overlay", "SorsaOverlay.exe")) if os.path.exists(p)), None)
    if not exe:
        return
    try:
        import subprocess
        subprocess.Popen([exe], cwd=os.path.dirname(exe), close_fds=True,
                         creationflags=getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
        print(" Sorsa Overlay käynnistetty (asetukset ilmaisinalueen kuvakkeesta).")
    except Exception as e:
        print(f" Sorsa Overlayn käynnistys epäonnistui: {e}")


def main():
    ap = argparse.ArgumentParser(description="Sorsa Bridge")
    ap.add_argument("ibt", nargs="?", help="Bridgen loki (.jsonl) tai IBT: raahaa exen päälle, niin se toistetaan ja lähetetään testikisaan")
    ap.add_argument("--replay", help="toista Bridgen lokia (.jsonl, koko kenttä) tai .ibt-tiedostoa (vain oma auto) iRacingin sijaan")
    ap.add_argument("--speed", type=float, default=10, help="toistonopeus (oletus 10x)")
    ap.add_argument("--push", action="store_true", help="toistossa: lähetä data kisaan (Pitwall, Standings, Coach…)")
    ap.add_argument("--kisa", help="toistossa: kisan linkki tai avain (muuten kysytään)")
    ap.add_argument("--alku", type=float, default=0, help="toistossa: aloita näin monen minuutin kohdalta")
    ap.add_argument("--port", type=int, default=PORT)
    ap.add_argument("--log", action="store_true", help=argparse.SUPPRESS)
    args = ap.parse_args()
    if args.ibt and not args.replay:
        if not args.ibt.lower().endswith((".ibt", ".jsonl")):
            print(f"Tuntematon tiedosto: {args.ibt}. Raahaa exen päälle Bridgen loki (.jsonl lokit-kansiosta) tai .ibt-tiedosto.")
            sys.exit(1)
        args.replay, args.push = args.ibt, True
    log_replay = bool(args.replay and args.replay.lower().endswith(".jsonl"))
    if irsdk is None and not log_replay:
        print("pyirsdk puuttuu. Asenna:  pip install pyirsdk")
        sys.exit(1)
    if log_replay:
        src = LogSource(args.replay, args.speed, loop=not args.push, start_s=args.alku * 60)
    elif args.replay:
        src = ReplaySource(args.replay, args.speed, loop=not args.push, start_s=args.alku * 60)
    else:
        src = LiveSource()
    try:
        server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    except OSError as e:
        print(f"Porttia {args.port} ei saatu ({e}). Onko Sorsa Bridge jo käynnissä?")
        sys.exit(1)
    server.daemon_threads = True
    print(f" Sorsa Bridge v{VERSION}")
    cfg = load_config()
    if not args.replay and cfg.get("lahetys", True):
        cfg = choose_event(cfg)
    pusher = None
    if args.replay and args.push:
        # toisto lähettää vain erikseen annettuun kisaan, ei tallennettuun oikeaan kisaan
        print(" TOISTO: data lähetetään kisaan kuin oikealta rigiltä. Käytä testikisaa (Pitwall > Luo uusi kisa).")
        key = key_from(args.kisa or "") or ask_key()
        cfg = {**cfg, "key": key}
        pusher = Pusher(key, cfg.get("kentta_vali_s", 10), cfg.get("kartta_vali_s", 2)) if key else None
    elif cfg.get("key") and cfg.get("lahetys", True) and not args.replay:
        pusher = Pusher(cfg["key"], cfg.get("kentta_vali_s", 10), cfg.get("kartta_vali_s", 2))
    threading.Thread(target=reader, args=(src, args.log, pusher), daemon=True).start()
    if not args.replay:
        start_overlay(cfg)
    print("=" * 60)
    print(f" Sorsa Bridge v{VERSION} käynnissä" + (" (toisto)" if args.replay else ""))
    print(" Sorsa Pitwall: " + (f"lähetys päällä, kisa {event_name(cfg['key']) or cfg['key']}" if pusher else "ei käytössä (käynnistä uudelleen ja liitä kisan linkki)"))
    print(f" Avaa Chromessa: http://localhost:{args.port}/")
    print(" Lopetus: Ctrl+C")
    print("=" * 60, flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nLopetettu.")


if __name__ == "__main__":
    main()
