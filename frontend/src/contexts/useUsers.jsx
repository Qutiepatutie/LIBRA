import { createContext, useContext, useState, useEffect } from "react";
import { getUser } from "../api/users";

import { getStorage } from "../pages/auth/auth.util";

const AuthContext = createContext(null);

export function AuthProvider({ children }) {
    const [user, setUser] = useState(null);
    const [loading, setLoading] = useState(true);

    useEffect(() => {
        async function initAuth() {
            try {
                if (!getStorage().getItem("refresh")) return;

                const resp = await getUser();
                    
                console.log(resp);
                
                if (resp.status === 200) {
                    setUser(resp.user);
                }
                
            } catch {
                setUser(null);
            } finally {
                setLoading(false);
            }
        }

        initAuth();
    }, []);

    function login(userData) {
        setUser(userData);
    }

    function logout() {
        setUser(null);
    }

    return (
        <AuthContext.Provider value={{ user, loading, login, logout }}>
            {children}
        </AuthContext.Provider>
    );
}

export function useUser() {
    return useContext(AuthContext);
}
