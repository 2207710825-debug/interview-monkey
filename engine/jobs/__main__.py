"""可选 CLI：python -m engine.jobs --config path.json [--demo]。"""
import argparse
import json
import os
from pathlib import Path
import time

from .worker import JobAutomationWorker


def main():
    parser=argparse.ArgumentParser(description="岗位筛选；默认逐条确认")
    parser.add_argument("--config",required=True,type=Path)
    parser.add_argument("--demo",action="store_true")
    args=parser.parse_args()
    directory=Path(os.environ.get("APPDATA",Path.home()))/"InterviewMonkey"
    def report(event):
        print(json.dumps({k:event[k] for k in ("state","scanned","skipped","processed","code","message")},ensure_ascii=False),flush=True)
    worker=JobAutomationWorker(directory,report)
    try:
        worker.start(json.loads(args.config.read_text(encoding="utf-8")),args.demo)
        answered=set()
        while worker.snapshot()["running"]:
            pending=worker.snapshot()["pending"]
            if pending and pending["token"] not in answered and worker.snapshot()["state"]=="awaiting_confirmation":
                print(pending["job"]["title"],pending["job"]["company"],"\n"+pending["text"])
                label="打开沟通（可能触发默认招呼）" if pending["stage"]=="open" else "发送此文本"
                yes=input(label+"？输入 y 确认，其他输入跳过：").strip().lower()=="y"
                worker.control("approve" if yes else "skip",pending["token"])
                answered.add(pending["token"])
            time.sleep(.1)
    except KeyboardInterrupt:
        pass
    finally:
        worker.shutdown()


if __name__=="__main__":
    main()
