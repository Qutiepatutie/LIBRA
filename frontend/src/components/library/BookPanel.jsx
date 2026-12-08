import styles from "../../styles/library/bookpanel.module.css"

import info from "../../assets/pages/bookpanel/info-icon.svg"

export default function BookPanel({ setActiveBook, setShowBook, status = null, book, hover = true, key }) {
    const type = book.item_type;
    const programs = [
        "nursing",
        "pharmacy",
        "psychology"
    ];

    const program = programs.find(item =>
        book.description?.toLowerCase().includes(item)
    ) || "";
    
    return (
        <div
            className={`${styles.bookPanel} ${hover ? "" : styles.noHover}`}
            onClick={() => {
                if (!hover) return;
                setActiveBook(book);
                setShowBook(true);
            }}
            key={key}
        >
            <div className={styles.cover}>
                {book.item_type === "book" && (
                    book?.cover_url
                        ? <img src={book.cover_url} />
                        : <div className={styles.noCover}><p>No Cover</p></div>
                )}
                {status && 
                    <div className={styles.detailsPill}>
                        <p>Tap for details</p>
                        <img src={info} className={styles.icon} />
                    </div>
                }
                <div className={`${styles.info} ${styles[type]} ${styles[program]}`}>
                    <p className={styles.title}>{book?.title}</p>
                    <p className={styles.author}>by {book?.author}</p>
                </div>
            </div>
        </div>
    )
}