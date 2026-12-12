"""Plots + animation for the temple crowd simulation."""
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.animation import FuncAnimation, PillowWriter
from matplotlib.patches import Rectangle, Polygon as MplPolygon
import numpy as np

LEVELS = ["NORMAL", "MODERATE", "HIGH", "CRITICAL"]
COL = ["#2e9e44", "#e6b800", "#e03a2f", "#7a0f6b"]
AUDIO_COL = {"CALM": "#2e9e44", "AGITATED": "#e6b800", "PANIC": "#7a0f6b"}


def plot_dashboard(df, zones, alerts, path):
    fig, ax = plt.subplots(5, 1, figsize=(12, 13), sharex=True)
    t = df.t
    zc = ["#1f77b4", "#d62728", "#2ca02c"]

    for z, c in zip(zones, zc):
        ax[0].plot(t, df[f"{z.name}|density"], label=z.name, color=c)
    for y, lab, col in [(1.5, "MODERATE", COL[1]), (2.5, "HIGH", COL[2]), (3.5, "CRITICAL", COL[3])]:
        ax[0].axhline(y, ls="--", lw=0.8, color=col)
        ax[0].text(t.iloc[-1], y, f" {lab}", va="bottom", ha="right", fontsize=8, color=col)
    ax[0].set_ylabel("Density [p/m²]\n(CCTV)")
    ax[0].legend(loc="upper left", fontsize=8)

    for z, c in zip(zones, zc):
        ax[1].step(t, df[f"{z.name}|risk"], where="post", label=z.name, color=c)
    ax[1].set_yticks(range(4)); ax[1].set_yticklabels(LEVELS); ax[1].set_ylabel("Risk level")
    ax[1].set_ylim(-0.2, 3.3)

    for z, c in zip(zones, zc):
        ax[2].plot(t, df[f"{z.name}|temp"], color=c, label=f"{z.name} air temp")
    ax2 = ax[2].twinx()
    for z, c in zip(zones, zc):
        ax2.plot(t, df[f"{z.name}|heat_index"], color=c, ls=":", lw=1.2)
    ax2.axhline(41, color="#e03a2f", lw=0.7, ls="--")
    ax2.text(t.iloc[0], 41, " heat-index 41 °C: dehydration / heat-stroke risk", fontsize=8, color="#e03a2f", va="bottom")
    ax[2].set_ylabel("Thermal cam [°C]\n(solid=air, dotted=heat index →)")
    ax2.set_ylabel("Heat index [°C]")

    for z, c in zip(zones, zc):
        ax[3].plot(t, df[f"{z.name}|audio_score"], color=c, label=z.name)
    ax[3].axhline(0.3, ls="--", lw=0.8, color=COL[1]); ax[3].axhline(0.6, ls="--", lw=0.8, color=COL[3])
    ax[3].text(t.iloc[0], 0.31, " AGITATED", fontsize=8, color=COL[1]); ax[3].text(t.iloc[0], 0.61, " PANIC", fontsize=8, color=COL[3])
    ax[3].set_ylabel("Audio distress\nscore"); ax[3].set_ylim(0, 1)

    ax[4].plot(t, df.inside, label="people inside", color="k")
    ax[4].plot(t, df.backlog, label="waiting outside gate", color="grey")
    ax[4].plot(t, df.held, label="in volunteer-formed lines", color="#1f77b4")
    ax[4].set_ylabel("Persons"); ax[4].legend(fontsize=8, loc="upper left"); ax[4].set_xlabel("Time [s]")

    for a in ax:
        a.axvspan(0, 60, color="#2e9e44", alpha=0.07)
        a.axvspan(60, 180, color="#e03a2f", alpha=0.07)
    ax[0].text(30, ax[0].get_ylim()[1] * 0.9, "controlled", ha="center", fontsize=9)
    ax[0].text(120, ax[0].get_ylim()[1] * 0.9, "festival surge", ha="center", fontsize=9)
    for al in alerts:
        for a in ax:
            a.axvline(al.t_raised, color="red", lw=1.2)
            if al.t_on_scene is not None:
                a.axvline(al.t_on_scene, color="#1f77b4", lw=1.2, ls="-.")
            if al.t_resolved is not None:
                a.axvline(al.t_resolved, color="green", lw=1.2)
        ax[1].text(al.t_raised, 3.05, f" ALERT #{al.id}", color="red", fontsize=8, rotation=90, va="top")
        if al.t_on_scene is not None:
            ax[1].text(al.t_on_scene, 3.05, " volunteers on scene", color="#1f77b4", fontsize=8, rotation=90, va="top")
        if al.t_resolved is not None:
            ax[1].text(al.t_resolved, 3.05, " RESOLVED", color="green", fontsize=8, rotation=90, va="top")
    ax[0].set_title("Temple crowd-management system  -  red = alert raised, blue = volunteers on scene, green = RESOLVED")
    fig.tight_layout()
    fig.savefig(path, dpi=110)
    plt.close(fig)


