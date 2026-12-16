# -*- coding: utf-8 -*-
"""录音 WAV 与逐字稿 CSV 导出回归测试。"""
import asyncio
import csv
import json
import os
import re
import tempfile
import unittest
import wave
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import httpx

from engine.realtime.api.app import create_app
from engine.realtime.api.runtime import CaptureRuntime, _RecordingTap
from engine.realtime.config import load_config
from engine.realtime.contracts import AudioFrame, Channel, Transcript, TranscriptKind
from engine.realtime.history import RealtimeHistoryStore
from engine.realtime.recording import PcmWavRecorder

ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    with path.open("w", encoding="utf-8", newline="\n") as stream:
        for row in rows:
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")


class _FakeSource:
    channel = Channel.LOOPBACK

    def __init__(self, *_args, **_kwargs):
        pass

    async def frames(self):
        for index in range(4):
            yield AudioFrame(b"\x01\x00" * 160, index * 10, Channel.LOOPBACK)
            await asyncio.sleep(0.005)

    async def close(self):
        pass


class _DummyPipeline:
    def __init__(self):
        self.asr = SimpleNamespace()
        self.frames = []

    async def run(self, source, session_id):
        async for frame in source.frames():
            self.frames.append(frame)


class TestPcmWavRecorder(unittest.TestCase):
    def test_writes_one_wav_per_channel(self):
        with tempfile.TemporaryDirectory() as directory:
            recorder = PcmWavRecorder(
                directory,
                sample_rate=16_000,
                now=datetime(2026, 12, 16, 10, 6, 3),
            )
            second = b"\x10\x00" * 16_000
            half = b"\x20\x00" * 8_000
            recorder.write("loopback", second)
            recorder.write("mic", half)
            active = recorder.describe()
            self.assertEqual(len(active), 2)
            self.assertTrue(recorder.status()["active"])

            files = recorder.close()
            self.assertEqual(len(files), 2)
            by_channel = {item["channel"]: item for item in files}
            self.assertTrue(by_channel["loopback"]["filename"].startswith("录音_20261216_100603_"))
            self.assertIn("系统声音", by_channel["loopback"]["filename"])
            self.assertIn("麦克风", by_channel["mic"]["filename"])
            self.assertEqual(by_channel["loopback"]["duration_ms"], 1000)
            self.assertEqual(by_channel["mic"]["duration_ms"], 500)

            with wave.open(by_channel["loopback"]["path"], "rb") as wav:
                self.assertEqual(wav.getnchannels(), 1)
                self.assertEqual(wav.getsampwidth(), 2)
                self.assertEqual(wav.getframerate(), 16_000)
                self.assertEqual(wav.getnframes(), 16_000)
                self.assertEqual(wav.readframes(16_000), second)
            with wave.open(by_channel["mic"]["path"], "rb") as wav:
                self.assertEqual(wav.getnframes(), 8_000)

            # 关闭后再次关闭不会重复写文件或报错。
            self.assertEqual(recorder.close(), files)
            recorder.write("mic", half)
            self.assertEqual(len(list(Path(directory).glob("*.wav"))), 2)

    def test_ignores_empty_and_odd_pcm(self):
        with tempfile.TemporaryDirectory() as directory:
            recorder = PcmWavRecorder(directory)
            recorder.write("loopback", b"")
            recorder.write("loopback", b"\x01\x02\x03")
            files = recorder.close()
            self.assertEqual(len(files), 1)
            self.assertEqual(files[0]["bytes"], 2)


class _AsyncCase(unittest.IsolatedAsyncioTestCase):
    pass


