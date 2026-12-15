/* A structured `source` field ("Q9fHJLSyd7Q/chunk: 31") shown as the same readable chip as an inline citation.
   If it cannot be read as a reference, or its details have not loaded, the original text is shown. */
import { useMemo, type MouseEvent } from "react";
import { useInRouterContext, useNavigate } from "react-router-dom";
import { applyCitations, parseSourceField } from "../../lib/citations/format";
import { renderRichInline } from "../../lib/markdown";
import { useCitePrefs } from "./CitedMarkdown";
import { useCiteInfo } from "./useCiteInfo";

export default function CitedSource({ source }: { source: string }) {
  const prefs = useCitePrefs();
  const inRouter = useInRouterContext();
  const navigate = inRouter ? useNavigate() : null; // eslint-disable-line react-hooks/rules-of-hooks
  const ref = useMemo(() => (prefs.enabled ? parseSourceField(source) : null), [source, prefs.enabled]);
  const refs = useMemo(() => (ref ? [ref] : []), [ref]);
  const info = useCiteInfo(refs);
  const html = useMemo(() => {
    if (!ref) return null;
    const cited = applyCitations(`[source_id: ${ref.sourceId}${ref.chunks.length ? ` | chunk: ${ref.chunks.join(", ")}` : ""}]`, info, prefs.style);
    return cited.sources.length ? renderRichInline(cited.md) : null;
  }, [ref, info, prefs.style]);

  if (!html) return <span className="text-ink-faint">({source})</span>;
  const onClick = (e: MouseEvent) => {
    const a = (e.target as HTMLElement).closest?.("a.cite-link") as HTMLAnchorElement | null;
    if (!a || !navigate || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey) return;
    e.preventDefault();
    navigate(a.getAttribute("href") ?? "/");
  };
  return <span onClick={onClick} dangerouslySetInnerHTML={{ __html: html }} />;
}
