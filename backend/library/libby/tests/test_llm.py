import json
import math
import os
from types import SimpleNamespace
from unittest import mock

import httpx
import openai
from django.test import SimpleTestCase

from library.libby import llm
from library.libby.llm import FunctionCall, LLMError, Usage, embed, embed_with_backoff, get_client, stream_round
from library.libby.testing import FakeEmbedder, ScriptedModel, fake_embed

TOOL = {"type": "function", "name": "search_books", "parameters": {"type": "object"}}
REQUEST = httpx.Request("POST", "https://api.openai.com/v1/responses")


def ns(**kw):
    return SimpleNamespace(**kw)


def delta(text):
    return ns(type="response.output_text.delta", delta=text)


def item_done(data):
    return ns(type="response.output_item.done", item=ns(model_dump=lambda **_: data))


def completed(input_tokens=1, cached=0, output=1, reasoning=0):
    usage = ns(input_tokens=input_tokens, input_tokens_details=ns(cached_tokens=cached),
               output_tokens=output, output_tokens_details=ns(reasoning_tokens=reasoning))
    return ns(type="response.completed", response=ns(usage=usage))


class FakeStream:
    def __init__(self, events, on_event=None):
        self.events = events
        self.on_event = on_event
        self.closed = False

    def __iter__(self):
        for number, event in enumerate(self.events):
            if self.on_event:
                self.on_event(number)
            if isinstance(event, Exception):
                raise event
            yield event

    def close(self):
        self.closed = True


class FakeClient:
    def __init__(self, events=(), on_event=None, error=None):
        self.kwargs = None
        self.calls = 0
        self.stream = FakeStream(list(events), on_event)
        self.error = error
        self.responses = ns(create=self._create)

    def _create(self, **kw):
        self.calls += 1
        self.kwargs = kw
        if self.error:
            raise self.error
        return self.stream


class FakeClock:
    def __init__(self, now=100.0):
        self.now = now

    def __call__(self):
        return self.now


def run(client, deadline=112.5, clock=None, items=None):
    """Drive stream_round to completion; returns (yielded deltas, result)."""
    clock = clock or FakeClock()
    with mock.patch.object(llm, "get_client", return_value=client):
        gen = stream_round(items or [{"role": "user", "content": "hi"}], [TOOL], deadline=deadline, clock=clock)
        yielded = []
        while True:
            try:
                yielded.append(next(gen))
            except StopIteration as stop:
                return yielded, stop.value


