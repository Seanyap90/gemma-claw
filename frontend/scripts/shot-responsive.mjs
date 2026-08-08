/* Manual QA harness for the responsive layout: seeds notes into IndexedDB, then
   captures every surface at phone / landscape-phone / desktop widths and fails
   if any of them scrolls horizontally.

     node scripts/shot-responsive.mjs http://127.0.0.1:5199

   Playwright is deliberately not a dependency of this package (it would pull a
   browser download into every install). Point PLAYWRIGHT_MODULE at an existing
   playwright/playwright-core if it isn't resolvable from here:

     npm i --no-save --prefix /tmp/pw playwright-core
     PLAYWRIGHT_MODULE=/tmp/pw/node_modules/playwright-core/index.mjs \
       node scripts/shot-responsive.mjs http://127.0.0.1:5199

   Screenshots land in /tmp/nitro-shots. Not part of `npm test`. */
import { mkdirSync } from "node:fs";

const { chromium } = await import(process.env.PLAYWRIGHT_MODULE || "playwright");

const base = process.argv[2] ?? "http://127.0.0.1:5199";
const out = "/tmp/nitro-shots";
mkdirSync(out, { recursive: true });

const VIEWPORTS = [
  { name: "phone", width: 360, height: 800, mobile: true },
  { name: "landscape", width: 800, height: 360, mobile: true },
  { name: "desktop", width: 1440, height: 900, mobile: false },
];

const seed = () => {
  const now = Date.now();
  const notes = [
    "FREE Kubernetes Course for Beginners",
    "Day 1/40 — Docker Fundamentals and Container Internals",
    "Day 2/40 — Kubernetes Architecture Deep Dive",
    "Day 3/40 — Pods, ReplicaSets and Deployments",
    "Day 4/40 — Services and Networking",
    "Day 5/40 — ConfigMaps and Secrets",
  ].map((title, i) => ({
    id: `seed-note-${i}`,
    title,
    sourceKind: "youtube",
    sourceText: "",
    sourceId: `src-${i}`,
    sourceMeta: { playlistIndex: i, visualStatus: i === 0 ? "absent" : "present" },
    blocks: [
      { id: `b${i}-1`, type: "heading1", text: title },
      {
        id: `b${i}-2`,
        type: "paragraph",
        text: "This lecture summarizes the introductory announcements and then walks through the core concepts end to end, with worked examples.",
      },
      { id: `b${i}-3`, type: "bullet", text: "Containers isolate processes, not machines" },
      { id: `b${i}-4`, type: "bullet", text: "kubectl talks to the API server, never to nodes directly" },
      { id: `b${i}-5`, type: "code", text: "kubectl get pods --all-namespaces -o wide" },
    ],
    createdAt: now - i * 86400000,
    updatedAt: now - i * 3600000,
    lastOpenedAt: now - i * 3600000,
  }));

  return new Promise((resolve, reject) => {
    const req = indexedDB.open("nitroai", 1);
    req.onupgradeneeded = () => {
      for (const c of ["notes", "folders", "flashcards", "chat", "jobs"]) {
        if (!req.result.objectStoreNames.contains(c)) {
          req.result.createObjectStore(c, { keyPath: "id" });
        }
      }
    };
    req.onerror = () => reject(req.error);
    req.onsuccess = () => {
      const tx = req.result.transaction(["notes", "chat"], "readwrite");
      for (const n of notes) tx.objectStore("notes").put(n);
      tx.objectStore("chat").put({
        id: "seed-chat-1",
        noteId: "seed-note-1",
        role: "user",
        content: "What is the difference between a Deployment and a ReplicaSet?",
        at: Date.now() - 60000,
      });
      tx.objectStore("chat").put({
        id: "seed-chat-2",
        noteId: "seed-note-1",
        role: "assistant",
        content:
          "A **ReplicaSet** keeps a stated number of identical Pods running. A **Deployment** owns ReplicaSets and adds rollout history:\n\n- rolling updates with `maxSurge` / `maxUnavailable`\n- `kubectl rollout undo` to revert\n\nIn practice you declare Deployments and let them manage ReplicaSets for you.",
        at: Date.now() - 30000,
      });
      tx.oncomplete = () => resolve(notes.length);
      tx.onerror = () => reject(tx.error);
    };
  });
};

const browser = await chromium.launch();
let failures = 0;

for (const vp of VIEWPORTS) {
  const ctx = await browser.newContext({
    viewport: { width: vp.width, height: vp.height },
    isMobile: vp.mobile,
    hasTouch: vp.mobile,
    deviceScaleFactor: 2,
  });
  const page = await ctx.newPage();
  page.on("pageerror", (e) => {
    console.error(`  ! page error [${vp.name}]: ${e.message}`);
    failures++;
  });

  await page.goto(base, { waitUntil: "networkidle" });
  await page.evaluate(seed);
  await page.reload({ waitUntil: "networkidle" });
  await page.waitForTimeout(600);

  const surfaces = [
    ["dashboard", `${base}/`],
    ["settings", `${base}/settings`],
    ["editor", `${base}/notes/seed-note-1/editor`],
    ["chat", `${base}/notes/seed-note-1/chat`],
    ["flashcards", `${base}/notes/seed-note-1/flashcards`],
  ];

  for (const [name, url] of surfaces) {
    await page.goto(url, { waitUntil: "networkidle" });
    await page.waitForTimeout(500);
    await page.screenshot({ path: `${out}/${vp.name}-${name}.png` });

    // Horizontal overflow is the defect in the reported screenshots: the
    // document must never be wider than the viewport at any breakpoint.
    const overflow = await page.evaluate(() => ({
      doc: document.documentElement.scrollWidth,
      win: window.innerWidth,
      widest: [...document.querySelectorAll("*")]
        .filter((el) => el.getBoundingClientRect().right > window.innerWidth + 1)
        .slice(0, 5)
        .map((el) => `${el.tagName}.${el.className}`.slice(0, 110)),
    }));
    if (overflow.doc > overflow.win + 1) {
      console.error(
        `  ✗ ${vp.name}/${name}: document ${overflow.doc}px > viewport ${overflow.win}px`,
      );
      for (const w of overflow.widest) console.error(`      ${w}`);
      failures++;
    } else {
      console.log(`  ✓ ${vp.name}/${name}: no horizontal overflow (${overflow.doc}px)`);
    }
  }

  // Drawer / assistant-sheet interactions only exist below `lg`.
  if (vp.width < 1024) {
    await page.goto(`${base}/`, { waitUntil: "networkidle" });
    await page.getByLabel("Open navigation").click();
    await page.waitForTimeout(400);
    await page.screenshot({ path: `${out}/${vp.name}-drawer.png` });

    await page.goto(`${base}/notes/seed-note-1/editor`, { waitUntil: "networkidle" });
    await page.waitForTimeout(400);
    await page.getByRole("button", { name: "Assistant", exact: true }).click();
    await page.waitForTimeout(400);
    await page.screenshot({ path: `${out}/${vp.name}-assistant-sheet.png` });
  }

  await ctx.close();
}

await browser.close();
console.log(failures ? `\n${failures} problem(s) found.` : "\nAll viewports clean.");
process.exit(failures ? 1 : 0);
