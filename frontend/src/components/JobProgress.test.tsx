// @vitest-environment jsdom
import { describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { JobProgress } from "./JobProgress";

describe("JobProgress", () => {
  it("renders the phase message and a percent bar while running", () => {
    const { container } = render(
      <JobProgress
        icon={<span data-testid="icon" />}
        title="Setting up"
        message="Downloading model…"
        percent={42}
      />,
    );

    expect(screen.getByText("Setting up")).toBeInTheDocument();
    expect(screen.getByText("Downloading model…")).toBeInTheDocument();
    const bar = container.querySelector('[style*="width"]') as HTMLElement | null;
    expect(bar).not.toBeNull();
    expect(bar!.style.width).toBe("42%");
  });

  it("omits the percent bar when percent is null", () => {
    const { container } = render(
      <JobProgress icon={<span />} title="Setting up" message="Working…" percent={null} />,
    );
    expect(container.querySelector('[style*="width"]')).toBeNull();
  });

  it("renders the error state with a retry button instead of progress", () => {
    render(
      <JobProgress
        icon={<span />}
        title="Setup failed"
        message="Working…"
        error="Something went wrong."
        onRetry={() => {}}
      />,
    );
    expect(screen.getByText("Setup failed")).toBeInTheDocument();
    expect(screen.getByText("Something went wrong.")).toBeInTheDocument();
    expect(screen.getByText("Try again")).toBeInTheDocument();
    expect(screen.queryByText("Working…")).not.toBeInTheDocument();
  });

  it("calls onRetry and onCancel when their buttons are clicked", async () => {
    const onRetry = vi.fn();
    const onCancel = vi.fn();
    const user = userEvent.setup();
    render(
      <JobProgress
        icon={<span />}
        title="Setup failed"
        message="Working…"
        error="boom"
        onRetry={onRetry}
        onCancel={onCancel}
        cancelLabel="Use cloud instead"
      />,
    );

    await user.click(screen.getByText("Try again"));
    await user.click(screen.getByText("Use cloud instead"));
    expect(onRetry).toHaveBeenCalledTimes(1);
    expect(onCancel).toHaveBeenCalledTimes(1);
  });
});
