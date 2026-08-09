// @vitest-environment jsdom
import { describe, expect, it, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import BlockEditor from "./BlockEditor";
import type { Block } from "../lib/types";

const { ckoCorrectMock } = vi.hoisted(() => ({ ckoCorrectMock: vi.fn() }));
vi.mock("../lib/cko/client", () => ({
  ckoCorrect: ckoCorrectMock,
  ckoFrameObjectUrl: vi.fn(),
}));

/* P4-6 (I-NC14, I-NC15, AC-14/AC-15): the write-back affordance. AC-14's own
   wording is "asserted at the network layer" -- these tests assert on
   ckoCorrect (the one function that ever issues a /correct request), not on
   UI text alone, so a banner that renders but fires no request (or vice
   versa) would still be caught. */

function paragraph(overrides: Partial<Block> = {}): Block {
  return { id: "b1", type: "paragraph", text: "kubectl get pods", ...overrides };
}

function editBlockText(originalText: string, newText: string) {
  fireEvent.click(screen.getByText(originalText));
  const textarea = screen.getByDisplayValue(originalText) as HTMLTextAreaElement;
  fireEvent.change(textarea, { target: { value: newText } });
  fireEvent.blur(textarea);
}

beforeEach(() => {
  ckoCorrectMock.mockReset();
  ckoCorrectMock.mockResolvedValue({ status: "ok", chunk_index: 1, correction_status: "proposed", answer: "ok" });
});

describe("BlockEditor write-back affordance", () => {
  it("AC-14: editing synthesized (verbatim:false) prose offers no affordance and issues no request", () => {
    const block = paragraph({
      verbatim: false,
      sourceId: "abc123",
      contentType: "transcript",
      chunkIndex: 0,
    });
    render(<BlockEditor blocks={[block]} onChange={() => {}} />);

    editBlockText("kubectl get pods", "kubectl get nodes");

    expect(screen.queryByText(/propose/i)).not.toBeInTheDocument();
    expect(ckoCorrectMock).not.toHaveBeenCalled();
  });

  it("AC-14: editing a block with no CKO provenance at all offers no affordance and issues no request", () => {
    const block = paragraph(); // no sourceId, no verbatim -- a plain/hand-written note
    render(<BlockEditor blocks={[block]} onChange={() => {}} />);

    editBlockText("kubectl get pods", "kubectl get nodes");

    expect(screen.queryByText(/propose/i)).not.toBeInTheDocument();
    expect(ckoCorrectMock).not.toHaveBeenCalled();
  });

  it("offers no affordance when a verbatim:true block is edited into an unchanged value", () => {
    const block = paragraph({
      verbatim: true,
      sourceId: "abc123",
      contentType: "transcript",
      chunkIndex: 0,
    });
    render(<BlockEditor blocks={[block]} onChange={() => {}} />);

    // Click in, then blur without changing the text.
    fireEvent.click(screen.getByText("kubectl get pods"));
    const textarea = screen.getByDisplayValue("kubectl get pods");
    fireEvent.blur(textarea);

    expect(screen.queryByText(/propose/i)).not.toBeInTheDocument();
    expect(ckoCorrectMock).not.toHaveBeenCalled();
  });

  it("AC-15: editing a verbatim:true artifact and accepting submits a proposed correction, original preserved as original_text", async () => {
    const block = paragraph({
      verbatim: true,
      sourceId: "abc123",
      contentType: "transcript",
      chunkIndex: 0,
    });
    render(<BlockEditor blocks={[block]} onChange={() => {}} />);

    editBlockText("kubectl get pods", "kubectl get pods -A");

    const proposeBtn = await screen.findByRole("button", { name: /propose/i });
    expect(ckoCorrectMock).not.toHaveBeenCalled(); // I-NC14: never automatic, confirmation required first

    fireEvent.click(proposeBtn);

    await waitFor(() => expect(ckoCorrectMock).toHaveBeenCalledTimes(1));
    expect(ckoCorrectMock).toHaveBeenCalledWith(
      "abc123",
      "transcript",
      "kubectl get pods",
      "kubectl get pods -A",
      expect.any(String),
    );
    expect(await screen.findByText(/proposed/i)).toBeInTheDocument();
  });

  it("dismissing the prompt issues no request", () => {
    const block = paragraph({
      verbatim: true,
      sourceId: "abc123",
      contentType: "transcript",
      chunkIndex: 0,
    });
    render(<BlockEditor blocks={[block]} onChange={() => {}} />);

    editBlockText("kubectl get pods", "kubectl get pods -A");
    fireEvent.click(screen.getByRole("button", { name: /dismiss/i }));

    expect(screen.queryByText(/propose/i)).not.toBeInTheDocument();
    expect(ckoCorrectMock).not.toHaveBeenCalled();
  });
});
