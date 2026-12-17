"""把真实音频源接入异步闭环，供 FastAPI 控制与推送状态。"""
from __future__ import annotations

import asyncio
import logging
import os
from datetime import datetime, timezone
from pathlib import Path

from ..asr.hotwords import load_hotwords
from ..asr.postprocess import PostprocessingASRProvider, TranscriptPostprocessor
from ..asr.providers import JsonWebSocketASRProvider, LocalSherpaASRProvider
from ..asr.termbank import merge_hotwords
from ..capture.sources import PortAudioInputSource, WindowsLoopbackAudioSource
from ..config import RealtimeConfig
from ..contracts import Channel
from ..events import AsyncEventBus
from ..orchestrator import RealtimePipeline
from ..qa.detector import ChannelSpeakerGate, RuleQuestionDetector
from ..recording import PcmWavRecorder, default_recordings_dir
from ..vad.adaptive import AdaptiveVadSegmenter

log = logging.getLogger("interview_monkey.realtime.capture")


class _RecordingTap:
    """把源音频帧同步写进当前录音器，再原样交给管线。"""

    def __init__(self, source, runtime):
        self._source = source
        self._runtime = runtime

    @property
    def channel(self):
        return getattr(self._source, "channel", None)

    async def frames(self):
        async for frame in self._source.frames():
            recorder = self._runtime._recorder
            if recorder is not None:
                try:
                    channel = getattr(frame.channel, "value", str(frame.channel))
                    recorder.write(channel, frame.pcm)
                except Exception as exc:
                    log.warning("recording_write_failed error=%s", type(exc).__name__)
            yield frame

    async def close(self):
        close = getattr(self._source, "close", None)
        if close:
            await close()

    def __getattr__(self, name):
        return getattr(self._source, name)


