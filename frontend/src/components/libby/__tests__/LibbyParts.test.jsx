import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

const openBook = vi.fn();
vi.mock("../../library/showbook/BookModalProvider.jsx", () => ({
  useBookModal: () => ({ openBook }),
}));

import BookCard from "../BookCard.jsx";
import CitationChip from "../CitationChip.jsx";
import LibbyMessage from "../LibbyMessage.jsx";
import LibbyPanel from "../LibbyPanel.jsx";
import { COPY, STARTER_CHIPS } from "../libby.util.js";

const XSS = "<img src=x onerror=alert(1)>";
const status = (over = {}) => ({ state: "available", available: 2, total: 3, earliest_due: null, ...over });
const book = (over = {}) => ({
  id: 7,
  title: "Fundamentals",
  author: "Smith",
  item_type: "book",
  cover_url: null,
  status: status(),
  reason: "Core text",
  ...over,
});

beforeEach(() => openBook.mockReset());

describe("CitationChip", () => {
  const citation = { section: "5.13.3.4", title: "Smoking, Food and Drinks", text: "Sealed water only." };

  it("toggles popover with chunk text; Escape closes", async () => {
    render(<CitationChip citation={citation} />);
    const chip = screen.getByRole("button", { name: "5.13.3.4 Smoking, Food and Drinks" });
    expect(screen.queryByText("Sealed water only.")).toBeNull();
    await userEvent.click(chip);
    expect(screen.getByText("Sealed water only.")).toBeInTheDocument();
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByText("Sealed water only.")).toBeNull();
    await userEvent.click(chip);
    await userEvent.click(chip);
    expect(screen.queryByText("Sealed water only.")).toBeNull();
  });

  it("renders HTML as text", async () => {
    const { container } = render(<CitationChip citation={{ section: "1", title: XSS, text: XSS }} />);
    await userEvent.click(screen.getByRole("button"));
    expect(container.querySelector("img")).toBeNull();
    expect(screen.getAllByText(new RegExp("<img src=x onerror=alert\\(1\\)>")).length).toBeGreaterThan(1);
  });
});

describe("LibbyMessage", () => {
  it("renders HTML as text, no links", () => {
    const text = XSS + " https://evil.example";
    const { container } = render(
      <LibbyMessage message={{ id: "1", role: "assistant", text, books: [], citations: [], status: "done" }} />
    );
    expect(container.querySelector("img")).toBeNull();
    expect(container.querySelector("a")).toBeNull();
    expect(container).toHaveTextContent(text);
  });

  it.each([
    ["busy", COPY.busy],
    ["serverBusy", COPY.serverBusy],
    ["refused", COPY.refused],
    ["failed", COPY.error],
  ])("status %s shows its copy", (st, copy) => {
    render(<LibbyMessage message={{ id: "1", role: "assistant", text: "", books: [], citations: [], status: st }} />);
    expect(screen.getByText(copy)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
  });

  it("renders cards and chips for the message", () => {
    render(
      <LibbyMessage
        message={{
          id: "1",
          role: "assistant",
          text: "Here",
          books: [book()],
          citations: [{ section: "1.1", title: "T", text: "x" }],
          status: "done",
        }}
      />
    );
    expect(screen.getByText("Fundamentals")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "1.1 T" })).toBeInTheDocument();
  });
});

