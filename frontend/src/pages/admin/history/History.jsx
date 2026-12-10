import styles from "../../../styles/adminPages/history.module.css"

import { useState } from "react";
import { useLocation } from "react-router-dom";

import { SearchBar } from "../../../components/ui/Inputs.jsx"
import { useBorrowers } from "../../../hooks/useBorrowers.js";
import { exportBorrowedBooksCSV } from "../../../api/books.js";

import Status from "../../../components/ui/Status.jsx"
import CustomButton from "../../../components/ui/CustomButton.jsx"
import Toast from "../../../components/ui/Toast.jsx"

export default function History() {
    const { allBorrowers, allReservations, searchBorrowers, toastMessage, showToast, showToastFunc } = useBorrowers();
    const [query, setQuery] = useState("");

    const { pathname } = useLocation();
    const page = pathname.split("/").at(-1);
    
    const borrowerList = query
    ? searchBorrowers(allBorrowers, query)
    : allBorrowers;
    
    const reservationList = query
        ? searchBorrowers(allReservations, query)
        : allReservations;

    const tableData = {
        books: {
            headers: [
                "ID Number",
                "Name",
                "Program",
                "Call Number",
                "Borrow Date",
                "Due Date",
                "Return Date",
                "Status",
            ],
            list: borrowerList,
        },
        rooms: {
            headers: [
                "ID Number",
                "Name",
                "Program",
                "LRC",
                "Room",
                "Date",
                "Time",
                "Status",
            ],
            list: reservationList,
        }
    }
    
    const isRecordFound = tableData[page].list.length > 0;

    const handleExport = async () => {
        if (page === "books") {
            const resp = await exportBorrowedBooksCSV();

            if (resp.status !== 200) {
                showToastFunc(resp.message);
                return;
            }

            const url = URL.createObjectURL(resp.blob);
            const link = document.createElement("a");
            link.href = url;
            link.download = resp.filename;
            document.body.appendChild(link);
            link.click();
            link.remove();
            URL.revokeObjectURL(url);
            return;
        }

        const apiUrl = import.meta.env.VITE_API_URL;

        const endPoints = {
            books: "exportBorrowedBooksCSV",
            rooms: "exportRoomReservationsCSV"
        }
        const endPoint = endPoints[page];
        
        window.open(`${apiUrl}/${endPoint}`, "_blank");
    }

    return (
        <div className={styles.borrowers}>
            <Toast message={toastMessage} show={showToast} />
            <div className={styles.header}>
                <SearchBar 
                    placeholder="Search by name or ID number"
                    name="search"
                    value={query}
                    onChange={(e) => setQuery(e.target.value)}
                />
            </div>
            <div className={styles.tableContainerWrapper}>
                <div 
                    className={styles.tableContainer}
                    style={{display:(isRecordFound ? "" : "flex")}}    
                >
                    {!isRecordFound
                    ?   <h1 className={styles.noRecord}>No Records Found</h1>
                    :   <table className={styles.historyTable}>
                            <colgroup>
                                <col />
                                <col />
                                <col />
                                <col />
                                <col />
                                <col />
                                <col />
                                <col />
                                <col />
                            </colgroup>
                            <thead>
                                <tr>
                                    <th></th>
                                    {Object.entries(tableData[page].headers).map(([_,header]) => (
                                        <th key={header}>{header}</th>
                                    ))}
                                </tr>
                            </thead>
                            <tbody>
                                {page === "books" &&
                                    borrowerList.map((b, index) => (
                                        <tr key={index}>
                                            <td>{index + 1}</td>
                                            <td>{b.user.id_number}</td>
                                            <td>{b.user.first_name} {b.user.last_name}</td>
                                            <td>{b.user.program}</td>
                                            <td>{b.book.call_number}</td>
                                            <td>{b.borrow_date ? b.borrow_date.slice(0, 10) : "--"}</td>
                                            <td>{b.due_date ? b.due_date.slice(0, 10) : "--"}</td>
                                            <td>{b.return_date ? b.return_date.slice(0, 10) : "--"}</td>
                                            <td className={styles.status}><Status status={b.status} /></td>
                                        </tr>
                                    ))
                                }
                                {page === "rooms" &&
                                    reservationList.map((r, index) => (
                                        <tr key={index}>
                                            <td>{index + 1}</td>
                                            <td>{r.user.id_number}</td>
                                            <td>{r.user.first_name} {r.user.last_name}</td>
                                            <td>{r.user.program}</td>
                                            <td>{r.lrc}</td>
                                            <td>{r.room}</td>
                                            <td>{r.updated_at.slice(0,10)}</td>
                                            <td>{Number(r.start_time.slice(0,2)) % 12 || 12}:00 {Number(r.start_time.slice(0,2)) >= 12 ? "PM" : "AM"}</td>
                                            <td>{r.status}</td>
                                        </tr>
                                    ))
                                }
                            </tbody>
                        </table> 
                    }
                </div>
            </div>
            <div className={styles.buttonContainer}>
                {page === "books" && (
                    <CustomButton 
                        onClick={handleExport}
                        value="Export Data"
                    />
                )}
            </div>
        </div>
    )
}