# -*- coding: utf-8 -*-
"""实时回答「我的知识库」存储、导入、匹配与提示词注入测试。"""
import json
import os
import tempfile
import unittest
from pathlib import Path

import httpx

from engine.realtime.api.app import create_app
from engine.realtime.focus_kb import FocusKnowledgeStore, split_import_text
from engine.realtime.llm.service import RealtimeAnswerService
from engine.realtime.rag.context import ConversationContext, PromptContextManager

ROOT = Path(__file__).resolve().parents[1]


class TestFocusKnowledgeStore(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "focus_kb.json"
        self.store = FocusKnowledgeStore(self.path)

    def tearDown(self):
        self.tmp.cleanup()

    def test_crud_persists_to_local_json(self):
        first = self.store.add_entry(
            title="RK3588 部署",
            focus="INT8 量化、RKNN、板端帧率",
            content="先在 PyTorch 训练，导出 ONNX 后做 INT8 校准，再转 RKNN 上板。",
        )
        self.assertTrue(first["id"])
        self.assertEqual(self.store.count(), 1)
        second = self.store.add_entry(title="", focus="", content="模型选型优先保证实时性。\n其次看精度。")
        self.assertEqual(second["title"], "模型选型优先保证实时性。")

        updated = self.store.update_entry(
            first["id"], title="RK3588 + RKNN 部署", focus="INT8 校准", content="更新后的内容",
        )
        self.assertEqual(updated["title"], "RK3588 + RKNN 部署")
        self.assertEqual(updated["focus"], "INT8 校准")

        reloaded = FocusKnowledgeStore(self.path)
        entries = reloaded.list_entries()
        self.assertEqual(len(entries), 2)
        self.assertEqual(entries[1]["title"], "RK3588 + RKNN 部署")

        reloaded.delete_entry(first["id"])
        self.assertEqual(reloaded.count(), 1)
        with self.assertRaises(KeyError):
            reloaded.delete_entry(first["id"])
        with self.assertRaises(KeyError):
            reloaded.update_entry("missing", title="x")

    def test_validation_rejects_empty_content(self):
        with self.assertRaises(ValueError):
            self.store.add_entry(title="空", content="   ")
        entry = self.store.add_entry(title="标题", content="正文")
        with self.assertRaises(ValueError):
            self.store.update_entry(entry["id"], content="  ")

    def test_import_splits_markdown_headings_and_blank_blocks(self):
        markdown = (
            "# RK3588 部署\n先在 PC 上导出 ONNX，再做 INT8 校准。\n\n"
            "## 模型选型\n选 YOLOv8s 主要是为了板端实时性。\n"
        )
        added = self.store.import_content("笔记.md", markdown, focus="面试重点")
        self.assertEqual(len(added), 2)
        titles = {item["title"] for item in added}
        self.assertEqual(titles, {"RK3588 部署", "模型选型"})
        self.assertTrue(all(item["focus"] == "面试重点" for item in added))

        blocks = split_import_text("points.txt", "第一条要点\n补充说明\n\n第二条要点\n补充说明")
        self.assertEqual(len(blocks), 2)
        self.assertEqual(blocks[0][0], "第一条要点")

        single = split_import_text("我的笔记.txt", "只有一段内容，没有标题也没有空行。")
        self.assertEqual(single, [("我的笔记", "只有一段内容，没有标题也没有空行。")])

    def test_import_rejects_empty_or_too_many(self):
        with self.assertRaises(ValueError):
            self.store.import_content("empty.txt", "   ")
        # 预置接近上限的条目数，验证超出上限时整体拒绝。
        self.store._write_unlocked([
            {"id": f"id{i}", "title": "t", "focus": "", "content": "c", "created_at": "", "updated_at": ""}
            for i in range(499)
        ])
        with self.assertRaises(ValueError):
            self.store.import_content("a.md", "# A\naaa\n# B\nbbb")

    def test_match_selects_focus_entry_by_question_and_recent_context(self):
        self.store.add_entry(
            title="RK3588 部署",
            focus="INT8 量化、RKNN、板端帧率",
            content="在 RK3588 上做 INT8 校准，转 RKNN，板端帧率十几到二十帧。",
        )
        self.store.add_entry(
            title="模型选型",
            focus="YOLOv8s、实时性",
            content="选 YOLOv8s 是因为板端算力有限，要保证实时性。",
        )
        self.store.add_entry(
            title="离职原因",
            focus="职业方向",
            content="想往视觉算法和边缘部署方向走得更深。",
        )
        matches = self.store.match("板子部署的时候量化精度怎么保证？")
        self.assertTrue(matches)
        self.assertEqual(matches[0]["title"], "RK3588 部署")
        self.assertEqual(self.store.match("为什么选这个模型？")[0]["title"], "模型选型")
        self.assertEqual(self.store.match("今天天气怎么样")[0] if self.store.match("今天天气怎么样") else None, None)
        # 指代性追问：问题本身没提项目，用最近上下文命中。
        contextual = self.store.match("这个方案效果怎么样", "刚才说到 RK3588 部署 INT8 量化和 RKNN")
        self.assertTrue(contextual)
        self.assertEqual(contextual[0]["title"], "RK3588 部署")


class _EmptyRetriever:
    async def retrieve(self, *_args, **_kwargs):
        return []


class _CapturingLLM:
    def __init__(self):
        self.messages = None

    async def stream(self, messages, cancel=None):
        self.messages = messages
        yield "回答"


class TestFocusKnowledgePrompt(unittest.IsolatedAsyncioTestCase):
    async def test_prompt_context_includes_focus_section_and_budget_trims_it_last(self):
        manager = PromptContextManager(ROOT / "prompts" / "answer_system.md")
        entries = [{"title": "RK3588 部署", "focus": "INT8 量化", "content": "先 ONNX 再 RKNN。"}]
        messages = manager.build("部署怎么做", [], budget_tokens=1400, focus_entries=entries)
        content = messages[1]["content"]
        self.assertIn("【我的知识库 · 用户侧重点", content)
        self.assertIn("RK3588 部署", content)
        self.assertIn("侧重点：INT8 量化", content)
        self.assertIn("先 ONNX 再 RKNN", content)
        self.assertLess(content.index("【我的知识库"), content.index("【参考资料】"))
        self.assertLess(content.index("【我的知识库"), content.index("【当前问题】"))

    async def test_service_matches_focus_kb_and_reports_it_in_sources(self):
        with tempfile.TemporaryDirectory() as directory:
            store = FocusKnowledgeStore(Path(directory) / "focus_kb.json")
            store.add_entry(
                title="RK3588 部署",
                focus="INT8 量化、RKNN、板端帧率",
                content="导出 ONNX 后做 INT8 校准，再转 RKNN 推理。",
            )
            llm = _CapturingLLM()
            service = RealtimeAnswerService(
                _EmptyRetriever(), llm, ROOT / "prompts" / "answer_system.md",
                focus_kb=store,
            )
            events = [event async for event in service.stream_answer("板子部署量化怎么做的？")]
            meta = next(event for event in events if event.event == "meta")
            self.assertIn("RK3588 部署", meta.data["focus_knowledge"])
            self.assertTrue(any(source["source"] == "我的知识库" for source in meta.data["sources"]))
            self.assertFalse(meta.data["low_confidence"])
            user_prompt = llm.messages[1]["content"]
            self.assertIn("【我的知识库 · 用户侧重点", user_prompt)
            self.assertIn("RK3588 部署", user_prompt)
            self.assertIn("侧重点：INT8 量化、RKNN、板端帧率", user_prompt)

    async def test_service_keeps_focus_out_for_unrelated_question(self):
        with tempfile.TemporaryDirectory() as directory:
            store = FocusKnowledgeStore(Path(directory) / "focus_kb.json")
            store.add_entry(title="RK3588 部署", focus="INT8 量化", content="转 RKNN 上板。")
            llm = _CapturingLLM()
            service = RealtimeAnswerService(
                _EmptyRetriever(), llm, ROOT / "prompts" / "answer_system.md",
                focus_kb=store,
            )
            events = [event async for event in service.stream_answer("Kafka 如何保证消息可靠性？")]
            meta = next(event for event in events if event.event == "meta")
            self.assertEqual(meta.data["focus_knowledge"], [])
            self.assertNotIn("【我的知识库", llm.messages[1]["content"])
            self.assertTrue(meta.data["low_confidence"])


class TestFocusKnowledgeApi(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = FocusKnowledgeStore(Path(self.tmp.name) / "focus_kb.json")

    async def asyncTearDown(self):
        self.tmp.cleanup()

    async def test_focus_kb_crud_import_and_status(self):
        app = create_app(mock=True, focus_kb=self.store)
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            empty = await client.get("/api/focus-kb")
            self.assertEqual(empty.status_code, 200)
            self.assertEqual(empty.json()["count"], 0)

            created = await client.post("/api/focus-kb", json={
                "title": "RK3588 部署",
                "focus": "INT8 量化、RKNN",
                "content": "导出 ONNX 后做 INT8 校准，再转 RKNN。",
            })
            self.assertEqual(created.status_code, 200)
            entry_id = created.json()["entry"]["id"]
            self.assertEqual(created.json()["count"], 1)

            status = await client.get("/api/status")
            self.assertEqual(status.json()["focus_kb_entries"], 1)

            updated = await client.put(f"/api/focus-kb/{entry_id}", json={
                "title": "RK3588 + RKNN",
                "focus": "INT8 校准",
                "content": "更新后的内容",
            })
            self.assertEqual(updated.status_code, 200)
            self.assertEqual(updated.json()["entry"]["title"], "RK3588 + RKNN")

            imported = await client.post("/api/focus-kb/import", json={
                "filename": "points.md",
                "focus": "",
                "content": "# 模型选型\n选 YOLOv8s 保证实时性。\n\n# 项目周期\n前后大概四个多月。",
            })
            self.assertEqual(imported.status_code, 200)
            self.assertEqual(imported.json()["added"], 2)
            self.assertEqual(imported.json()["count"], 3)

            invalid = await client.post("/api/focus-kb", json={"title": "x", "focus": "", "content": "   "})
            self.assertEqual(invalid.status_code, 400)
            missing = await client.delete("/api/focus-kb/not-exist")
            self.assertEqual(missing.status_code, 404)

            deleted = await client.delete(f"/api/focus-kb/{entry_id}")
            self.assertEqual(deleted.status_code, 200)
            self.assertEqual(deleted.json()["count"], 2)

            listed = await client.get("/api/focus-kb")
            titles = {item["title"] for item in listed.json()["entries"]}
            self.assertEqual(titles, {"模型选型", "项目周期"})


if __name__ == "__main__":
    unittest.main()
