"""Read-only view of local observations. Never schedules a decision."""
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QComboBox, QDialog, QHBoxLayout, QLabel, QPushButton,
                               QTextEdit, QVBoxLayout, QWidget, QTabWidget)
from .statistics import Overview, matches
from .settlement import Totals
from .player_actions import adoption, advice_for_action

PHASES={"buy":"个人线索","public":"公共线索","clue_bid":"线索拍卖","early":"提前抢拍",
        "final":"最终竞拍","history":"已有线索","idle":"大厅","settlement":"结算","paused":"弹窗遮挡","unknown":"等待稳定画面"}
ACTIONS={"rank_clues":"线索优先级","buy_clue":"购买线索","bid_clue":"竞拍线索","hold":"等待","pass":"放弃出价",
         "skip":"跳过","early_auction":"发起抢拍","bid_lot":"竞拍盲盒"}


def money(n):
    return f"{n:,}" if type(n) is int else "—"


def rank_rows(result,actions):
    prices={a["id"]:a["cost"] for a in actions if a["action"]=="bid_clue"}
    rows=[]
    for item in result["ranking"]:
        idx=item["id"]
        price=prices.get(idx)
        value=item["expected"]
        state=("不拍" if not value else "不可拍" if price is None else
               "超价" if price>value else "范围内")
        rows.append((idx,value,price,state))
    return rows


def history_path():
    return Path(os.getenv("LOCALAPPDATA","."))/"AuctionDesk"/"history.sqlite3"


def query(path, sql, args=()):
    if not path.is_file():
        return []
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True,timeout=.25)) as db:
        return db.execute(sql,args).fetchall()


def games(path):
    return query(path, """
        SELECT game_id,datetime(min(created),'localtime'),
               CASE WHEN kind='replay' THEN 'replay' ELSE 'live' END AS source
        FROM log WHERE kind IN ('live','replay','diagnostic')
        GROUP BY game_id,source
        HAVING max(CASE WHEN kind IN ('live','replay') AND json_valid(data)
                        THEN json_extract(data,'$.observation.phase') END
                   IN ('buy','public','clue_bid','early','final','history','settlement'))
             OR (max(kind='diagnostic') AND NOT max(kind='live'))
        ORDER BY max(rowid) DESC LIMIT 100
    """)


