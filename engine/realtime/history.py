"""本机会话历史：问答记录 + 实时转写。

问答记录沿用 ``QALogWriter`` 写的 ``qa.jsonl``；本模块只读不写。
实时转写单独追加到同目录 ``transcripts.jsonl``，供“上下文模式”和
历史会话回看使用。全部数据留在本机，不上传。
"""
from __future__ import annotations

import csv
import json
import math
import os
import re
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .observability import default_qa_log_path


SESSION_ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")

EXPORT_COLUMNS = ("时间", "说话人", "音频文字", "问题", "回答")
SPEAKER_LABELS = {
    "loopback": "对方",
    "mic": "我",
}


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


def _format_local(moment: datetime | None) -> str:
    if moment is None:
        return ""
    return moment.astimezone().strftime("%Y-%m-%d %H:%M:%S")


def _session_base_time(
    transcript_rows: list[dict[str, Any]],
    qa_rows: list[dict[str, Any]],
) -> datetime | None:
    """估算采集开始的本机墙钟时间。

    转写/问答里的 ``recorded_at`` 是定稿落盘时间（约等于话语结束），
    直接显示会让相邻句子挤在一起。用 ``recorded_at - end_ms`` 得到采集
    起点，再用每句话的 ``start_ms`` 还原说话开始时刻。
    """
    candidates: list[tuple[float, datetime]] = []
    for row in transcript_rows:
        recorded = _parse_recorded_at(row.get("recorded_at"))
        end_ms = row.get("end_ms")
        if recorded is None or not isinstance(end_ms, (int, float)) or end_ms < 0:
            continue
        start_ms = row.get("start_ms")
        order = float(start_ms) if isinstance(start_ms, (int, float)) and start_ms >= 0 else 0.0
        candidates.append((order, recorded - timedelta(milliseconds=float(end_ms))))
    if not candidates:
        for row in qa_rows:
            recorded = _parse_recorded_at(row.get("recorded_at"))
            end_ms = row.get("question_end_ms")
            if recorded is None or not isinstance(end_ms, (int, float)) or end_ms < 0:
                continue
            start_ms = row.get("question_start_ms")
            order = float(start_ms) if isinstance(start_ms, (int, float)) and start_ms >= 0 else 0.0
            candidates.append((order, recorded - timedelta(milliseconds=float(end_ms))))
    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0])
    return candidates[0][1]


def _moment_for(base: datetime | None, recorded_value: Any, start_ms: Any) -> datetime | None:
    if base is not None and isinstance(start_ms, (int, float)) and start_ms >= 0:
        return base + timedelta(milliseconds=float(start_ms))
    return _parse_recorded_at(recorded_value)


