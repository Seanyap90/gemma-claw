"""Python mirror of noteChat.ts's note-scoped R1 envelope (r1GroundedQuestion,
SYNTHESIS_EXAMPLE, formatPassages, formatRecentHistory, TURN_WINDOW) so the
goclaw arm sends EXACTLY what note chat sends.

Mirrors frontend/src/lib/chat/noteChat.ts as of 2026-10-14 (lines 41, 78-86,
168-175, 276-311). If those change, this file is stale: the strings are
copied, not shared (DD-SPEC ADR-DD9 removes this coupling for the decide
stage; for this eval fixture the copy is deliberate).
"""
import re

TURN_WINDOW = 6

SYNTHESIS_EXAMPLE = (
    'Example: if one retrieved passage says a tool is "for local, single-node '
    'development" and another says a workload "requires multi-node GPU scheduling," '
    'and the user asks whether the tool can run that workload, the right answer is '
    'NOT "the sources don\'t address this." It is something like: "The sources don\'t '
    'state this directly, but based on X (tool is single-node/local-only) and Y '
    '(the workload needs multi-node GPU scheduling), it follows that the tool likely '
    'isn\'t suited for that workload." Connect what the retrieved passages DO say '
    'before concluding they say nothing.')


def format_passages(results):
    return "\n\n".join(f"[source_id: {r['source_id']} | chunk: {r['chunk_index']}]\n{r['text']}"
                       for r in results)


def format_recent_history(turns):
    window = turns[-TURN_WINDOW:]
    if not window:
        return ""
    lines = "\n\n".join(f"{'User' if role == 'user' else 'Assistant'}: {content}"
                        for role, content in window)
    return f"Recent conversation:\n\n{lines}\n\n---\n\n"


WS_RULES = (
    "Ground every factual claim in this source. You MAY synthesize across parts of it, draw reasonable "
    'inferences it supports (mark them as inference, e.g. "the source suggests" / "based on X, it follows '
    'that"), and describe what it DOES cover when it only partially answers the question. You MUST NOT '
    "introduce facts, names, numbers, or recommendations that are not in the source, and MUST NOT fall back "
    "on general world knowledge to fill gaps.")


def compact_stamps(text):
    """One [mm:ss] per chunk: the per-line stamps cost ~40% of the tokens (RS-8)."""
    head, _, body = text.partition("\n\n")
    if not body:
        head, body = "", text
    stamps = re.findall(r"\[\d{1,2}:\d{2}(?::\d{2})?\]", body)
    plain = re.sub(r"\s*\[\d{1,2}:\d{2}(?::\d{2})?\]\s*", " ", body)
    plain = " ".join(plain.split())
    return (f"{stamps[0]} " if stamps else "") + plain


def whole_source_block(source_id, chunks):
    body = "\n\n".join(compact_stamps(c["text"]) for c in chunks)
    return (f'This conversation is about a specific ingested source (source_id: "{source_id}"). '
            "The COMPLETE source follows, in timeline order, including on-screen text. There is nothing "
            f"further to retrieve; do not call any tool.\n\n<source>\n{body}\n</source>\n\n{WS_RULES}\n\n")


def whole_source_question(source_id, question, chunks, history=""):
    """ADR-RS9 order: source block -> recent history -> question, so the prefix is stable."""
    return f"{whole_source_block(source_id, chunks)}{history}Question: {question}"


def grounded_question(source_id, question, passages):
    has = len(passages) > 0
    passage_block = (
        f"The following passages have been pre-fetched to ground your answer:\n\n{format_passages(passages)}"
        if has else
        "The retrieval pre-fetch returned no results for this question. "
        f'Call retrieve.sh scoped to source_id "{source_id}" to retrieve relevant passages before answering.')
    escalation = (
        "If these passages are insufficient or do not address the question, you MAY call "
        f'retrieve.sh or digest.sh, scoped to source_id "{source_id}", for additional evidence. '
        "Try to answer from the passages above before falling back."
        if has else
        "If retrieval fails, or the returned passages contain nothing relevant even after a "
        'reformulated query, say so explicitly rather than guessing. Before concluding "no '
        'information," try at least one alternate phrasing of the retrieval query (broader '
        "terms, related concepts) so vocabulary mismatch doesn't read as absence.")
    return (
        f'This conversation is about a specific ingested source (source_id: "{source_id}"). '
        f"{passage_block}\n\n"
        "Ground every factual claim in the retrieved passages. You MAY synthesize across "
        "multiple retrieved passages, draw reasonable inferences the passages support "
        '(mark them as inference, e.g. "the source suggests" / "based on X, it follows that"), '
        "and describe what the source DOES cover when it only partially answers the question. "
        "You MUST NOT introduce facts, names, numbers, or recommendations that are not in the "
        "retrieved passages, and MUST NOT fall back on general world knowledge to fill gaps.\n\n"
        f"{SYNTHESIS_EXAMPLE}\n\n"
        f"{escalation}\n\n"
        f"Question: {question}")