describe("BookCard", () => {
  it("renders title/reason HTML as text", () => {
    const { container } = render(<BookCard book={book({ title: XSS, reason: XSS, author: XSS })} />);
    expect(container.querySelector("img")).toBeNull();
    expect(screen.getAllByText(XSS).length).toBe(3);
  });

  it.each([
    "javascript:alert(1)",
    "JaVaScRiPt:alert(1)",
    " javascript:alert(1)",
    "	javascript:alert(1)",
    "data:image/svg+xml,x",
    "DATA:text/html,x",
    "ftp://x",
    "//evil.example/c.jpg",
    "/relative/c.jpg",
    "c.jpg",
    "",
    null,
    undefined,
    "not a url",
  ])(
    "bad cover %s renders no img",
    (cover_url) => {
      const { container } = render(<BookCard book={book({ cover_url })} />);
      expect(container.querySelector("img")).toBeNull();
    }
  );

  it.each(["HTTP://x.example/c.jpg", "HtTpS://x.example/c.jpg", " https://x.example/c.jpg"])(
    "http(s) cover %j is allowed",
    (cover_url) => {
      const { container } = render(<BookCard book={book({ cover_url })} />);
      expect(container.querySelector("img")).not.toBeNull();
    }
  );

  it("https cover renders a safe img", () => {
    const { container } = render(<BookCard book={book({ cover_url: "https://x.example/c.jpg" })} />);
    const img = container.querySelector("img");
    expect(img).toHaveAttribute("src", "https://x.example/c.jpg");
    expect(img).toHaveAttribute("referrerpolicy", "no-referrer");
    expect(img).toHaveAttribute("alt", "");
    expect(img).toHaveAttribute("loading", "lazy");
    expect(container.querySelector("a")).toBeNull();
  });

  it("click opens the modal with the id", async () => {
    openBook.mockResolvedValue(true);
    render(<BookCard book={book()} />);
    await userEvent.click(screen.getByRole("button"));
    expect(openBook).toHaveBeenCalledWith(7);
    expect(screen.queryByText(COPY.gone)).toBeNull();
  });

  it("openBook false shows the gone note", async () => {
    openBook.mockResolvedValue(false);
    render(<BookCard book={book()} />);
    await userEvent.click(screen.getByRole("button"));
    expect(await screen.findByText(COPY.gone)).toBeInTheDocument();
  });

  it.each([
    [status(), "Book · 2 of 3 available"],
    [status({ state: "all_out", available: 0, earliest_due: "2026-12-03" }), "Book · All out, back Dec 3"],
    [status({ state: "all_out", available: 0, earliest_due: null }), "Book · All out"],
    [status({ state: "all_requested" }), "Book · All requested, check back soon"],
    [status({ state: "room_use" }), "Book · Room use only"],
  ])("status line %#", (st, expected) => {
    render(<BookCard book={book({ status: st })} />);
    expect(screen.getByText(expected)).toBeInTheDocument();
  });

  it("labels thesis", () => {
    render(<BookCard book={book({ item_type: "thesis" })} />);
    expect(screen.getByText(/^Thesis/)).toBeInTheDocument();
  });
});

