import { useEffect } from "react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, act } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, useNavigate } from "react-router-dom";

vi.mock("../ShowBook.jsx", () => ({
  default: ({ currBook, onConfirmEdit, setShowBook, refreshBooks, allBorrowers }) => (
    <div data-testid="modal">
      <span data-testid="title">{currBook.title}</span>
      <span data-testid="avail">{String(currBook.available_copies)}</span>
      <span data-testid="borrowers">{allBorrowers.length}</span>
      <button onClick={() => refreshBooks()}>refresh</button>
      <button onClick={() => onConfirmEdit({ ...currBook, title: "Edited" })}>edit</button>
      <button onClick={() => setShowBook(false)}>close</button>
    </div>
  ),
}));
vi.mock("../../../../api/books.js", () => ({
  getBooks: vi.fn(),
  getAllBorrowers: vi.fn(),
}));

import { getBooks, getAllBorrowers } from "../../../../api/books.js";
import { BookModalProvider, useBookModal } from "../BookModalProvider.jsx";

const book = (id, extra = {}) => ({ id, title: `Book ${id}`, available_copies: 1, copies: [], ...extra });

let api;
function Probe() {
  const ctx = useBookModal();
  useEffect(() => {
    api = ctx;
  });
  return null;
}
function NavButton() {
  const navigate = useNavigate();
  return <button onClick={() => navigate("/elsewhere")}>navigate</button>;
}
function setup() {
  return render(
    <MemoryRouter>
      <BookModalProvider>
        <Probe />
        <NavButton />
      </BookModalProvider>
    </MemoryRouter>
  );
}

beforeEach(() => {
  vi.resetAllMocks();
  getBooks.mockResolvedValue({ status: 200, data: [book(1), book(2)] });
  getAllBorrowers.mockResolvedValue({ status: 200, data: [{ id: 9 }] });
});

describe("BookModalProvider", () => {
  it("openBook(id) fetches and shows the matching title", async () => {
    setup();
    let ok;
    await act(async () => {
      ok = await api.openBook("2");
    });
    expect(ok).toBe(true);
    expect(screen.getByTestId("title")).toHaveTextContent("Book 2");
    expect(api.showBook).toBe(true);
  });

  it("unknown id returns false and shows nothing", async () => {
    setup();
    let ok;
    await act(async () => {
      ok = await api.openBook(999);
    });
    expect(ok).toBe(false);
    expect(screen.queryByTestId("modal")).toBeNull();
  });

  it("full book object skips getBooks", async () => {
    setup();
    await act(async () => {
      await api.openBook(book(5));
    });
    expect(getBooks).not.toHaveBeenCalled();
    expect(screen.getByTestId("title")).toHaveTextContent("Book 5");
  });

  it("borrowers fetched once across two opens", async () => {
    setup();
    await act(async () => {
      await api.openBook(book(1));
    });
    expect(screen.getByTestId("borrowers")).toHaveTextContent("1");
    await act(async () => {
      await api.openBook(book(2));
    });
    expect(getAllBorrowers).toHaveBeenCalledTimes(1);
  });

  it("refreshBooks notifies listeners and updates the open book", async () => {
    setup();
    const fn = vi.fn();
    act(() => {
      api.onBooksChanged(fn);
    });
    await act(async () => {
      await api.openBook(book(1));
    });
    getBooks.mockResolvedValue({ status: 200, data: [book(1, { available_copies: 0 }), book(2)] });
    await userEvent.click(screen.getByText("refresh"));
    expect(screen.getByTestId("avail")).toHaveTextContent("0");
    expect(fn).toHaveBeenCalledWith({ type: "refresh" });
  });

  it("refreshBooks closes the modal if the book vanished", async () => {
    setup();
    await act(async () => {
      await api.openBook(book(1));
    });
    getBooks.mockResolvedValue({ status: 200, data: [book(2)] });
    await userEvent.click(screen.getByText("refresh"));
    expect(screen.queryByTestId("modal")).toBeNull();
  });

  it("onConfirmEdit notifies edited with previous", async () => {
    setup();
    const fn = vi.fn();
    act(() => {
      api.onBooksChanged(fn);
    });
    const original = book(1);
    await act(async () => {
      await api.openBook(original);
    });
    await userEvent.click(screen.getByText("edit"));
    expect(fn).toHaveBeenCalledWith({
      type: "edited",
      book: { ...original, title: "Edited" },
      previous: original,
    });
    expect(screen.getByTestId("title")).toHaveTextContent("Edited");
  });

  it("close hides the modal", async () => {
    setup();
    await act(async () => {
      await api.openBook(book(1));
    });
    await userEvent.click(screen.getByText("close"));
    expect(screen.queryByTestId("modal")).toBeNull();
  });

  it("unsubscribe stops notifications", async () => {
    setup();
    const fn = vi.fn();
    let off;
    act(() => {
      off = api.onBooksChanged(fn);
    });
    off();
    await act(async () => {
      await api.openBook(book(1));
    });
    await userEvent.click(screen.getByText("refresh"));
    expect(fn).not.toHaveBeenCalled();
  });

  it("raw setters (Library open path) still load borrowers", async () => {
    setup();
    await act(async () => {
      api.setActiveBook(book(1));
      api.setShowBook(true);
    });
    expect(getAllBorrowers).toHaveBeenCalledTimes(1);
    expect(screen.getByTestId("borrowers")).toHaveTextContent("1");
  });

  it("closes the modal on route change", async () => {
    setup();
    await act(async () => {
      await api.openBook(book(1));
    });
    expect(screen.getByTestId("modal")).toBeInTheDocument();
    await userEvent.click(screen.getByText("navigate"));
    expect(screen.queryByTestId("modal")).toBeNull();
  });
});
