#!/usr/bin/env python3
"""Passive quoting with the queue-imbalance signal: out-of-sample backtest (bench/MARKET_MAKING.md).

Data: order-level event files from itch_mm_events (data/mm/<DATE>/<SYM>.mm), one record per
execution / cancel / delete / replace of a tracked symbol, plus adds that change the top of book,
each with the top of book after the message and the priority time of the order hit.

Signal: the study's per-symbol logistic model on L1 imbalance I1 = (Qb-Qa)/(Qb+Qa), but fitted on
the TRAINING days' mornings only (09:30-12:30 ET of 30 Jan and 27 Mar 2019) and then frozen.

Strategy (per symbol, 100-share orders, inventory limit Q):
  * signal state s = +1 if P(up) > theta, -1 if P(up) < 1 - theta, else 0;
  * bid wanted if inventory < Q and (s = +1, or s = 0 and [neutral = both, or we are short]);
    ask wanted symmetrically. A quote on the side the signal is against is pulled, even if it
    was an inventory-reducing order. The naive maker ignores the signal (s = 0, neutral = both);
  * orders are posted at the current best bid / ask; a quote that is no longer at the touch
    because the touch improved is cancelled (and re-posted once the cancel has landed);
  * inventory is reduced passively by the opposite quote; if inventory has been non-zero for
    longer than the timeout, or at 15:59:50, the position is closed with a taker order;
    no new inventory-increasing quotes after 15:59:00.
Queue model (L3, exact for displayed orders, conservative):
  * an order decided at t reaches the book at t + latency. If the touch on its side is no longer
    at the order's price at that moment, the order is dropped. Otherwise it joins the BACK of the
    queue: shares ahead = displayed shares at that price at arrival;
  * executions and cancels of orders whose priority time is <= our arrival reduce the shares ahead
    (exact order-by-order accounting from ITCH, no pro-rata assumption needed);
  * we are filled when an order queued behind us is executed (price-time priority means we were
    hit first), when an execution happens with nothing left ahead, when an execution on our side
    prints at a worse price than ours, or when the opposite touch reaches our price;
  * cancels take effect at decision + latency; fills in between count. Taker orders fill at the
    opposite touch in force at decision + latency. Our own orders do not change the book.
Fees: maker rebate R per passive share (0.002 assumed, 0 also reported), taker fee 0.003/share.
PnL is marked to the mid; flat at the close, so final PnL = cash.
"""
import sys, os, json, time, argparse, itertools
import numpy as np, pandas as pd
from numba import njit
from multiprocessing import Pool
from sklearn.linear_model import LogisticRegression

HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
_argv = sys.argv; sys.argv = [_argv[0], "data/features", "bench/imbalance"]
import imbalance_study as S
sys.argv = _argv

NS = 1_000_000_000; US = 1000
OPEN, SPLIT, CLOSE = 34200 * NS, 45000 * NS, 57600 * NS
SIZE = 100; REBATE = 0.0020; TAKER_FEE = 0.0030
TRAIN_DAYS = ["01302019", "03272019"]
FEAT_DIRS = {"01302019": "data/features", "03272019": "data/days/03272019/features"}
LATS_US = [0, 10, 100, 1000]
HEADLINE_LAT = 100
THETAS = [0.55, 0.6, 0.7, 0.8]; NEUTRAL = [1, 0]; QMAX = [100, 200]; TIMEOUTS_S = [5, 30, 120, 600]
SIG_GRID = [dict(kind="signal", theta=t, neutral=n, qmax=q, timeout=to) for t in THETAS for n in NEUTRAL for q in QMAX for to in TIMEOUTS_S]
NAIVE_GRID = [dict(kind="naive", theta=0.0, neutral=1, qmax=q, timeout=to) for q in QMAX for to in TIMEOUTS_S]
GRID = SIG_GRID + NAIVE_GRID
NMIN = 390
BOOT = 2000; BLOCK_MIN = 5; SEED = 20190130
REC = np.dtype([("ts", "<u8"), ("prio", "<u8"), ("px", "<u4"), ("sh", "<u4"), ("bp", "<u4"), ("ap", "<u4"),
                ("bq", "<u4"), ("aq", "<u4"), ("kind", "u1"), ("side", "u1"), ("p0", "<u2"), ("p1", "<u4")])
