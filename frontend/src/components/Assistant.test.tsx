// @vitest-environment jsdom
/* The note chat's Clear button. Uses a real Repo over memoryStore; only the
   boundaries are mocked: useApp, goclaw's socket and the CKO HTTP calls. */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import Assistant from "./Assistant";
import { Repo } from "../lib/db";
import { memoryStore } from "../lib/db/memory";
import type { ChatEvent, ChatSendParams } from "../lib/chat/goclawClient";
import type { ChatTurn, Note } from "../lib/types";

const app = vi.hoisted(() => ({
  repo: null as unknown,
  engine: null as unknown,
}));
const socket = vi.hoisted(() => ({
  sends: [] as { params: ChatSendParams; onEvent: (ev: ChatEvent) => void }[],
  aborts: 0,
  autoAnswer: true,
}));

vi.mock("../lib/app", () => ({ useApp: () => app }));

vi.mock("../lib/chat/goclawClient", () => ({
  GoclawClient: class {
    async connect() {}
    close() {}
    chatSend(params: ChatSendParams, onEvent: (ev: ChatEvent) => void) {
      socket.sends.push({ params, onEvent });
      if (socket.autoAnswer) {
        onEvent({ type: "text_delta", text: "an answer" } as ChatEvent);
        onEvent({ type: "done" } as ChatEvent);
      }
      return socket.sends.length;
    }
    chatAbort() {
      socket.aborts += 1;
      return Promise.resolve({ ok: true });
    }
  },
}));

vi.mock("../lib/cko/client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../lib/cko/client")>()),
  ckoRetrieve: vi.fn().mockResolvedValue([]),
  ckoRunReasoningCapability: vi.fn().mockRejectedValue(new Error("not under test")),
}));

function makeNote(id: string, overrides: Partial<Note> = {}): Note {
  return {
    id,
    title: "A note",
    sourceKind: "text",
    sourceText: "",
    sourceId: `src-${id}`,
    blocks: [],
    createdAt: 1,
    updatedAt: 1,
    lastOpenedAt: 1,
    ...overrides,
  } as Note;
}

function turn(id: string, noteId: string, role: ChatTurn["role"], content: string): ChatTurn {
  return { id, noteId, role, content, at: Number(id.replace(/\D/g, "")) || 1 };
}

async function seeded(): Promise<Repo> {
  const repo = new Repo(memoryStore());
  await repo.putChat(turn("t1", "n1", "user", "old question"));
  await repo.putChat(turn("t2", "n1", "assistant", "old answer"));
  await repo.putChat(turn("t3", "n2", "user", "another note's question"));
  app.repo = repo;
  return repo;
}

async function ask(text: string) {
  await userEvent.type(screen.getByTestId("chat-input-textbox"), text);
  await userEvent.click(screen.getByLabelText("Send"));
}

const button = () => screen.getByTestId("chat-clear-button");

