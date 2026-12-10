import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { renderHook, act } from "@testing-library/react";

vi.mock("../../../api/libby.js", () => ({ streamLibbyChat: vi.fn() }));

import { streamLibbyChat } from "../../../api/libby.js";
import { logout } from "../../../pages/auth/auth.util.js";
import { useLibbyChat } from "../useLibbyChat.js";
import { STORAGE_KEY, COPY, nextManilaMidnight } from "../libby.util.js";

// Script a stream: events are [name, data] pairs; result is what streamLibbyChat resolves with.
function script(events, result = { ok: true }) {
  streamLibbyChat.mockImplementationOnce(async ({ onEvent }) => {
    events.forEach(([n, d]) => onEvent(n, d));
    return result;
  });
}
const DONE = ["done", {}];
const ok = (text = "ok") => script([["delta", { text }], DONE]);

const stored = () => JSON.parse(sessionStorage.getItem(STORAGE_KEY));
const lastCall = () => streamLibbyChat.mock.calls.at(-1)[0];

async function sendText(result, text) {
  await act(async () => {
    await result.current.send(text);
  });
}

// The owner comes from the auth context (passed in by the launcher); the access token marks a live session.
const OWNER = "A";
const mountAs = (owner) => renderHook(({ o }) => useLibbyChat(o), { initialProps: { o: owner } });

beforeEach(() => {
  sessionStorage.clear();
  localStorage.clear();
  sessionStorage.setItem("access", "token");
  streamLibbyChat.mockReset();
});
afterEach(() => {
  vi.useRealTimers();
});

