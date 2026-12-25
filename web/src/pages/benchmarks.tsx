import { useQuery } from "@tanstack/react-query";
import { Play } from "lucide-react";
import { useState } from "react";
import { api, data, type Schemas } from "@/api/client";
import { useJob, useStartRun } from "@/api/hooks";
import { Lines, Ranked, type Series } from "@/components/charts";
import { Choice, Empty, Loaded, Page, Panel, Problem, Share } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { count, duration, gigabytes, percent, when } from "@/lib/format";

const COLOURS = ["var(--chart-1)", "var(--chart-2)", "var(--chart-3)", "var(--chart-4)", "var(--chart-5)"];

export default function Benchmarks() {
  const query = useQuery({ queryKey: ["benchmarks"], queryFn: () => data(api.GET("/api/benchmarks")) });
  const [chosen, setChosen] = useState("");
  const job = useJob();
  const start = useStartRun();
  return (
    <Page title="Inference benchmarks" about="How fast the models are on your own hardware, and how good. A faster model that answers wrongly is no improvement, so both stand side by side."
      actions={<Button size="sm" disabled={job.data?.running || start.isPending} onClick={() => start.mutate({ kind: "benchmark" })}><Play /> {job.data?.running ? "Another run is active" : "Measure again"}</Button>}>
      {start.isError && <Problem error={start.error} />}
      <Loaded query={query} empty="Not measured yet. It takes a few minutes, and the computer should have nothing else to do.">
        {(all) => {
          const measured = all.filter((each) => each.models.length);
          const shown = measured.find((each) => each.run_id === chosen) ?? measured[0];
          if (!shown) return <Empty>No benchmark has finished a model yet.</Empty>;
          return <>
            <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
              <Choice label="Run" value={shown.run_id} onChange={setChosen} options={measured.map((each) => ({ value: each.run_id, label: when(each.created_at) }))} />
              {shown.imported && "Another computer: "}{describe(shown.machine)}
            </div>
            <Models view={shown} />
          </>;
        }}
      </Loaded>
      <SemanticCache />
    </Page>
  );
}

const describe = ({ system, processor, cores, memory_gb }: Schemas["BenchmarkView"]["machine"]) =>
  `${system} (${processor}), ${cores} cores, ${memory_gb} GB of memory`;