class StreamRoundTests(SimpleTestCase):
    def test_request_shape(self):
        client = FakeClient([completed()])
        items = [{"role": "user", "content": "hi"}]
        with mock.patch.dict(os.environ, {"LIBBY_CHAT_MODEL": "gpt-6-luna"}):
            run(client, items=items)
        kw = client.kwargs
        self.assertEqual(kw["model"], "gpt-6-luna")
        self.assertEqual(kw["reasoning"], {"effort": "medium"})
        self.assertEqual(kw["max_output_tokens"], 1200)
        self.assertIs(kw["stream"], True)
        self.assertIs(kw["store"], False)
        self.assertEqual(kw["include"], ["reasoning.encrypted_content"])
        self.assertEqual(kw["tools"], [TOOL])
        self.assertIs(kw["input"], items)
        self.assertIsInstance(kw["timeout"], httpx.Timeout)
        self.assertEqual(kw["timeout"].read, 12.5)
        self.assertEqual(kw["timeout"].connect, 5.0)
        self.assertTrue(client.stream.closed)

    def test_text_and_usage(self):
        message = {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "Hello"}]}
        client = FakeClient([delta("Hel"), delta("lo"), item_done(message), completed(100, 40, 20, 7)])
        yielded, result = run(client)
        self.assertEqual(yielded, ["Hel", "lo"])
        self.assertEqual(result.status, "completed")
        self.assertEqual(result.text, "Hello")
        usage = result.usage
        self.assertEqual((usage.input_tokens, usage.cached_tokens, usage.output_tokens, usage.reasoning_tokens),
                         (100, 40, 20, 7))
        self.assertEqual(result.output_items, [message])

    def test_function_call_collected(self):
        reasoning = {"type": "reasoning", "id": "r1", "encrypted_content": "abc"}
        call = {"type": "function_call", "call_id": "c1", "name": "search_books",
                "arguments": '{"query":"x","include_theses":false}'}
        client = FakeClient([item_done(reasoning), item_done(call), completed()])
        _, result = run(client)
        self.assertEqual(result.function_calls,
                         [FunctionCall("c1", "search_books", '{"query":"x","include_theses":false}')])
        self.assertEqual(result.output_items, [reasoning, call])

    def test_refusal(self):
        client = FakeClient([ns(type="response.refusal.delta", delta="No."), completed()])
        yielded, result = run(client)
        self.assertEqual(yielded, [])
        self.assertEqual(result.status, "refused")

    def test_incomplete(self):
        event = ns(type="response.incomplete", response=ns(
            usage=None, incomplete_details=ns(reason="max_output_tokens")))
        _, result = run(FakeClient([event]))
        self.assertEqual(result.status, "incomplete")
        self.assertEqual(result.incomplete_reason, "max_output_tokens")

    def test_failed_and_error_events(self):
        for event in (ns(type="response.failed", response=ns(error=ns(message="boom"))),
                      ns(type="error", message="boom")):
            with self.subTest(type=event.type), self.assertRaises(LLMError) as ctx:
                run(FakeClient([event]))
            self.assertEqual(ctx.exception.code, "model_error")

    def test_stream_ending_without_final_event_is_an_error(self):
        with self.assertRaises(LLMError) as ctx:
            run(FakeClient([delta("partial")]))
        self.assertEqual(ctx.exception.code, "model_error")

    def test_argument_deltas_ignored(self):
        client = FakeClient([
            ns(type="response.function_call_arguments.delta", delta="{secret"),
            ns(type="response.reasoning_summary_text.delta", delta="thinking"),
            ns(type="response.refusal.delta", delta="no"),
            ns(type="response.something_new", delta="?"),
            delta("ok"),
            completed(),
        ])
        yielded, _ = run(client)
        self.assertEqual(yielded, ["ok"])

    def test_timeout_maps(self):
        cases = ((openai.APITimeoutError(request=REQUEST), "timeout"),
                 (openai.APIConnectionError(request=REQUEST), "model_error"))
        for error, code in cases:
            with self.subTest(error=type(error).__name__), self.assertRaises(LLMError) as ctx:
                run(FakeClient(error=error))
            self.assertEqual(ctx.exception.code, code)

    def test_sdk_error_message_never_chained(self):
        error = openai.AuthenticationError(
            "Incorrect API key provided: sk-live-SECRET", response=httpx.Response(401, request=REQUEST), body=None)
        with self.assertRaises(LLMError) as ctx:
            run(FakeClient(error=error))
        self.assertNotIn("SECRET", str(ctx.exception))
        self.assertIsNone(ctx.exception.__cause__)
        self.assertIsNone(ctx.exception.__context__)  # the SDK error holds request headers with the key

    def test_no_context_on_any_mapped_error(self):
        auth = openai.AuthenticationError(
            "Incorrect API key", response=httpx.Response(401, request=REQUEST), body=None)
        errors = [auth, openai.APITimeoutError(request=REQUEST), openai.APIConnectionError(request=REQUEST),
                  httpx.ReadTimeout("slow"), httpx.ReadError("dropped")]
        for error in errors:
            with self.subTest(error=type(error).__name__):
                with self.assertRaises(LLMError) as ctx:
                    run(FakeClient(error=error))
                self.assertIsNone(ctx.exception.__cause__)
                self.assertIsNone(ctx.exception.__context__)
                client = embeddings_client(errors=[error])
                with mock.patch.object(llm, "get_embed_client", return_value=client),                         self.assertRaises(LLMError) as ctx:
                    embed(["x"])
                self.assertIsNone(ctx.exception.__cause__)
                self.assertIsNone(ctx.exception.__context__)
        client = embeddings_client(errors=[auth])
        with mock.patch.object(llm, "get_client", return_value=client), self.assertRaises(LLMError) as ctx:
            embed_with_backoff(["x"], sleep=lambda s: None)
        self.assertIsNone(ctx.exception.__context__)
        rate = openai.RateLimitError("slow", response=httpx.Response(429, request=REQUEST), body=None)
        client = embeddings_client(errors=[rate] * 4)
        with mock.patch.object(llm, "get_client", return_value=client), self.assertRaises(LLMError) as ctx:
            embed_with_backoff(["x"], sleep=lambda s: None)
        self.assertIsNone(ctx.exception.__context__)

    def test_transport_error_mid_stream_maps(self):
        client = FakeClient([delta("a"), httpx.ReadError("peer closed connection"), completed()])
        with self.assertRaises(LLMError) as ctx:
            run(client)
        self.assertEqual(ctx.exception.code, "model_error")
        self.assertIsNone(ctx.exception.__context__)
        self.assertTrue(client.stream.closed)

    def test_read_timeout_capped(self):
        client = FakeClient([completed()])
        run(client, deadline=200.0)
        self.assertEqual(client.kwargs["timeout"].read, 15.0)
        self.assertEqual(client.kwargs["timeout"].connect, 5.0)
        client = FakeClient([completed()])
        run(client, deadline=100.2)
        self.assertEqual(client.kwargs["timeout"].read, 1.0)

    def test_deadline_already_passed(self):
        client = FakeClient([completed()])
        with self.assertRaises(LLMError) as ctx:
            run(client, deadline=100.0)
        self.assertEqual(ctx.exception.code, "timeout")
        self.assertEqual(client.calls, 0)

    def test_deadline_checked_on_non_text_events(self):
        clock = FakeClock()
        events = [ns(type="response.reasoning_summary_text.delta", delta="x") for _ in range(50)]
        seen = []

        def on_event(n):
            seen.append(n)
            clock.now = 100.0 + n

        client = FakeClient(events, on_event=on_event)
        with self.assertRaises(LLMError) as ctx:
            run(client, deadline=110.0, clock=clock)
        self.assertEqual(ctx.exception.code, "timeout")
        self.assertEqual(max(seen), 10)  # stopped at the first event past the deadline, not later
        self.assertTrue(client.stream.closed)

    def test_tool_choice_only_sent_when_given(self):
        client = FakeClient([completed()])
        run(client)
        self.assertNotIn("tool_choice", client.kwargs)
        client = FakeClient([completed()])
        choice = {"type": "function", "name": "search_policies"}
        with mock.patch.object(llm, "get_client", return_value=client):
            list(stream_round([], [TOOL], deadline=200.0, clock=FakeClock(), tool_choice=choice))
        self.assertEqual(client.kwargs["tool_choice"], choice)

    def test_on_sent_called_just_before_the_request(self):
        order = []
        client = FakeClient([completed()])
        original = client._create
        client.responses = ns(create=lambda **kw: (order.append("create"), original(**kw))[1])
        with mock.patch.object(llm, "get_client", return_value=client):
            gen = stream_round([], [TOOL], deadline=200.0, clock=FakeClock(), on_sent=lambda: order.append("sent"))
            list(gen)
        self.assertEqual(order, ["sent", "create"])

    def test_on_sent_not_called_when_nothing_was_sent(self):
        sent = []
        with mock.patch.object(llm, "get_client", side_effect=LLMError("model_error")):
            with self.assertRaises(LLMError):
                list(stream_round([], [TOOL], deadline=200.0, clock=FakeClock(), on_sent=lambda: sent.append(1)))
        with self.assertRaises(LLMError):
            list(stream_round([], [TOOL], deadline=50.0, clock=FakeClock(), on_sent=lambda: sent.append(1)))
        self.assertEqual(sent, [])

    def test_stream_closed_on_generator_close(self):
        client = FakeClient([delta("a"), delta("b"), completed()])
        with mock.patch.object(llm, "get_client", return_value=client):
            gen = stream_round([], [TOOL], deadline=200.0, clock=FakeClock())
            self.assertEqual(next(gen), "a")
            self.assertFalse(client.stream.closed)
            gen.close()
        self.assertTrue(client.stream.closed)


