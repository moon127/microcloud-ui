import { Component, type ReactNode } from "react";

/** A lazily loaded page that fails (its file gone after an upgrade, say) shows a message
 * here instead of taking the whole app down (D101 review). */
export default class LoadBoundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  render() {
    if (!this.state.failed) return this.props.children;
    return (
      <p role="alert">
        This page couldn&apos;t be loaded: the app may have been updated.{" "}
        <button type="button" onClick={() => window.location.reload()}>
          Reload
        </button>
      </p>
    );
  }
}
