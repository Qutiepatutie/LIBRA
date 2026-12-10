import { Navigate, Outlet } from "react-router-dom";
import { routes } from "../pages/auth/auth.constants";

import { useUser } from "../contexts/useUsers";

export default function AdminRoute() {
    const { user } = useUser();
    const role = user?.role;
   
    if(role !== "attendance") {
         return <Navigate to={routes[role]} replace />
    }
    
    return <Outlet />;
}