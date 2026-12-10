import styles from "../../styles/components/libby.module.css"
import BookCard from "./BookCard.jsx"
import CitationChip from "./CitationChip.jsx"
import { COPY } from "./libby.util.js"

const STATUS_COPY = {
    busy: COPY.busy,
    serverBusy: COPY.serverBusy,
    refused: COPY.refused,
    failed: COPY.error,
};

// Model text and book fields are rendered as React text children only (SEC-32).
export default function LibbyMessage({ message }) {
    const text = STATUS_COPY[message.status] ?? message.text;
    const books = message.books ?? [];
    const citations = message.citations ?? [];

    if (!text && !books.length && !citations.length) return null;

    return (
        <div className={`${styles.message} ${message.role === "user" ? styles.user : ""}`}>
            {text && <p className={styles.bubble}>{text}</p>}
            {books.map((book) => <BookCard key={book.id} book={book} />)}
            {citations.length > 0 && (
                <div className={styles.citations}>
                    {citations.map((c) => <CitationChip key={c.section} citation={c} />)}
                </div>
            )}
        </div>
    )
}
