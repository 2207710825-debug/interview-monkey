# -*- coding: utf-8 -*-
"""实时回答「我的知识库」存储、导入、匹配与提示词注入测试。"""
import base64
import io
import json
import os
import tempfile
import zipfile
import unittest
from pathlib import Path

import httpx

from engine.realtime.api.app import create_app
from engine.realtime.focus_kb import (
    FocusKnowledgeStore,
    extract_document_text,
    split_document_text,
    split_import_text,
    strip_contact_info,
)
from engine.realtime.llm.service import RealtimeAnswerService
from engine.realtime.rag.context import ConversationContext, PromptContextManager

ROOT = Path(__file__).resolve().parents[1]


def _tiny_pdf(text="Hello PDF Import"):
    nl = chr(10)
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode("latin-1")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>" + nl.encode() + b"stream" + nl.encode() + stream + nl.encode() + b"endstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(("%PDF-1.4" + nl).encode())
    offsets = [0]
    for index, obj in enumerate(objects, 1):
        offsets.append(len(out))
        out += (f"{index} 0 obj" + nl).encode() + obj + (nl + "endobj" + nl).encode()
    xref = len(out)
    out += ("xref" + nl + f"0 {len(objects) + 1}" + nl).encode()
    out += ("0000000000 65535 f " + nl).encode()
    for offset in offsets[1:]:
        out += (f"{offset:010d} 00000 n " + nl).encode()
    out += ("trailer" + nl + f"<< /Size {len(objects) + 1} /Root 1 0 R >>" + nl + "startxref" + nl + str(xref) + nl + "%%EOF" + nl).encode()
    return bytes(out)


def _tiny_docx(paragraphs):
    body = "".join(
        "<w:p><w:r><w:t>" + line.replace("&", "&amp;").replace("<", "&lt;") + "</w:t></w:r></w:p>"
        for line in paragraphs
    )
    xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body>" + body + "</w:body></w:document>"
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("word/document.xml", xml)
    return buffer.getvalue()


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


class TestDocumentImport(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = FocusKnowledgeStore(Path(self.tmp.name) / "focus_kb.json")

    def tearDown(self):
        self.tmp.cleanup()

    def test_strip_contact_info_keeps_other_content(self):
        lines = [
            "姓 名：张三  出 生 年 月：1999.10.15",
            "籍 贯：甘肃临夏  年 龄：27 岁",
            "电 话：13800138000  政治面貌：共青团员",
            "邮 箱：test@example.com  求职意向：深度学习算法工程师",
            "▌ 项目经历",
            "负责 YOLOv8 检测与 RKNN 部署。",
        ]
        cleaned = strip_contact_info(chr(10).join(lines))
        for sensitive in ("张三", "13800138000", "test@example.com", "1999.10.15", "27", "甘肃临夏", "共青团员"):
            self.assertNotIn(sensitive, cleaned)
        self.assertIn("求职意向：深度学习算法工程师", cleaned)
        self.assertIn("负责 YOLOv8 检测与 RKNN 部署", cleaned)

    def test_extract_pdf_docx_and_txt(self):
        self.assertIn("Hello PDF Import", extract_document_text("a.pdf", _tiny_pdf()))
        docx = _tiny_docx(["▌ 专业技能", "熟悉 YOLOv8 与 RKNN INT8 量化。"])
        self.assertIn("熟悉 YOLOv8 与 RKNN INT8 量化", extract_document_text("a.docx", docx))
        self.assertEqual(extract_document_text("a.txt", "你好，世界".encode("utf-8")), "你好,世界")
        with self.assertRaises(ValueError):
            extract_document_text("a.exe", b"bin")
        with self.assertRaises(ValueError):
            extract_document_text("a.pdf", b"not a pdf")

    def test_split_document_text_uses_numbered_and_project_headings(self):
        text = chr(10).join([
            "开头说明",
            "一、自我介绍",
            "姓名电话已删除的自我介绍正文。",
            "📌 项目1：扫地机器人多任务视觉感知系统",
            "为什么选 YOLOv8s：面向 RK3566 端侧算力。",
            "扫地机器人项目 ｜ 算法负责人",
            "负责检测、分割和 RKNN 部署。",
            "二、通用技术",
            "CIoU 与 SIoU 的区别。",
        ])
        sections = split_document_text("辅导.pdf", text)
        titles = [title for title, _body in sections]
        self.assertEqual(len(sections), 5)
        self.assertEqual(titles[1], "一、自我介绍")
        self.assertIn("项目1", titles[2])
        self.assertIn("算法负责人", titles[3])
        self.assertEqual(titles[4], "二、通用技术")

    def test_import_file_pdf_docx_txt_strips_contacts_and_persists(self):
        pdf_entry = self.store.import_file("notes.pdf", _tiny_pdf())
        self.assertEqual(len(pdf_entry), 1)
        self.assertIn("Hello PDF Import", pdf_entry[0]["content"])
        self.assertEqual(pdf_entry[0]["title"], "notes")

        docx_bytes = _tiny_docx([
            "▌ 教育背景", "电话：13800138000 邮箱：a@b.com", "硕士 机械工程",
            "▌ 技能", "熟悉 TensorRT 与 ONNX Runtime。",
        ])
        added = self.store.import_file("简历.docx", docx_bytes)
        self.assertEqual(len(added), 2)
        all_text = chr(10).join(item["content"] for item in added)
        self.assertNotIn("13800138000", all_text)
        self.assertNotIn("a@b.com", all_text)
        self.assertIn("TensorRT", all_text)

        txt = chr(10).join([
            "姓名：李四", "电话：13900139000", "第一段知识要点。", "", "第二段知识要点。",
        ])
        added_txt = self.store.import_file("知识点.txt", txt.encode("utf-8"))
        self.assertEqual(len(added_txt), 2)
        self.assertNotIn("13900139000", chr(10).join(item["content"] for item in added_txt))
        self.assertEqual(self.store.count(), 5)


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


    async def test_import_file_endpoint_supports_base64_upload(self):
        app = create_app(mock=True, focus_kb=self.store)
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            content = chr(10).join([
                "# 项目一", "负责 RKNN 部署。", "", "# 项目二", "负责线结构光测量。",
            ])
            payload = base64.b64encode(content.encode("utf-8")).decode("ascii")
            imported = await client.post("/api/focus-kb/import-file", json={
                "filename": "资料.md", "focus": "", "data_base64": payload,
            })
            self.assertEqual(imported.status_code, 200)
            body = imported.json()
            self.assertEqual(body["added"], 2)
            self.assertEqual(body["count"], 2)
            titles = {item["title"] for item in body["entries"]}
            self.assertEqual(titles, {"项目一", "项目二"})

            bad = await client.post("/api/focus-kb/import-file", json={
                "filename": "a.pdf", "focus": "", "data_base64": "not-valid-base64***",
            })
            self.assertIn(bad.status_code, (400, 422))
            bad_type = await client.post("/api/focus-kb/import-file", json={
                "filename": "a.exe", "focus": "", "data_base64": payload,
            })
            self.assertEqual(bad_type.status_code, 400)


if __name__ == "__main__":
    unittest.main()