class ClientTests(SimpleTestCase):
    def test_missing_key(self):
        with mock.patch.dict(os.environ, clear=False):
            os.environ.pop("OPENAI_API_KEY", None)
            with self.assertRaises(LLMError) as ctx:
                get_client()
        self.assertEqual(ctx.exception.code, "model_error")

    def test_client_built_with_timeout_and_retries(self):
        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": "sk-test-CANARY"}), \
                mock.patch.object(llm.openai, "OpenAI") as factory:
            get_client()
            llm.get_embed_client()
        first, second = factory.call_args_list
        self.assertEqual(first.kwargs, {"api_key": "sk-test-CANARY", "max_retries": 0})
        self.assertEqual(second.kwargs, {"api_key": "sk-test-CANARY", "max_retries": 1, "timeout": 10.0})
        self.assertEqual(first.args, ())


def embeddings_client(vectors=None, errors=()):
    errors = list(errors)
    client = SimpleNamespace(calls=[])

    def create(**kw):
        client.calls.append(kw)
        if errors:
            raise errors.pop(0)
        data = [SimpleNamespace(embedding=v) for v in (vectors or [[0.0] * 1536 for _ in kw["input"]])]
        return SimpleNamespace(data=data, usage=SimpleNamespace(total_tokens=7))

    client.embeddings = SimpleNamespace(create=create)
    return client


