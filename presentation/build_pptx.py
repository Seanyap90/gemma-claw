#!/usr/bin/env python3
"""Generates presentation/KnowledgeOS.pptx -- condensed 8-slide deck."""
from pptx import Presentation
from pptx.util import Inches, Pt, Emu
from pptx.dml.color import RGBColor
from pptx.enum.text import PP_ALIGN, MSO_ANCHOR
from pptx.enum.shapes import MSO_SHAPE
from pptx.oxml.ns import qn

INK = RGBColor(0x1A, 0x1D, 0x29)
INK_DIM = RGBColor(0x4A, 0x4F, 0x63)
INK_FAINT = RGBColor(0x88, 0x90, 0xA4)
ACCENT = RGBColor(0x34, 0x54, 0xD1)
ACCENT_SOFT = RGBColor(0xEE, 0xF1, 0xFC)
EDGE = RGBColor(0xE3, 0xE6, 0xEF)
WHITE = RGBColor(0xFF, 0xFF, 0xFF)
BOX_FILL = RGBColor(0xF3, 0xF4, 0xF8)

SLIDE_W = Inches(13.333)
SLIDE_H = Inches(7.5)

# Speaker notes: full spoken script, ~165 wpm (fast/Singaporean-pace conversational
# delivery), targeted at 60-70s per slide. Word-count/timing tag appended at build time.
WPM = 165
NOTES = {
    1: """Okay, quick confession to start. I have a knowledge hoarding problem. I save videos I'll "watch later," PDFs I'll "definitely read," articles in about forty open tabs I'm apparently keeping for a rainy decade. And then when I finally sit down to go through them, three weeks later, I remember basically nothing. So I built KnowledgeOS. The way I think about it now — it's a private research librarian for my own accumulated mess. It catalogues everything I feed it — the videos, the PDFs, the articles — and it will absolutely not say a single thing to me without pointing at exactly where it got it. And then over time, as it learns the kinds of things I keep asking for, it grows past being just a librarian — it becomes something closer to a chief of staff for my own knowledge. Drafts briefs, keeps files current, flags anything that's gone stale — but never acts unilaterally. Every new capability has to pass through me first. And the whole thing runs on one GPU under my desk, not in somebody else's cloud — which, for a stack of my own half-finished learning, honestly just feels right. Let me show you how it works.""",
    2: """So what actually is it? At its core, KnowledgeOS takes messy sources — YouTube videos, PDFs, web articles, documents — and compiles them into one clean, structured knowledge base that remembers exactly where everything came from. Then a local language model sits on top and lets me chat with it, take notes, and run these little reusable programs I call "capabilities" — generate flashcards, summarize, that sort of thing. And that strict rule I mentioned lives right here: nothing gets said, and nothing gets generated, without a citation back to a specific chunk — a timestamp in a video, a paragraph in a doc, a frame in a recording. If it can't tell me where it got something, it doesn't get to say it. That's a very different vibe from a normal assistant that answers from memory and just kind of hopes it's right. And because it's self-hosted on a single GPU, my knowledge never leaves my machine unless I decide to send it somewhere. It stays mine.""",
    3: """Let me show you what this looks like day to day. On the way in, KnowledgeOS pulls in YouTube videos — using the captions when they exist, falling back to Whisper to transcribe when they don't, plus a visual pass over the actual frames. It also handles web articles, and born-digital PDFs, Word docs, slide decks; GitHub repos are in progress. Once something's in, you get a real study setup: notes per source with an editor, chat scoped to one source or your whole library, and auto-generated flashcards with spaced repetition — each card stamped with exactly where it came from. There's even a mode where you can ask a question about one specific frame of a video. And it keeps itself honest: if a source changes, the notes built on it get flagged for review instead of quietly going stale. And my favorite part — when you ask for something it can't do yet, it writes that request down. So the thing genuinely grows based on what I keep asking it for.""",
    4: """Under the hood there are two separate pipelines, and honestly this split is the whole trick. The first is compile-time — it runs once, when a source comes in. The source gets grabbed, transcribed, run through a vision model to understand the frames, chunked up, enriched by Gemma with a summary and tags, and written into what I call the CKO — the compiled knowledge object — then indexed so it's searchable. That part's expensive, so it only happens once. The second pipeline is query-time — that runs every time I ask a question. Gemma decides what to retrieve, goclaw handles running things safely, media-worker fetches the actual evidence, and Gemma writes the cited answer. Now — a "capability" here is just a JSON file, never code. It describes a little pipeline: retrieve, reason, transform, render. Every capability starts as "proposed" and only becomes usable once a human promotes it to "active." That promotion gate, plus a full log of every run, is the capability registry — it's how the system grows new skills without me losing control of it.""",
    5: """Three pieces do the heavy lifting, each with one job. goclaw is the kernel — a fork of an open-source Go agent framework — and it runs orchestration: the think-act loop, memory, tool-calling, and the confirmation gate before anything runs. When Gemma spots a request that matches nothing in the registry, goclaw is what actually writes that gap down — but it's Gemma doing the thinking, not goclaw. Gemma itself — the four-billion-parameter model — is the brains, running locally through llama.cpp. It wears four hats: deciding when to retrieve, writing the final cited answer, enriching stuff at ingestion, and doing the reasoning inside every capability. And here's an honest bit: we found this little 4B model is genuinely bad at planning its own retrieval — so we just don't let it. Retrieval stays deterministic. Know your model's limits, basically. And Qwen3-VL is the eyes — it reads the video frames and answers questions about a specific one. It replaced an older model after an eval showed an 87 percent drop in stuff it was straight-up making up.""",
    6: """Okay, so why this thing versus the tools you already have? Before the table, one quick framing note — and it's the reason I picked the word "librarian" earlier and not "assistant." Assistants act on your behalf. Librarians cite, curate, and refuse to speak past the evidence. KnowledgeOS is deliberately the second thing — and then, only under human approval, it grows into a chief of staff on top of that librarian foundation. That distinction is exactly what the comparison is really about. Claude Projects — zero setup, brilliant for text-heavy research and writing, but no video or audio ingest, no re-syncing with sources, and no skill or automation system at all. Claude Code plus Obsidian is a fairer fight — Claude Code genuinely has Agent Skills. But the governance is different: no promotion gate before a skill runs, no sandbox — skills get full shell access — no built-in audit trail, and no automatic loop that turns a gap into a reviewable draft. You'd hand-build all of that yourself. KnowledgeOS trades a bit of setup pain for librarian-grade governance — promotion gates, sandboxed runs, a full audit trail, and the demand-driven loop — baked in from day one. Different tools, different jobs.""",
    7: """Okay, so where does this go? Here's the honest claim: the substrate generalizes, but the study-specific stuff doesn't — yet. Ingestion, the knowledge object, provenance, retrieval — none of that actually cares whether you're studying or doing something else entirely. So the plan is: KnowledgeOS stays a substrate of basic, shared capabilities — ingest, retrieve, summarize-with-citations, verify-a-claim. And when you want a real vertical — a SOC analyst assistant, a sales-engineering GTM agent, a deployment helper — you just add that vertical's specific capabilities on top: triage-alert for SOC, generate-battlecard for sales, generate-test-plan for engineering. And here's the key bit — a vertical doesn't have to live inside KnowledgeOS. It can be its own separate app, with its own interface, its own database, its own login, that just calls KnowledgeOS as a backend over a capability API. KnowledgeOS becomes the knowledge brain; the vertical owns the experience. And the nice part is the basic capabilities — ingest, retrieve, cite — get reused across every one of them; each vertical really only writes the handful of capabilities that are actually unique to its job. Same substrate underneath, completely different products on top.""",
    8: """Alright, enough architecture — let me actually show you the thing. I'm going to walk through four quick moments. First, ingesting a brand-new source from scratch, so you see that whole compile-time pipeline fire live. Second, the capability-gap loop — I'll ask for something it can't do yet, and we'll watch that request land in the backlog, get drafted into a capability, and get promoted. Third, flashcards — with each card showing exactly where it came from. And finally, a library-wide question that has to pull evidence from more than one source at once, so you can see the retrieval actually stitching across everything, not just answering from one doc. And that's KnowledgeOS — a local, cite-everything knowledge system that grows its own capabilities from whatever I keep asking it for, on a substrate I think goes way beyond studying. Honestly, this started as a fix for my own overflowing to-read pile, and it's quietly become something I reach for every single day. Thank you so much — I'd genuinely love to take your questions.""",
}