class CaptureRuntime:
    def __init__(
        self,
        cfg: RealtimeConfig,
        answer_service,
        project_root: str | Path,
        qa_logger=None,
        transcript_logger=None,
        extra_hotwords: tuple = (),
        recordings_dir: str | Path | None = None,
    ):
        self.cfg = cfg
        self.answer_service = answer_service
        self.qa_logger = qa_logger
        self.transcript_logger = transcript_logger
        self.extra_hotwords = tuple(extra_hotwords)
        self.project_root = Path(project_root)
        self.recordings_dir = (
            Path(recordings_dir) if recordings_dir is not None else default_recordings_dir()
        )
        self._recorder: PcmWavRecorder | None = None
        self.last_recordings: list[dict] = []
        self.bus = AsyncEventBus(queue_size=256)
        self.tasks: list[asyncio.Task] = []
        self.sources: list[object] = []
        self.last_audio_stats: list[dict[str, object]] = []
        self._asr_cache: dict[Channel, object] = {}
        self.state = "stopped"
        self.last_error = ""
        self.session_id = ""
        self.started_at = ""
        self.mode = ""

    def status(self) -> dict[str, object]:
        audio_stats = []
        for source in self.sources:
            read_stats = getattr(source, "stats", None)
            if read_stats:
                audio_stats.append(read_stats())
        if not audio_stats:
            audio_stats = list(self.last_audio_stats)
        recorder = self._recorder
        recordings = recorder.describe() if recorder is not None else list(self.last_recordings)
        return {
            "capture": self.state,
            "asr": (
                "connected" if self.state == "capturing"
                else "loading" if self.state == "starting"
                else "idle"
            ),
            "active_sources": len(self.sources),
            "audio_stats": audio_stats,
            "error": self.last_error,
            "session_id": self.session_id,
            "capture_started_at": self.started_at,
            "mode": self.mode,
            "recording": recorder is not None,
            "recordings": recordings,
            "recordings_dir": str(self.recordings_dir),
        }

    def _hotwords(self):
        path = Path(self.cfg.asr.hotwords_path)
        if not path.is_absolute():
            path = self.project_root / path
        manual = load_hotwords(path) if path.is_file() else []
        return list(merge_hotwords(manual, self.extra_hotwords))

    def reload_hotwords(self) -> int:
        """人工确认 alias 后立即刷新已加载 provider 的文本纠偏表。"""
        hotwords = self._hotwords()
        for provider in self._asr_cache.values():
            update = getattr(provider, "update_hotwords", None)
            if update:
                update(hotwords)
        return len(hotwords)

    def _pipeline(self, source, question_channel: Channel = Channel.LOOPBACK):
        vad_cfg = self.cfg.vad
        vad = AdaptiveVadSegmenter(
            energy_threshold=vad_cfg.energy_threshold,
            base_silence_ms=vad_cfg.base_silence_ms,
            fast_silence_ms=vad_cfg.fast_silence_ms,
            incomplete_silence_ms=vad_cfg.incomplete_silence_ms,
            pre_roll_ms=vad_cfg.pre_roll_ms,
            post_roll_ms=vad_cfg.post_roll_ms,
            max_utterance_ms=vad_cfg.max_utterance_ms,
        )
        hotwords = self._hotwords()
        if self.cfg.asr.provider == "local_sherpa":
            channel = getattr(source, "channel", Channel.LOOPBACK)
            asr = self._asr_cache.get(channel)
            if asr is None:
                provider = LocalSherpaASRProvider(
                    hotwords=hotwords,
                    hotword_boost=self.cfg.asr.hotword_boost,
                    two_pass_enabled=self.cfg.asr.two_pass.enabled,
                    two_pass_engine=self.cfg.asr.two_pass.engine,
                    second_pass_timeout_ms=self.cfg.asr.two_pass.timeout_ms,
                )
                processor = TranscriptPostprocessor(
                    hotwords,
                    fuzzy_threshold=self.cfg.postprocess.fuzzy_threshold,
                    suspicious_threshold=self.cfg.postprocess.suspicious_threshold,
                    fragment_min_chars=self.cfg.postprocess.fragment_min_chars,
                )
                asr = PostprocessingASRProvider(provider, processor)
                self._asr_cache[channel] = asr
        elif self.cfg.asr.provider.startswith("ws_"):
            token = os.environ.get("MH_ASR_TOKEN", "")
            headers = {"Authorization": f"Bearer {token}"} if token else {}
            asr = JsonWebSocketASRProvider(
                self.cfg.asr.websocket_url,
                language=self.cfg.asr.language,
                hotwords=hotwords,
                headers=headers,
                reconnect_attempts=self.cfg.asr.reconnect_attempts,
                heartbeat_seconds=self.cfg.asr.heartbeat_seconds,
            )
            asr = PostprocessingASRProvider(asr, TranscriptPostprocessor(
                hotwords,
                fuzzy_threshold=self.cfg.postprocess.fuzzy_threshold,
                suspicious_threshold=self.cfg.postprocess.suspicious_threshold,
                fragment_min_chars=self.cfg.postprocess.fragment_min_chars,
            ))
        else:
            raise ValueError(f"未知 ASR provider: {self.cfg.asr.provider}")
        detector = RuleQuestionDetector(ChannelSpeakerGate(question_channel=question_channel))
        return RealtimePipeline(
            vad, asr, detector, self.answer_service, self.bus,
            qa_logger=self.qa_logger,
            transcript_logger=self.transcript_logger,
        )

    async def start(
        self,
        mode: str = "loopback",
        device=None,
        session_id: str = "default",
        record: bool = False,
    ) -> dict[str, object]:
        if self.tasks:
            if record and self._recorder is None:
                self._begin_recording()
                await self.bus.publish("ui", {"type": "status", "payload": self.status()})
            return {"ok": True, **self.status()}
        if mode not in {"loopback", "mic", "mic_question", "both"}:
            raise ValueError("mode 必须是 loopback、mic、mic_question 或 both")
        self.cfg.assert_cloud_allowed()
        self.state = "starting"
        self.mode = mode
        self.last_error = ""
        self.last_audio_stats = []
        self.last_recordings = []
        self.session_id = str(session_id or "default")
        self.started_at = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
        try:
            if mode in {"loopback", "both"}:
                if os.name != "nt":
                    raise RuntimeError("系统环回在非 Windows 上请改选 monitor/虚拟声卡输入")
                self.sources.append(WindowsLoopbackAudioSource(
                    device_index=int(device) if device not in {None, ""} else None,
                    queue_frames=self.cfg.audio.ring_frames,
                    agc_enabled=self.cfg.audio.loopback_agc_enabled,
                    target_rms_dbfs=self.cfg.audio.target_rms_dbfs,
                    limiter_dbfs=self.cfg.audio.limiter_dbfs,
                    max_gain_db=self.cfg.audio.max_gain_db,
                ))
            if mode in {"mic", "mic_question", "both"}:
                self.sources.append(PortAudioInputSource(
                    Channel.MIC,
                    device=device if mode in {"mic", "mic_question"} and device not in {None, ""} else None,
                    frame_ms=self.cfg.audio.frame_ms,
                    queue_frames=self.cfg.audio.ring_frames,
                    agc_enabled=self.cfg.audio.mic_agc_enabled,
                    target_rms_dbfs=self.cfg.audio.target_rms_dbfs,
                    limiter_dbfs=self.cfg.audio.limiter_dbfs,
                    max_gain_db=self.cfg.audio.max_gain_db,
                ))
            question_channel = Channel.MIC if mode == "mic_question" else Channel.LOOPBACK
            pipelines = [self._pipeline(source, question_channel) for source in self.sources]
            await self.bus.publish("ui", {"type": "status", "payload": self.status()})
            for pipeline in pipelines:
                warm = getattr(pipeline.asr, "_ensure_models", None)
                if warm:
                    await warm()
            self.tasks = [
                asyncio.create_task(
                    pipeline.run(_RecordingTap(source, self), session_id),
                    name=f"capture:{index}",
                )
                for index, (pipeline, source) in enumerate(zip(pipelines, self.sources))
            ]
            self.state = "capturing"
            if record:
                self._begin_recording()
            await self.bus.publish("ui", {"type": "status", "payload": self.status()})
            for task in self.tasks:
                task.add_done_callback(self._task_done)
            return {"ok": True, **self.status()}
        except Exception as exc:
            self.state = "error"
            self.last_error = str(exc)
            await self.stop()
            return {"ok": False, **self.status(), "error": str(exc)}

    def _begin_recording(self) -> dict:
        if self._recorder is not None:
            return {"ok": True, **self.status()}
        if not self.tasks or self.state not in {"capturing", "starting"}:
            return {"ok": False, "error": "请先开始采集，再开始录音", **self.status()}
        self._recorder = PcmWavRecorder(
            self.recordings_dir,
            session_id=self.session_id,
            sample_rate=16_000,
        )
        return {"ok": True, **self.status()}

    async def start_recording(self) -> dict:
        if self._recorder is None:
            if self.state != "capturing" or not self.tasks:
                return {"ok": False, "error": "请先开始采集，再开始录音", **self.status()}
            result = self._begin_recording()
            await self.bus.publish("ui", {"type": "status", "payload": self.status()})
            return result
        return {"ok": True, **self.status()}

    def _end_recording(self) -> list[dict]:
        recorder, self._recorder = self._recorder, None
        if recorder is None:
            return []
        try:
            self.last_recordings = recorder.close()
        except Exception as exc:
            log.warning("recording_close_failed error=%s", type(exc).__name__)
        return list(self.last_recordings)

    async def stop_recording(self) -> dict:
        files = self._end_recording()
        if self.state == "capturing":
            try:
                await self.bus.publish("ui", {"type": "status", "payload": self.status()})
            except Exception:
                pass
        return {"ok": True, "recordings": files, **self.status()}

    def _task_done(self, task: asyncio.Task) -> None:
        if task.cancelled():
            return
        error = task.exception()
        if error:
            self.state = "error"
            self.last_error = str(error)
            asyncio.create_task(self.bus.publish("ui", {"type": "status", "payload": self.status()}))

    async def stop(self) -> dict[str, object]:
        tasks, self.tasks = self.tasks, []
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._end_recording()
        sources, self.sources = self.sources, []
        self.last_audio_stats = [
            read_stats()
            for source in sources
            if (read_stats := getattr(source, "stats", None))
        ]
        for source in sources:
            close = getattr(source, "close", None)
            if close:
                await close()
        if self.state != "error":
            self.state = "stopped"
        self.mode = ""
        await self.bus.publish("ui", {"type": "status", "payload": self.status()})
        return {"ok": True, **self.status()}
