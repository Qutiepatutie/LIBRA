export const STORAGE_KEY = "libby:v1";
export const MAX_CHARS = 500;
export const COUNTER_FROM = 400;
export const HISTORY_TURNS = 10;
export const HISTORY_TEXT_MAX = 2000;
// Cards an assistant history item says it showed: the server's show_books limits.
export const HISTORY_BOOKS_MAX = 5;
export const HISTORY_REASON_MAX = 120;

export const COPY = {
    greeting: "Hi! I'm Libby. I can answer LRC rules and help you find books.",
    notice: "Chats are stored for 90 days to improve Libby. Library staff can't read them.",
    error: "Libby couldn't answer just now. Try again.",
    resting: "Libby's resting for today. You can ask again tomorrow.",
    refused: "Libby can't help with that one.",
    busy: "Libby is still answering your last message.",
    serverBusy: "Libby is busy right now. Try again in a moment.",
    gone: "This book is no longer available.",
};

export const STARTER_CHIPS = [
    "Can I bring water inside?",
    "How many books can I borrow?",
    "Recommend a nursing book",
    "When is my book due?",
];

const HOUR_MS = 60 * 60 * 1000;
const DAY_MS = 24 * HOUR_MS;

// Next 00:00 in Asia/Manila (UTC+8, no DST), as epoch ms.
export function nextManilaMidnight(nowMs) {
    return Math.floor((nowMs + 8 * HOUR_MS) / DAY_MS) * DAY_MS + DAY_MS - 8 * HOUR_MS;
}

function formatDay(iso) {
    const [y, m, d] = String(iso).split("-").map(Number);
    if (!y || !m || !d) return "";
    return new Date(y, m - 1, d).toLocaleDateString("en-US", { month: "short", day: "numeric" });
}

export function statusLine(status) {
    switch (status?.state) {
        case "available":
            return `${status.available} of ${status.total} available`;
        case "all_out": {
            const day = status.earliest_due ? formatDay(status.earliest_due) : "";
            return day ? `All out, back ${day}` : "All out";
        }
        case "all_requested":
            return "All requested, check back soon";
        case "room_use":
            return "Room use only";
        default:
            return "";
    }
}
