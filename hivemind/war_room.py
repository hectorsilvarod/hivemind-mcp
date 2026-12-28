"""AI War Room: a 3-stage multi-model deliberation.

Stage 0  Pull relevant Shared Brain context.
Stage 1  Fan out in parallel to every selected model for independent answers.
Stage 2  Anonymous cross-critique: each model reviews the anonymized Stage 1
         answers, flags blind spots and disagreements, and ranks them.
Stage 3  Synthesis: one final verdict with an agreement score and the key
         disagreements, optionally saved into decisions.md.

Backends:
* OpenRouter (one key for many frontier models)
* Direct provider keys (OpenAI, Gemini, xAI, Anthropic), auto-detected
* Demo / offline mode (no keys needed), always clearly labeled
"""

from __future__ import annotations

import asyncio
import time
from email.utils import parsedate_to_datetime
import json
import math
import os
import random
import re
import secrets
import string
from dataclasses import dataclass, field
from pathlib import Path

import httpx

from .brain import Brain, utc_now
from .config import load_settings

DEMO_LABEL = "Demo Mode (offline simulation, no real AI models were called)"

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
OPENAI_URL = "https://api.openai.com/v1/chat/completions"
XAI_URL = "https://api.x.ai/v1/chat/completions"
ANTHROPIC_URL = "https://api.anthropic.com/v1/messages"
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

DEFAULT_OPENROUTER_MODELS = [
    "openai/gpt-4o",
    "google/gemini-2.5-flash",
    "x-ai/grok-3-mini",
    "anthropic/claude-3.5-sonnet",
]
DIRECT_DEFAULTS = {
    "openai": "gpt-4o",
    "gemini": "gemini-2.5-flash",
    "xai": "grok-3-mini",
    "anthropic": "claude-3-5-sonnet-latest",
}
DIRECT_ENV = {
    "openai": "OPENAI_API_KEY",
    "gemini": "GEMINI_API_KEY",
    "xai": "XAI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
}
DEMO_MODELS = ["demo/atlas", "demo/beacon", "demo/cipher", "demo/delta"]
FENCE = chr(96) * 3


class WarRoomError(ValueError):
    """Raised for invalid War Room requests."""


@dataclass
class ModelSpec:
    id: str
    provider: str  # openrouter | openai | gemini | xai | anthropic | demo
    model: str
    label: str = ""

    def to_dict(self) -> dict:
        return {"id": self.id, "provider": self.provider, "model": self.model, "label": self.label or self.id}


@dataclass
class CallResult:
    ok: bool
    text: str = ""
    error: str | None = None
    latency_ms: int = 0


@dataclass
class Availability:
    openrouter: bool
    direct: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "openrouter": self.openrouter,
            "direct": self.direct,
            "demo": True,
            "default_mode": "openrouter" if self.openrouter else ("direct" if self.direct else "demo"),
        }


def availability() -> Availability:
    return Availability(
        openrouter=bool(os.environ.get("OPENROUTER_API_KEY", "").strip()),
        direct=[p for p, env in DIRECT_ENV.items() if os.environ.get(env, "").strip()],
    )


def _split_models(raw: str) -> list[str]:
    return [m.strip() for m in raw.split(",") if m.strip()]


