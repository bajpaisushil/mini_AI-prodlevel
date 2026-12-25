import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, Download, Scale } from "lucide-react";
import { type ReactNode, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router";
import { api, data, type Schemas, summaryOf } from "@/api/client";
import { useJob, useRun, useRuns, useStartRun } from "@/api/hooks";
import { Loaded, Outcome, Page, Panel, Problem, Stat, Stats } from "@/components/common";
import { CaseDialog, Cases, Categories, Metrics, nameOf, Progress, RunTable, Section, StartRun } from "@/components/runs";
import { Button } from "@/components/ui/button";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { download } from "@/lib/download";
import { duration, label, percent, when } from "@/lib/format";

export default function Evaluation() {
  const { id } = useParams();
  return id ? <Detail id={id} /> : <List />;
}

function List() {
  const quality = useRuns("quality");
  const retrieval = useRuns("retrieval");
  const [chosen, setChosen] = useState<string[]>([]);
  const choose = (id: string) => setChosen((ids) => (ids.includes(id) ? ids.filter((each) => each !== id) : [...ids, id].slice(-2)));
  return (
    <Page title="Evaluation lab" about="The golden questions have known answers in known passages. A run asks all of them and grades every answer with rules that do not involve a language model.">
      <Panel title="Measure a pipeline" about="Retrieval alone takes seconds. A full run writes every answer. On a laptop that takes about thirteen minutes with the large model and four with the small one.">
        <StartRun kinds={[{ value: "quality", label: "full answers" }, { value: "retrieval", label: "retrieval only" }]} />
      </Panel>
      {chosen.length === 2 && <Compare ids={[...chosen].sort((a, b) => position(a) - position(b)) as [string, string]} />}
      <Panel title="Answer quality" about="Tick two runs to compare them. The line on each bar is the 95% confidence interval.">
        <Loaded query={quality} empty="No run yet.">{(runs) => <RunTable runs={runs} to="/evaluation" chosen={chosen} onChoose={choose} />}</Loaded>
      </Panel>
      <Panel title="Retrieval only">
        <Loaded query={retrieval} empty="No run yet.">{(runs) => <RunTable runs={runs} to="/evaluation" metric="recall@5" chosen={chosen} onChoose={choose} />}</Loaded>
      </Panel>
    </Page>
  );

  /** The older run is always the one that is compared against. */
  function position(id: string) {
    return Date.parse([...(quality.data ?? []), ...(retrieval.data ?? [])].find((run) => run.id === id)?.created_at ?? "");
  }
}

function Compare({ ids: [before, after] }: { ids: [string, string] }) {
  const query = useQuery({
    queryKey: ["comparison", before, after],
    queryFn: () => data(api.GET("/api/comparison", { params: { query: { before, after } } })),
  });
  return (
    <Panel title="Comparison" about="Both runs answered the same questions, so the difference is measured question by question.">
      <Loaded query={query}>
        {({ comparison, verdict }) => (
          <div className="flex flex-col gap-4 text-xs">
            <div className="flex flex-wrap items-center gap-3">
              <span><b className="font-medium">{comparison.before.pipeline}</b> ({before}) → <b className="font-medium">{comparison.after.pipeline}</b> ({after})</span>
              {verdict && <Outcome passed={verdict.outcome === "pass" ? true : verdict.outcome === "regression" ? false : null} words={["passes the gate", "regression"]} />}
              {verdict && <span className="text-muted-foreground">{verdict.reason}</span>}
            </div>
            {comparison.notes.map((note) => <p key={note} className="text-muted-foreground">{note}</p>)}
            <div className="grid items-start gap-5 lg:grid-cols-2">
              <div className="flex min-w-0 flex-col gap-5">
                <Section title="What was different">
                  {Object.keys(comparison.settings).length === 0 ? <p className="text-muted-foreground">{comparison.before.config_id === comparison.after.config_id ? "Nothing. The runs used the same configuration." : "Not recorded in these runs."}</p> : (
                    <Table><TableBody>
                      {Object.entries(comparison.settings).map(([name, values]) => (
                        <TableRow key={name}><TableCell>{name}</TableCell><TableCell className="whitespace-normal">{String(values[0] ?? "–")}</TableCell><TableCell className="whitespace-normal">{String(values[1] ?? "–")}</TableCell></TableRow>
                      ))}
                    </TableBody></Table>
                  )}
                </Section>
                <Section title={`Worse than before (${comparison.broken.length})`}>
                  <ul className="flex flex-col gap-1.5">{comparison.broken.map((each) => <li key={each.case_id}><Link className="underline" to={`/evaluation/${after}?case=${each.case_id}`}>{each.case_id}</Link> <span className="text-muted-foreground">{each.question} {each.grade.explanation}</span></li>)}</ul>
                </Section>
                <Section title={`Better than before (${comparison.fixed.length})`}>
                  <ul className="flex flex-col gap-1.5">{comparison.fixed.map((each) => <li key={each}><Link className="underline" to={`/evaluation/${after}?case=${each}`}>{each}</Link></li>)}</ul>
                </Section>
              </div>
              <Section title="What that changed">
                <Table>
                  <TableHeader><TableRow><TableHead>Measure</TableHead><TableHead className="text-right">Before</TableHead><TableHead className="text-right">After</TableHead><TableHead className="text-right">Difference (95% interval)</TableHead><TableHead className="text-right" title="Cases that have this measure in both runs">Cases</TableHead></TableRow></TableHeader>
                  <TableBody>
                    {comparison.changes.map((change) => {
                      const { value, low, high } = change.difference;
                      const certain = low > 0 || high < 0;
                      return (
                        <TableRow key={change.metric}>
                          <TableCell>{label(change.metric)}</TableCell>
                          <TableCell className="text-right tabular-nums">{percent(change.before)}</TableCell>
                          <TableCell className="text-right tabular-nums">{percent(change.after)}</TableCell>
                          <TableCell className="text-right tabular-nums">{certain ? <b className="font-semibold">{points(value)}</b> : points(value)} <span className="text-muted-foreground">({points(low)} to {points(high)})</span></TableCell>
                          <TableCell className="text-right tabular-nums text-muted-foreground">{change.cases}</TableCell>
                        </TableRow>
                      );
                    })}
                  </TableBody>
                </Table>
                <p className="mt-2 text-muted-foreground">Only bold differences are larger than chance would explain.</p>
              </Section>
            </div>
          </div>
        )}
      </Loaded>
    </Panel>
  );
}

const points = (share: number) => `${share > 0 ? "+" : ""}${(share * 100).toFixed(1)}`;

function Detail({ id }: { id: string }) {
  const job = useJob();
  const query = useRun(id, job.data?.running);
  const start = useStartRun();
  const [search, setSearch] = useSearchParams();
  return (
    <Loaded query={query}>
      {({ run, results, judgements }) => {
        const summary = summaryOf(run);
        const open = results.find((result) => result.case_id === search.get("case"));
        return (
          <Page title={`${run.pipeline}: ${run.kind} run`} about={`${nameOf(run)}, ${when(run.created_at)}, ${run.dataset} version ${run.dataset_version}, configuration ${run.config_id}`}
            actions={<>
              <Button asChild size="sm" variant="ghost"><Link to="/evaluation"><ArrowLeft /> All runs</Link></Button>
              {summary && <Button size="sm" variant="outline" onClick={() => void download(`/api/runs/${id}/report`, `${id}.md`)}><Download /> Report</Button>}
              {summary && run.kind === "quality" && (
                <Button size="sm" variant="outline" disabled={job.data?.running || start.isPending} onClick={() => start.mutate({ kind: "judge", run_id: id })}><Scale /> Let the judge grade 25 answers</Button>
              )}
            </>}>
            {start.isError && <Problem error={start.error} />}
            {!summary ? <Progress run={run} /> : <>
              <Stats>
                <Stat name="Passed" value={`${summary.passed} of ${summary.total}`} note={`${percent(summary.pass_rate.value)}, 95% interval ${percent(summary.pass_rate.low)} to ${percent(summary.pass_rate.high)}`} />
                <Stat name="Most common failure" value={<span className="text-base">{top(summary.failures)}</span>} note={Object.entries(summary.failures).map(([name, times]) => `${label(name)} ${times}`).join(", ") || "none"} />
                <Stat name="Median time" value={duration(summary.latency_ms.total_p50)} note={`slowest 5%: over ${duration(summary.latency_ms.total_p95)}`} />
                <Stat name="First words after" value={duration(summary.latency_ms.first_text_p50)} note="median" />
                <Stat name="Could not be decided" value={summary.undecided} note="never counted as passed" />
              </Stats>
              <div className="grid items-start gap-5 xl:grid-cols-2">
                <Panel title="Measures" about="Averages over the cases each measure applies to."><Metrics summary={summary} /></Panel>
                <Panel title="By kind of question"><Categories summary={summary} /></Panel>
              </div>
            </>}
            {judgements.length > 0 && <JudgedShares judgements={judgements} />}
            <Panel title="Cases"><Cases results={results} /></Panel>
            {open && (
              <CaseDialog result={open} onClose={() => setSearch({}, { preventScrollReset: true })}>
                {run.kind === "quality" && <Opinions runId={id} caseId={open.case_id} judgements={judgements.filter((each) => each.case_id === open.case_id)} />}
              </CaseDialog>
            )}
          </Page>
        );
      }}
    </Loaded>
  );
}

const top = (failures: Record<string, number>) => {
  const [first] = Object.entries(failures).sort(([, a], [, b]) => b - a);
  return first ? label(first[0]) : "none";
};

function JudgedShares({ judgements }: { judgements: Schemas["Judgement"][] }) {
  const groups = Map.groupBy(judgements, (each) => `${each.judge}\n${each.criterion}`);
  return (
    <Panel title="What judges said" about={<>Opinions, not facts. How often each judge is right is on the <Link to="/judge" className="underline">judge studio</Link> page.</>}>
      <Table>
        <TableHeader><TableRow><TableHead>Judge</TableHead><TableHead>Criterion</TableHead><TableHead className="text-right">Average</TableHead><TableHead className="text-right">Answers</TableHead></TableRow></TableHeader>
        <TableBody>
          {[...groups].map(([key, all]) => (
            <TableRow key={key}>
              <TableCell>{all[0]!.judge}</TableCell><TableCell>{label(all[0]!.criterion)}</TableCell>
              <TableCell className="text-right tabular-nums">{percent(all.reduce((total, each) => total + each.value, 0) / all.length)}</TableCell>
              <TableCell className="text-right tabular-nums">{all.length}</TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </Panel>
  );
}

const CRITERIA = ["correctness", "completeness", "relevancy", "faithfulness"];

/** Your own verdict on an answer, next to what judges said about it. */
function Opinions({ runId, caseId, judgements }: { runId: string; caseId: string; judgements: Schemas["Judgement"][] }) {
  const client = useQueryClient();
  const save = useMutation({
    mutationFn: (body: Pick<Schemas["Label"], "criterion" | "good">) =>
      data(api.POST("/api/runs/{run_id}/labels", { params: { path: { run_id: runId } }, body: { case_id: caseId, note: "", ...body } })),
    onSuccess: () => client.invalidateQueries({ queryKey: ["run", runId] }),
  });
  const mine = (criterion: string) => judgements.find((each) => each.judge.startsWith("human:") && each.criterion === criterion)?.value;
  const button = (criterion: string, good: boolean, text: ReactNode) => (
    <Button size="xs" variant={mine(criterion) === Number(good) ? "default" : "outline"} disabled={save.isPending} onClick={() => save.mutate({ criterion, good })}>{text}</Button>
  );
  return (
    <Section title="Is this answer good? Your view shows how far the judge can be trusted.">
      <Table>
        <TableBody>
          {CRITERIA.map((criterion) => (
            <TableRow key={criterion}>
              <TableCell className="text-xs">{criterion}</TableCell>
              <TableCell className="flex gap-1">{button(criterion, true, "good")}{button(criterion, false, "bad")}</TableCell>
              <TableCell className="text-xs whitespace-normal text-muted-foreground">
                {judgements.filter((each) => !each.judge.startsWith("human:") && each.criterion.endsWith(criterion)).map((each) => (
                  <p key={each.judge + each.criterion}><span className="text-foreground">{each.judge}: {percent(each.value)}</span> {each.reason}</p>
                ))}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
      {save.isError && <Problem error={save.error} />}
    </Section>
  );
}