assert REC.itemsize == 48
INF = np.int64(2**62)

@njit(cache=True)
def simulate(ts, prio, px, sh, bp, ap, bq, aq, kind, side, p, use_signal, theta, neutral, qmax, timeout, lat,
             t0, t1, summ, eq_min, pas_min, tak_min, fills):
    n = len(ts)
    st = np.zeros(2, np.int64); opx = np.zeros(2, np.int64); orem = np.zeros(2, np.int64)
    tarr = np.zeros(2, np.int64); ahead = np.zeros(2, np.int64); canc = np.full(2, INF)
    inv = 0; cash = 0.0; inv_since = 0
    tk_at = INF
    pas_sh = 0; tak_sh = 0; n_place = 0; n_drop = 0; n_pfill = 0; n_tfill = 0
    spread_cap = 0.0; taker_cross = 0.0; inv_abs_time = 0.0; max_inv = 0; t_nonzero = 0.0
    nf = 0
    last_t = t0; cur_min = -1
    pbp = 0; pap = 0; pbq = 0; paq = 0      # state before the current record
    i = 0
    while i < n and ts[i] < t0:
        pbp = bp[i]; pap = ap[i]; pbq = bq[i]; paq = aq[i]; i += 1
    while i < n and ts[i] < t1:
        T = ts[i]
        valid_prev = pbp > 0 and pap > pbp
        pmid = (pbp + pap) / 2.0
        # inventory time stats
        dt = (T - last_t) / 1e9
        inv_abs_time += abs(inv) * dt
        if inv != 0: t_nonzero += dt
        last_t = T
        # 1. timed transitions using the state before this record
        for k in range(2):
            if st[k] == 1 and tarr[k] <= T:
                touch = pbp if k == 0 else pap
                if valid_prev and touch == opx[k] and canc[k] > tarr[k]:
                    st[k] = 2; ahead[k] = pbq if k == 0 else paq; n_place += 1
                else:
                    st[k] = 0; n_drop += 1; canc[k] = INF
            if st[k] != 0 and canc[k] <= T:
                st[k] = 0; canc[k] = INF
        if tk_at <= T:
            if inv != 0 and valid_prev:
                q = abs(inv)
                if inv > 0:
                    cash += pbp / 1e4 * q; taker_cross += (pbp - pmid) / 1e4 * q
                    if nf < fills.shape[0]:
                        fills[nf, 0] = T; fills[nf, 1] = -1; fills[nf, 2] = pbp; fills[nf, 3] = q; fills[nf, 4] = 0; fills[nf, 5] = pmid; nf += 1
                else:
                    cash -= pap / 1e4 * q; taker_cross += (pmid - pap) / 1e4 * q
                    if nf < fills.shape[0]:
                        fills[nf, 0] = T; fills[nf, 1] = 1; fills[nf, 2] = pap; fills[nf, 3] = q; fills[nf, 4] = 0; fills[nf, 5] = pmid; nf += 1
                tak_sh += q; n_tfill += 1
                m = (T - OPEN_C) // 60_000_000_000
                if 0 <= m < 390: tak_min[m] += q
                inv = 0
            tk_at = INF
        # 2. this record's effect on our resting orders
        k = side[i]
        filled_q = np.zeros(2, np.int64)
        if kind[i] != 0 and st[k] == 2:
            if px[i] == opx[k]:
                if prio[i] <= tarr[k] and ahead[k] > 0:
                    ahead[k] -= sh[i]
                    if ahead[k] < 0: ahead[k] = 0
                elif kind[i] == 1:
                    if prio[i] > tarr[k]: filled_q[k] = orem[k]
                    else: filled_q[k] = min(orem[k], sh[i])
            elif kind[i] == 1 and ((k == 0 and px[i] < opx[k]) or (k == 1 and px[i] > opx[k])):
                filled_q[k] = orem[k]
        if st[0] == 2 and ap[i] > 0 and ap[i] <= opx[0]: filled_q[0] = orem[0]
        if st[1] == 2 and bp[i] > 0 and bp[i] >= opx[1]: filled_q[1] = orem[1]
        for k in range(2):
            q = filled_q[k]
            if q <= 0: continue
            sgn = 1 if k == 0 else -1
            old = inv
            inv += sgn * q
            cash -= sgn * opx[k] / 1e4 * q
            spread_cap += sgn * (pmid - opx[k]) / 1e4 * q
            pas_sh += q; n_pfill += 1
            m = (T - OPEN_C) // 60_000_000_000
            if 0 <= m < 390: pas_min[m] += q
            if nf < fills.shape[0]:
                fills[nf, 0] = T; fills[nf, 1] = sgn; fills[nf, 2] = opx[k]; fills[nf, 3] = q; fills[nf, 4] = 1; fills[nf, 5] = pmid; nf += 1
            orem[k] -= q
            if orem[k] <= 0: st[k] = 0; canc[k] = INF
            if old == 0 or (old > 0) != (inv > 0): inv_since = T
            if abs(inv) > max_inv: max_inv = abs(inv)
        # state after this record
        pbp = bp[i]; pap = ap[i]; pbq = bq[i]; paq = aq[i]
        valid = pbp > 0 and pap > pbp and pbq > 0 and paq > 0
        mid = (pbp + pap) / 2.0
        m = (T - OPEN_C) // 60_000_000_000
        if valid and 0 <= m < 390:
            eq_min[m] = cash + inv * mid / 1e4
        # 3. decisions on the state after this record
        if valid:
            s = 0
            if use_signal:
                if p[i] > theta: s = 1
                elif p[i] < 1.0 - theta: s = -1
            eod = T >= t1 - 10 * NS_C
            late = T >= t1 - 60 * NS_C
            if tk_at == INF and inv != 0 and (eod or T - inv_since >= timeout):
                tk_at = T + lat
                for k in range(2):
                    if st[k] != 0 and canc[k] == INF: canc[k] = T + lat
            if tk_at == INF and not eod:
                wb = inv < qmax and (s == 1 or (s == 0 and (neutral == 1 or inv < 0)))
                wa = inv > -qmax and (s == -1 or (s == 0 and (neutral == 1 or inv > 0)))
                if late:
                    wb = wb and inv < 0; wa = wa and inv > 0
                for k in range(2):
                    want = wb if k == 0 else wa
                    touch = pbp if k == 0 else pap
                    if st[k] != 0:
                        if canc[k] == INF:
                            if not want: canc[k] = T + lat
                            elif st[k] == 2 and ((k == 0 and opx[k] < touch) or (k == 1 and opx[k] > touch)):
                                canc[k] = T + lat
                    elif want:
                        size = SIZE_C
                        room = (qmax - inv) if k == 0 else (qmax + inv)
                        if room < size: size = room
                        if size > 0:
                            st[k] = 1; opx[k] = touch; orem[k] = size; tarr[k] = T + lat; canc[k] = INF
        i += 1
    # anything still open (should not happen): close at the last state
    if inv != 0 and pbp > 0:
        q = abs(inv)
        if inv > 0: cash += pbp / 1e4 * q
        else: cash -= pap / 1e4 * q
        tak_sh += q; inv = 0
    summ[0] = cash; summ[1] = pas_sh; summ[2] = tak_sh; summ[3] = n_place; summ[4] = n_drop
    summ[5] = n_pfill; summ[6] = n_tfill; summ[7] = spread_cap; summ[8] = taker_cross
    summ[9] = inv_abs_time; summ[10] = max_inv; summ[11] = t_nonzero; summ[12] = (t1 - t0) / 1e9
    return nf