describe("useLibbyChat", () => {
  it("happy path", async () => {
    const books = [{ id: 1, title: "T" }];
    const citations = [{ section: "5.1", title: "x", text: "y" }];
    script([["delta", { text: "Hel" }], ["delta", { text: "lo" }], ["books", books], ["citations", citations], DONE]);
    const { result } = renderHook(() => useLibbyChat(OWNER));
    await sendText(result, "hi");
    expect(result.current.phase).toBe("idle");
    expect(result.current.messages).toHaveLength(2);
    expect(result.current.messages[0]).toMatchObject({ role: "user", text: "hi", status: "done" });
    expect(result.current.messages[1]).toMatchObject({
      role: "assistant",
      text: "Hello",
      status: "done",
      books,
      citations,
    });
  });

  it("send posts trimmed text", async () => {
    ok();
    const { result } = renderHook(() => useLibbyChat(OWNER));
    await sendText(result, "﻿  hi  ");
    expect(lastCall().message).toBe("hi");
    expect(result.current.messages[0].text).toBe("hi");
  });

  it("history is last 10 done messages, text capped at 2000", async () => {
    const { result } = renderHook(() => useLibbyChat(OWNER));
    for (let i = 0; i < 7; i++) {
      ok("a".repeat(2500));
      await sendText(result, `q${i}`);
    }
    ok();
    await sendText(result, "final");
    const { history, message } = lastCall();
    expect(message).toBe("final");
    expect(history).toHaveLength(10);
    expect(history.every((h) => h.text.length <= 2000)).toBe(true);
    expect(history.at(-1)).toMatchObject({ role: "assistant" });
    expect(history.at(-1).text).toHaveLength(2000);
    expect(history[0].role).toBe("user");
    expect(Object.keys(history[0]).sort()).toEqual(["role", "text"]);
  });

  it("history carries the shown cards as {id, reason} on assistant items only", async () => {
    const card = (id, reason) => ({ id, title: `T${id}`, author: "A", item_type: "book", cover_url: null,
      status: { state: "available" }, reason });
    script([["delta", { text: "Here." }], ["books", [card(7, "Classic text"), card(8, "")]], DONE]);
    const { result } = renderHook(() => useLibbyChat(OWNER));
    await sendText(result, "algorithms");
    ok("No books this time.");
    await sendText(result, "and rules?");
    ok();
    await sendText(result, "why that one?");
    const { history } = lastCall();
    expect(history).toEqual([
      { role: "user", text: "algorithms" },
      { role: "assistant", text: "Here.", books: [{ id: 7, reason: "Classic text" }, { id: 8, reason: "" }] },
      { role: "user", text: "and rules?" },
      { role: "assistant", text: "No books this time." },
    ]);
  });

  it("history books are capped at 5, reasons at 120 characters, and bad entries dropped", async () => {
    const long = "😀".repeat(130);
    sessionStorage.setItem(STORAGE_KEY, JSON.stringify({
      owner: "A",
      messages: [
        { id: "u", role: "user", text: "q", status: "done", books: [{ id: 1, reason: "user books are never sent" }] },
        { id: "a", role: "assistant", text: "a", status: "done", books: [
          { id: "2", reason: "string id" }, { id: 2.5, reason: "fraction" }, { id: 0, reason: "zero" },
          { id: 1e300, reason: "huge" }, { id: true, reason: "bool" }, { reason: "no id" },
          { id: 3, reason: long }, { id: 4, reason: 5 }, { id: 5, reason: "r" }, { id: 6, reason: "r" },
          { id: 7, reason: "r" }, { id: 8, reason: "sixth valid" },
        ] },
      ],
    }));
    ok();
    const { result } = renderHook(() => useLibbyChat(OWNER));
    await sendText(result, "why?");
    const { history } = lastCall();
    expect(Object.keys(history[0]).sort()).toEqual(["role", "text"]);
    expect(history[1].books).toEqual([
      { id: 3, reason: "😀".repeat(120) }, { id: 4, reason: "" }, { id: 5, reason: "r" }, { id: 6, reason: "r" },
      { id: 7, reason: "r" },
    ]);
  });

  it("500 chars is sent, 501 is not; empty is not", async () => {
    ok();
    const { result } = renderHook(() => useLibbyChat(OWNER));
    await sendText(result, "x".repeat(501));
    await sendText(result, "   ");
    expect(streamLibbyChat).not.toHaveBeenCalled();
    await sendText(result, "x".repeat(500));
    expect(streamLibbyChat).toHaveBeenCalledTimes(1);
  });

  it("error then retry resends the same text once", async () => {
    script([["error", { code: "timeout" }]]);
    const { result } = renderHook(() => useLibbyChat(OWNER));
    await sendText(result, "hello");
    expect(result.current.phase).toBe("error");
    expect(result.current.messages).toHaveLength(1);
    ok("fine");
    await act(async () => {
      await result.current.retry();
    });
    expect(streamLibbyChat).toHaveBeenCalledTimes(2);
    expect(lastCall().message).toBe("hello");
    expect(lastCall().history).toEqual([]);
    expect(result.current.messages.map((m) => m.role)).toEqual(["user", "assistant"]);
    expect(result.current.phase).toBe("idle");
  });

  it("network failure goes to error phase with retry", async () => {
    streamLibbyChat.mockResolvedValueOnce({ ok: false, status: 0, code: "network" });
    const { result } = renderHook(() => useLibbyChat(OWNER));
    await sendText(result, "hello");
    expect(result.current.phase).toBe("error");
    expect(result.current.messages).toHaveLength(1);
  });

  it("refused shows refused copy, no retry phase", async () => {
    script([["delta", { text: "partial" }], ["error", { code: "refused" }]]);
    const { result } = renderHook(() => useLibbyChat(OWNER));
    await sendText(result, "bad");
    expect(result.current.phase).toBe("idle");
    expect(result.current.messages.at(-1)).toMatchObject({ status: "refused", text: COPY.refused });
  });

  it("partial text is discarded on error", async () => {
    script([["delta", { text: "partial" }], ["error", { code: "model_error" }]]);
    const { result } = renderHook(() => useLibbyChat(OWNER));
    await sendText(result, "q");
    expect(result.current.messages.some((m) => m.text === "partial")).toBe(false);
  });

  it("429 -> resting until Manila midnight, survives remount, then idle", async () => {
    vi.useFakeTimers();
    vi.setSystemTime(Date.parse("2026-12-01T10:00:00Z"));
    streamLibbyChat.mockResolvedValueOnce({ ok: false, status: 429, code: "libby_resting" });
    const first = renderHook(() => useLibbyChat(OWNER));
    await sendText(first.result, "hi");
    const until = nextManilaMidnight(Date.now());
    expect(first.result.current.phase).toBe("resting");
    expect(stored().restingUntil).toBe(until);
    first.unmount();

    const second = renderHook(() => useLibbyChat(OWNER));
    expect(second.result.current.phase).toBe("resting");
    await sendText(second.result, "again");
    expect(streamLibbyChat).toHaveBeenCalledTimes(1);

    await act(async () => {
      vi.advanceTimersByTime(until - Date.now() + 1);
    });
    expect(second.result.current.phase).toBe("idle");
  });

  it("409 busy", async () => {
    streamLibbyChat.mockResolvedValueOnce({ ok: false, status: 409, code: "busy" });
    const { result } = renderHook(() => useLibbyChat(OWNER));
    await sendText(result, "hi");
    expect(result.current.phase).toBe("idle");
    expect(result.current.messages.at(-1)).toMatchObject({ status: "busy", text: COPY.busy });
  });

  it("409 server_busy shows its own note and changes nothing else", async () => {
    streamLibbyChat.mockResolvedValueOnce({ ok: false, status: 409, code: "server_busy" });
    const { result } = renderHook(() => useLibbyChat(OWNER));
    await sendText(result, "hi");
    expect(result.current.phase).toBe("idle");
    expect(result.current.hidden).toBe(false);
    expect(COPY.serverBusy).toBe("Libby is busy right now. Try again in a moment.");
    expect(result.current.messages.at(-1)).toMatchObject({ status: "serverBusy", text: COPY.serverBusy });
    expect(result.current.messages.find((m) => m.text === "hi").status).toBe("pending");
    // sending again is allowed straight away (no resting, no cap change)
    ok("fine");
    await sendText(result, "hi again");
    expect(result.current.messages.at(-1)).toMatchObject({ status: "done", text: "fine" });
  });

  it.each([403, 503])("%i hides", async (status) => {
    streamLibbyChat.mockResolvedValueOnce({ ok: false, status, code: "x" });
    const { result } = renderHook(() => useLibbyChat(OWNER));
    await sendText(result, "hi");
    expect(result.current.hidden).toBe(true);
  });

  it("hidden persists across remount", async () => {
    streamLibbyChat.mockResolvedValueOnce({ ok: false, status: 503, code: "disabled" });
    const first = renderHook(() => useLibbyChat(OWNER));
    await sendText(first.result, "hi");
    first.unmount();
    const second = renderHook(() => useLibbyChat(OWNER));
    expect(second.result.current.hidden).toBe(true);
  });

  it("owner mismatch discards stored chat", () => {
    sessionStorage.setItem(
      STORAGE_KEY,
      JSON.stringify({
        owner: "B",
        messages: [{ id: "1", role: "user", text: "secret", books: [], citations: [], status: "done" }],
        restingUntil: 0,
        hidden: false,
      })
    );
    const { result } = renderHook(() => useLibbyChat(OWNER));
    expect(result.current.messages).toEqual([]);
    expect(stored().owner).toBe("A");
    expect(JSON.stringify(stored())).not.toContain("secret");
  });

  it("unparsable stored JSON is discarded", () => {
    sessionStorage.setItem(STORAGE_KEY, "{nope");
    const { result } = renderHook(() => useLibbyChat(OWNER));
    expect(result.current.messages).toEqual([]);
  });

  it("restores the same owner's chat; only done/refused stored", async () => {
    ok("answer");
    const first = renderHook(() => useLibbyChat(OWNER));
    await sendText(first.result, "q1");
    streamLibbyChat.mockResolvedValueOnce({ ok: false, status: 409, code: "busy" });
    await sendText(first.result, "q2");
    expect(stored().messages.every((m) => ["done", "refused"].includes(m.status))).toBe(true);
    first.unmount();
    const second = renderHook(() => useLibbyChat(OWNER));
    // q2 was never answered (409), so it is not restored
    expect(second.result.current.messages.map((m) => m.text)).toEqual(["q1", "answer"]);
  });

  it("newChat clears messages", async () => {
    ok();
    const { result } = renderHook(() => useLibbyChat(OWNER));
    await sendText(result, "hi");
    act(() => result.current.newChat());
    expect(result.current.messages).toEqual([]);
    expect(result.current.phase).toBe("idle");
    expect(stored().messages).toEqual([]);
  });

  it("newChat keeps an active resting period", async () => {
    streamLibbyChat.mockResolvedValueOnce({ ok: false, status: 429, code: "libby_resting" });
    const { result } = renderHook(() => useLibbyChat(OWNER));
    await sendText(result, "hi");
    act(() => result.current.newChat());
    expect(result.current.phase).toBe("resting");
    expect(result.current.messages).toEqual([]);
  });

  it("logout leaves no libby key", async () => {
    ok();
    const { result } = renderHook(() => useLibbyChat(OWNER));
    await sendText(result, "hi");
    expect(sessionStorage.getItem(STORAGE_KEY)).not.toBeNull();
    vi.stubGlobal("location", { href: "" });
    logout();
    vi.unstubAllGlobals();
    expect(Object.keys(sessionStorage).filter((k) => k.startsWith("libby:"))).toEqual([]);
  });

  it("null owner does not persist", async () => {
    ok();
    const { result } = renderHook(() => useLibbyChat(null));
    await sendText(result, "hi");
    expect(result.current.messages).toHaveLength(2);
    expect(sessionStorage.getItem(STORAGE_KEY)).toBeNull();
  });

  it("reload (remount) with the same owner restores the chat", async () => {
    ok("answer");
    const first = mountAs("A");
    await sendText(first.result, "q1");
    first.unmount();
    const second = mountAs("A");
    expect(second.result.current.messages.map((m) => m.text)).toEqual(["q1", "answer"]);
  });

  it.each([[""], [null], [undefined]])("empty owner %j never saves or restores", async (owner) => {
    const seeded = JSON.stringify({
      owner: "",
      messages: [{ id: "1", role: "user", text: "secret", books: [], citations: [], status: "done" }],
      restingUntil: 0,
      hidden: false,
    });
    sessionStorage.setItem(STORAGE_KEY, seeded);
    const { result } = mountAs(owner);
    expect(result.current.messages).toEqual([]);
    ok();
    await sendText(result, "hi");
    act(() => result.current.newChat());
    expect(sessionStorage.getItem(STORAGE_KEY)).toBe(seeded);
  });

  it("a stale id_number left in storage has no effect", async () => {
    sessionStorage.setItem("id_number", "B");
    localStorage.setItem("id_number", "B");
    ok("answer");
    const first = mountAs("A");
    await sendText(first.result, "q1");
    expect(stored().owner).toBe("A");
    first.unmount();
    expect(mountAs("A").result.current.messages.map((m) => m.text)).toEqual(["q1", "answer"]);

    // and it never stands in for a missing owner
    sessionStorage.setItem("id_number", "A");
    const anon = mountAs("");
    expect(anon.result.current.messages).toEqual([]);
    ok();
    await sendText(anon.result, "hi");
    expect(stored().owner).toBe("A");
    expect(stored().messages.map((m) => m.text)).toEqual(["q1", "answer"]);
  });

  it("owner change while mounted never shows or writes the other owner's chat", async () => {
    ok("answer");
    const view = mountAs("A");
    await sendText(view.result, "q1");
    view.rerender({ o: "B" });
    expect(view.result.current.messages).toEqual([]);
    await sendText(view.result, "from B");
    expect(streamLibbyChat).toHaveBeenCalledTimes(1);
    expect(stored().owner).toBe("A");
    expect(stored().messages.map((m) => m.text)).toEqual(["q1", "answer"]);
  });

  it("no write-back once the access token is gone", async () => {
    ok();
    const { result } = mountAs("A");
    expect(stored().messages).toEqual([]);
    sessionStorage.removeItem("access");
    await sendText(result, "hi");
    expect(stored().messages).toEqual([]);
  });

  it("non-array books/citations are ignored", async () => {
    script([
      ["delta", { text: "a" }],
      ["books", {}],
      ["books", "x"],
      ["citations", [1, null]],
      ["citations", "x"],
      DONE,
    ]);
    const { result } = renderHook(() => useLibbyChat(OWNER));
    await sendText(result, "hi");
    expect(result.current.messages.at(-1)).toMatchObject({ books: [], citations: [], text: "a" });
  });

  it.each([
    [400, "message_too_long"],
    [413, "too_large"],
  ])("%i is not retryable", async (status, code) => {
    streamLibbyChat.mockResolvedValueOnce({ ok: false, status, code });
    const { result } = renderHook(() => useLibbyChat(OWNER));
    await sendText(result, "hi");
    expect(result.current.phase).toBe("idle");
    expect(result.current.messages.at(-1)).toMatchObject({ status: "failed", text: COPY.error });
    await act(async () => {
      await result.current.retry();
    });
    expect(streamLibbyChat).toHaveBeenCalledTimes(1);
  });

  it("aborted result is ignored", async () => {
    streamLibbyChat.mockResolvedValueOnce({ ok: false, status: 0, code: "aborted" });
    const { result } = renderHook(() => useLibbyChat(OWNER));
    await sendText(result, "hi");
    expect(result.current.phase).toBe("idle");
    expect(result.current.messages.map((m) => m.role)).toEqual(["user"]);
  });

  it("newChat mid-stream aborts and ignores the late result", async () => {
    let finish;
    streamLibbyChat.mockImplementationOnce(
      ({ onEvent, signal }) =>
        new Promise((resolve) => {
          onEvent("delta", { text: "x" });
          finish = () => resolve(signal.aborted ? { ok: false, status: 0, code: "aborted" } : { ok: true });
        })
    );
    const { result } = renderHook(() => useLibbyChat(OWNER));
    let p;
    act(() => {
      p = result.current.send("hi");
    });
    expect(result.current.phase).toBe("streaming");
    act(() => result.current.newChat());
    await act(async () => {
      finish();
      await p;
    });
    expect(result.current.phase).toBe("idle");
    expect(result.current.messages).toEqual([]);
  });

  describe("F3 follow-up", () => {
    // A stream the test finishes by hand.
    function openStream() {
      const handle = {};
      streamLibbyChat.mockImplementationOnce(
        ({ onEvent }) =>
          new Promise((resolve) => {
            handle.emit = onEvent;
            handle.finish = () => resolve({ ok: true });
          })
      );
      return handle;
    }
    const libbyKeys = () => Object.keys(sessionStorage).filter((k) => k.startsWith("libby:"));
    const failWith = (status, code) => streamLibbyChat.mockResolvedValueOnce({ ok: false, status, code });

    it("no write-back after logout (late stream events)", async () => {
      const stream = openStream();
      const { result } = renderHook(() => useLibbyChat(OWNER));
      let p;
      act(() => {
        p = result.current.send("hi");
      });
      vi.stubGlobal("location", { href: "" });
      logout();
      vi.unstubAllGlobals();
      expect(libbyKeys()).toEqual([]);
      await act(async () => {
        stream.emit("delta", { text: "late" });
        stream.emit("done", {});
        stream.finish();
        await p;
      });
      expect(libbyKeys()).toEqual([]);
    });

    it("no write-back after logout (newChat)", async () => {
      ok();
      const { result } = renderHook(() => useLibbyChat(OWNER));
      await sendText(result, "hi");
      vi.stubGlobal("location", { href: "" });
      logout();
      vi.unstubAllGlobals();
      act(() => result.current.newChat());
      expect(libbyKeys()).toEqual([]);
    });

    it("never writes to localStorage", async () => {
      localStorage.clear();
      const spy = vi.spyOn(Storage.prototype, "setItem");
      ok();
      const { result } = renderHook(() => useLibbyChat(OWNER));
      await sendText(result, "hi");
      failWith(503, "disabled");
      await sendText(result, "again");
      act(() => result.current.newChat());
      expect(spy).toHaveBeenCalled();
      expect(spy.mock.contexts.every((ctx) => ctx !== localStorage)).toBe(true);
      expect(localStorage.length).toBe(0);
      spy.mockRestore();
    });

    it.each([
      ["error event", () => script([["error", { code: "timeout" }]])],
      ["429", () => failWith(429, "libby_resting")],
      ["409", () => failWith(409, "busy")],
      ["409 server_busy", () => failWith(409, "server_busy")],
      ["400", () => failWith(400, "bad_request")],
      ["413", () => failWith(413, "too_large")],
      ["403", () => failWith(403, "forbidden")],
      ["503", () => failWith(503, "disabled")],
    ])("failed turn (%s) is marked pending and kept out of later history", async (_name, fail) => {
      const { result } = renderHook(() => useLibbyChat(OWNER));
      fail();
      await sendText(result, "unanswered");
      expect(result.current.messages.find((m) => m.text === "unanswered").status).toBe("pending");
      if (result.current.phase === "resting") return; // cannot send until tomorrow
      ok("fine");
      await sendText(result, "next");
      expect(lastCall().message).toBe("next");
      expect(lastCall().history).toEqual([]);
    });

    it("retry resends the pending message once and marks it answered", async () => {
      const { result } = renderHook(() => useLibbyChat(OWNER));
      script([["error", { code: "timeout" }]]);
      await sendText(result, "hello");
      expect(result.current.messages[0].status).toBe("pending");
      ok("fine");
      await act(async () => {
        await result.current.retry();
      });
      expect(result.current.messages.filter((m) => m.role === "user")).toHaveLength(1);
      expect(result.current.messages[0].status).toBe("done");
      ok("next");
      await sendText(result, "again");
      expect(lastCall().history.map((h) => h.text)).toEqual(["hello", "fine"]);
    });
  });

  it("aborts on unmount", async () => {
    let signal;
    streamLibbyChat.mockImplementationOnce(({ signal: s }) => {
      signal = s;
      return new Promise(() => {});
    });
    const { result, unmount } = renderHook(() => useLibbyChat(OWNER));
    act(() => {
      result.current.send("hi");
    });
    expect(signal.aborted).toBe(false);
    unmount();
    expect(signal.aborted).toBe(true);
  });
});
