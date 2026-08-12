/* Bounded-concurrency fan-out. Extracted from backfill.ts (P3-3f) when P3-4's
   bulk regeneration queue needed the identical primitive -- launching every
   item in a batch via Promise.all at once means dozens of simultaneous LLM/
   digest calls; this caps how many run at a time instead. */
export async function runPooled<T>(
  items: T[],
  limit: number,
  worker: (item: T) => Promise<void>,
): Promise<void> {
  let next = 0;
  async function runNext(): Promise<void> {
    while (next < items.length) {
      const item = items[next++];
      await worker(item);
    }
  }
  await Promise.all(Array.from({ length: Math.min(limit, items.length) }, runNext));
}
