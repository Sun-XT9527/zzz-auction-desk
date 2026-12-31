import hashlib
import json
import uuid
from copy import deepcopy

from .catalog import DB, MEASURES, candidates, semantic_key
from .evidence import coverage, catalog_groups
from .config import RULES
from .phases import DECISION_PHASES
from .settlement import Totals


def compact(d):
    return json.dumps(d, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def digest(d):
    return hashlib.sha256(compact(d).encode()).hexdigest()


class Game:
    def __init__(self, config):
        self.cfg = config
        self.reset()

    def reset(self):
        self.g = dict(rules_version=RULES["version"],game_id=uuid.uuid4().hex, room=self.cfg["room"], entry_fee=self.cfg["entry_fee"],
                      phase="idle", round=0, phase_id=0, state_version=0)
        self.items, self.known, self.history = {}, {}, []
        self.options, self.errors = [], []
        self.rank_menu={}
        self.rank_basis=None
        self.ranking=False
        self.unread={}
        self.coverage,self.excluded,_=coverage([],[])
        self.settled = False
        self.totals = Totals()
        self.key = self.previous = self.last = None
        self.latest = None
        self.confirming = False

    def board_already_known(self,items):
        """True only for a subset of the previously confirmed observations."""
        by_cells={tuple(sorted(obj["cells"])):obj for obj in self.items.values()}
        seen=set()
        for item in items:
            cells=tuple(sorted(item["cells"]))
            old=by_cells.get(cells)
            if not old or cells in seen or any(
                    v is not None and old.get(k)!=v for k,v in item.items() if k!="cells"):
                return False
            seen.add(cells)
        return True

    def merge_board(self, items):
        for it in items:
            cells = set(it["cells"])
            if not cells or not cells <= set(range(120)):
                self.errors.append("棋盘越界")
                continue
            overlaps = [i for i, obj in self.items.items() if cells.intersection(obj["cells"])]
            if len(overlaps)>1:
                self.errors.append("物件关联不明")
                continue
            idx = overlaps[0] if overlaps else len(self.items)+1
            old = self.items.get(idx, {})
            if (it.get("complete") and not set(old.get("cells",[])) <= cells) or (
                    old.get("complete") and not cells <= set(old["cells"])) or any(
                old.get(k) is not None and it.get(k) is not None and old[k]!=it[k] for k in ("q","cat","w","h","price")):
                self.errors.append("物件属性冲突")
                continue
            obj = {**old, **{k:v for k,v in it.items() if v is not None}, "id":idx}
            obj["cells"] = sorted(cells.union(old.get("cells",[])))
            obj["complete"] = bool(old.get("complete") or it.get("complete"))
            if old.get("complete") and "pos" in old:
                obj["pos"]=old["pos"]
            if not obj["complete"]:
                obj["w"] = obj["h"] = None
            self.items[idx] = obj

    def update(self, obs):
        self.confirming=False
        phase = obs["phase"]
        rnd = obs.get("round")
        if phase in ("idle","paused","unknown"):
            self.key = self.latest = None
            self.errors = obs.get("errors",[])
            self.g["remaining_s"] = None
            if phase=="idle":
                self.settled = True
            return
        if phase!="settlement" and (self.settled or obs.get("new_game") or
                (rnd==1 and phase=="buy" and (self.g["round"]>1 or self.g["phase"]=="final"))):
            self.reset()
        self.errors = list(obs.get("errors",[]))
        g = self.g
        if obs.get("obstructed") or (phase=="final" and obs.get("errors")):
            self.key=self.latest=None
            g["remaining_s"]=obs.get("remaining_s")
            return
        if phase=="final" and self.history and not self.settled:
            # Ranking and remaining attempts cannot move backwards within a final auction.
            previous=self.history[-1]
            bids=obs.get("bids")
            attempts=obs.get("attempts")
            old_attempts=g.get("attempts")
            previous_seats=g.get("seat_bids",{})
            seats=obs.get("seat_bids",{})
            if (any(seats[k]<previous_seats[k] for k in previous_seats.keys() & seats.keys()) or
                    (bids and max(bids)<max(previous)) or
                    (attempts is not None and old_attempts is not None and attempts>old_attempts)):
                self.errors.append("报价回退或次数异常，等待重新确认")
                self.key=self.latest=None
                return
        if phase!="history" and (phase!=g["phase"] or (rnd and rnd!=g["round"])):
            self.rank_menu={}
            self.rank_basis=None
            g["phase_id"]+=1
            g["phase"]=phase
            self.latest = None
            for k in ("bids","attempts","draft","leading","early_cost","seat_bids"):
                g.pop(k,None)
        if rnd:
            g["round"]=rnd
        for k in ("balance","spent","bounds","remaining_s","bids","attempts","draft","early_cost","leading",
                  "initiator","step","settlement","role","seat_bids","self_seat"):
            if k in obs:
                g[k]=obs[k]
        if obs.get("early_cost") is not None:
            g["last_early_offer"]=dict(round=rnd,cost=obs["early_cost"])
        if phase=="final":
            g["self_initiated"]=(g["self_seat"]==g["initiator"]
                                 if g.get("self_seat") and g.get("initiator") else None)
        if phase=="settlement":
            self.settled=True
            self.totals.add(obs.get("settlement"),obs.get("ocr"))
            g["settlement"]=self.totals.display()
            g["last_visible_high"]=max(self.history[-1]) if self.history and max(self.history[-1]) else None
        if g.get("bids") and (not self.history or self.history[-1]!=g["bids"]):
            self.history.append(g["bids"])
        self.merge_board(obs.get("items",[]))
        for c in obs.get("clues",[]):
            scope=(c.get("scope"),c.get("type"))
            if scope[1] in (*MEASURES,"价值","占格数","最高品质"):
                if c.get("value") is None:
                    if not any((v.get("scope"),v["type"])==scope for v in self.known.values()):
                        self.unread[scope]=c
                    continue
                self.unread.pop(scope,None)
            k=semantic_key(c)
            if not k:
                continue
            if k not in self.known:
                self.known[k]={**c, "round":c.get("round") or None, "sources":[c["source"]]}
            elif c["source"] not in self.known[k]["sources"]:
                self.known[k]["sources"].append(c["source"])
        self.coverage,self.excluded,issues=coverage(self.items.values(),self.known.values())
        self.errors.extend(issues)
        if phase!="history":
            self.options=obs.get("actions",[])
        facts = {k:v for k,v in g.items() if k not in ("remaining_s","draft","state_version")}
        state = digest([facts,list(self.items.values()),list(self.known),self.options])
        if state!=self.last:
            g["state_version"]+=1
            self.latest = None
            self.last=state
        # Keep logging every price change. A ranking describes the clues, not a
        # specific button price. Invalidate it if any underlying facts change.
        menu={a["id"]:a.get("text") for a in self.options if a["action"]=="bid_clue"}
        self.ranking=False
        if phase=="clue_bid" and menu:
            basis=digest([facts,list(self.items.values()),list(self.known)])
            if set(menu)=={1,2,3} and all(menu.values()) and not self.errors:
                self.rank_menu=menu
                self.rank_basis=basis
            if self.rank_basis==basis and menu.items()<=self.rank_menu.items():
                state=digest([basis,self.rank_menu])
                self.ranking=True
            elif any(menu.values()):
                self.errors.append("等待三条线索识别完整")
        self.key = state if self.options and not self.errors and phase in DECISION_PHASES and (
            not self.settled and g.get("remaining_s") and g.get("balance") is not None) else None
        if not self.key:
            self.latest=None

    def payload(self):
        return deepcopy(dict(game_state=self.g,board_items=list(self.items.values()),
            board_coverage=self.coverage,known_clues=list(self.known.values()),available_actions=self.options if self.key else [],auction_history=self.history,
            opponent_states=self.g.get("seat_bids"), previous_decision=self.previous,
            candidate_items=dict(version=DB["version"], verified_complete=False,
                grade_size_price_ranges=catalog_groups(self.coverage),
                by_id={str(k):candidates(v, () if v.get("q") else self.excluded,
                                        self.coverage["unassigned_by_quality"])
                       for k,v in self.items.items()}),
            decision_task=dict(risk=self.cfg["risk"],phase=self.g["phase"],remaining_s=self.g.get("remaining_s"),
                               rank_clues=self.ranking,unread_clues=len(self.unread))))
