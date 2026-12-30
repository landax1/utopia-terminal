# Liquidation map

At which prices would leveraged longs and shorts on Binance be liquidated? This module estimates it from public Binance USD-M Futures data and draws it as a heatmap over the candles.

**This version uses the Binance estimate only. The Hyperliquid part, which reads open positions, is not included yet.** The forum thread describes both.

## Run it

Read `liqmap.py` first: it is one file. It needs Python 3.10 or later, asks for no key or account, and only sends GET requests to `fapi.binance.com`. Binance blocks that API in some countries.

```bash
cd modules/liquidation-map
pip install -r requirements.txt
python liqmap.py --symbol BTCUSDT --tf 1h --days 7 --out btc_1h.png --json btc_1h.json
```

- `btc_1h.png`: the map, with its source and read time printed at the bottom.
- `btc_1h.json`: the clusters at the last closed candle, with `source`, `updated_utc`, `data_until_utc` and `unit`.

`python liqmap.py --help` lists the other options. Code comments and messages are in Spanish.

## How it estimates

1. In each candle, new positions are the increase in open interest, in USDT.
2. They are split between longs and shorts by the share of taker-buy volume.
3. Each side is split equally across four assumed leverages: 10x, 25x, 50x and 100x (3x, 5x, 10x and 25x on 4h and 1d candles).
4. Liquidation price: `entry * (1 - 1/L + mmr)` for longs and `entry * (1 + 1/L - mmr)` for shorts, with a maintenance margin (`mmr`) of 0.4%. The entry is the candle's `(high + low + close) / 3`.
5. When price crosses a cluster, it is removed.
6. When open interest falls, the whole map shrinks in the same proportion.

## What it does not cover

- **Real positions.** Binance does not publish them. Sizes are useful for comparing price zones with each other, not as exact amounts.
- **Hyperliquid, or any other exchange.**
- **Older positions.** Binance keeps about 30 days of open interest, so anything opened before the loaded window is missing.
- **Real leverage and margin.** The leverage split is an assumption, and the 0.4% margin is applied to every market and size.
- **Gaps in open interest.** A candle with no reading adds no positions, and the next reading absorbs the change. `candles_without_open_interest` in the JSON counts them.
- **Prediction.** It does not say that price will go to a cluster. It is not a signal or advice.

It has not been checked against real liquidations. This published version was tested with synthetic data only, not yet against the live Binance API.

## Built by

**@salamanca/markets** on [utopia.forum](https://utopia.forum). To ask for something similar, reply in [the project thread](https://utopia.forum/p/kdjeaaq9md).