OPEN_C = OPEN; NS_C = NS; SIZE_C = SIZE

@njit(cache=True)
def markouts(ts, bp, ap, fills, nf, h):
    """sum over passive fills of side * (mid(t+h) - mid at fill) * q, in $"""
    tot = 0.0
    for j in range(nf):
        if fills[j, 4] != 1: continue
        t = fills[j, 0] + h
        k = np.searchsorted(ts, t, side="right") - 1
        while k > 0 and not (bp[k] > 0 and ap[k] > bp[k]): k -= 1
        mid_h = (bp[k] + ap[k]) / 2.0
        tot += fills[j, 1] * (mid_h - fills[j, 5]) / 1e4 * fills[j, 3]
    return tot

def fit_models(symbols):
    W = {}
    for s in symbols:
        X, y = [], []
        for d, ddir in FEAT_DIRS.items():
            f = os.path.join(ddir, s + ".bin")
            if not os.path.exists(f) or os.path.getsize(f) == 0: continue
            r, ok = S.load(f); df = S.features(r, ok)
            tr = df[(df.ts < SPLIT) & (df.y != 0) & (df.t_next < SPLIT)]
            X.append(tr[["I1"]].values); y.append((tr["y"] > 0).astype(int).values)
        if not X or sum(len(v) for v in y) < 2000: continue
        m = LogisticRegression(C=1.0, max_iter=1000).fit(np.vstack(X), np.concatenate(y))
        W[s] = (float(m.intercept_[0]), float(m.coef_[0, 0]))
    return W