class EmbedTests(SimpleTestCase):
    def test_embed_called_with_timeout(self):
        client = embeddings_client()
        with mock.patch.object(llm, "get_embed_client", return_value=client):
            result = embed(["x"], timeout=3.5)
        self.assertEqual(client.calls[0]["timeout"], 3.5)
        self.assertEqual(client.calls[0]["model"], "text-embedding-3-small")
        self.assertEqual(result.tokens, 7)

    def test_embed_dim_check(self):
        client = embeddings_client(vectors=[[0.1, 0.2, 0.3]])
        for fn in (lambda: embed(["x"]), lambda: embed_with_backoff(["x"], sleep=lambda s: None)):
            with self.subTest(), mock.patch.object(llm, "get_embed_client", return_value=client), \
                    mock.patch.object(llm, "get_client", return_value=client), self.assertRaises(LLMError):
                fn()

    def test_embed_timeout_maps(self):
        client = embeddings_client(errors=[openai.APITimeoutError(request=REQUEST)])
        with mock.patch.object(llm, "get_embed_client", return_value=client), self.assertRaises(LLMError) as ctx:
            embed(["x"])
        self.assertEqual(ctx.exception.code, "timeout")

    def test_embed_backoff(self):
        rate = openai.RateLimitError("slow", response=httpx.Response(429, request=REQUEST), body=None)
        client = embeddings_client(errors=[rate, rate])
        sleeps = []
        with mock.patch.object(llm, "get_client", return_value=client):
            result = embed_with_backoff(["x"], sleep=sleeps.append)
        self.assertEqual(len(client.calls), 3)
        self.assertEqual(sleeps, [2, 4])
        self.assertEqual(len(result.vectors), 1)

    def test_embed_backoff_gives_up(self):
        error = openai.APIConnectionError(request=REQUEST)
        client = embeddings_client(errors=[error] * 4)
        sleeps = []
        with mock.patch.object(llm, "get_client", return_value=client), self.assertRaises(LLMError) as ctx:
            embed_with_backoff(["x"], sleep=sleeps.append)
        self.assertEqual(ctx.exception.code, "model_error")
        self.assertEqual(sleeps, [2, 4, 8])
        self.assertEqual(len(client.calls), 4)

    def test_embed_backoff_does_not_retry_other_errors(self):
        error = openai.BadRequestError("bad", response=httpx.Response(400, request=REQUEST), body=None)
        client = embeddings_client(errors=[error])
        with mock.patch.object(llm, "get_client", return_value=client), self.assertRaises(LLMError):
            embed_with_backoff(["x"], sleep=lambda s: self.fail("must not sleep"))
        self.assertEqual(len(client.calls), 1)


def cosine(a, b):
    return sum(x * y for x, y in zip(a, b))


