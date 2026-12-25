import { readFileSync } from "node:fs";
import { brotliDecompressSync } from "node:zlib";
import { describe, expect, it, vi } from "vitest";
import { type Recording, requestName } from "../../demo/format";
import { GUARDRAILS, JUDGE, QUESTION } from "../lib/examples";
import type { Schemas } from "./client";

const packed = readFileSync(new URL("../../demo/recording.json.br", import.meta.url));
const { bodies, ...index } = JSON.parse(brotliDecompressSync(packed).toString()) as Recording;

vi.stubGlobal("window", { location: { origin: "http://lab" } });
vi.stubGlobal("sessionStorage", { getItem: () => null });
// The files that `npm run build:demo` writes.
vi.stubGlobal("fetch", async (path: string) => {
  const file = path.replace("/demo/", "");
  return new Response(file === "index.json" ? JSON.stringify(index) : bodies[Number.parseInt(file, 10)]);
});
const { recordingFor, replay } = await import("./demo");
const { takeEvents } = await import("./stream");

const request = (method: string, path: string, body?: object, user = "") =>
  replay(`http://lab${path}`, {
    method, ...(body && { body: JSON.stringify(body) }), headers: { "Content-Type": "application/json", ...(user && { "X-Lab-User": user }) },
  });

const refusal = async (response: Promise<Response>) => ((await (await response).json()) as { error: { code: string; message: string } }).error;

describe("requestName", () => {
  it("does not depend on the order of parameters and fields", () => {
    expect(requestName("GET", "/api/runs?limit=5&kind=quality")).toBe(requestName("GET", "http://lab/api/runs?kind=quality&limit=5"));
    expect(requestName("POST", "/api/retrieve", '{"pipeline":"light","question":" Why? "}'))
      .toBe(requestName("POST", "/api/retrieve", '{"question":"Why?","pipeline":"light"}'));
  });
});

describe("the online demo", () => {
  it("has a response to everything that is filled in when a page opens", async () => {
    const [{ first, second, question, reference }, checks] = [JUDGE, GUARDRAILS];
    const responses = await Promise.all([
      ...["/api/health", "/api/users", "/api/pipelines", "/api/documents", "/api/job", "/api/runs?limit=100", "/api/metrics?hours=24"].map((path) => request("GET", path)),
      ...["everyday", "light"].map((pipeline) => request("POST", "/api/ask/stream", { question: QUESTION, pipeline })),
      request("POST", "/api/retrieve", { question: QUESTION, pipeline: "everyday" }),
      request("POST", "/api/guardrails/check", { policy: "strict", stage: "answer", text: checks.answer, sources: checks.sources }),
      request("POST", "/api/judge/decide", { question, answer: first, reference, criterion: "correctness" }),
      request("POST", "/api/judge/prefer", { question, first, second, reference }),
    ]);
    expect(responses.map((response) => response.status)).toEqual(responses.map(() => 200));
  });

  it("writes an answer piece by piece without changing it", async () => {
    const response = await request("POST", "/api/ask/stream", { question: QUESTION, pipeline: "light" });
    const [events, rest] = takeEvents(await response.text());
    const answer = events.flatMap((event) => (event.type === "completed" ? [event.answer] : []))[0]!;
    expect(rest).toBe("");
    expect(events[0]).toMatchObject({ type: "retrieved", trace_id: answer.trace_id });
    expect(events.flatMap((event) => (event.type === "text" ? [event.text] : [])).join("").trim()).toBe(answer.text.trim());
  });

  it("shows every user only what the server showed them", async () => {
    const documents = async (user: string) => ((await (await request("GET", "/api/documents", undefined, user)).json()) as Schemas["Document"][]).map(({ id }) => id);
    expect(await documents("mallory")).not.toEqual(await documents("alice"));
    expect((await request("GET", "/api/runs?limit=100", undefined, "mallory")).status).toBe(403);
    expect((await recordingFor("mallory")).questions).not.toEqual((await recordingFor("alice")).questions);
  });

  it("explains what it cannot do", async () => {
    const question = (await recordingFor("bruno")).questions[0]!;
    expect((await refusal(request("POST", "/api/ask/stream", { question, pipeline: "light" }, "mallory"))).message).toContain("recorded for bruno");
    expect((await refusal(request("POST", "/api/ask/stream", { question: QUESTION, pipeline: "lexical" }))).message).toContain("everyday, guarded");
    expect((await refusal(request("POST", "/api/ask/stream", { question: "What is new?", pipeline: "light" }))).message).toContain("Choose one from the list");
    expect((await refusal(request("DELETE", "/api/documents/doc_1"))).code).toBe("only_a_recording");
    expect((await refusal(request("GET", "/api/runs/run_unknown"))).code).toBe("not_recorded");
  });
});
