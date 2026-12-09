import styles from "../../styles/adminPages/attendancelog.module.css"
import { useState, useEffect } from "react"

import Table from "../../components/ui/dashboard/Table"
import { SearchBar } from "../../components/ui/Inputs"

import { getAttendanceLog } from "../../api/attendance"

export default function AttendanceLog() {
    const [attendanceData, setAttendanceData] = useState([]);
    const [query, setQuery] = useState("");
    
    useEffect(() => {
        async function fetchAttendance() {
            const resp = await getAttendanceLog();
            
            setAttendanceData(resp.data);
        }

        fetchAttendance();
    }, []);

    const search = (query) =>
        attendanceData.filter(log =>
            `${log?.user?.first_name} 
            ${log?.user?.last_name} 
            ${log?.user?.id_number}
            ${log?.guest_id}`
                .toLowerCase()
                .includes(query)
        );

    const displayedData = query
        ? search(query)
        : attendanceData;
    
    return (
        <div className={styles.attendanceLog}>
            <div className={styles.searchBar}>
                <SearchBar
                    placeholder="Search by Name or ID number"
                    value={query}
                    onChange={(e) => setQuery(e.target.value)}
                />
            </div>
            <div className={styles.tableWrapper}>
                <div className={styles.tableContainer}>
                    <Table
                        data={displayedData}
                    />
                </div>
            </div>
        </div>
    )
}
