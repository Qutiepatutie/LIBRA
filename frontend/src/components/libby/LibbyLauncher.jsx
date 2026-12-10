import { useState } from "react"

import styles from "../../styles/components/libby.module.css"
import libbyClosed from "../../assets/libby/libby_eyes_closed.svg"
import libbyOpen from "../../assets/libby/libby_eyes_open.svg"
import { libbyEnabled } from "../../api/libby.js"
import { useUser } from "../../contexts/useUsers.jsx"
import LibbyPanel from "./LibbyPanel.jsx"
import { useLibbyChat } from "./useLibbyChat.js"

const ALLOWED_ROLES = ["student", "faculty"];

// Gate first so a disabled / wrong-role user never mounts the chat hook (SEC-35).
export default function LibbyLauncher() {
    // Role and owner come from the auth context; null while loading, logged out, or outside AuthProvider.
    const user = useUser()?.user;
    const role = user?.role;
    const owner = user?.profile?.id_number ?? "";

    if (!libbyEnabled()) return null;
    if (!ALLOWED_ROLES.includes(role)) return null;

    // Keyed by owner so a different account always gets a fresh hook that restores only its own chat (SEC-34).
    return <LibbyDock key={owner} owner={owner} />;
}

function LibbyDock({ owner }) {
    // State lives here, above <Outlet />, so the chat survives page navigation.
    const chat = useLibbyChat(owner);
    const [open, setOpen] = useState(false);

    if (chat.hidden) return null;

    return (
        <>
            {open && (
                <div className={styles.dock}>
                    <LibbyPanel chat={chat} onClose={() => setOpen(false)} />
                </div>
            )}
            <button
                type="button"
                className={styles.launcher}
                aria-label="Open Libby"
                aria-expanded={open}
                onClick={() => setOpen(o => !o)}
            >
                <img src={open ? libbyOpen : libbyClosed} alt="" />
            </button>
        </>
    )
}
