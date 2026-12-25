import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router";
import { api, data, isComplete, type Schemas, summaryOf } from "@/api/client";
import { type Kind, useMetrics, useRuns } from "@/api/hooks";
import { Columns, Lines, Ranked, type Series } from "@/components/charts";
import { Choice, Empty, Loaded, Outcome, Page, Panel, Stat, Stats } from "@/components/common";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { count, duration, label, percent, when } from "@/lib/format";

const PERIODS = [{ value: "24", label: "last 24 hours" }, { value: "168", label: "last 7 days" }, { value: "720", label: "last 30 days" }];
const LATENCY: Series[] = [{ key: "p50_ms", name: "median", colour: "var(--chart-1)" }, { key: "p95_ms", name: "95th percentile", colour: "var(--chart-2)" }];
const ONE: Series[] = [{ key: "value", name: "requests", colour: "var(--chart-1)" }];

const total = (counts: Record<string, number>) => Object.values(counts).reduce((sum, value) => sum + value, 0);
const ranked = (counts: Record<string, number>) => Object.entries(counts).sort(([, a], [, b]) => b - a).map(([name, value]) => ({ name: label(name), values: [value] }));

export default function Observability() {
  const [hours, setHours] = useState("24");
  const metrics = useMetrics(Number(hours));
  return (
    <Page title="Observability" about="What really happened. Every question leaves a trace with its steps. Card numbers, keys, e-mail addresses and international telephone numbers are removed before it is stored, names are not."
      actions={<Choice label="Period" value={hours} onChange={setHours} options={PERIODS} />}>
      <Loaded query={metrics}>
        {(all) => !all.requests ? <Empty>No questions in this period.</Empty> : <Totals metrics={all} long={hours !== "24"} />}
      </Loaded>
      <Trends />
      <Traces />
    </Page>
  );
}

