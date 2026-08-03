import { useEffect, useRef, useState } from "react";
import { Cpu } from "lucide-react";
import { runLocalSetup, type LocalSetupEvent } from "../lib/localSetup";
import { JobProgress } from "./JobProgress";

/* Progress UI for provisioning the local engine. Runs the setup stream once on
   mount; calls onDone when the local AI is ready, or surfaces an error with a
   retry. Shown only after the user has chosen the local engine. */
export default function LocalSetupModal({
  onDone,
  onCancel,
}: {
  onDone: () => void;
  onCancel: () => void;
}) {
  const [message, setMessage] = useState("Preparing your local AI…");
  const [detail, setDetail] = useState<string>("");
  const [percent, setPercent] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  const started = useRef(false);

  useEffect(() => {
    started.current = false;
    setError(null);
    const controller = new AbortController();
    if (started.current) return;
    started.current = true;

    const label = (e: LocalSetupEvent): string => {
      switch (e.phase) {
        case "installing":
          return "Setting up the local AI runtime…";
        case "starting":
          return "Starting the local AI runtime…";
        case "pulling":
          return e.model ? `Downloading model ${e.model}…` : "Downloading models…";
        case "ready":
        case "done":
          return "Local AI is ready.";
        default:
          return e.message || "Working…";
      }
    };

    runLocalSetup((e) => {
      setMessage(label(e));
      setPercent(typeof e.percent === "number" ? e.percent : null);
      setDetail(e.model && e.message && e.message !== e.model ? `${e.model} · ${e.message}` : "");
    }, controller.signal)
      .then(onDone)
      .catch((err) => {
        if (controller.signal.aborted) return;
        setError(err instanceof Error ? err.message : "Local setup failed.");
      });

    return () => controller.abort();
  }, [attempt, onDone]);

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40">
      <div className="w-[460px] max-w-[90vw] rounded-modal bg-card p-8 shadow-modal">
        <JobProgress
          icon={<Cpu className="size-6 text-accent" />}
          title={error ? "Couldn't set up local AI" : "Setting up local AI"}
          subtitle="One-time download. Nothing to install by hand."
          message={message}
          detail={detail}
          percent={percent}
          error={error}
          onCancel={onCancel}
          onRetry={() => setAttempt((a) => a + 1)}
          cancelLabel="Use a cloud key instead"
        />
        {!error && (
          <p className="mt-5 text-xs text-ink-faint">
            This can take a few minutes on the first run while the model downloads.
          </p>
        )}
      </div>
    </div>
  );
}