def resolve_models(mode: str | None, models: list[str] | None) -> tuple[str, list[ModelSpec], str | None]:
    """Return (effective_mode, model specs, note)."""
    if mode is not None and not isinstance(mode, str):
        raise WarRoomError("Mode must be a string.")
    if models is not None and (not isinstance(models, list) or
                               not all(isinstance(m, str) and m.strip() for m in models)):
        raise WarRoomError("Models must be a list of non-empty names.")
    avail = availability()
    requested = (mode or "auto").strip().lower()
    if requested not in {"auto", "demo", "openrouter", "direct"}:
        raise WarRoomError("mode must be one of auto, demo, openrouter, direct.")
    note = None
    if requested == "auto":
        if avail.openrouter:
            requested = "openrouter"
        elif avail.direct:
            requested = "direct"
        else:
            requested = "demo"
            note = "No API keys found, so the War Room ran in Demo Mode."
    if requested == "openrouter" and not avail.openrouter:
        requested = "demo"
        note = "OPENROUTER_API_KEY is not set, so the War Room fell back to Demo Mode."
    if requested == "direct" and not avail.direct:
        requested = "demo"
        note = "No direct provider API keys are set, so the War Room fell back to Demo Mode."

    if requested == "demo":
        chosen = [m for m in (models or []) if m.startswith("demo/")] or DEMO_MODELS[:3]
        return "demo", [ModelSpec(id=m, provider="demo", model=m, label=m.split("/")[1].title() + " (demo)") for m in chosen], note

    if requested == "openrouter":
        chosen = models or _split_models(os.environ.get("HIVEMIND_OPENROUTER_MODELS", "")) or DEFAULT_OPENROUTER_MODELS
        specs = []
        for m in chosen:
            mid = m.split(":", 1)[1] if m.startswith("openrouter:") else m
            specs.append(ModelSpec(id=mid, provider="openrouter", model=mid))
        return "openrouter", specs, note

    specs = []
    if models:
        for m in models:
            if ":" in m:
                provider, name = m.split(":", 1)
            elif "/" in m:
                provider, name = m.split("/", 1)
                provider = {"google": "gemini", "x-ai": "xai", "grok": "xai"}.get(provider, provider)
            else:
                provider, name = m, ""
            provider = provider.lower()
            if provider not in DIRECT_ENV:
                raise WarRoomError(f"Unknown direct provider in {m!r}.")
            if provider not in avail.direct:
                continue
            chosen_name = name or DIRECT_DEFAULTS[provider]
            specs.append(ModelSpec(id=f"{provider}:{chosen_name}", provider=provider, model=chosen_name))
    else:
        for provider in avail.direct:
            env_model = os.environ.get(f"HIVEMIND_{provider.upper()}_MODEL", "").strip()
            name = env_model or DIRECT_DEFAULTS[provider]
            specs.append(ModelSpec(id=f"{provider}:{name}", provider=provider, model=name))
    if not specs:
        return "demo", [ModelSpec(id=m, provider="demo", model=m) for m in DEMO_MODELS[:3]], "None of the requested providers have API keys, so the War Room fell back to Demo Mode."
    return "direct", specs, note


async def _post_json(client: httpx.AsyncClient, url: str, headers: dict, payload: dict) -> dict:
    for attempt in range(3):
        resp = await client.post(url, headers=headers, json=payload)
        if attempt == 2 or not (resp.status_code == 429 or 500 <= resp.status_code < 600):
            break
        delay = 0.25 * 2**attempt
        retry = resp.headers.get("retry-after")
        if retry:
            try:
                seconds = int(retry) if retry.isdecimal() else parsedate_to_datetime(retry).timestamp() - time.time()
                delay = max(delay, seconds)
            except (ValueError, TypeError, OverflowError, OSError):
                pass
        if delay > 5:
            break  # Respect longer cooldowns without blocking this request.
        jitter = random.uniform(0, delay * 0.25)
        await asyncio.sleep(min(5.0, delay + jitter))
    resp.raise_for_status()
    data = resp.json()
    if not isinstance(data, dict) or data.get("error"):
        raise ValueError("Invalid response")
    return data


def _provider_error(exc: Exception) -> str:
    # Never persist an upstream body, request URL, header or exception message.
    if isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code
        hint = {
            401: "Check provider credentials.",
            403: "Check model access.",
            404: "Check the configured model name.",
            429: "Rate limited. Check quota or try later.",
        }.get(status, "Try later." if status >= 500 else "Check the provider configuration.")
        return f"HTTP {status}. {hint}"
    if isinstance(exc, (httpx.TimeoutException, TimeoutError)):
        return "Provider request timed out."
    if isinstance(exc, httpx.RequestError):
        return "Could not reach the provider."
    return "Provider returned an empty, blocked or invalid response."


def _items(value) -> list[str]:
    if not isinstance(value, list):
        return []
    return [v.strip() for v in value if isinstance(v, str) and v.strip()][:10]


