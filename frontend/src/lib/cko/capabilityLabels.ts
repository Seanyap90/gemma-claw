export interface CapabilityLabel {
  title: string;
  blurb: string;
  outputHint: string;
}

const LABELS: Record<string, CapabilityLabel> = {
  generate_flashcards: {
    title: "Generate flashcards",
    blurb: "Create spaced-repetition cards from this source",
    outputHint: "flashcard_set",
  },
  generate_notes: {
    title: "Generate notes",
    blurb: "Summarise the key points into study notes",
    outputHint: "note_markdown",
  },
  enrichment_example: {
    title: "Enrich metadata",
    blurb: "Extract structured metadata from this source",
    outputHint: "video_meta",
  },
  synthesize_across_passages: {
    title: "Synthesise an answer across sources",
    blurb: "Build a grounded answer from multiple passages",
    outputHint: "annotated_answer",
  },
  coverage_report: {
    title: "What do my sources not cover?",
    blurb: "Find gaps between a question and available evidence",
    outputHint: "coverage_report",
  },
  decompose_and_answer: {
    title: "Break a hard question into parts",
    blurb: "Decompose, answer each sub-question, then merge",
    outputHint: "decomposed_answer",
  },
  claim_verify: {
    title: "Verify claims in an answer",
    blurb: "Check whether each claim is grounded in evidence",
    outputHint: "annotated_answer",
  },
};

export function capabilityLabel(name: string): CapabilityLabel {
  if (LABELS[name]) return LABELS[name];
  return {
    title: name.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase()),
    blurb: "",
    outputHint: "",
  };
}
