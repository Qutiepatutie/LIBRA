import { useEffect, useState } from "react";

import { getUserBorrowedBooks } from "../../../api/books.js";

export function useBorrowedBooks() {
    const [borrowedBooks, setBorrowedBooks] = useState([]);

    useEffect(() => {
        const fetchUserBorrowedBooks = async () => {
            const resp = await getUserBorrowedBooks();
            console.log(resp.books);

            setBorrowedBooks(
                resp.books.filter(book =>
                    !["Returned", "Cancelled"].includes(book.status)
                )
            );
        }

        fetchUserBorrowedBooks();
    }, []);

    return { borrowedBooks }; 
}