def render_gif(frames, geometry, zones, path):
    fig, ax = plt.subplots(figsize=(13, 5.6))
    ax.set_aspect("equal")
    ax.set_xlim(-1, 53); ax.set_ylim(-1, 22.5)
    ax.axis("off")
    xs, ys = geometry.exterior.xy
    ax.add_patch(MplPolygon(list(zip(xs, ys)), fc="#f4efe6", ec="k", lw=2))
    ax.text(15, 20.7, "COURTYARD", ha="center", fontsize=9, color="grey")
    ax.text(36, 12.2, "NARROW PASSAGE", ha="center", fontsize=8, color="grey")
    ax.text(47, 16.8, "SANCTUM", ha="center", fontsize=9, color="grey")
    ax.text(0.5, -0.8, "GATE ->", fontsize=8, color="grey")
    zrects = []
    for z in zones:
        r = Rectangle((z.x0, z.y0), z.x1 - z.x0, z.y1 - z.y0, fc="green", alpha=0.18, ec="k", lw=0.6, ls="--")
        ax.add_patch(r)
        zrects.append(r)
    peds = ax.scatter([], [], s=9, c="#444")
    held = ax.scatter([], [], s=9, c="#1f77b4")
    vols = ax.scatter([], [], s=70, marker="^", c="#00b3ff", ec="k", zorder=5)
    vtext = [ax.text(0, 0, "", fontsize=7, zorder=6) for _ in range(4)]
    ztext = [ax.text(0, 0, "", fontsize=7.5, ha="center", va="bottom", zorder=7,
                     bbox=dict(boxstyle="round,pad=0.2", fc="white", ec="k", lw=0.5, alpha=0.9)) for _ in zones]
    title = ax.text(0, 22, "", fontsize=11, weight="bold", va="top")
    banner = ax.text(52.5, 22, "", fontsize=11, weight="bold", ha="right", va="top")
    # label positions (stagger so they do not overlap)
    label_xy = {zones[0].name: (17, 18.2), zones[1].name: (28, 15.4), zones[2].name: (36, 12.8)}

    def update(i):
        f = frames[i]
        peds.set_offsets(f["peds"] if len(f["peds"]) else np.empty((0, 2)))
        held.set_offsets(f["held"] if len(f["held"]) else np.empty((0, 2)))
        vp = [v[0] for v in f["vols"]]
        vols.set_offsets(np.array(vp).reshape(-1, 2) if vp else np.empty((0, 2)))
        for k, tx in enumerate(vtext):
            if k < len(f["vols"]):
                tx.set_position((f["vols"][k][0][0] + 0.4, f["vols"][k][0][1] + 0.4)); tx.set_text(f["vols"][k][2])
            else:
                tx.set_text("")
        for r, tx, z in zip(zrects, ztext, f["zones"]):
            name, risk, dens, temp, hi, audio, n = z
            r.set_facecolor(COL[risk]); r.set_alpha(0.28 if risk else 0.12)
            tx.set_position(label_xy[name])
            tx.set_text(f"{name}: {LEVELS[risk]}\n{n} ppl  {dens:.1f}/m²\n{temp:.1f}°C (HI {hi:.0f})  audio {audio}")
            tx.get_bbox_patch().set_edgecolor(COL[risk]); tx.get_bbox_patch().set_linewidth(2 if risk >= 2 else 0.6)
        title.set_text(f"t = {f['t']:.0f} s   gate/order: {f['gate']}   waiting outside: {f['backlog']:.0f}   in line: {len(f['held'])}")
        if f["alerts"]:
            banner.set_text("● VOLUNTEER ALERT ACTIVE"); banner.set_color("#e03a2f")
        else:
            banner.set_text("system normal"); banner.set_color("#2e9e44")
        return []

    anim = FuncAnimation(fig, update, frames=len(frames), blit=False)
    anim.save(path, writer=PillowWriter(fps=8), dpi=65)
    plt.close(fig)
