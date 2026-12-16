#!/usr/bin/env python3
"""Figures for bench/MARKET_MAKING.md from scripts/mm_backtest.py outputs."""
import sys, os, json
import numpy as np
import matplotlib; matplotlib.use("Agg"); import matplotlib.pyplot as plt

D = sys.argv[1] if len(sys.argv) > 1 else "bench/mm"
R = json.load(open(os.path.join(D, "results.json")))
LAT = R["design"]["headline_latency_us"]; REB = R["design"]["rebate"]; FEE = R["design"]["taker_fee"]
lats = R["design"]["latencies_us"]
chrono = lambda d: d[4:] + d[:4]

def net_minutes(fam, lat, rebate):
    z = np.load(os.path.join(D, f"test_minutes_{fam}_{lat}us.npz"))
    days = [str(d) for d in z["days"]]; order = sorted(range(len(days)), key=lambda i: chrono(days[i]))
    x = [np.diff(np.r_[0.0, z["eq"][i]]) + rebate * z["pm"][i] - FEE * z["tm"][i] for i in order]
    return [days[i] for i in order], x

fig, axes = plt.subplots(1, 2, figsize=(11, 4.2))
for ax, fam, col, lab in [(axes[0], "signal", "C0", "Signal-skewed passive quotes"), (axes[1], "naive", "C3", "Naive two-sided maker (no signal)")]:
    days, xs = net_minutes(fam, LAT, REB); _, x0 = net_minutes(fam, LAT, 0.0)
    ax.plot(np.cumsum(np.concatenate(xs)), color=col, lw=1.4, label=f"net, {REB:.3f} USD/share rebate")
    ax.plot(np.cumsum(np.concatenate(x0)), color=col, lw=1.0, ls="--", label="net, no rebate")
    for k in range(1, len(days)): ax.axvline(390 * k, color="grey", lw=0.6, ls=":")
    ax.set_xticks([390 * k + 195 for k in range(len(days))]); ax.set_xticklabels([f"{d[4:]}-{d[:2]}-{d[2:4]}" for d in days], fontsize=7)
    ax.axhline(0, color="grey", lw=0.8); ax.set_ylabel("cumulative net PnL (USD)")
    c = R["test"][f"{fam}_{LAT}us"]["cfg"]
    sub = f"p>{c['theta']}, neutral: {'both' if c['neutral'] else 'none'}, " if fam == "signal" else ""
    ax.set_title(f"{lab}\n{sub}inventory ±{c['qmax']}, timeout {c['timeout']} s, {LAT} µs", fontsize=9)
    ax.legend(fontsize=7)
fig.suptitle("Held-out days (09:30-16:00 ET), settings chosen on the training days only", fontsize=9)
fig.tight_layout(); fig.savefig(os.path.join(D, "heldout_cum_pnl.png"), dpi=150)

fig, axes = plt.subplots(1, 2, figsize=(11, 4.0))
w = 0.2; x = np.arange(len(lats))
for j, (fam, col) in enumerate([("signal", "C0"), ("naive", "C3")]):
    v = [R["test"][f"{fam}_{l}us"]["cents_per_share_net_rebate"] for l in lats]
    v0 = [R["test"][f"{fam}_{l}us"]["cents_per_share_net_no_rebate"] for l in lats]
    axes[0].bar(x + (2 * j - 1.5) * w, v, w, color=col, label=f"{fam}, with rebate")
    axes[0].bar(x + (2 * j - 0.5) * w, v0, w, color=col, alpha=0.45, label=f"{fam}, no rebate")
axes[0].axhline(0, color="grey", lw=0.8); axes[0].set_xticks(x); axes[0].set_xticklabels([f"{l} µs" for l in lats])
axes[0].set_ylabel("net cents per share traded"); axes[0].legend(fontsize=7); axes[0].set_title("Held-out net PnL per share, by latency", fontsize=9)
names = ["half-spread\ncaptured", "rebate", "inventory /\nadverse sel.", "taker cost\n+ fees", "net"]
for j, (fam, col) in enumerate([("signal", "C0"), ("naive", "C3")]):
    t = R["test"][f"{fam}_{LAT}us"]; sh = t["passive_shares"] + t["taker_shares"]
    vals = np.array([t["spread_capture"], t["rebates"], t["inventory_pnl"], t["taker_crossing"] - t["taker_fees"], t["pnl_net_rebate"]]) * 100 / sh
    axes[1].bar(np.arange(5) + (j - 0.5) * 0.38, vals, 0.38, color=col, label=fam)
axes[1].axhline(0, color="grey", lw=0.8); axes[1].set_xticks(np.arange(5)); axes[1].set_xticklabels(names, fontsize=8)
axes[1].set_ylabel("cents per share traded"); axes[1].legend(fontsize=8); axes[1].set_title(f"Where the PnL comes from ({LAT} µs, held-out)", fontsize=9)
fig.tight_layout(); fig.savefig(os.path.join(D, "signal_vs_naive.png"), dpi=150)
print("ok")
