/** The online demo has no server. This takes its place and answers every request from a recording of the real API. */
import { fileOf, type Index, requestName } from "../../demo/format";
import type { Schemas } from "./client";

let index: Promise<Index> | undefined;
const bodies = new Map<string, Promise<string>>();

async function load(file: string): Promise<string> {
  const response = await fetch(`/demo/${file}`);
  if (!response.ok) throw new TypeError(`the recording lacks ${file}`);
  return response.text();
}

/** Load once. A failure is forgotten, so that the next try can succeed. */
function body(file: string): Promise<string> {
  const known = bodies.get(file);
  if (known) return known;
  const loading = load(file);
  bodies.set(file, loading);
  loading.catch(() => bodies.delete(file));
  return loading;
}

function contents(): Promise<Index> {
  index ??= load("index.json").then((text) => JSON.parse(text) as Index);
  index.catch(() => { index = undefined; });
  return index;
}

export async function replay(input: RequestInfo | URL, init?: RequestInit): Promise<Response> {
  const request = new Request(input, init);
  const { default_user, requests, responses } = await contents();
  const user = request.headers.get("X-Lab-User") || default_user;
  const sent = request.headers.get("Content-Type")?.includes("json") ? await request.text() : undefined;
  const name = requestName(request.method, request.url, sent);
  const position = requests[name]?.[user] ?? requests[name]?.[""];
  if (position === undefined) return refuse(name, user, requests);
  const [status, type] = responses[position]!;
  const text = await body(fileOf(position, type));
  if (name.startsWith("POST /api/ask/stream ")) return streamed(JSON.parse(text) as Schemas["Answer"], request.signal);
  return new Response(text, { status, headers: { "Content-Type": type } });
}

/** When everything was recorded, and the questions that can be asked as this user. */
export async function recordingFor(user: string) {
  const { recorded_at, default_user, requests } = await contents();
  const asked = Object.entries(requests).flatMap(([name, users]) =>
    name.startsWith("POST /api/ask/stream ") && (user || default_user) in users ? [questionIn(name)!] : []);
  return { recorded_at, questions: [...new Set(asked)] };
}

const questionIn = (name: string): string | undefined => {
  const start = name.indexOf(" {");
  return start < 0 ? undefined : (JSON.parse(name.slice(start + 1)) as { question?: string }).question;
};

/** Say why there is no recorded answer, and what to do instead. */
function refuse(name: string, user: string, requests: Index["requests"]): Response {
  const [method, path] = name.split(" ", 2) as [string, string];
  const question = questionIn(name);
  if (method === "GET") return problem(404, "not_recorded", "This is not part of the online demo.");
  if (!["/api/ask/stream", "/api/retrieve", "/api/routing/explain", "/api/guardrails/check", "/api/judge/decide", "/api/judge/prefer"].includes(path)) {
    return problem(403, "only_a_recording", "Nothing can be changed or measured in the online demo. Install the project to do that on your own computer.");
  }
  const others = Object.keys(requests[name] ?? {});
  if (others.length) return problem(404, "not_recorded", `This question was recorded for ${others.join(" and ")}, not for ${user}. Choose another user in the top right corner.`);
  const sameQuestion = Object.entries(requests).filter(([other, users]) => question && other.startsWith(`POST ${path} `) && user in users && questionIn(other) === question);
  if (sameQuestion.length) {
    const pipelines = sameQuestion.map(([other]) => (JSON.parse(other.slice(other.indexOf(" {") + 1)) as { pipeline: string }).pipeline);
    return problem(404, "not_recorded", `The answers to this question were recorded with these pipelines: ${pipelines.sort().join(", ")}.`);
  }
  return problem(404, "not_recorded", path.startsWith("/api/guardrails") || path.startsWith("/api/judge")
    ? "The online demo only knows the result for the text that was filled in. Install the project to try your own."
    : "No model is running behind the online demo, so it only knows the recorded questions. Choose one from the list, or install the project to ask your own.");
}

const problem = (status: number, code: string, message: string) => Response.json({ error: { code, message } }, { status });

/** Replays an answer word by word, much faster than the model wrote it. The times shown with it are the measured ones. */
function streamed(answer: Schemas["Answer"], signal: AbortSignal): Response {
  const events: [string, object][] = [
    ["retrieved", { trace_id: answer.trace_id, sources: answer.sources }],
    ...(answer.text.match(/\s*\S+/g) ?? []).map((text): [string, object] => ["text", { text }]),
    ["completed", { answer }],
  ];
  const encoder = new TextEncoder();
  const stream = new ReadableStream<Uint8Array>({
    async start(controller) {
      for (const [name, data] of events) {
        if (signal.aborted) return controller.error(signal.reason);
        controller.enqueue(encoder.encode(`event: ${name}\ndata: ${JSON.stringify(data)}\n\n`));
        await new Promise((resolve) => setTimeout(resolve, 15));
      }
      controller.close();
    },
  });
  return new Response(stream, { headers: { "Content-Type": "text/event-stream" } });
}
