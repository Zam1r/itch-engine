#!/usr/bin/env python3
"""Figures for bench/BACKTEST.md from scripts/backtest.py outputs."""
import sys, os, json
import numpy as np, pandas as pd
import matplotlib; matplotlib.use("Agg"); import matplotlib.pyplot as plt

D = sys.argv[1] if len(sys.argv) > 1 else "bench/backtest"
R = json.load(open(os.path.join(D, "results.json")))
days = list(R["days"])
minutes = np.arange(210)
labels = [f"{12 + (30 + m) // 60}:{(30 + m) % 60:02d}" for m in range(0, 211, 30)]

fig, axes = plt.subplots(1, 2, figsize=(11, 4.2), sharey=False)
for ax, key, title in [(axes[0], "taker_0us", "Taker, 0 µs latency"), (axes[1], "maker_0us", "Maker entry / taker exit, 0 µs")]:
    p = R["selected"][key]["params"]
    for date in days:
        z = np.load(os.path.join(D, f"minutes_{key}_{date}.npz"))
        l, = ax.plot(minutes, np.cumsum(z["net"]), lw=1.4, label=f"{date[:2]}/{date[2:4]}/{date[4:]} net")
        ax.plot(minutes, np.cumsum(z["mid"]), lw=0.9, ls="--", color=l.get_color())
    ax.axhline(0, color="grey", lw=0.8)
    ax.set_xticks(range(0, 211, 30)); ax.set_xticklabels(labels, fontsize=8)
    ax.set_xlabel("time (ET), out-of-sample afternoon"); ax.set_ylabel("cumulative PnL ($)")
    ax.set_title(f"{title}: p>{p['theta']:.2f}, exit {p['exit']}" + (f", order life {p['life']}" if key.startswith("maker") else ""), fontsize=9)
    ax.legend(fontsize=7, title="solid: net of spread+fees, dashed: at mid", title_fontsize=7)
fig.tight_layout(); fig.savefig(os.path.join(D, "cum_pnl.png"), dpi=150)

c = pd.read_csv(os.path.join(D, "latency_curve.csv"))
x = c.latency_us.replace(0, 0.3)
fig, ax = plt.subplots(figsize=(6.5, 4.2))
ax.plot(x, c.c_mid, "o-", label="PnL at mid (signal edge)")
ax.plot(x, c.c_spread, "s-", label="after crossing the spread")
ax.plot(x, c.c_net, "^-", label="after spread and $0.003/share fees")
ax.axhline(0, color="grey", lw=0.8)
ax.set_xscale("log"); ax.set_xticks(x); ax.set_xticklabels(["0"] + [str(v) for v in c.latency_us[1:]], fontsize=8)
ax.set_xlabel("latency between book state and fill (µs)"); ax.set_ylabel("cents per share traded (round trip)")
p = R["selected"]["taker_0us"]["params"]
ax.set_title(f"Taker strategy (p>{p['theta']:.2f}, exit {p['exit']}), afternoons, {len(days)} day(s)", fontsize=9)
ax.legend(fontsize=8); fig.tight_layout(); fig.savefig(os.path.join(D, "pnl_vs_latency.png"), dpi=150)
print("ok")
