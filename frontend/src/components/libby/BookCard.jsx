import { useState } from "react"

import styles from "../../styles/components/libby.module.css"
import { useBookModal } from "../library/showbook/BookModalProvider.jsx"
import { COPY, statusLine } from "./libby.util.js"

// SEC-33: cover_url is only ever used as an <img src>, and only for http(s).
function safeCoverUrl(url) {
    try {
        const { protocol } = new URL(url);
        return protocol === "https:" || protocol === "http:" ? url : null;
    } catch {
        return null;
    }
}

export default function BookCard({ book }) {
    const { openBook } = useBookModal();
    const [gone, setGone] = useState(false);

    const cover = safeCoverUrl(book.cover_url);
    const label = book.item_type === "thesis" ? "Thesis" : "Book";

    const handleClick = async () => {
        const opened = await openBook(book.id);
        setGone(!opened);
    }

    return (
        <div>
            <button type="button" className={styles.card} onClick={handleClick}>
                {cover && (
                    <img
                        className={styles.cover}
                        src={cover}
                        alt=""
                        referrerPolicy="no-referrer"
                        loading="lazy"
                    />
                )}
                <span className={styles.cardBody}>
                    <strong>{book.title}</strong>
                    <span>{book.author}</span>
                    <span className={styles.cardMeta}>{label} · {statusLine(book.status)}</span>
                    {book.reason && <span className={styles.cardMeta}>{book.reason}</span>}
                </span>
            </button>
            {gone && <p className={styles.note}>{COPY.gone}</p>}
        </div>
    )
}
