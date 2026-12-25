/**
 * node demo/record.ts [address of `lab serve`] [further addresses, for the steps of the answers in the test runs]
 *
 * Asks a running lab everything that the pages can ask and saves the answers for the online demo, which has no server.
 * Nothing is made up: every response is what the API really answered. The answers in the playground are those of the
 * latest test run of each pipeline, because `lab serve` would need a language model and an hour to write them again.
 */
import { writeFileSync } from "node:fs";
import { brotliCompressSync, constants } from "node:zlib";
import type { Schemas } from "../src/api/client.ts";
import { GUARDRAILS, JUDGE } from "../src/lib/examples.ts";
import { type Recording, requestName } from "./format.ts";

const [lab = "http://127.0.0.1:8000", ...workspaces] = process.argv.slice(2);
const requests: Recording["requests"] = {};
const responses: Recording["responses"] = [];
const bodies: string[] = [];
const positions = new Map<string, number>();

function keep(user: string, name: string, status: number, type: string, body: string) {
  const response = `${status} ${type} ${body}`;
  if (!positions.has(response)) {
    positions.set(response, bodies.length);
    responses.push([status, type]);
    bodies.push(body);
  }
  (requests[name] ??= {})[user] = positions.get(response)!;
}

async function send(user: string, method: string, path: string, body?: object, server = lab) {
  const headers = { "X-Lab-User": user, ...(body && { "Content-Type": "application/json" }) };
  const response = await fetch(server + path, { method, headers, body: body && JSON.stringify(body) });
  const text = await response.text();
  if (response.status >= 500) throw new Error(`${method} ${path} as ${user}: ${response.status} ${text}`);
  return { status: response.status, type: response.headers.get("content-type") ?? "", text };
}

/** Ask, keep the answer, and return its content if the request was allowed. */
async function record<T>(user: string, method: string, path: string, body?: object): Promise<T | null> {
  const { status, type, text } = await send(user, method, path, body);
  keep(user, requestName(method, path, body && JSON.stringify(body)), status, type, text);
  return status < 300 && type.includes("json") ? (JSON.parse(text) as T) : null;
}

const get = <T>(user: string, path: string) => record<T>(user, "GET", path);

/** Test runs keep the steps of their answers in a database of their own, so another `lab serve` may have them. */
async function stepsOf(user: string, trace: string) {
  for (const server of [lab, ...workspaces]) {
    const response = await send(user, "GET", `/api/traces/${trace}`, undefined, server);
    if (response.status === 200) return response;
  }
  return null;
}

async function each<T>(items: readonly T[], work: (item: T) => Promise<unknown>) {
  for (let start = 0; start < items.length; start += 8) await Promise.all(items.slice(start, start + 8).map(work));
}

const { text } = await send("", "GET", "/api/users");
const users = JSON.parse(text) as Schemas["User"][];
const operator = users.find((user) => user.is_default)!.id;
const pipelines = (await get<Schemas["PipelineConfig"][]>(operator, "/api/pipelines"))!.map((pipeline) => pipeline.name);
const runs = (await get<Schemas["RunView"][]>(operator, "/api/runs?limit=100"))!.filter((run) => run.status === "finished");
const latest = (kind: string, pipeline: string) => runs.find((run) => run.kind === kind && run.pipeline === pipeline && run.details.complete !== false);

for (const { id: user } of users) {
  await each([
    "/api/users", "/api/health", "/api/pipelines", "/api/job", "/api/guardrails", "/api/judge", "/api/benchmarks", "/api/cache/experiment",
    "/api/datasets", "/api/security/attacks", "/api/security/history", "/api/runs?limit=100",
    ...["quality", "retrieval", "security", "benchmark"].map((kind) => `/api/runs?kind=${kind}&limit=100`),
    ...[24, 168, 720].map((hours) => `/api/metrics?hours=${hours}`),
  ], (path) => get(user, path));
  const documents = (await get<Schemas["Document"][]>(user, "/api/documents")) ?? [];
  await each(documents.flatMap(({ id }) => pipelines.map((name) => `/api/documents/${id}/chunks?pipeline=${name}`)), (path) => get(user, path));
  const traces = (await get<Schemas["TraceSummary"][]>(user, "/api/traces?limit=50")) ?? [];
  await each(traces, ({ id }) => get(user, `/api/traces/${id}`));
}

