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
            const callNumber = Number(book.call_number.substring(0,3));

            const category = Math.max(1, Math.floor(callNumber / 100) * 100);

            const key = String(category).padStart(3, "0");
            
            const type = book.item_type.charAt(0).toUpperCase()
                + book.item_type.substring(1);

            if(bookData[key]){
                bookData[key].push(book);
            };
            
            if(bookData[type]){
                bookData[type].push(book);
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