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

import { libbyEnabled, streamLibbyChat } from "../../api/libby.js";
import MainLayout from "../MainLayout.jsx";
import { readFileSync } from "node:fs";

function renderLayout() {
  return render(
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

const launcher = () => screen.queryByRole("button", { name: "Open Libby" });

beforeEach(() => {
  sessionStorage.clear();
  localStorage.clear();
  sessionStorage.setItem("id_number", "A");
  libbyEnabled.mockReset().mockReturnValue(true);
  streamLibbyChat.mockReset();
});

describe("MainLayout Libby launcher", () => {
  it.each(["admin", "attendance", "", "somethingelse"])("role %j sees no launcher", (role) => {
    if (role) sessionStorage.setItem("role", role);
    renderLayout();
    expect(launcher()).toBeNull();
  });

  it.each(["student", "faculty"])("%s sees it with the flag on", (role) => {
    sessionStorage.setItem("role", role);
    renderLayout();
    expect(launcher()).toBeInTheDocument();
  });

  it("missing role key sees no launcher", () => {
    sessionStorage.removeItem("role");
    localStorage.removeItem("role");
    renderLayout();
    expect(launcher()).toBeNull();
  });

  it("flag off hides the launcher", () => {
    libbyEnabled.mockReturnValue(false);
    sessionStorage.setItem("role", "student");
    renderLayout();
    expect(launcher()).toBeNull();
  });

  it("clicking toggles the panel", async () => {
    sessionStorage.setItem("role", "student");
    renderLayout();
    expect(screen.queryByRole("region", { name: "Libby" })).toBeNull();
    await userEvent.click(launcher());
    expect(screen.getByRole("region", { name: "Libby" })).toBeInTheDocument();
    await userEvent.click(launcher());
    expect(screen.queryByRole("region", { name: "Libby" })).toBeNull();
  });

  it("conversation survives navigation", async () => {
    sessionStorage.setItem("role", "student");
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

  it("503 hides the launcher", async () => {
    sessionStorage.setItem("role", "student");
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
    sessionStorage.setItem("role", "faculty");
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
    sessionStorage.setItem("role", "student");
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