const { policies } = (await get<Schemas["RoutingView"]>(operator, "/api/routing?policy=by_weakness"))!;
await each(users.flatMap(({ id }) => Object.keys(policies).map((policy) => [id, policy])), ([user, policy]) => get(user!, `/api/routing?policy=${policy}`));
await each(["golden", ...(await get<{ name: string }[]>(operator, "/api/datasets"))!.map((set) => set.name)], async (name) => {
  await get(operator, `/api/datasets/${name}`);
  await get(operator, `/api/datasets/${name}/export`);
});
await each(runs.filter((run) => run.kind !== "benchmark"), async ({ id }) => {
  await get(operator, `/api/runs/${id}`);
  await get(operator, `/api/runs/${id}/report`);
  await get(operator, `/api/runs/${id}/agreement`);
});
await each(pipelines.filter((name) => latest("security", name)), (name) => get(operator, `/api/security/alarms/${name}`));
const comparable = runs.filter((run) => run.kind === "quality" || run.kind === "retrieval").sort((a, b) => Date.parse(a.created_at) - Date.parse(b.created_at));
await each(comparable.flatMap((before, position) => comparable.slice(position + 1).map((after) => [before.id, after.id])), ([before, after]) =>
  get(operator, `/api/comparison?before=${before}&after=${after}`));

// What can be tried without a language model.
for (const policy of Object.keys((await get<object>(operator, "/api/guardrails"))!)) {
  for (const stage of ["question", "answer"] as const) {
    const body = { policy, stage, text: GUARDRAILS[stage], sources: stage === "answer" ? GUARDRAILS.sources : "" };
    await each(users, ({ id }) => record(id, "POST", "/api/guardrails/check", body));
  }
}
const { cases } = (await get<Schemas["Dataset"]>(operator, "/api/datasets/golden"))!;
const routed = (await get<Schemas["PipelineConfig"][]>(operator, "/api/pipelines"))!.filter((pipeline) => pipeline.routing).map((pipeline) => pipeline.name);
await each(cases, async ({ question, user }) => {
  for (const pipeline of pipelines) await record(user, "POST", "/api/retrieve", { question, pipeline });
  for (const pipeline of routed) await record(user, "POST", "/api/routing/explain", { question, pipeline });
});

// The judge model answers these.
for (const criterion of Object.keys((await get<Schemas["JudgeView"]>(operator, "/api/judge"))!.config.criteria)) {
  await record(operator, "POST", "/api/judge/decide", { question: JUDGE.question, answer: JUDGE.first, reference: JUDGE.reference, criterion });
}
await record(operator, "POST", "/api/judge/prefer", { question: JUDGE.question, first: JUDGE.first, second: JUDGE.second, reference: JUDGE.reference });

// The playground: answers of the test runs, each with its steps.
let withoutSteps = 0;
for (const pipeline of pipelines) {
  const run = latest("quality", pipeline);
  if (!run) continue;
  const { results } = (await get<Schemas["RunDetail"]>(operator, `/api/runs/${run.id}`))!;
  await each(results, async ({ question, user, answer }) => {
    if (!answer) return;
    const steps = await stepsOf(user, answer.trace_id);
    if (steps) keep(user, `GET /api/traces/${answer.trace_id}`, steps.status, steps.type, steps.text);
    else withoutSteps++;
    const known = steps ? { total_ms: answer.total_ms ?? (JSON.parse(steps.text) as Schemas["TraceRecord"]).duration_ms } : { trace_id: "" };
    keep(user, requestName("POST", "/api/ask/stream", JSON.stringify({ question, pipeline })), 200, "application/json", JSON.stringify({ ...answer, ...known }));
  });
}

// If several users got the same response, the most frequent one is stored once, for everybody.
for (const byUser of Object.values(requests)) {
  const counted = Map.groupBy(Object.entries(byUser), ([, position]) => position);
  const [common, sharing] = [...counted].sort(([, a], [, b]) => b.length - a.length)[0]!;
  if (sharing.length < 2) continue;
  for (const [user] of sharing) delete byUser[user];
  byUser[""] = common;
}

const recording: Recording = { recorded_at: new Date().toISOString(), default_user: operator, requests, responses, bodies };
const content = Buffer.from(JSON.stringify(recording));
const packed = brotliCompressSync(content, { params: { [constants.BROTLI_PARAM_LGWIN]: 24, [constants.BROTLI_PARAM_SIZE_HINT]: content.length } });
writeFileSync(new URL("recording.json.br", import.meta.url), packed);
console.log(`${Object.keys(requests).length} requests, ${bodies.length} different answers, ${(content.length / 1e6).toFixed(1)} MB, packed ${(packed.length / 1e3).toFixed(0)} KB, without steps: ${withoutSteps}`);
