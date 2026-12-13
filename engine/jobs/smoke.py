"""源代码/单文件 EXE 共用的本地冒烟入口，不启用 CDP 服务端。"""
import argparse
import copy
from datetime import datetime, timezone
import json
from pathlib import Path
import queue
import sys
import tempfile
import time

from .config import DEFAULT_CONFIG, JobError
from .worker import JobAutomationWorker


def run_smoke():
    """使用真实打包依赖和 Edge DOM；所有页面请求都由本地演示夹具响应。"""
    started = time.monotonic()
    result = {"ok": False, "frozen": bool(getattr(sys, "frozen", False)),
              "started_utc": datetime.now(timezone.utc).isoformat(),
              "external_messages_sent": 0, "checks": [], "events": []}
    events = queue.Queue()

    def observe(event):
        # 仅保留状态和计数；不记录个人配置、岗位文本、Cookie 或路径。
        result["events"].append({key: event[key] for key in (
            "state", "paused", "scanned", "skipped", "processed", "drafted", "sent", "code")})
        events.put(event)

    def wait_event(predicate, timeout=40):
        deadline = time.monotonic() + timeout
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                raise TimeoutError("等待本地演示状态超时")
            try:
                event = events.get(timeout=left)
            except queue.Empty as exc:
                raise TimeoutError("等待本地演示状态超时") from exc
            if event["state"] == "error":
                raise JobError(event["code"], event["message"])
            if predicate(event):
                return event

    def verify(condition, name):
        if not condition:
            raise AssertionError(name)
        result["checks"].append(name)

    with tempfile.TemporaryDirectory(prefix="interview-monkey-jobs-smoke-") as directory:
        worker = JobAutomationWorker(directory, observe)
        config = copy.deepcopy(DEFAULT_CONFIG)
        config.update(city="上海", max_jobs=4, max_pages=1)
        config["variables"]["核心技术栈"] = "Python（本地测试）"
        try:
            worker.start(config, demo=True)
            opening = wait_event(lambda e: e["state"] == "awaiting_confirmation")
            verify(opening["pending"]["stage"] == "open" and opening["scanned"] == 1,
                   "scan_and_open_confirmation")
            worker.control("pause")
            time.sleep(.2)
            paused = worker.snapshot()
            verify(paused["paused"] and paused["drafted"] == 0 and paused["sent"] == 0,
                   "pause_blocks_following_actions")
            try:
                worker.control("approve", opening["pending"]["token"])
            except JobError as exc:
                verify(exc.code == "STALE_CONFIRMATION", "paused_confirmation_rejected")
            else:
                raise AssertionError("暂停期间不应接受发送确认")
            worker.control("resume")
            worker.control("approve", opening["pending"]["token"])
            draft = wait_event(lambda e: e["state"] == "awaiting_confirmation")
            verify(draft["pending"]["stage"] == "send" and draft["drafted"] == 1 and draft["sent"] == 0,
                   "draft_requires_second_confirmation")
            worker.control("approve", draft["pending"]["token"])
            next_job = wait_event(lambda e: e["state"] == "awaiting_confirmation")
            verify(next_job["sent"] == 1 and next_job["skipped"] == 1,
                   "message_observed_and_inactive_recruiter_skipped")
            worker.control("skip", next_job["pending"]["token"])
            completed = wait_event(lambda e: e["state"] == "completed")
            verify([completed[k] for k in ("scanned", "skipped", "processed", "sent")] == [4, 3, 1, 1],
                   "completed_counts_match_fixture")
            worker.shutdown()
            verify(not worker.snapshot()["running"], "completed_browser_released")
            result["completed_counts"] = {k: completed[k] for k in ("scanned", "skipped", "processed", "drafted", "sent")}
            # 第二轮在确认前停止，验证 EXE 退出时不会遗留演示浏览器。
            worker.start(config, demo=True)
            wait_event(lambda e: e["state"] == "awaiting_confirmation")
            worker.control("stop")
            stopped = wait_event(lambda e: e["state"] == "stopped")
            worker.shutdown()
            verify(stopped["sent"] == 0 and not worker.snapshot()["running"], "stop_and_release")
            verify(not (Path(directory)/"jobs-config.json").exists(), "personal_config_untouched")
            result["ok"] = True
        except Exception as exc:
            result["error"] = {"type": type(exc).__name__, "code": getattr(exc, "code", "SMOKE_FAILED"),
                               "message": str(exc)}
        finally:
            worker.shutdown()
    result["elapsed_seconds"] = round(time.monotonic()-started, 3)
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description="面试猴岗位模块本地冒烟，不访问招聘平台")
    parser.add_argument("--smoke-jobs", action="store_true", required=True)
    parser.add_argument("--smoke-output", type=Path, required=True)
    args = parser.parse_args(argv)
    result = run_smoke()
    args.smoke_output.parent.mkdir(parents=True, exist_ok=True)
    args.smoke_output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
