"""Capture the intervals during which the UI had an unexpired suggestion."""
from uuid import uuid4


class AdvicePresentation:
    def __init__(self, emit):
        self.emit = emit
        self.active = None

    def update(self, data, now):
        advice_id = data.get("advice_id")
        until = data.get("ttl") or 0
        if not data.get("result") or until<=now:
            advice_id = None
        active = self.active
        if active and (active["advice_id"]!=advice_id or active["until"]<=now):
            self.emit(active["game_id"], now, "advice_ended",
                      dict(span_id=active["span_id"], until=min(now,active["until"])))
            self.active = active = None
        if advice_id is None:
            return
        if active:
            active["until"] = until
            return
        game = data["g"]
        self.active = dict(span_id=uuid4().hex, advice_id=advice_id, game_id=game["game_id"],
                           phase_id=game["phase_id"], round=game["round"], start=now, until=until,
                           result=data["result"])
        self.emit(game["game_id"], now, "advice_presented", dict(self.active))