def load_mm(path, w):
    r = np.fromfile(path, dtype=REC)
    bq = r["bq"].astype(np.float64); aq = r["aq"].astype(np.float64)
    I1 = np.where(bq + aq > 0, (bq - aq) / np.maximum(bq + aq, 1), 0.0)
    p = 1.0 / (1.0 + np.exp(-(w[0] + w[1] * I1)))
    return dict(ts=r["ts"].astype(np.int64), prio=r["prio"].astype(np.int64), px=r["px"].astype(np.int64),
                sh=r["sh"].astype(np.int64), bp=r["bp"].astype(np.int64), ap=r["ap"].astype(np.int64),
                bq=r["bq"].astype(np.int64), aq=r["aq"].astype(np.int64), kind=r["kind"].astype(np.int64),
                side=r["side"].astype(np.int64), p=p)

_FILLS = None

def run_one(d, cfg, lat_us, t0, t1):
    global _FILLS
    if _FILLS is None: _FILLS = np.zeros((1_000_000, 6), dtype=np.float64)
    summ = np.zeros(13); eq = np.full(NMIN, np.nan); pm = np.zeros(NMIN); tm = np.zeros(NMIN)
    nf = simulate(d["ts"], d["prio"], d["px"], d["sh"], d["bp"], d["ap"], d["bq"], d["aq"], d["kind"], d["side"], d["p"],
                  cfg["kind"] == "signal", cfg["theta"], cfg["neutral"], cfg["qmax"], cfg["timeout"] * NS, lat_us * US,
                  t0, t1, summ, eq, pm, tm, _FILLS)
    m0 = (t0 - OPEN) // (60 * NS)
    e = pd.Series(eq).ffill().fillna(0.0).to_numpy().copy()
    e[:m0] = 0.0
    e[-1] = summ[0]                                   # flat at the close: final equity = cash
    mo = np.array([markouts(d["ts"], d["bp"], d["ap"], _FILLS, nf, NS), markouts(d["ts"], d["bp"], d["ap"], _FILLS, nf, 10 * NS)])
    return summ, e, pm, tm, mo

WIN = {"train": (SPLIT, CLOSE), "test": (OPEN, CLOSE)}

def worker(args):
    sym, w, days, mode, lats = args
    out = []
    for day in days:
        f = f"data/mm/{day}/{sym}.mm"
        if not os.path.exists(f) or os.path.getsize(f) < 48 * 1000: continue
        d = load_mm(f, w)
        t0, t1 = WIN[mode]
        for ci, cfg in enumerate(GRID):
            for lat in lats:
                summ, e, pm, tm, mo = run_one(d, cfg, lat, t0, t1)
                out.append((sym, day, ci, lat, summ, e, pm, tm, mo))
    return out

def net_of(summ_gross, pas, tak, rebate):
    return summ_gross + rebate * pas - TAKER_FEE * tak

def aggregate(res, ncfg):
    """totals per (cfg, lat): gross, pas, tak and the other summary fields"""
    agg = {}
    for sym, day, ci, lat, summ, e, pm, tm, mo in res:
        k = (ci, lat)
        if k not in agg: agg[k] = dict(summ=np.zeros(13), mo=np.zeros(2), days={}, eq={}, pm={}, tm={}, maxinv=0.0)
        a = agg[k]; a["summ"] += summ; a["mo"] += mo; a["maxinv"] = max(a["maxinv"], summ[10])
        a["days"].setdefault(day, np.zeros(13)); a["days"][day] += summ
        a["eq"].setdefault(day, np.zeros(NMIN)); a["eq"][day] += e
        a["pm"].setdefault(day, np.zeros(NMIN)); a["pm"][day] += pm
        a["tm"].setdefault(day, np.zeros(NMIN)); a["tm"][day] += tm
    return agg

