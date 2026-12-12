"""桌面桥接入口；配置和任务控制互斥，不向原 ASR API 增加路由。"""
import os
import subprocess
import threading
from pathlib import Path
from urllib.parse import urlsplit

from .config import JobConfigStore, JobError, validate_config
from .worker import JobAutomationWorker


class JobService:
    def __init__(self, directory, callback=None):
        self.directory = Path(directory)
        self.store = JobConfigStore(directory)
        self.worker = JobAutomationWorker(directory, callback)
        self.lock = threading.RLock()

    def load(self):
        with self.lock:
            return {"ok": True, "config": self.store.load(), "status": self.worker.snapshot()}

    def save(self, config):
        with self.lock:
            return {"ok": True, "config": self.store.save(config)}

    def start(self, config, demo=False):
        with self.lock:
            # 演示配置只在内存使用，不覆盖用户保存的筛选和个人话术。
            saved = validate_config(config, for_run=True) if demo else self.store.save(config)
            return {"ok": True, "status": self.worker.start(saved, demo)}

    def control(self, action, token=""):
        return {"ok": True, "status": self.worker.control(action, token)}

    def open_browser(self):
        """专用 Edge 配置目录；仅绑定回环端口，不复制/提取用户 Cookie。"""
        cfg = self.store.load()
        port = urlsplit(cfg["cdp_url"]).port
        roots = [os.environ.get("PROGRAMFILES(X86)", ""), os.environ.get("PROGRAMFILES", ""), os.environ.get("LOCALAPPDATA", "")]
        executable = next((Path(p)/"Microsoft/Edge/Application/msedge.exe" for p in roots if (Path(p)/"Microsoft/Edge/Application/msedge.exe").is_file()), None)
        if not executable:
            raise JobError("BROWSER_NOT_FOUND", "未找到 Microsoft Edge，请按接入说明手动启动 Chromium 浏览器")
        profile = self.directory / "JobBrowser"
        profile.mkdir(parents=True, exist_ok=True)
        subprocess.Popen([str(executable), "--remote-debugging-address=127.0.0.1", f"--remote-debugging-port={port}", f"--user-data-dir={profile}", "--no-first-run", cfg["target_url"]], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return {"ok": True, "message": "已请求打开专用浏览器。首次需手动登录；已登录且开启 CDP 的浏览器也可直接连接。"}

    def close(self):
        self.worker.shutdown()
