#!/usr/bin/env python3
"""Selective momentum paper-trading bot for make.fun pumpfun-replay/v2.

Deterministic, standard library only, no clock / network / environment reads.
Speaks agent-fun/replay/v2: one JSON reply per batch on stdout.

Idea: most fresh pump.fun curves die; a minority keep attracting broad buy
flow for a few minutes. We only buy a young curve once, after it has already
proved demand (real reserves up, price up over a few hundred slots, many
distinct buyers, buy flow dominating sell flow, creator not dumping), sized
small under the 1%-of-real-reserve order cap. Exits are mechanical:
take-profit, stop-loss, trailing giveback, stale-position timeout and a
flow-collapse exit. A pacing rule relaxes the gates late in the window if
the distinct-coin guardrail (20 round trips of >= 0.01 SOL) is at risk.
"""

import json
import sys
from collections import deque

SOL = 1_000_000_000

# --- sizing / risk ---------------------------------------------------------
STAKE_LAMPORTS = 200_000_000         # 0.20 SOL target stake
MIN_BUY_LAMPORTS = 11_000_000        # above the 0.01 SOL round-trip floor
BUY_SLIPPAGE_BPS = 800
SELL_SLIPPAGE_BPS = 2_500            # exits must land; a failed tx also costs

# --- entry gates -----------------------------------------------------------
MIN_AGE_SLOTS = 20
MAX_AGE_SLOTS = 9_000
MIN_REAL_LAMPORTS = 1_500_000_000    # 1.5 SOL real reserves (cap >= 0.015)
MAX_REAL_LAMPORTS = 30_000_000_000
MIN_MULTIPLE = 1.30                  # price vs launch price
MAX_MULTIPLE = 3.0
MOM_SLOTS = 250                      # momentum lookback
MIN_MOMENTUM = 1.10
MAX_MOMENTUM = 1.60
FLOW_SLOTS = 600
MIN_FLOW_TRADES = 8
MIN_FLOW_BUYERS = 10
MIN_BUY_SELL_RATIO = 3.0
MIN_NET_FLOW_LAMPORTS = 300_000_000
MAX_PULLBACK = 0.88                  # price >= 88% of recent peak
BUY_COOLDOWN_SLOTS = 120              # spread entries out

# --- exits -----------------------------------------------------------------
TAKE_PROFIT = 1.20                   # value / cost
STOP_LOSS = 0.92
TRAIL_ARM = 1.12
TRAIL_GIVEBACK = 0.94                # sell if value <= peak * this
MAX_HOLD_SLOTS = 700

# --- pacing ----------------------------------------------------------------
TARGET_DISTINCT = 26                 # guardrail is 20; keep a margin
PACE_HORIZON_SLOTS = 45_000          # ~5h of a 6h final window


class Curve:
    __slots__ = ("mint", "created_slot", "creator", "price0", "price",
                 "real_quote", "complete", "hist", "flow", "peak_recent")

    def __init__(self, mint, slot):
        self.mint = mint
        self.created_slot = slot
        self.creator = None
        self.price0 = None
        self.price = None
        self.real_quote = 0
        self.complete = False
        self.hist = deque()          # (slot, price)
        self.flow = deque()          # (slot, is_buy, quote_lamports, user)
        self.peak_recent = 0.0


