import asyncio
import json

import httpx
import pytest

from hivemind.brain import Brain
from hivemind.war_room import WarRoom, WarRoomError, resolve_models

KEY_VARS = ["OPENROUTER_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY", "XAI_API_KEY", "ANTHROPIC_API_KEY"]


@pytest.fixture(autouse=True)
def clean_keys(monkeypatch):
    for var in KEY_VARS + ["HIVEMIND_OPENROUTER_MODELS"]:
        monkeypatch.delenv(var, raising=False)


@pytest.fixture
def brain(tmp_path):
    return Brain(tmp_path / "brain")


def run(coro):
    return asyncio.run(coro)


def test_demo_three_stage_pipeline(brain):
    brain.add("The team prefers free tools.", source="user", category="profile")
    room = WarRoom(brain)
    session = run(room.run("Which free tool should we use?", mode="demo", save_to_brain=True))

    assert session["demo"] is True
    assert "Demo Mode" in session["mode_label"]
    assert session["status"] == "completed"
    assert len(session["stage1_answers"]) == 3
    assert all(a["ok"] and a["answer"].startswith("[Demo]") for a in session["stage1_answers"])
    assert {a["label"] for a in session["stage1_answers"]} == {"Answer A", "Answer B", "Answer C"}
    assert len(session["stage2_critiques"]) == 3
    assert all(c["critic"].startswith("Reviewer") for c in session["stage2_critiques"])
    assert all(c["ranking"] for c in session["stage2_critiques"])
    synth = session["stage3_synthesis"]
    assert synth["verdict"].startswith("[Demo]")
    assert 0 <= synth["agreement_score"] <= 1
    assert synth["key_disagreements"]
    assert synth["saved_to_brain"]
    assert session["brain_context"], "brain context should be pulled in"

    decisions = (brain.data_dir / "decisions.md").read_text()
    assert "[Demo Mode]" in decisions and "war-room" in decisions

    saved = json.loads((brain.data_dir / "war_room" / f"{session['session_id']}.json").read_text())
    assert saved["session_id"] == session["session_id"]
    listing = room.list_sessions()
    assert listing[0]["session_id"] == session["session_id"]
    assert room.get_session(session["session_id"])["question"] == "Which free tool should we use?"


def test_auto_falls_back_to_demo_without_keys(brain):
    mode, specs, note = resolve_models("auto", None)
    assert mode == "demo" and note
    session = run(WarRoom(brain).run("Anything?", mode="openrouter"))
    assert session["demo"] is True
    assert "OPENROUTER_API_KEY" in session["note"]


def test_empty_question_rejected(brain):
    with pytest.raises(WarRoomError):
        run(WarRoom(brain).run("   ", mode="demo"))
    with pytest.raises(WarRoomError):
        run(WarRoom(brain).run("q", mode="bogus"))


def _stage(system):
    return 3 if "STAGE 3" in system else 2 if "STAGE 2" in system else 1


def _chat_reply(text):
    return httpx.Response(200, json={"choices": [{"message": {"content": text}}]})


