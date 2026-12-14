import { ExternalLink } from "lucide-react";
import { Link } from "react-router-dom";
import type { TriageFamilies, TriageRow } from "./types";

const proofLabel = (p: TriageRow["proves_it"][number]) =>
  p.kind === "absent" ? `absent: ${p.text} (in ${p.within})` : (p.text ?? p.pattern ?? `${p.key} = ${p.equals}`);

const mmss = (t: number) => `${Math.floor(t / 60)}:${String(Math.floor(t % 60)).padStart(2, "0")}`;

/* Course link: the note for that source if the library has one (the note view has no seek parameter,
   so the time is shown in the label). `noteBySource` maps source_id -> note id. */
function CourseLinks({ row, noteBySource }: { row: TriageRow; noteBySource: Record<string, string> }) {
  const firstPerSource = new Map<string, TriageRow["sources"][number]>();
  for (const s of row.sources) if (s.source_id !== "authored" && !firstPerSource.has(s.source_id)) firstPerSource.set(s.source_id, s);
  return (
    <>
      {[...firstPerSource.values()].map((s) => {
          const note = noteBySource[s.source_id];
          return note ? (
            <Link key={s.source_id} to={`/notes/${note}/editor`} className="text-accent underline">
              course ↗ ({mmss(s.t_sec)})
            </Link>
          ) : (
            <span key={s.source_id} className="text-ink-muted">course {mmss(s.t_sec)} (no note yet)</span>
          );
      })}
    </>
  );
}

function DocsLinks({ row }: { row: TriageRow }) {
  if (row.docs === "none-known") return <span className="text-ink-muted">no docs page known</span>;
  const docs = Array.isArray(row.docs) ? row.docs.filter((d) => /^https?:\/\//i.test(d.url)) : [];
  if (docs.length === 0) return <span className="text-ink-muted">no docs page known</span>;
  return (
    <>
      {docs.map((d, i) => (
        <a key={`${i}-${d.url}`} href={d.url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 text-accent underline">
          {d.title} <ExternalLink size={12} aria-hidden /> <span className="text-ink-muted">v{d.version}</span>
        </a>
      ))}
    </>
  );
}

export default function MapTab({ data, noteBySource }: { data: TriageFamilies; noteBySource: Record<string, string> }) {
  if (!Array.isArray(data.families) || data.families.length === 0)
    return <p className="text-ink-muted">This pack has no active rows yet. Add some in the Pack tab.</p>;
  const layers = [...new Set(data.families.map((f) => f.layer))];
  return (
    <div className="flex flex-col gap-6">
      {layers.map((layer) => (
        <section key={layer} aria-label={layer}>
          <h2 className="mb-2 text-sm font-semibold uppercase tracking-wide text-ink-muted">{layer}</h2>
          <div className="flex flex-col gap-4">
            {data.families
              .filter((f) => f.layer === layer)
              .map((f) => (
                <article key={f.family} className="rounded-lg border border-line p-4">
                  <h3 className="font-semibold">{f.symptom}</h3>
                  {f.first_command?.length > 0 && (
                    <p className="mt-1 text-sm">
                      First command: <code>{f.first_command[0]}</code>
                    </p>
                  )}
                  <ol className="mt-3 flex flex-col gap-3">
                    {f.rows.map((r) => (
                      <li key={r.id} className="text-sm">
                        <div>
                          <span className="font-medium">{r.rank}. {r.cause}</span>
                        </div>
                        <div className="text-ink-muted">
                          Proving line: <code>{r.proves_it.map(proofLabel).join(" + ")}</code>
                        </div>
                        <div>Check: <code>{r.next_command?.[0]}</code> · Fix: {r.fix}</div>
                        {r.confused_with && r.confused_with.length > 0 && (
                          <div className="text-ink-muted">
                            Confused with: {r.confused_with.map((c) => `${c.row} (${c.differs})`).join("; ")}
                          </div>
                        )}
                        <div className="mt-1 flex flex-wrap gap-3">
                          <DocsLinks row={r} />
                          <CourseLinks row={r} noteBySource={noteBySource} />
                        </div>
                      </li>
                    ))}
                  </ol>
                </article>
              ))}
          </div>
        </section>
      ))}
    </div>
  );
}
