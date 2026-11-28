"""固定样本的备团 P1 验收。文件解析、SQLite 与 SSE 走真实链路，模型输出可控。"""

from __future__ import annotations

import json
import re
from pathlib import Path

from app.core import candidates, config, memory_points, npc_chat, prepare_source, tasks
from app.core.ingest import parse_docx, parse_pdf
from app.core.ingest.parsers import _pdf_page_text
from app.core.llm import ChatResult, LlmStreamEvent
from app.core.rag import store
from scripts.module_check import write_prepare_eval_sample


PROFILE = "P1验收"
MODULE = "风灯村"
SECRET = "Veylan hides the seal below the bridge."
GUARD = "守卫伊芙（Eve）负责点亮北门的灯。"


class FixtureModel:
    def __init__(self):
        self.candidate_inputs: list[str] = []
        self.assembly_inputs: list[str] = []
        self.talk_inputs: list[str] = []

    async def detect_reasoning(self) -> bool:
        return False

    async def chat(self, messages, **_kwargs):
        prompt = messages[0]["content"]
        if prompt.startswith("# 模组 NPC 候选提取"):
            self.candidate_inputs.append(prompt)
            rows = []
            for match in re.finditer(r"^\[(S\d+) \| [^\n]+\]\n(.*?)(?=^\[|\Z)", prompt, re.M | re.S):
                source_id, text = match.groups()
                for name, aliases, quote in (
                    ("维兰", ["Veylan"], "维兰（Veylan）"),
                    ("维兰", ["暮钟伯爵"], "维兰又名暮钟伯爵"),
                    ("Veylan", [], SECRET),
                    ("伊芙", ["Eve", "维兰"], GUARD),
                ):
                    if quote in text:
                        rows.append({"name": name, "summary": "原文人物", "aliases": aliases,
                                     "sourceId": source_id, "sourceQuote": quote})
            rows.append({"name": "假候选", "summary": "幻觉", "sourceId": "S1", "sourceQuote": "假候选"})
            value = rows
        elif prompt.startswith("请独立核验角色记忆点"):
            claims = json.loads(prompt.split("待核验 JSON\n", 1)[1])
            value = [claim["id"] for claim in claims if claim["claim"] != "灯是蓝色的"]
        elif "目标角色：伊芙" in prompt:
            assert GUARD in prompt and SECRET not in prompt and "红印戒" not in prompt
            value = [
                {"text": "负责点亮北门的灯", "sourceQuote": GUARD},
                {"text": "知道红印戒的位置", "sourceQuote": SECRET},
                {"text": "灯是蓝色的", "sourceQuote": GUARD},
                {"text": "引用伪造编号", "sourceId": "E999", "sourceQuote": GUARD},
            ]
        elif "目标角色：维兰" in prompt:
            assert SECRET in prompt and GUARD not in prompt
            value = [{"text": "把印戒藏在桥下", "sourceQuote": SECRET}]
        else:
            self.assembly_inputs.append(prompt)
            assert "负责点亮北门的灯" in prompt and GUARD in prompt
            assert SECRET not in prompt and "红印戒" not in prompt and "灯是蓝色的" not in prompt
            value = {"name": "伊芙", "description": "驻守北门并点亮灯火。"}
        return ChatResult(json.dumps(value, ensure_ascii=False), "stop", None, "fixture")

    async def chat_stream(self, messages, **_kwargs):
        self.talk_inputs.append(messages[0]["content"])
        assert "负责点亮北门的灯" in self.talk_inputs[-1]
        assert SECRET not in self.talk_inputs[-1] and "灯是蓝色的" not in self.talk_inputs[-1]
        yield LlmStreamEvent.token(1, "我负责点灯。")
        yield LlmStreamEvent.done(2)


def _done(client, path, body):
    created = client.post(path, json=body)
    assert created.status_code == 200, created.text
    events = client.get(f"/api/tasks/{created.json()['taskId']}/events").text
    assert "event: done" in events and "event: error" not in events, events
    return json.loads([line[6:] for line in events.splitlines() if line.startswith("data: ")][-1])["result"]