describe("LibbyPanel", () => {
  const makeChat = (over = {}) => ({
    messages: [],
    phase: "idle",
    send: vi.fn(),
    retry: vi.fn(),
    newChat: vi.fn(),
    hidden: false,
    ...over,
  });
  const box = () => screen.getByRole("textbox");
  const sendBtn = () => screen.getByRole("button", { name: "Send" });
  const type = (text) => userEvent.type(box(), text, { delay: null });
  const paste = async (text) => {
    await userEvent.click(box());
    await userEvent.paste(text);
  };

  it("empty state shows greeting, chips, notice; chip click sends", async () => {
    const chat = makeChat();
    render(<LibbyPanel chat={chat} onClose={() => {}} />);
    expect(screen.getByText(COPY.greeting)).toBeInTheDocument();
    expect(screen.getByText(COPY.notice)).toBeInTheDocument();
    STARTER_CHIPS.forEach((c) => expect(screen.getByRole("button", { name: c })).toBeInTheDocument());
    await userEvent.click(screen.getByRole("button", { name: "Can I bring water inside?" }));
    expect(chat.send).toHaveBeenCalledWith("Can I bring water inside?");
  });

  it("chips are gone once a message exists", () => {
    const msg = { id: "1", role: "user", text: "hi", books: [], citations: [], status: "done" };
    render(<LibbyPanel chat={makeChat({ messages: [msg] })} onClose={() => {}} />);
    expect(screen.queryByText(COPY.greeting)).toBeNull();
    expect(screen.queryByRole("button", { name: STARTER_CHIPS[0] })).toBeNull();
  });

  it("counter and send limits", async () => {
    render(<LibbyPanel chat={makeChat()} onClose={() => {}} />);
    await paste("a".repeat(399));
    expect(screen.queryByText(/\/500/)).toBeNull();
    expect(sendBtn()).toBeEnabled();
    await type("a");
    expect(screen.getByText("400/500")).toBeInTheDocument();
    await paste("a".repeat(101));
    expect(screen.getByText("501/500")).toBeInTheDocument();
    expect(sendBtn()).toBeDisabled();
  });

  it("whitespace only disables Send", async () => {
    render(<LibbyPanel chat={makeChat()} onClose={() => {}} />);
    await type("   ");
    expect(sendBtn()).toBeDisabled();
  });

  it("Enter sends and clears, Shift+Enter does not", async () => {
    const chat = makeChat();
    render(<LibbyPanel chat={chat} onClose={() => {}} />);
    await type("hello{Shift>}{Enter}{/Shift}there");
    expect(chat.send).not.toHaveBeenCalled();
    expect(box()).toHaveValue("hello\nthere");
    await userEvent.keyboard("{Enter}");
    expect(chat.send).toHaveBeenCalledWith("hello\nthere");
    expect(box()).toHaveValue("");
  });

  it("Enter over the limit does not send", async () => {
    const chat = makeChat();
    render(<LibbyPanel chat={chat} onClose={() => {}} />);
    await paste("a".repeat(501));
    await userEvent.keyboard("{Enter}");
    expect(chat.send).not.toHaveBeenCalled();
  });

  it("streaming disables Send and shows the partial text", async () => {
    const msg = { id: "1", role: "assistant", text: "Partial ans", books: [], citations: [], status: "streaming" };
    render(<LibbyPanel chat={makeChat({ phase: "streaming", messages: [msg] })} onClose={() => {}} />);
    await type("hi");
    expect(sendBtn()).toBeDisabled();
    expect(screen.getByText("Partial ans")).toBeInTheDocument();
    expect(screen.queryByRole("status")).toBeNull();
  });

  it("resting hides the starter chips", () => {
    render(<LibbyPanel chat={makeChat({ phase: "resting" })} onClose={() => {}} />);
    STARTER_CHIPS.forEach((c) => expect(screen.queryByRole("button", { name: c })).toBeNull());
    expect(screen.getByText(COPY.resting)).toBeInTheDocument();
  });

  it("thinking disables Send and shows status", async () => {
    render(<LibbyPanel chat={makeChat({ phase: "thinking" })} onClose={() => {}} />);
    await type("hi");
    expect(sendBtn()).toBeDisabled();
    expect(screen.getByRole("status")).toHaveTextContent("Libby is thinking…");
  });

  it("error shows copy and Retry", async () => {
    const chat = makeChat({ phase: "error" });
    render(<LibbyPanel chat={chat} onClose={() => {}} />);
    expect(screen.getByText(COPY.error)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(chat.retry).toHaveBeenCalled();
  });

  it("resting disables the textarea and shows copy", () => {
    render(<LibbyPanel chat={makeChat({ phase: "resting" })} onClose={() => {}} />);
    expect(box()).toBeDisabled();
    expect(screen.getByText(COPY.resting)).toBeInTheDocument();
    expect(sendBtn()).toBeDisabled();
  });

  it("New chat and close", async () => {
    const chat = makeChat();
    const onClose = vi.fn();
    render(<LibbyPanel chat={chat} onClose={onClose} />);
    await userEvent.click(screen.getByRole("button", { name: "New chat" }));
    expect(chat.newChat).toHaveBeenCalled();
    await userEvent.click(screen.getByRole("button", { name: "Close" }));
    expect(onClose).toHaveBeenCalled();
  });
});
