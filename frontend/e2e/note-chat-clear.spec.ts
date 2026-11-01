/* The note chat's "Clear chat" against the real artifacts routes. GPU-free and
 * model-free: turns are seeded through the artifacts API and the diagnosis
 * episode through the same /diagnosis/interpret goclaw calls, so no chat turn
 * is ever sent. The native window.confirm is how the app confirms destructive
 * actions (Settings, StaleQueue). What a turn in flight does to the button is
 * covered in Assistant.test.tsx, since it needs a running model here. */
import { readFileSync } from "node:fs";
import path from "node:path";
import { test, expect, type Page } from "@playwright/test";
import {
  FIXTURE_NOTE_ID_TRANSCRIPT,
  FIXTURE_NOTE_ID_VISUAL,
  FIXTURES_DIR,
  MEDIA_WORKER_API_KEY,
  MEDIA_WORKER_URL,
} from "./de2e-stack";

const NOTE = FIXTURE_NOTE_ID_VISUAL;
const OTHER_NOTE = FIXTURE_NOTE_ID_TRANSCRIPT;
const CAPTURED_CARD = "clear-e2e-captured-card";
const PASTED_ATTEMPT = "my service won't start\n$ systemctl status x\n   Active: failed (Result: exit-code)\n";

async function api<T>(route: string, init: RequestInit = {}): Promise<T> {
  const res = await fetch(`${MEDIA_WORKER_URL}${route}`, {
    ...init,
    headers: { "X-API-Key": MEDIA_WORKER_API_KEY, "Content-Type": "application/json" },
  });
  if (!res.ok) throw new Error(`${init.method ?? "GET"} ${route} -> ${res.status}`);
  return res.json() as Promise<T>;
}

/** has_state is true while the conversation's episode still carries output. */
async function interpret(noteId: string, question: string): Promise<{ has_state: boolean }> {
  return api("/diagnosis/interpret", {
    method: "POST",
    body: JSON.stringify({
      grounding: { conversationKey: `note-${noteId}`, scope: "note", question, passages: [] },
      user_text: "",
    }),
  });
}

async function chatContents(noteId: string): Promise<string[]> {
  const { chat } = await api<{ chat: { content: string }[] }>(`/artifacts/notes/${noteId}/chat`);
  return chat.map((t) => t.content);
}

async function resetFixture() {
  await api("/artifacts/import", {
    method: "POST",
    body: readFileSync(path.join(FIXTURES_DIR, "artifacts_snapshot.json"), "utf8"),
  });
}

test.describe("note chat -- Clear chat", () => {
  test.beforeEach(async () => {
    await resetFixture();
    for (const [noteId, tag] of [
      [NOTE, "cleared"],
      [OTHER_NOTE, "kept"],
    ]) {
      const id = `clear-e2e-${tag}`;
      await api(`/artifacts/chat/${id}`, {
        method: "PUT",
        body: JSON.stringify({ id, noteId, role: "user", content: `a ${tag} question`, at: 1 }),
      });
      await interpret(noteId, PASTED_ATTEMPT);
    }
    // A card captured from this chat: it must outlive the turns it came from.
    await api(`/artifacts/cards/${CAPTURED_CARD}`, {
      method: "PUT",
      body: JSON.stringify({
        id: CAPTURED_CARD,
        noteId: NOTE,
        front: "captured front",
        back: "captured back",
        topic: "captured",
        due: 1,
        origin: "chat",
      }),
    });
  });

  test.afterAll(resetFixture);

  async function clearAndAccept(page: Page) {
    const message = new Promise<string>((resolve) => {
      page.once("dialog", async (d) => {
        resolve(d.message());
        await d.accept();
      });
    });
    const response = page.waitForResponse(
      (r) => r.request().method() === "DELETE" && r.url().endsWith(`/artifacts/notes/${NOTE}/chat`),
    );
    await page.getByTestId("chat-clear-button").click();
    expect(await message).toContain("clears the chat and its context");
    return response;
  }

  for (const [name, route] of [
    ["chat view", "chat"],
    ["editor panel", "editor"],
  ]) {
    test(`${name}: clears this note's turns and context, nothing else`, async ({ page }) => {
      const statsBefore = await api<Record<string, number>>("/artifacts/stats");
      const noteTurns = (await chatContents(NOTE)).length;
      await page.goto(`/notes/${NOTE}/${route}`);
      await expect(page.getByText("a cleared question")).toBeVisible();

      const res = await clearAndAccept(page);

      expect(res.status()).toBe(200);
      await expect(page.getByText("a cleared question")).toHaveCount(0);
      await expect(page.getByTestId("chat-clear-button")).toHaveCount(0);

      expect(await chatContents(NOTE)).toEqual([]);
      expect((await interpret(NOTE, "what next?")).has_state).toBe(false);

      expect(await chatContents(OTHER_NOTE)).toContain("a kept question");
      expect((await interpret(OTHER_NOTE, "what next?")).has_state).toBe(true);

      const statsAfter = await api<Record<string, number>>("/artifacts/stats");
      expect(statsAfter).toEqual({ ...statsBefore, chat_turns: statsBefore.chat_turns - noteTurns });
      const card = await api<{ origin: string }>(`/artifacts/cards/${CAPTURED_CARD}`);
      expect(card.origin).toBe("chat");

      await page.reload();
      await expect(page.getByText("a cleared question")).toHaveCount(0);
    });
  }

  test("dismissing the confirmation deletes nothing", async ({ page }) => {
    await page.goto(`/notes/${NOTE}/chat`);
    await expect(page.getByText("a cleared question")).toBeVisible();
    page.once("dialog", (d) => d.dismiss());

    await page.getByTestId("chat-clear-button").click();

    await expect(page.getByText("a cleared question")).toBeVisible();
    expect(await chatContents(NOTE)).toContain("a cleared question");
  });

  test("a failed clear is reported, not pretended", async ({ page }) => {
    await page.route("**/cko/artifacts/notes/*/chat", (r) =>
      r.request().method() === "DELETE"
        ? r.fulfill({ status: 500, json: { error: "disk full" } })
        : r.continue(),
    );
    await page.goto(`/notes/${NOTE}/chat`);
    await expect(page.getByText("a cleared question")).toBeVisible();

    await clearAndAccept(page);

    await expect(page.getByText("Couldn't clear this chat: disk full")).toBeVisible();
    await expect(page.getByText("a cleared question")).toBeVisible();
    expect(await chatContents(NOTE)).toContain("a cleared question");
  });
});