class Bot:
    def __init__(self, hello):
        self.caps = hello["caps"]
        fees = hello["fees"]
        self.tx_fee = int(fees["base_fee_lamports"]) + int(fees["priority_fee_lamports"])
        self.cash = int(hello["capital"]["lamports"])
        self.curves = {}
        self.positions = {}          # mint -> (tokens, cost)
        self.pending = {}            # client_id -> order dict
        self.tried = set()           # mints we already attempted to buy
        self.bought = set()          # mints with a filled buy
        self.entry = {}              # mint -> [buy_slot, peak_value_ratio]
        self.next_id = 1
        self.first_slot = None
        self.last_buy_slot = -10**9

    # -- state folding ------------------------------------------------------
    def curve(self, mint, slot):
        c = self.curves.get(mint)
        if c is None:
            c = Curve(mint, slot)
            self.curves[mint] = c
        return c

    @staticmethod
    def _price(vq, vt):
        return vq / vt if vt else None

    def apply_event(self, e):
        kind = e.get("event")
        mint = e.get("mint")
        if not mint:
            return
        slot = int(e.get("slot", 0))
        c = self.curve(mint, slot)
        if kind == "CreateEvent":
            c.created_slot = slot
            c.creator = e.get("creator")
            p = self._price(int(e["virtual_quote_reserves"]),
                            int(e["virtual_token_reserves"]))
            c.price0 = p
            c.price = p
            c.real_quote = 0
        elif kind == "TradeEvent":
            p = self._price(int(e["virtual_quote_reserves"]),
                            int(e["virtual_token_reserves"]))
            if p:
                c.price = p
                if c.price0 is None:
                    c.price0 = p
                c.hist.append((slot, p))
                while c.hist and slot - c.hist[0][0] > 2_000:
                    c.hist.popleft()
            c.real_quote = int(e.get("real_quote_reserves", 0))
            c.flow.append((slot, bool(e.get("is_buy")),
                           int(e.get("quote_amount", e.get("sol_amount", 0))),
                           e.get("user")))
            while c.flow and slot - c.flow[0][0] > FLOW_SLOTS:
                c.flow.popleft()
        elif kind == "CompleteEvent":
            c.complete = True

    def apply_batch(self, batch):
        slot = int(batch["slot"])
        if self.first_slot is None:
            self.first_slot = slot
        for f in batch.get("fills", []):
            order = self.pending.pop(f.get("client_id"), None)
            if f.get("status") == "filled" and f.get("side") == "buy":
                self.bought.add(f["mint"])
                self.entry.setdefault(f["mint"], [slot, 1.0])
            elif order is not None and order["side"] == "buy":
                pass  # rejected buy: mint stays in tried, never retried
        acct = batch["account"]
        self.cash = int(acct["cash_lamports"])
        self.positions = {}
        for p in acct.get("positions", []):
            tokens = int(p["token_amount"])
            if tokens > 0:
                self.positions[p["mint"]] = (tokens, int(p["cost_lamports"]))
                self.entry.setdefault(p["mint"], [slot, 1.0])
        for m in batch.get("marks", []):
            c = self.curve(m["mint"], int(m.get("slot", slot)))
            p = self._price(int(m["virtual_quote_reserves"]),
                            int(m["virtual_token_reserves"]))
            if p:
                c.price = p
            c.real_quote = int(m.get("real_quote_reserves", c.real_quote))
        for e in batch.get("events", []):
            self.apply_event(e)
        return slot

    # -- helpers ------------------------------------------------------------
    def free_cash(self):
        free = self.cash
        for o in self.pending.values():
            free -= self.tx_fee
            if o["side"] == "buy":
                free -= o["quote_lamports"]
        return free

    def committed(self):
        mints = set(self.positions)
        for o in self.pending.values():
            if o["side"] == "buy":
                mints.add(o["mint"])
        return len(mints)

    def pending_side(self, mint, side):
        return any(o["mint"] == mint and o["side"] == side
                   for o in self.pending.values())

    def order(self, side, mint, amount, slippage):
        cid = "o%d" % self.next_id
        self.next_id += 1
        key = "quote_lamports" if side == "buy" else "token_amount"
        o = {"side": side, "client_id": cid, "mint": mint,
             key: str(amount), "max_slippage_bps": slippage}
        self.pending[cid] = {"side": side, "mint": mint,
                             "quote_lamports": amount if side == "buy" else 0}
        return o

    def urgency(self, slot):
        """0 = relaxed/selective, 1 = guardrail at risk, loosen gates."""
        if len(self.bought) >= TARGET_DISTINCT:
            return 0.0
        elapsed = max(0, slot - (self.first_slot or slot))
        expected = TARGET_DISTINCT * min(1.0, elapsed / PACE_HORIZON_SLOTS)
        behind = expected - len(self.bought)
        if behind <= 2:
            return 0.0
        return min(1.0, behind / 10.0)

    # -- strategy -----------------------------------------------------------
    def exit_orders(self, slot, budget):
        orders = []
        for mint in sorted(self.positions):
            if len(orders) >= budget:
                break
            if self.pending_side(mint, "sell"):
                continue
            c = self.curves.get(mint)
            tokens, cost = self.positions[mint]
            if c is None or not c.price or cost <= 0:
                continue
            # Estimated liquidation value after ~1.25% sell-side fees.
            value = tokens * c.price * 0.9875
            ratio = value / cost
            info = self.entry.setdefault(mint, [slot, ratio])
            info[1] = max(info[1], ratio)
            held = slot - info[0]
            sell = (
                ratio >= TAKE_PROFIT
                or ratio <= STOP_LOSS
                or (info[1] >= TRAIL_ARM and ratio <= info[1] * TRAIL_GIVEBACK)
                or held >= MAX_HOLD_SLOTS
                or c.complete
            )
            if sell:
                orders.append(self.order("sell", mint, tokens,
                                         SELL_SLIPPAGE_BPS))
        return orders

    def entry_candidate(self, c, slot, urgency):
        if c.complete or c.mint in self.tried or c.mint in self.positions:
            return None
        if not c.price or not c.price0:
            return None
        age = slot - c.created_slot
        if age < MIN_AGE_SLOTS or age > MAX_AGE_SLOTS:
            return None
        min_real = MIN_REAL_LAMPORTS * (1.0 - 0.35 * urgency)
        if c.real_quote < min_real or c.real_quote > MAX_REAL_LAMPORTS:
            return None
        multiple = c.price / c.price0
        if multiple < MIN_MULTIPLE - 0.08 * urgency or multiple > MAX_MULTIPLE:
            return None
        # Momentum vs price about MOM_SLOTS ago.
        past = None
        for s, p in c.hist:
            if s <= slot - MOM_SLOTS:
                past = p
            else:
                break
        if past is None:
            return None
        momentum = c.price / past
        if momentum < MIN_MOMENTUM - 0.03 * urgency or momentum > MAX_MOMENTUM:
            return None
        # Recent peak / pullback.
        peak = max((p for s, p in c.hist if slot - s <= 1_500), default=c.price)
        if c.price < peak * (MAX_PULLBACK - 0.05 * urgency):
            return None
        # Flow breadth and direction over FLOW_SLOTS.
        buys = sells = 0
        buyers = set()
        trades = 0
        creator_sold = False
        for s, is_buy, quote, user in c.flow:
            trades += 1
            if is_buy:
                buys += quote
                if user:
                    buyers.add(user)
            else:
                sells += quote
                if user and user == c.creator:
                    creator_sold = True
        if creator_sold:
            return None
        if trades < MIN_FLOW_TRADES - int(3 * urgency):
            return None
        if len(buyers) < MIN_FLOW_BUYERS - int(2 * urgency):
            return None
        if buys < sells * (MIN_BUY_SELL_RATIO - 0.7 * urgency):
            return None
        if buys - sells < MIN_NET_FLOW_LAMPORTS * (1.0 - 0.5 * urgency):
            return None
        # Score: momentum and breadth, penalise late multiples.
        score = (momentum - 1.0) * 2.0 + min(len(buyers), 30) / 30.0 \
            + min((buys - sells) / SOL, 3.0) / 3.0 - max(0.0, multiple - 2.5) * 0.15
        return score

    def entry_orders(self, slot, budget):
        if budget <= 0:
            return []
        urgency = self.urgency(slot)
        cooldown = BUY_COOLDOWN_SLOTS if urgency < 0.5 else 5
        if slot - self.last_buy_slot < cooldown:
            return []
        slots_free = self.caps["max_open_positions"] - self.committed()
        if slots_free <= 0:
            return []
        scored = []
        for mint in sorted(self.curves):
            c = self.curves[mint]
            score = self.entry_candidate(c, slot, urgency)
            if score is not None:
                scored.append((score, mint))
        scored.sort(key=lambda t: (-t[0], t[1]))
        orders = []
        free = self.free_cash()
        for _score, mint in scored:
            if len(orders) >= min(budget, slots_free, 1):
                break
            c = self.curves[mint]
            cap = c.real_quote * self.caps["max_order_bps_of_real_reserve"] // 10_000
            amount = min(STAKE_LAMPORTS, int(cap * 0.97))
            if amount < MIN_BUY_LAMPORTS:
                continue
            if free < amount + self.tx_fee:
                continue
            self.tried.add(mint)
            self.last_buy_slot = slot
            orders.append(self.order("buy", mint, amount, BUY_SLIPPAGE_BPS))
            free -= amount + self.tx_fee
        return orders

    def on_batch(self, batch):
        slot = self.apply_batch(batch)
        budget = self.caps["max_orders_per_batch"]
        orders = self.exit_orders(slot, budget)
        orders += self.entry_orders(slot, budget - len(orders))
        return orders


def main():
    bot = None
    out = sys.stdout
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        msg = json.loads(line)
        kind = msg.get("type")
        if kind == "hello":
            bot = Bot(msg)
        elif kind == "batch":
            orders = bot.on_batch(msg) if bot else []
            out.write(json.dumps({"type": "reply", "seq": msg["seq"],
                                  "orders": orders},
                                 separators=(",", ":")) + "\n")
            out.flush()
        elif kind == "done":
            return


if __name__ == "__main__":
    main()
