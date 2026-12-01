import { describe, it, expect, vi, beforeEach } from "vitest";

vi.mock("../users.js", () => ({ authFetch: vi.fn() }));

import { authFetch } from "../users.js";
import { createSSEParser, streamLibbyChat, libbyEnabled } from "../libby.js";

const enc = new TextEncoder();

function collect(opts) {
  const events = [];
  const parser = createSSEParser((name, data) => events.push([name, data]), opts);
  return { events, parser };
}

// A chunk that is an Error is thrown by that read() call.
function fakeStream(chunks) {
  const queue = chunks.map((c) => (typeof c === "string" ? enc.encode(c) : c));
  const reader = {
    read: vi.fn(async () => {
      if (!queue.length) return { done: true, value: undefined };
      const next = queue.shift();
      if (next instanceof Error) throw next;
      return { done: false, value: next };
    }),
    cancel: vi.fn(async () => {}),
  };
  const resp = { ok: true, status: 200, json: async () => ({}), body: { getReader: () => reader } };
  resp.reader = reader;
  return resp;
}

describe("createSSEParser", () => {
  it("parses two frames in one chunk", () => {
    const { events, parser } = collect();
    parser.push('event: delta\ndata: {"text":"a"}\n\nevent: done\ndata: {}\n\n');
    expect(events).toEqual([["delta", { text: "a" }], ["done", {}]]);
  });

  it("tolerates CRLF frames", () => {
    const { events, parser } = collect();
    parser.push('event: delta\r\ndata: {"text":"a"}\r\n\r\nevent: done\r\ndata: {}\r\n\r\n');
    expect(events.map((e) => e[0])).toEqual(["delta", "done"]);
  });

  it("frame split across chunks", () => {
    const { events, parser } = collect();
    parser.push("event: del");
    parser.push('ta\ndata: {"te');
    expect(events).toEqual([]);
    parser.push('xt":"hi"}\n\n');
    expect(events).toEqual([["delta", { text: "hi" }]]);
  });

  it("joins multiple data lines with newline", () => {
    const { events, parser } = collect();
    parser.push('event: delta\ndata: {"text":\ndata: "x"}\n\n');
    expect(events).toEqual([["delta", { text: "x" }]]);
  });

  it("ignores comments and unknown events", () => {
    const { events, parser } = collect();
    parser.push(': libby\n\nevent: ping\ndata: {}\n\nevent: delta\ndata: {"text":"ok"}\n\n');
    expect(events).toEqual([["delta", { text: "ok" }]]);
  });

  it("malformed JSON -> error, no throw", () => {
    const { events, parser } = collect();
    expect(() => parser.push("event: delta\ndata: {nope\n\n")).not.toThrow();
    expect(events).toEqual([["error", { code: "model_error" }]]);
    parser.push('event: delta\ndata: {"text":"late"}\n\n');
    expect(events).toHaveLength(1);
  });

  it("oversized frame -> error", () => {
    const { events, parser } = collect();
    expect(() => parser.push("data: " + "x".repeat(70000))).not.toThrow();
    expect(events).toEqual([["error", { code: "model_error" }]]);
  });

  it("truncated stream -> error network", () => {
    const { events, parser } = collect();
    parser.push('event: delta\ndata: {"text":"a"}\n\n');
    parser.end();
    expect(events).toEqual([["delta", { text: "a" }], ["error", { code: "network" }]]);
  });

  it("end after done adds nothing", () => {
    const { events, parser } = collect();
    parser.push("event: done\ndata: {}\n\n");
    parser.end();
    expect(events).toEqual([["done", {}]]);
  });

  it("nothing after done", () => {
    const { events, parser } = collect();
    parser.push('event: done\ndata: {}\n\nevent: delta\ndata: {"text":"x"}\n\n');
    parser.push('event: error\ndata: {"code":"timeout"}\n\n');
    expect(events).toEqual([["done", {}]]);
  });

  it("nothing after error", () => {
    const { events, parser } = collect();
    parser.push('event: error\ndata: {"code":"timeout"}\n\nevent: done\ndata: {}\n\n');
    expect(events).toEqual([["error", { code: "timeout" }]]);
  });
});

