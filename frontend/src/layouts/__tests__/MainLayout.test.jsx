import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, act } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Routes, Route, Link } from "react-router-dom";

vi.mock("../../components/layout/header/Header.jsx", () => ({ default: () => <div>header</div> }));
vi.mock("../../components/layout/header/UserMenu.jsx", () => ({ default: () => null }));
vi.mock("../../components/layout/Sidebar.jsx", () => ({ default: () => <nav>sidebar</nav> }));
vi.mock("../../components/layout/BottomNav.jsx", () => ({ default: () => <nav>bottomnav</nav> }));
vi.mock("../../components/library/showbook/ShowBook.jsx", () => ({ default: () => null }));
vi.mock("../../api/books.js", () => ({ getBooks: vi.fn(), getAllBorrowers: vi.fn() }));
vi.mock("../../api/libby.js", () => ({ libbyEnabled: vi.fn(), streamLibbyChat: vi.fn() }));
vi.mock("../../contexts/useUsers.jsx", () => ({ useUser: vi.fn() }));

import { libbyEnabled, streamLibbyChat } from "../../api/libby.js";
import { useUser } from "../../contexts/useUsers.jsx";
import { STORAGE_KEY } from "../../components/libby/libby.util.js";
import MainLayout from "../MainLayout.jsx";
import { readFileSync } from "node:fs";

function layoutTree() {
  return (
    <MemoryRouter initialEntries={["/a"]}>
      <Routes>
        <Route element={<MainLayout />}>
          <Route
            path="/a"
            element={
              <div>
                page a <Link to="/b">go b</Link>
              </div>
            }
          />
          <Route path="/b" element={<div>page b</div>} />
        </Route>
      </Routes>
    </MemoryRouter>
  );
}
const renderLayout = () => render(layoutTree());

const launcher = () => screen.queryByRole("button", { name: "Open Libby" });

// The launcher reads the role and the chat owner from the auth context, not storage.
function setUser(user, loading = false) {
  useUser.mockReturnValue({ user, loading, login: vi.fn(), logout: vi.fn() });
}
const setRole = (role, idNumber = "A") => setUser({ id: 1, role, profile: { id_number: idNumber } });

beforeEach(() => {
  sessionStorage.clear();
  localStorage.clear();
  sessionStorage.setItem("access", "token");
  libbyEnabled.mockReset().mockReturnValue(true);
  streamLibbyChat.mockReset();
  useUser.mockReset();
  setUser(null);
});

