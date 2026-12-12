#!/usr/bin/env python3
"""
Temple crowd-management digital twin built on JuPedSim
=======================================================

Pipeline (one tick = 1 simulated second):

  JuPedSim agents ──► CCTV analytics (count / density / speed per zone)
                  ──► Thermal camera (zone temperature, humidity, heat index)
                  ──► Audio analyser (SPL, spectral features -> CALM/AGITATED/PANIC)
                  ──► Risk engine  (NORMAL / MODERATE / HIGH / CRITICAL)
                  ──► Alert manager ──► Volunteer app (push)
                  ──► Volunteers (agents) rush to the zone, hold the queue,
                      and finally send RESOLVED  ──► alert state resets.

Scenario: courtyard -> narrow passage (2 m wide) -> sanctum hall.
  * 0-60 s    controlled phase  (steady, low arrival rate)
  * 60-180 s  festival surge    (arrival rate >> passage capacity -> congestion)
  * 180 s+    tail-off

Run:  python temple_crowd_sim.py                # full scenario
      python temple_crowd_sim.py --panic        # inject a panic episode
      python temple_crowd_sim.py --no-volunteers   # baseline: alert is never resolved
"""
from __future__ import annotations

import argparse
import json
import math
import pathlib
import time
from dataclasses import dataclass, field

import numpy as np

import jupedsim as jps
from shapely import box
from shapely.ops import unary_union

# --------------------------------------------------------------------------- #
# Configuration
# --------------------------------------------------------------------------- #
DT = 0.05                          # JuPedSim integration step [s]
STEPS_PER_TICK = int(round(1 / DT))  # analytics tick = 1 s

LEVELS = ["NORMAL", "MODERATE", "HIGH", "CRITICAL"]
LEVEL_COLOURS = ["#2e9e44", "#e6b800", "#e03a2f", "#7a0f6b"]
NORMAL, MODERATE, HIGH, CRITICAL = range(4)

# density thresholds [persons / m^2] -> crowd risk level
DENSITY_STEPS = (1.5, 2.5, 3.5)

AMBIENT_C = 30.0                   # temple courtyard air temperature
AMBIENT_RH = 62.0                  # % relative humidity (Kerala, humid)
HEAT_LABELS = ["LOW", "MODERATE", "HIGH", "CRITICAL"]


def arrival_rate(t: float) -> float:
    """Persons per second *arriving at the temple gate*."""
    if t < 60:
        return 1.0     # controlled phase
    if t < 180:
        return 5.5     # festival surge (> passage capacity)
    if t < 300:
        return 1.0     # tail
    return 0.0


ARRIVAL_END = 300.0


@dataclass
class Zone:
    name: str
    x0: float
    y0: float
    x1: float
    y1: float
    vent: float                      # deg C added per person/m^2 (poor ventilation -> high)
    marshal_points: list
    # live state ---------------------------------------------------------
    n: int = 0
    density: float = 0.0
    speed: float = 1.2
    risk: int = NORMAL
    crowd_level: int = NORMAL
    temp: float = AMBIENT_C
    peak_temp: float = AMBIENT_C
    rh: float = AMBIENT_RH
    heat_index: float = 0.0
    heat_level: int = 0
    audio_state: str = "CALM"
    audio_score: float = 0.0
    spl: float = 0.0
    dens_buf: list = field(default_factory=list)
    calm_ticks: int = 0
    high_ticks: int = 0

    @property
    def area(self):
        return (self.x1 - self.x0) * (self.y1 - self.y0)

    def contains(self, p):
        return self.x0 <= p[0] < self.x1 and self.y0 <= p[1] < self.y1

    @property
    def poly(self):
        return box(self.x0, self.y0, self.x1, self.y1)

    @property
    def centre(self):
        return ((self.x0 + self.x1) / 2, (self.y0 + self.y1) / 2)


# --------------------------------------------------------------------------- #
# Sensors
# --------------------------------------------------------------------------- #
class Camera:
    """Visual CCTV analytics: head count, density and mean speed per zone."""

    def __init__(self):
        self.prev = {}

    def observe(self, positions: dict, zones: list[Zone], ignore: set):
        speeds = {z.name: [] for z in zones}
        counts = {z.name: 0 for z in zones}
        for aid, p in positions.items():
            if aid in ignore:
                continue
            for z in zones:
                if z.contains(p):
                    counts[z.name] += 1
                    if aid in self.prev:
                        q = self.prev[aid]
                        speeds[z.name].append(math.hypot(p[0] - q[0], p[1] - q[1]))
                    break
        self.prev = dict(positions)
        for z in zones:
            z.n = counts[z.name]
            raw = z.n / z.area
            z.dens_buf = (z.dens_buf + [raw])[-3:]            # 3-s moving average
            z.density = float(np.mean(z.dens_buf))
            sp = speeds[z.name]
            z.speed = float(np.mean(sp)) if sp else 1.2


def heat_index_c(t_c: float, rh: float) -> float:
    """NWS Rothfusz heat index, in/out in deg C."""
    t = t_c * 9 / 5 + 32
    hi = 0.5 * (t + 61.0 + (t - 68.0) * 1.2 + rh * 0.094)
    if hi >= 80:
        hi = (-42.379 + 2.04901523 * t + 10.14333127 * rh - 0.22475541 * t * rh
              - 6.83783e-3 * t * t - 5.481717e-2 * rh * rh + 1.22874e-3 * t * t * rh
              + 8.5282e-4 * t * rh * rh - 1.99e-6 * t * t * rh * rh)
    return (hi - 32) * 5 / 9


def heat_level(hi_c: float) -> int:
    if hi_c < 32:
        return 0
    if hi_c < 41:
        return 1
    if hi_c < 54:
        return 2
    return 3


