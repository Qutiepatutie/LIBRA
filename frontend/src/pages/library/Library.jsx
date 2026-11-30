import styles from "../../styles/library/library.module.css"

import { useState, useEffect } from "react"
import { SearchBar, Selector } from "../../components/ui/Inputs.jsx"

import close from "../../assets/close-icon.svg"
import trash from "../../assets/pages/library/trash-x.svg"

import CategoryPanel from "../../components/library/CategoryPanel.jsx"
import ExpandedCategory from "../../components/library/ExpandedCategory.jsx"
import ShowBook from "../../components/library/showbook/ShowBook.jsx"
import BookPanel from "../../components/library/BookPanel.jsx"

import { categories, initialFilters } from "./library.constants.js"
import { useLibraryBooks } from "./useLibraryBooks.js"
import { useBorrowers } from "../../hooks/useBorrowers.js"
import CustomButton from "../../components/ui/CustomButton.jsx"

export default function Library() {

    const { books,
            searchedBooks,
            updateBook,
            searchBooks,
            fetchBooks } = useLibraryBooks();
    
    const { allBorrowers, setAllBorrowers } = useBorrowers();

    const [searchQuery, setSearchQuery] = useState("");
    const [filters, setFilters] = useState(initialFilters);
    const [searching, setSearching] = useState(false);

    const [activeCategory, setActiveCategory] = useState("");
    const [showCategory, setShowCategory] = useState(false);    

    const [activeBook, setActiveBook] = useState("");
    const [showBook, setShowBook] = useState(false);

    // Latest copy of the open title, so copy counts refresh after fetchBooks.
    const liveBook = (activeBook
        && Object.values(books).flat().find(b => b.id === activeBook.id))
        || activeBook;

    const handleUpdateBook = (updatedBook) => {
        updateBook(updatedBook, activeBook);
        setActiveBook(updatedBook);
    }

    function search(data = filters) {
        searchBooks(searchQuery, data);
        setSearching(true);    
    }

    const handleSearchBooks = () => {
        console.log(hasFilters);
        
        if(!searchQuery.trim() && !hasFilters){
            setSearching(false);
            return;
        }

        search();
    }
    const hasFilters = Object.values(filters).some(
        value => value.length > 0
    );

    const handleFilters = (e, field) => {
        const value = categories.find(category => category.code === e.target.value)?.code;

        if (!value && !e.target.value) return;
        
        setFilters(prev => {
            if(prev[field].includes(value) || (prev.categories.length === 3 && field === "categories")) {
                return prev;
            }

            const filtered = {
                ...prev,
                [field]: field === "categories"
                    ? [...prev[field], value]
                    : [e.target.value]
            }

            search(filtered);
            
            return filtered;
        })
    }

    const removeFilter = (field, value) => {
        setFilters(prev => {

            const removed = {
                ...prev,
                [field]: prev[field].filter(item => item !== value)
            } 

            search(removed);
            
            return removed;
        });
    }

    useEffect(() => {
        if (!searchQuery && !hasFilters) {
            setSearching(false);
        }  
    }, [searchQuery, hasFilters])

    let content;
    if(searching){
        content = 
            searchedBooks.length 
            ? searchedBooks.map((book) => (
                    <BookPanel 
                        key={book.ISBN}
                        setActiveBook={setActiveBook}
                        showBook={showBook}
                        setShowBook={setShowBook}
                        book={book}
                    />
                ))
             : <h1 className={styles.noBooks}>No Books Found</h1>
    } else {
        content =
            <CategoryPanel
                categories={categories}
                books={books}
                setActiveCategory={setActiveCategory}
                setShowCategory={setShowCategory}
                showBook={showBook}
                setShowBook={setShowBook}
                setActiveBook={setActiveBook}    
             />
    }


    return (
        <div className={styles.library}>
            <form
                className={styles.header}
                onSubmit={(e) => {
                    e.preventDefault();
                    handleSearchBooks();
                }}
            >
                <div>
                    <SearchBar
                        name="search"
                        value={searchQuery}
                        label="Find all the literatures you want in just one search"
                        placeholder="Search title, author, ISBN"
                        onChange={(e) => setSearchQuery(e.target.value)}
                        onClick={handleSearchBooks}
                    />
                </div>
                <div className={styles.filtersContainer}>
                    <div className={styles.selectors}>
                        <div className={styles.categories}>
                            <Selector
                                placeholder="Category"
                                options={categories}
                                height={"1.5em"}
                                border={false}
                                onChange={(e) => handleFilters(e, "categories")}
                            />
                        </div>
        
                        <div className={styles.type}>
                            <Selector
                                placeholder="Type"
                                options={["Book", "Thesis"]}
                                height={"1.5em"}
                                border={false}
                                onChange={(e) => handleFilters(e, "type")}
                            />
                        </div>
    
                        <div className={styles.reset}>
                            {(filters.categories.length !== 0 || filters.type.length !== 0) && (
                                <CustomButton
                                    type="reset"
                                    value={<img src={trash} />}
                                    onClick={() => setFilters(initialFilters)}
                                    action="delete"
                                />
                            )}
                        </div>
                    </div>
                    <div className={styles.activeFilters}>
                        {(!filters?.categories?.length == 0 || !filters?.type?.length == 0) && 
                            Object.entries(filters).map(([key, value]) => {
                                if (value.length === 0) return;
    
                                const label = key === "categories"
                                    ? value.length > 1 ? "Categories" : "Category"
                                    : "Type";
                                
                                return (
                                    <div key={key} className={styles.filter}>
                                        <p>{label}</p>:
                                        {value.map(value => (
                                            <span key={value}>
                                                {value}
                                                <img
                                                    src={close}
                                                    className={styles.remove}
                                                    onClick={() => removeFilter(key, value)}
                                                />
                                            </span>
                                        ))}
                                    </div>
                                )
                            })
                        }
                    </div>
                </div>
            </form>
            <div className={`${styles.content} ${searching 
                    ? !searchedBooks.length ? "" : styles.searching 
                    : ""
                }`
            }>
                {content}
            </div>

            <ExpandedCategory
                showCategory={showCategory}
                setShowCategory={setShowCategory}
                categories={categories}
                activeCategory={activeCategory}
                books={books[activeCategory]}
                setActiveBook={setActiveBook}    
                showBook={showBook}
                setShowBook={setShowBook}
            />
            
            {showBook && (
                <ShowBook 
                    key={liveBook.id}
                    setShowBook={setShowBook}
                    setActiveBook={setActiveBook}
                    currBook={liveBook}
                    onConfirmEdit={handleUpdateBook}
                    refreshBooks={fetchBooks}
                    allBorrowers={allBorrowers}
                    setAllBorrowers={setAllBorrowers}
                />
            )}
      </div>
    )
}