def test_complete_prepare_pipeline_and_revision_gate(client, data_dir: Path, monkeypatch):
    sources = write_prepare_eval_sample(data_dir / "fixed")
    truth = json.loads((sources.parent / "验收真值.json").read_text(encoding="utf-8"))
    appendix = truth["appendixEvidence"]["quote"]
    assert (sources / truth["appendixEvidence"]["file"]).read_text(encoding="utf-8").index(appendix) > 100_000
    pdf = next(sources.glob("*.pdf"))
    docx = next(sources.glob("*.docx"))
    assert parse_pdf(pdf).detail["pdf_page_spans"][0][0] == 1
    assert parse_docx(docx).text.startswith("## 出场人物\n")

    config.create_profile(PROFILE)
    config.set_active_profile(PROFILE)
    config.patch_config(config.AppConfigPatch(memoryPointsEnabled=True))
    model = FixtureModel()
    monkeypatch.setattr(tasks, "_MANAGER", tasks.TaskManager(chat_client_factory=lambda *_: model))
    monkeypatch.setattr(store, "embed_documents", lambda texts: [[0.0] * 512 for _ in texts])
    monkeypatch.setattr(npc_chat, "retrieve_regular", lambda *_: ("", []))
    monkeypatch.setattr(npc_chat, "retrieve", lambda *_args, **_kwargs: (_ for _ in ()).throw(
        AssertionError("普通 NPC 不应查模组全文")))

    assert _done(client, "/api/tasks", {"kind": "module_ingest", "params": {
        "filePaths": [str(sources)], "moduleName": MODULE,
    }})["ingested"] == 3
    extracted = _done(client, "/api/modules/candidates/extract", {"moduleName": MODULE})
    assert extracted["itemCount"] == 2 and not extracted["truncated"]
    assert len(model.candidate_inputs) > 1 and any(appendix in prompt for prompt in model.candidate_inputs)
    assert all(len(prompt) < prepare_source.BATCH_CHARS + 1500 for prompt in model.candidate_inputs)

    state = client.get("/api/modules/candidates").json()["state"]
    by_name = {item["name"]: item for item in state["items"] if not item["pinned"]}
    assert {name: set(item["aliases"]) for name, item in by_name.items()} == {
        name: set(aliases) for name, aliases in truth["expectedNpcAliases"].items()
    }
    assert by_name["维兰"]["source"]["file"] == truth["appendixEvidence"]["file"]
    assert by_name["伊芙"]["sourceQuote"] == GUARD
    chosen = [by_name[name]["id"] for name in ("伊芙", "维兰")]
    assert client.put("/api/modules/candidates", json={
        "removedIds": [], "selectedIds": chosen, "confirmed": True,
    }).status_code == 200
    generated = _done(client, "/api/modules/memory-points/generate", {"moduleName": MODULE})
    assert generated["itemCount"] == 2 and generated["discardedCount"] == 3
    points = client.get("/api/modules/memory-points").json()["state"]["items"]
    guard_point, = points[0]["points"]
    villain_point, = points[1]["points"]
    assert guard_point["sourceQuote"] == GUARD
    assert guard_point["source"] == {"file": docx.name, "section": "出场人物", "paragraph": 2}
    assert villain_point["sourceQuote"] == SECRET
    assert villain_point["source"]["file"] == pdf.name and villain_point["source"]["page"] == 1

    assert client.put("/api/modules/memory-points", json={"confirmed": True}).status_code == 200
    assembled = _done(client, "/api/npc/assemble-generate", {"characterId": chosen[0]})
    assert assembled["pointCount"] == 1 and len(model.assembly_inputs) == 1
    npc_id = assembled["npcId"]
    assert client.get("/api/npc/roster").json()["state"]["items"][0]["points"] == [guard_point]
    for mode in ("normal", "prophecy", "soup"):
        _done(client, "/api/npc/chat", {"npcId": npc_id, "mode": mode, "query": "你负责什么？"})
    assert len(model.talk_inputs) == 3

    locked = candidates.read_state(PROFILE)
    original_memory = memory_points.read_state(PROFILE)
    assert locked["moduleRevision"] == original_memory["moduleRevision"]
    new_file = data_dir / "补遗.txt"
    new_file.write_text("伊芙白天也驻守北门。", encoding="utf-8")
    _done(client, "/api/tasks", {"kind": "module_ingest", "params": {
        "filePaths": [str(new_file)], "moduleName": MODULE,
    }})
    for path, body in (
        ("/api/modules/memory-points/generate", {"moduleName": MODULE}),
        ("/api/npc/assemble-generate", {"characterId": chosen[1]}),
    ):
        response = client.post(path, json=body)
        assert response.status_code == 409 and response.json()["errorCode"] == "MODULE_REVISION_CHANGED"
    assert candidates.read_state(PROFILE) == locked
    assert memory_points.read_state(PROFILE) == original_memory
    assert client.put("/api/modules/memory-points", json={"confirmed": True}).status_code == 409


def test_pdf_column_reading_order_and_fallback():
    layout = "Left heading                    Right heading\nLeft detail goes here           Right detail goes here"
    row_order = "Left heading\nRight heading\nLeft detail goes here\nRight detail goes here"

    class Page:
        def extract_text(self, **kwargs):
            return layout if kwargs else row_order

    assert _pdf_page_text(Page()) == "Left heading\nLeft detail goes here\n\nRight heading\nRight detail goes here"

    class RotatedPage:
        def extract_text(self, **kwargs):
            return layout if kwargs else row_order + "\nRotated source label"

    assert "Rotated source label" in _pdf_page_text(RotatedPage())