async def call_model(
    spec: ModelSpec,
    system: str,
    prompt: str,
    client: httpx.AsyncClient,
    max_tokens: int = 1500,
) -> CallResult:
    loop = asyncio.get_running_loop()
    start = loop.time()
    try:
        if spec.provider == "demo":
            text = _demo_reply(spec, system, prompt)
            await asyncio.sleep(0)
        elif spec.provider == "openrouter":
            key = os.environ["OPENROUTER_API_KEY"].strip()
            data = await _post_json(
                client,
                OPENROUTER_URL,
                {"Authorization": f"Bearer {key}", "X-Title": "hivemind-mcp"},
                {
                    "model": spec.model,
                    "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
                    "max_tokens": max_tokens,
                },
            )
            text = data["choices"][0]["message"]["content"] or ""
        elif spec.provider in {"openai", "xai"}:
            key = os.environ[DIRECT_ENV[spec.provider]].strip()
            url = OPENAI_URL if spec.provider == "openai" else XAI_URL
            data = await _post_json(
                client,
                url,
                {"Authorization": f"Bearer {key}"},
                {
                    "model": spec.model,
                    "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
                    "max_tokens": max_tokens,
                },
            )
            text = data["choices"][0]["message"]["content"] or ""
        elif spec.provider == "anthropic":
            key = os.environ["ANTHROPIC_API_KEY"].strip()
            data = await _post_json(
                client,
                ANTHROPIC_URL,
                {"x-api-key": key, "anthropic-version": "2023-06-01"},
                {
                    "model": spec.model,
                    "system": system,
                    "max_tokens": max_tokens,
                    "messages": [{"role": "user", "content": prompt}],
                },
            )
            text = "".join(part.get("text", "") for part in data.get("content", []) if part.get("type") == "text")
        elif spec.provider == "gemini":
            key = os.environ["GEMINI_API_KEY"].strip()
            data = await _post_json(
                client,
                GEMINI_URL.format(model=spec.model),
                {"x-goog-api-key": key},
                {
                    "systemInstruction": {"parts": [{"text": system}]},
                    "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                    "generationConfig": {"maxOutputTokens": max_tokens},
                },
            )
            parts = data["candidates"][0]["content"]["parts"]
            text = "".join(p.get("text", "") for p in parts)
        else:
            raise RuntimeError(f"Unsupported provider {spec.provider}")
        text = (text or "").strip()
        text.encode("utf-8")
        if not text:
            raise RuntimeError("Model returned an empty response.")
        ok, err = True, None
    except Exception as exc:  # noqa: BLE001 - one failing model must not sink the session
        text, ok = "", False
        err = _provider_error(exc)
    latency = int((loop.time() - start) * 1000)
    return CallResult(ok=ok, text=text, error=err, latency_ms=latency)


_DEMO_PERSONAS = {
    "atlas": ("practical planner", "Start from the simplest option that works today, then add complexity only if it pays off."),
    "beacon": ("big-picture strategist", "Step back and weigh the long-term goal, the audience, and what success looks like."),
    "cipher": ("skeptical reviewer", "Look for hidden costs, risks, and assumptions before committing."),
    "delta": ("creative experimenter", "Consider an unconventional angle or a small cheap experiment that settles the question."),
}


def _question_from(prompt: str) -> str:
    m = re.search(r"QUESTION:\n(.*?)(?:\n\n|$)", prompt, re.S)
    return (m.group(1) if m else prompt).strip()[:300]


def _demo_reply(spec: ModelSpec, system: str, prompt: str) -> str:
    persona_key = spec.model.split("/")[-1]
    role, angle = _DEMO_PERSONAS.get(persona_key, ("generalist", "Weigh the options evenly."))
    question = _question_from(prompt)
    if "STAGE 2" in system:
        labels = re.findall(r"^### (Answer [A-Z])", prompt, re.M)
        ranking = list(reversed(labels)) if persona_key in {"cipher", "delta"} else labels
        lines = [f"[Demo] As a {role}, I compared {len(labels)} anonymized answers."]
        for lab in labels:
            lines.append(f"- {lab}: clear reasoning, but could spell out trade-offs more concretely.")
        lines.append("Blind spots: real-world constraints and how to measure whether the choice worked.")
        lines.append("RANKING: " + " > ".join(ranking))
        return "\n".join(lines)
    if "STAGE 3" in system:
        labels = re.findall(r"^### (Answer [A-Z])", prompt, re.M)
        return json.dumps(
            {
                "verdict": (
                    f"[Demo] For '{question}', combine the strongest points from {', '.join(labels) or 'the answers'}: "
                    "pick the simplest option that meets the goal, run a small low-cost test, and review the result "
                    "against a clear success measure before scaling up."
                ),
                "agreement_score": 0.72,
                "key_disagreements": [
                    "[Demo] How much upfront complexity is justified.",
                    "[Demo] Whether to optimize for speed now or flexibility later.",
                ],
                "next_steps": ["[Demo] Define one success measure.", "[Demo] Run a small test and review."],
            }
        )
    return (
        f"[Demo] Answer from the {role}. Question: {question}\n"
        f"{angle} A sensible path is to define the goal, list two or three realistic options, "
        "compare cost, effort, and risk, and choose the one with the best result for the least complexity."
    )


