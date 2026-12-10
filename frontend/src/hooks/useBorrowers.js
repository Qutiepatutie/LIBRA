import { useState, useEffect, useMemo } from "react";

import { getAllBorrowers, acceptBorrowedBook, returnBook as returnBookUtil, cancelBorrowedBook} from "../api/books";
import { getAllReservedRooms, acceptReservedRoom, cancelReservedRoom } from "../api/rooms";
import { getBookStatus } from "../utils/getBookStatus";

export function useBorrowers() {

    const [allBorrowers, setAllBorrowers] = useState([]);
    const [allReservations, setAllReservations] = useState([]);
    const [toastMessage, setToastMessage] = useState("");
    const [showToast, setShowToast] = useState(false);
    const [loading, setLoading] = useState(false);
    
    useEffect(() => {
        const fetchBorrowersAndReservations = async () => {
            const fetchedBorrowers = await getAllBorrowers();
            const fetchReservedRooms = await getAllReservedRooms();
            console.log(fetchedBorrowers);
            console.log(fetchReservedRooms);
            
            setAllBorrowers(fetchedBorrowers.data);
            setAllReservations(fetchReservedRooms.data);
        }

        fetchBorrowersAndReservations();
    }, []);

    const pendingBorrowers = useMemo(() => 
        allBorrowers.filter(b => b.status === "Pending"),
        [allBorrowers]
    );

    const pendingReservations = useMemo(() =>
        allReservations.filter(r => r.status === "Pending"),
        [allReservations]
    );

    const currentBorrowers = useMemo(() => 
        allBorrowers.filter(borrower => 
            borrower.status !== "Pending" 
            && borrower.status !== "Returned"
            && borrower.status !== "Cancelled"
                ).map(borrower => ({
                    ...borrower,
                    status: getBookStatus(borrower),
                })),
        [allBorrowers]
    );
    
    function showToastFunc(message) {
        setToastMessage(message);
        
        // Show toast for 3 seconds
        setShowToast(() => {
            const timer = setTimeout(() => {
                setShowToast(false);
                setToastMessage("");
            }, 3000); // 3 seconds
    
            return () => clearTimeout(timer);
        });
    }

    async function returnBook(loanId, qrToken) {
        setLoading(true);
        const resp = await returnBookUtil(loanId, qrToken);
        setLoading(false);
            

        if (resp.status !== 200) {
            showToastFunc(resp.message)
            return false;
        }

        showToastFunc(resp.message);
        setAllBorrowers(borrowers => 
            borrowers.filter(b => b.id !== loanId)
        );

        return true;
    }
    
    async function cancelBook(loanId) {
        setLoading(true);
        const resp = await cancelBorrowedBook(loanId);
        setLoading(false);
            
        showToastFunc(resp.message);

        if(resp.status !== 200) { return; }

        setAllBorrowers(borrowers => 
            borrowers.filter(b => b.id !== loanId)
        );
    }

    async function acceptBook(loanId, qrToken) {
        setLoading(true);
        const resp = await acceptBorrowedBook(loanId, qrToken);
        
        setLoading(false);
        console.log(resp);

        if (resp.status !== 200) {
            showToastFunc(resp.message);
            return false;
        }

        showToastFunc(resp.message);
        
        setAllBorrowers(borrowers => 
            borrowers.map(b => 
                b.id === loanId
                && b.status === "Pending"
                ? {
                    ...b,
                    status: resp.book.status,
                    due_date: resp.book.due_date,
                }
                : b
            )
        );

        return true;
    }

    async function acceptRoomReservation(data) {
        setLoading(true);
        const resp = await acceptReservedRoom(data);
        setLoading(false);

        showToastFunc(resp.message);

        setAllReservations(reservation =>
            reservation.filter(r =>
                r.end_time !== data.end_time &&
                r.start_time !== data.start_time &&
                r.user.id_number !== data.user.id_number)
        );
    }

    async function cancelRoomReservation(data) {
        setLoading(true);
        const resp = await cancelReservedRoom(data);
        setLoading(false);

        showToastFunc(resp.message);
        
        setAllReservations(reservation =>
            reservation.filter(r =>
                r.end_time !== data.end_time &&
                r.start_time !== data.start_time &&
                r.user.id_number !== data.user.id_number)
        );
    }

    const searchBorrowers = (list, query) =>
        list.filter( b => 
            `${b.user.first_name} ${b.user.last_name} ${b.user.id_number}`
            .toLowerCase()
            .includes(query)
        );

    return {
        toastMessage,
        showToast,
        showToastFunc,
        loading,
        pendingBorrowers,
        currentBorrowers,
        allBorrowers,
        setAllBorrowers,
        returnBook,
        acceptBook,
        cancelBook,
        pendingReservations,
        allReservations,
        setAllReservations,
        acceptRoomReservation,
        cancelRoomReservation,
        searchBorrowers
    };
}