prs = Presentation()
prs.slide_width = SLIDE_W
prs.slide_height = SLIDE_H
BLANK = prs.slide_layouts[6]


def new_slide():
    slide = prs.slides.add_slide(BLANK)
    bg = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, SLIDE_W, SLIDE_H)
    bg.fill.solid()
    bg.fill.fore_color.rgb = WHITE
    bg.line.fill.background()
    bg.shadow.inherit = False
    slide.shapes._spTree.remove(bg._element)
    slide.shapes._spTree.insert(2, bg._element)
    return slide


def add_text(slide, text, left, top, width, height, size=18, color=INK, bold=False,
             italic=False, align=PP_ALIGN.LEFT, anchor=MSO_ANCHOR.TOP, font="Calibri",
             letter_spacing=None, line_spacing=None):
    box = slide.shapes.add_textbox(left, top, width, height)
    tf = box.text_frame
    tf.word_wrap = True
    tf.vertical_anchor = anchor
    tf.margin_left = 0
    tf.margin_right = 0
    tf.margin_top = 0
    tf.margin_bottom = 0
    p = tf.paragraphs[0]
    p.alignment = align
    if line_spacing:
        p.line_spacing = line_spacing
    r = p.add_run()
    r.text = text
    r.font.size = Pt(size)
    r.font.color.rgb = color
    r.font.bold = bold
    r.font.italic = italic
    r.font.name = font
    return box