describe("streamLibbyChat", () => {
  beforeEach(() => {
    authFetch.mockReset();
  });

  it("multibyte char split across chunks", async () => {
    const bytes = enc.encode('event: delta\ndata: {"text":"ñ"}\n\nevent: done\ndata: {}\n\n');
    const i = bytes.indexOf(0xc3) + 1; // between the two bytes of the character
    authFetch.mockResolvedValue(fakeStream([bytes.slice(0, i), bytes.slice(i)]));
    const events = [];
    const res = await streamLibbyChat({
      message: "hi",
      history: [],
      onEvent: (n, d) => events.push([n, d]),
    });
    expect(res).toEqual({ ok: true });
    expect(events[0]).toEqual(["delta", { text: "ñ" }]);
  });

  it("posts exactly {message, history} as a string body", async () => {
    authFetch.mockResolvedValue(fakeStream(["event: done\ndata: {}\n\n"]));
    const history = [{ role: "user", text: "a" }];
    const signal = new AbortController().signal;
    await streamLibbyChat({ message: "hi", history, signal, onEvent: () => {} });
    const [url, opts] = authFetch.mock.calls[0];
    expect(url.endsWith("/libbyChat/")).toBe(true);
    expect(opts.method).toBe("POST");
    expect(opts.headers).toEqual({ "Content-Type": "application/json" });
    expect(typeof opts.body).toBe("string");
    expect(JSON.parse(opts.body)).toEqual({ message: "hi", history });
    expect(opts.signal).toBe(signal);
  });

  it("truncated stream reports network error via onEvent", async () => {
    authFetch.mockResolvedValue(fakeStream(['event: delta\ndata: {"text":"a"}\n\n']));
    const events = [];
    const res = await streamLibbyChat({
      message: "m",
      history: [],
      onEvent: (n, d) => events.push([n, d]),
    });
    expect(res).toEqual({ ok: true });
    expect(events.at(-1)).toEqual(["error", { code: "network" }]);
  });

  it("non-200 returns code", async () => {
    authFetch.mockResolvedValue({
      ok: false,
      status: 429,
      json: async () => ({ code: "libby_resting" }),
    });
    expect(await streamLibbyChat({ message: "m", history: [], onEvent: () => {} })).toEqual({
      ok: false,
      status: 429,
      code: "libby_resting",
    });
    authFetch.mockResolvedValue({
      ok: false,
      status: 500,
      json: async () => {
        throw new Error("not json");
      },
    });
    expect(await streamLibbyChat({ message: "m", history: [], onEvent: () => {} })).toEqual({
      ok: false,
      status: 500,
      code: "http_500",
    });
  });

  it("cancels the reader and stops reading after done", async () => {
    const resp = fakeStream(["event: done\ndata: {}\n\n", 'event: delta\ndata: {"text":"x"}\n\n']);
    authFetch.mockResolvedValue(resp);
    const events = [];
    const res = await streamLibbyChat({ message: "m", history: [], onEvent: (n, d) => events.push([n, d]) });
    expect(res).toEqual({ ok: true });
    expect(events).toEqual([["done", {}]]);
    expect(resp.reader.read).toHaveBeenCalledTimes(1);
    expect(resp.reader.cancel).toHaveBeenCalledTimes(1);
  });

  it("cancels the reader after an oversized frame", async () => {
    const resp = fakeStream(["data: " + "x".repeat(70000), "more"]);
    authFetch.mockResolvedValue(resp);
    const events = [];
    await streamLibbyChat({ message: "m", history: [], onEvent: (n, d) => events.push([n, d]) });
    expect(events).toEqual([["error", { code: "model_error" }]]);
    expect(resp.reader.cancel).toHaveBeenCalledTimes(1);
  });

  it("completed frame over 64 KB -> error model_error", async () => {
    const big = 'event: delta\ndata: {"text":"' + "x".repeat(70000) + '"}\n\n';
    authFetch.mockResolvedValue(fakeStream([big]));
    const events = [];
    await streamLibbyChat({ message: "m", history: [], onEvent: (n, d) => events.push([n, d]) });
    expect(events).toEqual([["error", { code: "model_error" }]]);
  });

  it("abort mid-stream -> aborted, no error event", async () => {
    const ac = new AbortController();
    const abortErr = new DOMException("aborted", "AbortError");
    const resp = fakeStream(['event: delta\ndata: {"text":"a"}\n\n', abortErr]);
    authFetch.mockResolvedValue(resp);
    const events = [];
    const p = streamLibbyChat({
      message: "m",
      history: [],
      signal: ac.signal,
      onEvent: (n, d) => events.push([n, d]),
    });
    ac.abort();
    expect(await p).toEqual({ ok: false, status: 0, code: "aborted" });
    expect(events.some((e) => e[0] === "error")).toBe(false);
  });

  it("read error mid-stream -> error network event", async () => {
    const resp = fakeStream(['event: delta\ndata: {"text":"a"}\n\n', new TypeError("network error")]);
    authFetch.mockResolvedValue(resp);
    const events = [];
    const res = await streamLibbyChat({ message: "m", history: [], onEvent: (n, d) => events.push([n, d]) });
    expect(res).toEqual({ ok: true });
    expect(events).toEqual([["delta", { text: "a" }], ["error", { code: "network" }]]);
  });

  it("200 with no body -> error network event, no throw", async () => {
    authFetch.mockResolvedValue({ ok: true, status: 200, json: async () => ({}), body: null });
    const events = [];
    const res = await streamLibbyChat({ message: "m", history: [], onEvent: (n, d) => events.push([n, d]) });
    expect(res).toEqual({ ok: true });
    expect(events).toEqual([["error", { code: "network" }]]);
  });

  it("abort -> aborted", async () => {
    const ac = new AbortController();
    ac.abort();
    authFetch.mockImplementation(async () => {
      throw new DOMException("aborted", "AbortError");
    });
    expect(
      await streamLibbyChat({ message: "m", history: [], signal: ac.signal, onEvent: () => {} })
    ).toEqual({ ok: false, status: 0, code: "aborted" });
  });

  it("fetch rejects -> network", async () => {
    authFetch.mockImplementation(async () => {
      throw new TypeError("Failed to fetch");
    });
    expect(await streamLibbyChat({ message: "m", history: [], onEvent: () => {} })).toEqual({
      ok: false,
      status: 0,
      code: "network",
    });
  });
});

describe("libbyEnabled", () => {
  it("reads VITE_LIBBY_ENABLED", () => {
    vi.stubEnv("VITE_LIBBY_ENABLED", "true");
    expect(libbyEnabled()).toBe(true);
    vi.stubEnv("VITE_LIBBY_ENABLED", "false");
    expect(libbyEnabled()).toBe(false);
    vi.stubEnv("VITE_LIBBY_ENABLED", "");
    expect(libbyEnabled()).toBe(false);
    vi.unstubAllEnvs();
  });
});
