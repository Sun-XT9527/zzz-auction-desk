"""Read-only aggregation for real sessions. Keep replay and incomplete labels separate."""
from dataclasses import dataclass
from itertools import accumulate

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QPainter, QPen, QPainterPath
from PySide6.QtWidgets import QWidget, QVBoxLayout, QHBoxLayout, QLabel, QComboBox
from .settlement import Totals
import json


@dataclass
class Match(Totals):
    snapshots: int = 0
    blocked: int = 0
    attempts: int = 0
    replies: int = 0
    tokens: int = 0
    low: float = 0
    high: float = 0
    unpriced: int = 0

    def charge(self, attempts, valid, total, model, beijing, inp, out, cached):
        attempts=attempts if type(attempts) is int and attempts>0 else 1
        self.attempts+=attempts
        self.replies+=int(bool(valid))
        self.unpriced+=attempts
        if type(total) is not int or total<=0:
            return
        self.tokens+=total
        if model!="qwen3.8-flash" or beijing==0:
            return
        # Beijing list prices in CNY per million tokens. Old logs only have total.
        self.unpriced-=1
        if all(type(v) is int and v>=0 for v in (inp,out)) and inp+out==total:
            if type(cached) is int and 0<=cached<=inp:
                low=high=(inp-cached)*.8+cached*.1+out*2.7
            else:
                low,high=inp*.1+out*2.7,inp*.8+out*2.7
        else:
            low,high=total*.1,total*2.7
        self.low+=low/1e6
        self.high+=high/1e6


def matches(path):
    from .history import query
    rows=query(path, """
        SELECT game_id,kind,json_extract(data,'$.observation.phase'),
          json_extract(data,'$.observation.settlement'),
          CASE WHEN json_extract(data,'$.observation.phase')='settlement'
               THEN json_extract(data,'$.observation.ocr') END,
          json_extract(data,'$.request'),
          json_extract(data,'$.observation.balance') IS NULL AND json_extract(data,'$.observation.remaining_s') IS NULL,
          json_extract(data,'$.attempts'),json_type(data,'$.result')='object',
          json_extract(data,'$.tokens'),json_extract(data,'$.model'),
          json_extract(data,'$.beijing'),json_extract(data,'$.input_tokens'),
          json_extract(data,'$.output_tokens'),json_extract(data,'$.cached_tokens')
        FROM log WHERE kind IN ('live','cloud') AND json_valid(data) ORDER BY rowid
    """)
    games={}
    cloud=[]
    for gid,kind,phase,settlement,ocr,request,missing,*usage in rows:
        if kind=="cloud":
            cloud.append((gid,usage))
        elif phase in ("buy","public","clue_bid","early","final","history","settlement"):
            game=games.setdefault(gid,Match())
            game.snapshots+=int(request==1)
            game.blocked+=int(missing and phase in ("buy","clue_bid","public","final"))
            if phase=="settlement":
                game.add(json.loads(settlement or "{}"),json.loads(ocr or "{}"))
    for gid,usage in cloud:
        if gid in games:
            games[gid].charge(*usage)
    return list(games.values())


class Curve(QWidget):
    def __init__(self):
        super().__init__()
        self.points=[]
        self.setMinimumHeight(145)
        self.setAccessibleName("按已确认个人收益累计")

    def paintEvent(self,event):
        p=QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(),QColor("#15232f"))
        p.setPen(QColor("#9fb6c8"))
        if len(self.points)<2:
            p.drawText(self.rect(),Qt.AlignCenter,"暂无已确认的本人收益")
            return
        left,right=106,self.width()-28
        top,bottom=22,self.height()-32
        lo,hi=min(self.points),max(self.points)
        if lo==hi:
            lo,hi=-1,1
        def y(v):
            return top+(hi-v)*(bottom-top)/(hi-lo)
        p.drawText(left,bottom+22,"起点")
        p.drawText(right-80,bottom+22,f"第 {len(self.points)-1} 局")
        for v in (hi,lo):
            p.drawText(10,int(y(v))+5,f"{v:,}")
        p.setPen(QPen(QColor("#405569"),1,Qt.DashLine))
        p.drawLine(left,int(y(0)),right,int(y(0)))
        pts=[QPointF(left+(right-left)*i/(len(self.points)-1),y(v))
             for i,v in enumerate(self.points)]
        line=QPainterPath(pts[0])
        for point in pts[1:]:
            line.lineTo(point)
        color=QColor("#71e4ca" if self.points[-1]>=0 else "#ffa98d")
        area=QPainterPath(line)
        area.lineTo(right,y(0))
        area.lineTo(left,y(0))
        color.setAlpha(38)
        p.fillPath(area,color)
        color.setAlpha(255)
        p.setPen(QPen(color,2.5))
        p.drawPath(line)
        p.setBrush(color)
        for pt in (pts if len(pts)<=31 else pts[-1:]):
            p.drawEllipse(pt,3,3)


