"""A click-through Win32 companion window, anchored in client pixels."""
import ctypes
from ctypes import wintypes as wt
import time

from PySide6.QtCore import Qt, QRectF, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import QWidget
from .history import ACTIONS, PHASES, money, rank_rows
from .runtime import region


def hud_rect(area):
    left,top,right,bottom=area
    width,height=right-left,bottom-top
    # Free space between Back and the timer at the calibrated 16:9 layout.
    scale=min(width/1920,height/1080)
    return left+round(170*scale),top+round(20*scale),round(490*scale),round(92*scale)


def lines(data,now):
    g=data.get("g",{})
    phase=data.get("phase")
    title=PHASES.get(phase,"拍卖观察台")
    if g.get("round") and phase in ("buy","public","clue_bid"):
        title=f"第 {g['round']} 轮   {title}"
    seconds=data.get("seconds")
    timer=f"{seconds} s" if seconds is not None else ""
    if data.get("errors"):
        return title,timer,"等待确认",data["errors"][0],False
    if phase=="settlement" and not g.get("settlement"):
        return title,"","正在核对结算","等待金额和各玩家收益显示完整",False
    if phase=="settlement" and g.get("settlement"):
        s=g["settlement"]
        return title,"","净收益  "+money(s.get("self_profit")),"盲盒价值  "+money(s.get("value")),False
    result=data.get("result")
    if result and now<(data.get("ttl") or 0):
        if result.get("ranking"):
            rows=rank_rows(result,data.get("actions",[]))
            head="全部不拍" if not any(r[1] for r in rows) else "优先级从左到右 · 期望价"
            main="    ".join(f"#{i} "+(money(v) if v else "不拍") for i,v,_,_ in rows)
            note="    ".join(("现价 "+money(price) if state=="范围内" else
                              "超价 "+money(price) if state=="超价" else
                              "当前不可拍" if state=="不可拍" else "无需参与")
                             for _,_,price,state in rows)
            return f"第 {g.get('round','—')} 轮   {head}",timer,main,note,True
        action=ACTIONS[result["decision"]]
        if result.get("target"):
            action+=f"  #{result['target']}"
        quote=result.get("lot_bid") or result.get("clue_bid")
        if quote:
            action+="   "+money(quote["recommended"])+"   上限 "+money(quote["maximum"])
        else:
            opt=next((a for a in data.get("actions",[]) if a["action"]==result["decision"]
                      and a.get("id")==result.get("target")), {})
            if "cost" in opt:
                action+="   "+money(opt["cost"])
        conf={"low":"低","medium":"中","high":"高"}[result["confidence"]]
        head=title+"    云端 · "+conf+"置信度"
        note="风险  "+result["risk"]
        if quote and "initial" in quote:
            note="首报 "+money(quote["initial"])+"    "+note
        return head,timer,action,note,True
    status="建议已过期" if result else data.get("status","等待画面")
    if status=="已返回":
        status="暂无有效建议"
    stats=f"余额 {money(g.get('balance'))}    线索 {len(data.get('known',[]))} 条"
    if g.get("bids"):
        stats+="    最高 "+money(max(g["bids"]))
    else:
        stats+=f"    已见 {len(data.get('items',[]))} 件"
    if data.get("unread"):
        status+=f" · 已忽略 {data['unread']} 条残缺线索"
    return title,timer,stats,status+("观察 · 暂无有效建议" if status=="离线" else ""),False


class GameHud(QWidget):
    def __init__(self,title,opacity,presentation=None):
        super().__init__(None,Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint |
                         Qt.WindowDoesNotAcceptFocus | Qt.WindowTransparentForInput)
        self.setWindowTitle("拍卖观察台 · 贴窗")
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setFocusPolicy(Qt.NoFocus)
        self.setWindowOpacity(opacity)
        self.resize(512,92)
        self.title=title
        self.presentation=presentation
        self.area=None
        self.data={}
        self.content=lines({},0)
        self.timer=QTimer(self)
        self.timer.setInterval(50)
        self.timer.timeout.connect(self.follow)
        self.after=0

    def begin(self):
        hwnd=wt.HWND(int(self.winId()))
        if not ctypes.windll.user32.SetWindowDisplayAffinity(hwnd,0x11):
            return False
        self.timer.start()
        return True

    def accept_frame(self,data):
        if data.get("captured",0)>=self.after and data.get("phase"):
            self.data=data
        else:
            self.data={}
        self.follow()

    def detach(self):
        if self.presentation:
            self.presentation({},time.monotonic())
        if self.area is not None or self.data:
            self.after=time.monotonic()
        self.data={}
        self.area=None
        self.content=lines({},0)
        self.hide()

    def follow(self):
        area=region(self.title)
        if not area:
            self.detach()
            return
        if self.area!=area:
            if self.area is not None:
                self.after=time.monotonic()
                self.data={}
            self.area=area
            self.place(area)
        now=time.monotonic()
        if now>=self.data.get("fresh_until",0):
            self.data={}
        content=lines(self.data or {"status":"等待最新画面"},now)
        recording=self.data.get("recording")
        if recording:
            content=(recording+"  ·  "+content[0],*content[1:])
        if content!=self.content:
            self.content=content
            self.update()
        if self.presentation:
            self.presentation(self.data if content[-1] and self.isVisible() else {},now)

    def place(self,area):
        # Win32 client coordinates include the monitor origin and physical DPI.
        user=ctypes.windll.user32
        handle=wt.HWND(int(self.winId()))
        pos=hud_rect(area)
        if not user.SetWindowPos(handle,wt.HWND(-1),*pos,0x0010):
            self.detach()
            return
        if not self.isVisible():
            self.show()
        # Qt may apply the destination monitor's DPI on the first move.
        user.SetWindowPos(handle,wt.HWND(-1),*pos,0x0010)

    def paintEvent(self,event):
        p=QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.scale(self.width()/512,self.height()/92)
        head,timer,main,note,active=self.content
        accent="#77f0cf" if active else "#b5d1ee"
        p.setPen(QPen(QColor("#40525e"),1.5))
        p.setBrush(QColor(13,22,31,239))
        p.drawRoundedRect(QRectF(1,1,510,90),16,16)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(accent))
        p.drawRoundedRect(QRectF(11,16,4,60),2,2)

        def text(x,y,w,h,value,size,color,bold=False,right=False):
            font=QFont("Microsoft YaHei UI")
            font.setPixelSize(size)
            font.setBold(bold)
            while size>14 and QFontMetrics(font).horizontalAdvance(value)>w:
                size-=1
                font.setPixelSize(size)
            p.setFont(font)
            p.setPen(QColor(color))
            align=Qt.AlignRight if right else Qt.AlignLeft
            value=QFontMetrics(font).elidedText(value,Qt.ElideRight,w)
            p.drawText(QRectF(x,y,w,h),align | Qt.AlignVCenter,value)
        text(27,5,388,23,head,18,"#c2d1df",True)
        text(418,4,74,25,timer,19,"#ffda78",True,True)
        if active and (self.data.get("result") or {}).get("ranking"):
            for n,(item,caption) in enumerate(zip(main.split("    "),note.split("    "))):
                color="#f9b777" if caption.startswith("超价") else accent if caption.startswith("现价") else "#acbbca"
                text(26+n*158,26,151,35,item,22,color,True)
                text(26+n*158,60,151,25,caption,17,color)
            p.end()
            return
        text(26,27,468,34,main,24,accent if active else "#f2f7fc",True)
        text(27,61,465,24,note[:100],18,"#c2d1df")
        p.end()
