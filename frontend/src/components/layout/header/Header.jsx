import styles from "../../../styles/components/layout/header.module.css"

import avatar from "../../../assets/id/profile-icon.png"

import { useLocation } from "react-router-dom"
import { useUser } from "../../../contexts/useUsers.jsx"

export default function Header({ setShowUserMenu, showUserMenu}) {
    const { pathname } = useLocation();
    const { user } = useUser();

    const currPage = {
        "/library" : "Library",
        "/borrowed-books" : "Borrowed Books",
        "/history" : "History",

        "/admin/add-book" : "Add Book",
    }

    const getPageTitle = (path) => {
        if (path.includes("dashboard")) {
            return "Dashboard";
        }

        if (path.includes("admission")) {
            return "Admission";
        }
        
        if (path.includes("history")) {
            return "History";
        }

        if (path.includes("room-reservation")) {
            return "Room Reservation"
        }
        
        if (path.includes("attendance-log")) {
            return "Attendance Log"
        }

        return currPage[path] || "";
    }

    return (
        <div className={styles.header}>
            <div className={styles.infoContainer}>
                <p className={styles.title}>{getPageTitle(pathname)}</p>
    
                <div className={styles.profile} onClick={() => setShowUserMenu(!showUserMenu)}>
                    <img className={styles.avatar} src={avatar}/>
                    <div className={styles.profileInfo}>
                        <p className={styles.userName}>{user.profile.first_name}</p>
                    </div>
                </div>
            </div>
        </div>
    )
}