#!/usr/bin/env python3
"""Cost-aware backtest of the L1 queue-imbalance signal (bench/BACKTEST.md).

Reuses the imbalance study exactly: same top-of-book event files written by
itch_features, same event cleaning (scripts/imbalance_study.py: load/features),
same per-symbol logistic model on L1 imbalance I1 fitted on 09:30-12:30 ET.
Trading is evaluated only on 12:30-16:00 ET. Strategy parameters (probability
threshold, exit rule, maker order lifetime) are chosen on the morning only, at
each latency separately, by total morning net PnL; the afternoon is then run once.

Execution model (per symbol, at most one position of SIZE shares, long or short):
  * decision on an observed top-of-book state at time t (event i);
  * taker: fill at the quoted ask (buy) / bid (sell) of the book state in force at
    t + latency (the last event with ts <= t + latency); full SIZE at the touch;
  * exit rule: at the first mid change after the entry fill ("next_move"), or a
    fixed hold of 1 s / 10 s / 60 s; the exit is also a taker order, filled at the
    opposite touch of the book state at (exit decision time + latency);
  * maker variant: post a limit at the same-side touch seen at t, live from
    t + latency until t + lifetime + latency. Conservative fill rule: filled
    only when the opposite touch reaches our price (ask <= our bid), which in a
    price-time-priority book implies every order at our price, including ours at
    the back of the queue, has been executed. Exit as a taker (as above);
  * no new entries in the last 60 s of a window; any open position is closed at
    the last quote before the window end (flat at 16:00, and at 12:30 when tuning);
  * fees: taker $0.0030/share per side (NASDAQ remove-liquidity fee), maker
    rebate $0.0020/share (a lower-tier add-liquidity credit). SEC fee and FINRA
    TAF on sales are not included (around $0.0001/share at these prices).
PnL decomposition: "mid" = mid-to-mid PnL between the entry and exit fill states
(pure signal edge, no spread), "spread" = at the actual quotes, "net" = spread - fees.
"""
import sys, os, json, time, argparse
import numpy as np, pandas as pd
from numba import njit
from sklearn.linear_model import LogisticRegression

HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
_argv = sys.argv; sys.argv = [_argv[0], "data/features", "bench/imbalance"]
import imbalance_study as S          # load(), features(), split constants
sys.argv = _argv