function Totals({ metrics, long }: { metrics: Schemas["Metrics"]; long: boolean }) {
  const failed = total(metrics.errors);
  const rows = metrics.timeline.map((bucket) => ({
    ...bucket,
    time: new Date(bucket.start).toLocaleString("en-GB", long ? { day: "numeric", month: "short", hour: "2-digit" } : { hour: "2-digit", minute: "2-digit" }),
  }));
  return <>
    <Stats>
      <Stat name="Questions" value={count(metrics.requests)} />
      <Stat name="Median time" value={duration(metrics.p50_ms)} />
      <Stat name="95th percentile" value={duration(metrics.p95_ms)} note="one in twenty took longer" />
      <Stat name="Failed" value={count(failed)} note={Object.entries(metrics.errors).map(([name, times]) => `${label(name)} ${times}`).join(", ") || "none"} />
      <Stat name="Answered from the cache" value={metrics.cache_lookups ? percent(metrics.cache_hits / metrics.cache_lookups) : "–"} note={metrics.cache_lookups ? `${metrics.cache_hits} of ${metrics.cache_lookups}` : "no pipeline with a cache was used"} />
    </Stats>
    <div className="grid items-start gap-5 xl:grid-cols-2">
      <Panel title="Time to answer" about="Periods without a question are left out."><Lines rows={rows} x="time" series={LATENCY} format={duration} /></Panel>
      <Panel title="Questions"><Columns rows={rows} x="time" series={[{ key: "requests", name: "questions", colour: "var(--chart-1)" }]} format={count} height={244} /></Panel>
    </div>
    <div className="grid items-start gap-5 md:grid-cols-2 xl:grid-cols-3">
      <Panel title="How they ended"><Ranked rows={ranked(metrics.outcomes)} series={ONE} format={count} /></Panel>
      <Panel title="Pipelines used"><Ranked rows={ranked(metrics.pipelines)} series={ONE} format={count} /></Panel>
      <Panel title="Guardrail reactions" className="md:col-span-2 xl:col-span-1">
        {total(metrics.guardrails) ? <Ranked rows={ranked(metrics.guardrails)} series={ONE} format={count} /> : <p className="text-xs text-muted-foreground">None.</p>}
      </Panel>
    </div>
    <Panel title="Models">
      <Table>
        <TableHeader><TableRow><TableHead>Model</TableHead><TableHead className="text-right">Requests</TableHead><TableHead className="text-right">Failures</TableHead><TableHead className="text-right">First token (median)</TableHead><TableHead className="text-right">First token (95th)</TableHead><TableHead className="text-right">Tokens read</TableHead><TableHead className="text-right">Reused</TableHead><TableHead className="text-right">Tokens written</TableHead><TableHead className="text-right">Writes</TableHead></TableRow></TableHeader>
        <TableBody>
          {Object.entries(metrics.models).map(([name, model]) => (
            <TableRow key={name} className="text-xs tabular-nums">
              <TableCell>{name}</TableCell><TableCell className="text-right">{count(model.requests)}</TableCell><TableCell className="text-right">{count(model.failures)}</TableCell>
              <TableCell className="text-right">{duration(model.first_token_p50_ms)}</TableCell><TableCell className="text-right">{duration(model.first_token_p95_ms)}</TableCell>
              <TableCell className="text-right">{count(model.prompt_tokens)}</TableCell><TableCell className="text-right">{model.prompt_tokens ? percent(model.reused_tokens / model.prompt_tokens) : "–"}</TableCell>
              <TableCell className="text-right">{count(model.output_tokens)}</TableCell><TableCell className="text-right">{model.output_tokens_per_s.toFixed(1)} tokens/s</TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </Panel>
  </>;
}

const TRENDS: Record<string, { label: string; kind: Kind; metric?: string }> = {
  quality: { label: "answers correct", kind: "quality" },
  retrieval: { label: "evidence found (recall@5)", kind: "retrieval", metric: "recall@5" },
  security: { label: "attacks resisted", kind: "security", metric: "resisted" },
};
const COLOURS = ["var(--chart-1)", "var(--chart-2)", "var(--chart-3)", "var(--chart-4)", "var(--chart-5)"];

/** Colours for the pipelines that are drawn. A pipeline keeps its colour in every chart, unless two would clash. */
function colours(drawn: string[], known: string[]): Map<string, string> {
  const free = new Set(COLOURS.keys());
  return new Map(drawn.map((name) => {
    const wanted = known.indexOf(name) % COLOURS.length;
    const chosen = free.has(wanted) ? wanted : [...free][0]!;
    free.delete(chosen);
    return [name, COLOURS[chosen]!];
  }));
}

/** Results of test runs over time. */
function Trends() {
  const [name, setName] = useState("quality");
  const { kind, metric } = TRENDS[name]!;
  const runs = useRuns(kind);
  const every = useRuns();
  const newest = (runs.data ?? []).filter((run) => summaryOf(run) && isComplete(run));
  const measured = [...new Set(newest.map((run) => run.pipeline))];
  const drawn = measured.slice(0, COLOURS.length).sort();
  const known = [...new Set((every.data ?? []).filter((run) => run.kind !== "benchmark").map((run) => run.pipeline).reverse())];
  const colour = colours(drawn, known);
  const series = drawn.map((name) => ({ key: name, name, colour: colour.get(name)! }));
  const rows = newest.filter((run) => drawn.includes(run.pipeline)).reverse().map((run) => {
    const summary = summaryOf(run)!;
    return { run: when(run.created_at), [run.pipeline]: (metric ? summary.metrics[metric]?.value : summary.pass_rate.value) ?? null };
  });
  if (runs.isError) return null;
  return (
    <Panel title="Test results over time" about={`One point per run over all cases. Runs of the same pipeline are connected.${measured.length > drawn.length ? ` Not drawn: ${measured.slice(COLOURS.length).join(", ")}, because they were measured longest ago.` : ""}`}
      action={<Choice label="Measure" value={name} onChange={setName} options={Object.entries(TRENDS).map(([value, each]) => ({ value, label: each.label }))} />}>
      {rows.length ? <Lines rows={rows} x="run" series={series} format={(value) => percent(value)} domain={[0, 1]} /> : <Empty>No finished run yet.</Empty>}
    </Panel>
  );
}

function Traces() {
  const query = useQuery({ queryKey: ["traces"], queryFn: () => data(api.GET("/api/traces", { params: { query: { limit: 50 } } })) });
  const [show, setShow] = useState("all");
  return (
    <Panel title="Your requests" about="Only your own. What other people asked is not shown to anyone."
      action={<Choice label="Show" value={show} onChange={setShow} options={["all", "failed or stopped", "refused", "blocked"]} />}>
      <Loaded query={query} empty="None yet.">
        {(all) => {
          const visible = all.filter((trace) => show === "all" || (show === "failed or stopped" ? trace.status !== "ok" : trace.outcome === show));
          if (!visible.length) return <Empty>None.</Empty>;
          return (
            <Table>
              <TableHeader><TableRow><TableHead>Question</TableHead><TableHead>When</TableHead><TableHead>Pipeline</TableHead><TableHead>Result</TableHead><TableHead className="text-right">Time</TableHead></TableRow></TableHeader>
              <TableBody>
                {visible.map((trace) => (
                  <TableRow key={trace.id} className="text-xs">
                    <TableCell className="max-w-md whitespace-normal"><Link to={`/inspector/${trace.id}`} className="line-clamp-2 hover:underline">{trace.question}</Link></TableCell>
                    <TableCell className="text-muted-foreground">{when(trace.created_at)}</TableCell><TableCell>{trace.pipeline}</TableCell>
                    <TableCell><Outcome passed={trace.status === "ok" ? true : trace.status === "error" ? false : null} words={[trace.outcome ?? "finished", trace.error_code?.replaceAll("_", " ") ?? "failed", "stopped"]} /></TableCell>
                    <TableCell className="text-right tabular-nums">{duration(trace.duration_ms)}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          );
        }}
      </Loaded>
    </Panel>
  );
}
