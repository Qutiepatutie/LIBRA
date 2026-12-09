import { authFetch, returnData } from "./users";
const API_URL = import.meta.env.VITE_API_URL;

export async function recordAttendance(id_number) {
    try {
        const resp = await authFetch(`${API_URL}/recordAttendance/`, {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
            },
            body: JSON.stringify({ id_number })
        });
    
        return await returnData(resp)
    } catch (error) {
        return ({error, "status": 500, "message":"Connection to Server Failed"});
    }
}

export async function getAttendanceLog() {
    try {
        const resp = await authFetch(`${API_URL}/getAttendanceLog/`);

        return await returnData(resp);
    } catch {
        return ({"status": 500, "message":"Connection to Server Failed"});
    }
}