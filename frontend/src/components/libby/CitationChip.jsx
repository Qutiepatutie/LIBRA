import { useEffect, useState } from "react"

import styles from "../../styles/components/libby.module.css"

export default function CitationChip({ citation }) {
    const [open, setOpen] = useState(false);

    useEffect(() => {
        if (!open) return;
        const onKey = (e) => { if (e.key === "Escape") setOpen(false); };
        document.addEventListener("keydown", onKey);
        return () => document.removeEventListener("keydown", onKey);
    }, [open]);

    return (
        <>
            <button
                type="button"
                className={styles.citation}
                aria-expanded={open}
                onClick={() => setOpen(o => !o)}
            >
                {`${citation.section} ${citation.title}`}
            </button>
            {open && <p className={styles.popover} role="note">{citation.text}</p>}
        </>
    )
}
