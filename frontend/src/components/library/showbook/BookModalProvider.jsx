import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react"

import { getBooks, getAllBorrowers } from "../../../api/books.js"
import { useLocation } from "react-router-dom"
import ShowBook from "./ShowBook.jsx"

const BookModalContext = createContext(null);

// Owns the view-book modal so any page (Library, Libby cards) can open it.
export function BookModalProvider({ children }) {

    const [activeBook, setActiveBook] = useState(null);
    const [showBook, setShowBook] = useState(false);
    const [allBorrowers, setAllBorrowers] = useState([]);

    // An open modal belongs to the page it was opened on: close it on navigation.
    const { pathname } = useLocation();
    const [modalPath, setModalPath] = useState(pathname);
    if (modalPath !== pathname) {
        setModalPath(pathname);
        setShowBook(false);
    }

    const activeBookRef = useRef(null);
    useEffect(() => {
        activeBookRef.current = activeBook;
    }, [activeBook]);

    const listeners = useRef(new Set());
    const borrowersPromise = useRef(null);

    const onBooksChanged = useCallback((fn) => {
        listeners.current.add(fn);
        return () => listeners.current.delete(fn);
    }, []);

    const notify = useCallback((event) => {
        listeners.current.forEach(fn => fn(event));
    }, []);

    // Fetched once, on the first open, so pages that never open a book pay nothing.
    const loadBorrowers = useCallback(() => {
        if (!borrowersPromise.current) {
            borrowersPromise.current = getAllBorrowers().then(resp => {
                if (Array.isArray(resp?.data)) setAllBorrowers(resp.data);
            });
        }
        return borrowersPromise.current;
    }, []);

    // Whatever path opened the modal (openBook or the raw setters), borrowers must be loaded.
    useEffect(() => {
        if (showBook) loadBorrowers();
    }, [showBook, loadBorrowers]);

    const openBook = useCallback(async (idOrBook) => {
        let book = idOrBook;

        if (!(book && typeof book === "object" && Array.isArray(book.copies))) {
            const resp = await getBooks();
            const list = Array.isArray(resp?.data) ? resp.data : [];
            book = list.find(b => b.id === Number(idOrBook));
            if (!book) return false;
        }

        await loadBorrowers();
        setActiveBook(book);
        setShowBook(true);
        return true;
    }, [loadBorrowers]);

    // Latest copy of the open title so copy counts refresh after a borrow.
    const refreshBooks = useCallback(async () => {
        const resp = await getBooks();
        const list = Array.isArray(resp?.data) ? resp.data : [];
        const current = activeBookRef.current;

        if (current) {
            const fresh = list.find(b => b.id === current.id);
            if (fresh) {
                setActiveBook(fresh);
            } else {
                setShowBook(false);
            }
        }

        notify({ type: "refresh" });
    }, [notify]);

    const onConfirmEdit = useCallback((updatedBook) => {
        const previous = activeBookRef.current;
        setActiveBook(updatedBook);
        notify({ type: "edited", book: updatedBook, previous });
    }, [notify]);

    const value = useMemo(() => ({
        openBook,
        setActiveBook,
        setShowBook,
        showBook,
        onBooksChanged,
    }), [openBook, showBook, onBooksChanged]);

    return (
        <BookModalContext.Provider value={value}>
            {children}
            {showBook && activeBook && (
                <ShowBook
                    key={activeBook.id}
                    currBook={activeBook}
                    onConfirmEdit={onConfirmEdit}
                    showBook={showBook}
                    setShowBook={setShowBook}
                    setActiveBook={setActiveBook}
                    allBorrowers={allBorrowers}
                    setAllBorrowers={setAllBorrowers}
                    refreshBooks={refreshBooks}
                />
            )}
        </BookModalContext.Provider>
    )
}

// eslint-disable-next-line react-refresh/only-export-components
export function useBookModal() {
    const ctx = useContext(BookModalContext);
    if (!ctx) throw new Error("useBookModal must be used inside BookModalProvider");
    return ctx;
}