def details(path,gid):
    rows=query(path,"SELECT at,kind,data FROM log WHERE game_id=? ORDER BY rowid",(gid,))
    rows=[(at,kind,json.loads(raw)) for at,kind,raw in rows]
    presentations={}
    for _,kind,data in rows:
        if kind=="advice_presented":
            presentations[data["span_id"]]=data.copy()
        elif kind=="advice_ended" and data["span_id"] in presentations:
            presentations[data["span_id"]]["until"]=data["until"]
    g={}
    result={}
    totals=Totals()
    decisions=0
    blocked=0
    offline=False
    known=[]
    timeline=[]
    issues=[]
    tokens=calls=0
    last_bids=None
    start=None
    is_replay=any(kind=="replay" for _,kind,_ in rows)
    for at,kind,data in rows:
        if start is None:
            start=at
        ts=f"{at if is_replay else at-start:5.1f}s"
        if kind=="advice_presented":
            timeline.append(f"{ts}    建议已展示 · {ACTIONS.get(data['result']['decision'],'—')}")
            continue
        if kind=="advice_ended":
            continue
        if kind=="player_action":
            names={"buy_clue":"个人线索到手","clue_acquired":"拍卖线索出现获得标记",
                   "lot_bid":"本人终拍报价已更新","early_auction":"本人发起抢拍"}
            name=names[data["kind"]]
            if data.get("slot"):
                name+=f" #{data['slot']}"
            if data["kind"]=="lot_bid":
                name+=f" · 报价 {money(data['amount'])}"
            elif data["kind"] in ("clue_acquired","buy_clue"):
                name+=f" · 实付 {money(data['amount'])}"
            matched=advice_for_action(data,presentations.values()) if not is_replay else None
            followed=adoption(data,matched)
            if matched:
                label="与建议一致" if followed is True else "与建议不同" if followed is False else "采纳无法判断"
                name+=f" · {label}"
            elif not is_replay:
                name+=" · 无法关联有效建议"
            timeline.append(f"{ts}    本人操作 · {name}")
            continue
        if kind=="diagnostic":
            if data.get("reason","").startswith("离线") or data.get("offline"):
                offline=True
            phase=PHASES.get(data.get("phase"),"未知阶段")
            timeline.append(f"{ts}    第 {data.get('round') or '—'} 轮 · {phase} · {data['reason']}")
            continue
        if kind=="cloud":
            calls+=data.get("attempts",1)
            tokens+=data.get("tokens") or 0
            decision=data.get("result")
            status=data.get("status","—")
            if data.get("error"):
                status+=" · "+data["error"]
            elapsed=money(data.get("ms"))
            line=f"{ts}    云端 · {status} · {elapsed} ms"
            if data.get("reissued"):
                line+=" · 补发"
            if data.get("recheck_ms"):
                line+=f" · 画面复核 {money(data['recheck_ms'])} ms"
            if decision:
                line+="    "+ACTIONS.get(decision["decision"],"—")
                if decision.get("ranking"):
                    line+="    "+"   ".join(f"#{r['id']} "+(money(r["expected"]) if r["expected"] else "不拍")
                                           for r in decision["ranking"])
                if decision.get("target"):
                    line+=f" #{decision['target']}"
                bid=decision.get("lot_bid") or decision.get("clue_bid")
                if bid:
                    line+=f"   推荐 {money(bid.get('recommended'))}   上限 {money(bid.get('maximum'))}"
                line+="\n             "+decision.get("reason","")
            timeline.append(line)
            continue
        obs=data.get("observation",{})
        phase=obs.get("phase")
        if phase in ("unknown","idle","paused",None):
            continue
        state=data["state"]
        g=state["game_state"]
        known=state.get("known_clues",[])
        decisions+=int(data.get("request") is True)
        if phase in ("buy","public","clue_bid","final") and obs.get("balance") is None and obs.get("remaining_s") is None:
            blocked+=1
        if phase=="settlement":
            totals.add(obs.get("settlement") or g.get("settlement"),obs.get("ocr"))
            result=totals.display()
        if data.get("errors"):
            issues.append(ts+"    "+"、".join(data["errors"]))
        if phase=="final":
            seats=g.get("seat_bids")
            if not seats or seats==last_bids or data.get("errors"):
                continue
            last_bids=seats
            line="    ".join(f"{k}P {money(v)}" for k,v in sorted(seats.items()))
            timeline.append(f"{ts}    {line}")
        elif phase=="early" and obs.get("initiator"):
            timeline.append(f"{ts}    {obs['initiator']}P 发起抢拍")
        elif data.get("request"):
            opts=[str(a["id"])+"号 "+money(a["cost"]) for a in state["available_actions"] if a.get("id")]
            opts.extend("可抢拍 "+money(a["cost"]) for a in state["available_actions"] if a["action"]=="early_auction")
            timeline.append(f"{ts}    第 {g['round']} 轮 · {PHASES[phase]}    "+"    ".join(opts))
    summary=(f"本人净收益  {money(result.get('self_profit'))}      盲盒价值  {money(result.get('value'))}"
             if result else "未识别到完整结算")
    lines=[f"{g.get('room','场次未知')}    入场费（配置） {money(g.get('entry_fee'))}    本局投入 {money(g.get('spent'))}",
           f"最后可见最高价  {money(g.get('last_visible_high'))}    获拍者总花费  {money(result.get('winner_cost'))}",
           f"获拍者净收益  {money(result.get('winner_profit'))}    云端 {calls} 次 · {tokens:,} tokens",
           "",f"线索记录    {len(known)} 条"]
    extra=[f"可决策快照 {decisions} 条"+("    ·    离线观察，云端未启用" if offline and not calls else "")]
    if blocked:
        extra.append(f"余额和倒计时同时缺失 {blocked} 条，检查浮窗遮挡或游戏布局")
    if totals.skipped:
        extra.append(f"忽略 {totals.skipped} 条结算动画或未完整显示的金额")
    if totals.cross_checked:
        extra.append("整箱价值经原始数字、总花费与获拍者净收益交叉核对，训练前仍需人工确认")
    if totals.invalid:
        extra.append("完整结算的金额无法核对，暂不采用整箱价值")
    lines[3:3]=extra
    for c in known:
        source=PHASES.get(c["source"],"线索")
        lines.append(f"  {source}    {c['text']}")
    lines+=["","报价与决策时间线",*(timeline or ["暂无记录"])]
    for readings,title in ((totals.values,"整箱价值"),(totals.profits,"本人净收益")):
        if len(readings)>1:
            issues.append(title+"读数冲突，需人工核对")
    if issues:
        lines+=["","识别提示",*issues]
    return summary,"\n".join(lines)


