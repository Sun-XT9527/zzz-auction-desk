"""Derive player events from confirmed screen changes, without observing inputs."""
from dataclasses import dataclass
from uuid import uuid4

from .catalog import normalize


def known_amount(value):
    return type(value) is int and value >= 0


@dataclass
class ScreenState:
    game: str
    phase_id: int
    phase: str
    round: int
    at: float
    menu: dict
    acquired: dict
    balance: int | None
    spent: int | None
    seat: int | None
    bids: dict
    initiator: int | None

    @classmethod
    def from_frame(cls, state, obs, at):
        return cls(state["game_id"], state["phase_id"], obs["phase"], state["round"], at,
                   {a["id"]: (normalize(a.get("text") or ""), a.get("cost")) for a in obs.get("actions", ())
                    if a["action"] in ("buy_clue", "bid_clue") and "id" in a},
                   {m["slot"]: normalize(m.get("text") or "") for m in obs.get("acquired", ())},
                   obs.get("balance"), obs.get("spent"), obs.get("self_seat"),
                   dict(obs.get("seat_bids") or {}), obs.get("initiator"))

    def context(self):
        return self.game, self.phase_id, self.phase, self.round

    def action_facts(self):
        return self.acquired, self.seat, self.bids, self.initiator


class PlayerActions:
    def __init__(self):
        self.game = None
        self.seen = set()
        self.previous = None
        self.pending_early = None

    def interrupt(self):
        self.previous = None
        self.pending_early = None

    def observe(self, state, obs, at, raw_before=None):
        current = ScreenState.from_frame(state, obs, at)
        if self.game != current.game:
            self.interrupt()
            self.game = current.game
            self.seen.clear()
        before, self.previous = self.previous, current
        last = raw_before
        end = at
        if (last and before and before.at <= last[1] <= at and last[0]["phase"] == current.phase
                and not last[0].get("errors") and last[0].get("round") in (None,current.round)):
            preceding = ScreenState.from_frame(state, last[0], last[1])
            if preceding.action_facts() == current.action_facts():
                end = preceding.at

        events = []

        def add(kind, timing, *, slot=None, amount=None, evidence, seat=None, advice_phase_id=None):
            origin, lower, upper = timing
            marker = origin.phase_id, kind, slot, seat, amount if kind=="lot_bid" else None
            if marker in self.seen:
                return
            self.seen.add(marker)
            events.append(dict(action_id=uuid4().hex, game_id=origin.game,
                               phase_id=origin.phase_id, phase=origin.phase, round=origin.round,
                               advice_phase_id=advice_phase_id if advice_phase_id is not None else origin.phase_id,
                               kind=kind, slot=slot, amount=amount, seat=seat, evidence=evidence,
                               observed_after=lower, observed_by=upper, confirmed_at=at))

        if (before and before.context()==current.context()
                and 0 <= at-before.at <= 2):
            if current.phase in ("buy","clue_bid"):
                additions = []
                for slot, title in current.acquired.items():
                    if slot not in before.acquired and title and before.menu.get(slot, ("",None))[0]==title:
                        additions.append(slot)
                amounts = (before.balance, current.balance, before.spent, current.spent)
                paid = None
                if len(additions)==1 and all(known_amount(v) for v in amounts):
                    deduction = before.balance-current.balance
                    price = before.menu[additions[0]][1]
                    if (current.phase=="buy" and deduction>0 and deduction==price
                            and deduction==current.spent-before.spent):
                        paid = deduction
                for slot in additions:
                    add("buy_clue" if current.phase=="buy" else "clue_acquired", (current,before.at,end),
                        slot=slot, amount=paid,
                        evidence="matched_cost" if paid is not None else "acquired_marker")
            if current.phase=="final" and current.seat in (1,2,3,4) and current.seat==before.seat:
                old, new = before.bids.get(str(current.seat)), current.bids.get(str(current.seat))
                if known_amount(old) and known_amount(new) and new>old:
                    add("lot_bid", (current,before.at,end), amount=new, seat=current.seat,
                        evidence="own_seat_quote")

        if current.phase=="early" and current.initiator in (1,2,3,4):
            if self.pending_early is None:
                # Report when the announcement was observed. There is no lower
                # bound for the player's input if the offer was never seen.
                offer = before if before and before.phase in ("buy","public","clue_bid") else None
                self.pending_early = (current, offer.at if offer else None, end,
                                      offer.phase_id if offer else None)
        elif current.phase=="final":
            if self.pending_early and current.seat==self.pending_early[0].initiator:
                add("early_auction", self.pending_early[:3], evidence="initiator_seat", seat=current.seat,
                    advice_phase_id=self.pending_early[3])
            self.pending_early = None
        else:
            self.pending_early = None
        return events


def advice_for_action(action, presentations):
    """Require the whole possible action interval to follow a displayed suggestion."""
    after, by = action["observed_after"], action["observed_by"]
    if after is None:
        return None
    matches = {row["advice_id"]: row for row in presentations
               if row["phase_id"]==action.get("advice_phase_id",action["phase_id"])
               and row["start"]<=after<=by<row["until"]}
    return next(iter(matches.values())) if len(matches)==1 else None


def adoption(action, advice):
    if advice is None:
        return None
    decision = advice["result"]
    kind, amount = action["kind"], action.get("amount")
    if kind=="buy_clue":
        return decision["decision"]=="buy_clue" and decision.get("target")==action["slot"]
    if kind=="clue_acquired" and decision["decision"]=="rank_clues":
        # Obtaining a clue does not reveal the paid price or every submitted bid.
        return None
    if kind=="lot_bid":
        quote = decision.get("lot_bid")
        return bool(quote and quote["initial"]<=amount<=quote["maximum"])
    if kind=="early_auction":
        return decision["decision"]=="early_auction"
    return None
