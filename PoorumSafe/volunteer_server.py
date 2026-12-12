#!/usr/bin/env python3
"""Volunteer alert server  +  phone web-app host.

Live with the simulation (terminal 1 then terminal 2):
    python volunteer_server.py                                  # http://<this-pc-ip>:5000  (open on phones, same Wi-Fi)
    python temple_crowd_sim.py --realtime --app-url http://localhost:5000

Demo without running JuPedSim (replays a finished run in real time):
    python volunteer_server.py --replay output/recording.json --speed 4 --loop

Endpoints
    GET  /                 the volunteer app (volunteer_app.html)
    GET  /3d               LIVE 3-D digital twin (needs temple_3d.py next to this file)
    GET  /api/poll?since=N new feed messages + latest crowd snapshot (the app polls this every second)
    POST /api/push         simulation -> alert / dispatch / resolved messages
    POST /api/status       simulation -> crowd snapshot (positions, zones, volunteers)
    POST /api/meta         simulation -> floor-plan geometry (also starts a fresh session)
    POST /api/ack          app -> {"alert_id":1,"volunteer":"V1","action":"ACK|ON_MY_WAY|ON_SCENE"}

Deployment note: replace the in-memory store with Redis/Postgres, put the app behind HTTPS (needed for
phone notifications / service-workers) and swap polling for WebSocket or FCM push.
"""
from __future__ import annotations

import argparse
import collections
import json
import pathlib
import socket
import threading
import time

from flask import Flask, jsonify, request, send_file

HERE = pathlib.Path(__file__).resolve().parent
app = Flask(__name__)
LOCK = threading.Lock()
STATE = {"seq": 0, "feed": [], "status": None, "meta": None, "session": 1,
         "frames": collections.deque(maxlen=40)}      # recent snapshots -> live 3D viewer


def _reset(meta=None):
    with LOCK:
        STATE.update(seq=0, feed=[], status=None, meta=meta, session=STATE["session"] + 1)
        STATE["frames"].clear()


def _set_status(frame):
    with LOCK:
        STATE["status"] = frame
        STATE["frames"].append(frame)


def _add(msg):
    with LOCK:
        STATE["seq"] += 1
        msg["seq"] = STATE["seq"]
        STATE["feed"].append(msg)
        return msg["seq"]


@app.get("/")
def index():
    return send_file(HERE / "volunteer_app.html")


@app.get("/3d")
def view3d():
    """Live 3-D digital twin of the running simulation."""
    with LOCK:
        meta, session = STATE["meta"], STATE["session"]
    if meta is None:
        return ("<meta http-equiv='refresh' content='2'><body style='font:16px system-ui;padding:2em'>"
                "Waiting for the simulation to start ...<br><br>"
                "<code>python temple_crowd_sim.py --realtime --app-url http://localhost:5000</code></body>")
    from temple_3d import live_html
    resp = app.response_class(live_html(meta, session), mimetype="text/html")
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.get("/manifest.webmanifest")
def manifest():
    return jsonify({"name": "Temple Volunteer Alerts", "short_name": "Volunteer", "start_url": "/",
                    "display": "standalone", "background_color": "#0e1420", "theme_color": "#0e1420", "icons": []})


@app.post("/api/push")
def push():
    return jsonify(seq=_add(request.get_json(force=True)))


@app.post("/api/status")
def status():
    _set_status(request.get_json(force=True))
    return jsonify(ok=True)


@app.post("/api/meta")
def meta():
    _reset(request.get_json(force=True))           # a new simulation run starts a fresh session
    return jsonify(ok=True)


@app.post("/api/ack")
def ack():
    d = request.get_json(force=True)
    t = (STATE["status"] or {}).get("t", 0)
    label = {"ACK": "acknowledged", "ON_MY_WAY": "is on the way to", "ON_SCENE": "is on scene at"}.get(d.get("action"), d.get("action"))
    _add({"t": t, "kind": "ACK", "alert_id": d.get("alert_id"), "by": d.get("volunteer", "?"),
          "action": d.get("action"), "title": f"{d.get('volunteer', '?')} {label} alert #{d.get('alert_id')}"})
    return jsonify(ok=True)


@app.post("/api/reset")
def reset():
    _reset()
    return jsonify(ok=True)


@app.get("/api/poll")
def poll():
    since = int(request.args.get("since", 0))
    session = int(request.args.get("session", 0))
    ft = float(request.args.get("ft", -1))
    with LOCK:
        if session != STATE["session"]:
            since = 0                                  # the sim restarted: resend everything
        return jsonify(session=STATE["session"], seq=STATE["seq"], feed=[m for m in STATE["feed"] if m["seq"] > since],
                       status=STATE["status"], frames=[f for f in STATE["frames"] if f["t"] > ft], meta=STATE["meta"] if (since == 0 or session != STATE["session"]) else None)


def replay(path, speed, loop):
    rec = json.loads(pathlib.Path(path).read_text())
    while True:
        _reset(rec["meta"])
        feed, frames, t0, fi, mi = rec["feed"], rec["frames"], time.time(), 0, 0
        end = frames[-1]["t"] if frames else 0
        while True:
            t = (time.time() - t0) * speed
            while mi < len(feed) and feed[mi]["t"] <= t:
                _add(dict(feed[mi]))
                mi += 1
            while fi < len(frames) and frames[fi]["t"] <= t:
                _set_status(frames[fi])
                fi += 1
            if t > end + 5:
                break
            time.sleep(0.2)
        if not loop:
            return
        time.sleep(4)


def lan_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except OSError:
        return "localhost"


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=5000)
    ap.add_argument("--replay", help="recording.json written by temple_crowd_sim.py")
    ap.add_argument("--speed", type=float, default=1.0)
    ap.add_argument("--loop", action="store_true")
    a = ap.parse_args()
    if a.replay:
        threading.Thread(target=replay, args=(a.replay, a.speed, a.loop), daemon=True).start()
    print(f"\n  Volunteer app:  http://localhost:{a.port}   |   on phones (same Wi-Fi):  http://{lan_ip()}:{a.port}"
          f"\n  LIVE 3D view:   http://localhost:{a.port}/3d   |   http://{lan_ip()}:{a.port}/3d\n")
    app.run(host="0.0.0.0", port=a.port, threaded=True, debug=False)