def add_kicker(slide, text):
    return add_text(slide, text.upper(), Inches(0.6), Inches(0.45), Inches(10), Inches(0.35),
                     size=13, color=ACCENT, bold=True)


def add_title(slide, text):
    return add_text(slide, text, Inches(0.6), Inches(0.78), Inches(12), Inches(0.9),
                     size=32, color=INK, bold=True)


def add_footer(slide, label, num):
    add_text(slide, label, Inches(0.6), Inches(7.08), Inches(6), Inches(0.3),
              size=10, color=INK_FAINT)
    add_text(slide, str(num), Inches(12.4), Inches(7.08), Inches(0.4), Inches(0.3),
              size=10, color=INK_FAINT, align=PP_ALIGN.RIGHT)


def add_bullets(slide, items, left, top, width, height, size=17, gap=10, bold_split=" — "):
    box = slide.shapes.add_textbox(left, top, width, height)
    tf = box.text_frame
    tf.word_wrap = True
    for i, item in enumerate(items):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.space_after = Pt(gap)
        p.line_spacing = 1.12
        if bold_split in item:
            head, rest = item.split(bold_split, 1)
            r1 = p.add_run()
            r1.text = "▪  " + head + " — "
            r1.font.bold = True
            r1.font.size = Pt(size)
            r1.font.color.rgb = INK
            r2 = p.add_run()
            r2.text = rest
            r2.font.size = Pt(size)
            r2.font.color.rgb = INK_DIM
        else:
            r1 = p.add_run()
            r1.text = "▪  " + item
            r1.font.size = Pt(size)
            r1.font.color.rgb = INK
    return box


