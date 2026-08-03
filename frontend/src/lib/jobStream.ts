/* Generic SSE-over-fetch consumer, extracted from localSetup.ts's
 * runLocalSetup (P0.5-1, NITRO-CKO-BACKLOG.md): local AI provisioning was the
 * only place this app streamed job progress, but the framing -- newline-
 * delimited `data: {...}` events over a plain fetch body, not EventSource, so
 * it works under the app's strict same-origin setup -- has nothing specific
 * to that job. Any future job progress endpoint (e.g. a CKO ingest job) can
 * reuse this instead of re-deriving the same parsing loop.
 *
 * Generic over the event type so each job keeps its own phase vocabulary;
 * this file only knows how to split the stream into JSON objects.
 */

/* Resolves true if the stream reached its `isTerminal` event, false if the
   body ended without one -- the caller decides what "unexpected end" means
   for its own job (an error, or just "server closed the connection"). */
export async function consumeEventStream<E>(
  url: string,
  isTerminal: (e: E) => boolean,
  onEvent: (e: E) => void,
  signal?: AbortSignal,
): Promise<boolean> {
  const res = await fetch(url, { signal });
  if (!res.ok || !res.body) throw new Error(`Stream unavailable (${res.status}).`);

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let sawTerminal = false;

  outer: for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let sep: number;
    while ((sep = buffer.indexOf("\n\n")) !== -1) {
      const chunk = buffer.slice(0, sep);
      buffer = buffer.slice(sep + 2);
      const line = chunk.split("\n").find((l) => l.startsWith("data:"));
      if (!line) continue;
      let event: E;
      try {
        event = JSON.parse(line.slice(5).trim());
      } catch {
        continue;
      }
      onEvent(event);
      // Stop reading as soon as the job reports it's over -- matching
      // runLocalSetup's original behavior of throwing immediately on an
      // "error" phase rather than draining the rest of the connection.
      if (isTerminal(event)) {
        sawTerminal = true;
        reader.cancel().catch(() => {});
        break outer;
      }
    }
  }
  return sawTerminal;
}