class ThermalCamera:
    """Zone temperature = ambient + body-heat load (lagged, ventilation dependent)."""

    TAU = 25.0  # s thermal lag

    def __init__(self, rng):
        self.rng = rng

    def read(self, z: Zone, dt=1.0):
        target_t = AMBIENT_C + z.vent * z.density
        target_rh = min(95.0, AMBIENT_RH + 1.6 * z.density)
        z.temp += (target_t - z.temp) * dt / self.TAU
        z.rh += (target_rh - z.rh) * dt / self.TAU
        z.temp_meas = z.temp + self.rng.normal(0, 0.1)
        z.peak_temp = z.temp + 0.6 + 0.35 * z.density + self.rng.normal(0, 0.15)
        z.heat_index = heat_index_c(z.temp, z.rh)
        z.heat_level = heat_level(z.heat_index)


# ---- audio ---------------------------------------------------------------- #
SR = 8000


def synth_zone_audio(n_people: int, agitation: float, rng, sr=SR, dur=1.0):
    """Synthetic 'live feed': babble of n voices (+ screams when agitated).
    Swap this for a real microphone stream in deployment - the analyser
    below only needs a 1-D float array."""
    N = int(sr * dur)
    t = np.arange(N) / sr
    bg = rng.normal(0, 0.002, N)
    if n_people <= 0:
        return bg
    m = min(n_people, 40)
    gain = math.sqrt(n_people / m)
    f0 = rng.uniform(100, 260, (m, 1)) * (1 + 0.5 * agitation)     # raised pitch
    tilt = 1.2 - 0.8 * agitation                                   # brighter timbre
    voice = np.zeros((m, N))
    wsum = 0.0
    for h in range(1, 9):
        w = h ** -tilt
        wsum += w * w
        voice += w * np.sin(2 * np.pi * f0 * h * t + rng.uniform(0, 6.28, (m, 1)))
    voice /= math.sqrt(wsum / 2)
    env = np.clip(np.sin(2 * np.pi * rng.uniform(2, 5, (m, 1)) * t + rng.uniform(0, 6.28, (m, 1))), 0, None) ** 2
    amp = 0.02 * (1 + 3.0 * agitation)                # raised voices
    sig = amp * gain * (voice * env).sum(0) / 3.0
    # screams: loud, high-pitched, bursty, vibrato
    for _ in range(int(round(agitation ** 2 * 8))):
        s0 = rng.uniform(0, 0.6)
        d = rng.uniform(0.3, 0.6)
        mask = ((t >= s0) & (t < s0 + d)).astype(float)
        f = rng.uniform(700, 1100) * (1 + 0.05 * np.sin(2 * np.pi * 6 * t))
        ph = 2 * np.pi * np.cumsum(f) / sr
        sig += mask * 0.25 * (np.sin(ph) + 0.5 * np.sin(2 * ph) + 0.3 * np.sin(3 * ph))
    return sig + bg