def _plain_text(value: Any) -> str:
    """去掉 Markdown 标记，保留适合 Excel 单元格阅读的换行文本。"""
    text = str(value or "").replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"```[A-Za-z0-9_+-]*\n?", "", text)
    text = re.sub(r"\*\*([^*\n]+)\*\*", r"\1", text)
    text = re.sub(r"__([^_\n]+)__", r"\1", text)
    text = re.sub(r"`([^`\n]+)`", r"\1", text)
    text = re.sub(r"(?m)^[ \t]{0,3}#{1,6}[ \t]*", "", text)
    text = re.sub(r"(?m)^[ \t]*[-*][ \t]+", "• ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _build_export_entries(detail: dict[str, Any]) -> list[dict[str, Any]]:
    transcript_rows = [
        row for row in (detail.get("transcript") or [])
        if isinstance(row.get("text"), str) and row["text"].strip()
    ]
    qa_rows = sorted(
        (row for row in (detail.get("qa") or []) if isinstance(row, dict)),
        key=_row_time,
    )
    has_qa = any(
        str(row.get("question") or row.get("corrected_text") or row.get("raw_text") or "").strip()
        or str(row.get("answer") or "").strip()
        for row in qa_rows
    )
    if not transcript_rows and not has_qa:
        raise ValueError("该会话还没有逐字稿或问答")
    base = _session_base_time(transcript_rows, qa_rows)
    entries: list[dict[str, Any]] = []
    by_utterance: dict[str, dict[str, Any]] = {}
    for row in transcript_rows:
        moment = _moment_for(base, row.get("recorded_at"), row.get("start_ms"))
        channel = str(row.get("channel") or "")
        entry = {
            "moment": moment,
            "time": _format_local(moment),
            "speaker": SPEAKER_LABELS.get(channel, channel),
            "text": row["text"].strip(),
            "question": "",
            "answer": "",
        }
        entries.append(entry)
        utterance_id = row.get("utterance_id")
        if utterance_id:
            by_utterance.setdefault(str(utterance_id), entry)
    for qa in qa_rows:
        question = _plain_text(
            qa.get("question") or qa.get("corrected_text") or qa.get("raw_text") or ""
        )
        answer = _plain_text(qa.get("answer") or "")
        if not question and not answer:
            continue
        utterance_id = qa.get("utterance_id")
        target = by_utterance.get(str(utterance_id)) if utterance_id else None
        if target is not None:
            target["question"] = question
            target["answer"] = answer
            continue
        moment = _moment_for(base, qa.get("recorded_at"), qa.get("question_start_ms"))
        entries.append({
            "moment": moment,
            "time": _format_local(moment),
            "speaker": "",
            "text": "",
            "question": question,
            "answer": answer,
        })
    entries.sort(key=lambda item: item["moment"].timestamp() if item["moment"] else float("inf"))
    return entries


def _display_width(text: str) -> int:
    return sum(2 if ord(char) > 127 else 1 for char in text)


def _estimate_lines(text: str, width: int) -> int:
    if not text:
        return 1
    capacity = max(8, width - 2)
    total = 0
    for paragraph in str(text).split("\n"):
        total += max(1, math.ceil(_display_width(paragraph) / capacity))
    return total


def _write_xlsx_transcript(target: Path, entries: list[dict[str, Any]]) -> None:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "逐字稿"
    sheet.append(list(EXPORT_COLUMNS))
    header_fill = PatternFill("solid", fgColor="1F4E79")
    for cell in sheet[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = header_fill
        cell.alignment = Alignment(horizontal="center", vertical="center")
    widths = (20, 10, 58, 34, 60)
    for index, width in enumerate(widths, start=1):
        sheet.column_dimensions[get_column_letter(index)].width = width
    sheet.row_dimensions[1].height = 22
    for entry in entries:
        sheet.append([
            entry["time"], entry["speaker"], entry["text"], entry["question"], entry["answer"],
        ])
    for row_index, entry in enumerate(entries, start=2):
        values = (
            entry["time"], entry["speaker"], entry["text"], entry["question"], entry["answer"],
        )
        max_lines = 1
        for column_index, value in enumerate(values, start=1):
            cell = sheet.cell(row=row_index, column=column_index)
            cell.alignment = Alignment(
                horizontal="center" if column_index in (1, 2) else "left",
                vertical="top",
                wrap_text=True,
            )
            max_lines = max(max_lines, _estimate_lines(str(value or ""), widths[column_index - 1]))
        sheet.row_dimensions[row_index].height = min(409, max(20, max_lines * 15.5 + 4))
    sheet.freeze_panes = "A2"
    if entries:
        sheet.auto_filter.ref = f"A1:{get_column_letter(len(EXPORT_COLUMNS))}{len(entries) + 1}"
    workbook.save(str(target))


def _write_csv_transcript(target: Path, entries: list[dict[str, Any]]) -> None:
    with target.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(EXPORT_COLUMNS)
        for entry in entries:
            writer.writerow([
                entry["time"], entry["speaker"], entry["text"], entry["question"], entry["answer"],
            ])


def _transcript_local_times(rows: list[dict[str, Any]]) -> list[str]:
    """兼容旧调用：给出每条转写开始时的本机时间字符串。"""
    base = _session_base_time(rows, [])
    return [
        _format_local(_moment_for(base, row.get("recorded_at"), row.get("start_ms")))
        for row in rows
    ]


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
        file_format: str = "xlsx",
    ) -> dict[str, Any]:
        """把一次会话的逐字稿与问答写成表格（时间/说话人/音频文字/问题/回答）。

        默认输出带列宽、自动换行和表头样式的 ``.xlsx``，Excel 打开即可阅读；
        也可以指定 ``file_format="csv"`` 输出 UTF-8 BOM 的 CSV。
        """
        fmt = str(file_format or "xlsx").lower()
        if fmt not in {"xlsx", "csv"}:
            raise ValueError("导出格式只支持 xlsx 或 csv")
        detail = self.get_session(session_id, limit_qa=0, limit_transcript=0)
        if detail is None:
            raise ValueError("会话不存在或还没有逐字稿")
        entries = _build_export_entries(detail)
        directory = Path(output_dir) if output_dir is not None else self.export_dir
        directory.mkdir(parents=True, exist_ok=True)
        extension = ".xlsx" if fmt == "xlsx" else ".csv"
        if filename:
            target = directory / filename
        else:
            safe_session = re.sub(r"[^A-Za-z0-9_-]+", "_", session_id).strip("_")[:24] or "会话"
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            target = directory / f"逐字稿_{safe_session}_{stamp}{extension}"
            suffix = 1
            while target.exists():
                suffix += 1
                target = directory / f"逐字稿_{safe_session}_{stamp}_{suffix}{extension}"
        temporary = directory / f".{target.stem}.{os.getpid()}.tmp{target.suffix}"
        try:
            if fmt == "xlsx":
                _write_xlsx_transcript(temporary, entries)
            else:
                _write_csv_transcript(temporary, entries)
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
            "rows": len(entries),
            "columns": list(EXPORT_COLUMNS),
            "format": fmt,
        }
