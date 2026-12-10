export const tableHeaders = {
    dashboard: [
        "Title",
        "Date Borrowed",
        "Due Date",
        "Status",
    ],
    history: [
        "Title",
        "Date Borrowed",
        "Due Date",
        "Date Returned",
        "Fee Paid",
    ],
    inventory: [
        "Borrower",
        "Title",
        "Due",
        "Days Overdue"
    ],

    "attendance-log": [
        "ID Number",
        "Name",
        "Program",
        "Date",
        "Time",
    ]
}

export const emptyMessage = {
    dashboard: "No books are currently due or overdue",
    history: "No borrowing history available",
    inventory: "No overdue books",
    "attendance-log": "No attendance records available"
}