class Overview(QWidget):
    def __init__(self):
        super().__init__()
        self.rows=[]
        layout=QVBoxLayout(self)
        layout.setSpacing(11)
        header=QHBoxLayout()
        header.addWidget(QLabel("实战统计   /   不含录像回放"),1)
        self.scope=QComboBox()
        self.scope.addItems(["全部实战","最近 10 局","最近 30 局","最近 100 局"])
        header.addWidget(self.scope)
        layout.addLayout(header)
        cards=QHBoxLayout()
        self.values=[]
        for name in ("累计净收益","平均每局","盈利局占比","收益已确认"):
            card=QWidget()
            card.setStyleSheet("background:#1a2b38;border-radius:7px")
            box=QVBoxLayout(card)
            box.addWidget(QLabel(name))
            val=QLabel("—")
            box.addWidget(val)
            self.values.append(val)
            cards.addWidget(card,1)
        layout.addLayout(cards)
        layout.addWidget(QLabel("累计净收益走势   ·   按已确认收益的对局顺序"))
        self.chart=Curve()
        layout.addWidget(self.chart,1)
        self.notes=QLabel()
        self.cloud=QLabel()
        self.fees=QLabel()
        for label in (self.notes,self.cloud,self.fees):
            label.setWordWrap(True)
            layout.addWidget(label)
        self.fees.setObjectName("muted")
        self.scope.currentIndexChanged.connect(self.render_rows)

    def render_rows(self):
        limit=(0,10,30,100)[self.scope.currentIndex()]
        rows=self.rows[-limit:]
        profits=[r.profit for r in rows if r.profit is not None]
        n=len(profits)
        net=sum(profits)
        wins=sum(x>0 for x in profits)
        losses=sum(x<0 for x in profits)
        vals=[f"{net:+,}" if n else "—", f"{net/n:+,.0f}" if n else "—",
              f"{wins/n:.1%}" if n else "—", f"{n} / {len(rows)}"]
        for i,(val,label) in enumerate(zip(vals,self.values)):
            label.setText(val)
            color="#ffa98d" if i<2 and net<0 else "#71e4ca"
            label.setStyleSheet(f"font:bold 18px 'Microsoft YaHei UI';color:{color}")
        self.chart.points=list(accumulate(profits,initial=0))
        self.chart.update()
        conflict=sum(len(r.values)>1 for r in rows)
        confirmed=sum(r.value is not None for r in rows)
        self.notes.setText(f"盈利 {wins} 局   ·   亏损 {losses} 局   ·   持平 {n-wins-losses} 局   ·   收益缺失或冲突 {len(rows)-n} 局（不计入均值）\n"
                           f"整箱价值可核对 {confirmed} 局   ·   读数冲突 {conflict} 局   ·   未确认 {len(rows)-confirmed-conflict} 局\n"
                           f"可决策快照 {sum(r.snapshots for r in rows)} 条   ·   有快照且有箱值 {sum(bool(r.snapshots and r.value) for r in rows)} 局   ·   余额与计时同时缺失 {sum(r.blocked for r in rows)} 条")
        attempts=sum(r.attempts for r in rows)
        unpriced=sum(r.unpriced for r in rows)
        low,high=sum(r.low for r in rows),sum(r.high for r in rows)
        price="—" if attempts==unpriced else (f"¥{low:.5f}" if low==high else f"¥{low:.5f} – ¥{high:.5f}")
        self.cloud.setText(f"云端尝试 {attempts} 次   ·   有效返回 {sum(r.replies for r in rows)} 次   ·   已记录 {sum(r.tokens for r in rows):,} Token\n"
                           f"已知用量目录价估算   {price}    ·    未计价 {unpriced} 次")
        self.fees.setText("按百炼北京 qwen3.8-flash 估算，每百万 Token 输入 ¥0.8、缓存命中 ¥0.1、输出 ¥2.7。"
                          "旧记录按默认服务估算，缺分项时显示范围。未计优惠或免费额度，实际费用以账单为准。")
