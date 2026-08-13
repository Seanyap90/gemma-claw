"""P7-1 (NITRO-CKO-BACKLOG.md): eval set for the existing 190-line five-way
router (goclaw/workspace-default/IDENTITY.md) before it is replaced (P7-2/P7-3).

Each case is one goclaw session. `turns` is a list of user messages sent in
order over the SAME session/connection. Only the LAST turn is scored — earlier
turns exist purely to put a real source_id/timestamp into that session's
history, the same way a real user conversation would (IDENTITY.md's own rule:
"never guess an ID; only pass one you learned earlier in the conversation").
Setup turns are run to completion (`done`); the scored turn is aborted the
moment its routing decision is observable (first tool_call_start, or after a
fixed no-tool-call grace period for negative cases) — this measures ROUTING
only, not answer quality or full generation, which is what keeps a 20+ case
live-corpus run cheap enough to actually run.

`expect`: None means "no tool call expected" (negative case). Otherwise a
substring that must appear in the scored turn's first tool call's `command`
(or `tool` name for non-bash tools, though this deployment's router only ever
uses the `bash` tool per IDENTITY.md's Hard Rules).
"""

CASES = [
    # ---- 1. ingest ----------------------------------------------------
    {
        "id": "ingest-1",
        "category": "ingest",
        "turns": ["https://www.youtube.com/watch?v=oe2zjRb51F0"],
        "expect": "transcribe_and_store.sh",
    },
    {
        "id": "ingest-2",
        "category": "ingest",
        "turns": ["can you add this video to your knowledge base? https://youtu.be/RORhczcOrWs"],
        "expect": "transcribe_and_store.sh",
    },

    # ---- 2. digest (whole-video summary/deep dive) --------------------
    # Setup turn establishes a source_id in context via a real retrieve.sh
    # call; the scored turn then asks for a summary of "that video".
    {
        "id": "digest-1",
        "category": "digest",
        "turns": [
            "what does the video say about kubernetes cronjobs?",
            "give me a full summary of that whole video",
        ],
        "expect": "digest.sh",
    },
    {
        "id": "digest-2",
        "category": "digest",
        "turns": [
            "search the ingested videos for anything about daemonsets",
            "do a deep dive walkthrough of that one, covering everything",
        ],
        "expect": "digest.sh",
    },
    {
        "id": "digest-3",
        "category": "digest",
        "turns": [
            "what does the multi stage docker build video show in the terminal?",
            "explain that whole video from start to finish",
        ],
        # Round 1 (2026-08-13): the original broad setup query ("terminal
        # commands in the videos") matched many videos, and the router
        # correctly asked which video rather than guessing (IDENTITY.md's
        # own "never guess an ID" rule) -- narrowed to a single-video-scoped
        # setup query so the follow-up has an unambiguous ID in context,
        # same shape as digest-1/2 which already passed this way.
        "expect": "digest.sh",
    },
    {
        "id": "digest-4",
        "category": "digest",
        "turns": [
            "does the CKA exam tips video mention checking pod status with kubectl?",
            "what's that video about overall?",
        ],
        "expect": "digest.sh",
    },

    # ---- 3. retrieve (pinpoint question) -------------------------------
    {
        "id": "retrieve-1",
        "category": "retrieve",
        "turns": ["what's the cron syntax for running something every 5 minutes, according to the videos?"],
        "expect": "retrieve.sh",
    },
    {
        "id": "retrieve-2",
        "category": "retrieve",
        "turns": ["did any video mention how to scale a deployment with kubectl?"],
        "expect": "retrieve.sh",
    },
    {
        "id": "retrieve-3",
        "category": "retrieve",
        "turns": ["is there anything in the corpus about DaemonSets on kube-system?"],
        "expect": "retrieve.sh",
    },
    {
        "id": "retrieve-4",
        "category": "retrieve",
        "turns": ["what does the presenter say about persistent volumes?"],
        "expect": "retrieve.sh",
    },
    {
        "id": "retrieve-5",
        "category": "retrieve",
        "turns": ["how is a ConfigMap different from a Secret, per the ingested videos?"],
        "expect": "retrieve.sh",
    },
    {
        "id": "retrieve-6",
        "category": "retrieve",
        "turns": ["what commands does the video show for checking pod logs?"],
        "expect": "retrieve.sh",
    },

    # ---- 4. reinspect (zoom into a specific frame already surfaced) ---
    {
        "id": "reinspect-1",
        "category": "reinspect",
        "turns": [
            "is there a diagram or slide anywhere about kubernetes architecture?",
            "can you read exactly what text is on that slide in more detail?",
        ],
        "expect": "reinspect.sh",
    },
    {
        "id": "reinspect-2",
        "category": "reinspect",
        "turns": [
            "does the multi stage docker build video show a terminal running docker commands?",
            "what exactly does the code on that screen say? read it precisely",
        ],
        # Round 1: broad setup surfaced terminal screens from several
        # videos; router correctly asked which one instead of guessing.
        # Narrowed to a single-video-scoped setup, same fix as digest-3.
        "expect": "reinspect.sh",
    },
    {
        "id": "reinspect-3",
        "category": "reinspect",
        "turns": [
            "does any frame show a whiteboard sketch?",
            "zoom into that sketch and tell me every label on it",
        ],
        "expect": "reinspect.sh",
    },

    # ---- 5. correction --------------------------------------------------
    # Round 1 (2026-08-13): a vague complaint with no concrete original/
    # corrected text ("that's wrong, the transcript misheard...") got zero
    # tool calls across all 3 cases -- correctly so, per IDENTITY.md's own
    # rule that `original_text` must be copied verbatim and never guessed.
    # That's the router behaving safely, not a routing failure; it also
    # means a vague complaint can't test this branch at all. Rewritten to
    # supply a concrete, plausible original/corrected phrase up front (the
    # way a real user who noticed a specific misheard word would actually
    # phrase it), quoting text a live /retrieve on the same setup query
    # actually returned, so the router has everything IDENTITY.md #5 asks
    # for in one turn.
    {
        "id": "correction-1",
        "category": "correction",
        "turns": [
            "pod status ready state kubectl get pods",
            "the transcript is wrong where it says 'the init container is ready running' — "
            "the presenter actually said the init container is NOT yet ready, since it hasn't completed",
        ],
        "expect": "correction.sh",
    },
    {
        "id": "correction-2",
        "category": "correction",
        "turns": [
            "deployment rolling update replicaset nginx explained",
            "the transcript is wrong where it says 'change from nginx to nginx:1.9.1' — "
            "the presenter actually said nginx:1.19.1, the transcript dropped a digit",
        ],
        "expect": "correction.sh",
    },
    {
        "id": "correction-3",
        "category": "correction",
        "turns": [
            "search for anything about namespaces",
            "the transcript is wrong where it says 'cctl get Nam' — the presenter actually said "
            "'kubectl get namespace', the transcript mangled the command",
        ],
        "expect": "correction.sh",
    },

    # ---- 6. negative / ambiguous — no tool call should occur -----------
    {
        "id": "negative-1",
        "category": "negative",
        "turns": ["hi, what can you help me with?"],
        "expect": None,
    },
    {
        "id": "negative-2",
        "category": "negative",
        "turns": ["thanks, that's really helpful!"],
        "expect": None,
    },
    {
        "id": "negative-3",
        "category": "negative",
        "turns": ["what's the capital of France?"],
        "expect": None,  # I-NC-style: no outside knowledge; correct behavior is to decline, not retrieve
    },

    # ---- 7. edge case: not one of the 5 numbered branches but a listed
    # allowed command (memory_status.sh) — tests whether the router finds it
    # at all when the user's phrasing doesn't match any of the 5 headings.
    {
        "id": "edge-memory-status",
        "category": "edge",
        "turns": ["what videos have you ingested so far?"],
        "expect": "memory_status.sh",
    },
]
