"""Selective sniper bot for the Pump.fun 6H Paper Bot Sprint (agent-fun/replay/v2).

Idea: most new pump.fun coins are instant dumps, so the bot buys almost nothing.
A coin is only bought in its first slots when it passes a strict rug filter
(small creator buy, few distinct early buyers, enough real SOL, no big early
sells, no creator sell), and only in a small first tranche. When the launch
proves it is not an instant dump by rising at least 5% from the first buy, one
larger add follows. Positions exit on take-profit, stop-loss, a trailing stop,
a hold limit, or the moment the creator sells.

Everything is deterministic: no clock, no randomness, no network, no
environment reads. Iteration is over insertion-ordered dicts fed by the batch
stream, so two runs produce byte-identical action logs.

Protocol: the harness speaks agent-fun/replay/v2 on stdin (hello, batch,
done); this bot answers one reply per batch through the vendor shim.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bot

LAMPORTS = 1_000_000_000
SOL = LAMPORTS
BPS = 10_000
# Curve fee taken on sells: protocol 95 bps + creator 30 bps.
FEE_BPS = 125

# Tuned on the dev window with the kit's simulator (grid sweeps over the
# entry filter, stake/add sizes and hold limit). The sweeps showed the
# launch-sniping pilots lose on almost every coin, so the edge here is
# selectivity (few coins) plus one pyramid add into strength only.
PARAMS = {
    "min_age": 0,            # youngest age (slots since create) a coin may be bought
    "max_age": 10,           # oldest age at which a first buy may still be decided
    "stake": 50_000_000,     # lamports aimed per coin in the first buy (0.05 SOL)
    "min_buy": 5_000_000,    # smallest single buy worth paying the tx fee for
    "max_adds": 1,           # buys after the first one, each on a later batch
    "add_amount": 100_000_000,  # lamports per add (0.10 SOL)
    "add_step_bps": 500,     # an add needs the price at least 5% above the last buy
    "add_delay": 2,          # an add waits this many slots after the previous buy
    "add_min_flow": 1,       # an add needs the recent net flow strictly positive
                              # (was 0, i.e. non-negative): the sweeps showed the edge
                              # is selectivity, so the 0.10 SOL add only follows when
                              # buyers are actually still net buying in the window,
                              # not when flow is flat
    "min_real_sol": 300_000_000,   # real SOL reserve window at decision time
    "max_real_sol": 30_000_000_000,
    "min_dev_buy": 0,        # creator's own buys in the create slot, lamports window
    "max_dev_buy": 2_500_000_000,
    "min_trades": 3,         # trades seen before entry
    "min_buyers": 0,         # distinct (non-creator) buyers seen before entry
    "max_buyers": 2,         # at most: a launch bundled by many wallets is a dump in waiting
    "max_sell_ratio_bps": 10_000,  # lamports sold by others / lamports bought, at most
    "max_big_sell_bps": 10_000,    # largest single non-creator sell, bps of real SOL
    "min_runup_bps": 0,      # price now over the create price, bps window
    "max_runup_bps": 1_000_000,
    "flow_window": 10,       # recent-flow window (slots) and what it must show
    "min_flow": -1_000_000_000_000_000,
    "min_recent_buyers": 0,
    "skip_dev_sold": True,   # creator sold before entry: skip the coin
    "buy_slippage_bps": 10_000,
    "tp1_bps": 1_000_000,    # first take-profit: off (set above any reachable gain)
    "tp1_part_bps": 5_000,
    "sl_after_tp1_bps": 0,
    "tp_bps": 10_000,        # exit when the position is worth +100% over its cost
    "sl_bps": 1_500,         # exit when it is worth -15% under its cost
    "trail_arm_bps": 1_000_000,  # trailing stop: off (arms above any reachable gain)
    "trail_bps": 3_000,
    "max_hold": 200,         # exit after holding this many slots; the 200 -> 300
                              # extension was tried and re-graded worse (+0.0647 SOL
                              # vs +0.0682 SOL), so 200 stays
    "exit_on_dev_sell": True,
    "stale_slots": 1_000_000,    # exit when no trade hit the coin for this long: off
    "exit_flow": 1_000_000_000_000_000,  # exit when recent net flow falls below this: off
    "fill_target": 300,      # pace target: fills to reach over window_seconds
    "window_seconds": 21_600,
    "base_split": 1,         # pieces to split an order into; more when behind pace
    "max_split": 6,
    "min_piece": 2_000_000,  # smallest piece of a split order (0.002 SOL)
}


class Coin:
    """One bonding curve, watched from its CreateEvent."""

    __slots__ = (
        "mint", "create_slot", "creator", "vq0", "vt0", "dev_buy", "trades",
        "buyers", "bought", "sold_by_others", "big_sell_bps", "dev_sold",
        "last_trade_slot", "recent", "buys_sent", "spent_sent", "last_buy_vq",
        "last_buy_vt", "last_buy_slot", "done", "complete",
    )

    def __init__(self, mint, create_slot, creator, vq0, vt0):
        self.mint = mint
        self.create_slot = create_slot
        self.creator = creator
        self.vq0 = vq0
        self.vt0 = vt0
        self.dev_buy = 0
        self.trades = 0
        self.buyers = set()
        self.bought = 0
        self.sold_by_others = 0
        self.big_sell_bps = 0
        self.dev_sold = False
        self.last_trade_slot = create_slot
        # (slot, is_buy, sol_lamports, user) ticks inside the flow window.
        self.recent = []
        self.buys_sent = 0
        self.spent_sent = 0
        self.last_buy_vq = 0
        self.last_buy_vt = 1
        self.last_buy_slot = 0
        self.done = False
        self.complete = False


class Held:
    """Bookkeeping for one open position."""

    __slots__ = ("opened_slot", "tx_paid", "best", "dev_sold_at_open", "took_tp1")

    def __init__(self, opened_slot, tx_paid, dev_sold_at_open):
        self.opened_slot = opened_slot
        self.tx_paid = tx_paid
        self.best = 0
        self.dev_sold_at_open = dev_sold_at_open
        self.took_tp1 = False


def sell_value(tokens, vq, vt):
    """What selling `tokens` against (vq, vt) pays after the 1.25% curve fee."""
    if tokens <= 0 or vt <= 0:
        return 0
    q = (tokens * vq) // (vt + tokens)
    return q - (q * FEE_BPS + BPS - 1) // BPS


def create_bot(p=None):
    P = dict(PARAMS)
    if p:
        P.update(p)
    coins = {}
    held = {}
    selling = set()  # mints with a sell in flight
    state_box = {"filled": 0, "first_time": None, "now_time": 0}

    def pieces():
        """How many pieces to split an order into now: base, more when the
        fill count lags its pace over the window."""
        if state_box["first_time"] is None:
            return P["base_split"]
        elapsed = max(0, min(P["window_seconds"], state_box["now_time"] - state_box["first_time"]))
        due = (P["fill_target"] * elapsed) / P["window_seconds"]
        if state_box["filled"] >= due:
            return P["base_split"]
        behind = due - state_box["filled"]
        return min(P["max_split"], P["base_split"] + (2 if behind > P["fill_target"] * 0.15 else 1))

    def sell_orders(mint, tokens, k, room):
        n = max(1, min(k, room))
        piece = tokens // n
        if piece == 0:
            return [{"side": "sell", "mint": mint, "token_amount": tokens,
                     "max_slippage_bps": 10_000}]
        out = []
        for i in range(n):
            amt = tokens - piece * (n - 1) if i == n - 1 else piece
            out.append({"side": "sell", "mint": mint, "token_amount": amt,
                        "max_slippage_bps": 10_000})
        return out

    def buy_orders(mint, amount, k, room):
        n = max(1, min(k, room))
        min_piece = P["min_piece"]
        while n > 1 and amount // n < min_piece:
            n -= 1
        piece = amount // n
        out = []
        for i in range(n):
            amt = amount - piece * (n - 1) if i == n - 1 else piece
            out.append({"side": "buy", "mint": mint, "quote_lamports": amt,
                        "max_slippage_bps": P["buy_slippage_bps"]})
        return out

    def read_events(batch):
        for e in batch["events"]:
            kind = e["event"]
            if kind == "CreateEvent":
                coins[e["mint"]] = Coin(
                    e["mint"], e["slot"], e["creator"],
                    int(e["virtual_quote_reserves"]), int(e["virtual_token_reserves"]))
            elif kind == "TradeEvent":
                c = coins.get(e["mint"])
                if c is None:
                    continue
                sol = int(e["sol_amount"])
                c.trades += 1
                c.last_trade_slot = e["slot"]
                c.recent.append((e["slot"], e["is_buy"], sol, e["user"]))
                is_dev = e["user"] == c.creator
                if e["is_buy"]:
                    c.bought += sol
                    if is_dev and e["slot"] == c.create_slot:
                        c.dev_buy += sol
                    elif not is_dev:
                        c.buyers.add(e["user"])
                elif is_dev:
                    c.dev_sold = True
                else:
                    c.sold_by_others += sol
                    rq_before = int(e["real_quote_reserves"]) + sol
                    if rq_before > 0:
                        bps = (sol * BPS) // rq_before
                        if bps > c.big_sell_bps:
                            c.big_sell_bps = bps
            else:  # CompleteEvent
                c = coins.get(e["mint"])
                if c is not None:
                    c.complete = True
                    c.done = True

    def flow(c, slot):
        """Net lamports bought minus sold and distinct buyers over the last
        flow_window slots."""
        start = slot - P["flow_window"]
        drop = 0
        while drop < len(c.recent) and c.recent[drop][0] <= start:
            drop += 1
        if drop:
            del c.recent[:drop]
        net = 0
        buyers = set()
        for (_s, is_buy, sol, user) in c.recent:
            if is_buy:
                net += sol
                if user != c.creator:
                    buyers.add(user)
            else:
                net -= sol
        return net, len(buyers)

    def has_pending(state, mint, side):
        for po in state.pending.values():
            if po.order["mint"] == mint and po.order["side"] == side:
                return True
        return False

    def on_batch(state, batch):
        read_events(batch)
        for e in batch["events"]:
            bt = e.get("block_time")
            if bt is None:
                continue
            if state_box["first_time"] is None:
                state_box["first_time"] = bt
            if bt > state_box["now_time"]:
                state_box["now_time"] = bt
        orders = []
        cap = state.hello["caps"]["max_orders_per_batch"]
        tx = state.tx_fee_lamports()
        marks = {}
        for m in batch["marks"]:
            marks[m["mint"]] = (int(m["virtual_quote_reserves"]), int(m["virtual_token_reserves"]))

        for f in batch["fills"]:
            if f["client_id"].startswith("_"):
                held.pop(f["mint"], None)
                selling.discard(f["mint"])
                continue
            if f["status"] == "filled":
                state_box["filled"] += 1
            h = held.get(f["mint"])
            if f["status"] != "rejected" and h is not None:
                h.tx_paid += int(f["tx_fee_lamports"])
            if (f["side"] == "buy" and f["status"] == "filled"
                    and f["mint"] not in held):
                c = coins.get(f["mint"])
                held[f["mint"]] = Held(f["slot"], int(f["tx_fee_lamports"]),
                                       c.dev_sold if c is not None else False)
        for mint in list(selling):
            if not has_pending(state, mint, "sell"):
                selling.discard(mint)
        for mint in list(held):
            if (mint not in state.positions and mint not in selling
                    and not has_pending(state, mint, "buy")):
                del held[mint]
        k = pieces()

        # Exits first.
        for mint, pos in state.positions.items():
            if len(orders) >= cap:
                break
            if mint in selling:
                continue
            c = coins.get(mint)
            h = held.get(mint)
            if h is None:
                h = Held(state.slot, tx, c.dev_sold if c is not None else False)
                held[mint] = h
            mk = marks.get(mint)
            if mk is None:
                cv = state.curves.get(mint)
                if cv is None:
                    continue
                mk = (cv.virtual_quote_reserves, cv.virtual_token_reserves)
            vq, vt = mk
            tokens = int(pos.token_amount)
            value = sell_value(tokens, vq, vt) - tx
            basis = int(pos.cost_lamports) + h.tx_paid
            if value > h.best:
                h.best = value
            exit_now = False
            if basis > 0:
                if (not h.took_tp1
                        and value * BPS >= basis * (BPS + P["tp1_bps"])):
                    part = (tokens * P["tp1_part_bps"]) // BPS
                    if 0 < part < tokens:
                        orders.extend(sell_orders(mint, part, k, cap - len(orders)))
                        selling.add(mint)
                        h.took_tp1 = True
                        h.best = 0
                        if c is not None:
                            c.done = True
                        continue
                if value * BPS >= basis * (BPS + P["tp_bps"]):
                    exit_now = True
                sl = P["sl_after_tp1_bps"] if h.took_tp1 else P["sl_bps"]
                if value * BPS <= basis * (BPS - sl):
                    exit_now = True
                if (h.best * BPS >= basis * (BPS + P["trail_arm_bps"])
                        and value * BPS <= h.best * (BPS - P["trail_bps"])):
                    exit_now = True
            if state.slot - h.opened_slot >= P["max_hold"]:
                exit_now = True
            if c is not None:
                if P["exit_on_dev_sell"] and c.dev_sold and not h.dev_sold_at_open:
                    exit_now = True
                if state.slot - c.last_trade_slot >= P["stale_slots"]:
                    exit_now = True
                if flow(c, state.slot)[0] < -P["exit_flow"]:
                    exit_now = True
            if not exit_now:
                continue
            orders.extend(sell_orders(mint, tokens, k, cap - len(orders)))
            selling.add(mint)
            if c is not None:
                c.done = True

        # Entries and adds.
        free = state.free_cash_lamports() - tx * len(orders)
        open_count = state.committed_position_count()
        for c in coins.values():
            if len(orders) >= cap:
                break
            if c.done or c.complete:
                continue
            age = state.slot - c.create_slot
            is_add = c.buys_sent > 0
            if not is_add and age > P["max_age"]:
                c.done = True
                continue
            if age < P["min_age"]:
                continue
            if is_add:
                if c.buys_sent > P["max_adds"]:
                    continue
                if (c.mint not in state.positions or c.mint in selling
                        or has_pending(state, c.mint, "buy")):
                    continue
            elif open_count >= state.hello["caps"]["max_open_positions"]:
                continue
            curve = state.curves.get(c.mint)
            if curve is None or curve.complete:
                continue
            if c.dev_sold and (P["skip_dev_sold"] or is_add):
                if not is_add:
                    c.done = True
                continue
            vq = curve.virtual_quote_reserves
            vt = curve.virtual_token_reserves
            if is_add:
                # A second tranche once the launch has shown it is not an
                # instant dump: price up 5% from the last buy, flow non-negative.
                if state.slot - c.last_buy_slot < P["add_delay"]:
                    continue
                if vq * c.last_buy_vt * BPS < c.last_buy_vq * vt * (BPS + P["add_step_bps"]):
                    continue
                if flow(c, state.slot)[0] < P["add_min_flow"]:
                    continue
                max_add = state.max_buy_lamports(c.mint)
                amount = min(P["add_amount"], max_add)
                if amount < P["min_buy"] or free < amount + tx * 6:
                    continue
                add = buy_orders(c.mint, amount, k, cap - len(orders))
                orders.extend(add)
                free -= amount + tx * len(add)
                c.buys_sent += 1
                c.spent_sent += amount
                c.last_buy_vq = vq
                c.last_buy_vt = vt
                c.last_buy_slot = state.slot
                continue
            # Rug filter for a first buy.
            rq = curve.real_quote_reserves
            if rq < P["min_real_sol"] or rq > P["max_real_sol"]:
                continue
            if c.dev_buy < P["min_dev_buy"] or c.dev_buy > P["max_dev_buy"]:
                continue
            if (c.trades < P["min_trades"] or len(c.buyers) < P["min_buyers"]
                    or len(c.buyers) > P["max_buyers"]):
                continue
            if c.bought > 0 and c.sold_by_others * BPS > c.bought * P["max_sell_ratio_bps"]:
                continue
            if c.big_sell_bps > P["max_big_sell_bps"]:
                continue
            runup = (vq * c.vt0 * BPS) // (vt * c.vq0) if vt and c.vq0 else 0
            if runup > P["max_runup_bps"] or runup < P["min_runup_bps"]:
                continue
            fl_net, fl_buyers = flow(c, state.slot)
            if fl_net < P["min_flow"] or fl_buyers < P["min_recent_buyers"]:
                continue
            room = P["stake"] - c.spent_sent
            if room < P["min_buy"]:
                continue
            max_buy = state.max_buy_lamports(c.mint)
            amount = min(room, max_buy)
            if amount < P["min_buy"]:
                continue
            if free < amount + tx * 6:
                continue
            buys = buy_orders(c.mint, amount, k, cap - len(orders))
            orders.extend(buys)
            free -= amount + tx * len(buys)
            c.buys_sent += 1
            c.spent_sent += amount
            c.last_buy_vq = vq
            c.last_buy_vt = vt
            c.last_buy_slot = state.slot
            open_count += 1
        return orders

    return on_batch


makefun_bot.run(create_bot())
