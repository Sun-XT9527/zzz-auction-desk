import asyncio
import ctypes
import json
import logging
import os
import shutil
from pathlib import Path
from queue import SimpleQueue
import sys
import threading
import time

from PySide6.QtCore import Qt,QThread,Signal,QTimer,QRectF,QUrl,QSettings
from PySide6.QtGui import QColor,QPainter,QFontDatabase,QDesktopServices
from PySide6.QtWidgets import (QApplication,QWidget,QLabel,QVBoxLayout,QHBoxLayout,QPushButton,
    QComboBox,QCheckBox,QFileDialog,QSlider,QMessageBox)
from auction.runtime import run
from auction.hud import GameHud
from auction.replay import settings, replay
from auction.recording import Recorder
from auction.advice_log import AdvicePresentation

from auction.history import History,PHASES,ACTIONS,money,rank_rows
COLORS={"Z":"#fa6b66","S":"#ffc94b","A":"#be91fa","B":"#61acff","C":"#63cb90",None:"#9aa8b5"}


class Board(QWidget):
    def __init__(self):
        super().__init__()
        self.setFixedSize(180,150)
        self.items=[]

    def paintEvent(self,event):
        painter=QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#24313e"))
        for i in range(120):
            painter.drawRoundedRect(QRectF(i%12*15,i//12*15,13,13),2,2)
        for item in self.items:
            painter.setBrush(QColor(COLORS[item.get("q")]))
            if item.get("complete"):
                x,y=item["pos"]
                painter.drawRoundedRect(QRectF(x*15,y*15,item["w"]*15-2,item["h"]*15-2),3,3)
            else:
                for i in item["cells"]:
                    painter.drawEllipse(QRectF(i%12*15+5,i//12*15+5,4,4))


class Worker(QThread):
    signal=Signal(dict)
    def __init__(self,cfg,source,cloud):
        super().__init__()
        self.args=cfg,source,cloud
        self.stop=threading.Event()
        self.pause=threading.Event()
        self.failure=None
        self.presentations=SimpleQueue()

    def run(self):
        try:
            asyncio.run(run(*self.args,self.stop,self.pause,self.signal.emit,self.presentations))
        except Exception as exc:
            self.failure=type(exc).__name__
            logging.error("工作线程异常 %s",self.failure)


class Panel(QWidget):
    def __init__(self):
        super().__init__()
        QFontDatabase.addApplicationFont(str(Path(os.environ.get("WINDIR","C:/Windows"))/"Fonts/msyh.ttc"))
        self.cfg=settings()
        self.snapshot=None
        self.job=None
        self.presentation=None
        self.hud=None
        self.expiry=None
        self.setWindowTitle("拍卖观察台 · 贴窗版 0.4.1")
        home=Path(os.getenv("LOCALAPPDATA","."))/"AuctionDesk"
        self.preferences=QSettings(str(home/"video.ini"),QSettings.IniFormat)
        self.video_dir=Path(self.preferences.value("folder") or Path.home()/"Videos"/"AuctionDesk")
        self.record_summary=""
        self.setWindowFlag(Qt.WindowStaysOnTopHint)
        self.setFixedWidth(410)
        self.setMinimumHeight(570)
        self.move(self.cfg["x"],self.cfg["y"])
        self.setStyleSheet("""
            QWidget{background:#101820;color:#e8eff3;font:14px 'Microsoft YaHei UI'}
            QLabel#headline{font:bold 21px 'Microsoft YaHei UI'}
            QLabel#accent{color:#71e4ca;font:bold 18px 'Microsoft YaHei UI'}
            QLabel#muted{color:#98adbf;font-size:12px}
            QPushButton,QComboBox{border:1px solid #364859;border-radius:6px;background:#202e3c;padding:7px}
            QPushButton:hover{border-color:#71e4ca}
            QPushButton#primary{background:#71e4ca;color:#10252c;font-weight:bold}
            QPushButton:disabled,QComboBox:disabled{color:#748497}
            QSlider::groove:horizontal{height:4px;background:#405365}
            QSlider::handle:horizontal{width:13px;background:#71e4ca;margin:-5px;border-radius:6px}
        """)
        root=QVBoxLayout(self)
        root.setContentsMargins(17,15,17,14)
        root.setSpacing(8)
        def label(text,style=""):
            w=QLabel(text)
            w.setTextFormat(Qt.PlainText)
            w.setObjectName(style)
            w.setWordWrap(True)
            return w
        def row(*widgets):
            r=QHBoxLayout()
            for w in widgets:
                r.addWidget(w)
            root.addLayout(r)
        self.title=label("拍卖观察台","headline")
        self.timer=label("— s","accent")
        self.timer.setAlignment(Qt.AlignRight)
        row(self.title,self.timer)
        self.status=label("离线就绪   ·   新贵场   /   图鉴 3.4","muted")
        root.addWidget(self.status)
        self.board=Board()
        self.info=label("")
        self.info.setFixedWidth(172)
        row(self.board,self.info)
        self.coverage=label("","muted")
        root.addWidget(self.coverage)
        self.advice=label("等待载入对局","accent")
        self.detail=label("选择录像进行本地回放，或在游戏前台观察。")
        self.detail.setMinimumHeight(78)
        self.detail.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        self.details=label("","muted")
        for w in (self.advice,self.detail,self.details):
            root.addWidget(w)
        self.model=QComboBox()
        self.model.setEditable(True)
        self.model.addItem(self.cfg["model"])
        self.risk=QComboBox()
        self.risk.addItems([self.cfg["risk"],"保守","积极"])
        row(self.model,self.risk)
        self.cloud=QCheckBox("实时观察时启用云端建议（按量计费）")
        root.addWidget(self.cloud)
        self.follow_game=QCheckBox("贴在游戏上方（鼠标穿透）")
        self.follow_game.setChecked(True)
        self.follow_game.setToolTip("实时观察时主窗口最小化。用 Alt+Tab 返回观察台操作。")
        root.addWidget(self.follow_game)
        self.capture_mode=QComboBox()
        self.capture_mode.addItem("单窗口采集（推荐）","window")
        self.capture_mode.addItem("屏幕区域（兼容观察）","screen")
        self.capture_mode.setToolTip("单窗口只采集前台游戏；兼容模式可能受其他窗口遮挡，禁用录像。")
        self.record=QCheckBox("录制对局 · 本地无声 MP4")
        self.record.setToolTip("只录当前观察的游戏画面，可能包含游戏内昵称。切出或暂停自动分段，不上传。")
        row(self.capture_mode,self.record)
        self.video_info=label("","muted")
        self.folder=QPushButton("录像目录")
        self.change_folder=QPushButton("更改")
        self.folder.clicked.connect(self.open_video_dir)
        self.change_folder.clicked.connect(self.choose_video_dir)
        self.capture_mode.currentIndexChanged.connect(self.record_mode)
        self.record.toggled.connect(self.record_mode)
        row(self.video_info,self.folder,self.change_folder)
        self.open=QPushButton("回放录像")
        self.open.setObjectName("primary")
        self.live=QPushButton("实时观察")
        self.pause=QPushButton("暂停")
        self.end=QPushButton("停止")
        row(self.open,self.live,self.pause,self.end)
        self.open.clicked.connect(self.choose)
        self.live.clicked.connect(lambda:self.start(None))
        self.pause.clicked.connect(self.toggle)
        self.end.clicked.connect(self.halt)
        opacity=QSlider(Qt.Horizontal)
        opacity.setRange(40,100)
        opacity.valueChanged.connect(self.change_opacity)
        opacity.setValue(round(self.cfg["opacity"]*100))
        self.history=QPushButton("历史统计 / 复盘")
        self.history.clicked.connect(self.open_history)
        row(label("透明度","muted"),opacity,self.history)
        self.set_running(False)
        self.show_data({"status":"离线就绪 · 新贵场 · 图鉴 3.4"})
        self.clock=QTimer(self)
        self.clock.timeout.connect(self.expire)
        self.clock.start(100)

    def change_opacity(self,n):
        self.setWindowOpacity(n/100)
        if self.hud:
            self.hud.setWindowOpacity(n/100)

    def expire(self):
        if self.expiry and (time.monotonic()>=self.expiry or (self.job and (self.job.pause.is_set() or self.job.stop.is_set()))):
            self.advice.setText("建议已失效")
            self.detail.clear()
            self.expiry=None
        if not self.hud and self.presentation and (not self.expiry or not self.isVisible() or self.isMinimized()):
            self.presentation.update({},time.monotonic())

    def show_advice(self,data,now):
        if self.presentation:
            self.presentation.update(data,now)

    def set_running(self,active):
        for w in (self.open,self.live,self.model,self.cloud,self.risk,self.follow_game,
                  self.capture_mode,self.change_folder):
            w.setEnabled(not active)
        self.record_mode()
        self.pause.setEnabled(active)
        self.end.setEnabled(active)
        self.pause.setText("暂停")

    def record_mode(self):
        window=self.capture_mode.currentData()=="window"
        if not window:
            self.record.setChecked(False)
        self.record.setEnabled(window and self.capture_mode.isEnabled())
        self.video_info.setToolTip(str(self.video_dir))
        self.folder.setToolTip(str(self.video_dir))
        self.video_info.setText("仅单窗口模式可录像" if not window else
                                f"最高 1080p · {min(5,self.cfg['fps'])} 帧/秒" if self.record.isChecked()
                                else "录像关闭 · 仅实时观察可录")

    def open_video_dir(self):
        try:
            self.video_dir.mkdir(parents=True,exist_ok=True)
            if QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.video_dir))):
                return
        except OSError:
            pass
        QMessageBox.warning(self,"录像目录","目录不可用，请更改保存位置。")

    def choose_video_dir(self):
        folder=QFileDialog.getExistingDirectory(self,"选择本机录像目录",str(self.video_dir))
        if folder:
            self.video_dir=Path(folder)
            self.preferences.setValue("folder",folder)
            self.record_mode()

    def open_history(self):
        dialog=History(self)
        dialog.exec()
        dialog.deleteLater()

    def choose(self):
        path,_=QFileDialog.getOpenFileName(self,"选择对局","","对局文件 (*.mp4 *.mkv *.avi *.mov *.png *.jpg)")
        if path:
            self.start(path)

    def start(self,path):
        network=not path and self.cloud.isChecked()
        recording=not path and self.record.isChecked() and self.capture_mode.currentData()=="window"
        if recording:
            try:
                self.video_dir.mkdir(parents=True,exist_ok=True)
                if shutil.disk_usage(self.video_dir).free<Recorder.reserve:
                    QMessageBox.warning(self,"录像未启动","剩余空间不足 3 GiB，请更改录像目录或关闭录像。")
                    return
            except OSError:
                QMessageBox.warning(self,"录像未启动","目录不可用，请更改录像目录或关闭录像。")
                return
        if network and not os.getenv(self.cfg["key_env"]):
            QMessageBox.warning(self,"缺少密钥","找不到环境变量 "+self.cfg["key_env"])
            return
        if not path:
            if self.follow_game.isChecked():
                self.hud=GameHud(self.cfg["window"],self.windowOpacity(),self.show_advice)
                self.setWindowFlag(Qt.WindowStaysOnTopHint,False)
                self.show()
            if ((self.hud and not self.hud.begin()) or
                    not ctypes.windll.user32.SetWindowDisplayAffinity(ctypes.c_void_p(int(self.winId())),0x11)):
                self.close_hud()
                QMessageBox.warning(self,"观察暂停","无法排除悬浮窗，请检查系统显示设置。")
                return
            if self.hud:
                self.showMinimized()
        cfg=dict(self.cfg,model=self.model.currentText(),risk=self.risk.currentText())
        cfg["capture_mode"]=self.capture_mode.currentData()
        if recording:
            cfg["record_dir"]=str(self.video_dir)
        self.record_summary=""
        self.snapshot=None
        self.job=Worker(cfg,path,network)
        queue=self.job.presentations
        self.presentation=AdvicePresentation(lambda *entry: queue.put(entry)) if network else None
        self.job.signal.connect(self.show_data)
        self.job.finished.connect(self.finished)
        self.set_running(True)
        if recording:
            self.video_info.setText("等待游戏窗口，尚未录像")
        elif path:
            self.video_info.setText("本地回放 · 不录制")
        self.show_data({"status":"正在加载中文识别模型…"})
        self.job.start()

    def close_hud(self):
        if self.hud:
            self.hud.timer.stop()
            self.hud.close()
            self.hud.deleteLater()
            self.hud=None
            self.setWindowFlag(Qt.WindowStaysOnTopHint,True)
            self.showNormal()

    def halt(self):
        self.show_advice({},time.monotonic())
        self.job.stop.set()
        self.show_data({"status":"停止中"})

    def toggle(self):
        if self.job.pause.is_set():
            self.job.pause.clear()
            self.pause.setText("暂停")
            if self.hud:
                self.hud.timer.start()
                self.showMinimized()
        else:
            self.show_advice({},time.monotonic())
            self.job.pause.set()
            if self.record.isChecked():
                self.video_info.setText("已暂停录像")
            self.show_data({"status":"已暂停"})
            self.pause.setText("继续")

    def finished(self):
        self.close_hud()
        self.set_running(False)
        if self.job.args[0].get("record_dir"):
            self.record.setChecked(False)
            self.video_info.setText(self.record_summary or "录像已结束，请检查目录")
        if self.job.failure:
            self.show_data({"status":"运行失败 · "+self.job.failure})
        elif self.snapshot and self.job.args[1]:
            self.show_data(dict(self.snapshot,status="回放结束 · 已保存",result=None))
        else:
            self.show_data({"status":"已结束 · 记录已保存"})
        if sys.platform=="win32":
            ctypes.windll.user32.SetWindowDisplayAffinity(ctypes.c_void_p(int(self.winId())),0)

    def show_data(self,d):
        if d.get("record_summary"):
            self.record_summary=d["record_summary"]
            self.video_info.setText(self.record_summary)
            return
        if d.get("recording"):
            self.video_info.setText(d["recording"])
        if self.hud:
            if self.job and (self.job.pause.is_set() or self.job.stop.is_set()):
                self.hud.timer.stop()
                self.hud.detach()
                if d.get("phase"):
                    return
            else:
                self.hud.accept_frame(d)
        g=d.get("g",{})
        if d.get("at") is not None and d.get("phase") not in ("unknown","idle","paused"):
            self.snapshot=d
        self.title.setText(PHASES.get(d.get("phase"),"拍卖观察台"))
        self.timer.setText(money(d.get("seconds"))+" s")
        at=d.get("at")
        self.status.setText((f"回放 {at:.1f}s   ·   " if at is not None else "")+d["status"]+
                            (f"   ·   识别 {d['ms']} ms" if d.get("ms")!=None else ""))
        if d.get("unread"):
            self.status.setText(self.status.text()+f"  ·  已忽略 {d['unread']} 条残缺线索")
        self.board.items=d.get("items",[])
        self.board.update()
        coverage=d.get("coverage",{})
        self.coverage.setVisible(bool(coverage))
        if coverage:
            parts=[f"已见 {coverage['visible_cells']} 格"]
            missing=coverage["min_additional_cells"]
            if missing and not d.get("errors"):
                parts.append(f"另有至少 {missing} 格未显示")
            if coverage["visible_quality_unknown"]:
                parts.append(f"已见灰格 {coverage['visible_quality_unknown']}")
            self.coverage.setText("   ·   ".join(parts))
        bids=g.get("bids") or [g.get("last_visible_high")]
        self.info.setText(f"第 {g.get('round') or '—'} 回合    {len(self.board.items)} 件\n余额  {money(g.get('balance'))}\n投入  {money(g.get('spent'))}\n最高  {money(bids[0])}\n剩余出价  {money(g.get('attempts'))}\n线索  {len(d.get('known',[]))} 条")
        result=d.get("result")
        self.expiry=d.get("ttl") if result else None
        if self.expiry is not None and time.monotonic()>=self.expiry:
            result=None
            self.status.setText("画面已过期")
        self.details.setText(f"本局 {d.get('tokens',0):,} tokens    ·    云端 {money(d.get('elapsed'))} ms    ·    图鉴未全量验证")
        if result:
            self.advice.setText(ACTIONS[result["decision"]]+(" #"+str(result["target"]) if result["target"] else ""))
            lines=[]
            if result.get("ranking"):
                rows=rank_rows(result,d.get("actions",[]))
                title="线索优先级 · 由高到低" if any(r[1] for r in rows) else "三条线索均不拍"
                self.advice.setText(title)
                for idx,value,price,state in rows:
                    ref="期望 "+money(value) if value else "不拍"
                    lines.append(f"#{idx}   {ref}    现价 {money(price)}"+(f"    {state}" if value else ""))
            for opt in d.get("actions",[]):
                if opt.get("id")==result["target"] and opt["action"]==result["decision"] and "cost" in opt:
                    if opt["action"]=="bid_clue":
                        lines.append(opt.get("text",""))
                    else:
                        lines.append(opt.get("text","")+"  费用 "+money(opt["cost"]))
            v=result["valuation"]
            if v:
                lines.append("保守 / 预期 / 乐观  "+" / ".join(money(v[k]) for k in ("conservative","expected","optimistic")))
            for k,name in [("clue_bid","线索"),("lot_bid","盲盒")]:
                b=result[k]
                if b:
                    lines.append(name+("首报 "+money(b["initial"])+"  " if k=="lot_bid" else "")+"建议 "+money(b["recommended"])+"  上限 "+money(b["maximum"]))
            confidence={"high":"高","medium":"中","low":"低"}[result["confidence"]]
            lines.extend([result["reason"],"风险  "+result["risk"]+"  ·  置信度 "+confidence])
            self.detail.setText("\n".join(lines))
        elif d.get("phase")=="settlement" and g.get("settlement"):
            s=g["settlement"]
            self.advice.setText("结算 · 盲盒价值 "+money(s.get("value")))
            self.detail.setText("本人净收益  "+money(s.get("self_profit"))+"\n获拍者花费  "+money(s.get("winner_cost"))+"\n获拍者收益  "+money(s.get("winner_profit"))+"\n最后可见最高价  "+money(g.get("last_visible_high")))
        elif d.get("phase")=="settlement":
            self.advice.setText("正在核对结算")
            self.detail.setText("等待金额和各玩家收益显示完整。")
        else:
            self.advice.setText(" · ".join(d.get("errors",[])) or ("线索记录" if at is not None else "暂无有效建议"))
            clues=[c["text"] for c in d.get("known",[])[-3:]]
            actions=[f"{a['id']}. {a['text']}  ·  {money(a['cost'])}" for a in d.get("actions",[]) if a.get("id")]
            if actions and not d.get("errors"):
                self.advice.setText("可选线索")
            self.detail.setText("\n".join(actions or clues) or "回放仅在本地分析。实时观察需游戏窗口位于前台，出价由玩家操作。")
        # Qt adjustSize can clamp a tall, fixed-width panel before wrapped
        # labels have their real height, drawing them over the board.
        width=self.width()-self.layout().contentsMargins().left()-self.layout().contentsMargins().right()
        for field in (self.status,self.coverage,self.advice,self.detail,self.details):
            field.setMinimumHeight(max(78 if field is self.detail else 0,field.heightForWidth(width)))
        self.layout().invalidate()
        required=self.layout().totalHeightForWidth(self.width())
        self.resize(self.width(),max(570,required,self.layout().minimumSize().height()))
        self.layout().activate()
        if not self.hud:
            self.show_advice(d if result and self.isVisible() and not self.isMinimized() else {},time.monotonic())

    def closeEvent(self,event):
        self.show_advice({},time.monotonic())
        if self.hud:
            self.hud.timer.stop()
            self.hud.detach()
        if self.job and self.job.isRunning():
            self.job.stop.set()
            if not self.job.wait(3500):
                event.ignore()


if __name__=="__main__":
    home=Path(os.getenv("LOCALAPPDATA","."))/"AuctionDesk"
    home.mkdir(parents=True,exist_ok=True)
    logging.basicConfig(filename=home/"app.log",level=logging.WARNING)
    if sys.argv[1:]==["--video-smoke"]:
        from tools.video_test import main as video_test
        video_test()
        sys.exit(0)
    if len(sys.argv)==4 and sys.argv[1]=="--replay":
        summary=replay(sys.argv[2],sys.argv[3],settings())
        Path(sys.argv[3]+".summary").write_text(json.dumps(summary))
    else:
        app=QApplication(sys.argv)
        try:
            panel=Panel()
        except (ValueError,OSError):
            QMessageBox.warning(None,"无法启动","请检查 config/settings.json 中的场次、费用、识别帧率、时间预算与接口设置。")
            sys.exit(2)
        panel.show()
        if "--smoke" in sys.argv:
            QTimer.singleShot(800,app.quit)
        sys.exit(app.exec())
