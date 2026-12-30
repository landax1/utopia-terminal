"""Both halves side by side: open positions on Hyperliquid and the estimate for Binance.

Two separate panels on purpose. Hyperliquid reports liquidation prices; the Binance side is a model.
Their sizes are not comparable and are never added together.

  python map.py --coin BTC --out btc_map.png --json btc_map.json
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import hyperliquid
import liqmap


def main() -> None:
    ap = argparse.ArgumentParser(description="Liquidation map: Hyperliquid positions and Binance estimate")
    ap.add_argument("--coin", default="BTC")
    ap.add_argument("--accounts", type=int, default=600, help="largest Hyperliquid accounts to read")
    ap.add_argument("--days", type=int, default=29, help="days of Binance history")
    ap.add_argument("--out", default=None)
    ap.add_argument("--json", default=None)
    a = ap.parse_args()
    symbol, tf = f"{a.coin}USDT", "1h"

    now = time.time()
    kl, oi, missing = liqmap.fetch_archive(symbol, tf, a.days, now)
    res = liqmap.build(kl, oi, liqmap.Params())
    no_oi = sum(int(t) * 1000 not in oi for t in res.times)
    bn = liqmap.to_api_json(res, symbol, tf, now, no_oi, liqmap.SOURCES["archive"])
    bn["files_not_published"] = missing
    hl = hyperliquid.summarize(hyperliquid.read(a.coin, a.accounts))
    if a.json:
        Path(a.json).write_text(json.dumps({"hyperliquid": hl, "binance": bn}, indent=1))

    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    plt.style.use("dark_background")
    fig, (left, right) = plt.subplots(1, 2, figsize=(15, 8), dpi=110, sharey=True)
    hyperliquid.draw(left, hl)
    close, step = float(res.candles[-1, 3]), float(res.grid[1] - res.grid[0])
    total = res.pools[-1].sum(axis=1) / 1e6
    right.barh(res.grid, total, height=step, align="edge",
               color=["#1fd1a5" if g < close else "#ff5d6c" for g in res.grid])
    right.axhline(close, color="white", linewidth=0.8, linestyle="--")
    right.set_title(f"Binance {symbol}: ESTIMATE from candles and open interest\n"
                    f"assumed leverage {', '.join(f'{x}x' for x in liqmap.TIERS['scalping'])}", fontsize=10)
    right.set_xlabel("million USDT, model units (green: longs, red: shorts)")
    left.set_ylim(hl["mark_price"] * 0.8, hl["mark_price"] * 1.2)
    left.set_ylabel("liquidation price")
    fig.text(0.01, 0.01, f"Hyperliquid public info API, read {hl['started_utc']} to {hl['updated_utc']}   |   "
                         f"Binance public archive, read {bn['updated_utc']}, data until {bn['data_until_utc']}", fontsize=8)
    fig.tight_layout(rect=(0, 0.03, 1, 1))
    out = Path(a.out or f"{a.coin.lower()}_map.png")
    fig.savefig(out)
    print("image:", out.resolve())


if __name__ == "__main__":
    main()
