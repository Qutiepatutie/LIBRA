import styles from "../../../styles/userPages/roomReservation/roomreservation.module.css"

import { useState, useEffect } from "react";

// import { testData } from "./test.data"

import ScanParticipants from "./ScanParticipants";

import { Selector } from "../../../components/ui/Inputs";
import CustomButton from "../../../components/ui/CustomButton";
import Toast from "../../../components/ui/Toast";

import { initialForm, roomSelection, departments } from "./roomreservation.constants";

import { useUser } from "../../../contexts/useUsers";
import { getUserReservedRooms } from "../../../api/rooms";
import { useBorrowers } from "../../../hooks/useBorrowers";

// TEST DATA
// const data = testData;

export default function RoomReservation() {
    const [form, setForm] = useState(initialForm);
    const [confirmReservation, setConfirmReservation] = useState(false);
    const [reserved, setReserved] = useState(false);

    const [toastMessage, setToastMessage] = useState("");
    const [showToast, setShowToast] = useState(false);

    const { allReservations } = useBorrowers();

    const { user } = useUser();
    
    function formatTime(hour) {
        hour = String(hour);
        return `${hour.padStart(2, "0")}:00:00`;
    }
    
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
    
    const handleChange = (field, value) => {
        if (field === "room" || field === "lrc") {
            setForm(prev => ({
                ...prev,
                start_time: "",
                end_time: ""
            }));
        }

        if (field === "lrc") {
            setForm(prev => ({
                ...prev,
                room: "",
            }))
        }
        
        setForm(prev => ({
            ...prev,
            [field]: value
        }))
    }

    const handleClear = () => {
        setForm(prev => ({
            ...prev,
            lrc: "",
            room: "",
            start_time: "",
            end_time: ""
        }));
    }

    const handleTimeChange = (hour) => {
        setForm(prev => {
            const { start_time, end_time } = prev;
            const formattedTime = formatTime(hour);
            
            if (formattedTime === start_time) {
                return {
                    ...prev,
                    start_time: "",
                    end_time: "",
                }
            }
            
            if (formattedTime === end_time) {
                return {
                    ...prev,
                    end_time: ""
                }
            }

            if (start_time === "") {
                return {
                    ...prev,
                    start_time: formattedTime,
                }
            }

            const startHour = Number(start_time?.split(":")[0])

            if (end_time === "" &&
                Math.abs(hour - startHour) <= 2) {
                    if (startHour < hour) {
                    return {
                        ...prev,
                        end_time: formattedTime,
                    }
                } else {
                    return {
                        ...prev,
                        start_time: formattedTime,
                        end_time: start_time, 
                    }
                }
            }

            return prev;
        })
    }

    const handleReserve = () => {

        const { room, lrc, start_time, end_time } = form;

        if (!lrc) {
            showToastFunc("Please choose an lrc")
            return;
        }
        if (!room) {
            showToastFunc("Please choose a room");
            return;
        }
        if (!start_time) {
            showToastFunc("Please choose a starting time");
            return;
        }
        if (!end_time) {
            showToastFunc("Please choose an ending time");
            return;
        }

        
        setForm(prev => ({
            ...prev,
            participants: [
                ...prev["participants"],
            ]
        }))
        
        setConfirmReservation(true);
    }

    useEffect(() => {
        setForm(prev => {
            const name = `${user.profile.first_name} ${user.profile.last_name}`;
            
            return {
                ...prev,
                name: name,
                id_number: user.profile.id_number,
                program: user.profile.program,
                department: departments.find(dept => dept.programs.includes(user.profile.program))?.department,
            }
        });
    }, [])

    useEffect(() => {
        console.log(form);
    }, [form])

    useEffect(() => {
        async function fetch() {
            const resp = await getUserReservedRooms();
            console.log(resp.data);
            
            if (resp.data.length) {
                setReserved(true);

                const { start_time, end_time, lrc, room } = resp.data[0];
                
                setForm(prev => ({
                    ...prev,
                    lrc,
                    room,
                    start_time,
                    end_time,
                }))
            }
        }

        fetch();
    }, []);
    
    return (
        <div className={styles.roomReservation}>
            <Toast message={toastMessage} show={showToast} />
            
            {confirmReservation &&
                <ScanParticipants
                    user={form.id_number}
                    form={form}
                    setForm={setForm}
                    setConfirmReservation={setConfirmReservation}
                    setReserved={setReserved}
                    showToastFunc={showToastFunc}
                />
            }
            <div className={styles.container}>
                <div className={styles.header}>
                    <p>Schedule a Discussion Room</p>
                </div>
                <div className={styles.timeTableContainer}>
                    <p className={styles.text}><i>Maximum of 2 hours only</i></p>
                    
                    <div className={styles.buttons}>
                        <div className={styles.selector}>
                            <Selector
                                placeholder={"Select LRC"}
                                options={["LRC 1", "LRC 2"]}
                                value={form.lrc}
                                onChange={(e) => handleChange("lrc", e.target.value)}
                                disabled={reserved}
                            />
                        </div>
                        
                        <div className={styles.selector}>
                            <Selector
                                placeholder={"Select Room"}
                                options={roomSelection[form.lrc]}
                                value={form.room}
                                onChange={(e) => handleChange("room", e.target.value)}
                                disabled={form.lrc === "" || reserved}
                            />
                        </div>
                    </div>
                    
                    <div className={styles.slot}>
                        {
                            Array.from({ length: 14 }).map((_, timeIndex) => {
                                const slotHour = timeIndex + 7;
                                const formattedTime =
                                    `${slotHour % 12 || 12}:00 ${slotHour >= 12 ? "PM" : "AM"}`;

                                const start = form.start_time === ""
                                    ? null
                                    : Number(form.start_time?.split(":")[0]);
                                
                                const end = form.end_time === ""
                                    ? null
                                    : Number(form.end_time?.split(":")[0]);
                                
                                const isActive =
                                    start === slotHour || end === slotHour 

                                const notInRange =
                                    start !== null &&
                                    end === null &&
                                    Math.abs(slotHour - start) > 2;
                                
                                const disabled =
                                    form.room === "" || notInRange || reserved;

                                const isReserved = allReservations.some(reservation => {
                                    // console.log(reservation);
                                    const start_timeHour = Number(reservation.start_time.split(":")[0]);
                                    const end_timeHour = Number(reservation.end_time.split(":")[0]);

                                    return (
                                        reservation.room === form.room &&
                                        reservation.lrc === form.lrc &&
                                        slotHour >= start_timeHour &&
                                        slotHour < end_timeHour &&
                                        (reservation.status === "Pending" ||
                                        reservation.status === "Active")
                                    );
                                });
                                
                                return (
                                    <button
                                        className={`
                                            ${styles.timeButton}
                                            ${isActive ? styles.active : ""}
                                            ${(isReserved && !reserved) ? styles.reserved : ""}
                                        `}
                                        key={slotHour}
                                        disabled={disabled || isReserved}
                                        onClick={() => handleTimeChange(slotHour)}
                                    >
                                        {formattedTime}
                                    </button>
                                )
                            })
                        }
                    </div>
                </div>
    
                <form className={styles.formContainer}>
                    
                    <div className={styles.buttons}>
                        <div className={styles.button}>
                            <CustomButton
                                onClick={() => {
                                    handleClear();
                                }}
                                type={"reset"}
                                action={"clear"}
                                value={"Clear"}
                                disabled={reserved}
                            />
                        </div>
                        
                        <div className={styles.button}>
                            <CustomButton
                                onClick={() => handleReserve()}
                                type={"button"}
                                action={"confirm"}
                                value={"Reserve"}
                                disabled={reserved}
                            />
                        </div>
                    </div>
                </form>
            </div>
        </div>
    )
}