def test_openrouter_parallel_and_anonymous(brain, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-openrouter-key-value")
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "openrouter.ai"
        assert request.headers["authorization"] == "Bearer test-openrouter-key-value"
        body = json.loads(request.content)
        system = body["messages"][0]["content"]
        prompt = body["messages"][1]["content"]
        stage = _stage(system)
        seen.append((stage, body["model"], prompt))
        if stage == 1:
            return _chat_reply(f"Stage one answer from {body['model']}")
        if stage == 2:
            # Anonymity: prompts must not reveal model names.
            assert "### Answer A" in prompt and "### Answer B" in prompt  # answers are labeled anonymously
            return _chat_reply("Both are fine.\nRANKING: Answer B > Answer A")
        return _chat_reply(json.dumps({
            "verdict": "Go with option B.",
            "agreement_score": 0.8,
            "key_disagreements": ["cost"],
            "next_steps": ["ship"],
        }))

    room = WarRoom(brain, transport=httpx.MockTransport(handler))
    session = run(room.run("A or B?", models=["openai/gpt-4o", "google/gemini-2.5-flash"], mode="auto"))
    assert session["mode"] == "openrouter" and session["demo"] is False
    assert session["status"] == "completed"
    assert sum(1 for s in seen if s[0] == 1) == 2
    assert sum(1 for s in seen if s[0] == 2) == 2
    assert session["stage3_synthesis"]["verdict"] == "Go with option B."
    assert session["stage3_synthesis"]["agreement_score"] == 0.8
    assert session["stage3_synthesis"]["ranking"][0]["label"] == "Answer B"
    assert session["stage3_synthesis"]["saved_to_brain"] is None


def test_direct_providers_auto_detected(brain, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test-openai-key-value")
    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-key-value")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-anthropic-key-value")
    hosts = set()

    def handler(request: httpx.Request) -> httpx.Response:
        hosts.add(request.url.host)
        body = json.loads(request.content)
        if request.url.host == "generativelanguage.googleapis.com":
            assert request.headers["x-goog-api-key"] == "test-gemini-key-value"
            system = body["systemInstruction"]["parts"][0]["text"]
            stage = _stage(system)
            text = {1: "gemini answer", 2: "RANKING: Answer A > Answer B > Answer C"}.get(stage)
            if stage == 3:
                text = '{"verdict": "gemini verdict", "agreement_score": 0.6, "key_disagreements": []}'
            return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": text}]}}]})
        if request.url.host == "api.anthropic.com":
            assert request.headers["x-api-key"] == "test-anthropic-key-value"
            stage = _stage(body["system"])
            text = {1: "claude answer", 2: "RANKING: Answer A > Answer B > Answer C", 3: "plain text verdict"}[stage]
            return httpx.Response(200, json={"content": [{"type": "text", "text": text}]})
        assert request.url.host == "api.openai.com"
        stage = _stage(body["messages"][0]["content"])
        return _chat_reply({1: "openai answer", 2: "RANKING: Answer A > Answer B > Answer C", 3: "x"}[stage])

    session = run(WarRoom(brain, transport=httpx.MockTransport(handler)).run("Pick one", mode="direct"))
    assert session["mode"] == "direct"
    assert hosts == {"api.openai.com", "generativelanguage.googleapis.com", "api.anthropic.com"}
    assert len(session["stage1_answers"]) == 3
    assert all(a["ok"] for a in session["stage1_answers"])
    assert session["status"] == "completed"


def test_one_model_failure_is_survivable(brain, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-openrouter-key-value")

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        stage = _stage(body["messages"][0]["content"])
        if body["model"] == "bad/model" and stage == 1:
            return httpx.Response(500, text="upstream exploded test-openrouter-key-value")
        if stage == 1:
            return _chat_reply("good answer")
        if stage == 2:
            return _chat_reply("RANKING: Answer A > Answer B")
        return _chat_reply('{"verdict": "final", "agreement_score": 0.9}')

    session = run(WarRoom(brain, transport=httpx.MockTransport(handler)).run(
        "Q?", models=["bad/model", "good/one", "good/two"], mode="openrouter"))
    failed = [a for a in session["stage1_answers"] if not a["ok"]]
    assert len(failed) == 1
    assert "HTTP 500" in failed[0]["error"]
    assert "test-openrouter-key-value" not in failed[0]["error"]
    assert len(session["stage2_critiques"]) == 2
    assert session["status"] == "completed"
    assert session["stage3_synthesis"]["verdict"] == "final"


def test_all_models_fail(brain, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-openrouter-key-value")

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("network down")

    session = run(WarRoom(brain, transport=httpx.MockTransport(handler)).run("Q?", mode="openrouter"))
    assert session["status"] == "failed"
    assert session["stage3_synthesis"] is None


def test_synthesis_failure_falls_back_to_top_answer(brain, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-openrouter-key-value")

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        stage = _stage(body["messages"][0]["content"])
        if stage == 3:
            return httpx.Response(429, text="rate limited")
        if stage == 2:
            return _chat_reply("RANKING: Answer B > Answer A")
        return _chat_reply("answer from " + body["model"])

    session = run(WarRoom(brain, transport=httpx.MockTransport(handler)).run(
        "Q?", models=["m/one", "m/two"], mode="openrouter"))
    assert session["status"] == "partial"
    assert session["stage3_synthesis"]["verdict"] == "answer from m/two"


@pytest.mark.parametrize("response, hint", [
    (httpx.Response(401, text="private details"), "credentials"),
    (httpx.Response(429, text="private details"), "quota"),
    (httpx.Response(503, text="private details"), "Try later"),
    (httpx.Response(302), "HTTP 302"),
    (httpx.Response(200, text="<html>private details"), "invalid"),
    (httpx.Response(200, json={"error": "private details"}), "invalid"),
    (httpx.Response(200, json={"choices": []}), "invalid"),
    (_chat_reply(" "), "empty"),
    (httpx.ReadTimeout("private details"), "timed out"),
    (httpx.ConnectError("private details"), "reach"),
])
def test_safe_failure(brain, monkeypatch, response, hint):
    monkeypatch.setenv("XAI_API_KEY", "test")
    def handler(request):
        if isinstance(response, Exception):
            raise response
        return response

    room = WarRoom(brain, transport=httpx.MockTransport(handler))
    session = run(room.run("question"))
    assert session["status"] == "failed"
    assert hint in session["stage1_answers"][0]["error"]
    assert "private details" not in json.dumps(room.get_session(session["session_id"]))


def test_invalid_synthesis_fields(brain, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    monkeypatch.setenv("HIVEMIND_REQUEST_TIMEOUT", "nan")
    monkeypatch.setenv("HIVEMIND_MAX_TOKENS", "bad")
    def handler(request):
        return _chat_reply(json.dumps({"verdict": "Yes", "agreement_score": "nan",
                                       "next_steps": "invalid", "key_disagreements": None}))
    room = WarRoom(brain, transport=httpx.MockTransport(handler))
    assert room.timeout == 90 and room.max_tokens == 1500
    result = run(room.run("question"))["stage3_synthesis"]
    assert result["verdict"] == "Yes" and result["agreement_score"] == 1
    assert result["next_steps"] == result["key_disagreements"] == []


@pytest.mark.parametrize("code, retry, delays", [
    (429, "1", [1, 1]), (503, None, [.25, .5]), (500, "bad", [.25, .5]),
    (429, "300", []), (401, None, []),
])
def test_retry_bounds(code, retry, delays, monkeypatch):
    from hivemind import war_room
    from hivemind.war_room import _post_json
    monkeypatch.setattr(war_room.random, "uniform", lambda low, high: 0.0)
    waits = []
    calls = []
    async def pause(seconds):
        waits.append(seconds)
    monkeypatch.setattr(asyncio, "sleep", pause)
    def handler(request):
        calls.append(request)
        return httpx.Response(code, headers={"Retry-After": retry} if retry else {})

    async def send():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            await _post_json(client, "https://provider.example", {}, {})
    with pytest.raises(httpx.HTTPStatusError):
        run(send())
    assert waits == delays and len(calls) == len(delays) + 1


def test_concurrent_replay(brain):
    room = WarRoom(brain)
    async def exercise():
        async def submit(question="example"):
            return await room.run(question, mode="demo", save_to_brain=True, idempotency_key="unique")
        first, second = await asyncio.gather(submit(), submit())
        assert first == second == await submit()
        with pytest.raises(WarRoomError):
            await submit("different")
        assert len(brain.list_entries()) == 1
    run(exercise())


def test_failed_session_is_not_cached(brain, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    calls = []
    failing = True

    def handler(request):
        calls.append(request)
        if failing:
            return httpx.Response(401)
        return _chat_reply(json.dumps({"verdict": "Recovered", "agreement_score": 0.8}))

    room = WarRoom(brain, transport=httpx.MockTransport(handler))

    async def exercise():
        nonlocal failing

        async def submit():
            return await room.run("Try again", mode="direct", idempotency_key="recover")

        first, concurrent = await asyncio.gather(submit(), submit())
        assert first == concurrent
        assert first["status"] == "failed"
        await asyncio.sleep(0)
        assert "recover" not in room._runs
        failed_calls = len(calls)
        assert failed_calls == 1

        failing = False
        recovered = await submit()
        assert recovered["status"] == "completed"
        assert len(calls) > failed_calls
        recovered_calls = len(calls)
        assert await submit() == recovered
        assert len(calls) == recovered_calls

    run(exercise())


def test_idempotency_normalizes_question_whitespace(brain):
    room = WarRoom(brain)

    async def exercise():
        async def submit(question):
            return await room.run(question, mode="demo", save_to_brain=True, idempotency_key="spaces")

        first, second = await asyncio.gather(submit("same question"), submit("  same   question  "))
        assert first == second == await submit("same\n\tquestion")
        assert first["question"] == "same question"
        assert len(brain.list_entries()) == 1
        with pytest.raises(WarRoomError, match="different parameters"):
            await submit("different question")

    run(exercise())


@pytest.mark.parametrize("code", [429, 503])
@pytest.mark.parametrize("retry, base", [(None, [.25, .5]), ("1", [1, 1]), ("5", [5, 5])])
@pytest.mark.parametrize("fraction", [0.0, 0.5, 1.0])
def test_retry_jitter_is_bounded(code, retry, base, fraction, monkeypatch):
    from hivemind import war_room

    waits = []
    bounds = []

    async def pause(seconds):
        waits.append(seconds)

    def uniform(low, high):
        bounds.append((low, high))
        return low + (high - low) * fraction

    monkeypatch.setattr(asyncio, "sleep", pause)
    monkeypatch.setattr(war_room.random, "uniform", uniform)

    def handler(request):
        return httpx.Response(code, headers={"Retry-After": retry} if retry else {})

    async def send():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            await war_room._post_json(client, "https://provider.example", {}, {})

    with pytest.raises(httpx.HTTPStatusError):
        run(send())
    assert bounds == [(0, delay * .25) for delay in base]
    assert waits == pytest.approx([min(5, delay + delay * .25 * fraction) for delay in base])
    assert all(delay <= wait <= min(5, delay * 1.25) for delay, wait in zip(base, waits))
