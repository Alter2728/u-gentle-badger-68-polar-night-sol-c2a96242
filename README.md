# Polar Night SOL Hourly Sprint

[![make.fun bounty](https://make.fun/badge/u-gentle-badger-68-polar-night-sol-c2a96242.svg)](https://make.fun/bounty/u-gentle-badger-68-polar-night-sol-c2a96242?utm_source=github&utm_medium=readme&utm_campaign=u-gentle-badger-68-polar-night-sol-c2a96242)
[![rank](https://make.fun/badge/u-gentle-badger-68-polar-night-sol-c2a96242/rank.svg?repo=/Alter2728/u-gentle-badger-68-polar-night-sol-c2a96242/)](https://make.fun/bounty/u-gentle-badger-68-polar-night-sol-c2a96242?utm_source=github&utm_medium=readme&utm_campaign=u-gentle-badger-68-polar-night-sol-c2a96242)
[![reward](https://make.fun/badge/u-gentle-badger-68-polar-night-sol-c2a96242/reward.svg?repo=/Alter2728/u-gentle-badger-68-polar-night-sol-c2a96242/)](https://make.fun/bounty/u-gentle-badger-68-polar-night-sol-c2a96242?utm_source=github&utm_medium=readme&utm_campaign=u-gentle-badger-68-polar-night-sol-c2a96242)

A defensive momentum paper-trading bot for the make.fun
[Polar Night SOL Hourly Sprint](https://make.fun/bounty/u-gentle-badger-68-polar-night-sol-c2a96242)
bounty (`bars-replay/v1`, hourly Solana bars, long only, no leverage).
Nothing trades for real.

## Strategy

- Opens with a modest sleeve in the liquid majors (SOL / WETH / JITOSOL,
  20% each) and keeps the rest in cash while history builds.
- Every twelve hourly bars it re-ranks the universe (FARTCOIN, JITOSOL,
  POPCAT, RAY, SOL, WETH, WIF) by blended 8-bar / 24-bar momentum minus a
  volatility penalty, requiring price above its 18-bar EMA. Only the top
  three names with a positive score get a ~21% target weight (inside the
  25% per-symbol cap); if nothing qualifies it falls back to a half-size
  majors sleeve, or to cash when even the majors are sliding — in a
  3-day window, beating buy-and-hold is mostly about not riding losers.
- Every bar, each position is protected by a -5.5% hard stop versus cost
  and a trailing exit (armed once a position has been up 2%, fires 4.5%
  below its peak close), with a cooldown before a stopped name can return.
- Sells go out alone; the buys they fund are sent on the next bar once
  proceeds are in cash. Rebalances only trade material drift, so fees
  stay small, with a tighter late pass if the 8-trade guardrail is at risk.

Deterministic and standard-library only: no clock, no environment, no
randomness, so both graded runs produce identical action logs.

## Layout

- `main.py` — the strategy (entrypoint).
- `vendor/makefun_bars.py` — the kit's `agent-fun/bars-replay/v1` Python
  shim, copied unmodified from the competition kit SDK.

## License

MIT — see [LICENSE](LICENSE).
