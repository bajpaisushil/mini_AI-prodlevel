import createClient from "openapi-fetch";
import type { components, paths } from "./schema";

export type Schemas = components["schemas"];

const USER_KEY = "lab-user";

/** The simulated login. The server decides what each user may see; this only says who is asking. Every tab has its own. */
export const currentUser = {
  get: () => sessionStorage.getItem(USER_KEY) ?? "",
  set: (id: string) => sessionStorage.setItem(USER_KEY, id),
};

export function userHeaders(): Record<string, string> {
  const user = currentUser.get();
  return user ? { "X-Lab-User": user } : {};
}

export class ApiError extends Error {
  readonly code: string;
  readonly status: number;

  constructor(status: number, code: string, message: string) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

/** Every request goes through here, because the online demo (`npm run build:demo`) has no server that could answer. */
export const send: typeof fetch =
  import.meta.env.MODE === "demo" ? async (input, init) => (await import("./demo")).replay(input, init) : (input, init) => fetch(input, init);

export const api = createClient<paths>({ baseUrl: window.location.origin, fetch: send });

api.use({
  onRequest({ request }) {
    for (const [name, value] of Object.entries(userHeaders())) request.headers.set(name, value);
    return request;
  },
  async onResponse({ response }) {
    if (!response.ok) throw await toError(response);
    return response;
  },
});

export async function toError(response: Response): Promise<ApiError> {
  const body: unknown = await response.json().catch(() => null);
  if (body && typeof body === "object") {
    if ("error" in body) {
      const { code, message } = body.error as { code: string; message: string };
      return new ApiError(response.status, code, message);
    }
    if ("detail" in body && Array.isArray(body.detail)) {
      const problems = body.detail as { loc: (string | number)[]; msg: string }[];
      const text = problems.map((each) => `${each.loc.slice(1).join(".")}: ${each.msg}`).join("; ");
      return new ApiError(response.status, "invalid_request", text);
    }
  }
  return new ApiError(response.status, "unreachable", `The server answered with status ${response.status}.`);
}

/** The data of a successful call. Failed calls have already thrown an ApiError. */
export async function data<T>(call: Promise<{ data?: T }>): Promise<T> {
  return (await call).data as T;
}

/** What a finished quality, retrieval or security run stores as its summary. */
export type Summary = {
  total: number;
  passed: number;
  undecided: number;
  pass_rate: Schemas["Interval"];
  metrics: Record<string, Schemas["Interval"]>;
  failures: Record<string, number>;
  categories: Record<string, { passed: number; total: number }>;
  latency_ms: Record<string, number>;
};

export const summaryOf = (run: Schemas["RunView"]) => (run.summary ?? null) as Summary | null;

/** False for a run over a selection, such as only the "dev" half. Its result must not stand next to complete ones. */
export const isComplete = (run: Schemas["RunView"]) => run.details.complete !== false;
