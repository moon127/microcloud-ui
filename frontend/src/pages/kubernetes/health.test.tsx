import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import Health from "./Health";

describe("a cluster's health (D109)", () => {
  it("says nothing when all is well", () => {
    const { container } = render(<Health h={{ fixes: [], failing: [], error: "" }} />);
    expect(container).toBeEmptyDOMElement();
    expect(render(<Health />).container).toBeEmptyDOMElement();
  });

  it("names charts failing, the fixes applied, and a check that failed", () => {
    const since = Date.now() / 1000 - 25 * 60;
    render(
      <Health
        h={{
          failing: [{ chart: "gateway-api-crd", namespace: "kube-system", status: "failed", revision: 7440, since, attempts: 100 }],
          fixes: [{ chart: "gateway-api-crd", fix: "force-conflicts", title: "forceConflicts turned off", link: "https://github.com/k3s-io/k3s/issues/15097" }],
          error: "reading charts: timed out",
        }}
      />,
    );
    expect(screen.getByRole("heading", { name: "Health" })).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("gateway-api-crd: failed for 25 min, tried 100 more times");
    expect(screen.getByText(/forceConflicts turned off/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "the k3s issue" })).toHaveAttribute("href", "https://github.com/k3s-io/k3s/issues/15097");
    expect(screen.getByText(/Last check: reading charts: timed out/)).toBeInTheDocument();
  });

  it("shows fixes alone without an alert", () => {
    render(<Health h={{ failing: [], fixes: [{ chart: "c", fix: "f", title: "t", link: "https://example.com" }], error: "" }} />);
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.getByText(/worked round by the app/)).toBeInTheDocument();
  });
});
