/** A duration in the unit a person would use. */
export function duration(ms: number | null | undefined): string {
  if (ms == null) return "–";
  if (ms === 0) return "0";
  if (ms < 1) return "<1 ms";
  if (ms < 1000) return `${Math.round(ms)} ms`;
  if (ms < 59_950) return `${(ms / 1000).toFixed(1)} s`;
  const seconds = Math.round(ms / 1000);
  return `${Math.floor(seconds / 60)} min ${seconds % 60} s`;
}

export const percent = (share: number | null | undefined) => (share == null ? "–" : `${Math.round(share * 100)}%`);

export const count = (value: number) => value.toLocaleString("en-GB");

export const gigabytes = (bytes: number) => `${(bytes / 1e9).toFixed(1)} GB`;

export function when(iso: string): string {
  return new Date(iso).toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
}

/** "missing_refusal" to "missing refusal", "judge.correctness" to "correctness (judge)". */
export function label(code: string): string {
  const [library, name] = code.includes(".") ? code.split(".", 2) : [null, code];
  const text = (name ?? code).replaceAll("_", " ");
  return library ? `${text} (${library})` : text;
}

export type Piece = { text: string; source?: number };

/** Split an answer into plain text and references such as [2], so that references can become buttons. */
export function pieces(answer: string): Piece[] {
  return answer.split(/(\[\d+(?:\s*,\s*\d+)*\])/).flatMap((part) => {
    if (!/^\[[\d\s,]+\]$/.test(part)) return part ? [{ text: part }] : [];
    return part.slice(1, -1).split(",").map((number) => ({ text: number.trim(), source: Number(number) }));
  });
}
