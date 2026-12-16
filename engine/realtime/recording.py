"""本机录音：把采集链路收到的 16 kHz 单声道 PCM16 实时写成 WAV。

录音直接接在送往 VAD / ASR 的同一份音频帧上，因此录到的内容与实时转写
完全一致（包括系统声音与麦克风两个通道，各自一个 WAV 文件）。
文件只保存在本机，默认目录：
    %APPDATA%\\InterviewMonkey\\recordings
"""
from __future__ import annotations

import os
import re
import threading
import wave
from datetime import datetime
from pathlib import Path

CHANNEL_LABELS = {
    "loopback": "系统声音",
    "mic": "麦克风",
}


def default_recordings_dir() -> Path:
    override = os.environ.get("MH_RECORDINGS_DIR")
    if override:
        return Path(override).expanduser()
    appdata = os.environ.get("APPDATA")
    base = Path(appdata) if appdata else Path.home() / ".config"
    return base / "InterviewMonkey" / "recordings"


class PcmWavRecorder:
    """一个采集会话对应一个录音器，每个音频通道写一个 WAV。"""

    def __init__(
        self,
        output_dir: str | Path | None = None,
        *,
        session_id: str = "",
        sample_rate: int = 16_000,
        now: datetime | None = None,
    ):
        self.output_dir = Path(output_dir) if output_dir else default_recordings_dir()
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.sample_rate = int(sample_rate)
        self.session_id = str(session_id or "")
        started = now or datetime.now()
        self.started_at = started.astimezone().isoformat(timespec="seconds")
        self._base = f"录音_{started:%Y%m%d_%H%M%S}"
        self._lock = threading.Lock()
        self._files: dict[str, dict] = {}
        self._final_files: list[dict] | None = None
        self._closed = False

    def _open(self, channel: str) -> dict:
        label = CHANNEL_LABELS.get(channel, channel or "音频")
        label = re.sub(r'[\\/:*?"<>|]+', "_", label) or "音频"
        target = self.output_dir / f"{self._base}_{label}.wav"
        suffix = 1
        while target.exists() or any(item["path"] == str(target.resolve()) for item in self._files.values()):
            suffix += 1
            target = self.output_dir / f"{self._base}_{label}_{suffix}.wav"
        handle = wave.open(str(target), "wb")
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(self.sample_rate)
        entry = {
            "path": str(target.resolve()),
            "filename": target.name,
            "channel": channel,
            "bytes": 0,
            "wav": handle,
        }
        self._files[channel] = entry
        return entry

    def _describe(self, entry: dict) -> dict:
        frames = entry["bytes"] // 2
        return {
            "path": entry["path"],
            "filename": entry["filename"],
            "channel": entry["channel"],
            "sample_rate": self.sample_rate,
            "duration_ms": round(frames * 1000 / self.sample_rate) if self.sample_rate else 0,
            "bytes": entry["bytes"],
        }

    def write(self, channel: str, pcm: bytes) -> None:
        if not pcm:
            return
        if len(pcm) % 2:
            pcm = pcm[:-1]
            if not pcm:
                return
        key = str(channel or "audio")
        with self._lock:
            if self._closed:
                return
            entry = self._files.get(key)
            if entry is None:
                entry = self._open(key)
            entry["wav"].writeframesraw(pcm)
            entry["bytes"] += len(pcm)

    def describe(self) -> list[dict]:
        with self._lock:
            return [self._describe(entry) for entry in self._files.values()]

    def status(self) -> dict:
        return {
            "active": not self._closed,
            "started_at": self.started_at,
            "output_dir": str(self.output_dir.resolve()),
            "files": self.describe(),
        }

    def close(self) -> list[dict]:
        with self._lock:
            if self._final_files is not None:
                return list(self._final_files)
            self._closed = True
            files = []
            for entry in self._files.values():
                handle = entry["wav"]
                try:
                    handle.close()
                finally:
                    files.append(self._describe(entry))
            self._final_files = files
            return list(files)