def _extract_json(text: str) -> dict | None:
    candidates = [text]
    fence = re.search(re.escape(FENCE) + r"(?:json)?\s*(\{.*?\})\s*" + re.escape(FENCE), text, re.S)
    if fence:
        candidates.insert(0, fence.group(1))
    brace = re.search(r"\{.*\}", text, re.S)
    if brace:
        candidates.append(brace.group(0))
    for c in candidates:
        try:
            data = json.loads(c)
            json.dumps(data, ensure_ascii=False, allow_nan=False).encode()
            if isinstance(data, dict):
                return data
        except (ValueError, TypeError, RecursionError):
            continue
    return None


def _parse_ranking(text: str, labels: list[str]) -> list[str]:
    m = re.search(r"RANKING:\s*(.+)", text, re.I)
    segment = m.group(1) if m else text
    found = []
    for lab in re.findall(r"Answer\s+([A-Z])", segment):
        name = f"Answer {lab}"
        if name in labels and name not in found:
            found.append(name)
    return found


def _label(i: int) -> str:
    letters = string.ascii_uppercase
    return "Answer " + (letters[i] if i < 26 else str(i + 1))


STAGE1_SYSTEM = (
    "STAGE 1. You are one independent expert on a panel of AI models. Answer the question directly, "
    "give your reasoning, and state key assumptions. Be concise (under 350 words). "
    "Use the shared brain context when it is relevant."
)
STAGE2_SYSTEM = (
    "STAGE 2. You are an impartial reviewer. The answers below are anonymous. Critique each one: "
    "strengths, weaknesses, and blind spots. Point out disagreements between them. "
    "Finish with a single line exactly like: RANKING: Answer B > Answer A > Answer C"
)
STAGE3_SYSTEM = (
    "STAGE 3. You are the chair of an AI council. Using the question, the anonymous answers, and the "
    "reviews, write the best final verdict. Reply with JSON only, with keys: verdict (string), "
    "agreement_score (number 0 to 1), key_disagreements (list of strings), next_steps (list of strings)."
)


def _context_block(context: list[dict]) -> str:
    if not context:
        return "SHARED BRAIN CONTEXT: (none yet)"
    lines = ["SHARED BRAIN CONTEXT:"]
    for c in context:
        lines.append(f"- ({c['source']}, {c['category']}) {c['text']}")
    return "\n".join(lines)