class FakesTests(SimpleTestCase):
    def test_fake_embed_similarity(self):
        base = fake_embed("nursing care")
        self.assertEqual(len(base), 1536)
        self.assertAlmostEqual(math.sqrt(sum(v * v for v in base)), 1.0)
        self.assertGreater(cosine(base, fake_embed("patient care")), cosine(base, fake_embed("rizal history")))
        self.assertEqual(fake_embed(""), [1.0] + [0.0] * 1535)
        self.assertEqual(fake_embed("Nursing, CARE!"), base)

    def test_fake_embedder_patches_and_records(self):
        with FakeEmbedder() as fake:
            result = llm.embed(["a b", "c"])
            llm.embed_with_backoff(["d"])
        self.assertEqual((fake.calls, fake.texts), (2, ["a b", "c", "d"]))
        self.assertEqual(result.tokens, 3)

    def test_scripted_model(self):
        rounds = [[("call", "search_books", {"query": "x"}, "c1")], [("text", "Hel"), ("text", "lo")]]
        with ScriptedModel(rounds) as model:
            first = drive(llm.stream_round([{"role": "user", "content": "q"}], [TOOL], deadline=1.0))
            second = drive(llm.stream_round([{"x": 1}], [TOOL], deadline=1.0, clock=FakeClock()))
            with self.assertRaises(AssertionError):
                drive(llm.stream_round([], [TOOL], deadline=1.0))
        self.assertEqual(first[0], [])
        self.assertEqual(first[1].function_calls, [FunctionCall("c1", "search_books", '{"query": "x"}')])
        self.assertEqual(first[1].output_items[0]["arguments"], json.dumps({"query": "x"}))
        self.assertEqual(second[0], ["Hel", "lo"])
        self.assertEqual(second[1].output_items[0]["type"], "message")
        self.assertEqual((second[1].usage.input_tokens, second[1].usage.reasoning_tokens), (10, 3))
        self.assertEqual(model.inputs[0], [{"role": "user", "content": "q"}])
        self.assertEqual(model.tools[0], [TOOL])

    def test_scripted_reasoning_item_and_order(self):
        rounds = [[("reasoning", "r1"), ("call", "search_books", {"query": "x"}, "c1"), ("text", "a"), ("text", "b")]]
        with ScriptedModel(rounds, usage=Usage(1, 2, 3, 4)):
            _, result = drive(llm.stream_round([], [], deadline=1.0))
        self.assertEqual([i["type"] for i in result.output_items], ["reasoning", "function_call", "message"])
        self.assertEqual(result.output_items[0], {"type": "reasoning", "id": "r1", "summary": [],
                                                   "encrypted_content": "enc-r1"})
        self.assertEqual(result.output_items[2]["content"][0]["text"], "ab")
        self.assertEqual(result.text, "ab")
        self.assertEqual(result.usage, Usage(1, 2, 3, 4))

    def test_scripted_text_before_call_keeps_order(self):
        rounds = [[("text", "hi"), ("call", "t", {}, "c1"), ("reasoning", "r2")]]
        with ScriptedModel(rounds):
            _, result = drive(llm.stream_round([], [], deadline=1.0))
        self.assertEqual([i["type"] for i in result.output_items], ["message", "function_call", "reasoning"])

    def test_scripted_error_steps(self):
        for step, code in ((("timeout",), "timeout"), (("error",), "model_error")):
            with self.subTest(step=step), ScriptedModel([[step]]), self.assertRaises(LLMError) as ctx:
                drive(llm.stream_round([], [], deadline=1.0))
            self.assertEqual(ctx.exception.code, code)

    def test_scripted_refuse_and_incomplete(self):
        with ScriptedModel([[("refuse",)], [("incomplete",)]]):
            self.assertEqual(drive(llm.stream_round([], [], deadline=1.0))[1].status, "refused")
            self.assertEqual(drive(llm.stream_round([], [], deadline=1.0))[1].status, "incomplete")


def drive(gen):
    yielded = []
    while True:
        try:
            yielded.append(next(gen))
        except StopIteration as stop:
            return yielded, stop.value
