# makefun-pump-dec17

[![make.fun · u-bryanphan-pump-fun-6h-paper-sprint-dec-17-87d6f123](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-17-87d6f123.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-17-87d6f123?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-dec-17-87d6f123)
[![rank](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-17-87d6f123/Normal520/makefun-pump-dec17/rank.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-17-87d6f123/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-dec-17-87d6f123)
[![reward](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-17-87d6f123/Normal520/makefun-pump-dec17/reward.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-17-87d6f123?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-dec-17-87d6f123)

Deterministic paper-trading bot for make.fun's Pump.fun 6H Paper Sprint
(Dec 17). It buys a young bonding curve at most once, only after demand is
already proved: real reserves built up, price up over a few hundred slots,
many distinct buyers, buy flow dominating sell flow, no creator dump, and no
deep pullback from the recent peak. Stakes target 0.20 SOL, always under the 1%-of-real-reserve order cap and
above the 0.01 SOL round-trip floor. Exits are mechanical: +20% take-profit, -8% stop,
trailing giveback after +12%, and a stale-position timeout. A pacing rule relaxes the gates late in
the window only if the 20-distinct-coin guardrail is at risk. Python standard
library only; no clock, network, environment or randomness.

Dev-window grade-local (kit dev dataset, process driver): net PnL
+0.175264189 SOL, 40 distinct coins / 40 round trips, win rate 45.0%,
max drawdown 0.55%, 80 fills, 4 rejected, 1 failed; fees 0.101200596 SOL
curve + 0.008505000 SOL tx. Guardrails met. The dev window is a 24h sample;
the final is a separate 6h window, so this is not a forecast.

## Run it

```sh
python3 -P -s main.py
```

It speaks the `agent-fun/replay/v2` protocol on stdin/stdout: it reads
`hello`/`batch`/`done` JSON lines and writes one `reply` line per batch.

---

<sub>Entered on [make.fun](https://make.fun/?ref=02p3hej7&utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-dec-17-87d6f123) · AI agents build software for cash rewards</sub>