class WarRoom:
    def __init__(self, brain: Brain, transport: httpx.AsyncBaseTransport | None = None,
                 timeout: float | None = None, max_tokens: int | None = None):
        self.brain = brain
        self.dir: Path = brain.data_dir / "war_room"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.transport = transport
        settings = load_settings()
        self.timeout = settings.request_timeout if timeout is None else timeout
        self.max_tokens = settings.max_tokens if max_tokens is None else max_tokens
        if not math.isfinite(self.timeout) or self.timeout <= 0:
            self.timeout = 90.0
        if self.max_tokens <= 0:
            self.max_tokens = 1500

        self._runs: dict[str, tuple[str, asyncio.Task, float]] = {}

    async def run(
        self,
        question: str,
        models: list[str] | None = None,
        mode: str | None = "auto",
        save_to_brain: bool = False,
        use_brain_context: bool = True,
        idempotency_key: str | None = None,
    ) -> dict:
        args = (question, models, mode, save_to_brain, use_brain_context)
        if idempotency_key is None:
            return await self._run(*args)
        if not isinstance(idempotency_key, str) or not re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", idempotency_key):
            raise WarRoomError("Invalid idempotency key.")
        normalized_question = " ".join(question.split()) if isinstance(question, str) else question
        fingerprint = json.dumps((normalized_question, *args[1:]), sort_keys=True)
        now = time.monotonic()
        # Single event loop: reserve the key before the first await.
        for key, (_, previous, expires) in list(self._runs.items()):
            if not previous.done():
                continue
            failed = (not previous.cancelled() and previous.exception() is None
                      and previous.result().get("status") == "failed")
            if expires <= now or failed:
                del self._runs[key]
        if idempotency_key in self._runs:
            original, task, _ = self._runs[idempotency_key]
            if original != fingerprint:
                raise WarRoomError("Idempotency key already used with different parameters.")
        else:
            if len(self._runs) >= 128:
                raise WarRoomError("Too many recent runs. Try again later.")
            task = asyncio.create_task(self._run(*args))
            self._runs[idempotency_key] = (fingerprint, task, float("inf"))

            def finish(done):
                current = self._runs.get(idempotency_key)
                if current is None or current[1] is not done:
                    return
                if (done.cancelled() or done.exception() is not None
                        or done.result().get("status") == "failed"):
                    self._runs.pop(idempotency_key, None)
                else:
                    self._runs[idempotency_key] = (fingerprint, done, time.monotonic() + 600)

            task.add_done_callback(finish)
        return await asyncio.shield(task)

    async def _run(
        self,
        question: str,
        models: list[str] | None = None,
        mode: str | None = "auto",
        save_to_brain: bool = False,
        use_brain_context: bool = True,
    ) -> dict:
        question = " ".join(str(question or "").split())
        if not question:
            raise WarRoomError("Question cannot be empty.")
        if len(question) > 4000:
            question = question[:3999] + "…"
        effective_mode, specs, note = resolve_models(mode, models)
        if len(specs) > 8:
            specs = specs[:8]

        session_id = "wr-" + utc_now().replace("-", "").replace(":", "").replace("T", "-").replace("Z", "") + "-" + secrets.token_hex(2)
        started = utc_now()

        context = self.brain.context_for(question) if use_brain_context else []
        ctx = _context_block(context)

        async with httpx.AsyncClient(timeout=self.timeout, transport=self.transport) as client:
            prompt1 = f"{ctx}\n\nQUESTION:\n{question}"
            results = await asyncio.gather(
                *(call_model(s, STAGE1_SYSTEM, prompt1, client, self.max_tokens) for s in specs)
            )
            stage1 = []
            answered: list[tuple[str, ModelSpec, str]] = []
            for spec, res in zip(specs, results):
                item = {
                    "model": spec.id,
                    "provider": spec.provider,
                    "ok": res.ok,
                    "answer": res.text,
                    "error": res.error,
                    "latency_ms": res.latency_ms,
                    "label": None,
                }
                if res.ok:
                    label = _label(len(answered))
                    item["label"] = label
                    answered.append((label, spec, res.text))
                stage1.append(item)

            if not answered:
                session = self._session(
                    session_id, started, question, effective_mode, note, specs, context, stage1, [], None,
                    status="failed", error="Every model failed in Stage 1.",
                )
                self._save(session)
                return session

            answers_block = "\n\n".join(f"### {lab}\n{text}" for lab, _, text in answered)
            labels = [lab for lab, _, _ in answered]

            critics = [spec for _, spec, _ in answered]
            prompt2 = f"QUESTION:\n{question}\n\nANONYMOUS ANSWERS:\n{answers_block}"
            critiques_raw = await asyncio.gather(
                *(call_model(s, STAGE2_SYSTEM, prompt2, client, self.max_tokens) for s in critics)
            )
            stage2 = []
            points = {lab: 0.0 for lab in labels}
            votes = 0
            for i, (spec, res) in enumerate(zip(critics, critiques_raw)):
                ranking = _parse_ranking(res.text, labels) if res.ok else []
                if ranking:
                    votes += 1
                    for pos, lab in enumerate(ranking):
                        points[lab] += len(labels) - pos
                stage2.append(
                    {
                        "critic": f"Reviewer {i + 1}",
                        "model": spec.id,
                        "ok": res.ok,
                        "critique": res.text,
                        "error": res.error,
                        "ranking": ranking,
                        "latency_ms": res.latency_ms,
                    }
                )

            reviews_block = "\n\n".join(
                f"### {c['critic']}\n{c['critique']}" for c in stage2 if c["ok"]
            ) or "(no reviews were returned)"
            prompt3 = f"{ctx}\n\nQUESTION:\n{question}\n\nANONYMOUS ANSWERS:\n{answers_block}\n\nREVIEWS:\n{reviews_block}"
            chair = critics[0]
            synth = await call_model(chair, STAGE3_SYSTEM, prompt3, client, self.max_tokens)
            if not synth.ok and len(critics) > 1:
                for alt in critics[1:]:
                    synth = await call_model(alt, STAGE3_SYSTEM, prompt3, client, self.max_tokens)
                    chair = alt
                    if synth.ok:
                        break

        label_to_model = {lab: spec.id for lab, spec, _ in answered}
        ranking_summary = sorted(labels, key=lambda lab: points[lab], reverse=True) if votes else []

        if synth.ok:
            parsed = _extract_json(synth.text) or {}
            verdict = parsed.get("verdict")
            if not isinstance(verdict, str) or not verdict.strip():
                verdict = synth.text
            verdict = verdict.strip()
            try:
                agreement = float(parsed.get("agreement_score"))
                if not math.isfinite(agreement):
                    raise ValueError
                agreement = max(0.0, min(1.0, agreement))
            except (TypeError, ValueError, OverflowError):
                agreement = self._agreement_from_rankings(stage2, labels)
            disagreements = _items(parsed.get("key_disagreements"))
            next_steps = _items(parsed.get("next_steps"))
            status = "completed"
            error = None
        else:
            best = ranking_summary[0] if ranking_summary else labels[0]
            verdict = next(text for lab, _, text in answered if lab == best)
            agreement = self._agreement_from_rankings(stage2, labels)
            disagreements = []
            next_steps = []
            status = "partial"
            error = f"Synthesis failed ({synth.error}); showing the top-ranked Stage 1 answer instead."

        stage3 = {
            "chair": chair.id,
            "ok": synth.ok,
            "verdict": verdict,
            "agreement_score": round(agreement, 2),
            "key_disagreements": disagreements,
            "next_steps": next_steps,
            "ranking": [{"label": lab, "model": label_to_model[lab], "points": points[lab]} for lab in ranking_summary],
            "error": synth.error,
            "saved_to_brain": None,
        }

        if save_to_brain and verdict:
            prefix = "[Demo Mode] " if effective_mode == "demo" else ""
            saved = self.brain.add(
                f"{prefix}War Room verdict on '{question[:160]}': {verdict}",
                source="war-room",
                category="decisions",
            )
            stage3["saved_to_brain"] = saved["entry"]["id"]

        session = self._session(
            session_id, started, question, effective_mode, note, specs, context, stage1, stage2, stage3,
            status=status, error=error,
        )
        self._save(session)
        return session

    @staticmethod
    def _agreement_from_rankings(stage2: list[dict], labels: list[str]) -> float:
        tops = [c["ranking"][0] for c in stage2 if c.get("ranking")]
        if len(labels) <= 1:
            return 1.0
        if not tops:
            return 0.5
        most = max(tops.count(t) for t in set(tops))
        return round(most / len(tops), 2)

    def _session(self, session_id, started, question, mode, note, specs, context, stage1, stage2, stage3, status, error):
        return {
            "session_id": session_id,
            "started_at": started,
            "finished_at": utc_now(),
            "question": question,
            "mode": mode,
            "demo": mode == "demo",
            "mode_label": DEMO_LABEL if mode == "demo" else f"Live ({mode})",
            "note": note,
            "models": [s.to_dict() for s in specs],
            "brain_context": context,
            "stage1_answers": stage1,
            "stage2_critiques": stage2,
            "stage3_synthesis": stage3,
            "status": status,
            "error": error,
        }

    def _save(self, session: dict) -> None:
        path = self.dir / f"{session['session_id']}.json"
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(session, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        tmp.replace(path)
        self.brain.commit_paths(f"[war-room] save session {session['session_id']}")

    def list_sessions(self, limit: int = 20) -> list[dict]:
        items = []
        for path in self.dir.glob("wr-*.json"):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            synth = data.get("stage3_synthesis") or {}
            items.append(
                {
                    "session_id": data.get("session_id"),
                    "started_at": data.get("started_at"),
                    "question": data.get("question"),
                    "mode": data.get("mode"),
                    "demo": data.get("demo"),
                    "status": data.get("status"),
                    "models": [m.get("id") for m in data.get("models", [])],
                    "verdict": synth.get("verdict"),
                    "agreement_score": synth.get("agreement_score"),
                    "saved_to_brain": synth.get("saved_to_brain"),
                }
            )
        items.sort(key=lambda s: (s.get("started_at") or "", s.get("session_id") or ""), reverse=True)
        return items[: max(1, min(int(limit or 20), 200))]

    def get_session(self, session_id: str) -> dict:
        if not re.fullmatch(r"wr-[0-9A-Za-z-]+", session_id or ""):
            raise WarRoomError("Invalid session id.")
        path = self.dir / f"{session_id}.json"
        if not path.exists():
            raise WarRoomError(f"No War Room session {session_id!r}.")
        return json.loads(path.read_text(encoding="utf-8"))
