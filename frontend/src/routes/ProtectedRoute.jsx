import { Navigate, Outlet } from "react-router-dom" 
import { useUser } from "../contexts/useUsers";

export default function ProtectedRoute() {
    const { user, loading } = useUser();

    if (loading) return null;

    return user ? <Outlet /> : <Navigate to="/" replace />;
}