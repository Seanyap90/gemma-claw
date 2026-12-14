// @vitest-environment jsdom
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { outputRenderer } from "../cko/outputRenderers";
import "./index";

const client = vi.hoisted(() => ({
  triageRows: vi.fn(), triageTidy: vi.fn(), triageLint: vi.fn(), triageExplainProgress: vi.fn(), triageAnchors: vi.fn(), triagePutRow: vi.fn(), triageSetStatus: vi.fn(), triageStartDraft: vi.fn(),
}));
vi.mock("./client", () => ({ ...client, TriageUnavailable: class extends Error {} }));
vi.mock("../cko/client", () => ({
  ckoGetSources: vi.fn().mockResolvedValue([{ source_id: "vid1" }, { source_id: "vid2" }]),
  ckoGetSource: vi.fn().mockImplementation(async (id: string) => ({ manifest: id === "vid1" ? { title: "Day 39 - Worker Node Failures" } : {} })),
  ckoPollCapabilityRun: vi.fn(),
}));
import { ckoPollCapabilityRun } from "../cko/client";
import PackTab from "./PackTab";

const row = (over = {}) => ({
  id: "f/a", pack: "p", version: 1, status: "draft", layer: "l", family: "f", rank: 1, symptom: "sym", cause: "the cause",
  proves_it: [{ kind: "contains", text: "proof text" }], next_command: ["cmd"], fix: "fix", verify: "", docs: "none-known",
  sources: [{ source_id: "vid1", t_sec: 5, quote: "a quote" }], examples: [{ text: "proof text", from: "authored" }], ...over,
});

beforeEach(() => {
  Object.values(client).forEach((f) => f.mockReset());
  client.triageRows.mockResolvedValue([]);
  client.triageLint.mockResolvedValue([]);
  client.triageTidy.mockImplementation(async (s: string) => s.replace(" b ", "\nb "));
  client.triageExplainProgress.mockResolvedValue({ total: 4, ready: 1 });
  client.triagePutRow.mockResolvedValue({ status: 200, data: { row: row({ status: "active" }), lint: [], demoted: false } });
  vi.mocked(ckoPollCapabilityRun).mockReset();
});

describe("renderer", () => {
  it("registers a triage_rows renderer that claims only that shape", () => {
    const r = outputRenderer("triage_rows")!;
    expect(r.match({ triage_rows: [] })).toBe(true);
    expect(r.match({ cards: [] })).toBe(false);
    render(<r.render output={{ triage_rows: [{ ...row(), lint_issues: [{ row: "f/a", code: "x", message: "needs an example" }] }], dropped: { quote: 1, no_proof: 1 } }} />);
    expect(screen.getByText(/1 drafted row/)).toBeTruthy();
    expect(screen.getByText(/dropped: 2/)).toBeTruthy();
    expect(screen.getByText(/needs an example/)).toBeTruthy();
  });
});

