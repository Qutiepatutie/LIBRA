import { authFetch } from "./users.js";

const API_URL = import.meta.env.VITE_API_URL;

const KNOWN_EVENTS = new Set(["delta", "books", "citations", "done", "error"]);

export function libbyEnabled() {
    return import.meta.env.VITE_LIBBY_ENABLED === "true";
}

// Incremental parser for the /libbyChat/ SSE stream (spec 5.1).
// Never throws; delivers at most one terminal event (done | error).
export function createSSEParser(onEvent, { maxFrameBytes = 65536 /* UTF-16 chars, approximates bytes */ } = {}) {
    let buffer = "";
    let finished = false;

    function emit(name, data) {
        if (finished) return;
        if (name === "done" || name === "error") finished = true;
        try {
            onEvent(name, data);
        } catch {
            // a consumer bug must not break stream parsing
        }
    }

    function handleFrame(frame) {
        let name = "message";
        const dataLines = [];
        for (const line of frame.split("\n")) {
            if (line === "" || line.startsWith(":")) continue;
            const sep = line.indexOf(":");
            const field = sep === -1 ? line : line.slice(0, sep);
            let value = sep === -1 ? "" : line.slice(sep + 1);
            if (value.startsWith(" ")) value = value.slice(1);
            if (field === "event") name = value;
            else if (field === "data") dataLines.push(value);
        }
        if (!KNOWN_EVENTS.has(name)) return;
        let data;
        try {
            data = JSON.parse(dataLines.join("\n"));
        } catch {
            emit("error", { code: "model_error" });
            return;
        }
        emit(name, data);
    }

    return {
        push(text) {
            if (finished) return;
            buffer = (buffer + text).replace(/\r\n/g, "\n");
            let idx;
            while (!finished && (idx = buffer.indexOf("\n\n")) !== -1) {
                const frame = buffer.slice(0, idx);
                buffer = buffer.slice(idx + 2);
                if (frame.length > maxFrameBytes) {
                    emit("error", { code: "model_error" });
                    return;
                }
                handleFrame(frame);
            }
            if (!finished && buffer.length > maxFrameBytes) {
                buffer = "";
                emit("error", { code: "model_error" });
            }
        },
        end() {
            if (!finished) emit("error", { code: "network" });
        },
        get finished() {
            return finished;
        },
    };
}

export async function streamLibbyChat({ message, history, signal, onEvent }) {
    let resp;
    try {
        resp = await authFetch(`${API_URL}/libbyChat/`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ message, history }),
            signal,
        });
    } catch {
        return { ok: false, status: 0, code: signal?.aborted ? "aborted" : "network" };
    }

    if (resp.status !== 200) {
        let code = `http_${resp.status}`;
        try {
            const body = await resp.json();
            if (body && typeof body.code === "string") code = body.code;
        } catch {
            // non-JSON body: keep the http_<status> code
        }
        return { ok: false, status: resp.status, code };
    }

    const parser = createSSEParser(onEvent);
    let reader = null;
    try {
        reader = resp.body.getReader();
        const decoder = new TextDecoder("utf-8");
        while (!parser.finished) {
            const { done, value } = await reader.read();
            if (done) break;
            parser.push(decoder.decode(value, { stream: true }));
        }
        parser.push(decoder.decode());
    } catch {
        if (signal?.aborted) return { ok: false, status: 0, code: "aborted" };
        // read failed mid-stream (or no body): end() reports a network error unless already terminal
    } finally {
        // release the connection after a terminal event, oversized frame or error
        try {
            await reader?.cancel();
        } catch {
            // already closed
        }
    }
    parser.end();
    return { ok: true };
}