describe("MainLayout Libby launcher", () => {
  it.each(["admin", "attendance", "", "somethingelse"])("role %j sees no launcher", (role) => {
    setRole(role);
    renderLayout();
    expect(launcher()).toBeNull();
  });

  it.each(["student", "faculty"])("%s sees it with the flag on", (role) => {
    setRole(role);
    renderLayout();
    expect(launcher()).toBeInTheDocument();
  });

  it("user without a role sees no launcher", () => {
    setUser({ profile: { id_number: "A" } });
    renderLayout();
    expect(launcher()).toBeNull();
  });

  it("logged out (no user) sees no launcher", () => {
    setUser(null, false);
    renderLayout();
    expect(launcher()).toBeNull();
  });

  it("user still loading sees no launcher", () => {
    setUser(null, true);
    renderLayout();
    expect(launcher()).toBeNull();
  });

  it("outside AuthProvider (context is null) sees no launcher", () => {
    useUser.mockReturnValue(null);
    renderLayout();
    expect(launcher()).toBeNull();
  });

  it("a stale role key in storage does not open the gate", () => {
    sessionStorage.setItem("role", "student");
    localStorage.setItem("role", "student");
    setUser(null, true);
    renderLayout();
    expect(launcher()).toBeNull();
  });

  it("flag off hides the launcher", () => {
    libbyEnabled.mockReturnValue(false);
    setRole("student");
    renderLayout();
    expect(launcher()).toBeNull();
  });

  it("clicking toggles the panel", async () => {
    setRole("student");
    renderLayout();
    expect(screen.queryByRole("region", { name: "Libby" })).toBeNull();
    await userEvent.click(launcher());
    expect(screen.getByRole("region", { name: "Libby" })).toBeInTheDocument();
    await userEvent.click(launcher());
    expect(screen.queryByRole("region", { name: "Libby" })).toBeNull();
  });

  it("conversation survives navigation", async () => {
    setRole("student");
    streamLibbyChat.mockImplementationOnce(async ({ onEvent }) => {
      onEvent("delta", { text: "Hello there" });
      onEvent("done", {});
      return { ok: true };
    });
    renderLayout();
    await userEvent.click(launcher());
    await userEvent.type(screen.getByRole("textbox"), "hi libby");
    await userEvent.click(screen.getByRole("button", { name: "Send" }));
    expect(await screen.findByText("Hello there")).toBeInTheDocument();

    await userEvent.click(screen.getByText("go b"));
    expect(screen.getByText("page b")).toBeInTheDocument();
    // the panel itself stays open across the route change
    expect(screen.getByRole("region", { name: "Libby" })).toBeInTheDocument();
    expect(screen.getByText("Hello there")).toBeInTheDocument();
    expect(screen.getByText("hi libby")).toBeInTheDocument();
  });

  it("chat survives a reload for the same user", async () => {
    setRole("student");
    streamLibbyChat.mockImplementationOnce(async ({ onEvent }) => {
      onEvent("delta", { text: "Hello there" });
      onEvent("done", {});
      return { ok: true };
    });
    const first = renderLayout();
    await userEvent.click(launcher());
    await userEvent.type(screen.getByRole("textbox"), "hi libby");
    await userEvent.click(screen.getByRole("button", { name: "Send" }));
    expect(await screen.findByText("Hello there")).toBeInTheDocument();
    first.unmount();

    renderLayout();
    await userEvent.click(launcher());
    expect(screen.getByText("Hello there")).toBeInTheDocument();
    expect(screen.getByText("hi libby")).toBeInTheDocument();
  });

  it("restores the chat once the user finishes loading", async () => {
    const { rerender } = renderLayout();
    expect(launcher()).toBeNull();

    // seed A's saved chat, then let /getUser/ resolve
    sessionStorage.setItem(STORAGE_KEY, JSON.stringify({
      owner: "A",
      messages: [{ id: "1", role: "user", text: "saved question", books: [], citations: [], status: "done" }],
      restingUntil: 0,
      hidden: false,
    }));
    setRole("student");
    rerender(layoutTree());
    await userEvent.click(launcher());
    expect(screen.getByText("saved question")).toBeInTheDocument();
  });

  it("another user never sees the previous user's chat", async () => {
    setRole("student", "A");
    streamLibbyChat.mockImplementationOnce(async ({ onEvent }) => {
      onEvent("delta", { text: "for A only" });
      onEvent("done", {});
      return { ok: true };
    });
    const { rerender } = renderLayout();
    await userEvent.click(launcher());
    await userEvent.type(screen.getByRole("textbox"), "A asks");
    await userEvent.click(screen.getByRole("button", { name: "Send" }));
    expect(await screen.findByText("for A only")).toBeInTheDocument();

    setRole("student", "B");
    rerender(layoutTree());
    await userEvent.click(launcher());
    expect(screen.getByRole("region", { name: "Libby" })).toBeInTheDocument();
    expect(screen.queryByText("for A only")).toBeNull();
    expect(screen.queryByText("A asks")).toBeNull();
  });

  it("503 hides the launcher", async () => {
    setRole("student");
    streamLibbyChat.mockResolvedValueOnce({ ok: false, status: 503, code: "disabled" });
    renderLayout();
    await userEvent.click(launcher());
    await userEvent.type(screen.getByRole("textbox"), "hi");
    await act(async () => {
      await userEvent.click(screen.getByRole("button", { name: "Send" }));
    });
    expect(launcher()).toBeNull();
    expect(screen.queryByRole("region", { name: "Libby" })).toBeNull();
  });

  it("403 hides the launcher", async () => {
    setRole("faculty");
    streamLibbyChat.mockResolvedValueOnce({ ok: false, status: 403, code: "forbidden" });
    renderLayout();
    await userEvent.click(launcher());
    await userEvent.type(screen.getByRole("textbox"), "hi");
    await act(async () => {
      await userEvent.click(screen.getByRole("button", { name: "Send" }));
    });
    expect(launcher()).toBeNull();
  });

  it("open panel sits in a dock with a bounded height", async () => {
    setRole("student");
    renderLayout();
    await userEvent.click(launcher());
    const panel = screen.getByRole("region", { name: "Libby" });
    expect(panel.parentElement.className).toMatch(/dock/);

    // jsdom has no layout, so pin the CSS contract: the desktop dock has a bounded
    // height, the panel fills it, and only the message list scrolls.
    // The first occurrence of each selector is the desktop (non-media) rule.
    const libbyCss = readFileSync(
      "src/styles/components/libby.module.css",
      "utf-8"
    );
    const rule = (sel) => {
      const start = libbyCss.indexOf("." + sel + " {");
      if (start === -1) return "";
      return libbyCss.slice(libbyCss.indexOf("{", start) + 1, libbyCss.indexOf("}", start));
    };
    expect(rule("dock")).toMatch(/height:\s*min\(/);
    expect(rule("panel")).toMatch(/height:\s*100%/);
    expect(rule("list")).toMatch(/overflow-y:\s*auto/);
    expect(rule("list")).toMatch(/min-height:\s*0/);

    // Mobile: the media block must reset the desktop size so the insets decide the dock (full width,
    // stopping above the launcher); otherwise width/height win over right/bottom.
    const media = libbyCss.slice(libbyCss.lastIndexOf("@media (max-width: 768px)"));
    const mobileDock = media.slice(media.indexOf(".dock {"), media.indexOf("}", media.indexOf(".dock {")));
    expect(mobileDock).toMatch(/width: *auto/);
    expect(mobileDock).toMatch(/height: *auto/);
    expect(mobileDock).toMatch(/inset:/);
  });
});