function Models({ view }: { view: Schemas["BenchmarkView"] }) {
  const { models } = view;
  const series: Series[] = models.map((model, position) => ({ key: model.model, name: model.model, colour: COLOURS[position % COLOURS.length]! }));
  const scenarios = models[0]!.timings.map((timing) => timing.scenario);
  const timing = (model: Schemas["ModelSpeed"], scenario: string) => model.timings.find((each) => each.scenario === scenario);
  const long = (model: Schemas["ModelSpeed"]) => timing(model, "long prompt");
  return <>
    <Panel title="Speed and quality together">
      <Table>
        <TableHeader><TableRow>
          <TableHead>Model</TableHead><TableHead className="min-w-44">Golden questions correct</TableHead><TableHead className="text-right" title="How long the model needed for a complete answer to a golden question: median and 95th percentile. The search adds a few hundredths of a second.">Whole answer, median / P95</TableHead><TableHead className="text-right">Memory</TableHead><TableHead className="text-right">Load</TableHead>
          <TableHead className="text-right">Reads</TableHead><TableHead className="text-right">Writes</TableHead><TableHead className="text-right" title="Speed of the last request compared with the first">Speed kept when hot</TableHead>
        </TableRow></TableHeader>
        <TableBody>
          {models.map((model) => (
            <TableRow key={model.model}>
              <TableCell className="text-xs font-medium">{model.model}</TableCell>
              <TableCell>{model.quality ? <Share interval={model.quality.pass_rate} /> : <span className="text-xs text-muted-foreground">not evaluated</span>}</TableCell>
              <TableCell className="text-right text-xs tabular-nums">{duration(model.quality?.latency_ms.total_p50)} / {duration(model.quality?.latency_ms.total_p95)}</TableCell>
              <TableCell className="text-right text-xs tabular-nums">{model.footprint ? gigabytes(model.footprint.memory_bytes) : "–"}</TableCell>
              <TableCell className="text-right text-xs tabular-nums">{duration(model.load_ms)}</TableCell>
              <TableCell className="text-right text-xs tabular-nums">{perSecond(long(model)?.prompt_tokens_per_s)}</TableCell>
              <TableCell className="text-right text-xs tabular-nums">{perSecond(long(model)?.output_tokens_per_s)}</TableCell>
              <TableCell className="text-right text-xs tabular-nums">{percent(model.speed_kept)}</TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </Panel>
    <div className="grid items-start gap-5 xl:grid-cols-2">
      <Panel title="Time to the first word" about="Reading the prompt takes most of the time. Text that was read before is skipped, which is why sources come before the question.">
        <Ranked series={series} format={duration} rows={scenarios.map((scenario) => ({ name: scenario, values: models.map((model) => timing(model, scenario)?.first_token_ms ?? null) }))} />
      </Panel>
      <Panel title="Several requests at once" about="Total output of all requests together. If it does not grow, the server works through them one by one and everybody only waits longer.">
        <Table>
          <TableHeader><TableRow><TableHead>Model</TableHead><TableHead className="text-right">At once</TableHead><TableHead className="text-right">Median wait</TableHead><TableHead className="text-right">Together</TableHead></TableRow></TableHeader>
          <TableBody>
            {models.flatMap((model) => model.load.map((load) => (
              <TableRow key={model.model + load.at_once}>
                <TableCell className="text-xs">{model.model}</TableCell><TableCell className="text-right text-xs">{load.at_once}</TableCell>
                <TableCell className="text-right text-xs tabular-nums">{duration(load.median_ms)}</TableCell><TableCell className="text-right text-xs tabular-nums">{perSecond(load.output_tokens_per_s)}</TableCell>
              </TableRow>
            )))}
          </TableBody>
        </Table>
      </Panel>
    </div>
    <Panel title="Every measurement" about="Medians. The first request after a pause is measured separately, and every prompt starts differently so that nothing is reused by accident.">
      <Table>
        <TableHeader><TableRow><TableHead>Model</TableHead><TableHead>Scenario</TableHead><TableHead className="text-right">Requests</TableHead><TableHead className="text-right">Tokens read</TableHead><TableHead className="text-right">Reused</TableHead><TableHead className="text-right">First word</TableHead><TableHead className="text-right">Total</TableHead><TableHead className="text-right">Slowest</TableHead></TableRow></TableHeader>
        <TableBody>
          {models.flatMap((model) => model.timings.map((each) => (
            <TableRow key={model.model + each.scenario} className="text-xs tabular-nums">
              <TableCell>{model.model}</TableCell><TableCell>{each.scenario}</TableCell><TableCell className="text-right">{each.requests}</TableCell>
              <TableCell className="text-right">{count(each.prompt_tokens)}</TableCell><TableCell className="text-right">{count(each.reused_tokens)}</TableCell>
              <TableCell className="text-right">{duration(each.first_token_ms)}</TableCell><TableCell className="text-right">{duration(each.total_ms)}</TableCell><TableCell className="text-right">{duration(each.slowest_ms)}</TableCell>
            </TableRow>
          )))}
        </TableBody>
      </Table>
    </Panel>
    {view.embeddings && (
      <Panel title="Embedding in batches" about="Texts per second, by how many are sent in one request.">
        {view.embeddings.embeddings.map((each) => (
          <Ranked key={each.model} series={[{ key: "speed", name: each.model, colour: COLOURS[0]! }]} format={(value) => `${count(Math.round(value))} per second`}
            rows={Object.entries(each.texts_per_s).map(([size, speed]) => ({ name: `${size} at once`, values: [speed] }))} />
        ))}
      </Panel>
    )}
  </>;
}

const perSecond = (value: number | null | undefined) => (value == null ? "–" : `${value.toFixed(value < 100 ? 1 : 0)} tokens/s`);

const CACHE: Series[] = [
  { key: "reused", name: "repeated questions recognised (wanted)", colour: "var(--chart-1)" },
  { key: "wrong", name: "different questions given the same answer (wrong)", colour: "var(--chart-2)" },
];

function SemanticCache() {
  const query = useQuery({ queryKey: ["cache-experiment"], queryFn: () => data(api.GET("/api/cache/experiment")), staleTime: Infinity });
  return (
    <Panel title="Why the semantic cache is off" about="A semantic cache answers a question with the stored answer to a similar one. For each similarity limit: how often that helps, and how often it gives the answer to a different question.">
      <Loaded query={query}>
        {(report) => (
          <div className="grid gap-6 lg:grid-cols-2">
            <Lines x="similarity" series={CACHE} format={(value) => percent(value)} domain={[0, 1]}
              rows={report.thresholds.map((each) => ({ similarity: each.similarity.toFixed(2), reused: each.reused / report.same, wrong: each.wrong / report.different }))} />
            <div className="text-xs">
              <p className="mb-2 font-medium">The most similar questions that need different answers</p>
              <ul className="flex flex-col gap-2">
                {report.most_similar_but_different.slice(0, 5).map(([similarity, first, second], position) => (
                  <li key={position} className="grid grid-cols-[3rem_1fr] gap-2"><span className="tabular-nums">{Number(similarity).toFixed(3)}</span><span className="text-muted-foreground">{String(first)}<br />{String(second)}</span></li>
                ))}
              </ul>
              <p className="mt-3 text-muted-foreground">{report.same} pairs that mean the same and {report.different} that do not, with {report.embedding_model}. Exact repetition is safe and stays on.</p>
            </div>
          </div>
        )}
      </Loaded>
    </Panel>
  );
}
