import { type Schemas, send, toError, userHeaders } from "./client";

export type AskEvent =
  | { type: "retrieved"; trace_id: string; sources: Schemas["Hit"][] }
  | { type: "text"; text: string }
  | { type: "completed"; answer: Schemas["Answer"] }
  | { type: "error"; code: string; message: string; trace_id?: string };

/** Take all complete server-sent events out of a buffer. Returns them and the unfinished rest. */
export function takeEvents(buffer: string): [AskEvent[], string] {
  const blocks = buffer.split("\n\n");
  const rest = blocks.pop() ?? "";
  const events = blocks.flatMap((block) => {
    // Not ".+": some characters that JSON may contain, such as U+2028, count as the end of a line there.
    const name = /^event: ([^\n]+)$/m.exec(block)?.[1];
    const payload = /^data: ([^\n]+)/m.exec(block)?.[1];
    return name && payload ? [{ type: name, ...JSON.parse(payload) } as AskEvent] : [];
  });
  return [events, rest];
}

/** Ask a question and yield each event as it arrives. */
export async function* ask(question: string, pipeline: string, signal: AbortSignal): AsyncGenerator<AskEvent> {
  const response = await send("/api/ask/stream", {
    method: "POST",
    headers: { "Content-Type": "application/json", ...userHeaders() },
    body: JSON.stringify({ question, pipeline }),
    signal,
  });
  if (!response.ok || !response.body) throw await toError(response);
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) return;
    const [events, rest] = takeEvents(buffer + value);
    buffer = rest;
    yield* events;
  }
}
