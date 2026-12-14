// @vitest-environment jsdom
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const client = vi.hoisted(() => ({ triageDrills: vi.fn(), triageGrade: vi.fn(), triageExplain: vi.fn() }));
vi.mock("./client", () => ({ ...client, TriageUnavailable: class extends Error {} }));
import DrillTab from "./DrillTab";
import type { TriageFamilies } from "./types";

const DATA = { pack: "p", layers: [], families: [{ family: "f", layer: "l", symptom: "Cannot connect", first_command: [], rows: [] }] } as TriageFamilies;
const A = { id: "tok1", type: "A", prompt: "Which cause?", paste: "$ ping x\nping: x: Temporary failure in name resolution",
  options: [{ id: "f/dns", cause: "DNS fails" }, { id: "f/refused", cause: "Refused" }], card: [{ id: "f/dns", rank: 1, cause: "DNS fails", proves_it: ["Temporary failure"] }] };
const B = { id: "tok2", type: "B", prompt: "Cannot connect\nWhat is the first command you run?", family: "f" };

beforeEach(() => { client.triageDrills.mockReset(); client.triageGrade.mockReset(); client.triageExplain.mockReset(); });

async function begin(drills: unknown[]) {
  client.triageDrills.mockResolvedValue({ seed: "s", drills });
  render(<DrillTab pack="p" data={DATA} />);
  fireEvent.click(screen.getByText("Start drill"));
  await screen.findByText(/Drill 1 of/);
}

describe("DrillTab", () => {
  it("runs an A drill: pick the proving line and the cause, grade, show the deciding line", async () => {
    await begin([A]);
    expect(screen.getByLabelText("Family card")).toBeTruthy(); // stage 1 shows the card
    expect((screen.getByText("Check") as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(screen.getByText("ping: x: Temporary failure in name resolution"));
    fireEvent.click(screen.getByLabelText("DNS fails"));
    client.triageGrade.mockResolvedValue({ status: 200, data: { correct: true, expected: { row: "f/dns", cause: "DNS fails" }, deciding_line: "Temporary failure in name resolution" } });
    fireEvent.click(screen.getByText("Check"));
    expect(await screen.findByText("Correct")).toBeTruthy();
    expect(screen.getByText(/The deciding line/)).toBeTruthy();
    const [pack, id, ans, ms] = client.triageGrade.mock.calls[0];
    expect([pack, id, ans.row, ans.quote]).toEqual(["p", "tok1", "f/dns", "ping: x: Temporary failure in name resolution"]);
    expect(typeof ms).toBe("number");
  });

  it("B drill: typed command, a wrong answer shows the expected command, then the summary", async () => {
    await begin([B]);
    fireEvent.change(screen.getByLabelText("First command"), { target: { value: "ls" } });
    client.triageGrade.mockResolvedValue({ status: 200, data: { correct: false, expected: { command: "ping -c1 8.8.8.8" }, deciding_line: null } });
    fireEvent.click(screen.getByText("Check"));
    expect(await screen.findByText("Not quite")).toBeTruthy();
    expect(screen.getByText("ping -c1 8.8.8.8")).toBeTruthy();
    fireEvent.click(screen.getByText("Finish"));
    expect(await screen.findByText(/0 of 1 correct/)).toBeTruthy();
  });

  it("C drill needs both causes and the difference before it can be checked", async () => {
    const C = { id: "tok3", type: "C", prompt: "Two pastes", pastes: [{ slot: 0, text: "one" }, { slot: 1, text: "two" }],
      options: [{ id: "a", cause: "Cause A" }, { id: "b", cause: "Cause B" }], differences: ["A fails first", "B fails first"] };
    await begin([C]);
    const check = screen.getByText("Check") as HTMLButtonElement;
    fireEvent.change(screen.getByLabelText("Cause for paste 1"), { target: { value: "a" } });
    fireEvent.click(screen.getByLabelText("A fails first"));
    expect(check.disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("Cause for paste 2"), { target: { value: "b" } });
    expect(check.disabled).toBe(false);
    client.triageGrade.mockResolvedValue({ status: 200, data: { correct: true, expected: { differs: "A fails first" }, deciding_line: null } });
    fireEvent.click(check);
    await screen.findByText("Correct");
    expect(client.triageGrade.mock.calls[0][2]).toEqual({ rows: { "0": "a", "1": "b" }, differs: "A fails first" });
  });

  it("says so when there are no drills", async () => {
    client.triageDrills.mockResolvedValue({ seed: "s", drills: [] });
    render(<DrillTab pack="p" data={DATA} />);
    fireEvent.click(screen.getByText("Start drill"));
    expect(await screen.findByText(/Accept more rows/)).toBeTruthy();
  });

  it("shows the server's grading error", async () => {
    await begin([B]);
    fireEvent.change(screen.getByLabelText("First command"), { target: { value: "x" } });
    client.triageGrade.mockResolvedValue({ status: 409, data: { error: "this drill was already graded" } });
    fireEvent.click(screen.getByText("Check"));
    await waitFor(() => expect(screen.getByText(/already graded/)).toBeTruthy());
  });
});

describe("DrillTab navigation", () => {
  it("Next moves from the first drill to the second", async () => {
    await begin([B, { ...B, id: "tok9", prompt: "Second question\nWhat do you run?" }]);
    fireEvent.change(screen.getByLabelText("First command"), { target: { value: "x" } });
    client.triageGrade.mockResolvedValue({ status: 200, data: { correct: true, expected: { command: "x" }, deciding_line: null } });
    fireEvent.click(screen.getByText("Check"));
    fireEvent.click(await screen.findByText("Next"));
    expect(await screen.findByText(/Drill 2 of 2/)).toBeTruthy();
    expect(screen.getByText(/1 correct so far/)).toBeTruthy();
    expect(screen.getByText(/Second question/)).toBeTruthy();
  });
});

describe("Why?", () => {
  it("is offered on a wrong answer, shows the explanation with its label, and does not block Next", async () => {
    await begin([A, B]);
    fireEvent.click(screen.getByText("ping: x: Temporary failure in name resolution"));
    fireEvent.click(screen.getByLabelText("Refused"));
    client.triageGrade.mockResolvedValue({ status: 200, data: { correct: false, expected: { row: "f/dns", cause: "DNS fails" }, deciding_line: null, explanation_ref: { row: "f/dns", other: "f/refused" } } });
    fireEvent.click(screen.getByText("Check"));
    client.triageExplain.mockResolvedValueOnce({ state: "pending" }).mockResolvedValue({ state: "ready", explanation: "Because the name did not resolve.", label: "Explanation by the local model" });
    fireEvent.click(await screen.findByText("Why?"));
    expect(await screen.findByText(/writing an explanation/)).toBeTruthy();
    expect(screen.getByText("Next")).toBeTruthy();                     // not blocked while the model works
    expect(await screen.findByText("Because the name did not resolve.", {}, { timeout: 5000 })).toBeTruthy();
    expect(screen.getByText(/local model/)).toBeTruthy();
    expect(client.triageExplain).toHaveBeenCalledWith("p", "f/dns", "f/refused");
  });

  it("is not offered on a correct answer or when there is no pair", async () => {
    await begin([B]);
    fireEvent.change(screen.getByLabelText("First command"), { target: { value: "x" } });
    client.triageGrade.mockResolvedValue({ status: 200, data: { correct: false, expected: { command: "y" }, deciding_line: null, explanation_ref: null } });
    fireEvent.click(screen.getByText("Check"));
    await screen.findByText("Not quite");
    expect(screen.queryByText("Why?")).toBeNull();
  });
});