def add_card(slide, text, left, top, width, height, size=15, color=INK_DIM, fill=ACCENT_SOFT):
    shp = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, left, top, width, height)
    shp.adjustments[0] = 0.06
    shp.fill.solid()
    shp.fill.fore_color.rgb = fill
    shp.line.color.rgb = EDGE
    shp.line.width = Pt(0.75)
    shp.shadow.inherit = False
    tf = shp.text_frame
    tf.word_wrap = True
    tf.vertical_anchor = MSO_ANCHOR.MIDDLE
    tf.margin_left = Inches(0.22)
    tf.margin_right = Inches(0.22)
    tf.margin_top = Inches(0.14)
    tf.margin_bottom = Inches(0.14)
    p = tf.paragraphs[0]
    p.line_spacing = 1.15
    r = p.add_run()
    r.text = text
    r.font.size = Pt(size)
    r.font.color.rgb = color
    return shp


def add_node(slide, text, left, top, width, height, size=12.5):
    shp = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, left, top, width, height)
    shp.adjustments[0] = 0.10
    shp.fill.solid()
    shp.fill.fore_color.rgb = BOX_FILL
    shp.line.color.rgb = RGBColor(0xC7, 0xCC, 0xDC)
    shp.line.width = Pt(0.75)
    shp.shadow.inherit = False
    tf = shp.text_frame
    tf.word_wrap = True
    tf.vertical_anchor = MSO_ANCHOR.MIDDLE
    tf.margin_left = Inches(0.08)
    tf.margin_right = Inches(0.08)
    tf.margin_top = Inches(0.05)
    tf.margin_bottom = Inches(0.05)
    p = tf.paragraphs[0]
    p.alignment = PP_ALIGN.CENTER
    p.line_spacing = 1.0
    r = p.add_run()
    r.text = text
    r.font.size = Pt(size)
    r.font.color.rgb = INK
    r.font.bold = True
    return shp


def add_arrow(slide, symbol, left, top, width, height, size=16):
    return add_text(slide, symbol, left, top, width, height, size=size, color=ACCENT,
                     bold=True, align=PP_ALIGN.CENTER, anchor=MSO_ANCHOR.MIDDLE)


def add_note(slide, text, left, top, width, height, size=13):
    return add_text(slide, text, left, top, width, height, size=size, color=INK_FAINT,
                     italic=True)


def add_table(slide, headers, rows, left, top, width, height, header_size=12, body_size=11.5,
              col_widths=None):
    n_rows = len(rows) + 1
    n_cols = len(headers)
    gfx = slide.shapes.add_table(n_rows, n_cols, left, top, width, height)
    table = gfx.table
    if col_widths:
        for i, w in enumerate(col_widths):
            table.columns[i].width = w
    for i, h in enumerate(headers):
        cell = table.cell(0, i)
        cell.fill.solid()
        cell.fill.fore_color.rgb = WHITE
        p = cell.text_frame.paragraphs[0]
        p.line_spacing = 1.0
        r = p.add_run()
        r.text = h
        r.font.bold = True
        r.font.size = Pt(header_size)
        r.font.color.rgb = INK_FAINT
        cell.vertical_anchor = MSO_ANCHOR.MIDDLE
        cell.margin_top = Pt(4)
        cell.margin_bottom = Pt(4)
        cell.margin_left = Pt(8)
    for ri, row in enumerate(rows, start=1):
        for ci, val in enumerate(row):
            cell = table.cell(ri, ci)
            cell.fill.solid()
            cell.fill.fore_color.rgb = WHITE
            p = cell.text_frame.paragraphs[0]
            p.line_spacing = 1.05
            r = p.add_run()
            r.text = val
            r.font.size = Pt(body_size)
            r.font.bold = (ci == 0 or ci == 1)
            r.font.color.rgb = ACCENT if (ci == 1) else INK_DIM
            cell.vertical_anchor = MSO_ANCHOR.MIDDLE
            cell.margin_top = Pt(4)
            cell.margin_bottom = Pt(4)
            cell.margin_left = Pt(8)
    # strip default style banding -> plain white with our own borders via theme is fine as-is
    return table


