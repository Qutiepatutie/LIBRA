import { useEffect, useRef, useState } from "react"

import styles from "../../styles/components/libby.module.css"
import owl from "../../assets/pages/library/libby.svg"
import LibbyMessage from "./LibbyMessage.jsx"
import { COPY, COUNTER_FROM, MAX_CHARS, STARTER_CHIPS } from "./libby.util.js"

export default function LibbyPanel({ chat, onClose }) {
    const { messages, phase } = chat;
    const [draft, setDraft] = useState("");
    const endRef = useRef(null);

    useEffect(() => {
        endRef.current?.scrollIntoView?.({ block: "end" });
    }, [messages, phase]);

    const length = draft.trim().length;
    const busy = phase === "thinking" || phase === "streaming" || phase === "resting";
    const canSend = length > 0 && length <= MAX_CHARS && !busy;

    const submit = () => {
        if (!canSend) return;
        chat.send(draft);
        setDraft("");
    }

    const handleKeyDown = (e) => {
        if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent?.isComposing) {
            e.preventDefault();
            submit();
        }
    }

    return (
        <section className={styles.panel} aria-label="Libby">
            <div className={styles.header}>
                <span className={styles.title}>Libby</span>
                <button type="button" className={styles.headerButton} onClick={chat.newChat}>
                    New chat
                </button>
                <button type="button" className={styles.headerButton} onClick={onClose} aria-label="Close">
                    &times;
                </button>
            </div>

            <div className={styles.list}>
                {messages.length === 0 && (
                    <>
                        <p className={styles.greeting}>{COPY.greeting}</p>
                        {phase !== "resting" && (
                        <div className={styles.chips}>
                            {STARTER_CHIPS.map((chip) => (
                                <button
                                    key={chip}
                                    type="button"
                                    className={styles.chip}
                                    onClick={() => chat.send(chip)}
                                >
                                    {chip}
                                </button>
                            ))}
                        </div>
                        )}
                    </>
                )}

                {messages.map((m) => <LibbyMessage key={m.id} message={m} />)}

                {phase === "thinking" && (
                    <div className={styles.status} role="status">
                        <img className={styles.owl} src={owl} alt="" />
                        <span>Libby is thinking…</span>
                    </div>
                )}
                {phase === "error" && (
                    <div className={styles.error}>
                        <span>{COPY.error}</span>
                        <button type="button" onClick={chat.retry}>Retry</button>
                    </div>
                )}
                {phase === "resting" && <p className={styles.note}>{COPY.resting}</p>}
                <div ref={endRef} />
            </div>

            <div className={styles.footer}>
                <div className={styles.inputRow}>
                    <textarea
                        className={styles.input}
                        rows={2}
                        value={draft}
                        disabled={phase === "resting"}
                        placeholder="Ask Libby"
                        aria-label="Message"
                        onChange={(e) => setDraft(e.target.value)}
                        onKeyDown={handleKeyDown}
                    />
                    <button type="button" disabled={!canSend} onClick={submit}>Send</button>
                </div>
                {length >= COUNTER_FROM && (
                    <span className={`${styles.counter} ${length > MAX_CHARS ? styles.overLimit : ""}`}>
                        {length}/{MAX_CHARS}
                    </span>
                )}
                <small className={styles.note}>{COPY.notice}</small>
            </div>
        </section>
    )
}
