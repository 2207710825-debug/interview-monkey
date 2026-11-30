# -*- coding: utf-8 -*-
"""本机桌面背景采样（伪透明）。

Windows 上 pywebview/WebView2 的顶层窗口没有可靠的逐像素透明：页面即使
写成 transparent，窗口客户区仍会露出一块不透明底色（通常是窗体白底）。
这里利用应用已经设置的 ``WDA_EXCLUDEFROMCAPTURE``（窗口不进入屏幕捕获）
采样窗口背后的桌面，把采样图设置为 **WinForms 窗体背景**。页面的透明
区域直接看到窗体背景，因此不会再把白底/灰底当成“不透明背景”。

图片只在本进程内存和窗体背景中使用，不落盘、不上传。窗口移动、缩放
或背后的窗口变化时，下一次采样会自动更新。
"""
from __future__ import annotations

import ctypes
import hashlib
import threading
import time
from ctypes import wintypes
from typing import Optional


class _Rect(ctypes.Structure):
    _fields_ = [
        ("left", wintypes.LONG),
        ("top", wintypes.LONG),
        ("right", wintypes.LONG),
        ("bottom", wintypes.LONG),
    ]


class _Point(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


class DesktopBackdrop:
    """按固定间隔采样窗口背后的桌面并更新页面背景。"""

    def __init__(self, window, guard=None, interval: float = 0.8, logger=None) -> None:
        self.window = window
        self.guard = guard
        self.interval = max(0.25, float(interval))
        self.logger = logger or (lambda _message: None)
        self._reported_unprotected = False
        self._reported_capture_error = False
        self._reported_apply_error = False
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._last_hash = b""
        self._user32 = ctypes.WinDLL("user32", use_last_error=True)
        self._user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(_Rect)]
        self._user32.GetClientRect.restype = wintypes.BOOL
        self._user32.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(_Point)]
        self._user32.ClientToScreen.restype = wintypes.BOOL
        self._user32.IsIconic.argtypes = [wintypes.HWND]
        self._user32.IsIconic.restype = wintypes.BOOL

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run,
            name="desktop-backdrop",
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=2.0)

    def _hwnd(self) -> int:
        try:
            return int(self.window.native.Handle.ToInt64())
        except Exception:
            return 0

    def _guard_ready(self) -> bool:
        if self.guard is None:
            return False
        return bool(getattr(self.guard, "capture_excluded", False))

    def _apply_form_background(self, raw: bytes | None) -> bool:
        """把采样图放到窗体背景（而不是页面 CSS）。

        WebView2 的透明 canvas 在部分机器上会露出窗体白底；把图片设成
        WinForms 的 BackgroundImage 后，页面/iframe 的透明区域会显示它，
        比 data-URL CSS 更可靠，也不会每帧发送几百 KB 的 JS 字符串。
        """
        try:
            from System import Action
            from System.Drawing import Bitmap, Color, Image
            from System.IO import MemoryStream
            from System.Windows.Forms import ImageLayout

            form = self.window.native
            if form is None:
                return False

            def apply():
                if raw:
                    stream = MemoryStream(raw)
                    source = Image.FromStream(stream)
                    image = Bitmap(source)
                    source.Dispose()
                    stream.Dispose()
                    old = form.BackgroundImage
                    form.BackgroundImage = image
                    form.BackgroundImageLayout = ImageLayout.Stretch
                    if old is not None:
                        try:
                            old.Dispose()
                        except Exception:
                            pass
                else:
                    # 采样尚未就绪时至少是深色玻璃，而不是刺眼的窗体白底。
                    form.BackColor = Color.FromArgb(7, 13, 24)

            form.Invoke(Action(apply))
            return True
        except Exception as exc:
            if not self._reported_apply_error:
                self.logger("[backdrop] 窗体背景应用失败: %s" % type(exc).__name__)
                self._reported_apply_error = True
            return False

    def _capture(self, hwnd: int) -> Optional[tuple[int, int, bytes]]:
        from System.Drawing import Bitmap, Graphics, Size
        from System.Drawing.Imaging import ImageFormat
        from System.IO import MemoryStream

        if self._user32.IsIconic(hwnd):
            return None
        rect = _Rect()
        if not self._user32.GetClientRect(hwnd, ctypes.byref(rect)):
            return None
        width = int(rect.right - rect.left)
        height = int(rect.bottom - rect.top)
        if width < 32 or height < 32:
            return None
        origin = _Point(0, 0)
        if not self._user32.ClientToScreen(hwnd, ctypes.byref(origin)):
            return None

        bitmap = graphics = stream = None
        try:
            bitmap = Bitmap(width, height)
            graphics = Graphics.FromImage(bitmap)
            graphics.CopyFromScreen(
                int(origin.x), int(origin.y), 0, 0, Size(width, height)
            )
            stream = MemoryStream()
            bitmap.Save(stream, ImageFormat.Jpeg)
            raw = bytes(stream.ToArray())
            return width, height, raw
        except Exception:
            return None
        finally:
            for value in (stream, graphics, bitmap):
                try:
                    if value is not None:
                        value.Dispose()
                except Exception:
                    pass

    def _run(self) -> None:
        # 先把窗体底色压暗，避免采样/窗口初始化期间闪出 WinForms 白底。
        for _ in range(20):
            if self._apply_form_background(None):
                break
            time.sleep(0.1)
        # 等待窗口保护生效；只有窗口被排除在屏幕捕获之外，采样才不会
        # 把应用自身拍进背景。保护失败时宁可保持原样，也不做递归采样。
        deadline = time.monotonic() + 8.0
        while not self._stop.is_set() and time.monotonic() < deadline:
            if self._guard_ready():
                break
            time.sleep(0.2)
        if not self._guard_ready():
            self.logger("[backdrop] 窗口未被排除在屏幕捕获之外，跳过桌面采样")
            return
        self.logger("[backdrop] 桌面背景采样已启动")
        self._apply_form_background(None)

        while not self._stop.is_set():
            if not self._guard_ready():
                if not self._reported_unprotected:
                    self.logger("[backdrop] 窗口保护暂时失效，暂停采样")
                    self._reported_unprotected = True
                self._stop.wait(self.interval)
                continue
            self._reported_unprotected = False
            hwnd = self._hwnd()
            if hwnd:
                captured = self._capture(hwnd)
                if captured is None and not self._reported_capture_error:
                    self.logger("[backdrop] 桌面采样失败（将保持原背景）")
                    self._reported_capture_error = True
                if captured:
                    _width, _height, raw = captured
                    digest = hashlib.sha1(raw).digest()
                    if digest != self._last_hash:
                        if self._apply_form_background(raw):
                            self._last_hash = digest
            self._stop.wait(self.interval)
