import { fireEvent, render, screen } from "@testing-library/react";
import { StrictMode, useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router";
import * as api from "./api";
import Confirm from "./Confirm";
import JumpBox from "./JumpBox";
import ActionsProvider from "./ActionsProvider";
import { useActions } from "./actions";
import Tabs from "./Tabs";
import { tabPanel } from "./tabPanel";

afterEach(() => vi.restoreAllMocks());

function Tabbed() {
  const [tab, setTab] = useState("a");
  const tabs = [
    { id: "a", label: "Alpha" },
    { id: "b", label: "Beta" },
    { id: "c", label: "Gamma" },
  ];
  return (
    <>
      <Tabs name="t" label="Sections" tabs={tabs} current={tab} onSelect={setTab} />
      <div {...tabPanel("t", tab)}>panel {tab}</div>
    </>
  );
}

describe("tabs as a tablist (D115 U4.20)", () => {
  it("say which is selected, take one tab stop; the arrows, Home and End move the focus, Enter or a click opens", () => {
    render(<Tabbed />);
    const list = screen.getByRole("tablist", { name: "Sections" });
    const tab = (name: string) => screen.getByRole("tab", { name });
    expect(tab("Alpha")).toHaveAttribute("aria-selected", "true");
    expect(tab("Alpha")).toHaveAttribute("tabindex", "0");
    expect(tab("Beta")).toHaveAttribute("tabindex", "-1");
    expect(screen.getByRole("tabpanel", { name: "Alpha" })).toHaveTextContent("panel a");
    expect(tab("Alpha")).toHaveAttribute("aria-controls", "t-panel");
    tab("Alpha").focus();
    // manual activation (review): moving doesn't open, so the console's shell doesn't start
    // on the way past, and history doesn't fill with tabs
    fireEvent.keyDown(list, { key: "ArrowRight" });
    expect(tab("Beta")).toHaveFocus();
    expect(tab("Alpha")).toHaveAttribute("aria-selected", "true");
    fireEvent.keyDown(list, { key: "ArrowRight" }); // on from the focused one, not the selected
    expect(tab("Gamma")).toHaveFocus();
    fireEvent.keyDown(list, { key: "ArrowRight" }); // round to the first
    expect(tab("Alpha")).toHaveFocus();
    fireEvent.keyDown(list, { key: "ArrowLeft" }); // and back to the last
    expect(tab("Gamma")).toHaveFocus();
    fireEvent.keyDown(list, { key: "Home" });
    expect(tab("Alpha")).toHaveFocus();
    fireEvent.keyDown(list, { key: "End" });
    expect(tab("Gamma")).toHaveFocus();
    fireEvent.click(tab("Gamma")); // Enter or Space on a button is its click
    expect(tab("Gamma")).toHaveAttribute("aria-selected", "true");
    expect(tab("Gamma")).toHaveAttribute("tabindex", "0");
    expect(tab("Alpha")).toHaveAttribute("tabindex", "-1");
    expect(screen.getByRole("tabpanel", { name: "Gamma" })).toHaveTextContent("panel c");
    // keys it doesn't know, and the browser's own (Alt+Left is Back), are left alone
    expect(fireEvent.keyDown(list, { key: "constructor" })).toBe(true);
    expect(fireEvent.keyDown(list, { key: "ArrowLeft", altKey: true })).toBe(true);
    expect(tab("Gamma")).toHaveFocus();
  });

  it("are one tab stop even when none is selected, and arrows start from it", () => {
    render(<Tabs name="p" label="Pages" tabs={[{ id: "x", label: "X" }, { id: "y", label: "Y" }]} current="" onSelect={() => {}} />);
    expect(screen.getByRole("tab", { name: "X" })).toHaveAttribute("tabindex", "0");
    expect(screen.getByRole("tab", { name: "Y" })).toHaveAttribute("tabindex", "-1");
    fireEvent.keyDown(screen.getByRole("tablist"), { key: "ArrowRight" }); // focus outside: from the first
    expect(screen.getByRole("tab", { name: "Y" })).toHaveFocus();
  });
});

describe("modal dialogs (D115 U4.20)", () => {
  function Opener({ onCancel = () => {} }: { onCancel?: () => void }) {
    const [open, setOpen] = useState(false);
    return (
      <>
        <button type="button" onClick={() => setOpen(true)}>
          open
        </button>
        <input aria-label="behind" />
        {open && (
          <Confirm
            title="Sure?"
            confirmLabel="Yes"
            onCancel={() => {
              onCancel();
              setOpen(false);
            }}
            onConfirm={() => setOpen(false)}
          >
            <input aria-label="inside" />
          </Confirm>
        )}
      </>
    );
  }

  it("keep Tab inside, close on Escape wherever the focus is, and give the focus back", () => {
    const cancelled = vi.fn();
    render(<Opener onCancel={cancelled} />);
    const opener = screen.getByRole("button", { name: "open" });
    opener.focus();
    fireEvent.click(opener);
    const cancel = screen.getByRole("button", { name: "Cancel" });
    const yes = screen.getByRole("button", { name: "Yes" });
    const inside = screen.getByRole("textbox", { name: "inside" });
    expect(cancel).toHaveFocus();
    // Tab from the last goes to the first, Shift+Tab from the first to the last
    yes.focus();
    fireEvent.keyDown(document, { key: "Tab" });
    expect(inside).toHaveFocus();
    fireEvent.keyDown(document, { key: "Tab", shiftKey: true });
    expect(yes).toHaveFocus();
    // in the middle, the browser moves it: not prevented (review)
    cancel.focus();
    expect(fireEvent.keyDown(document, { key: "Tab" })).toBe(true);
    // focus escaped, Shift+Tab: back in at the end
    screen.getByRole("textbox", { name: "behind" }).focus();
    fireEvent.keyDown(document, { key: "Tab", shiftKey: true });
    expect(yes).toHaveFocus();
    // focus escaped (a click on the backdrop): Tab brings it back in
    screen.getByRole("textbox", { name: "behind" }).focus();
    fireEvent.keyDown(document, { key: "Tab" });
    expect(inside).toHaveFocus();
    // Escape from anywhere; focus put somewhere else stays there (review)
    const behind = screen.getByRole("textbox", { name: "behind" });
    behind.focus();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(cancelled).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(behind).toHaveFocus();
    // from inside, the focus goes back to the opener
    opener.focus();
    fireEvent.click(opener);
    fireEvent.keyDown(document, { key: "Escape" });
    expect(opener).toHaveFocus();
  });

  it("answer only on top: Escape closes the upper of two", () => {
    const lower = vi.fn();
    const upper = vi.fn();
    render(
      <>
        <Confirm title="Lower" confirmLabel="OK" onCancel={lower} onConfirm={() => {}} />
        <Confirm title="Upper" confirmLabel="OK" onCancel={upper} onConfirm={() => {}} />
      </>,
    );
    fireEvent.keyDown(document, { key: "Escape" });
    expect(upper).toHaveBeenCalledTimes(1);
    expect(lower).not.toHaveBeenCalled();
    // other keys do nothing
    fireEvent.keyDown(document, { key: "a" });
    expect(upper).toHaveBeenCalledTimes(1);
  });
});

describe("modal dialogs, the review's cases (D115 U4.20)", () => {
  it("leave Escape to an input method composing, or a field that used it", () => {
    const cancelled = vi.fn();
    render(
      <Confirm title="Sure?" confirmLabel="Yes" onCancel={cancelled} onConfirm={() => {}}>
        <input aria-label="own" onKeyDown={(e) => e.key === "Escape" && e.preventDefault()} />
      </Confirm>,
    );
    fireEvent.keyDown(document, { key: "Escape", isComposing: true });
    fireEvent.keyDown(screen.getByRole("textbox", { name: "own" }), { key: "Escape" });
    expect(cancelled).not.toHaveBeenCalled();
  });

  it("send the focus to the page when what opened it is gone", () => {
    function Row() {
      const [gone, setGone] = useState(false);
      const [open, setOpen] = useState(false);
      return (
        <main id="main" tabIndex={-1}>
          {!gone && (
            <button type="button" onClick={() => setOpen(true)}>
              delete
            </button>
          )}
          {open && (
            <Confirm
              title="Delete?"
              confirmLabel="Delete"
              onCancel={() => setOpen(false)}
              onConfirm={() => {
                setGone(true);
                setOpen(false);
              }}
            />
          )}
        </main>
      );
    }
    render(<Row />);
    screen.getByRole("button", { name: "delete" }).focus();
    fireEvent.click(screen.getByRole("button", { name: "delete" }));
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    expect(screen.getByRole("main")).toHaveFocus();
  });

  it("skip what Tab can't reach: a closed <details>, unchecked radios of a group", () => {
    render(
      <Confirm title="Pick" confirmLabel="Yes" onCancel={() => {}} onConfirm={() => {}}>
        <label>
          <input type="radio" name="g" defaultChecked /> a
        </label>
        <label>
          <input type="radio" name="g" /> b
        </label>
        <details>
          <summary>more</summary>
          <button type="button">hidden away</button>
        </details>
      </Confirm>,
    );
    // first in Tab order: the checked radio; last: Yes (the details' button is out of reach)
    screen.getByRole("button", { name: "Yes" }).focus();
    fireEvent.keyDown(document, { key: "Tab" });
    expect(screen.getByRole("radio", { name: "a" })).toHaveFocus();
    fireEvent.keyDown(document, { key: "Tab", shiftKey: true });
    expect(screen.getByRole("button", { name: "Yes" })).toHaveFocus();
  });

  it("keeps the focus inside under StrictMode's rehearsal, and still gives it back on closing", () => {
    // the Go to box, whose input takes the focus once (autoFocus): Confirm refocuses its own
    vi.spyOn(api, "fetchInstances").mockResolvedValue([]);
    render(
      <StrictMode>
        <MemoryRouter>
          <JumpBox pages={[]} projects={[]} members={false} />
        </MemoryRouter>
      </StrictMode>,
    );
    const opener = screen.getByRole("button", { name: /Go to/ });
    opener.focus();
    fireEvent.click(opener);
    expect(screen.getByRole("combobox")).toHaveFocus();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(opener).toHaveFocus();
  });

  it("reach a radio group with none checked, by its first radio (review)", () => {
    render(
      <Confirm title="Add USB" confirmLabel="Add" onCancel={() => {}} onConfirm={() => {}}>
        <label>
          <input type="radio" name="usb" /> one
        </label>
        <label>
          <input type="radio" name="usb" /> two
        </label>
        <input aria-label="Device name" />
        <fieldset disabled>
          <input aria-label="off" />
        </fieldset>
      </Confirm>,
    );
    screen.getByRole("button", { name: "Add" }).focus();
    fireEvent.keyDown(document, { key: "Tab" });
    expect(screen.getByRole("radio", { name: "one" })).toHaveFocus();
    screen.getByRole("textbox", { name: "Device name" }).focus();
    expect(fireEvent.keyDown(document, { key: "Tab", shiftKey: true })).toBe(true); // the browser's to move
  });

  it("go back to the first opener after a chain, and fall back to the page with no opener (review)", () => {
    function Chain() {
      const [step, setStep] = useState(0);
      return (
        <main id="main" tabIndex={-1}>
          <button type="button" onClick={() => setStep(1)}>
            start
          </button>
          {step === 1 && <Confirm title="A" confirmLabel="Next" onCancel={() => setStep(0)} onConfirm={() => setStep(2)} />}
          {step === 2 && <Confirm title="B" confirmLabel="Done" onCancel={() => setStep(0)} onConfirm={() => setStep(0)} />}
        </main>
      );
    }
    render(<Chain />);
    const start = screen.getByRole("button", { name: "start" });
    start.focus();
    fireEvent.click(start);
    const next = screen.getByRole("button", { name: "Next" });
    next.focus();
    fireEvent.click(next);
    expect(screen.getByRole("dialog", { name: "B" })).toBeInTheDocument();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(start).toHaveFocus();
    // opened with nothing focused (a click in Safari): to the page
    (document.activeElement as HTMLElement).blur();
    fireEvent.click(start);
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.getByRole("main")).toHaveFocus();
  });

  it("make the page behind inert while open, outside it themselves, one dialog over another included (D115, deferred)", () => {
    const root = document.createElement("div");
    root.id = "root";
    document.body.append(root);
    function Two() {
      const [n, setN] = useState(0);
      return (
        <>
          <button type="button" onClick={() => setN(1)}>
            open
          </button>
          {n >= 1 && <Confirm title="A" confirmLabel="Next" onCancel={() => setN(0)} onConfirm={() => setN(2)} />}
          {n >= 2 && <Confirm title="B" confirmLabel="Done" onCancel={() => setN(1)} onConfirm={() => setN(0)} />}
        </>
      );
    }
    render(<Two />, { container: root });
    expect(root).not.toHaveAttribute("inert");
    fireEvent.click(screen.getByRole("button", { name: "open" }));
    expect(root).toHaveAttribute("inert");
    expect(root).not.toContainElement(screen.getByRole("dialog", { name: "A" }));
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    expect(screen.getAllByRole("dialog")).toHaveLength(2);
    fireEvent.keyDown(document, { key: "Escape" }); // B closes; A is still open
    expect(screen.getAllByRole("dialog")).toHaveLength(1);
    expect(root).toHaveAttribute("inert");
    // the focus goes into A, not to the inert page behind (review)
    expect(screen.getByRole("dialog", { name: "A" })).toContainElement(document.activeElement as HTMLElement);
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(root).not.toHaveAttribute("inert");
    root.remove();
  });

  it("leave #root alone after StrictMode's rehearsal, and keep the toasts outside it, live and closeable (review)", async () => {
    const root = document.createElement("div");
    root.id = "root";
    document.body.append(root);
    function Page() {
      const { run } = useActions();
      const [open, setOpen] = useState(false);
      return (
        <>
          <button type="button" onClick={() => setOpen(true)}>
            open
          </button>
          {open && (
            <Confirm
              title="Save"
              confirmLabel="Save"
              onCancel={() => setOpen(false)}
              onConfirm={() => void run("Save it", () => Promise.reject(new Error("must use https")))}
            />
          )}
        </>
      );
    }
    render(
      <StrictMode>
        <MemoryRouter>
          <ActionsProvider>
            <Page />
          </ActionsProvider>
        </MemoryRouter>
      </StrictMode>,
      { container: root },
    );
    fireEvent.click(screen.getByRole("button", { name: "open" }));
    expect(root).toHaveAttribute("inert");
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    // the dialog stays; its failure is in a toast outside the inert page
    const toasts = await screen.findByRole("list", { name: "Actions" });
    expect(root).not.toContainElement(toasts);
    expect(await screen.findByText(/Save it: must use https/)).toBeInTheDocument();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(root).not.toHaveAttribute("inert");
    root.remove();
  });
});