class TestRecordingTapAndRuntime(_AsyncCase):
    async def test_tap_writes_frames_and_passes_them_through(self):
        with tempfile.TemporaryDirectory() as directory:
            recorder = PcmWavRecorder(directory)
            runtime = SimpleNamespace(_recorder=recorder)
            tap = _RecordingTap(_FakeSource(), runtime)
            frames = [frame async for frame in tap.frames()]
            self.assertEqual(len(frames), 4)
            files = recorder.close()
            self.assertEqual(len(files), 1)
            with wave.open(files[0]["path"], "rb") as wav:
                self.assertEqual(wav.getnframes(), 4 * 160)

    async def test_runtime_start_record_and_stop_finalize_wav(self):
        cfg = load_config(os.path.join(ROOT, "config", "config.yaml"), environ={})
        with tempfile.TemporaryDirectory() as directory:
            runtime = CaptureRuntime(
                cfg, answer_service=object(), project_root=ROOT,
                recordings_dir=directory,
            )
            dummy = _DummyPipeline()
            runtime._pipeline = lambda _source, _channel=None: dummy
            with mock.patch("engine.realtime.api.runtime.WindowsLoopbackAudioSource", _FakeSource):
                started = await runtime.start(
                    mode="loopback", session_id="rec-a", record=True,
                )
                self.assertTrue(started["ok"])
                self.assertTrue(started["recording"])
                await asyncio.sleep(0.15)
                stopped = await runtime.stop()
            self.assertEqual(len(stopped["recordings"]), 1)
            self.assertFalse(stopped["recording"])
            path = stopped["recordings"][0]["path"]
            with wave.open(path, "rb") as wav:
                self.assertEqual(wav.getnframes(), 4 * 160)

    async def test_runtime_mid_capture_recording_toggle(self):
        cfg = load_config(os.path.join(ROOT, "config", "config.yaml"), environ={})
        with tempfile.TemporaryDirectory() as directory:
            runtime = CaptureRuntime(
                cfg, answer_service=object(), project_root=ROOT,
                recordings_dir=directory,
            )
            runtime._pipeline = lambda _source, _channel=None: _DummyPipeline()
            with mock.patch("engine.realtime.api.runtime.WindowsLoopbackAudioSource", _FakeSource):
                await runtime.start(mode="loopback", session_id="rec-b", record=False)
                self.assertFalse(runtime.status()["recording"])
                started = await runtime.start_recording()
                self.assertTrue(started["recording"])
                await asyncio.sleep(0.1)
                finished = await runtime.stop_recording()
                self.assertFalse(finished["recording"])
                self.assertEqual(len(finished["recordings"]), 1)
                await runtime.stop()


