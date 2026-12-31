"""Opt-in, local, silent recordings of validated game client frames."""
from datetime import datetime
from pathlib import Path
import logging
import queue
import shutil
import threading
import uuid

import cv2


def video_size(width, height):
    scale=min(1,1920/width,1080/height)
    return int(width*scale)//2*2, int(height*scale)//2*2


class RecordingError(Exception):
    pass


class Recorder:
    """One encoder per live observation. Keep encoding off the capture and OCR threads."""
    reserve=3*1024**3
    segment_seconds=300

    def __init__(self, folder, fps):
        self.folder=Path(folder)
        self.fps=min(5,max(1,fps))
        self.queue=queue.Queue(maxsize=4)
        self.finished=threading.Event()
        self.thread=threading.Thread(target=self._run,name="AuctionDesk MP4",daemon=True)
        self.serial=0
        self.writing=False
        self.error=""
        self.files=0
        self.dropped=0
        self.writer=None
        self.previous=None
        self.path=None
        self.thread.start()

    @property
    def status(self):
        if self.error:
            return self.error
        if self.writing:
            return "录制中"
        return "待录制" if not self.files else f"已存 {self.files} 段"

    @property
    def summary(self):
        parts=[f"已保存 {self.files} 段无声视频" if self.files else "未保存视频"]
        if self.error:
            parts.append(self.error)
        if self.dropped:
            parts.append(f"编码繁忙丢帧 {self.dropped}")
        return " · ".join(parts)

    def offer(self, ts, img):
        if self.error or self.finished.is_set():
            return
        try:
            self.queue.put_nowait((self.serial,ts,img))
        except queue.Full:
            self.dropped+=1

    def split(self):
        # A generation change works even when the queue is full.
        self.serial+=1

    def close(self):
        self.finished.set()
        self.thread.join()

    def _space(self):
        if shutil.disk_usage(self.folder).free<self.reserve:
            raise RecordingError("录像已停，剩余空间不足 3 GiB")

    def _begin(self, serial, ts, img):
        self.folder.mkdir(parents=True,exist_ok=True)
        self._space()
        stamp=datetime.now().strftime("%Y%m%d-%H%M%S")
        self.path=self.folder/f"AuctionDesk-{stamp}-{uuid.uuid4().hex[:8]}.mp4"
        self.temp=self.path.with_suffix(".writing.mp4")
        self.shape=img.shape
        self.size=video_size(img.shape[1],img.shape[0])
        self.writer=cv2.VideoWriter(str(self.temp),cv2.CAP_FFMPEG,cv2.VideoWriter_fourcc(*"mp4v"),
                                    float(self.fps),self.size)
        if not self.writer.isOpened():
            self.writer.release()
            self.writer=None
            raise RecordingError("录像启动失败，请检查保存目录或编码器")
        self.begin=self.last=self.checked=ts
        self.generation=serial
        self.count=0
        self.writing=True

    def _finalize(self):
        if self.writer is None:
            return
        writer,self.writer=self.writer,None
        self.previous=None
        self.writing=False
        writer.release()
        # Never publish an empty or truncated file as a completed recording.
        cap=cv2.VideoCapture(str(self.temp),cv2.CAP_FFMPEG)
        try:
            if not cap.isOpened() or int(cap.get(cv2.CAP_PROP_FRAME_COUNT))!=self.count or not cap.grab():
                raise RecordingError("录像不完整，请检查磁盘和临时文件")
        finally:
            cap.release()
        self.temp.rename(self.path)
        self.files+=1

    def _write(self, serial, ts, img):
        if self.writer is not None and (serial!=self.generation or img.shape!=self.shape
                or ts-self.begin>=self.segment_seconds or ts-self.last>1.5):
            self._finalize()
        if self.writer is None:
            self._begin(serial,ts,img)
        if ts-self.checked>=3:
            self._space()
            self.checked=ts
        index=round((ts-self.begin)*self.fps)
        if index<self.count:
            return
        if img.shape[1::-1]!=self.size:
            img=cv2.resize(img,self.size,interpolation=cv2.INTER_AREA)
        # Preserve elapsed time through slight jitter, never across a pause or lost focus.
        while self.count<index:
            self.writer.write(self.previous)
            self.count+=1
        self.writer.write(img)
        self.previous=img
        self.last=ts
        self.count+=1

    def _run(self):
        try:
            try:
                while not self.finished.is_set() or not self.queue.empty():
                    try:
                        frame=self.queue.get(timeout=.15)
                    except queue.Empty:
                        if self.writer is not None and self.generation!=self.serial:
                            self._finalize()
                        continue
                    self._write(*frame)
            finally:
                self._finalize()
        except RecordingError as exc:
            self.error=str(exc)
        except Exception as exc:
            logging.warning("视频写入失败 %s",type(exc).__name__)
            self.error="录像失败，请检查目录权限和可用空间"
