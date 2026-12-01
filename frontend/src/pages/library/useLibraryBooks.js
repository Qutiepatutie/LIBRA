import { useState, useEffect, useCallback } from "react";
import { getBooks } from "../../api/books";
import { categories } from "./library.constants";
import { updateBook as updateBookUtil } from "./library.util";

export function useLibraryBooks() {
    const [books, setBooks] = useState({});
    const [searchedBooks, setSearchedBooks] = useState([]);

    const fetchBooks = useCallback(async () => {
        const fetchedBooks = await getBooks();
        console.log(fetchedBooks);

        const bookData = {};

        categories.forEach(({code}) => {
            bookData[code] = [];
        });

        fetchedBooks.data.map((book) => {
            const callNumber = book.call_number.substring(0,3).trim();

            if(bookData[callNumber]){
                bookData[callNumber].push(book);
            };
        });

        setBooks(bookData);
    }, []);
    
    useEffect(() => {
        fetchBooks();
    }, [fetchBooks]);

    const updateBook = useCallback((updatedBook, activeBook) => {
        setBooks(prev => updateBookUtil(prev, activeBook, updatedBook));
    }, []);

    function searchBooks(query, filters) {
        query = query.toLowerCase().trim();

        const allBooks = Object.values(books).flat();

        const filteredBooks = allBooks.filter(book => {
            const matchesQuery = !query ||
                book.title.toLowerCase().includes(query) ||
                book.author.toLowerCase().includes(query) ||
                book.isbn.trim() === query;

            const matchesType = !filters.type.length ||
                book.item_type === filters?.type[0]?.toLowerCase()


            const codes = categories
                .filter(category => filters.categories.includes(category.code))
                .map(category => category.code);

            const matchesCategory = !filters.categories.length ||
                codes.includes(book.call_number.split(".")[0]);

            return matchesQuery && matchesType && matchesCategory;
        });

        setSearchedBooks(filteredBooks);
    }

    return { books, setBooks, searchedBooks, updateBook, searchBooks, fetchBooks };
}