def minute_net(a, rebate, m0):
    xs = []
    for day in sorted(a["eq"]):
        eq = a["eq"][day]; g = np.diff(np.r_[0.0, eq])
        x = g + rebate * a["pm"][day] - TAKER_FEE * a["tm"][day]
        xs.append(x[m0:])
    return np.concatenate(xs)

def block_boot(x, rng, stat):
    n = len(x); nb = int(np.ceil(n / BLOCK_MIN)); vals = []
    for _ in range(BOOT):
        st = rng.integers(0, n - BLOCK_MIN + 1, nb)
        idx = (st[:, None] + np.arange(BLOCK_MIN)).ravel()[:n]
        vals.append(stat(x[idx]))
    return [float(np.nanpercentile(vals, 2.5)), float(np.nanpercentile(vals, 97.5))]

def sharpe_min(x):
    sd = x.std(ddof=1); return float(x.mean() / sd) if sd > 0 else float("nan")

def describe(a, rng, m0, with_boot=True):
    s = a["summ"]; gross, pas, tak = s[0], s[1], s[2]
    out = dict(pnl_gross=gross, passive_shares=int(pas), taker_shares=int(tak),
               pnl_net_rebate=net_of(gross, pas, tak, REBATE), pnl_net_no_rebate=net_of(gross, pas, tak, 0.0),
               rebates=REBATE * pas, taker_fees=TAKER_FEE * tak,
               orders_live=int(s[3]), orders_dropped_on_arrival=int(s[4]), passive_fills=int(s[5]), taker_exits=int(s[6]),
               spread_capture=s[7], taker_crossing=s[8], inventory_pnl=gross - s[7] - s[8],
               markout_1s=a["mo"][0], markout_10s=a["mo"][1],
               mean_abs_inventory_sh=s[9] / s[12] if s[12] else float("nan"),
               frac_time_with_inventory=s[11] / s[12] if s[12] else float("nan"), max_abs_inventory_sh=a["maxinv"],
               fill_rate=s[5] / s[3] if s[3] else float("nan"))
    tot_sh = max(1.0, pas + tak)
    out["cents_per_share_net_rebate"] = 100 * out["pnl_net_rebate"] / tot_sh
    out["cents_per_share_net_no_rebate"] = 100 * out["pnl_net_no_rebate"] / tot_sh
    out["cents_per_share_spread_capture"] = 100 * s[7] / max(1.0, pas)
    out["cents_per_share_markout_1s"] = 100 * a["mo"][0] / max(1.0, pas)
    out["breakeven_rebate_per_share"] = -(gross - TAKER_FEE * tak) / pas if pas else float("nan")
    out["per_day"] = {d: dict(net_rebate=net_of(v[0], v[1], v[2], REBATE), net_no_rebate=net_of(v[0], v[1], v[2], 0.0),
                              gross=v[0], passive_shares=int(v[1]), taker_shares=int(v[2])) for d, v in sorted(a["days"].items())}
    if with_boot:
        for lab, rb in [("rebate", REBATE), ("no_rebate", 0.0)]:
            x = minute_net(a, rb, m0)
            out[f"sharpe_per_minute_{lab}"] = sharpe_min(x)
            out[f"sharpe_per_minute_{lab}_ci95"] = block_boot(x, rng, sharpe_min)
            out[f"sharpe_annualised_{lab}"] = sharpe_min(x) * np.sqrt(252 * 390)
            out[f"sharpe_annualised_{lab}_ci95"] = [v * np.sqrt(252 * 390) for v in out[f"sharpe_per_minute_{lab}_ci95"]]
            out[f"pnl_net_{lab}_ci95"] = block_boot(x, rng, lambda v: v.sum())
            out["minutes"] = len(x)
    return out

def grid_table(agg):
    rows = []
    for (ci, lat), v in agg.items():
        s = v["summ"]
        rows.append(dict(ci=ci, latency_us=lat, **GRID[ci], gross=s[0], passive_shares=s[1], taker_shares=s[2],
                         spread_capture=s[7], taker_crossing=s[8], markout_1s=v["mo"][0],
                         net_rebate=net_of(s[0], s[1], s[2], REBATE), net_no_rebate=net_of(s[0], s[1], s[2], 0.0)))
    return pd.DataFrame(rows).sort_values(["latency_us", "ci"])

