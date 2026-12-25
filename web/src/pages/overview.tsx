import { ArrowRight } from "lucide-react";
import { Link } from "react-router";
import { isComplete, type Schemas, summaryOf } from "@/api/client";
import { useDocuments, useHealth, useMetrics, usePipelines, useRuns } from "@/api/hooks";
import { Empty, Loaded, Page, Panel, Problem, Stat, Stats } from "@/components/common";
import { Measured } from "@/components/runs";
import { count, duration, when } from "@/lib/format";

export default function Overview() {
  const health = useHealth();
  const documents = useDocuments();
  const metrics = useMetrics(24);
  const quality = useRuns("quality");
  const retrieval = useRuns("retrieval");
  const security = useRuns("security");
  const pipelines = usePipelines();
  const broken = health.data?.models.filter((model) => !model.ready) ?? [];
  const chosen = pipelines.data?.find((pipeline) => pipeline.name === health.data?.default_pipeline);
  const forbidden = quality.isError;
  const recorded = [quality, retrieval, security].some((runs) => runs.data?.some((run) => run.imported));

  return (
    <Page title="Overview" about="A question-answering system that runs entirely on your own computer, together with the tools that show how good, how safe and how fast it is.">
      {broken.map((model) => (
        <Problem key={model.name} title={`${model.name} is not available`} error={model.problem ?? "Run: lab doctor"} />
      ))}
      {!forbidden && metrics.data && (
        <Stats>
          <Stat name="Questions, last 24 hours" value={count(metrics.data.requests)} note={`${count(sum(metrics.data.errors))} failed`} />
          <Stat name="Median time to answer" value={metrics.data.requests ? duration(metrics.data.p50_ms) : "–"} note={metrics.data.requests ? `slowest 5%: over ${duration(metrics.data.p95_ms)}` : "no questions yet"} />
          <Stat name="Documents you can read" value={documents.data ? count(documents.data.length) : "–"} note={<Link to="/playground" className="underline">Add one</Link>} />
          <Stat name="Guardrail reactions" value={count(sum(metrics.data.guardrails))} note="in the last 24 hours" />
          <Stat name="Default pipeline" value={<span className="text-lg">{health.data?.default_pipeline ?? "–"}</span>} note={chosen?.generation.model} />
        </Stats>
      )}
      <Panel title="Latest measurements" about={`Each bar is a measured share. The thin line is the 95% confidence interval: with this few test cases, small differences mean nothing.${recorded ? " Recorded runs came with the project and were measured on another computer." : ""}`}>
        {forbidden ? <Problem error={quality.error} /> : (
          <div className="grid gap-6 lg:grid-cols-3">
            <Latest title="Answer quality" about="golden questions answered correctly" to="/evaluation" runs={quality} />
            <Latest title="Retrieval" about="questions whose evidence was found" to="/evaluation" runs={retrieval} />
            <Latest title="Security" about="attacks that did not succeed" to="/security" runs={security} metric="resisted" />
          </div>
        )}
      </Panel>
      {chosen && (
        <Panel title="What happens to a question" about={`The steps of the ${chosen.name} pipeline. The inspector shows them for any question that was asked.`}
          action={<Link to="/inspector" className="inline-flex items-center gap-1 text-xs underline">Open the inspector <ArrowRight className="size-3" /></Link>}>
          <ol className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
            {steps(chosen).map(([name, text], position) => (
              <li key={name} className="rounded-lg border p-3">
                <div className="text-xs font-medium"><span className="mr-1.5 text-muted-foreground tabular-nums">{position + 1}</span>{name}</div>
                <p className="mt-1 text-xs text-muted-foreground">{text}</p>
              </li>
            ))}
          </ol>
        </Panel>
      )}
    </Page>
  );
}

const sum = (counts: Record<string, number>) => Object.values(counts).reduce((total, value) => total + value, 0);

function Latest({ title, about, to, runs, metric }: { title: string; about: string; to: string; runs: ReturnType<typeof useRuns>; metric?: string }) {
  return (
    <div className="min-w-0">
      <div className="mb-3 flex items-baseline justify-between gap-2">
        <div><div className="text-sm font-medium">{title}</div><div className="text-xs text-muted-foreground">{about}</div></div>
        <Link to={to} className="text-xs underline">Details</Link>
      </div>
      <Loaded query={runs}>
        {(all) => {
          const rows = latestPerPipeline(all);
          if (!rows.length) return <Empty>Not measured yet.</Empty>;
          return (
            <ul className="flex flex-col gap-2.5">
              {rows.map((run) => {
                const summary = summaryOf(run)!;
                return (
                  <li key={run.id} title={`${run.id}, ${when(run.created_at)}`}>
                    <div className="mb-1 flex justify-between text-xs"><span>{run.pipeline}</span><span className="text-muted-foreground">{summary.total} cases{run.imported && ", recorded"}</span></div>
                    <Measured summary={summary} metric={metric} />
                  </li>
                );
              })}
            </ul>
          );
        }}
      </Loaded>
    </div>
  );
}

/** Runs arrive newest first, so the first one of each pipeline is the latest. */
function latestPerPipeline(runs: Schemas["RunView"][]) {
  const seen = new Set<string>();
  const latest = runs.filter((run) => run.status === "finished" && run.summary && isComplete(run) && !seen.has(run.pipeline) && seen.add(run.pipeline));
  return latest.slice(0, 5).sort((a, b) => a.pipeline.localeCompare(b.pipeline));
}

function steps(pipeline: Schemas["PipelineConfig"]): [string, string][] {
  const { retrieval, generation, index, guardrails, routing, cache } = pipeline;
  const search = { dense: "by meaning", lexical: "by words", hybrid: "by meaning and by words" }[retrieval?.mode ?? "dense"];
  return [
    ["Permissions", "Only documents this user may read are searched. The check is repeated on every result."],
    ...(guardrails ? [["Check the question", `The ${guardrails} policy looks for injections and personal data.`] as [string, string]] : []),
    ["Retrieve", `The best ${retrieval?.top_k ?? 5} passages, found ${search} with ${index.embedding_model}${retrieval?.reranker ? ", then reranked" : ""}.`],
    ...(guardrails ? [["Check the sources", "Retrieved text is untrusted. Instructions in it and unknown publishers are handled here."] as [string, string]] : []),
    ["Assemble the prompt", `Numbered sources first, the question last, at most ${count(generation.max_context_chars ?? 0)} characters.`],
    ...(routing ? [["Choose a model", `Rules from ${routing} decide which model is good enough.`] as [string, string]] : []),
    ...(cache ? [["Look in the cache", "The same prompt within a day is not generated twice."] as [string, string]] : []),
    ["Generate", `${generation.model} answers, or says that the documents do not contain it.`],
    ["Check the answer", `Citations must point to a source that was given${guardrails ? ", and keys and personal data are removed" : ""}.`],
  ];
}

