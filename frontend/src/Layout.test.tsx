import { act, fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { Route, Routes, useNavigate } from "react-router";
import { useActions } from "./actions";
import Layout from "./Layout";
import RangePicker from "./RangePicker";
import { useRange } from "./range";
import { useSession } from "./session";
import { renderAt } from "./test/render";

function RangeProbe() {
  return (
    <>
      <RangePicker />
      <p>range={useRange()}</p>
    </>
  );
}

describe("Layout and range", () => {
  it("shows nav, user and sign-out", () => {
    const { session } = renderAt(
      <Routes>
        <Route element={<Layout />}>
          <Route path="*" element={<p>child</p>} />
        </Route>
      </Routes>,
      { url: "/storage" },
    );
    expect(screen.getByText("child")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "alice" })).toHaveAttribute("href", "/account");
    // the role's full name: "admin" alone reads like a project admin (D115 U3.15)
    expect(screen.getByRole("link", { name: "alice" }).parentElement).toHaveTextContent("alice (cluster admin)");
    expect(screen.getByRole("link", { name: "Storage pools" })).toHaveClass("active");
    expect(screen.getByRole("link", { name: "Overview" })).not.toHaveClass("active");
    expect(screen.getByRole("link", { name: "Custom volumes" })).not.toHaveClass("active");
    fireEvent.click(screen.getByRole("button", { name: "Sign out" }));
    expect(session.onLogout).toHaveBeenCalled();
  });

  it("reads and sets the range in the URL, defaulting to 1h", () => {
    renderAt(<RangeProbe />, { url: "/x?range=12345&keep=1" });
    expect(screen.getByText("range=3600")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "1h" })).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(screen.getByRole("button", { name: "7d" }));
    expect(screen.getByText("range=604800")).toBeInTheDocument();
  });
});

it("useSession needs a provider", () => {
  function Bare() {
    useSession();
    return null;
  }
  vi.spyOn(console, "error").mockImplementation(() => {});
  expect(() => render(<Bare />)).toThrow("useSession outside SessionContext");
});

it("skips to the page without changing the address (D115 review)", async () => {
    renderAt(
      <Routes>
        <Route element={<Layout />}>
          <Route path="*" element={<p>the page</p>} />
        </Route>
      </Routes>,
      { url: "/settings#notifications" },
    );
    fireEvent.click(await screen.findByRole("link", { name: "Skip to the page" }));
  expect(document.activeElement).toBe(screen.getByRole("main"));
});

it("custom volumes are their own entry, not Storage pools' (D115 docs review)", () => {
  renderAt(
    <Routes>
      <Route element={<Layout />}>
        <Route path="*" element={<p>child</p>} />
      </Route>
    </Routes>,
    { url: "/storage/volumes" },
  );
  expect(screen.getByRole("link", { name: "Custom volumes" })).toHaveClass("active");
  expect(screen.getByRole("link", { name: "Storage pools" })).not.toHaveClass("active");
});

it("keeps Storage pools lit on a pool's page (D115 review)", () => {
  renderAt(
    <Routes>
      <Route element={<Layout />}>
        <Route path="*" element={<p>child</p>} />
      </Route>
    </Routes>,
    { url: "/storage/pools/local" },
  );
  expect(screen.getByRole("link", { name: "Storage pools" })).toHaveClass("active");
  expect(screen.getByRole("link", { name: "Custom volumes" })).not.toHaveClass("active");
});

it("counts the changes still going in the header (D115 U3.17)", async () => {
  let finish: () => void = () => {};
  function Busy() {
    const { run } = useActions();
    return (
      <button type="button" onClick={() => void run("Start c1", () => new Promise<void>((r) => (finish = r)))}>
        go
      </button>
    );
  }
  renderAt(
    <Routes>
      <Route element={<Layout />}>
        <Route path="*" element={<Busy />} />
      </Route>
    </Routes>,
  );
  expect(screen.queryByText(/changes? running/)).toBeNull();
  fireEvent.click(screen.getByText("go"));
  fireEvent.click(screen.getByText("go"));
  expect(await screen.findByText(/2 changes running/)).toHaveTextContent("⏳ 2 changes running");
  // the hourglass isn't read out (review)
  expect(screen.getByText("⏳")).toHaveAttribute("aria-hidden", "true");
  await act(async () => finish());
  expect(screen.getByText(/1 change running/)).toBeInTheDocument();
});

it("folds the menu behind a button on a narrow screen, and folds it again on going anywhere (D115 U4.21)", () => {
  renderAt(
    <Routes>
      <Route element={<Layout />}>
        <Route path="*" element={<p>child</p>} />
      </Route>
    </Routes>,
    { url: "/instances" },
  );
  const toggle = screen.getByRole("button", { name: "Menu" });
  const menu = screen.getByRole("navigation", { name: "Main" });
  expect(toggle).toHaveAttribute("aria-expanded", "false");
  expect(toggle).toHaveAttribute("aria-controls", menu.id);
  expect(menu).not.toHaveClass("open");
  fireEvent.click(toggle);
  expect(toggle).toHaveAttribute("aria-expanded", "true");
  expect(menu).toHaveClass("open");
  fireEvent.click(toggle);
  expect(menu).not.toHaveClass("open");
  fireEvent.click(toggle);
  fireEvent.click(screen.getByRole("link", { name: "Profiles" }));
  expect(menu).not.toHaveClass("open");
  expect(toggle).toHaveAttribute("aria-expanded", "false");
  // the top bar's selects keep their names (the labels are only hidden from sight there),
  // and the theme's options say what they are
  expect(screen.getByRole("combobox", { name: "Project" })).toBeInTheDocument();
  expect(screen.getByRole("combobox", { name: "Theme" })).toHaveDisplayValue("System theme");
});

it("keeps the menu folded after Back, and folds it on a link to the page it's on (D115 U4.21 review)", () => {
  function Back() {
    const go = useNavigate();
    return (
      <button type="button" onClick={() => void go(-1)}>
        back
      </button>
    );
  }
  renderAt(
    <Routes>
      <Route element={<Layout />}>
        <Route path="*" element={<Back />} />
      </Route>
    </Routes>,
    { url: "/instances" },
  );
  const toggle = screen.getByRole("button", { name: "Menu" });
  const menu = screen.getByRole("navigation", { name: "Main" });
  fireEvent.click(toggle);
  fireEvent.click(screen.getByRole("link", { name: "Profiles" }));
  expect(screen.getByRole("main")).toHaveFocus(); // not lost as the menu hides
  fireEvent.click(screen.getByRole("button", { name: "back" }));
  expect(menu).not.toHaveClass("open");
  fireEvent.click(toggle);
  fireEvent.click(screen.getByRole("link", { name: "Instances" })); // the page it's on
  expect(menu).not.toHaveClass("open");
});
