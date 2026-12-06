import styles from "../../styles/library/categorypanel.module.css"

import arrow from "../../assets/pages/library/arrow-right.svg"

import BookPanel from "./BookPanel";

import { useEffect, useRef, useState } from "react";

export default function CategoryPanel({ categories, books, setActiveCategory, setShowCategory, showBook, setShowBook, setActiveBook }) {

    const booksRefs = useRef({});
    const [overflow, setOverflow] = useState({});

    useEffect(() => {
        const checkOverflow = () => {
            const result = {};

            categories.forEach(({ code }) => {
                const el = booksRefs.current[code];

                if (el) {
                    result[code] = el.scrollWidth > el.clientWidth;
                }
            });

            setOverflow(result);
        };

        checkOverflow();
        window.addEventListener("resize", checkOverflow);

        return () => window.removeEventListener("resize", checkOverflow);
    }, [books, categories]);

    return (
        categories.map(({code, label}, index) => (
            <div
                key={code}
                className={styles.category}
            >
                <div className={styles.categoryHeader}>
                    <p className={styles.header}>
                        {code === "Thesis"
                            ? (
                                <span className={styles.code}>{code}</span>
                            ): (
                                <>
                                    <span className={styles.code}>{code}</span>
                                    <span className={styles.divider}> | </span>
                                    <span className={styles.label}>{label}</span>
                                </>
                        )}
                    </p>
                </div>

                <div
                    ref={(el) => (booksRefs.current[code] = el)}
                    className={`${styles.books} ${overflow[code] ? styles.overflow : ""}`} id={`books-${index}`}
                >
                    {!books[code]?.length
                        ? <p className={styles.noBooks}>No Books Available</p>
                        : (books[code]?.map((book, index) => {
                            return (
                                <BookPanel
                                    key={index}
                                    setActiveBook={setActiveBook}
                                    showBook={showBook}
                                    setShowBook={setShowBook}
                                    book={book}
                                />
                            )
                        }))
                    }

                    {/*FOR TESTING */}

                    {/* {!books[code]?.length
                        ? <p className={styles.noBooks}>No Books Available</p>
                        : (Array.from({length: 10}).map((book, index) => {
                            return (
                                <BookPanel
                                    key={index}
                                    setActiveBook={setActiveBook}
                                    showBook={showBook}
                                    setShowBook={setShowBook}
                                    book={book}
                                />
                            )
                        }))
                    }*/}
                    {overflow[code] && (
                        <div
                            className={styles.seeMoreContainer}
                            onClick={() => {
                                setActiveCategory(code);
                                setShowCategory(true);
                            }}
                        >
                            <div className={styles.seeMore}>
                                <img src={arrow} />
                            </div>
                            <div className={styles.text}>
                                <p>See more</p>
                            </div>
                        </div>
                    )}
                </div>
            </div>
        ))
    )
}