def audio_features(x: np.ndarray, sr=SR):
    rms = float(np.sqrt(np.mean(x ** 2)) + 1e-9)
    spl = 94 + 20 * math.log10(rms)                       # relative SPL estimate [dB]
    spec = np.abs(np.fft.rfft(x * np.hanning(len(x)))) ** 2
    f = np.fft.rfftfreq(len(x), 1 / sr)
    hb = float(spec[(f >= 1000) & (f <= 3500)].sum() / (spec.sum() + 1e-12))
    frames = x[: len(x) // 10 * 10].reshape(10, -1)
    burst = float(np.std(10 * np.log10(np.mean(frames ** 2, axis=1) + 1e-12)))
    return spl, hb, burst


def classify_audio(spl, hb, burst):
    """Returns (state, score 0..1). Rule-based; replace with a trained
    classifier (e.g. YAMNet / PANNs fine-tuned on crowd audio) for production."""
    if spl < 50:                       # (nearly) empty zone -> nothing to classify
        return "CALM", 0.0
    score = (0.40 * np.clip((spl - 72) / 14, 0, 1)
             + 0.35 * np.clip((hb - 0.10) / 0.30, 0, 1)
             + 0.25 * np.clip((burst - 2.0) / 5.0, 0, 1))
    state = "PANIC" if score >= 0.60 else "AGITATED" if score >= 0.30 else "CALM"
    return state, float(score)


# --------------------------------------------------------------------------- #
# Risk engine
# --------------------------------------------------------------------------- #
def evaluate_risk(z: Zone):
    lvl = sum(z.density >= s for s in DENSITY_STEPS)
    if z.density >= 2.0 and z.speed < 0.25:         # stop-and-go -> turbulence precursor
        lvl += 1
    lvl = min(lvl, CRITICAL)
    z.crowd_level = lvl
    # heat compounds an already crowded zone
    if z.heat_level >= 2 and lvl >= MODERATE:
        lvl = min(lvl + 1, CRITICAL)
    if z.audio_state == "PANIC" and lvl >= MODERATE:
        lvl = min(lvl + 1, CRITICAL)
    z.risk = lvl


# --------------------------------------------------------------------------- #
# Alerts + volunteer app
# --------------------------------------------------------------------------- #
class HttpSink:
    """Background HTTP forwarder: sim -> volunteer_server.py (never blocks the simulation)."""

    def __init__(self, base_url):
        import queue
        import threading
        self.base = base_url.rstrip("/")
        self.q = queue.Queue()
        self.warned = False
        threading.Thread(target=self._run, daemon=True).start()

    def send(self, path, obj, droppable=False):
        if droppable and self.q.qsize() > 20:
            return
        self.q.put((path, obj))

    def _run(self):
        import urllib.request
        while True:
            path, obj = self.q.get()
            try:
                req = urllib.request.Request(self.base + path, data=json.dumps(obj).encode(),
                                             headers={"Content-Type": "application/json"})
                urllib.request.urlopen(req, timeout=2).read()
            except Exception as e:                       # server not running -> keep simulating
                if not self.warned:
                    print(f"  [app-sink] cannot reach {self.base} ({e}); continuing without the app")
                    self.warned = True


class VolunteerApp:
    """Message bus to the volunteer app. Every message is kept in `feed` (-> JSON file) and,
    when --app-url is given, also pushed live to volunteer_server.py (the phone web-app)."""

    def __init__(self, quiet=False, sink: HttpSink | None = None):
        self.feed = []
        self.quiet = quiet
        self.sink = sink

    def push(self, t, kind, payload):
        msg = {"t": round(t, 1), "kind": kind, **payload}
        self.feed.append(msg)
        if self.sink:
            self.sink.send("/api/push", msg)
        if not self.quiet:
            print(f"[t={t:5.0f}s] [APP] {kind:<10} | " + payload.get("title", "") +
                  ("\n             " + payload["body"].replace("\n", "\n             ") if "body" in payload else ""))

    def meta(self, meta):
        if self.sink:
            self.sink.send("/api/meta", meta)

    def status(self, frame):
        if self.sink:
            self.sink.send("/api/status", frame, droppable=True)


@dataclass
class Alert:
    id: int
    zone: str
    t_raised: float
    level: int
    t_dispatch: float | None = None
    t_on_scene: float | None = None
    t_resolved: float | None = None
    audio_panic_sent: bool = False


class AlertManager:
    DEBOUNCE = 3       # consecutive ticks at >= HIGH before an alert is raised
    COOLDOWN = 20.0

    def __init__(self, app: VolunteerApp):
        self.app = app
        self.alerts: list[Alert] = []
        self.active: dict[str, Alert] = {}
        self.cooldown: dict[str, float] = {}
        self.new_alerts: list[Alert] = []
        self.escalated: list[Alert] = []

    @staticmethod
    def _advice(z: Zone):
        tips = []
        if z.heat_level >= 2:
            tips.append(f"HEAT: heat index {z.heat_index:.0f} C -> dehydration / heat-stroke risk; "
                        "bring water, shade, move elderly & children out first")
        elif z.heat_level == 1:
            tips.append(f"Heat watch: heat index {z.heat_index:.0f} C, keep water ready")
        if z.audio_state == "PANIC":
            tips.append("AUDIO: PANIC detected - calm announcements, open side exits, do NOT push")
        elif z.audio_state == "AGITATED":
            tips.append("AUDIO: crowd agitated - make PA announcement")
        tips.append("ACTION: marshal the crowd into ordered lines, release in small batches")
        return tips

    def _body(self, z: Zone):
        return (f"Region: {z.name}\n"
                f"People: {z.n} | density {z.density:.1f}/m2 | speed {z.speed:.2f} m/s\n"
                f"Thermal: {z.temp:.1f} C (peak {z.peak_temp:.1f}), RH {z.rh:.0f}%\n"
                f"Audio: {z.audio_state} (spl {z.spl:.0f} dB)\n" + "\n".join(self._advice(z)))

    def update(self, t, zones: list[Zone]):
        self.new_alerts = []
        self.escalated = []
        for z in zones:
            a = self.active.get(z.name)
            if a is None:
                if t < self.cooldown.get(z.name, -1):
                    continue
                z.high_ticks = z.high_ticks + 1 if z.risk >= HIGH else 0
                if z.high_ticks >= self.DEBOUNCE:
                    a = Alert(len(self.alerts) + 1, z.name, t, z.risk)
                    self.alerts.append(a)
                    self.active[z.name] = a
                    self.new_alerts.append(a)
                    self.app.push(t, "ALERT", {
                        "alert_id": a.id, "zone": z.name, "level": LEVELS[z.risk],
                        "title": f"#{a.id} RISK {LEVELS[z.risk]} - {z.name}", "body": self._body(z),
                        "density": round(z.density, 2), "temp": round(z.temp, 1),
                        "heat_index": round(z.heat_index, 1), "audio": z.audio_state})
            else:
                if z.risk > a.level:
                    a.level = z.risk
                    self.escalated.append(a)
                    self.app.push(t, "ESCALATION", {
                        "alert_id": a.id, "zone": z.name, "level": LEVELS[z.risk],
                        "title": f"#{a.id} ESCALATED to {LEVELS[z.risk]} - {z.name}", "body": self._body(z)})
                if z.audio_state == "PANIC" and not a.audio_panic_sent:
                    a.audio_panic_sent = True
                    self.app.push(t, "AUDIO", {
                        "alert_id": a.id, "zone": z.name,
                        "title": f"#{a.id} LIVE AUDIO: PANIC in {z.name}", "body": self._body(z)})

    def resolve(self, alert: Alert, who: str, t: float):
        """Called ONLY when a volunteer presses 'RESOLVED' in the app."""
        alert.t_resolved = t
        self.active.pop(alert.zone, None)
        self.cooldown[alert.zone] = t + self.COOLDOWN
        self.app.push(t, "RESOLVED", {"alert_id": alert.id, "zone": alert.zone, "by": who,
                                      "title": f"#{alert.id} RESOLVED by {who} - {alert.zone} (alert system reset)"})


# --------------------------------------------------------------------------- #
# Crowd inflow control, volunteer-enforced ORDER, and the volunteer team
# --------------------------------------------------------------------------- #
PASSAGE_ENTRY = (30.0, 10.0)


class FlowController:
    """Gate admission.
    OPEN    : everybody who arrives is let in (no volunteers needed).
    ORDERED : people are admitted only as fast as the volunteer-formed lines can absorb
              them (back-pressure), the rest wait outside the gate."""

    SPAWN = (1.0, 11.0, 1.0, 19.0)
    ADMIT_RATE = 2.2      # persons/s admitted while ORDERED
    OPEN_MAX = 8.0

    def __init__(self, sim, rng, journey_exit, exit_stage):
        self.sim, self.rng = sim, rng
        self.jx, self.sx = journey_exit, exit_stage
        self.mode = "OPEN"
        self.backlog = 0.0
        self.credit = 0.0

    def set_mode(self, mode):
        self.mode = mode

    def _spawn(self, k):
        ok = 0
        for _ in range(k):
            for _try in range(20):
                p = (self.rng.uniform(self.SPAWN[0], self.SPAWN[1]), self.rng.uniform(self.SPAWN[2], self.SPAWN[3]))
                try:
                    self.sim.add_agent(jps.CollisionFreeSpeedModelAgentParameters(
                        position=p, journey_id=self.jx, stage_id=self.sx,
                        desired_speed=float(np.clip(self.rng.normal(1.2, 0.2), 0.7, 1.6)),
                        radius=float(self.rng.uniform(0.18, 0.24)), time_gap=1.0))
                    ok += 1
                    break
                except RuntimeError:
                    continue
        return ok

    def step(self, t, free_slots: float):
        if t < ARRIVAL_END:
            self.backlog += self.rng.poisson(arrival_rate(t))
        if self.mode == "OPEN":
            quota = self.OPEN_MAX
        else:
            self.credit = min(self.credit + self.ADMIT_RATE, 4.0)
            quota = min(int(self.credit), max(int(free_slots), 0))
            self.credit -= min(int(self.credit), quota)
        k = int(min(self.backlog, quota))
        if k:
            self.backlog -= self._spawn(k)


class OrderController:
    """WHAT THE VOLUNTEERS PHYSICALLY DO once they are on scene.

    LINES  : the jammed crowd is marshalled into parallel single-file lines that run back
             from the passage entrance. Slot k of lane i is a fixed floor position; every
             person is told to walk to "their" slot and stand there.
    SPREAD : emergency decompression - people are moved out to a wide grid of waiting spots
             all over the courtyard (low density) before the lines are formed.
    Then the gate marshals release the heads of the lines through the passage at a metered
    rate (round-robin between lanes), pausing whenever the passage itself is getting dense.
    `compliance` = share of people who follow the marshals' instructions (the rest keep
    pushing towards the passage on their own)."""

    LAYOUTS = {
        "LINES":  dict(ys=[10.0 + 1.5 * i for i in range(-3, 4)], sp=0.62, x_front=27.0, cap=42),
        "SPREAD": dict(ys=[float(y) for y in np.linspace(2.8, 17.2, 10)], sp=0.95, x_front=25.0, cap=25),
    }
    RELEASE_RATE = 2.4          # max persons/s the gate marshals wave through
    PASSAGE_OK = 1.8            # pause releasing when the passage is denser than this [p/m2]
    POCKET_MAX = 10             # max people between the lines and the passage mouth (feedback: never
                                # release faster than the 2 m passage can actually swallow people)

    def __init__(self, sim, rng, flow: FlowController):
        self.sim, self.rng, self.flow = sim, rng, flow
        self.jx, self.sx = flow.jx, flow.sx
        self.mode = "OFF"
        self.t_mode = 0.0
        self.lanes: list[list[int]] = []
        self.target: dict[int, tuple] = {}
        self.free: set[int] = set()
        self.stage_cache = {}
        self.credit = 0.0
        self.rr = 0
        self.compliance = 0.85
        self.released_total = 0
        self.last_rate = 0.0

    # -- helpers ---------------------------------------------------------- #
    @property
    def layout(self):
        return self.LAYOUTS[self.mode if self.mode != "OFF" else "LINES"]

    @property
    def capacity(self):
        L = self.layout
        return len(L["ys"]) * L["cap"]

    def queued_ids(self):
        return {a for lane in self.lanes for a in lane}

    def queued(self):
        return sum(len(l) for l in self.lanes)

    def free_slots(self):
        return 0.9 * self.capacity - self.queued() if self.mode != "OFF" else 1e9

    def _stage(self, p):
        key = (round(p[0], 2), round(p[1], 2))
        if key not in self.stage_cache:
            wp = self.sim.add_waypoint_stage(key, 0.3)
            j = self.sim.add_journey(jps.JourneyDescription([wp]))
            self.stage_cache[key] = (wp, j)
        return self.stage_cache[key]

    def _lane_for(self, y):
        L = self.layout
        best, bc = None, 1e9
        for i, ly in enumerate(L["ys"]):
            if len(self.lanes[i]) >= L["cap"]:
                continue
            c = len(self.lanes[i]) * 0.9 + abs(y - ly) * 0.8
            if c < bc:
                best, bc = i, c
        return best

    # -- mode control ----------------------------------------------------- #
    def activate(self, mode, t):
        self.mode = mode
        self.t_mode = t
        self.lanes = [[] for _ in self.layout["ys"]]
        self.target.clear()
        self.flow.set_mode("ORDERED")

    def relayout(self, mode, t, positions):
        """Switch SPREAD <-> LINES keeping everybody's rank (front of the queue stays in front)."""
        order = sorted(((k, li, a) for li, lane in enumerate(self.lanes) for k, a in enumerate(lane)))
        self.mode = mode
        self.t_mode = t
        self.lanes = [[] for _ in self.layout["ys"]]
        self.target.clear()
        for _, _, a in order:
            if a not in positions:
                continue
            li = self._lane_for(positions[a][1])
            if li is None:
                self.free.add(a)
            else:
                self.lanes[li].append(a)

    def deactivate(self):
        for lane in self.lanes:
            for a in lane:
                try:
                    self.sim.switch_agent_journey(a, self.jx, self.sx)
                except RuntimeError:
                    pass
                self.free.add(a)
        self.lanes, self.target = [], {}
        self.mode = "OFF"
        self.flow.set_mode("OPEN")

    def done(self, t):
        return self.mode != "OFF" and self.queued() == 0 and self.flow.backlog < 1 and t > ARRIVAL_END

    # -- per-tick work ---------------------------------------------------- #
    def update(self, t, positions, vol_ids, passage_density):
        if self.mode == "OFF":
            return
        for lane in self.lanes:
            lane[:] = [a for a in lane if a in positions]
        self.free &= set(positions)
        L = self.layout
        # 1. recruit everybody in the courtyard who is not yet in a lane (closest to the passage first)
        managed = self.queued_ids()
        cands = []
        for aid, p in positions.items():
            if aid in vol_ids or aid in managed or aid in self.free:
                continue
            if p[0] >= 29.8:                          # already in the passage / hall
                self.free.add(aid)
                continue
            cands.append((math.dist(p, PASSAGE_ENTRY), aid))
        cands.sort()
        for _, aid in cands:
            if self.rng.random() > self.compliance:   # ignores the marshals
                self.free.add(aid)
                continue
            li = self._lane_for(positions[aid][1])
            if li is None:                            # lines full -> nothing more to do with this person
                self.free.add(aid)
                continue
            self.lanes[li].append(aid)
        # 2. everybody walks to / shuffles up to their slot
        for li, lane in enumerate(self.lanes):
            for k, aid in enumerate(lane):
                key = (li, k, self.mode)
                if self.target.get(aid) != key:
                    wp, j = self._stage((L["x_front"] - k * L["sp"], L["ys"][li]))
                    self.sim.switch_agent_journey(aid, j, wp)
                    self.target[aid] = key
        # 3. gate marshals release the heads of the lines, metered
        if passage_density < self.PASSAGE_OK:
            self.credit = min(self.credit + self.RELEASE_RATE, 4.0)
        pocket = sum(1 for a in self.free if a in positions and 20.0 <= positions[a][0] < 30.0)
        n, rel = len(self.lanes), 0
        while self.credit >= 1.0 and pocket + rel < self.POCKET_MAX:
            pick = None
            for d in range(n):
                li = (self.rr + d) % n
                if not self.lanes[li]:
                    continue
                aid = self.lanes[li][0]
                slot0 = (L["x_front"], L["ys"][li])
                if math.dist(positions[aid], slot0) <= 2.5:      # has reached the head of the line
                    pick = li
                    break
            if pick is None:
                break
            aid = self.lanes[pick].pop(0)
            self.sim.switch_agent_journey(aid, self.jx, self.sx)
            self.free.add(aid)
            self.target.pop(aid, None)
            self.rr = (pick + 1) % n
            self.credit -= 1.0
            rel += 1
        self.released_total += rel
        self.last_rate = rel


class VolunteerTeam:
    ARRIVE_R = 3.0
    CALM_TICKS = 15      # zone must be <= MODERATE for this long before the alert is RESOLVED
    BASES = [(20, 1.5), (20, 18.5), (12, 1.5), (12, 18.5)]
    # posts are on the flanks of the courtyard (never inside the jam, so the volunteers actually get there)
    POSTS = [("GATE MARSHAL", (26.5, 4.0)), ("GATE MARSHAL", (26.5, 16.0)),
             ("LINE GUIDE", (16.0, 1.3)), ("LINE GUIDE", (16.0, 18.7))]

    def __init__(self, sim, zones, rng, app, alerts: AlertManager, flow: FlowController,
                 order: OrderController, enabled=True, strategy="auto", compliance=None):
        self.sim, self.zones, self.app, self.alerts, self.flow, self.order = sim, zones, app, alerts, flow, order
        self.enabled, self.strategy, self.fixed_compliance = enabled, strategy, compliance
        self.vols = []
        self.stage_cache = {}
        self.stood_down = []
        if not enabled:
            return
        for i, b in enumerate(self.BASES):
            wp, j = self._journey_to(b)
            aid = sim.add_agent(jps.CollisionFreeSpeedModelAgentParameters(
                position=b, journey_id=j, stage_id=wp, desired_speed=1.8, radius=0.2, time_gap=0.6))
            self.vols.append({"id": aid, "name": f"V{i + 1}", "base": b, "target": None, "role": "RESERVE",
                              "status": "STANDBY", "alert": None})

    def _journey_to(self, p):
        key = tuple(p)
        if key not in self.stage_cache:
            wp = self.sim.add_waypoint_stage(p, 1.0)
            j = self.sim.add_journey(jps.JourneyDescription([wp]))
            self.stage_cache[key] = (wp, j)
        return self.stage_cache[key]

    @property
    def ids(self):
        return {v["id"] for v in self.vols}

    def _send(self, v, post, role, status, alert):
        wp, j = self._journey_to(post)
        self.sim.switch_agent_journey(v["id"], j, wp)
        v.update(target=post, role=role, status=status, alert=alert)

    def dispatch(self, alert: Alert, t: float, positions: dict):
        if not self.enabled:
            return
        need = 4 if alert.level >= CRITICAL else 2
        have = [v for v in self.vols if v["alert"] is alert]
        # volunteers that are already holding the line simply take over the new alert
        for v in self.vols:
            if v["status"] == "MAINTAIN" and len(have) < need:
                v["alert"], v["status"] = alert, "ON_SCENE"
                have.append(v)
                alert.t_on_scene = alert.t_on_scene if alert.t_on_scene is not None else t
        free = [v for v in self.vols if v["status"] in ("STANDBY", "RETURNING")]
        taken = {v["target"] for v in self.vols if v["status"] in ("EN_ROUTE", "ON_SCENE", "MAINTAIN")}
        posts = [p for p in self.POSTS if p[1] not in taken]
        for role, pt in posts:
            if len(have) >= need or not free:
                break
            v = min(free, key=lambda v: math.dist(positions.get(v["id"], v["base"]), pt))
            free.remove(v)
            self._send(v, pt, role, "EN_ROUTE", alert)
            have.append(v)
        if have and alert.t_dispatch is None:
            alert.t_dispatch = t
            names = ", ".join(f"{v['name']} ({v['role']})" for v in have)
            self.app.push(t, "DISPATCH", {"alert_id": alert.id, "title": f"#{alert.id} {names} responding to {alert.zone}"})

    def _strategy_mode(self, positions):
        if self.strategy in ("lines", "spread"):
            return self.strategy.upper()
        worst = max(z.density for z in self.zones)
        panic = any(z.audio_state == "PANIC" for z in self.zones)
        return "SPREAD" if (worst >= DENSITY_STEPS[2] or panic) else "LINES"

    def update(self, t: float, positions: dict):
        if not self.enabled:
            return
        order = self.order
        for v in self.vols:
            p = positions.get(v["id"])
            if p is None:
                continue
            a: Alert | None = v["alert"]
            if v["status"] == "EN_ROUTE" and math.dist(p, v["target"]) < self.ARRIVE_R:
                v["status"] = "ON_SCENE"
                if a is not None and a.t_on_scene is None:
                    a.t_on_scene = t
                    self.app.push(t, "ON_SCENE", {"alert_id": a.id,
                                                  "title": f"#{a.id} {v['name']} on scene at {a.zone} - taking command of the crowd"})
                if order.mode == "OFF":
                    mode = self._strategy_mode(positions)
                    order.activate(mode, t)
                    txt = ("DISPERSING the crowd to the side areas to relieve the crush" if mode == "SPREAD"
                           else "forming the crowd into single-file LINES")
                    self.app.push(t, "ACTION", {"alert_id": a.id, "title": f"#{a.id} {v['name']}: {txt}",
                                                "body": "Gate switched to ORDERED: new arrivals wait outside until the lines have room."})
            elif v["status"] == "RETURNING" and math.dist(p, v["base"]) < 2.5:
                v["status"], v["role"] = "STANDBY", "RESERVE"
        on_post = [v for v in self.vols if v["status"] in ("ON_SCENE", "MAINTAIN")]
        order.compliance = self.fixed_compliance if self.fixed_compliance is not None else min(0.95, 0.55 + 0.13 * len(on_post))

        # SPREAD -> LINES once the courtyard is no longer dense
        if order.mode == "SPREAD" and self.strategy == "auto" and t - order.t_mode > 10 \
                and max(z.density for z in self.zones) < DENSITY_STEPS[1]:
            order.relayout("LINES", t, positions)
            self.app.push(t, "ACTION", {"title": f"Crowd decompressed -> re-forming into LINES ({order.queued()} people in order)"})

        # resolution: the on-scene volunteers press RESOLVED once the zone has been calm for a while
        for a in list(self.alerts.active.values()):
            on = [v for v in self.vols if v["alert"] is a and v["status"] == "ON_SCENE"]
            z = next(zz for zz in self.zones if zz.name == a.zone)
            if not on:
                continue
            z.calm_ticks = z.calm_ticks + 1 if (z.risk <= MODERATE and z.audio_state != "PANIC") else 0
            if z.calm_ticks >= self.CALM_TICKS:
                z.calm_ticks = 0
                self.alerts.resolve(a, on[0]["name"], t)
                for v in self.vols:
                    if v["alert"] is a:
                        v["alert"], v["status"] = None, "MAINTAIN"      # stay and keep the lines in order
                self.app.push(t, "ACTION", {"alert_id": a.id, "title":
                              f"Congestion cleared. Volunteers keep the lines ({order.queued()} in line, "
                              f"{self.flow.backlog:.0f} waiting outside)"})

        # periodic progress report to the app
        if order.mode != "OFF" and int(t) % 30 == 0:
            self.app.push(t, "UPDATE", {"title": f"Lines [{order.mode}]: {order.queued()} in line, "
                                                 f"{self.flow.backlog:.0f} outside, released {order.released_total} so far",
                                        "queued": order.queued(), "backlog": round(self.flow.backlog)})

        # stand down when the demand is over and every line has been released
        if order.done(t) and not self.alerts.active:
            order.deactivate()
            for v in self.vols:
                if v["status"] in ("MAINTAIN", "ON_SCENE", "EN_ROUTE"):
                    self._send(v, v["base"], "RESERVE", "RETURNING", None)
            self.app.push(t, "STAND_DOWN", {"title": "All lines released - gate OPEN, volunteers return to base"})
            self.stood_down.append(t)


# --------------------------------------------------------------------------- #
# Optional real-time viewer
# --------------------------------------------------------------------------- #
class LiveViewer:
    """Interactive top-down Matplotlib view, refreshed once per analytics tick."""
    def __init__(self, geometry, zones):
        import matplotlib.pyplot as plt
        from matplotlib.patches import Rectangle
        self.plt = plt
        plt.ion()
        self.fig, self.ax = plt.subplots(figsize=(12, 5))
        minx, miny, maxx, maxy = geometry.bounds
        self.ax.set_xlim(minx - 1, maxx + 1)
        self.ax.set_ylim(miny - 1, maxy + 1)
        self.ax.set_aspect("equal", adjustable="box")
        self.ax.set_xlabel("X position (m)")
        self.ax.set_ylabel("Y position (m)")
        self.ax.set_title("PoorumSafe — Live Crowd Simulation")
        self.ax.grid(True, alpha=0.15)
        polygons = list(geometry.geoms) if hasattr(geometry, "geoms") else [geometry]
        for poly in polygons:
            x, y = poly.exterior.xy
            self.ax.fill(x, y, alpha=0.12, color="steelblue")
            self.ax.plot(x, y, color="slategray", linewidth=1.5)
        for z in zones:
            self.ax.add_patch(Rectangle((z.x0, z.y0), z.x1-z.x0, z.y1-z.y0,
                                        fill=False, edgecolor="darkorange",
                                        linewidth=1.5, linestyle="--"))
            self.ax.text((z.x0+z.x1)/2, z.y1+0.25, z.name,
                         ha="center", va="bottom", fontsize=8)
        self.people = self.ax.scatter([], [], s=14, c="royalblue", label="Pedestrians")
        self.held = self.ax.scatter([], [], s=22, c="orange", marker="s", label="In line")
        self.volunteers = self.ax.scatter([], [], s=60, c="red", marker="^", label="Volunteers")
        self.info = self.ax.text(0.01, 0.99, "", transform=self.ax.transAxes,
                                 va="top", ha="left",
                                 bbox=dict(boxstyle="round", facecolor="white", alpha=0.85),
                                 fontsize=8)
        self.ax.legend(loc="lower right")
        self.fig.tight_layout()
        self.fig.show()
        self.plt.pause(0.05)

    def update(self, t, positions, volunteer_ids, held_positions, zones, gate, backlog, alerts_active):
        import numpy as np
        people = [p for aid, p in positions.items()
                  if aid not in volunteer_ids and aid not in held_positions]
        volunteers = [positions[aid] for aid in volunteer_ids if aid in positions]
        held = list(held_positions.values())
        self.people.set_offsets(np.asarray(people).reshape(-1, 2) if people else np.empty((0, 2)))
        self.held.set_offsets(np.asarray(held).reshape(-1, 2) if held else np.empty((0, 2)))
        self.volunteers.set_offsets(np.asarray(volunteers).reshape(-1, 2) if volunteers else np.empty((0, 2)))
        risk_names = ["NORMAL", "MODERATE", "HIGH", "CRITICAL"]
        zone_text = [f"{z.name}: {risk_names[z.risk]} | {z.n} people | {z.density:.1f}/m²" for z in zones]
        self.info.set_text(f"Simulation time: {t:.0f} s | Gate: {gate} | Waiting: {backlog:.0f} | Active alerts: {alerts_active}\n" + "\n".join(zone_text))
        self.ax.set_title(f"PoorumSafe — Live Crowd Simulation ({t:.0f} s)")
        self.fig.canvas.draw_idle()
        self.plt.pause(0.001)

    def close(self):
        self.plt.ioff()
        self.plt.close(self.fig)


# --------------------------------------------------------------------------- #
# Main simulation
# --------------------------------------------------------------------------- #
def build_geometry():
    courtyard = box(0, 0, 30, 20)
    passage = box(30, 9, 42, 11)            # 2 m wide, 12 m long
    hall = box(42, 4, 52, 16)
    return unary_union([courtyard, passage, hall])


def make_meta(geometry, zones):
    polys = list(geometry.geoms) if hasattr(geometry, "geoms") else [geometry]
    return {
        "polygons": [[[round(x, 2), round(y, 2)] for x, y in p.exterior.coords] for p in polys],
        "bounds": list(geometry.bounds),
        "zones": [{"name": z.name, "x0": z.x0, "y0": z.y0, "x1": z.x1, "y1": z.y1} for z in zones],
        "layouts": OrderController.LAYOUTS,
        "passage_entry": PASSAGE_ENTRY,
        "levels": LEVELS, "level_colours": LEVEL_COLOURS,
    }


def run(args):
    out = pathlib.Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(args.seed)

    geometry = build_geometry()
    traj = out / "trajectories.sqlite"
    if traj.exists():
        traj.unlink()
    sim = jps.Simulation(model=jps.CollisionFreeSpeedModel(), geometry=geometry, dt=DT,
                         trajectory_writer=jps.SqliteTrajectoryWriter(output_file=traj))
    exit_stage = sim.add_exit_stage(box(49, 5, 51.8, 15))
    journey_exit = sim.add_journey(jps.JourneyDescription([exit_stage]))

    zones = [
        Zone("Entry Queue",    10, 2, 24, 18, vent=0.5, marshal_points=[]),
        Zone("Passage Mouth",  24, 5, 30, 15, vent=0.8, marshal_points=[]),
        Zone("Narrow Passage", 30, 9, 42, 11, vent=1.6, marshal_points=[]),
    ]
    camera, thermal = Camera(), ThermalCamera(rng)
    sink = HttpSink(args.app_url) if args.app_url else None
    app = VolunteerApp(quiet=args.quiet, sink=sink)
    alerts = AlertManager(app)
    flow = FlowController(sim, rng, journey_exit, exit_stage)
    order = OrderController(sim, rng, flow)
    team = VolunteerTeam(sim, zones, rng, app, alerts, flow, order, enabled=not args.no_volunteers,
                         strategy=args.strategy, compliance=args.compliance)
    vol_ids = team.ids
    meta = make_meta(geometry, zones)
    app.meta(meta)
    viewer = LiveViewer(geometry, zones) if args.live else None
    paced = args.live or args.realtime
    wall_start = time.perf_counter()

    history, frames, rec = [], [], []
    panic_window = (args.panic_at, args.panic_at + 40) if args.panic else None
    panic_agents = set()
    tick = 0
    print(f"Simulating (max {args.t_max:.0f} s) - volunteers {'OFF' if args.no_volunteers else 'ON'} ...")
    while sim.elapsed_time() < args.t_max:
        sim.iterate()
        if sim.iteration_count() % STEPS_PER_TICK:
            continue
        tick += 1
        t = sim.elapsed_time()
        positions = {a.id: a.position for a in sim.agents()}
        mouth = zones[1]

        # panic injection: agents in the mouth zone start pushing -------------
        if panic_window and panic_window[0] <= t < panic_window[0] + 25:
            for aid, p in positions.items():
                if aid not in vol_ids and aid not in panic_agents and mouth.contains(p):
                    ag = sim.agent(aid)
                    ag.model.desired_speed = 2.2
                    ag.model.time_gap = 0.5
                    panic_agents.add(aid)
        elif panic_agents and t >= panic_window[0] + 25:
            for aid in list(panic_agents):
                if aid in positions:
                    ag = sim.agent(aid)
                    ag.model.desired_speed = 1.2
                    ag.model.time_gap = 1.0
            panic_agents.clear()

        flow.step(t, order.free_slots())
        camera.observe(positions, zones, vol_ids)

        for z in zones:
            thermal.read(z)
            if tick % 2 == 0:                       # audio analysed every 2 s
                agit = float(np.clip((z.density - 1.5) / 3.0, 0, 1) * 0.7)
                if panic_window and z is mouth and panic_window[0] <= t < panic_window[1]:
                    agit = 1.0
                x = synth_zone_audio(z.n, agit, rng)
                z.spl, hb, burst = audio_features(x)
                z.audio_state, z.audio_score = classify_audio(z.spl, hb, burst)
            evaluate_risk(z)

        alerts.update(t, zones)
        for a in alerts.new_alerts:
            team.dispatch(a, t, positions)
        for a in alerts.escalated:                  # CRITICAL -> call in the remaining volunteers
            team.dispatch(a, t, positions)
        team.update(t, positions)
        order.update(t, positions, vol_ids, zones[2].density)

        queued_ids = order.queued_ids()
        history.append({"t": t, "backlog": flow.backlog, "held": len(queued_ids), "gate": flow.mode,
                        "order": order.mode, "released_per_s": order.last_rate,
                        "inside": len(positions) - len(vol_ids),
                        **{f"{z.name}|{k}": v for z in zones for k, v in {
                            "n": z.n, "density": z.density, "speed": z.speed, "risk": z.risk,
                            "temp": z.temp, "peak_temp": z.peak_temp, "rh": z.rh, "heat_index": z.heat_index,
                            "heat_level": z.heat_level, "audio_state": z.audio_state,
                            "audio_score": z.audio_score, "spl": z.spl}.items()},
                        "alerts_active": len(alerts.active)})

        vols_now = [[v["name"], round(positions[v["id"]][0], 1), round(positions[v["id"]][1], 1), v["status"], v["role"]]
                    for v in team.vols if v["id"] in positions]
        if tick % args.rec_every == 0 or sink:
            ags = []
            for aid, p in positions.items():
                if aid in vol_ids:
                    continue
                ags += [aid, int(round(p[0] * 10)), int(round(p[1] * 10)), 1 if aid in queued_ids else 0]
            snap = {"t": t, "gate": flow.mode, "order": order.mode, "backlog": round(flow.backlog),
                    "queued": len(queued_ids), "inside": len(positions) - len(vol_ids),
                    "alerts": len(alerts.active),
                    "zones": [[z.risk, round(z.density, 2), z.n, round(z.temp, 1), round(z.heat_index, 1), z.audio_state]
                              for z in zones],
                    "vols": vols_now, "agents": ags}
            if tick % args.rec_every == 0:
                rec.append(snap)
            app.status(snap)
        if tick % args.frame_every == 0:
            frames.append({
                "t": t, "gate": f"{flow.mode}/{order.mode}", "backlog": flow.backlog,
                "peds": np.array([p for i, p in positions.items() if i not in vol_ids and i not in queued_ids]).reshape(-1, 2),
                "held": np.array([positions[i] for i in queued_ids if i in positions]).reshape(-1, 2),
                "vols": [(positions[v["id"]], v["status"], v["name"]) for v in team.vols if v["id"] in positions],
                "zones": [(z.name, z.risk, z.density, z.temp, z.heat_index, z.audio_state, z.n) for z in zones],
                "alerts": len(alerts.active)})
        if viewer is not None:
            viewer.update(t, positions, vol_ids, {i: positions[i] for i in queued_ids if i in positions},
                          zones, f"{flow.mode}/{order.mode}", flow.backlog, len(alerts.active))
        if paced:
            remaining = (t / args.speed) - (time.perf_counter() - wall_start)
            if remaining > 0:
                time.sleep(remaining)
        if t > ARRIVAL_END and flow.backlog < 1 and len(positions) <= len(vol_ids):
            break
        if tick % 60 == 0:
            print(f"  t={t:5.0f}s  inside={len(positions) - len(vol_ids):4d}  backlog={flow.backlog:5.0f}  "
                  f"gate={flow.mode:<7} order={order.mode:<6} inline={len(queued_ids):3d} "
                  f"risk={[LEVELS[z.risk][:4] for z in zones]}")
    if viewer is not None:
        viewer.close()

    # ------------------------------------------------------------------ outputs
    import pandas as pd
    df = pd.DataFrame(history)
    df.to_csv(out / "timeseries.csv", index=False)
    (out / "volunteer_app_feed.json").write_text(json.dumps(app.feed, indent=2))
    (out / "recording.json").write_text(json.dumps({"meta": meta, "frames": rec, "feed": app.feed},
                                                    separators=(",", ":")))
    summary = {
        "volunteers": not args.no_volunteers,
        "sim_duration_s": float(df.t.iloc[-1]),
        "peak_inside": int(df.inside.max()),
        "alerts": [{"id": a.id, "zone": a.zone, "raised": a.t_raised, "dispatched": a.t_dispatch,
                    "on_scene": a.t_on_scene, "resolved": a.t_resolved,
                    "response_time_s": None if a.t_on_scene is None else round(a.t_on_scene - a.t_raised, 1),
                    "time_to_resolve_s": None if a.t_resolved is None else round(a.t_resolved - a.t_raised, 1)}
                   for a in alerts.alerts],
        "zones": {z.name: {"peak_density": round(float(df[f"{z.name}|density"].max()), 2),
                           "seconds_at_HIGH_or_above": int((df[f"{z.name}|risk"] >= HIGH).sum()),
                           "peak_temp_C": round(float(df[f"{z.name}|temp"].max()), 1),
                           "peak_heat_index_C": round(float(df[f"{z.name}|heat_index"].max()), 1)} for z in zones},
        "people_released_through_lines": order.released_total,
        "unresolved_alerts": [a.id for a in alerts.active.values()],
    }
    (out / "summary.json").write_text(json.dumps(summary, indent=2))
    print("\nSUMMARY\n" + json.dumps(summary, indent=2))

    if not args.no_plots:
        from temple_viz import plot_dashboard, render_gif
        plot_dashboard(df, zones, alerts.alerts, out / "dashboard.png")
        if not args.no_gif:
            render_gif(frames, geometry, zones, out / "simulation.gif")
    if not args.no_3d:
        from temple_3d import build_html
        build_html(json.loads((out / "recording.json").read_text()), out / "temple_3d.html")
        print(f"3D viewer: {(out / 'temple_3d.html').resolve()}")
    print(f"\nOutputs written to {out.resolve()}")
    return summary


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="output")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--t-max", type=float, default=900)
    ap.add_argument("--panic", action="store_true", help="inject a panic episode at the passage mouth")
    ap.add_argument("--panic-at", type=float, default=140)
    ap.add_argument("--no-volunteers", action="store_true", help="baseline without human response")
    ap.add_argument("--strategy", choices=["auto", "lines", "spread"], default="auto",
                    help="what the volunteers do: form lines, disperse, or auto (disperse first if CRITICAL/panic)")
    ap.add_argument("--compliance", type=float, default=None,
                    help="share of people who obey the marshals (default: grows with number of volunteers on scene)")
    ap.add_argument("--live", action="store_true", help="show a real-time 2D crowd window")
    ap.add_argument("--realtime", action="store_true", help="pace the simulation to the wall clock (for the phone app)")
    ap.add_argument("--speed", type=float, default=1.0, help="simulated seconds per wall second when paced")
    ap.add_argument("--app-url", default=None, help="push alerts/status live to volunteer_server.py, e.g. http://localhost:5000")
    ap.add_argument("--no-gif", action="store_true")
    ap.add_argument("--no-plots", action="store_true")
    ap.add_argument("--no-3d", action="store_true")
    ap.add_argument("--quiet", action="store_true")
    ap.add_argument("--frame-every", type=int, default=3, help="GIF frame every N seconds")
    ap.add_argument("--rec-every", type=int, default=2, help="3D / app recording every N seconds")
    run(ap.parse_args())
