import type { ReactNode } from "react";
import { Loader2, TriangleAlert } from "lucide-react";

/* Reusable job-progress display, extracted from LocalSetupModal.tsx (P0.5-1,
 * NITRO-CKO-BACKLOG.md): that component was the most mature async/streamed-
 * progress UI in the codebase -- phase reporting, percent, error-with-retry
 * -- but had it welded to local-AI-setup's specific copy and modal chrome.
 * This is the same rendering, decoupled from both: no modal overlay of its
 * own (callers that want one, like LocalSetupModal, wrap it), and every
 * label is a prop rather than a hardcoded phase mapping, so a future job
 * (e.g. a CKO ingest job) can reuse it without adopting local-setup's phase
 * vocabulary. */
export function JobProgress({
  icon,
  title,
  subtitle,
  message,
  detail,
  percent,
  error,
  onRetry,
  onCancel,
  retryLabel = "Try again",
  cancelLabel = "Cancel",
}: {
  icon: ReactNode;
  title: string;
  subtitle?: string;
  message: string;
  detail?: string;
  percent?: number | null;
  error?: string | null;
  onRetry?: () => void;
  onCancel?: () => void;
  retryLabel?: string;
  cancelLabel?: string;
}) {
  if (error) {
    return (
      <>
        <div className="flex items-center gap-3">
          <TriangleAlert className="size-6 text-danger-ink" />
          <h2 className="font-display text-xl font-bold">{title}</h2>
        </div>
        <p data-testid="job-progress-error" className="mt-3 text-sm text-ink-dim">{error}</p>
        {(onCancel || onRetry) && (
          <div className="mt-6 flex gap-3">
            {onCancel && (
              <button
                data-testid="job-progress-cancel"
                onClick={onCancel}
                className="flex-1 rounded-xl bg-panel py-3 font-display font-semibold text-ink-dim hover:bg-card-hover"
              >
                {cancelLabel}
              </button>
            )}
            {onRetry && (
              <button
                data-testid="job-progress-retry"
                onClick={onRetry}
                className="flex-1 rounded-xl bg-accent py-3 font-display font-bold text-white hover:bg-accent-hover"
              >
                {retryLabel}
              </button>
            )}
          </div>
        )}
      </>
    );
  }

  return (
    <>
      <div className="flex items-center gap-3">
        <span className="flex size-11 items-center justify-center rounded-2xl bg-accent-softer">
          {icon}
        </span>
        <div>
          <h2 className="font-display text-lg font-bold">{title}</h2>
          {subtitle && <p className="text-xs text-ink-faint">{subtitle}</p>}
        </div>
      </div>

      <div className="mt-6 flex items-center gap-2.5 text-sm text-ink">
        <Loader2 className="size-4 animate-spin text-accent" />
        <span data-testid="job-progress-message">{message}</span>
      </div>
      {detail && <p className="mt-1 pl-6 text-xs text-ink-faint">{detail}</p>}

      {percent != null && (
        <div data-testid="job-progress-bar" className="mt-4 h-1.5 overflow-hidden rounded-full bg-panel">
          <div
            className="h-full rounded-full bg-accent transition-all"
            style={{ width: `${percent}%` }}
          />
        </div>
      )}

      {onCancel && (
        <button
          data-testid="job-progress-cancel"
          onClick={onCancel}
          className="mt-6 w-full rounded-xl bg-panel py-3 font-display font-semibold text-ink-dim hover:bg-card-hover"
        >
          {cancelLabel}
        </button>
      )}
    </>
  );
}