# ---------------------------------------------------------------- Slide 1: Title
s = new_slide()
add_text(s, "WHY I BUILT THIS", Inches(0.6), Inches(2.3), Inches(10), Inches(0.4),
          size=14, color=ACCENT, bold=True)
add_text(s, "KnowledgeOS", Inches(0.6), Inches(2.7), Inches(11.5), Inches(1.3),
          size=60, color=INK, bold=True)
add_text(s, "A private research librarian for the videos, PDFs, and 40 open tabs I swore I'd "
             "get back to — growing into a chief of staff for my own knowledge.",
          Inches(0.6), Inches(3.8), Inches(11.8), Inches(1.2), size=21, color=INK_DIM)
add_footer(s, "KnowledgeOS", 1)

# ---------------------------------------------------------------- Slide 2: What is KnowledgeOS
s = new_slide()
add_kicker(s, "Overview")
add_title(s, "What is KnowledgeOS?")
add_card(s, "The honest origin: I accumulate knowledge faster than I can keep it. "
             "KnowledgeOS is my learning assistant — it ingests the mess (videos, PDFs, "
             "articles) into one provenance-preserving knowledge base a local LLM can chat, "
             "take notes, and run reusable “capabilities” over.",
          Inches(0.6), Inches(1.95), Inches(12.1), Inches(1.4), size=16)
add_bullets(s, [
    "Every answer traces back — to a specific source chunk, timestamp, or frame, never the model's memory",
    "Grows from real demand — unmatched requests feed a ranked backlog; new capabilities are drafted, reviewed, and promoted by a human",
    "Runs on one GPU — a local, self-hosted stack, not a cloud subscription",
], Inches(0.6), Inches(3.55), Inches(12.1), Inches(3), size=17, gap=14)
add_footer(s, "KnowledgeOS", 2)

# ---------------------------------------------------------------- Slide 3: Basic Features
s = new_slide()
add_kicker(s, "Basic Features")
add_title(s, "What it does today")
add_bullets(s, [
    "Ingest anything — YouTube (captions/Whisper + visual frames), web articles, PDF/DOCX/PPT, GitHub (in progress)",
    "Study & interact — per-source notes, per-note & library-wide chat, provenance-stamped flashcards (FSRS), live vision Q&A on a frame",
    "Keeps itself honest & grows — stale-note detection, capability proposals with an explicit confirm/deny, capability-gap demand backlog",
], Inches(0.6), Inches(2.05), Inches(12.1), Inches(4.5), size=18, gap=22)
add_footer(s, "Basic Features", 3)

# ---------------------------------------------------------------- Slide 4: Architecture - pipeline
s = new_slide()
add_kicker(s, "Architecture")
add_title(s, "Ingestion → Capabilities → Registry")

nodes = ["Source", "Acquisition", "Transcript +\nvisual pass\n(Qwen3-VL)", "Chunking",
         "Gemma\nenrichment", "CKO write +\nindex"]
n = len(nodes)
box_w, box_h = Inches(1.72), Inches(0.95)
arrow_w = Inches(0.32)
total_w = n * box_w.inches + (n - 1) * arrow_w.inches
start_x = Inches((13.333 - total_w) / 2)
y = Inches(2.15)
x = start_x
for i, label in enumerate(nodes):
    add_node(s, label, x, y, box_w, box_h, size=11.5)
    x = Emu(x + box_w)
    if i < n - 1:
        add_arrow(s, "→", x, y, arrow_w, box_h, size=15)
        x = Emu(x + arrow_w)

add_bullets(s, [
    "Capability = a JSON manifest, never code — staged pipeline: retrieve → llm (Gemma reasons here) → deterministic → render",
    "Capability Registry — sandboxed executor (timeouts, no shell access) + append-only audit trail",
    "Gap loop — Gemma recognizes an unmatched request, goclaw logs it to the demand backlog → drafted → human review → promoted to active",
], Inches(0.6), Inches(3.55), Inches(12.1), Inches(3), size=16.5, gap=16)
add_footer(s, "Architecture", 4)

