import { useCallback, useEffect, useRef, useState } from "react";

import { streamLibbyChat } from "../../api/libby.js";
import { getAccessToken } from "../../pages/auth/auth.util.js";
import {
    COPY,
    HISTORY_BOOKS_MAX,
    HISTORY_REASON_MAX,
    HISTORY_TEXT_MAX,
    HISTORY_TURNS,
    MAX_CHARS,
    STORAGE_KEY,
    nextManilaMidnight,
} from "./libby.util.js";

const STORED_STATUSES = ["done", "refused"];

let idCounter = 0;
const newId = () => `m${Date.now().toString(36)}${(idCounter++).toString(36)}`;

// The owner is the signed-in account's id_number from the auth context; anything missing means "no owner".
const ownerKey = (owner) => (owner == null ? "" : String(owner));

// auth.util.logout() wipes storage before the redirect lands, so a missing token means the session is over
// even while the (in-memory) auth context still has the user.
function sessionAlive() {
    try {
        return Boolean(getAccessToken());
    } catch {
        return false;
    }
}

const isObjectArray = (v) => Array.isArray(v) && v.every(item => item && typeof item === "object");

function sanitizeMessages(list) {
    if (!Array.isArray(list)) return [];
    return list
        .filter(m => m && (m.role === "user" || m.role === "assistant")
            && typeof m.text === "string" && STORED_STATUSES.includes(m.status))
        .map(m => ({
            id: typeof m.id === "string" ? m.id : newId(),
            role: m.role,
            text: m.text.slice(0, HISTORY_TEXT_MAX),
            books: isObjectArray(m.books) ? m.books : [],
            citations: isObjectArray(m.citations) ? m.citations : [],
            status: m.status,
        }));
}

// SEC-34: stored chat is only restored for the user who created it.
function loadInitial(owner) {
    const empty = { owner, messages: [], restingUntil: 0, hidden: false };
    if (!owner) return empty;

    try {
        const raw = sessionStorage.getItem(STORAGE_KEY);
        if (!raw) return empty;
        const saved = JSON.parse(raw);
        if (!saved || saved.owner !== owner) {
            sessionStorage.removeItem(STORAGE_KEY);
            return empty;
        }
        const restingUntil = Number(saved.restingUntil) > Date.now() ? Number(saved.restingUntil) : 0;
        return {
            owner,
            messages: sanitizeMessages(saved.messages),
            restingUntil,
            hidden: saved.hidden === true,
        };
    } catch {
        try {
            sessionStorage.removeItem(STORAGE_KEY);
        } catch {
            // storage unavailable
        }
        return empty;
    }
}

// The cards an answer showed, as the server accepts them: only {id, reason}, at most 5, reason capped in code
// points like the server's. Anything else (e.g. from edited sessionStorage) is dropped so the history stays valid.
function shownBooks(books) {
    return (Array.isArray(books) ? books : [])
        .filter(b => b && Number.isSafeInteger(b.id) && b.id > 0)
        .slice(0, HISTORY_BOOKS_MAX)
        .map(b => ({
            id: b.id,
            reason: typeof b.reason === "string" ? Array.from(b.reason).slice(0, HISTORY_REASON_MAX).join("") : "",
        }));
}

function toHistory(messages) {
    return messages
        .filter(m => m.status === "done")
        .slice(-HISTORY_TURNS)
        .map(m => {
            const item = { role: m.role, text: m.text.slice(0, HISTORY_TEXT_MAX) };
            const books = m.role === "assistant" ? shownBooks(m.books) : [];
            return books.length ? { ...item, books } : item;
        });
}

const noop = () => Promise.resolve();
// What a hook instance shows once its owner no longer matches: nothing of either user's chat.
const STALE = Object.freeze({ messages: [], phase: "idle", send: noop, retry: noop, newChat: () => {}, hidden: true });