describe("PackTab", () => {
  async function runDraft(draftRow: unknown) {
    client.triageStartDraft.mockResolvedValue({ status: 202, data: { run_id: "r1", notice: "Chat will be slower" } });
    vi.mocked(ckoPollCapabilityRun).mockResolvedValue({ state: "succeeded", output: { triage_rows: [draftRow] } } as never);
    render(<PackTab pack="p" onChanged={() => undefined} />);
    fireEvent.change(await screen.findByLabelText("Course source"), { target: { value: "vid1" } });
    fireEvent.click(screen.getByText("Draft rows", { selector: "button" }));
    await screen.findByText(/sym → the cause/);
  }

  it("shows a drafted row; Accept saves it into the selected pack as active", async () => {
    await runDraft({ ...row(), pack: "draft", lint_issues: [] });
    fireEvent.click(screen.getByText("Accept"));
    await waitFor(() => expect(client.triagePutRow).toHaveBeenCalled());
    expect(client.triagePutRow.mock.calls[0][0]).toMatchObject({ pack: "p", status: "active", id: "f/a", create_only: true });
    expect(client.triagePutRow.mock.calls[0][0].lint_issues).toBeUndefined();
  });

  it("disables Accept while lint fails, but allows keeping it as a draft", async () => {
    await runDraft({ ...row(), lint_issues: [{ row: "f/a", code: "no-example", message: "needs at least one example" }] });
    expect((screen.getByText("Accept") as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByText(/Lint: needs at least one example/)).toBeTruthy();
    fireEvent.click(screen.getByText("Keep as draft"));
    await waitFor(() => expect(client.triagePutRow.mock.calls[0][0].status).toBe("draft"));
  });

  it("shows the server's refusal when a run is already in progress", async () => {
    client.triageStartDraft.mockResolvedValue({ status: 409, data: { error: "a triage run is already in progress; wait for it to finish" } });
    render(<PackTab pack="p" onChanged={() => undefined} />);
    fireEvent.change(await screen.findByLabelText("Course source"), { target: { value: "vid1" } });
    fireEvent.click(screen.getByText("Draft rows", { selector: "button" }));
    expect(await screen.findByText(/already in progress/)).toBeTruthy();
  });

  it("shows what the learner would be taught (check, fix, examples) and the server's refusal to overwrite", async () => {
    await runDraft({ ...row({ next_command: ["cat /etc/x"], fix: "restart it" }), lint_issues: [] });
    expect(screen.getByText("cat /etc/x")).toBeTruthy();
    expect(screen.getByText(/Fix: restart it/)).toBeTruthy();
    client.triagePutRow.mockResolvedValue({ status: 409, data: { error: "a row with the id f/a already exists in p; edit that row instead" } });
    fireEvent.click(screen.getByText("Accept"));
    expect(await screen.findByText(/already exists/)).toBeTruthy();
  });

  it("lets you edit a proposed row (fix, check, proof, example, tidy lines) before accepting it", async () => {
    await runDraft({ ...row({ fix: "old fix", examples: [{ text: "a b c", from: "authored" }] }), lint_issues: [{ row: "f/a", code: "x", message: "needs work" }] });
    fireEvent.click(screen.getByText("Edit"));
    fireEvent.change(screen.getByLabelText("Fix"), { target: { value: "use helm repo add" } });
    fireEvent.change(screen.getByLabelText("Check"), { target: { value: "helm --help\nhelm repo add" } });
    fireEvent.change(screen.getByLabelText("Proof phrases"), { target: { value: "unknown command" } });
    fireEvent.click(screen.getByText("Tidy lines"));
    await waitFor(() => expect((screen.getByLabelText("Example output") as HTMLTextAreaElement).value).toBe("a\nb c"));
    fireEvent.click(screen.getByText("Done"));
    expect(screen.getByText(/Fix: use helm repo add/)).toBeTruthy();
    expect((screen.getByText("Accept") as HTMLButtonElement).disabled).toBe(false);   // lint is re-run by the server on save
    fireEvent.click(screen.getByText("Accept"));
    await waitFor(() => expect(client.triagePutRow).toHaveBeenCalled());
    const sent = client.triagePutRow.mock.calls[0][0];
    expect([sent.fix, sent.next_command, sent.proves_it[0].text, sent.examples[0].text]).toEqual(["use helm repo add", ["helm --help", "helm repo add"], "unknown command", "a\nb c"]);
  });

  it("does not turn a failed anchors check into an all-clear", async () => {
    client.triageAnchors.mockRejectedValue(new Error("Triage is unavailable."));
    render(<PackTab pack="p" onChanged={() => undefined} />);
    fireEvent.click(await screen.findByText("Check anchors"));
    expect(await screen.findByText(/unavailable/)).toBeTruthy();
    expect(screen.queryByText(/All anchors resolve/)).toBeNull();
  });

  it("shows each stored row's cause, proof, check, fix and what blocks it", async () => {
    client.triageRows.mockResolvedValue([row({ rank: 1, next_command: ["cat /etc/x"], fix: "restart it" })]);
    client.triageLint.mockResolvedValue([
      { row: "f/a", code: "collision", message: "example 0 also matches row f/b" },
      { row: "f/a", code: "family-first-command", message: "family f needs a first command" },
    ]);
    render(<PackTab pack="p" onChanged={() => undefined} />);
    expect(await screen.findByText(/sym → the cause/)).toBeTruthy();
    expect(screen.getByText("proof text")).toBeTruthy();
    expect(screen.getByText("cat /etc/x")).toBeTruthy();
    expect(screen.getByText(/Fix: restart it/)).toBeTruthy();
    expect(screen.getByText(/Needs work: example 0 also matches row f\/b; family f needs a first command/)).toBeTruthy();
  });

  it("labels each course source with the video's title, falling back to its id", async () => {
    render(<PackTab pack="p" onChanged={() => undefined} />);
    expect(await screen.findByRole("option", { name: "Day 39 - Worker Node Failures" })).toBeTruthy();
    expect(screen.getByRole("option", { name: "vid2" })).toBeTruthy();
  });

  it("shows how many explanations are ready", async () => {
    render(<PackTab pack="p" onChanged={() => undefined} />);
    expect(await screen.findByText(/Explanations ready: 1 of 4/)).toBeTruthy();
  });

  it("lists stored rows with status actions, a seed-update notice, and anchor problems", async () => {
    client.triageRows.mockResolvedValue([row({ status: "active", seed_update: true })]);
    client.triageSetStatus.mockResolvedValue({ status: 200, data: {} });
    client.triageAnchors.mockResolvedValue([{ row: "f/a", source_id: "vid1", recorded_t_sec: 5, found_t_sec: null, state: "changed" }]);
    render(<PackTab pack="p" onChanged={() => undefined} />);
    expect(await screen.findByText(/newer seed version/)).toBeTruthy();
    fireEvent.click(screen.getByText("Quarantine"));
    await waitFor(() => expect(client.triageSetStatus).toHaveBeenCalledWith("p", "f/a", "quarantined"));
    fireEvent.click(screen.getByText("Check anchors"));
    expect(await screen.findByText(/f\/a: changed/)).toBeTruthy();
  });
});