describe("Assistant Clear chat", () => {
  beforeEach(() => {
    socket.sends.length = 0;
    socket.aborts = 0;
    socket.autoAnswer = true;
    app.engine = null;
    // jsdom's own Element.scrollTo is not implemented.
    Element.prototype.scrollTo = () => {};
    vi.spyOn(window, "confirm").mockReturnValue(true);
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it.each(["hero", "panel"] as const)("clears the %s chat and leaves other notes' turns", async (variant) => {
    const repo = await seeded();
    render(<Assistant note={makeNote("n1")} variant={variant} />);
    await screen.findByText("old question");

    await userEvent.click(button());

    await waitFor(() => expect(screen.queryByText("old question")).not.toBeInTheDocument());
    expect(screen.queryByTestId("chat-clear-button")).not.toBeInTheDocument();
    expect(screen.getByText("Hey, I'm Nitro")).toBeInTheDocument();
    expect(await repo.chatFor("n1")).toEqual([]);
    expect((await repo.chatFor("n2")).map((t) => t.id)).toEqual(["t3"]);
  });

  it("works on a note with no CKO source too", async () => {
    const repo = await seeded();
    render(<Assistant note={makeNote("n1", { sourceId: undefined })} variant="hero" />);
    await screen.findByText("old question");

    await userEvent.click(button());

    await waitFor(() => expect(screen.queryByText("old question")).not.toBeInTheDocument());
    expect(await repo.chatFor("n1")).toEqual([]);
  });

  it("is not offered on an empty chat", async () => {
    app.repo = new Repo(memoryStore());
    render(<Assistant note={makeNote("empty")} variant="hero" />);
    await screen.findByText("Hey, I'm Nitro");
    expect(screen.queryByTestId("chat-clear-button")).not.toBeInTheDocument();
  });

  it("deletes nothing until the operator confirms", async () => {
    vi.mocked(window.confirm).mockReturnValue(false);
    const repo = await seeded();
    const clearChat = vi.spyOn(repo, "clearChat");
    render(<Assistant note={makeNote("n1")} variant="hero" />);
    await screen.findByText("old question");

    await userEvent.click(button());

    expect(window.confirm).toHaveBeenCalledOnce();
    expect(clearChat).not.toHaveBeenCalled();
    expect(screen.getByText("old question")).toBeInTheDocument();
  });

  it("the next turn after a clear carries no earlier conversation", async () => {
    await seeded();
    render(<Assistant note={makeNote("n1")} variant="hero" />);
    await screen.findByText("old question");

    await ask("first-marker");
    await screen.findByText("an answer");
    expect(socket.sends[0].params.text).toContain("Recent conversation:");
    expect(socket.sends[0].params.text).toContain("old question");

    await userEvent.click(button());
    await waitFor(() => expect(screen.queryByText("old question")).not.toBeInTheDocument());
    await ask("second-marker");
    await waitFor(() => expect(socket.sends).toHaveLength(2));

    expect(socket.sends[1].params.text.startsWith("Recent conversation:")).toBe(false);
    expect(socket.sends[1].params.text).not.toContain("old question");
    expect(socket.sends[1].params.text).not.toContain("first-marker");
  });

  it("is disabled while a turn runs, never aborts it, and works once the turn ends", async () => {
    socket.autoAnswer = false;
    const repo = await seeded();
    const clearChat = vi.spyOn(repo, "clearChat");
    render(<Assistant note={makeNote("n1")} variant="hero" />);
    await screen.findByText("old question");

    await ask("in flight");
    await waitFor(() => expect(socket.sends).toHaveLength(1));
    expect(button()).toBeDisabled();
    await userEvent.click(button());
    expect(clearChat).not.toHaveBeenCalled();
    expect(window.confirm).not.toHaveBeenCalled();

    socket.sends[0].onEvent({ type: "done" } as ChatEvent);
    await waitFor(() => expect(button()).toBeEnabled());
    await userEvent.click(button());

    await waitFor(() => expect(clearChat).toHaveBeenCalledOnce());
    expect(socket.aborts).toBe(0);
  });

  it("can't race the user turn's write, the moment before `busy` is set", async () => {
    socket.autoAnswer = false;
    const repo = await seeded();
    const clearChat = vi.spyOn(repo, "clearChat");
    let finishWrite = () => {};
    vi.spyOn(repo, "putChat").mockImplementation(
      (t) =>
        new Promise((resolve) => {
          finishWrite = () => resolve(t);
        }),
    );
    render(<Assistant note={makeNote("n1")} variant="hero" />);
    await screen.findByText("old question");

    await ask("still writing");
    await userEvent.click(button());

    expect(clearChat).not.toHaveBeenCalled();
    finishWrite();
    await waitFor(() => expect(socket.sends).toHaveLength(1));
  });

  it("drops an answer from a turn that outlived its view when the chat was cleared", async () => {
    socket.autoAnswer = false;
    const repo = await seeded();
    const first = render(<Assistant note={makeNote("n1")} variant="panel" />);
    await screen.findByText("old question");
    await ask("started in the panel");
    await waitFor(() => expect(socket.sends).toHaveLength(1));

    // Switching to the chat view: a new instance, with `busy` false.
    first.unmount();
    render(<Assistant note={makeNote("n1")} variant="hero" />);
    await screen.findByText("old question");
    await userEvent.click(button());
    await waitFor(() => expect(screen.queryByText("old question")).not.toBeInTheDocument());

    socket.sends[0].onEvent({ type: "text_delta", text: "late answer" } as ChatEvent);
    socket.sends[0].onEvent({ type: "done" } as ChatEvent);
    await new Promise((r) => setTimeout(r, 0));
    await new Promise((r) => setTimeout(r, 0));

    expect(await repo.chatFor("n1")).toEqual([]);
  });

  it("still persists an answer when nothing was cleared", async () => {
    const repo = await seeded();
    render(<Assistant note={makeNote("n1")} variant="hero" />);
    await screen.findByText("old question");

    await ask("a question");

    await screen.findByText("an answer");
    await waitFor(async () =>
      expect((await repo.chatFor("n1")).map((t) => t.content)).toEqual([
        "old question",
        "old answer",
        "a question",
        "an answer",
      ]),
    );
  });

  it("reports a failed clear and keeps showing what's still there", async () => {
    const repo = await seeded();
    vi.spyOn(repo, "clearChat").mockRejectedValue(new Error("the server said no"));
    render(<Assistant note={makeNote("n1")} variant="hero" />);
    await screen.findByText("old question");

    await userEvent.click(button());

    expect(await screen.findByText("Couldn't clear this chat: the server said no")).toBeInTheDocument();
    expect(screen.getByText("old question")).toBeInTheDocument();
    expect(button()).toBeEnabled();
  });

  it("after a partial failure, shows what the store really holds", async () => {
    const repo = await seeded();
    render(<Assistant note={makeNote("n1")} variant="hero" />);
    await screen.findByText("old question");
    vi.spyOn(repo, "clearChat").mockImplementation(async () => {
      await repo.putChat({ ...turn("t1", "n1", "user", "old question"), noteId: "elsewhere" }); // t1's row is gone
      throw new Error("the second one didn't");
    });

    await userEvent.click(button());

    await screen.findByText(/Couldn't clear this chat/);
    await waitFor(() => expect(screen.queryByText("old question")).not.toBeInTheDocument());
    expect(screen.getByText("old answer")).toBeInTheDocument();
  });
});