class TestTranscriptExport(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.transcript_path = root / "transcripts.jsonl"
        _write_jsonl(self.transcript_path, [
            {
                "recorded_at": "2026-12-16T02:06:04.000+00:00",
                "session_id": "session-a",
                "utterance_id": "u-1",
                "channel": "loopback",
                "text": "喂喂，你好听得到吗？请问，",
                "start_ms": 1000,
                "end_ms": 2000,
            },
            {
                "recorded_at": "2026-12-16T02:06:09.000+00:00",
                "session_id": "session-a",
                "utterance_id": "u-2",
                "channel": "loopback",
                "text": "听得到，听得到。",
                "start_ms": 5000,
                "end_ms": 6000,
            },
            {
                "recorded_at": "2026-12-16T02:06:10.000+00:00",
                "session_id": "session-b",
                "utterance_id": "u-3",
                "channel": "loopback",
                "text": "另一个会话",
                "start_ms": 0,
                "end_ms": 500,
            },
        ])
        self.export_dir = root / "exports"
        self.store = RealtimeHistoryStore(
            root / "qa.jsonl", self.transcript_path, export_dir=self.export_dir,
        )

    def tearDown(self):
        self.tmp.cleanup()

    def test_export_csv_has_bom_columns_and_start_times(self):
        result = self.store.export_transcript("session-a")
        path = Path(result["path"])
        self.assertTrue(path.is_file())
        self.assertEqual(result["rows"], 2)
        self.assertEqual(result["columns"], ["时间", "音频文字"])
        raw = path.read_bytes()
        self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))
        with path.open("r", encoding="utf-8-sig", newline="") as stream:
            rows = list(csv.reader(stream))
        self.assertEqual(rows[0], ["时间", "音频文字"])
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[1][1], "喂喂，你好听得到吗？请问，")
        self.assertEqual(rows[2][1], "听得到，听得到。")
        for row in rows[1:]:
            self.assertRegex(row[0], r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")
        first = datetime.strptime(rows[1][0], "%Y-%m-%d %H:%M:%S")
        second = datetime.strptime(rows[2][0], "%Y-%m-%d %H:%M:%S")
        # 两句话的 start_ms 相差 4 秒，导出的时间也应相差 4 秒。
        self.assertEqual(second - first, timedelta(seconds=4))

    def test_export_rejects_empty_or_missing_session(self):
        with self.assertRaises(ValueError):
            self.store.export_transcript("missing")
        (self.transcript_path).write_text("", encoding="utf-8")
        with self.assertRaises(ValueError):
            self.store.export_transcript("session-a")

    def test_export_keeps_other_sessions_only(self):
        result = self.store.export_transcript("session-b")
        with Path(result["path"]).open("r", encoding="utf-8-sig", newline="") as stream:
            rows = list(csv.reader(stream))
        self.assertEqual(rows[1][1], "另一个会话")
        self.assertEqual(len(rows), 2)


class TestRecordingExportApi(_AsyncCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.transcript_path = root / "transcripts.jsonl"
        _write_jsonl(self.transcript_path, [{
            "recorded_at": "2026-12-16T02:06:04.000+00:00",
            "session_id": "session-a",
            "utterance_id": "u-1",
            "channel": "loopback",
            "text": "喂喂，你好听得到吗？",
            "start_ms": 1000,
            "end_ms": 2000,
        }])
        self.store = RealtimeHistoryStore(
            root / "qa.jsonl", self.transcript_path, export_dir=root / "exports",
        )

    async def asyncTearDown(self):
        self.tmp.cleanup()

    async def test_session_export_endpoint(self):
        app = create_app(mock=True, history_store=self.store)
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            exported = await client.post("/api/sessions/session-a/export")
            self.assertEqual(exported.status_code, 200)
            payload = exported.json()
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["rows"], 1)
            self.assertTrue(Path(payload["path"]).is_file())

            missing = await client.post("/api/sessions/session-x/export")
            self.assertEqual(missing.status_code, 400)

            invalid = await client.post("/api/sessions/bad%20id/export")
            self.assertEqual(invalid.status_code, 400)

    async def test_capture_stop_auto_exports_unless_paused(self):
        app = create_app(mock=True, history_store=self.store)
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            await client.post("/api/capture/start", json={
                "mode": "loopback", "session_id": "session-a",
            })
            paused = await client.post("/api/capture/stop", json={"export_transcript": False})
            self.assertEqual(paused.status_code, 200)
            self.assertIsNone(paused.json()["exported"])

            await client.post("/api/capture/start", json={
                "mode": "loopback", "session_id": "session-a",
            })
            stopped = await client.post("/api/capture/stop", json={})
            self.assertEqual(stopped.status_code, 200)
            exported = stopped.json()["exported"]
            self.assertIsNotNone(exported)
            self.assertEqual(exported["rows"], 1)
            self.assertTrue(Path(exported["path"]).is_file())
            self.assertIsInstance(stopped.json()["recordings"], list)

    async def test_recording_endpoints_in_mock_mode_fail_softly(self):
        app = create_app(mock=True, history_store=self.store)
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            started = await client.post("/api/recording/start")
            self.assertEqual(started.status_code, 200)
            self.assertFalse(started.json()["ok"])
            stopped = await client.post("/api/recording/stop")
            self.assertEqual(stopped.status_code, 200)
            self.assertTrue(stopped.json()["ok"])


if __name__ == "__main__":
    unittest.main()
