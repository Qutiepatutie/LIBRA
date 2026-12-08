import styles from "../../styles/attendance/attendance.module.css"

import { useState, useEffect} from "react"

import QRCode from "react-qr-code"
import QRScanner from "../../components/qr/QRScanner.jsx"
import CustomButton from "../../components/ui/CustomButton.jsx";

import MessagePopUp from "./MessagePopUp.jsx"

import { logout } from "../auth/auth.util.js";
import { recordAttendance } from "../../api/attendance.js";

export default function Attendance() {

    const [id, setId] = useState("");
    const [idInput, setIdInput] = useState("");
    const [invalidId, setInvalidId] = useState(false);

    const [loading, setLoading] = useState(false);
    const [status, setStatus] = useState(0);
    const [showPopUp, setShowPopUp] = useState(false);

    useEffect(() => {
        if (!id) return;
        
        if (id === "logout") {
            logout();
            return;
        }

        let timer;

        async function newAttendance() {
            setLoading(true);
            const resp = await recordAttendance(id);
            setLoading(false);
            
            setStatus(resp.status);
            setShowPopUp(true);

            timer = setTimeout(() => {
                setId("");
                setStatus(0);
                setShowPopUp(false);
            }, 3000);
            
            console.log(resp);
        }
        
        newAttendance();
        
        return () => clearTimeout(timer);
    }, [id]);

    function onSubmit(e) {
        e.preventDefault();
        
        const value = idInput.trim();
        
        if (!value) return;
        
        if (!/^06\d{9}$/.test(value)) {
            setInvalidId(true);
            return;
        }

        setId(value);
        setIdInput("");
    }
     
    return (
        <>
            {(showPopUp && !loading && id !== "logout") && (
                <MessagePopUp
                    id={id}
                    status={status}
                />
            )}
            <div className={styles.container}>
                <div className={styles.header}>
                <p className={styles.main}>Welcome to LRC VI-A SRB2</p>
                <p className={styles.sub}>Scan your QR or manually enter your Student ID</p>
                </div>
                <div className={styles.content}>
                    <div className={styles.scannerContainer}>
                        <div
                            className={`
                                ${styles.scanner} 
                                ${loading ? styles.loading : ""}
                            `}
                        >
                            <QRScanner
                                setData={setId}
                            />
                        </div>
                        <div className={styles.inputContainer}>
                            <div className={`${styles.message} ${styles.register}`}>
                                <div className={styles.qrContainer}>
                                    <QRCode
                                        size={256}
                                        value={"libra-lrc.vercel.app"}
                                        fgColor={"#5D6D4F"}
                                        style={{height: "100%", width: "100%"}}
                                    />
                                </div>
                                <p className={styles.text}>
                                    Register on
                                    <strong> LIBRA </strong>
                                    to use QR check-in next time</p>
                            </div>
                            <form onSubmit={(e) => onSubmit(e)} className={styles.input}>
                                <input
                                    value={idInput}
                                    onChange={(e) => {
                                        setIdInput(e.target.value);
                                        setInvalidId(false);
                                    }}
                                    placeholder={"06XXXXXXXXX"}
                                    maxLength={11}
                                    type="text"
                                    inputMode="numeric"
                                    pattern="[0-9]*"
                                    disabled={loading}
                                />
                                <div className={styles.button}>
                                    <CustomButton
                                        value={"➤"}
                                        disabled={loading}
                                    />
                                </div>
                            </form>
                            <p className={`${styles.message} ${styles.error} ${invalidId ? "" : styles.hidden}`}>
                                Please enter a valid ID Number (06XXXXXXXXX)
                            </p>
                        </div>
                    </div>
                </div>
            </div>
        </>
    )
}