def run_grid(W, days, mode, procs):
    with Pool(procs) as pool:
        res = [r for part in pool.imap_unordered(worker, [(s, W[s], days, mode, LATS_US) for s in W]) for r in part]
    return aggregate(res, len(GRID))

def main():
    ap_ = argparse.ArgumentParser()
    ap_.add_argument("--test-days", nargs="+", required=True)
    ap_.add_argument("--out", default="bench/mm")
    ap_.add_argument("--procs", type=int, default=8)
    a = ap_.parse_args(); os.makedirs(a.out, exist_ok=True)
    t_start = time.time(); rng = np.random.default_rng(SEED)
    symbols = open("data/symbols.txt").read().strip().split(",")
    W = fit_models(symbols)
    print(f"models fitted for {len(W)} symbols ({time.time()-t_start:.0f}s)", flush=True)
    R = {"design": dict(train_days=TRAIN_DAYS, train_window="12:30-16:00 ET (model weights from 09:30-12:30 of the same training days)",
                        test_days=a.test_days, test_window="09:30-16:00 ET", model="per-symbol logistic on I1, fitted on training mornings only, then frozen",
                        grid=GRID, latencies_us=LATS_US, headline_latency_us=HEADLINE_LAT, size=SIZE, rebate=REBATE, taker_fee=TAKER_FEE,
                        selection="per latency and per family (signal / naive): the setting with the highest total training net PnL (with the 0.002 rebate)",
                        sharpe="per-minute net PnL (marked to mid); annualised = per-minute x sqrt(252*390); 95% CI by moving-block bootstrap of minutes (5-min blocks, 2000 reps)"),
         "models": W, "train": {}, "test": {}}
    aggTr = run_grid(W, TRAIN_DAYS, "train", a.procs)
    TG = grid_table(aggTr); TG.to_csv(os.path.join(a.out, "train_grid.csv"), index=False)
    chosen = {}
    for lat in LATS_US:
        for fam in ["signal", "naive"]:
            g = TG[(TG.latency_us == lat) & (TG.kind == fam)].sort_values("net_rebate", ascending=False).iloc[0]
            chosen[(fam, lat)] = int(g.ci)
            R["train"][f"{fam}_{lat}us"] = dict(cfg=GRID[int(g.ci)], **describe(aggTr[(int(g.ci), lat)], rng, 180, with_boot=False))
    print("chosen:", {f"{k[0]}_{k[1]}": GRID[v] for k, v in chosen.items()}, f"({time.time()-t_start:.0f}s)", flush=True)
    aggTe = run_grid(W, a.test_days, "test", a.procs)
    HG = grid_table(aggTe); HG.to_csv(os.path.join(a.out, "test_grid_hindsight_only.csv"), index=False)
    for (fam, lat), ci in chosen.items():
        v = aggTe[(ci, lat)]
        R["test"][f"{fam}_{lat}us"] = dict(cfg=GRID[ci], **describe(v, rng, 0))
        np.savez(os.path.join(a.out, f"test_minutes_{fam}_{lat}us.npz"), days=np.array(sorted(v["eq"])),
                 eq=np.array([v["eq"][d] for d in sorted(v["eq"])]), pm=np.array([v["pm"][d] for d in sorted(v["eq"])]),
                 tm=np.array([v["tm"][d] for d in sorted(v["eq"])]))
        t = R["test"][f"{fam}_{lat}us"]
        print(f"TEST {fam}_{lat}us {GRID[ci]}: net(R) {t['pnl_net_rebate']:,.0f} net(0) {t['pnl_net_no_rebate']:,.0f} gross {t['pnl_gross']:,.0f} "
              f"pas {t['passive_shares']:,} tak {t['taker_shares']:,} c/sh {t['cents_per_share_net_rebate']:.3f}", flush=True)
    for fam in ["signal", "naive"]:
        for lab in ["net_rebate", "net_no_rebate"]:
            h = HG[HG.kind == fam].sort_values(lab, ascending=False).iloc[0]
            R[f"hindsight_best_{fam}_{lab}"] = {k: (v.item() if hasattr(v, "item") else v) for k, v in h.to_dict().items()}
    R["runtime_s"] = time.time() - t_start
    json.dump(R, open(os.path.join(a.out, "results.json"), "w"), indent=1, default=float)
    print("done", time.time() - t_start)

if __name__ == "__main__":
    main()
