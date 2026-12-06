export const initialFormValues = {
    isbn: "",
    title: "",
    author: "",
    edition: "",
    description: "",
    publisher: "",
    date_acquired: "",
    accession_number: "",
    year_published: "",
    pages: "",
    item_type: "book",
    tags: [],
    classification: "",
    call_number: "",
    cover_url: null,
}

export const labelToName = {
    ISBN : "isbn",
    Publisher : "publisher",
    Title : "title",
    Date_Aquired : "date_acquired",
    Accession_Number : "accession_number",
    Author : "author",
    Year_Published : "year_published",
    Edition : "edition",
    Pages: "pages",
    Item_Type: "item_type",
    Description : "description",
    Tags : "tags",
    Classification : "classification",
    Call_Number : "call_number",
}

export const initialFormErrors = {
    isbn:  false,
    title : false,
    author : false,
    edition : false,
    publisher : false,
    date_acquired : false,
    year_published : false,
    pages : false,
    classification : false,
    call_number: false,
    item_type: false,
}

// Theses have no ISBN and carry the librarian's own call number, so these are hidden and not required.
export const thesisHiddenFields = ["isbn", "classification"];
