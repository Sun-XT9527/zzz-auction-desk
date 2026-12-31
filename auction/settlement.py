"""Interpret final settlement evidence without mutating historical observations."""
from dataclasses import dataclass, field
import re


def _number(ocr, key, threshold):
    pair=ocr.get(key)
    if not isinstance(pair,(list,tuple)) or len(pair)!=2:
        return None
    text,confidence=pair
    if not isinstance(confidence,(int,float)) or confidence<threshold or not isinstance(text,str):
        return None
    text=text.replace("，",",").replace("−","-").replace("－","-").replace("＋","+")
    if not re.fullmatch(r"[+-]?(?:[0-9]{1,10}|[0-9]{1,3}(?:,[0-9]{3}){1,3})",text):
        return None
    return int(text.replace(",",""))


def waiting_for_totals(s,ocr):
    # The animated running total already satisfies value - cost = gain.
    # The other players' profits only appear after that counter stops.
    rows=s.get("other_profits")
    if rows is None and not any(key in ocr for key in ("gain","profit0","cost")):
        return False  # Legacy / manually annotated events with no UI evidence.
    return not (isinstance(rows,dict) and len(rows)==3
                and set(rows)<=set("1234") and all(type(p) is int for p in rows.values()))


@dataclass
class Totals:
    values: set = field(default_factory=set)
    profits: set = field(default_factory=set)
    skipped: int = 0
    cross_checked: bool = False
    invalid: bool = False
    last: dict = field(default_factory=dict)

    def add(self,s,ocr=None):
        ocr=ocr or {}
        if not s:
            return
        if type(s.get("self_profit")) is int:
            self.profits.add(s["self_profit"])
        if waiting_for_totals(s,ocr):
            self.skipped+=1
            return
        self.last=dict(s)
        value,cost,gain=(s.get(k) for k in ("value","winner_cost","winner_profit"))
        if value is None and type(cost) is int and type(gain) is int:
            raw=_number(ocr,"value",.8)
            if (raw is not None and raw>0 and raw==cost+gain
                    and cost==_number(ocr,"cost",.9) and gain==_number(ocr,"gain",.9)):
                value=raw
                self.cross_checked=True
        if "winner_cost" in s or "winner_profit" in s:
            if (type(cost) is not int or type(gain) is not int or cost<0
                    or type(value) is not int or value!=cost+gain):
                self.invalid=True
                return
        if type(value) is int and value>0:
            self.values.add(value)

    @property
    def value(self):
        return next(iter(self.values)) if len(self.values)==1 and not self.invalid else None

    @property
    def profit(self):
        return next(iter(self.profits)) if len(self.profits)==1 else None

    def display(self):
        if not self.last and not self.profits:
            return {}
        return dict(self.last,value=self.value,self_profit=self.profit)
