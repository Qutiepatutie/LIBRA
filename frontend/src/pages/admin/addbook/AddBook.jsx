import styles from "../../../styles/adminPages/addbook.module.css"

import { useState, useEffect, useRef } from "react"
import Toast from "../../../components/ui/Toast.jsx"

import {
    TextInput, 
    DescriptionInput,
    Selector
} from "../../../components/ui/Inputs.jsx"
import CustomButton from "../../../components/ui/CustomButton.jsx"
import { categories } from "../../library/library.constants.js"
import { 
    initialFormValues,
    initialFormErrors,
    labelToName,
    thesisHiddenFields
} from "./addbook.constants.js"
import { generateCallNumber } from "./addbook.util.js"

import { useAddBook } from "./useAddBook.js"

const isThesisType = (itemType) => itemType === "thesis";

const getRequiredFields = (itemType) => Object.keys(initialFormErrors).filter(field => (
    !isThesisType(itemType) || !thesisHiddenFields.includes(field)
));

export default function AddBook() {

    const {
        isAutofilling,
        isSubmitting,
        bookData,
        toastMessage,
        setToastMessage,
        setBookData,
        autofill,
        addBook,
    } = useAddBook();

    const isThesis = isThesisType(bookData.item_type);

    const [valueErrors, setValueErrors] = useState(initialFormErrors);
    const [autofilled, setAutofilled] = useState(false);

    const [showToast, setShowToast] = useState(false);

    const [coverImage, setCoverImage] = useState(null);
    const [coverPreview, setCoverPreview] = useState("");
    
    const coverInputRef = useRef(null);
    const lastISBNRef = useRef("");

    const notify = () => {
        setShowToast(true);
        setTimeout(() => setShowToast(false), 2000);
    }

    useEffect(() => {
        if(!autofilled) return;

        const required = getRequiredFields(bookData.item_type);

        setValueErrors(prev => {
            const next = { ...prev };

            for(const key in initialFormErrors) {
                next[key] = required.includes(key) && !String(bookData[key] ?? "").trim();
            }
            return next;
        });

    }, [bookData, autofilled])    

    useEffect(() => {
        lastISBNRef.current = "";
    }, [bookData.isbn]);

    useEffect(() => {
        console.log(bookData);
    }, [bookData]);

    useEffect(() => {
        return () => {
            if (coverPreview) {
                URL.revokeObjectURL(coverPreview);
            }
        };
    }, [coverPreview]);

    const handleChange = (field, value) => {
        const switchingType = field === "item_type" && value !== bookData.item_type;

        setValueErrors(prev => {
            const next = { ...prev, [field] : false };

            if (switchingType) {
                [...thesisHiddenFields, "call_number"].forEach(key => next[key] = false);
            }
            return next;
        });

        // Autofill is a book-only (ISBN) flow; leaving it on would flag fields while entering a thesis.
        if (switchingType && isThesisType(value)) setAutofilled(false);

        setBookData(prev => {
            
            const updated = {
                ...prev,
                [field]: value
            };

            if (isThesisType(updated.item_type)) {
                // Theses use the librarian's own call number, typed as-is; drop the generated one on switch.
                if (field === "item_type" && !isThesisType(prev.item_type)) {
                    updated.call_number = "";
                }
                return updated;
            }

            updated.call_number = generateCallNumber(
                updated.classification.substring(0, 3),
                updated.author,
                updated.year_published
            );

            return updated;
        })
    }

    const handleClear = () => {
        setBookData(initialFormValues);
        setValueErrors(initialFormErrors);
        setAutofilled(false);

        setCoverImage(null);
        setCoverPreview("");

        if (coverInputRef.current) {
            coverInputRef.current.value = "";
        }
        
        lastISBNRef.current = "";
    }

    const handleSubmit = async (e) => {
        e.preventDefault();

        if (isSubmitting) return;

        const fields = Object.keys(initialFormErrors);
        const required = getRequiredFields(bookData.item_type);

        const empty = Object.fromEntries(
            Object.keys(initialFormErrors).map(field => [
                field,
                required.includes(field) && !String(bookData[field] ?? "").trim()
            ])
        );

        setValueErrors(prev => {
            const next = { ...prev };

            Object.keys(next).filter(key => key === "cover_url").forEach(key => next[key] = false);

            fields.forEach(field => {
                next[field] = empty[field];
            });

            return next;
        });

        console.log(empty);

        if(Object.values(empty).some(Boolean)) {
            setToastMessage("Please fill in all required fields");
            notify();
            return;
        }
        console.log("Book Added");

        if(!isThesis && !bookData.cover_url && !coverImage) {
            setToastMessage("Invalid Book");
            notify();
            return;
        }

        // Theses: no ISBN or classification, the typed call number as-is, and an absent cover stays absent.
        const payload = isThesis
            ? {
                ...bookData,
                isbn: "",
                classification: "",
                call_number: bookData.call_number.trim(),
                cover_url: bookData.cover_url || null,
            }
            : bookData;

        const resp = await addBook(payload, coverImage);
        notify();

        if (resp.status === 201 || resp.status === 200) {
            handleClear();
            // Keep the item type so several theses can be entered in a row.
            setBookData(prev => ({ ...prev, item_type: payload.item_type }));
        }
        // setBookData(prev => ({
        //     ...prev,
        //     ...Object.fromEntries(
        //         Object.entries(initialFormValues).filter(([key]) => (
        //             key !== "classification"
        //         ))
        //     )
        // }))
        if(!isSubmitting) notify();
    }

    const handleAutofill = () => {
        if (isThesis) return;

        let isbn = bookData.isbn.trim();

        if(isbn.includes("-")) {
            isbn = isbn.replaceAll("-", "");
            setBookData(prev => ({...prev, isbn}));
        }

        if(!isbn || isAutofilling) return;

        if(lastISBNRef.current === isbn) return;

        lastISBNRef.current = isbn;

        if(isNaN(isbn) || (isbn.length !== 10 && isbn.length !== 13)) {
            setValueErrors(prev => ({...prev, "isbn" : true})); 
            setToastMessage("Invalid ISBN");
            notify();
            return;
        }
        autofill(isbn);
        console.log(bookData);
        setAutofilled(true);
    }

    const handleCoverChange = (e) => {
        console.log(e.target.files[0]);
        const file = e.target.files[0];

        if (!file) return;

        const allowedTypes = [
            "image/jpeg",
            "image/png",
            "image/webp",
        ];

        if (!allowedTypes.includes(file.type)) {
            setToastMessage("Only JPG, PNG, and WEBP images are allowed");
            notify();
            e.target.value = "";
            return;
        }

        if (file.size > 5 * 1024 * 1024) {
            setToastMessage("Image must not exceed 5MB");
            notify();
            e.target.value = "";
            return;
        }

        setCoverImage(file);

        const previewURL = URL.createObjectURL(file);
        console.log(previewURL);
        setCoverPreview(previewURL);

        setBookData(prev => ({
            ...prev,
            cover_url: ""
        }));
    }

    return (
        <>
            <Toast message={toastMessage} show={showToast}/>
            <div className={styles.addbook}>
                <div className={styles.container}>
                    <div className={styles.cover} 
                        style={{borderColor:(bookData.cover_url && !isAutofilling 
                                ? "transparent" 
                                : "")}}

                        onClick={() => coverInputRef.current.click()}
                    >
                        {isAutofilling 
                            ? <p>Loading...</p>
                            : coverPreview || bookData.cover_url
                                ? <img src={coverPreview || bookData.cover_url} />
                                : !autofilled
                                    ? <p>Add Cover</p>
                                    : <p>No Available Cover</p> 
                        }
                        <input
                            ref={coverInputRef}
                            type="file"
                            className={styles.coverInput}
                            onChange={handleCoverChange}
                            hidden
                        />
                    </div>
    
                    <form className={styles.infos} onSubmit={handleSubmit}>
                        <div className={styles.formContainer}>
    
                            {Object.keys(labelToName).map((label) => {
                                const name = labelToName[label];
    
                                const props = {
                                    label: label.replaceAll("_", " "),
                                    name: name,
                                    value: bookData[name],
                                    onChange: (e) => handleChange(name, e.target.value),
                                    isEmpty: valueErrors[name],
                                    disabled: isSubmitting || isAutofilling
                                }
    
                                // Keep an empty cell so the other fields don't shift when the item type changes.
                                if(isThesis && thesisHiddenFields.includes(name)) {
                                    return <div key={name} />;
                                }

                                if(label === "Call_Number" && isThesis) {
                                    return (
                                        <TextInput
                                            key={name}
                                            {...props}
                                            max={50}
                                            placeholder="e.g. TH 615 E1a 2025"
                                        />
                                    )
                                }
    
                                if(label === "ISBN") {
                                    return (
                                        <TextInput 
                                            key={name}
                                            {...props}
                                            onBlur={handleAutofill}
                                        />
                                    )
                                }
    
                                if(label === "Description") {
                                    return (
                                        <div key={name} className={styles.descriptionWrapper}>
                                            <DescriptionInput {...props} rows="10" />
                                        </div>
                                    );
                                }
    
                                if(label === "Classification" || label === "Item_Type") {
                                    return (
                                        <Selector
                                            key={name}
                                            {...props}
                                            options={label === "Classification"
                                                ? categories
                                                : [
                                                    { label: "Book", value: "book" },
                                                    { label: "Thesis", value: "thesis" }
                                                ]
                                            }
                                        />
                                    )
                                }
    
                                return <TextInput key={name} {...props} />;
                            })}
                        </div>
    
                        <div className={styles.buttons}>
                            <CustomButton 
                                value="Clear" 
                                type="button"
                                action="clear"
                                onClick={handleClear}
                            />
    
                            <CustomButton 
                                value={isSubmitting ? "Adding Book" : "Add Book"}
                                action={isSubmitting ? "loading" : ""}
                                type="submit"
                                onClick={handleSubmit}                            
                            />
                        </div>
                    </form>
                </div>
            </div>
        </>
    )
}