NS = S.NS; US = 1000
OPEN, SPLIT, CLOSE = S.OPEN, S.SPLIT, S.CLOSE
SIZE = 100
TAKER_FEE = 0.0030
MAKER_REBATE = 0.0020
LATS_US = [0, 10, 100, 1000]
LAT_CURVE_US = [0, 1, 5, 10, 50, 100, 250, 500, 1000, 5000]
THETAS = [0.55, 0.60, 0.65, 0.70, 0.75, 0.80, 0.85]
EXITS = {"next_move": 0, "hold_1s": 1 * NS, "hold_10s": 10 * NS, "hold_60s": 60 * NS}
LIFETIMES = {"100ms": NS // 10, "1s": NS}
BOOT = 2000; BLOCK_MIN = 5; SEED = 20190130
MIN_PER_YEAR = 252 * 390

@njit(cache=True)
def _idx_at(ts, k, T):
    n = len(ts)
    while k + 1 < n and ts[k + 1] <= T:
        k += 1
    return k

@njit(cache=True)
def _exit(ts, mid2, e, t1, mode, hold, lat):
    n = len(ts)
    if mode == 0:
        j = e + 1
        while j < n and mid2[j] == mid2[e]:
            j += 1
        tdec = ts[j] if j < n else t1
    else:
        tdec = ts[e] + hold
    if tdec > t1 - 1:
        tdec = t1 - 1
    x = _idx_at(ts, e, tdec + lat)
    while x > e and ts[x] >= t1:
        x -= 1
    return x

@njit(cache=True)
def taker(ts, bp, ap, p, t0, t1, theta, lat, mode, hold, out):
    n = len(ts); mid2 = bp + ap
    i = np.searchsorted(ts, t0); m = 0
    while i < n and ts[i] < t1 - 60_000_000_000:
        side = 1 if p[i] > theta else (-1 if p[i] < 1.0 - theta else 0)
        if side == 0:
            i += 1; continue
        e = _idx_at(ts, i, ts[i] + lat)
        x = _exit(ts, mid2, e, t1, mode, hold, lat)
        out[m, 0] = i; out[m, 1] = e; out[m, 2] = x; out[m, 3] = side; m += 1
        i = x + 1
    return m

@njit(cache=True)
def maker(ts, bp, ap, p, t0, t1, theta, lat, life, mode, hold, out):
    n = len(ts); mid2 = bp + ap
    i = np.searchsorted(ts, t0); m = 0
    while i < n and ts[i] < t1 - 60_000_000_000:
        side = 1 if p[i] > theta else (-1 if p[i] < 1.0 - theta else 0)
        if side == 0:
            i += 1; continue
        px = bp[i] if side == 1 else ap[i]
        a = _idx_at(ts, i, ts[i] + lat)
        tc = ts[i] + life + lat
        f = -1; k = a + 1
        if not ((side == 1 and ap[a] <= px) or (side == -1 and bp[a] >= px)):   # marketable on arrival: skip
            while k < n and ts[k] <= tc and ts[k] < t1:
                if (side == 1 and ap[k] <= px) or (side == -1 and bp[k] >= px):
                    f = k; break
                k += 1
        if f < 0:
            while k < n and ts[k] <= tc:
                k += 1
            i = max(k, i + 1); continue
        x = _exit(ts, mid2, f, t1, mode, hold, lat)
        out[m, 0] = i; out[m, 1] = f; out[m, 2] = x; out[m, 3] = side; m += 1
        i = x + 1
    return m

def prep_symbol(path):
    r, ok = S.load(path)
    df = S.features(r, ok)
    rr = r[ok]
    tr = df[(df.ts < SPLIT) & (df.y != 0) & (df.t_next < SPLIT)]
    te = df[(df.ts >= SPLIT) & (df.y != 0)]
    if len(tr) < 1000 or len(te) < 1000:
        return None
    m = LogisticRegression(C=1.0, max_iter=1000).fit(tr[["I1"]].values, (tr["y"] > 0).astype(int).values)
    p = m.predict_proba(df[["I1"]].values)[:, 1]
    acc = float(((p[te.index.values] > 0.5) == (te["y"].values > 0)).mean())
    return dict(ts=df["ts"].values.astype(np.int64), bp=rr["bp"].astype(np.int64), ap=rr["ap"].astype(np.int64),
                bq=rr["bq"][:, 0].astype(np.int64), aq=rr["aq"][:, 0].astype(np.int64), p=p,
                n_test=len(te), acc_test=acc)

def run(d, strat, theta, mode, hold, lat_ns, life, t0, t1):
    ts, bp, ap = d["ts"], d["bp"], d["ap"]
    out = np.empty((max(16, len(ts) // 2 + 16), 4), dtype=np.int64)
    if strat == "taker":
        m = taker(ts, bp, ap, d["p"], t0, t1, theta, lat_ns, mode, hold, out)
    else:
        m = maker(ts, bp, ap, d["p"], t0, t1, theta, lat_ns, life, mode, hold, out)
    o = out[:m]; i, e, x, s = o[:, 0], o[:, 1], o[:, 2], o[:, 3]
    mid = (bp + ap) / 2.0
    if strat == "taker":
        px_in = np.where(s > 0, ap[e], bp[e]).astype(float)
        fee = 2 * TAKER_FEE * SIZE * np.ones(m)
        thin = np.where(s > 0, d["aq"][e], d["bq"][e]) < SIZE
    else:
        px_in = np.where(s > 0, bp[i], ap[i]).astype(float)
        fee = (TAKER_FEE - MAKER_REBATE) * SIZE * np.ones(m)
        thin = np.zeros(m, bool)
    px_out = np.where(s > 0, bp[x], ap[x]).astype(float)
    g_mid = s * (mid[x] - mid[e]) * SIZE / 1e4
    g_spr = s * (px_out - px_in) * SIZE / 1e4
    return pd.DataFrame({"t_dec": ts[i], "t_in": ts[e], "t_out": ts[x], "side": s,
                         "mid": g_mid, "spread": g_spr, "net": g_spr - fee,
                         "notional": (px_in + px_out) * SIZE / 1e4, "thin_touch": thin})

def grid(day_data, strat, lat_ns, t0, t1):
    rows = []
    lifes = list(LIFETIMES.items()) if strat == "maker" else [("-", 0)]
    for theta in THETAS:
        for ename, hold in EXITS.items():
            mode = 0 if ename == "next_move" else 1
            for lname, life in lifes:
                tot = np.zeros(4)
                for d in day_data.values():
                    t = run(d, strat, theta, mode, hold, lat_ns, life, t0, t1)
                    tot += [len(t), t["mid"].sum(), t["spread"].sum(), t["net"].sum()]
                rows.append(dict(strategy=strat, theta=theta, exit=ename, life=lname, latency_us=lat_ns // US,
                                 trades=int(tot[0]), pnl_mid=tot[1], pnl_spread=tot[2], pnl_net=tot[3]))
    return pd.DataFrame(rows)

def all_trades(day_data, strat, theta, ename, lname, lat_ns, t0, t1):
    mode = 0 if ename == "next_move" else 1
    life = LIFETIMES.get(lname, 0)
    parts = []
    for s, d in day_data.items():
        t = run(d, strat, theta, mode, EXITS[ename], lat_ns, life, t0, t1); t["symbol"] = s; parts.append(t)
    return pd.concat(parts, ignore_index=True)

def minute_pnl(tr, col="net"):
    b = ((tr["t_out"].values - SPLIT) // (60 * NS)).clip(0, 209)
    return np.bincount(b, weights=tr[col].values, minlength=210)

def sharpe(x):
    sd = x.std(ddof=1)
    return float(x.mean() / sd * np.sqrt(MIN_PER_YEAR)) if sd > 0 else float("nan")

def block_boot(x, rng, stat):
    n = len(x); nb = int(np.ceil(n / BLOCK_MIN)); vals = []
    for _ in range(BOOT):
        st = rng.integers(0, n - BLOCK_MIN + 1, nb)
        idx = (st[:, None] + np.arange(BLOCK_MIN)).ravel()[:n]
        vals.append(stat(x[idx]))
    return [float(np.nanpercentile(vals, 2.5)), float(np.nanpercentile(vals, 97.5))]

def summarise(tr, mins, rng):
    n = len(tr); sh = max(1, n) * SIZE
    return dict(trades=n, shares_traded=int(2 * n * SIZE), notional_traded=float(tr["notional"].sum()),
                pnl_mid=float(tr["mid"].sum()), pnl_spread=float(tr["spread"].sum()), pnl_net=float(tr["net"].sum()),
                fees=float((tr["spread"] - tr["net"]).sum()),
                cents_per_share_mid=float(100 * tr["mid"].sum() / sh), cents_per_share_spread=float(100 * tr["spread"].sum() / sh),
                cents_per_share_net=float(100 * tr["net"].sum() / sh),
                net_bp_of_notional=float(1e4 * tr["net"].sum() / max(1e-9, tr["notional"].sum())),
                hit_rate_mid=float((tr["mid"] > 0).mean()) if n else float("nan"),
                hit_rate_net=float((tr["net"] > 0).mean()) if n else float("nan"),
                frac_touch_below_size=float(tr["thin_touch"].mean()) if n else float("nan"),
                median_hold_ms=float(np.median(tr["t_out"] - tr["t_in"]) / 1e6) if n else float("nan"),
                sharpe_intraday_ann=sharpe(mins), sharpe_ci95=block_boot(mins, rng, sharpe),
                pnl_net_ci95=block_boot(mins, rng, lambda v: v.sum()),
                minutes=len(mins))

def main():
    ap_ = argparse.ArgumentParser()
    ap_.add_argument("--day", action="append", required=True, help="DATE:features_dir")
    ap_.add_argument("--out", default="bench/backtest")
    a = ap_.parse_args(); os.makedirs(a.out, exist_ok=True)
    rng = np.random.default_rng(SEED); t_start = time.time()
    results = {"assumptions": dict(size_shares=SIZE, taker_fee_per_share=TAKER_FEE, maker_rebate_per_share=MAKER_REBATE,
               thetas=THETAS, exits=list(EXITS), maker_lifetimes=list(LIFETIMES), latencies_us=LATS_US,
               sharpe="per-minute net PnL over the 12:30-16:00 test window(s), mean/sd*sqrt(252*390); "
                      "95%% CI from a moving-block bootstrap of minutes (block %d min, %d reps)" % (BLOCK_MIN, BOOT),
               selection="theta/exit/lifetime chosen per latency by total morning (09:30-12:30) net PnL over all days"),
               "days": {}, "selected": {}}
    days = {}
    for spec in a.day:
        date, ddir = spec.split(":", 1); dd = {}
        for f in sorted(os.listdir(ddir)):
            if f.endswith(".bin") and os.path.getsize(os.path.join(ddir, f)) > 0:
                d = prep_symbol(os.path.join(ddir, f))
                if d is not None: dd[f[:-4]] = d
        n = sum(d["n_test"] for d in dd.values()); acc = sum(d["acc_test"] * d["n_test"] for d in dd.values()) / n
        results["days"][date] = dict(symbols=len(dd), test_events=int(n), test_accuracy_I1=float(acc))
        print(f"{date}: {len(dd)} symbols, {n:,} test events, I1 accuracy {acc:.4f}  ({time.time()-t_start:.0f}s)", flush=True)
        days[date] = dd
    first = next(iter(days))
    grids = []
    def pooled_grid(strat, lat, t0, t1, label):
        gs = [grid(dd, strat, lat * US, t0, t1) for dd in days.values()]
        g = gs[0].copy()
        for c in ["trades", "pnl_mid", "pnl_spread", "pnl_net"]: g[c] = sum(x[c] for x in gs)
        g["window"] = label
        return g
    for strat in ["taker", "maker"]:
        for lat in LATS_US:
            g = pooled_grid(strat, lat, OPEN, SPLIT, "morning (selection)")
            gt = pooled_grid(strat, lat, SPLIT, CLOSE, "afternoon (not used for selection)")
            grids += [g, gt]
            best = g.sort_values("pnl_net", ascending=False).iloc[0]
            key = f"{strat}_{lat}us"
            sel = dict(theta=float(best.theta), exit=best.exit, life=best.life, morning_pnl_net=float(best.pnl_net),
                       morning_trades=int(best.trades))
            per_day = {}; all_min = []; all_tr = []
            for date, dd in days.items():
                tr = all_trades(dd, strat, sel["theta"], sel["exit"], sel["life"], lat * US, SPLIT, CLOSE)
                mins = minute_pnl(tr); all_min.append(mins); all_tr.append(tr)
                per_day[date] = summarise(tr, mins, rng)
                np.savez(os.path.join(a.out, f"minutes_{key}_{date}.npz"), net=mins,
                         mid=minute_pnl(tr, "mid"), spread=minute_pnl(tr, "spread"))
            pooled = summarise(pd.concat(all_tr, ignore_index=True), np.concatenate(all_min), rng)
            results["selected"][key] = dict(params=sel, per_day=per_day, pooled=pooled)
            print(f"{key}: sel {sel} | pooled trades {pooled['trades']:,} mid {pooled['pnl_mid']:,.0f} "
                  f"spread {pooled['pnl_spread']:,.0f} net {pooled['pnl_net']:,.0f} USD, sharpe {pooled['sharpe_intraday_ann']:.1f} "
                  f"({time.time()-t_start:.0f}s)", flush=True)
    G = pd.concat(grids, ignore_index=True); G.to_csv(os.path.join(a.out, "grid.csv"), index=False)
    s0 = results["selected"]["taker_0us"]["params"]; curve = []
    for lat in LAT_CURVE_US:
        tr = pd.concat([all_trades(dd, "taker", s0["theta"], s0["exit"], "-", lat * US, SPLIT, CLOSE) for dd in days.values()])
        sh = max(1, len(tr)) * SIZE
        curve.append(dict(latency_us=lat, trades=len(tr), c_mid=100 * tr["mid"].sum() / sh,
                          c_spread=100 * tr["spread"].sum() / sh, c_net=100 * tr["net"].sum() / sh, pnl_net=tr["net"].sum()))
    curve = pd.DataFrame(curve); curve.to_csv(os.path.join(a.out, "latency_curve.csv"), index=False)
    results["latency_curve_taker_cfg0"] = curve.to_dict(orient="list")
    for strat in ["taker", "maker"]:
        h = G[(G.window.str.startswith("afternoon")) & (G.strategy == strat)].sort_values("pnl_net", ascending=False).iloc[0]
        results[f"hindsight_best_{strat}"] = {k: (v.item() if hasattr(v, "item") else v) for k, v in h.to_dict().items()}
    results["runtime_s"] = time.time() - t_start
    json.dump(results, open(os.path.join(a.out, "results.json"), "w"), indent=1, default=float)
    print("done", time.time() - t_start)

if __name__ == "__main__":
    main()
