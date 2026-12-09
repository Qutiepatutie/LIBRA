import styles from "../../../styles/components/dashboards/tablecontainer.module.css"

import { useLocation } from "react-router-dom"; 
import { getStorage } from "../../../pages/auth/auth.util";

import { useBorrowedBooks } from "../../../pages/user/borrowedBooks/useBorrowedBooks"
import { useBorrowers } from "../../../hooks/useBorrowers";
import { tableHeaders } from "./table.constants";

export default function Table({ data = [] }) {

    const { borrowedBooks } = useBorrowedBooks();
    const { allBorrowers } = useBorrowers();
    const { pathname } = useLocation();
    const isUserDashboard = pathname.endsWith("/dashboard") 
    const page = pathname.split("/").at(-1);
    
    const borrowHistory =
        allBorrowers.filter(borrower =>
            borrower.user.id_number === getStorage().getItem("id_number") &&
            !["Due", "Overdue"].includes(borrower.book.status)
        );

    const dueBooks =
        borrowedBooks.filter(book => book.status === "Due" || book.status === "Overdue");
    
    const checkDate = (date) => {
        return date ? date : "----";
    };
    
    const content = () => {
        if (isUserDashboard) {
            return (
                dueBooks.map((book, index) => (
                    <tr key={index}>
                        <td>{index}</td>
                        <td className={styles.title}>{book.book.title}</td>
                        <td>{book.borrow_date.slice(0, 10)}</td>
                        <td>{book.due_date}</td>
                        <td>{book.status}</td>
                    </tr>
                ))
            )
        }
        
        if (page === "history") {
            return (
                borrowHistory.map((book, index) => (
                    <tr key={index}>
                        <td>{index + 1}</td>
                        <td className={styles.title}>{book.book.title}</td>
                        <td>{checkDate(book.borrow_date?.slice(0, 10))}</td>
                        <td>{checkDate(book.due_date)}</td>
                        <td>{checkDate(book.return_date)}</td>
                        <td>₱0</td>{/* TEMPORARY */}
                    </tr>
                ))
            )
        }

        if (page === "inventory") {
            return (
                data?.map((book, index) => (
                    <tr key={book.load_id}>
                        <td>{index + 1}</td>
                        <td>{book.borrower_id}</td>
                        <td className={styles.title}>{book.title}</td>
                        <td>{book.due_date}</td>
                        <td>{book.days_overdue}</td>
                    </tr>                
                ))
            )
        }
        
        if (page === "attendance-log") {
            
            const formatTime = (time) => {
                return new Date(`1970-01-01T${time}`).toLocaleTimeString("en-US", {
                    hour: "numeric",
                    minute: "2-digit",
                    hour12: true
                });
            }
                
            return (
                data?.map((log, index) => {
                    const id = log?.guest_id ?? log?.user?.id_number;
                    const name = log?.user
                        ? `${log.user.first_name} ${log.user.last_name}`
                        : "Guest"; 
                
                    return (
                        <tr key={index}>
                            <td>{index+1}</td>
                            <td>{id}</td>
                            <td>{name}</td>
                            <td>{log?.user?.program ?? "Guest"}</td>
                            <td>{log?.date}</td>
                            <td>{formatTime(log?.time)}</td>
                        </tr>
                    )
                })
            )
        }
    }
    
    return (
        <div className={styles.container}>
            {/* {isUserDashboard && (
                <div className={styles.header} >
                    <p>Borrowed Books Reminder</p>
                </div>
            )}*/}
            <div className={styles.tableContainer}>
                {content()?.length === 0
                    ? <p className={styles.empty}>No Record Found</p>
                    : (
                        <table className={styles.table}>
                            <thead>
                                <tr>
                                    <th></th>
                                    {tableHeaders[page]?.map(title => (
                                        <th
                                            key={title}
                                            className={title === "Title"
                                                ? styles.title
                                                : ""
                                            }
                                        >
                                            {title}</th>
                                    ))}
                                </tr>
                            </thead>
                            <tbody>
                                {content()}
                            </tbody>
                        </table>
                    )
                }
            </div>
        </div>
    )
}