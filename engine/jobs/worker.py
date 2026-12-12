"""可暂停的独立任务线程。Playwright 对象始终留在同一个 asyncio 事件循环。"""
import asyncio
import copy
import json
import random
import sqlite3
import threading
import time
import uuid
from pathlib import Path

from .browser import BrowserSession
from .config import JobError, render_greeting, validate_config
from .matching import skip_reason


class JobAutomationWorker:
    def __init__(self, directory, callback=None, session_factory=BrowserSession):
        self.directory = Path(directory)
        self.callback = callback or (lambda event: None)
        self.session_factory = session_factory
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._pause = threading.Event()
        self._thread = None
        self._loop = self._task = None
        self._decision = None
        self._state = {"state": "idle", "run_id": "", "scanned": 0, "skipped": 0, "processed": 0,
                       "drafted": 0, "sent": 0, "pending": None, "message": "尚未启动", "code": "", "demo": False}

    def snapshot(self):
        with self._lock:
            data = copy.deepcopy(self._state)
            data["paused"] = self._pause.is_set()
            data["running"] = bool(self._thread and self._thread.is_alive())
            return data

    def emit(self, message, **changes):
        with self._lock:
            self._state.update(changes, message=message)
            data = self.snapshot()
        self.directory.mkdir(parents=True, exist_ok=True)
        # 日志只含计数、状态和错误码，不写话术、表单、Cookie、页面正文。
        record = {k: data[k] for k in ("run_id", "state", "scanned", "skipped", "processed", "sent", "code", "demo")}
        record["time"] = time.time()
        try:
            with (self.directory / "jobs-events.jsonl").open("a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
        except OSError:
            pass  # UI 仍报告状态；沟通去重账本写入失败则会终止发送。
        try:
            self.callback(data)
        except Exception:
            pass

    def start(self, config, demo=False):
        config = validate_config(config, for_run=True)
        with self._lock:
            if self._thread and self._thread.is_alive():
                raise JobError("ALREADY_RUNNING", "任务正在运行，请先停止")
            self._stop.clear()
            self._pause.clear()
            self._decision = None
            self._state.update(state="connecting", run_id=uuid.uuid4().hex, scanned=0, skipped=0,
                               processed=0, drafted=0, sent=0, pending=None, message="连接浏览器…", code="", demo=bool(demo))
            self._thread = threading.Thread(target=lambda: asyncio.run(self._run(config, bool(demo))), daemon=True, name="岗位筛选")
            self._thread.start()
        return self.snapshot()

    def control(self, action, token=""):
        with self._lock:
            if not self._thread or not self._thread.is_alive():
                raise JobError("NOT_RUNNING", "当前没有运行中的任务")
            if action == "pause":
                self._pause.set()
            elif action == "resume":
                self._pause.clear()
            elif action == "stop":
                self._stop.set()
                self._pause.clear()
                # 不在驱动启动/发送应答中途取消 coroutine，否则可能遗留 Node
                # 子进程或丢失发送结果。下一检查点退出；DOM 等待最多 15 秒。
            elif action in ("approve", "skip"):
                pending = self._state["pending"]
                if self._state["state"] != "awaiting_confirmation" or self._pause.is_set() or not pending or token != pending["token"] or self._decision is not None:
                    raise JobError("STALE_CONFIRMATION", "确认已失效或任务已暂停，请刷新后操作")
                self._decision = action == "approve"
            else:
                raise JobError("INVALID_COMMAND", "未知控制命令")
        return self.snapshot()

    def shutdown(self):
        if self.snapshot()["running"]:
            self.control("stop")
            self._thread.join(timeout=20)

    async def checkpoint(self, seconds=0):
        # 等待按小片段进行；暂停时冻结等待时钟，不在暂停期间继续 DOM 操作。
        left = seconds
        while True:
            if self._stop.is_set():
                raise asyncio.CancelledError()
            if self._pause.is_set():
                await asyncio.sleep(.05)
                continue
            if left <= 0:
                return
            step = min(left, .05)
            await asyncio.sleep(step)
            left -= step

    def ledger(self, job_id, status=None):
        with sqlite3.connect(self.directory / "jobs-ledger.sqlite3") as db:
            db.execute("CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY,status TEXT,updated REAL)")
            if status is not None:
                db.execute("INSERT OR REPLACE INTO jobs VALUES(?,?,?)", (job_id, status, time.time()))
                db.commit()
                return status
            row = db.execute("SELECT status FROM jobs WHERE id=?", (job_id,)).fetchone()
            return row[0] if row else None

    async def approval(self, stage, job, text, config):
        await self.checkpoint()
        pending = {"token": uuid.uuid4().hex, "stage": stage, "job": job, "text": text}
        with self._lock:
            self._decision = None
        if config["send_mode"] == "interval":
            self.emit(f"{config['interval_seconds']} 秒后执行，可暂停或停止", state="countdown", pending=pending)
            await self.checkpoint(config["interval_seconds"])
            result = True
        else:
            message = "请核对岗位与话术；打开沟通可能触发平台默认招呼" if stage == "open" else "草稿已填入网页，请核对后确认发送"
            self.emit(message, state="awaiting_confirmation", pending=pending)
            while True:
                await self.checkpoint(.05)
                with self._lock:
                    if self._decision is not None:
                        result = self._decision
                        break
        self.emit("继续处理", state="running", pending=None)
        return result

    async def _run(self, config, demo):
        self._loop = asyncio.get_running_loop()
        self._task = asyncio.current_task()
        try:
            self.emit("连接本地浏览器…", state="connecting")
            async with self.session_factory(config, demo) as adapter:
                await self.checkpoint()
                if config["mode"] == "application":
                    self.emit("填写网申文本字段…", state="running")
                    await adapter.fill_application(self.checkpoint)
                    self.emit("字段已填入，申请尚未提交；请回到浏览器人工检查并提交", state="completed", processed=1)
                    return
                seen = set()
                queries = (config["keywords"] or [""]) if config["apply_filters"] else [""]
                for keyword in queries:
                    self.emit("应用网页筛选并核对岗位", state="filtering")
                    await adapter.apply_filters(keyword, self.checkpoint, lambda msg: self.emit(msg))
                    for page_index in range(config["max_pages"]):
                        await self.checkpoint()
                        jobs = await adapter.cards()
                        for job in jobs:
                            await self.checkpoint(random.uniform(.25, .6))
                            if job["id"] in seen:
                                continue
                            if self._state["scanned"] >= config["max_jobs"]:
                                break
                            seen.add(job["id"])
                            self.emit("核对：" + job["title"], state="running", scanned=self._state["scanned"]+1)
                            reason = skip_reason(job, config)
                            if not reason and not demo and self.ledger(job["id"]):
                                reason = "曾发起沟通或发送结果待核对，避免重复联系"
                            if reason:
                                self.emit("跳过：" + reason, skipped=self._state["skipped"]+1)
                                continue
                            text = render_greeting(config["greeting"], {**config["variables"], "岗位名称": job["title"], "公司名称": job["company"]})
                            if not await self.approval("open", job, text, config):
                                self.emit("用户跳过此岗位", skipped=self._state["skipped"]+1)
                                continue
                            await self.checkpoint()
                            # BOSS 的“立即沟通”可能本身就发送默认招呼，点击前记录。
                            if not demo:
                                self.ledger(job["id"], "initiated_check_browser")
                            await adapter.open_chat(job, self.checkpoint)
                            await self.checkpoint()
                            await adapter.fill(text)
                            self.emit("话术草稿已填入", drafted=self._state["drafted"]+1)
                            if await self.approval("send", job, text, config):
                                await self.checkpoint()
                                if not demo:
                                    self.ledger(job["id"], "sending_check_browser")
                                await adapter.send(text, self.checkpoint)
                                if not demo:
                                    self.ledger(job["id"], "sent")
                                self.emit("已在网页看到新增的发出消息", sent=self._state["sent"]+1)
                            else:
                                await adapter.keep_draft()
                                self.emit("仅保留网页草稿，未发送")
                            self.emit("此岗位处理完成", processed=self._state["processed"]+1)
                        if self._state["scanned"] >= config["max_jobs"] or page_index+1 >= config["max_pages"] or not await adapter.next_page(self.checkpoint):
                            break
                    if self._state["scanned"] >= config["max_jobs"]:
                        break
                self.emit("本轮结束；浏览器窗口保留，便于核对", state="completed", pending=None)
        except asyncio.CancelledError:
            self.emit("任务已停止；已发生的网页操作不会撤回，请核对未完成的沟通", state="stopped", pending=None)
        except JobError as exc:
            self.emit(str(exc), state="error", code=exc.code, pending=None)
        except Exception as exc:
            # 不把 Playwright 原始异常（可能含网址/页面值）写入界面或日志。
            name = type(exc).__name__
            message = "浏览器操作失败（%s）：请检查 CDP 地址、浏览器是否打开及页面是否加载完成" % name
            self.emit(message, state="error", code="BROWSER_ERROR", pending=None)
        finally:
            self._loop = self._task = None
            self._pause.clear()
