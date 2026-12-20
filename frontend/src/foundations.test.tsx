import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useState } from "react";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useActions, type RunOptions } from "./actions";
import ActionsProvider, { BULK_AT_ONCE, DONE_MS, LINK_MS } from "./ActionsProvider";
import * as api from "./api";
import Confirm from "./Confirm";
import { useEvents, type LxdEvent } from "./events";
import { useProject } from "./project";
import { ProjectProvider } from "./ProjectProvider";
import { SessionContext } from "./session";
import { session } from "./test/render";
import { FakeSocket } from "./test/fakeSocket";
import YamlEditor from "./YamlEditor";

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

const op = (status: string, extra: Partial<api.Operation> = {}): api.Operation => ({
  id: "op1",
  description: "Starting instance",
  created_at: "2026-01-01T00:00:00Z",
  status,
  ...extra,
});

function Runner({
  start,
  label = "Start c1",
  opts,
}: {
  start: () => Promise<api.Started | void>;
  label?: string;
  opts?: RunOptions;
}) {
  const { run, version } = useActions();
  return (
    <>
      <button type="button" onClick={() => void run(label, start, opts)}>
        go
      </button>
      <p>version={version}</p>
    </>
  );
}

function AllRunner({ items }: { items: { name: string; start: () => Promise<api.Started | void> }[] }) {
  const { runAll, version } = useActions();
  const [result, setResult] = useState<string>("");
  return (
    <>
      <button type="button" onClick={() => void runAll("Stop 3 instances", items).then((ok) => setResult(String(ok)))}>
        all
      </button>
      <p>version={version}</p>
      <p>result={result}</p>
    </>
  );
}