# ---------------------------------------------------------------- Slide 5: Architecture - roles
s = new_slide()
add_kicker(s, "Architecture")
add_title(s, "Roles: goclaw, Gemma, Qwen3-VL")

col_w = Inches(3.9)
gap = Inches(0.2)
xs = [Inches(0.6), Emu(Inches(0.6) + col_w + gap), Emu(Inches(0.6) + 2 * (col_w + gap))]
y0 = Inches(2.1)
h_head = Inches(0.5)

cards = [
    ("goclaw — the kernel",
     "Agent harness: think-act loop, session memory, tool-calling, and the confirm/deny gate for "
     "capability proposals. When Gemma flags a request with no matching capability, goclaw is what "
     "mechanically logs that gap to the demand backlog. Owns orchestration & safety, not knowledge."),
    ("Gemma-4-E4B — reasoning",
     "Router, synthesizer, and compile-time enricher, served via llama.cpp — and the reasoning "
     "inside every capability's llm stage. Also the one that interprets whether a request matches "
     "an existing capability or is a genuine gap. A 4B model reliably fails at autonomous "
     "retrieval-planning, so retrieval itself stays deterministic, not model-decided."),
    ("Qwen3-VL-4B — the eyes",
     "Vision-language model for frame captions & on-screen text during ingestion, plus live "
     "single-frame Q&A. Replaced SmolVLM2 after an eval: 87.5% less confabulation."),
]
for (title, body), x in zip(cards, xs):
    add_text(s, title, x, y0, col_w, h_head, size=16, color=ACCENT, bold=True)
    add_card(s, body, x, Emu(y0 + h_head + Inches(0.1)), col_w, Inches(3.1), size=14.5)
add_footer(s, "Architecture", 5)

# ---------------------------------------------------------------- Slide 6: Comparison
s = new_slide()
add_kicker(s, "Why KnowledgeOS? · A librarian, not an assistant")
add_title(s, "The frame — and how it compares")

headers = ["", "KnowledgeOS", "Claude Projects", "Claude Code + Obsidian"]
rows = [
    ["Setup", "Self-hosted, technical", "Zero setup, browser only", "Install + wire MCP/plugins"],
    ["Ingestion", "Built-in: video/PDF/web, automatic", "Manual upload only", "Not built-in — user scripts"],
    ["Retrieval", "Purpose-built BM25 + dense fusion", "Automatic RAG past context limit", "No built-in equivalent"],
    ["Capability system", "Manifest + human promotion gate, sandboxed (no shell), full audit trail, auto gap→draft→promote",
     "None — no skill/automation system", "Agent Skills exist (human-authored) — no promotion gate, no sandbox, no audit trail, no auto gap-loop"],
]
add_text(s, "Think of KnowledgeOS as a private research librarian — cataloguing your sources, "
             "citing everything, refusing to speak past the evidence — that grows into a chief of "
             "staff for your knowledge as its capability library fills in.",
          Inches(0.6), Inches(1.75), Inches(12.1), Inches(0.7), size=14, color=INK_DIM,
          italic=True)
col_widths = [Inches(1.7), Inches(3.55), Inches(3.35), Inches(3.5)]
add_table(s, headers, rows, Inches(0.6), Inches(2.55), Inches(12.1), Inches(3.3),
          header_size=13, body_size=12.5, col_widths=col_widths)
add_note(s, "Deliberately not a “personal assistant.” Assistants act; librarians cite. Claude "
             "Projects is the fastest zero-setup Q&A over docs, but has no skill system. Claude "
             "Code + Obsidian has real Agent Skills, but no promotion gate, no sandbox, no audit "
             "trail. KnowledgeOS is the only one with librarian-grade governance built in — and "
             "the substrate a chief-of-staff surface can be safely built on top of.",
          Inches(0.6), Inches(6.10), Inches(12.1), Inches(1.05), size=12.5)