def test_character_evidence_filters_explicit_nonknowledge_and_checks_locations():
    passages = (
        prepare_source.Passage("S1", "伊芙不知道红印戒藏在北桥下。伊芙负责点灯。", "主卷.txt", 1),
        prepare_source.Passage("S2", "只有维兰知道伊芙的徽记藏在东塔。", "主卷.txt", 2),
        prepare_source.Passage("S3", "伊芙的秘密身份是王女。", "主卷.txt", 3, section="仅供主持人"),
        prepare_source.Passage("S4", "Veylan hides the seal from Eve.", "线索.pdf", 1, page=2),
    )
    traces, truncated = prepare_source.character_evidence(
        prepare_source.Snapshot("sample", passages), {"name": "伊芙", "aliases": ["Eve"]},
    )
    assert not truncated and [trace.text for trace in traces] == ["伊芙负责点灯。"]
    assert prepare_source.find_quote(traces, "负责点灯", "E1") == (traces[0], "负责点灯")
    assert prepare_source.find_quote(traces, "负责点灯", "S1") is None


def test_memory_evidence_resolves_short_name_only_in_the_local_scene():
    role = {"name": "洛兰·雪羽"}
    passages = tuple(
        prepare_source.Passage(f"S{index}", text, "测试模组.txt", index, section=section)
        for index, (section, text) in enumerate((
            ("渡口", "洛兰·雪羽守着渡口。"),
            ("渡口", "几天前，洛兰亲手关上了船闸。"),
            ("渡口", "洛兰·火羽悄悄更换了伪装。"),
            ("渡口", "洛兰知道巡逻队已进入旧船坞，但不知道是谁接应他们。"),
            ("渡口", "洛兰不知道密室的位置。"),
            ("渡口", "洛兰是一名铁匠。"),
            ("仅供主持人", "洛兰·雪羽的家族秘密。"),
        ), 1)
    )
    snapshot = prepare_source.Snapshot("sample", passages)
    sentences = tuple(prepare_source.character_sentences(snapshot, keep_known_clause=True))
    short = prepare_source.short_character_name(role, [role])
    evidence, limited = prepare_source.character_evidence(snapshot, role, sentences=sentences, short_name=short)
    assert short == "洛兰" and not limited
    assert [passage.paragraph for passage in evidence] == [1, 2, 4]
    assert evidence[2].text == "洛兰知道巡逻队已进入旧船坞"
    assert prepare_source.find_quote(evidence, "巡逻队已进入旧船坞", evidence[2].id)[0].paragraph == 4

    ambiguous = prepare_source.short_character_name(role, [role, {"name": "洛兰·火羽"}])
    assert ambiguous is None
    exact, _ = prepare_source.character_evidence(snapshot, role, sentences=sentences, short_name=ambiguous)
    assert [passage.paragraph for passage in exact] == [1]


def test_same_name_with_different_grounded_identity_stays_separate():
    statements = (
        "蓝港铁匠约翰修好了钟楼。",
        "北境将军约翰带队抵达渡口。",
        "约翰出现了。",
    )
    places = tuple(prepare_source.Passage(f"S{index}", line, "主卷.txt", index)
                   for index, line in enumerate(statements, 1))
    reports = [dict(name="约翰", identity=role, summary="出场", sourceId=place.id, sourceQuote=place.text)
               for role, place in zip(("蓝港铁匠", "北境将军", "虚构公爵"), places)]
    people = candidates.merge_candidates(candidates.parse_candidates(json.dumps(reports), places))
    assert [person["identity"] for person in people] == ["蓝港铁匠", "北境将军"]
    for index, person in enumerate(people):
        evidence, truncated = prepare_source.character_evidence(prepare_source.Snapshot("sample", places), person)
        assert not truncated and [passage.text for passage in evidence] == [statements[index]]


def test_pdf_wrapped_sentence_relinks_to_exact_extracted_text():
    wrapped = "伊\n芙负责点亮\n北门的灯。维兰知道印戒的位置。"
    snapshot = prepare_source.Snapshot("sample", (prepare_source.Passage("S1", wrapped, "线索.pdf", 1, 3),))
    evidence, _ = prepare_source.character_evidence(snapshot, {"name": "伊芙"})
    points, discarded = memory_points.parse_memory_points(
        '[{"text":"负责点灯","sourceQuote":"伊芙负责点亮北门的灯。","sourceId":"E1"}]', evidence,
    )
    assert discarded == 0
    assert points[0]["sourceQuote"] == "伊\n芙负责点亮\n北门的灯。"
    assert points[0]["source"]["page"] == 3 and all("印戒" not in passage.text for passage in evidence)
