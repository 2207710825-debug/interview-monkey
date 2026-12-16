"""本机会话历史：问答记录 + 实时转写。

问答记录沿用 ``QALogWriter`` 写的 ``qa.jsonl``；本模块只读不写。
实时转写单独追加到同目录 ``transcripts.jsonl``，供“上下文模式”和
历史会话回看使用。全部数据留在本机，不上传。
"""
from __future__ import annotations

import csv
import json
import os
import re
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .observability import default_qa_log_path


SESSION_ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")


def default_export_dir() -> Path:
    """逐字稿导出目录，默认 %APPDATA%\\InterviewMonkey\\exports。"""
    override = os.environ.get("MH_EXPORT_DIR")
    if override:
        return Path(override).expanduser()
    appdata = os.environ.get("APPDATA")
    base = Path(appdata) if appdata else Path.home() / ".config"
    return base / "InterviewMonkey" / "exports"


def _parse_recorded_at(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _transcript_local_times(rows: list[dict[str, Any]]) -> list[str]:
    """按图片的格式给出每条转写说话开始时的本机时间。

    转写记录的 ``recorded_at`` 是定稿落盘时间（约等于话语结束），直接拿来
    显示会让相邻两句话的时间挤在一起。这里先用 ``recorded_at - end_ms``
    估算采集开始的墙钟时间，再用 ``start_ms`` 还原每句话的开始时刻。
    """
    base: datetime | None = None
    for row in rows:
        recorded = _parse_recorded_at(row.get("recorded_at"))
        end_ms = row.get("end_ms")
        if recorded is not None and isinstance(end_ms, (int, float)) and end_ms >= 0:
            base = recorded - timedelta(milliseconds=float(end_ms))
            break
    times: list[str] = []
    for row in rows:
        moment: datetime | None = None
        start_ms = row.get("start_ms")
        if base is not None and isinstance(start_ms, (int, float)) and start_ms >= 0:
            moment = base + timedelta(milliseconds=float(start_ms))
        if moment is None:
            moment = _parse_recorded_at(row.get("recorded_at"))
        if moment is None:
            times.append("")
        else:
            times.append(moment.astimezone().strftime("%Y-%m-%d %H:%M:%S"))
    return times


def valid_session_id(session_id: str | None) -> bool:
    return bool(session_id and SESSION_ID_RE.fullmatch(session_id))


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    if not path.is_file():
        return rows
    try:
        with path.open("r", encoding="utf-8") as stream:
            for line in stream:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(row, dict):
                    rows.append(row)
    except OSError:
        return []
    return rows


def _atomic_write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        with temporary.open("w", encoding="utf-8", newline="\n") as stream:
            for row in rows:
                stream.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
        os.replace(temporary, path)
    finally:
        try:
            if temporary.exists():
                temporary.unlink()
        except OSError:
            pass


def _row_session_id(row: dict[str, Any]) -> str:
    session_id = str(row.get("session_id") or "default").strip() or "default"
    return session_id


def _row_time(row: dict[str, Any]) -> str:
    value = row.get("recorded_at")
    if isinstance(value, str) and value:
        return value
    return ""


def _first_text(rows: list[dict[str, Any]], keys: tuple[str, ...]) -> str:
    for row in rows:
        for key in keys:
            value = row.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return ""


class RealtimeHistoryStore:
    """读写本机实时会话历史。

    ``qa_path`` 读取 ``QALogWriter`` 的记录；``transcript_path`` 由
    ``RealtimePipeline`` 追加。两个路径都可由测试注入临时目录。
    """

    def __init__(
        self,
        qa_path: str | Path | None = None,
        transcript_path: str | Path | None = None,
        export_dir: str | Path | None = None,
    ):
        self.qa_path = Path(qa_path) if qa_path is not None else default_qa_log_path()
        self.transcript_path = (
            Path(transcript_path)
            if transcript_path is not None
            else self.qa_path.with_name("transcripts.jsonl")
        )
        self.export_dir = Path(export_dir) if export_dir is not None else default_export_dir()
        self._lock = threading.Lock()

    # ---------- 写 ----------
    def append_transcript(self, record: dict[str, Any]) -> None:
        row = {
            "schema_version": 1,
            "recorded_at": _now_iso(),
            **record,
        }
        line = json.dumps(row, ensure_ascii=False, separators=(",", ":"))
        self.transcript_path.parent.mkdir(parents=True, exist_ok=True)
        with self._lock, self.transcript_path.open(
            "a", encoding="utf-8", newline="\n",
        ) as stream:
            stream.write(line + "\n")

    def delete_session(self, session_id: str) -> int:
        if not valid_session_id(session_id):
            raise ValueError("session_id 格式不合法")
        removed = 0
        with self._lock:
            for path in (self.qa_path, self.transcript_path):
                rows = _read_jsonl(path)
                if not rows:
                    continue
                kept = [row for row in rows if _row_session_id(row) != session_id]
                removed_now = len(rows) - len(kept)
                if removed_now:
                    removed += removed_now
                    _atomic_write_jsonl(path, kept)
        return removed

    # ---------- 读 ----------
    def _load(self) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        return _read_jsonl(self.qa_path), _read_jsonl(self.transcript_path)

    @staticmethod
    def _dedupe_transcripts(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        seen: set[tuple[Any, ...]] = set()
        result: list[dict[str, Any]] = []
        for row in rows:
            key = (
                row.get("utterance_id"),
                row.get("start_ms"),
                row.get("end_ms"),
                row.get("text"),
            )
            if key in seen:
                continue
            seen.add(key)
            result.append(row)
        return result

    def list_sessions(self, limit: int = 50) -> list[dict[str, Any]]:
        qa_rows, transcript_rows = self._load()
        groups: dict[str, dict[str, list[dict[str, Any]]]] = {}
        for row in qa_rows:
            groups.setdefault(_row_session_id(row), {"qa": [], "transcript": []})["qa"].append(row)
        for row in transcript_rows:
            groups.setdefault(_row_session_id(row), {"qa": [], "transcript": []})["transcript"].append(row)

        items: list[dict[str, Any]] = []
        for session_id, group in groups.items():
            qa = sorted(group["qa"], key=_row_time)
            transcript = self._dedupe_transcripts(group["transcript"])
            transcript.sort(key=lambda row: (row.get("start_ms") or 0, _row_time(row)))
            times = [value for value in (
                _row_time(row) for row in (qa + transcript)
            ) if value]
            title = _first_text(qa, ("question", "corrected_text", "raw_text"))
            if not title:
                title = _first_text(transcript, ("text",))
            if not title:
                title = "未命名会话"
            items.append({
                "session_id": session_id,
                "title": title[:100],
                "started_at": min(times) if times else "",
                "last_at": max(times) if times else "",
                "qa_count": len(qa),
                "transcript_count": len(transcript),
            })
        items.sort(key=lambda item: item.get("last_at") or "", reverse=True)
        return items[: max(1, min(int(limit), 200))]

    def get_session(
        self,
        session_id: str,
        *,
        limit_qa: int = 200,
        limit_transcript: int = 2000,
    ) -> dict[str, Any] | None:
        if not valid_session_id(session_id):
            raise ValueError("session_id 格式不合法")
        qa_rows, transcript_rows = self._load()
        qa = [row for row in qa_rows if _row_session_id(row) == session_id]
        transcript = [
            row for row in transcript_rows if _row_session_id(row) == session_id
        ]
        if not qa and not transcript:
            return None
        qa.sort(key=_row_time)
        transcript = self._dedupe_transcripts(transcript)
        transcript.sort(key=lambda row: (row.get("start_ms") or 0, _row_time(row)))
        if limit_qa > 0:
            qa = qa[-limit_qa:]
        if limit_transcript > 0:
            transcript = transcript[-limit_transcript:]
        times = [value for value in (
            _row_time(row) for row in (qa + transcript)
        ) if value]
        title = _first_text(qa, ("question", "corrected_text", "raw_text"))
        if not title:
            title = _first_text(transcript, ("text",)) or "未命名会话"
        return {
            "session_id": session_id,
            "title": title[:100],
            "started_at": min(times) if times else "",
            "last_at": max(times) if times else "",
            "qa_count": len(qa),
            "transcript_count": len(transcript),
            "qa": qa,
            "transcript": transcript,
        }

    # ---------- 逐字稿导出 ----------
    def export_transcript(
        self,
        session_id: str,
        *,
        output_dir: str | Path | None = None,
        filename: str | None = None,
    ) -> dict[str, Any]:
        """把一次会话的逐字稿写成 Excel 可直接打开的 CSV（时间 / 音频文字）。

        文件使用 UTF-8 BOM 编码，中文列名和正文在 Excel 里不会乱码。
        """
        detail = self.get_session(session_id, limit_qa=0, limit_transcript=0)
        if detail is None:
            raise ValueError("会话不存在或还没有逐字稿")
        rows = [
            row for row in detail["transcript"]
            if isinstance(row.get("text"), str) and row["text"].strip()
        ]
        if not rows:
            raise ValueError("该会话还没有逐字稿")
        times = _transcript_local_times(rows)
        directory = Path(output_dir) if output_dir is not None else self.export_dir
        directory.mkdir(parents=True, exist_ok=True)
        if filename:
            target = directory / filename
        else:
            safe_session = re.sub(r"[^A-Za-z0-9_-]+", "_", session_id).strip("_")[:24] or "会话"
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            target = directory / f"逐字稿_{safe_session}_{stamp}.csv"
            suffix = 1
            while target.exists():
                suffix += 1
                target = directory / f"逐字稿_{safe_session}_{stamp}_{suffix}.csv"
        temporary = target.with_name(f".{target.name}.{os.getpid()}.tmp")
        try:
            with temporary.open("w", encoding="utf-8-sig", newline="") as stream:
                writer = csv.writer(stream)
                writer.writerow(("时间", "音频文字"))
                for row, moment in zip(rows, times):
                    writer.writerow((moment, row["text"].strip()))
            os.replace(temporary, target)
        finally:
            try:
                if temporary.exists():
                    temporary.unlink()
            except OSError:
                pass
        return {
            "path": str(target.resolve()),
            "filename": target.name,
            "rows": len(rows),
            "columns": ["时间", "音频文字"],
        }