add_footer(s, "Why KnowledgeOS", 6)

# ---------------------------------------------------------------- Slide 7: Future
s = new_slide()
add_kicker(s, "In the Future")
add_title(s, "One substrate, many verticals")

add_bullets(s, [
    "Substrate = basic, shared capabilities (ingest · retrieve · summarize-with-citations · verify-claim). Verticals just add their specific ones.",
    "A vertical can run as its own app — its own UI, data, and login — with KnowledgeOS as the backend it calls.",
], Inches(0.6), Inches(1.72), Inches(12.1), Inches(0.95), size=14, gap=8)

# Left panel — abstract: substrate + verticals building on top
add_text(s, "THE IDEA — ONE SUBSTRATE, MANY VERTICALS", Inches(0.6), Inches(2.74),
          Inches(5.7), Inches(0.3), size=12, color=INK_FAINT, bold=True)
for lbl, x in [("SOC\n+ triage_alert", Inches(0.6)),
               ("Sales / GTM\n+ generate_battlecard", Inches(2.55)),
               ("App-eng\n+ generate_test_plan", Inches(4.5))]:
    add_node(s, lbl, x, Inches(3.18), Inches(1.75), Inches(0.78), size=9.5)
add_node(s, "KnowledgeOS substrate — basic (shared) capabilities\n"
            "ingest · retrieve · summarize-with-citations · verify-claim · extract",
         Inches(0.6), Inches(4.25), Inches(5.65), Inches(1.05), size=10.5)

# Right panel — concrete: vertical as its own instance, KnowledgeOS as backend
add_text(s, "IN PRACTICE — VERTICAL AS ITS OWN INSTANCE", Inches(7.0), Inches(2.74),
          Inches(5.6), Inches(0.3), size=12, color=INK_FAINT, bold=True)
add_node(s, "A vertical = its own app\nown UI · database · auth · analytics",
         Inches(7.0), Inches(3.18), Inches(5.6), Inches(0.9), size=11)
add_text(s, "↓  Capability API", Inches(7.0), Inches(4.16), Inches(5.6), Inches(0.32),
          size=12, color=ACCENT, bold=True, align=PP_ALIGN.CENTER)
add_node(s, "KnowledgeOS\nbackend service — CKO + capabilities",
         Inches(7.0), Inches(4.55), Inches(5.6), Inches(1.0), size=11)

add_note(s, "The substrate stays domain-agnostic — each vertical adds only its specific "
             "capabilities and owns its own experience. Same knowledge brain, different products.",
          Inches(0.6), Inches(6.15), Inches(12.1), Inches(0.6), size=11)
add_footer(s, "In the Future", 7)

# ---------------------------------------------------------------- Slide 8: Demo / Thank you
s = new_slide()
add_kicker(s, "Demo")
add_title(s, "KnowledgeOS in action")
add_bullets(s, [
    "Ingest",
    "Capability-gap loop",
    "Flashcards",
    "Library chat",
], Inches(0.6), Inches(2.1), Inches(6), Inches(3), size=19, gap=16)
add_text(s, "Thank you — Questions?", Inches(0.6), Inches(5.9), Inches(10), Inches(0.7),
          size=24, color=INK, bold=True)
add_footer(s, "Demo", 8)

# ---------------------------------------------------------------- Speaker notes
for i, slide in enumerate(prs.slides, start=1):
    script = NOTES.get(i)
    if not script:
        continue
    n_words = len(script.split())
    secs = n_words / WPM * 60
    tagged = f"{script}\n\n[~{secs:.0f}s at {WPM} wpm, {n_words} words]"
    slide.notes_slide.notes_text_frame.text = tagged
    print(f"slide {i}: {n_words} words, ~{secs:.1f}s")

prs.save("/home/seanai/gemma-openclaw/presentation/KnowledgeOS.pptx")
print("saved, slides:", len(prs.slides.__iter__.__self__._sldIdLst))