// `owner` comes from the auth context. One instance serves one owner: the caller remounts it (key) when the owner
// changes; until then an instance whose owner changed shows nothing, sends nothing and never writes.
export function useLibbyChat(owner) {
    const currentOwner = ownerKey(owner);
    const [initial] = useState(() => loadInitial(currentOwner));

    const [messages, setMessages] = useState(initial.messages);
    const [restingUntil, setRestingUntil] = useState(initial.restingUntil);
    const [hidden, setHidden] = useState(initial.hidden);
    const [phase, setPhase] = useState(initial.restingUntil ? "resting" : "idle");

    // Mirrors of state for use inside async callbacks; only written from handlers.
    const messagesRef = useRef(initial.messages);
    const phaseRef = useRef(initial.restingUntil ? "resting" : "idle");
    const restingRef = useRef(initial.restingUntil);
    const abortRef = useRef(null);

    const updateMessages = useCallback((fn) => {
        messagesRef.current = fn(messagesRef.current);
        setMessages(messagesRef.current);
    }, []);

    const changePhase = useCallback((next) => {
        phaseRef.current = next;
        setPhase(next);
    }, []);

    const changeResting = useCallback((value) => {
        restingRef.current = value;
        setRestingUntil(value);
    }, []);

    // Persist (never for a user without an id_number).
    useEffect(() => {
        // Skip if logged out or another user signed in since mount (SEC-34).
        if (!initial.owner || currentOwner !== initial.owner || !sessionAlive()) return;
        try {
            sessionStorage.setItem(STORAGE_KEY, JSON.stringify({
                owner: initial.owner,
                messages: messages
                    .filter(m => STORED_STATUSES.includes(m.status))
                    .map(m => ({ ...m, text: m.text.slice(0, HISTORY_TEXT_MAX) })),
                restingUntil,
                hidden,
            }));
        } catch {
            // storage full or unavailable: chat still works in memory
        }
    }, [initial.owner, currentOwner, messages, restingUntil, hidden]);

    // Leave Resting at the next Manila midnight.
    useEffect(() => {
        if (!restingUntil) return;
        const timer = setTimeout(() => {
            changeResting(0);
            if (phaseRef.current === "resting") changePhase("idle");
        }, Math.max(restingUntil - Date.now(), 0));
        return () => clearTimeout(timer);
    }, [restingUntil, changeResting, changePhase]);

    useEffect(() => () => {
        abortRef.current?.abort();
        abortRef.current = null;
    }, []);

    // The owner changed under this instance: stop the old owner's stream (nothing of it is shown or stored).
    useEffect(() => {
        if (currentOwner === initial.owner) return;
        abortRef.current?.abort();
        abortRef.current = null;
    }, [currentOwner, initial.owner]);

    const runTurn = useCallback(async (text, history, assistantId, userId) => {
        const ctrl = new AbortController();
        abortRef.current = ctrl;
        changePhase("thinking");

        const mine = () => abortRef.current === ctrl;
        const patch = (fields) => updateMessages(ms =>
            ms.map(m => m.id === assistantId ? { ...m, ...fields } : m));
        const markAnswered = () => updateMessages(ms =>
            ms.map(m => m.id === userId ? { ...m, status: "done" } : m));
        const dropPlaceholder = () => updateMessages(ms => ms.filter(m => m.id !== assistantId));
        let terminal = false;

        const onEvent = (name, data) => {
            if (!mine() || terminal) return;
            switch (name) {
                case "delta":
                    if (typeof data?.text !== "string") return;
                    updateMessages(ms => ms.map(m =>
                        m.id === assistantId ? { ...m, text: m.text + data.text } : m));
                    if (phaseRef.current === "thinking") changePhase("streaming");
                    break;
                case "books":
                    if (isObjectArray(data)) patch({ books: data });
                    break;
                case "citations":
                    if (isObjectArray(data)) patch({ citations: data });
                    break;
                case "done":
                    terminal = true;
                    patch({ status: "done" });
                    markAnswered();
                    changePhase("idle");
                    break;
                case "error":
                    terminal = true;
                    if (data?.code === "refused") {
                        patch({ status: "refused", text: COPY.refused, books: [], citations: [] });
                        markAnswered();
                        changePhase("idle");
                    } else {
                        dropPlaceholder();
                        changePhase("error");
                    }
                    break;
            }
        };

        const result = await streamLibbyChat({ message: text, history, signal: ctrl.signal, onEvent });
        if (!mine()) return;
        abortRef.current = null;

        if (result.ok) {
            if (!terminal) {
                dropPlaceholder();
                changePhase("error");
            }
            return;
        }

        const { status, code } = result;
        if (code === "aborted") {
            dropPlaceholder();
            changePhase("idle");
        } else if (status === 429) {
            dropPlaceholder();
            changeResting(nextManilaMidnight(Date.now()));
            changePhase("resting");
        } else if (status === 409) {
            // "busy": this user's last message is still being answered; "server_busy": every Libby slot is
            // taken. Neither spends a message, and the question stays pending so it can be sent again.
            const serverBusy = code === "server_busy";
            patch(serverBusy ? { status: "serverBusy", text: COPY.serverBusy } : { status: "busy", text: COPY.busy });
            changePhase("idle");
        } else if (status === 403 || status === 503) {
            dropPlaceholder();
            setHidden(true);
            changePhase("idle");
        } else if (status === 400 || status === 413) {
            // The same body can never succeed, so no Retry.
            patch({ status: "failed", text: COPY.error });
            changePhase("idle");
        } else {
            dropPlaceholder();
            changePhase("error");
        }
    }, [changePhase, changeResting, updateMessages]);

    const startTurn = useCallback((text, historySource, userId) => {
        const assistantId = newId();
        updateMessages(ms => [...ms, {
            id: assistantId, role: "assistant", text: "", books: [], citations: [], status: "streaming",
        }]);
        return runTurn(text, toHistory(historySource), assistantId, userId);
    }, [runTurn, updateMessages]);

    const send = useCallback((text) => {
        const trimmed = String(text ?? "").trim();
        if (!trimmed || trimmed.length > MAX_CHARS) return Promise.resolve();
        if (phaseRef.current !== "idle" && phaseRef.current !== "error") return Promise.resolve();

        const before = messagesRef.current;
        // "pending" until the turn is answered, so a failed question never becomes history.
        const userId = newId();
        updateMessages(ms => [...ms, {
            id: userId, role: "user", text: trimmed, books: [], citations: [], status: "pending",
        }]);
        return startTurn(trimmed, before, userId);
    }, [startTurn, updateMessages]);

    const retry = useCallback(() => {
        if (phaseRef.current !== "error") return Promise.resolve();
        const current = messagesRef.current;
        const last = current.at(-1);
        if (!last || last.role !== "user") return Promise.resolve();
        return startTurn(last.text, current.slice(0, -1), last.id);
    }, [startTurn]);

    const newChat = useCallback(() => {
        abortRef.current?.abort();
        abortRef.current = null;
        updateMessages(() => []);
        changePhase(restingRef.current > Date.now() ? "resting" : "idle");
    }, [changePhase, updateMessages]);

    if (currentOwner !== initial.owner) return STALE;
    return { messages, phase, send, retry, newChat, hidden };
}
