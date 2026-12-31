"""Mapa de liquidaciones estimado a partir de datos públicos de Binance Futures.

EN: estimated liquidation map from Binance USD-M Futures public data. No key, no account, read-only.
Default source: the public archive data.binance.vision (complete UTC days, up to yesterday).
With --source api: fapi.binance.com, up to the last closed candle, where Binance offers it.
It is an estimate: Binance does not publish individual positions. See README.md for what it does not cover.

Modelo:
  1. En cada vela, las posiciones nuevas son el aumento del interés abierto (en USDT).
  2. Se reparten entre largos y cortos según la proporción de volumen agresor comprador.
  3. Cada parte se divide entre cuatro apalancamientos (L1..L4) con pesos configurables.
  4. Precio de liquidación: largo = entrada*(1-1/L+mmr), corto = entrada*(1+1/L-mmr).
  5. Una franja se borra cuando una vela posterior la atraviesa (low <= franja <= high).
  6. Si el interés abierto baja, todas las franjas vivas se achican en esa proporción.

Uso:
  python liqmap.py --symbol BTCUSDT --tf 1h --days 7 --out btc_1h.png --json btc_1h.json
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import time
import urllib.error
import urllib.request
import zipfile
from calendar import timegm
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

FAPI = "https://fapi.binance.com"
ARCHIVE = "https://data.binance.vision/data/futures/um/daily"
SOURCES = {"api": [f"{FAPI}/fapi/v1/klines", f"{FAPI}/futures/data/openInterestHist"],
           "archive": [f"{ARCHIVE}/klines", f"{ARCHIVE}/metrics"]}
TF_SECONDS = {"5m": 300, "15m": 900, "1h": 3600, "4h": 14400, "1d": 86400}
# Apalancamientos supuestos por modo (L1 el más bajo .. L4 el más alto). Son un supuesto, no un dato de Binance.
TIERS = {"scalping": (10, 25, 50, 100), "swing": (3, 5, 10, 25)}


def _get(path: str, **params) -> list:
    qs = "&".join(f"{k}={v}" for k, v in params.items())
    req = urllib.request.Request(f"{FAPI}{path}?{qs}", headers={"User-Agent": "liqmap/0.1"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read())


def fetch_klines(symbol: str, tf: str, start_ms: int, end_ms: int) -> np.ndarray:
    """Devuelve filas [open_time_ms, open, high, low, close, volume, taker_buy_volume]."""
    rows, cur = [], start_ms
    while cur < end_ms:
        batch = _get("/fapi/v1/klines", symbol=symbol, interval=tf, startTime=cur, endTime=end_ms, limit=1500)
        if not batch:
            break
        rows += [[b[0], b[1], b[2], b[3], b[4], b[5], b[9]] for b in batch]
        cur = batch[-1][0] + TF_SECONDS[tf] * 1000
        time.sleep(0.2)
    return np.array(rows, dtype=float)


def fetch_open_interest(symbol: str, tf: str, start_ms: int, end_ms: int) -> dict[int, float]:
    """Interés abierto en monedas por timestamp. Binance sólo guarda ~30 días."""
    period = tf if tf in ("5m", "15m", "1h", "4h", "1d") else "1h"
    # Binance devuelve los 500 MÁS RECIENTES del rango: se pagina hacia atrás.
    out, cur_end = {}, end_ms
    while cur_end > start_ms:
        batch = _get("/futures/data/openInterestHist", symbol=symbol, period=period,
                     startTime=start_ms, endTime=cur_end, limit=500)
        if not batch:
            break
        for b in batch:
            out[int(b["timestamp"])] = float(b["sumOpenInterest"])
        first = int(batch[0]["timestamp"])
        if first - TF_SECONDS[tf] * 1000 >= cur_end or len(batch) < 500:
            break
        cur_end = first - 1
        time.sleep(0.2)
    return out


def _archive_csv(url: str) -> list[list[str]] | None:
    """Baja un zip diario y devuelve sus filas; None si ese día no está publicado (404)."""
    for intento in range(3):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "liqmap/0.2"})
            with urllib.request.urlopen(req, timeout=60) as r:
                raw = r.read()
            with zipfile.ZipFile(io.BytesIO(raw)) as z:
                return list(csv.reader(io.StringIO(z.read(z.namelist()[0]).decode())))
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            if intento == 2:
                raise
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            if intento == 2:
                raise
        time.sleep(2 * (intento + 1))


def fetch_archive(symbol: str, tf: str, days: int, now: float) -> tuple[np.ndarray, dict[int, float], list[str]]:
    """Los últimos `days` días UTC completos: (velas, interés abierto por timestamp, archivos no publicados)."""
    hoy = int(now // 86400)
    fechas = [time.strftime("%Y-%m-%d", time.gmtime((hoy - n) * 86400)) for n in range(days, 0, -1)]
    urls = [f"{ARCHIVE}/klines/{symbol}/{tf}/{symbol}-{tf}-{d}.zip" for d in fechas]
    urls += [f"{ARCHIVE}/metrics/{symbol}/{symbol}-metrics-{d}.zip" for d in fechas]
    with ThreadPoolExecutor(6) as ex:
        files = list(ex.map(_archive_csv, urls))
    faltan = [u.rsplit("/", 1)[1] for u, f in zip(urls, files) if f is None]
    kl, oi = {}, {}
    for f in files[:len(fechas)]:
        for b in f or []:
            if b and b[0].isdigit():      # saltea el encabezado
                kl[int(b[0])] = [float(b[k]) for k in (0, 1, 2, 3, 4, 5, 9)]
    for f in files[len(fechas):]:
        if not f:
            continue
        ct, col = f[0].index("create_time"), f[0].index("sum_open_interest")
        for b in f[1:]:
            if b and b[col]:
                oi[timegm(time.strptime(b[ct], "%Y-%m-%d %H:%M:%S")) * 1000] = float(b[col])
    if not kl:
        raise SystemExit(f"Binance no publica velas de {symbol} {tf} para esos días")
    return np.array([kl[t] for t in sorted(kl)]), oi, faltan


@dataclass
class Params:
    mode: str = "scalping"
    tier_weights: tuple = (0.25, 0.25, 0.25, 0.25)  # reparto del volumen nuevo entre L1..L4
    mmr: float = 0.004            # margen de mantenimiento (BTC en Binance, tramo bajo)
    step_pct: float = 0.001       # ancho de franja: 0,1 % del precio
    shrink_on_oi_drop: bool = True
    long_share_from_taker: bool = True  # si False, 50/50
    entry: str = "hlc3"           # "hlc3": un precio de entrada; "range": repartido entre low y high
    range_points: int = 9         # puntos de entrada cuando entry="range"
    source: str = "oi"            # "oi": aumento del interés abierto; "volume": volumen de la vela; "mix": ambos
    half_life_h: float = 0.0      # vida media de un pool en horas (0 = no se desvanece)


@dataclass
class HeatmapResult:
    times: np.ndarray             # open time (s) de cada vela
    candles: np.ndarray           # o h l c
    grid: np.ndarray              # límite inferior de cada franja
    pools: np.ndarray             # [vela, franja, tier] estado al cierre de la vela
    params: Params = field(default_factory=Params)


def build(kl: np.ndarray, oi: dict[int, float], p: Params, on_close=None) -> HeatmapResult:
    """on_close(i, state, grid): se llama al cierre de cada vela con el mapa vigente.
    Si se pasa, no se guardan las fotos (para series largas sin llenar la memoria)."""
    times = (kl[:, 0] / 1000).astype(np.int64)
    o, h, l, c, vol, tbv = (kl[:, i] for i in range(1, 7))
    levs = np.array(TIERS[p.mode], dtype=float)
    w = np.array(p.tier_weights, dtype=float)

    lo, hi = l.min() * (1 - 1 / levs.min() - 0.02), h.max() * (1 + 1 / levs.min() + 0.02)
    step = float(np.median(c)) * p.step_pct
    grid = np.arange(lo, hi, step)
    nb = len(grid)

    state = np.zeros((nb, 4))
    tf_h = float(np.median(np.diff(times))) / 3600 if len(times) > 1 else 1.0
    snaps = np.zeros((0 if on_close else len(times), nb, 4), dtype=np.float32)

    def emit(i):
        if on_close:
            on_close(i, state, grid)
        else:
            snaps[i] = state
    oi_series = np.array([oi.get(int(t) * 1000, np.nan) for t in times])
    # Huecos: arrastrar el último valor conocido.
    for i in range(1, len(oi_series)):
        if np.isnan(oi_series[i]):
            oi_series[i] = oi_series[i - 1]

    def idx(price: np.ndarray) -> np.ndarray:
        return np.clip(((price - lo) / step).astype(int), 0, nb - 1)

    for i in range(len(times)):
        # 1) barrido: lo que esta vela atravesó se liquida.
        a, b = idx(np.array([l[i]]))[0], idx(np.array([h[i]]))[0]
        state[a:b + 1, :] = 0.0

        if i == 0 or np.isnan(oi_series[i]) or np.isnan(oi_series[i - 1]):
            emit(i)
            continue

        d_oi = (oi_series[i] - oi_series[i - 1]) * c[i]  # en USDT
        new = {"oi": max(d_oi, 0.0), "volume": vol[i] * c[i],
               "mix": max(d_oi, 0.0) + 0.1 * vol[i] * c[i]}[p.source]
        if new > 0:
            d_oi_pos = new
            long_share = tbv[i] / vol[i] if (p.long_share_from_taker and vol[i] > 0) else 0.5
            if p.entry in ("range", "tri"):
                entries = np.linspace(l[i], h[i], p.range_points)
                if p.entry == "tri":  # más peso cerca del precio típico de la vela
                    mid = (h[i] + l[i] + c[i]) / 3
                    half = max(h[i] - l[i], 1e-9)
                    wts = np.maximum(1e-6, 1 - np.abs(entries - mid) / half)
                else:
                    wts = np.ones(len(entries))
                wts = wts / wts.sum()
            else:
                entries, wts = np.array([(h[i] + l[i] + c[i]) / 3]), np.array([1.0])
            for entry, share in zip(entries, wts):
                long_px = entry * (1 - 1 / levs + p.mmr)
                short_px = entry * (1 + 1 / levs - p.mmr)
                np.add.at(state, (idx(long_px), np.arange(4)), d_oi_pos * long_share * w * share)
                np.add.at(state, (idx(short_px), np.arange(4)), d_oi_pos * (1 - long_share) * w * share)
        if d_oi < 0 and p.shrink_on_oi_drop:
            prev_total = oi_series[i - 1] * c[i]
            state *= max(0.0, 1 + d_oi / prev_total)
        if p.half_life_h > 0:
            state *= 0.5 ** (tf_h / p.half_life_h)
        emit(i)

    return HeatmapResult(times, np.c_[o, h, l, c], grid, snaps, p)


def iso(t: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(int(t)))


def to_api_json(res: HeatmapResult, symbol: str, tf: str, updated: float, oi_missing: int, source: list,
                last_n: int = 1) -> dict:
    """Las últimas last_n velas, con fuente, unidad y hora de lectura. oi_missing: velas sin dato de interés abierto."""
    data = []
    for i in range(len(res.times) - last_n, len(res.times)):
        levels = []
        for j in np.nonzero(res.pools[i].sum(axis=1))[0]:
            v = res.pools[i, j]
            levels.append({"from_price": round(float(res.grid[j]), 2),
                           "to_price": round(float(res.grid[j] + (res.grid[1] - res.grid[0])), 2),
                           "volumes": {f"L{k + 1}": round(float(v[k]), 1) for k in range(4)}})
        data.append({"time": int(res.times[i]),
                     "time_iso": iso(res.times[i]),
                     "levels": levels})
    return {"source": source, "updated_utc": iso(updated),
            # cierre de la última vela, según los datos de Binance
            "observed_at_utc": iso(res.times[-1] + TF_SECONDS[tf]), "fetched_at_utc": iso(updated),
            "data_until_utc": iso(res.times[-1] + TF_SECONDS[tf]), "unit": "USDT", "estimated": True,
            "leverage": {f"L{k + 1}": lev for k, lev in enumerate(TIERS[res.params.mode])},
            "candles_without_open_interest": oi_missing,
            "exchange": "binance", "symbol": symbol, "timeframe": tf,
            "candle_duration": TF_SECONDS[tf], "count": len(data), "data": data}


def render(res: HeatmapResult, out: Path, title: str, show_last: int | None = None,
           tiers: tuple = (0, 1, 2, 3), min_pct: float = 0.0, caption: str = "") -> None:
    """min_pct: oculta las franjas por debajo de ese percentil."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    sl = slice(-show_last, None) if show_last else slice(None)
    pools = res.pools[sl][:, :, list(tiers)].sum(axis=2)
    cnd = res.candles[sl]
    t = np.arange(len(cnd))
    pmin, pmax = cnd[:, 2].min() * 0.93, cnd[:, 1].max() * 1.07
    rows = (res.grid >= pmin) & (res.grid <= pmax)
    img = pools[:, rows].T
    vmax = np.percentile(img[img > 0], 99) if (img > 0).any() else 1
    if min_pct > 0 and (img > 0).any():
        img = np.where(img >= np.percentile(img[img > 0], min_pct), img, 0)

    fig, ax = plt.subplots(figsize=(16, 7), dpi=110)
    fig.patch.set_facecolor("black")
    ax.set_facecolor("black")
    ax.imshow(np.ma.masked_less_equal(img, 0), aspect="auto", origin="lower", cmap="turbo",
              vmin=0, vmax=vmax, extent=(-0.5, len(t) - 0.5, res.grid[rows][0], res.grid[rows][-1]),
              interpolation="nearest")
    up = cnd[:, 3] >= cnd[:, 0]
    ax.vlines(t, cnd[:, 2], cnd[:, 1], color=np.where(up, "#26a69a", "#ef5350"), linewidth=0.7)
    ax.bar(t, cnd[:, 3] - cnd[:, 0], bottom=cnd[:, 0], width=0.7,
           color=np.where(up, "#26a69a", "#ef5350"))
    ticks = np.linspace(0, len(t) - 1, 8).astype(int)
    ax.set_xticks(ticks, [time.strftime("%d-%b %H:%M", time.gmtime(int(res.times[sl][k]))) for k in ticks])
    ax.tick_params(colors="white")
    ax.set_ylim(pmin, pmax)
    ax.set_title(title, color="white")
    ax.yaxis.tick_right()
    fig.tight_layout(rect=(0, 0.03, 1, 1))
    fig.text(0.01, 0.01, caption, color="#a3acbb", fontsize=9)
    fig.savefig(out, facecolor="black")
    plt.close(fig)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbol", default="BTCUSDT")
    ap.add_argument("--tf", default="1h", choices=list(TF_SECONDS))
    ap.add_argument("--source", default="archive", choices=list(SOURCES),
                    help="archive: archivo público, hasta ayer (UTC); api: hasta la última vela cerrada")
    ap.add_argument("--days", type=int, default=29, help="días de historia (con --source api, máx ~30)")
    ap.add_argument("--show", type=int, default=None, help="velas a dibujar (las últimas N)")
    ap.add_argument("--mode", default=None, choices=["scalping", "swing"])
    ap.add_argument("--weights", default="0.25,0.25,0.25,0.25")
    ap.add_argument("--tiers", default="1,2,3,4", help="niveles a dibujar, p. ej. 2,3,4 sin el 10x")
    ap.add_argument("--min-pct", type=float, default=0.0, help="oculta franjas bajo este percentil")
    ap.add_argument("--out", default=None)
    ap.add_argument("--json", default=None, help="exporta la última vela, con fuente y hora")
    a = ap.parse_args()

    mode = a.mode or ("swing" if a.tf in ("4h", "1d") else "scalping")
    updated = time.time()
    end = int(updated * 1000)
    start = end - int(a.days * 86400 * 1000)
    if a.source == "archive":
        kl, oi, faltan = fetch_archive(a.symbol, a.tf, a.days, updated)
        if faltan:
            print("archivos no publicados:", ", ".join(faltan))
    else:
        kl = fetch_klines(a.symbol, a.tf, start, end)
        kl = kl[kl[:, 0] + TF_SECONDS[a.tf] * 1000 <= end]  # sólo velas cerradas
        oi = fetch_open_interest(a.symbol, a.tf, start, end)
    p = Params(mode=mode, tier_weights=tuple(float(x) for x in a.weights.split(",")))
    res = build(kl, oi, p)
    oi_missing = sum(int(t) * 1000 not in oi for t in res.times)
    print(f"{len(kl)} velas ({oi_missing} sin interés abierto), {len(res.grid)} franjas")
    print("source:", ", ".join(SOURCES[a.source]), "| updated_utc:", iso(updated))
    out = Path(a.out or f"{a.symbol.lower()}_{a.tf}.png")
    tiers = tuple(int(x) - 1 for x in a.tiers.split(","))
    render(res, out, f"{a.symbol} {a.tf} · {mode} · {[TIERS[mode][t] for t in tiers]}", a.show,
           tiers=tiers, min_pct=a.min_pct,
           caption=f"Estimate, USDT. Source: Binance USD-M Futures, public {a.source} (candles and open interest). "
                   f"Observed {iso(res.times[-1] + TF_SECONDS[a.tf])} (last candle close), fetched {iso(updated)}")
    print("imagen:", out.resolve())
    if a.json:
        Path(a.json).write_text(json.dumps(to_api_json(res, a.symbol, a.tf, updated, oi_missing, SOURCES[a.source]), indent=1))
        print("json:", Path(a.json).resolve())


if __name__ == "__main__":
    main()
