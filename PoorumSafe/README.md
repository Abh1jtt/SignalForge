# Temple crowd digital twin - volunteers that actually fix congestion

temple_crowd_sim.py   merged simulation (replaces temple_crowd_sim.py AND temple_crowd_sim_live.py; use --live)
temple_viz.py         dashboard + GIF (labels updated)
temple_3d.py          builds the 3D viewer (temple_3d.html) from out/recording.json
volunteer_server.py   alert server for the phone app (Flask)
volunteer_app.html    the volunteer app (served by the server)
three.min.js          optional: if next to temple_3d.py the 3D viewer is fully offline, else it loads three.js from a CDN

## Run
pip install -r requirements.txt
python temple_crowd_sim.py                         # volunteers form lines / disperse; writes output/ incl. temple_3d.html
python temple_crowd_sim.py --no-volunteers         # baseline (no human response)
python temple_crowd_sim.py --panic --panic-at 100  # panic -> volunteers DISPERSE first, then re-form lines
python temple_crowd_sim.py --strategy lines|spread|auto   --compliance 0.8
python temple_crowd_sim.py --live                  # real-time 2D window

## Volunteer app (live)
python volunteer_server.py                         # open http://<pc-ip>:5000 on phones (same Wi-Fi)
python temple_crowd_sim.py --realtime --app-url http://localhost:5000
## Volunteer app (demo, no JuPedSim needed)
python volunteer_server.py --replay demo_output/recording.json --speed 4 --loop

## 3D
open output/temple_3d.html   (drag = rotate, right-drag/shift = pan, wheel/pinch = zoom)
python temple_3d.py output/recording.json output/temple_3d.html    # rebuild from a recording
