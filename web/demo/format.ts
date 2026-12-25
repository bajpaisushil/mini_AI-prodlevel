/** The recording behind the online demo, and how a request finds its answer in it. */

export type Index = {
  recorded_at: string;
  default_user: string;
  /** Request, then user, then the position of the response. The user "" stands for everybody who is not named. */
  requests: Record<string, Record<string, number>>;
  /** Status and content type. The body of number 7 is in the file 7.json, or 7.txt if it is not JSON. */
  responses: [number, string][];
};

export type Recording = Index & { bodies: string[] };

export const fileOf = (position: number, type: string) => `${position}.${type.includes("json") ? "json" : "txt"}`;

/** The same name for the same request, in whatever order its parameters and fields are written. */
export function requestName(method: string, address: string, body?: string): string {
  const url = new URL(address, "http://lab");
  url.searchParams.sort();
  const name = `${method} ${url.pathname}${url.search}`;
  if (!body) return name;
  const fields = Object.entries(JSON.parse(body) as Record<string, unknown>).sort(([a], [b]) => (a < b ? -1 : 1));
  return `${name} ${JSON.stringify(Object.fromEntries(fields.map(([key, value]) => [key, typeof value === "string" ? value.trim() : value])))}`;
}
