"""Deterministic fakes for Libby tests. Imported only by tests, never by runtime code."""
import copy
import hashlib
import json
import math
import re
from unittest import mock

from . import llm
from .llm import EmbedResult, FunctionCall, LLMError, RoundResult, Usage


def fake_embed(text, dim=1536):
    """Hashed bag-of-words unit vector: shared words give higher cosine similarity."""
    vector = [0.0] * dim
    for token in re.findall(r"\w+", text.lower()):
        vector[int(hashlib.sha256(token.encode()).hexdigest()[:8], 16) % dim] += 1.0
    norm = math.sqrt(sum(v * v for v in vector))
    if norm == 0:
        vector[0] = 1.0
        return vector
    return [v / norm for v in vector]


class FakeEmbedder:
    """Context manager replacing llm.embed and llm.embed_with_backoff; records .calls and .texts."""

    def __init__(self):
        self.calls = 0
        self.texts = []
        self._patches = []

    def _fake(self, texts, **_):
        self.calls += 1
        self.texts.extend(texts)
        return EmbedResult([fake_embed(t) for t in texts], tokens=sum(len(t.split()) for t in texts))

    def __enter__(self):
        for name in ("embed", "embed_with_backoff"):
            patch = mock.patch.object(llm, name, self._fake)
            patch.start()
            self._patches.append(patch)
        return self

    def __exit__(self, *exc):
        while self._patches:
            self._patches.pop().stop()
        return False


class ScriptedModel:
    """Context manager replacing llm.stream_round with scripted rounds.

    Steps: ("text", str) | ("call", name, args_dict, call_id) | ("reasoning", item_id) | ("refuse",)
    | ("incomplete",) | ("timeout",) | ("error",). Output items are built in step order (consecutive and
    later text steps extend the one message item). Records .inputs (deep copy per round) and .tools.
    ``usage`` is the Usage returned by every round (default 10/2/5/3).
    """

    def __init__(self, rounds, usage=None):
        self.rounds = rounds
        self.usage = usage or Usage(10, 2, 5, 3)
        self.inputs = []
        self.tools = []
        self.tool_choices = []
        self._patch = None

    def _stream_round(self, input_items, tools, *, deadline=None, clock=None, on_sent=None, tool_choice=None):
        index = len(self.inputs)
        self.inputs.append(copy.deepcopy(input_items))
        self.tools.append(tools)
        self.tool_choices.append(tool_choice)
        if index >= len(self.rounds):
            raise AssertionError(f"stream_round called {index + 1} times; only {len(self.rounds)} rounds scripted")
        if on_sent is not None:
            on_sent()
        text, items, calls, message = [], [], [], None
        status, reason = "completed", None
        for step in self.rounds[index]:
            kind = step[0]
            if kind == "text":
                if message is None:
                    message = {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": ""}]}
                    items.append(message)
                text.append(step[1])
                message["content"][0]["text"] = "".join(text)
                yield step[1]
            elif kind == "call":
                _, name, args, call_id = step
                arguments = json.dumps(args)
                items.append({"type": "function_call", "call_id": call_id, "name": name, "arguments": arguments})
                calls.append(FunctionCall(call_id, name, arguments))
            elif kind == "reasoning":
                items.append({"type": "reasoning", "id": step[1], "summary": [], "encrypted_content": f"enc-{step[1]}"})
            elif kind == "refuse":
                status = "refused"
            elif kind == "incomplete":
                status, reason = "incomplete", "max_output_tokens"
            elif kind == "timeout":
                raise LLMError("timeout", "scripted timeout")
            elif kind == "error":
                raise LLMError("model_error", "scripted error")
            else:
                raise ValueError(f"unknown scripted step {kind!r}")
        return RoundResult(status, items, calls, "".join(text), copy.copy(self.usage), reason)

    def __enter__(self):
        self._patch = mock.patch.object(llm, "stream_round", self._stream_round)
        self._patch.start()
        return self

    def __exit__(self, *exc):
        self._patch.stop()
        return False
