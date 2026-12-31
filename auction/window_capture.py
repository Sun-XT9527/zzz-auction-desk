"""Single-HWND capture. No monitor fallback or input simulation."""
import asyncio
import ctypes
from ctypes import wintypes as wt
from datetime import timedelta
import time

import cv2
import numpy as np


class WindowGeometryError(ValueError):
    pass


def crop_rect(size, client, bounds):
    """Return client coordinates in the texture, rejecting an uncertain mapping."""
    width, height = size
    x, y, right, bottom = client
    w, h = right - x, bottom - y
    if w <= 0 or h <= 0:
        raise WindowGeometryError("empty client")
    if size == (w, h):
        return 0, 0, w, h
    for left, top, r, b in bounds:
        if (r - left, b - top) == size and left <= x < right <= r and top <= y < bottom <= b:
            return x - left, y - top, right - left, bottom - top
    raise WindowGeometryError("client does not map to window")


def window_bounds(handle):
    hwnd = wt.HWND(handle)
    rect = wt.RECT()
    if ctypes.windll.dwmapi.DwmGetWindowAttribute(hwnd, 9, ctypes.byref(rect), ctypes.sizeof(rect)) == 0:
        yield rect.left, rect.top, rect.right, rect.bottom
    if ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        yield rect.left, rect.top, rect.right, rect.bottom


class WindowFrames:
    """Use in a dedicated MTA capture thread. Discard frames from a resize."""
    def __init__(self, handle, fps):
        from winrt.windows.graphics.capture import GraphicsCaptureSession, Direct3D11CaptureFramePool
        from winrt.windows.graphics.capture.interop import create_for_window
        from winrt.windows.graphics.directx import DirectXPixelFormat
        from winrt.windows.graphics.directx.direct3d11.interop import create_direct3d11_device

        if not GraphicsCaptureSession.is_supported():
            raise OSError("Window capture not supported")
        self.handle = handle
        self.item = create_for_window(handle)
        self.device = create_direct3d11_device()
        self.pool = self.session = self.buffer = None
        self.created = time.perf_counter()
        self.last_frame = self.created
        try:
            self.size = self.item.size
            self.pool = Direct3D11CaptureFramePool.create_free_threaded(
                self.device, DirectXPixelFormat.B8_G8_R8_A8_UINT_NORMALIZED, 2, self.size)
            self.session = self.pool.create_capture_session(self.item)
            try:
                self.session.is_cursor_capture_enabled = False
                self.session.min_update_interval = timedelta(seconds=0.5 / fps)
            except (AttributeError, OSError, NotImplementedError):
                pass  # Optional on older Windows builds.
            self.session.start_capture()
        except Exception:
            self.close()
            raise

    def close(self):
        for resource in (self.session, self.pool, self.device):
            if resource is not None:
                try:
                    resource.close()
                except OSError:
                    pass
        self.session = self.pool = self.device = self.buffer = None

    async def read(self, area):
        from winrt.windows.graphics.imaging import SoftwareBitmap
        from winrt.windows.storage.streams import Buffer

        frame = self.pool.try_get_next_frame()
        if frame is None:
            return None
        try:
            newer = self.pool.try_get_next_frame()
            if newer is not None:
                frame.close()
                frame = newer
            w, h = frame.content_size.width, frame.content_size.height
            if (w,h) != (self.size.width,self.size.height):
                raise WindowGeometryError("resized")
            l,t,r,b = crop_rect((w,h), area, window_bounds(self.handle))
            # Frame time is the compositor's QPC, not the time we polled the queue.
            qpc = frame.system_relative_time.total_seconds()
            now = time.perf_counter()
            age = now - qpc
            if age < -.05 or age > 1 or qpc < self.created or qpc <= self.last_frame:
                return None
            captured = time.monotonic() - max(0, age)
            bitmap = await asyncio.wait_for(
                SoftwareBitmap.create_copy_from_surface_async(frame.surface), timeout=.8)
            try:
                if (bitmap.pixel_width,bitmap.pixel_height) != (w,h):
                    raise WindowGeometryError("invalid surface")
                if self.buffer is None:
                    self.buffer = Buffer(w*h*4)
                bitmap.copy_to_buffer(self.buffer)
                pixels = np.frombuffer(self.buffer, np.uint8, count=w*h*4).reshape(h,w,4)
                image = cv2.cvtColor(pixels[t:b,l:r],cv2.COLOR_BGRA2BGR)
            finally:
                bitmap.close()
            self.last_frame = qpc
            return captured, image
        finally:
            frame.close()