describe("ActionsProvider", () => {
  it("runs several changes under one toast that counts them off and names failures", async () => {
    let finishB: (op: api.Operation) => void = () => {};
    vi.spyOn(api, "waitOperation").mockImplementation((id) =>
      id === "b" ? new Promise((r) => (finishB = r)) : Promise.resolve(op("Failure", { id, err: "disk full" })),
    );
    render(
      <ActionsProvider>
        <AllRunner
          items={[
            { name: "a", start: () => Promise.resolve({ operation: null, metadata: null }) },
            { name: "b", start: () => Promise.resolve({ operation: op("Running", { id: "b" }), metadata: null }) },
            { name: "c", start: () => Promise.resolve({ operation: op("Running", { id: "c" }), metadata: null }) },
          ]}
        />
      </ActionsProvider>,
    );
    fireEvent.click(screen.getByText("all"));
    // one toast for all three, counting: a is done at once, c fails, b is still going
    expect(await screen.findByText("⏳ Stop 3 instances: 2 of 3 done")).toBeInTheDocument();
    expect(screen.getAllByRole("listitem")).toHaveLength(1);
    await act(async () => finishB(op("Success", { id: "b" })));
    expect(await screen.findByText("✗ Stop 3 instances: 1 of 3 failed: c (disk full)")).toBeInTheDocument();
    expect(screen.getByText("result=false")).toBeInTheDocument();
    expect(screen.getByText("version=3")).toBeInTheDocument(); // a refresh as each lands
  });

  it("runs a bulk action a few at a time, each once, failures counted (D115, U1.3)", async () => {
    let running = 0;
    let most = 0;
    const started: string[] = [];
    const gates: (() => void)[] = [];
    const items = Array.from({ length: 10 }, (_, i) => ({
      name: `i${i}`,
      start: () => {
        started.push(`i${i}`);
        running += 1;
        most = Math.max(most, running);
        return new Promise<void>((ok, fail) =>
          gates.push(() => {
            running -= 1;
            if (i === 7) fail(new Error("refused"));
            else ok();
          }),
        );
      },
    }));
    render(
      <ActionsProvider>
        <AllRunner items={items} />
      </ActionsProvider>,
    );
    fireEvent.click(screen.getByText("all"));
    for (let pass = 0; pass < 20 && started.length + gates.length > 0 && !screen.queryByText(/result=(true|false)$/); pass++) {
      await act(async () => {
        gates.splice(0).forEach((g) => g());
        await Promise.resolve();
      });
    }
    expect(await screen.findByText("result=false")).toBeInTheDocument();
    expect(started.sort()).toEqual(items.map((i) => i.name).sort()); // each exactly once
    expect(most).toBe(BULK_AT_ONCE);
    expect(screen.getByText("✗ Stop 3 instances: 1 of 10 failed: i7 (refused)")).toBeInTheDocument();
  });

  it("a bulk run that all succeeds; a request that's refused", async () => {
    const { rerender } = render(
      <ActionsProvider>
        <AllRunner items={[{ name: "a", start: () => Promise.resolve() }]} />
      </ActionsProvider>,
    );
    fireEvent.click(screen.getByText("all"));
    expect(await screen.findByText("✓ Stop 3 instances")).toBeInTheDocument();
    expect(screen.getByText("result=true")).toBeInTheDocument();
    rerender(
      <ActionsProvider>
        <AllRunner items={[{ name: "x", start: () => Promise.reject(new api.ApiError(403, "admin role required")) }, { name: "y", start: () => Promise.reject("nope") }]} />
      </ActionsProvider>,
    );
    fireEvent.click(screen.getByText("all"));
    expect(await screen.findByText("✗ Stop 3 instances: 2 of 2 failed: x (admin role required); y (nope)")).toBeInTheDocument();
  });

  it("follows an operation until it succeeds", async () => {
    const wait = vi
      .spyOn(api, "waitOperation")
      .mockResolvedValueOnce(op("Running"))
      .mockResolvedValueOnce(op("Success"));
    render(
      <ActionsProvider>
        <Runner start={() => Promise.resolve({ operation: op("Pending"), metadata: null })} />
      </ActionsProvider>,
    );
    fireEvent.click(screen.getByText("go"));
    expect(screen.getByText(/⏳ Start c1/)).toBeInTheDocument();
    expect(await screen.findByText(/✓ Start c1/)).toBeInTheDocument();
    expect(wait).toHaveBeenCalledTimes(2);
    expect(screen.getByText("version=1")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Dismiss Start c1" }));
    expect(screen.queryByText(/Start c1/)).toBeNull();
  });

  it("reports failed, cancelled and thrown actions", async () => {
    vi.spyOn(api, "waitOperation").mockResolvedValue(op("Failure", { err: "disk full" }));
    const { rerender } = render(
      <ActionsProvider>
        <Runner start={() => Promise.resolve({ operation: op("Running"), metadata: null })} />
      </ActionsProvider>,
    );
    fireEvent.click(screen.getByText("go"));
    expect(await screen.findByText("✗ Start c1: disk full")).toBeInTheDocument();

    rerender(
      <ActionsProvider>
        <Runner label="B" start={() => Promise.resolve({ operation: op("Cancelled"), metadata: null })} />
      </ActionsProvider>,
    );
    fireEvent.click(screen.getByText("go"));
    expect(await screen.findByText("✗ B: Cancelled")).toBeInTheDocument();

    rerender(
      <ActionsProvider>
        <Runner label="C" start={() => Promise.reject(new api.ApiError(403, "admin role required"))} />
      </ActionsProvider>,
    );
    fireEvent.click(screen.getByText("go"));
    expect(await screen.findByText("✗ C: admin role required")).toBeInTheDocument();

    rerender(
      <ActionsProvider>
        <Runner label="D" start={() => Promise.reject("nope")} />
      </ActionsProvider>,
    );
    fireEvent.click(screen.getByText("go"));
    expect(await screen.findByText("✗ D: nope")).toBeInTheDocument();
  });

  it("reports progress with short waits, and errors", async () => {
    const wait = vi.spyOn(api, "waitOperation").mockResolvedValueOnce(op("Running")).mockResolvedValueOnce(op("Failure", { err: "no space" }));
    const onProgress = vi.fn();
    const onError = vi.fn();
    render(
      <ActionsProvider>
        <Runner start={() => Promise.resolve({ operation: op("Pending"), metadata: null })} opts={{ onProgress, onError }} />
      </ActionsProvider>,
    );
    fireEvent.click(screen.getByText("go"));
    expect(await screen.findByText("✗ Start c1: no space")).toBeInTheDocument();
    expect(wait).toHaveBeenCalledWith("op1", 2);
    expect(onProgress.mock.calls.map(([o]) => o.status)).toEqual(["Pending", "Running", "Failure"]);
    expect(onError).toHaveBeenCalledWith("no space");
  });

  it("treats a call without an operation as done", async () => {
    render(
      <ActionsProvider>
        <Runner start={() => Promise.resolve()} />
      </ActionsProvider>,
    );
    fireEvent.click(screen.getByText("go"));
    expect(await screen.findByText(/✓ Start c1/)).toBeInTheDocument();
  });

  it("clears a success after a few seconds, unless it's being read; keeps failures and warnings; links to what changed (D115 U3.17)", async () => {
    vi.useFakeTimers();
    const ui = (label: string, start: () => Promise<api.Started | void>, opts?: RunOptions) => (
      <MemoryRouter>
        <ActionsProvider>
          <Runner label={label} start={start} opts={opts} />
        </ActionsProvider>
      </MemoryRouter>
    );
    const { rerender, unmount } = render(ui("Start c1", () => Promise.resolve()));
    const list = () => screen.getByRole("list", { name: "Actions" });
    // a plain success goes after DONE_MS
    await act(async () => fireEvent.click(screen.getByText("go")));
    act(() => vi.advanceTimersByTime(DONE_MS - 1));
    expect(screen.getByText(/✓ Start c1/)).toBeInTheDocument();
    act(() => vi.advanceTimersByTime(1));
    expect(screen.queryByText(/Start c1/)).toBeNull();

    // one with a link stays longer, with Open
    rerender(ui("Create c1", () => Promise.resolve(), { link: "/instances/web/c1" }));
    await act(async () => fireEvent.click(screen.getByText("go")));
    expect(screen.getByRole("link", { name: "Open" })).toHaveAttribute("href", "/instances/web/c1");
    act(() => vi.advanceTimersByTime(DONE_MS * 2));
    expect(screen.getByText(/✓ Create c1/)).toBeInTheDocument();
    // the pointer over the list holds it
    fireEvent.mouseEnter(list());
    act(() => vi.advanceTimersByTime(LINK_MS));
    expect(screen.getByText(/✓ Create c1/)).toBeInTheDocument();
    // focus in it holds it too, even when the pointer leaves (review)
    act(() => screen.getByRole("link", { name: "Open" }).focus());
    fireEvent.mouseLeave(list());
    act(() => vi.advanceTimersByTime(5000));
    expect(screen.getByText(/✓ Create c1/)).toBeInTheDocument();
    act(() => screen.getByRole("link", { name: "Open" }).blur());
    act(() => vi.advanceTimersByTime(1000));
    expect(screen.queryByText(/Create c1/)).toBeNull();

    // the pointer over the last toast as × removes it: no mouseleave comes, and the next
    // success still clears (review)
    rerender(ui("B", () => Promise.reject("nope"), { link: "/x" }));
    await act(async () => fireEvent.click(screen.getByText("go")));
    fireEvent.mouseEnter(list());
    fireEvent.click(screen.getByRole("button", { name: "Dismiss B" }));
    rerender(ui("Start c2", () => Promise.resolve()));
    await act(async () => fireEvent.click(screen.getByText("go")));
    act(() => vi.advanceTimersByTime(DONE_MS));
    expect(screen.queryByText(/Start c2/)).toBeNull();

    // a failure, and a success with a warning, stay until dismissed; no link on a failure
    rerender(ui("B", () => Promise.reject("nope"), { link: "/x" }));
    await act(async () => fireEvent.click(screen.getByText("go")));
    rerender(ui("C", () => Promise.resolve({ operation: null, metadata: null, warning: "half done" })));
    await act(async () => fireEvent.click(screen.getByText("go")));
    act(() => vi.advanceTimersByTime(LINK_MS * 2));
    expect(screen.getByText("✗ B: nope")).toBeInTheDocument();
    expect(screen.getByText("✓ C: half done")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Open" })).toBeNull();

    // timers are cleared when the provider goes, and a run finishing after starts none (review)
    let finish: () => void = () => {};
    rerender(ui("D", () => Promise.resolve()));
    await act(async () => fireEvent.click(screen.getByText("go")));
    rerender(ui("E", () => new Promise<void>((r) => (finish = r))));
    await act(async () => fireEvent.click(screen.getByText("go")));
    expect(vi.getTimerCount()).toBe(1);
    unmount();
    expect(vi.getTimerCount()).toBe(0);
    await act(async () => finish());
    expect(vi.getTimerCount()).toBe(0);
  });

  it("clears a bulk run that all succeeded", async () => {
    vi.useFakeTimers();
    render(
      <ActionsProvider>
        <AllRunner items={[{ name: "a", start: () => Promise.resolve() }]} />
      </ActionsProvider>,
    );
    await act(async () => fireEvent.click(screen.getByText("all")));
    expect(screen.getByText("✓ Stop 3 instances")).toBeInTheDocument();
    act(() => vi.advanceTimersByTime(DONE_MS));
    expect(screen.queryByText("✓ Stop 3 instances")).toBeNull();
  });

  it("needs a provider", () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    expect(() => render(<Runner start={() => Promise.resolve()} />)).toThrow("useActions outside ActionsProvider");
  });
});

describe("Confirm, typed (D115, U1.4)", () => {
  it("waits for the exact text, and Enter confirms once it's typed", () => {
    const onConfirm = vi.fn();
    render(<Confirm title="Delete project lab?" confirmLabel="Delete" danger typeToConfirm="lab" onConfirm={onConfirm} onCancel={() => {}} />);
    const go = screen.getByRole("button", { name: "Delete" });
    const box = screen.getByLabelText("Type lab to confirm");
    expect(go).toBeDisabled();
    fireEvent.change(box, { target: { value: "La" } });
    fireEvent.keyDown(box, { key: "Enter" });
    expect(onConfirm).not.toHaveBeenCalled();
    fireEvent.change(box, { target: { value: "lab" } });
    expect(go).toBeEnabled();
    fireEvent.keyDown(box, { key: "Enter" });
    expect(onConfirm).toHaveBeenCalledTimes(1);
  });
});

describe("Confirm", () => {
  it("focuses Cancel, confirms, and cancels on Escape", () => {
    const onConfirm = vi.fn();
    const onCancel = vi.fn();
    render(
      <Confirm title="Delete it?" confirmLabel="Delete" danger onConfirm={onConfirm} onCancel={onCancel}>
        <p>body</p>
      </Confirm>,
    );
    expect(screen.getByRole("dialog", { name: "Delete it?" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Cancel" })).toHaveFocus();
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    expect(onConfirm).toHaveBeenCalled();
    fireEvent.keyDown(screen.getByRole("dialog"), { key: "Enter" });
    expect(onCancel).not.toHaveBeenCalled();
    fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" });
    expect(onCancel).toHaveBeenCalled();
  });

  it("uses the primary style when not dangerous", () => {
    render(<Confirm title="t" confirmLabel="OK" onConfirm={vi.fn()} onCancel={vi.fn()} />);
    expect(screen.getByRole("button", { name: "OK" })).toHaveClass("primary");
  });
});

function EventsProbe({ onEvent }: { onEvent: (e: LxdEvent) => void }) {
  useEvents(onEvent);
  return null;
}

describe("useEvents", () => {
  beforeEach(() => {
    FakeSocket.all = [];
    vi.stubGlobal("WebSocket", FakeSocket);
  });

  it("parses events, ignores junk and reconnects after drops", async () => {
    vi.useFakeTimers();
    const got: LxdEvent[] = [];
    const s = session();
    const { unmount } = render(
      <SessionContext.Provider value={s}>
        <EventsProbe onEvent={(e) => got.push(e)} />
      </SessionContext.Provider>,
    );
    const ws = FakeSocket.all[0];
    expect(ws.url).toBe(`ws://${window.location.host}/api/events`);
    ws.emit('{"type":"lifecycle","project":"p"}');
    ws.emit("not json");
    expect(got).toEqual([{ type: "lifecycle", project: "p" }]);
    ws.drop();
    await act(() => vi.advanceTimersByTimeAsync(5000));
    expect(FakeSocket.all).toHaveLength(2);
    FakeSocket.all[1].drop(4401);
    expect(s.onExpired).toHaveBeenCalled();
    await act(() => vi.advanceTimersByTimeAsync(10000));
    expect(FakeSocket.all).toHaveLength(2);
    unmount();
    expect(FakeSocket.all[1].closed).toBe(true);
    FakeSocket.all[1].drop(); // late close after unmount: no reconnect
    await act(() => vi.advanceTimersByTimeAsync(10000));
    expect(FakeSocket.all).toHaveLength(2);
  });

  it("uses wss on https", () => {
    vi.stubGlobal("location", { ...window.location, protocol: "https:", host: "ui.example" });
    render(
      <SessionContext.Provider value={session()}>
        <EventsProbe onEvent={vi.fn()} />
      </SessionContext.Provider>,
    );
    expect(FakeSocket.all[0].url).toBe("wss://ui.example/api/events");
  });
});

describe("YamlEditor", () => {
  it("emits parsed values, flags errors and follows external changes", () => {
    const onChange = vi.fn();
    const { rerender } = render(<YamlEditor label="Config" value={{ a: 1 }} onChange={onChange} />);
    const box = screen.getByLabelText("Config") as HTMLTextAreaElement;
    expect(box.value).toBe("a: 1\n");
    fireEvent.change(box, { target: { value: "a: 2\nb: [x]\n" } });
    expect(onChange).toHaveBeenLastCalledWith({ a: 2, b: ["x"] });
    fireEvent.change(box, { target: { value: "a: [" } });
    expect(screen.getByRole("alert")).toBeInTheDocument();
    expect(box).toHaveAttribute("aria-invalid", "true");
    expect(onChange).toHaveBeenCalledTimes(1);
    // the same value from outside keeps the user's text; a new value replaces it
    fireEvent.change(box, { target: { value: "a: 2   # mine\nb: [x]\n" } });
    rerender(<YamlEditor label="Config" value={{ a: 2, b: ["x"] }} onChange={onChange} />);
    expect(box.value).toBe("a: 2   # mine\nb: [x]\n");
    rerender(<YamlEditor label="Config" value={{ c: true }} onChange={onChange} />);
    expect(box.value).toBe("c: true\n");
    // invalid text is replaced by a new external value
    fireEvent.change(box, { target: { value: "c: [" } });
    rerender(<YamlEditor label="Config" value={{ d: 1 }} onChange={onChange} />);
    expect(box.value).toBe("d: 1\n");
  });

  it("can be read-only", () => {
    render(<YamlEditor label="X" value={{}} onChange={vi.fn()} readOnly rows={3} />);
    expect(screen.getByLabelText("X")).toHaveAttribute("readonly");
  });
});

function ProjectProbe() {
  const { project, setProject } = useProject();
  return (
    <button type="button" onClick={() => setProject("lab")}>
      project={project || "all"}
    </button>
  );
}

describe("ProjectProvider", () => {
  it("remembers the project", async () => {
    localStorage.removeItem("mcui.project");
    const { unmount } = render(
      <ProjectProvider>
        <ProjectProbe />
      </ProjectProvider>,
    );
    fireEvent.click(screen.getByText("project=all"));
    expect(screen.getByText("project=lab")).toBeInTheDocument();
    unmount();
    render(
      <ProjectProvider>
        <ProjectProbe />
      </ProjectProvider>,
    );
    expect(screen.getByText("project=lab")).toBeInTheDocument();
    localStorage.removeItem("mcui.project");
  });

  it("works when storage is unavailable", async () => {
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("denied");
    });
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("denied");
    });
    render(
      <ProjectProvider>
        <ProjectProbe />
      </ProjectProvider>,
    );
    fireEvent.click(screen.getByText("project=all"));
    await waitFor(() => expect(screen.getByText("project=lab")).toBeInTheDocument());
  });

  it("defaults to all projects without a provider", () => {
    render(<ProjectProbe />);
    fireEvent.click(screen.getByText("project=all")); // no-op setter
    expect(screen.getByText("project=all")).toBeInTheDocument();
  });
});