class History(QDialog):
    def __init__(self,parent,path=None):
        super().__init__(parent)
        self.path=path or history_path()
        self.setWindowTitle("历史统计与对局记录")
        self.resize(805,635)
        root=QVBoxLayout(self)
        self.tabs=QTabWidget()
        self.tabs.setStyleSheet("QTabBar::tab {padding:10px 24px;background:#202e3c;color:#bacbd7}"
                                "QTabBar::tab:selected {color:#71e4ca;border-bottom:2px solid #71e4ca}"
                                "QTabWidget::pane {border:1px solid #364859}")
        root.addWidget(self.tabs)
        self.overview=Overview()
        self.tabs.addTab(self.overview,"实战统计")
        detail=QWidget()
        self.tabs.addTab(detail,"逐局复盘")
        layout=QVBoxLayout(detail)
        layout.setContentsMargins(18,18,18,18)
        layout.setSpacing(12)
        top=QHBoxLayout()
        self.picker=QComboBox()
        self.picker.currentIndexChanged.connect(self.load)
        top.addWidget(self.picker,1)
        refresh=QPushButton("刷新")
        refresh.clicked.connect(self.refresh)
        self.tabs.setCornerWidget(refresh)
        layout.addLayout(top)
        self.summary=QLabel()
        self.summary.setTextFormat(Qt.PlainText)
        self.summary.setObjectName("accent")
        layout.addWidget(self.summary)
        self.text=QTextEdit()
        self.text.setReadOnly(True)
        self.text.setStyleSheet("border:1px solid #364859;border-radius:6px;padding:10px")
        layout.addWidget(self.text)
        tip=QLabel("最近 100 局   ·   仅供复盘，所有报价均为历史记录   ·   — 表示未确认")
        tip.setObjectName("muted")
        layout.addWidget(tip)
        self.refresh()

    def refresh(self):
        self.picker.clear()
        self.summary.setText("暂无记录")
        self.text.clear()
        try:
            rows=games(self.path)
            self.overview.rows=matches(self.path)
            self.overview.render_rows()
        except sqlite3.Error:
            self.overview.rows=[]
            self.overview.render_rows()
            self.overview.notes.setText("记录暂时不可读，请稍后刷新")
            self.summary.setText("记录暂时不可读，请稍后刷新")
            return
        for gid,created,kind in rows:
            label="录像回放" if kind=="replay" else "实时观察"
            self.picker.addItem(f"{created}    ·    {label}    ·    {gid[:8]}",gid)

    def load(self):
        gid=self.picker.currentData()
        if not gid:
            return
        try:
            summary,text=details(self.path,gid)
        except (ValueError,TypeError,KeyError,sqlite3.Error):
            summary,text="该局记录不完整",""
        self.summary.setText(summary)
        self.text.setPlainText(text)
