import { BrowserRouter } from "react-router-dom"
import { AuthProvider } from "./contexts/useUsers.jsx"

import AppRoutes from "./routes/AppRoutes.jsx"

export default function App() {

  return (
    <BrowserRouter>
        <AuthProvider>
            <AppRoutes />
        </AuthProvider>
    </BrowserRouter>
  )
}
