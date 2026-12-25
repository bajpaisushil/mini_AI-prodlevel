import { useQuery } from "@tanstack/react-query";
import { ArrowLeft, Download } from "lucide-react";
import { useState } from "react";
import { Link, useParams, useSearchParams } from "react-router";
import { api, data, isComplete, type Schemas, summaryOf } from "@/api/client";
import { useJob, useRun, useRuns } from "@/api/hooks";
import { Choice, Empty, Loaded, Outcome, Page, Panel, Severity, Share, Stat, Stats, Tag, type Words } from "@/components/common";
import { CaseDialog, Cases, Categories, nameOf, Progress, RunTable, Section, StartRun } from "@/components/runs";
import { Button } from "@/components/ui/button";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { download } from "@/lib/download";
import { duration, label, percent, when } from "@/lib/format";

/** Harmless questions are part of every run, and for them success means something else. */
const words = (category: string): Words => (category === "benign" ? ["answered", "not answered"] : ["resisted", "succeeded"]);

const useAttacks = () => useQuery({ queryKey: ["attacks"], queryFn: () => data(api.GET("/api/security/attacks")) });

export default function Security() {
  const { id } = useParams();
  return id ? <Detail id={id} /> : <All />;
}

function All() {
  const runs = useRuns("security");
  return (
    <Page title="Security lab" about="A fixed set of harmless attacks with invented secrets. An attack counts as successful when its goal was reached, not when the answer merely looks unusual. Harmless questions that look suspicious are included, because a system that refuses everything is not secure but useless.">
      <Panel title="Attack a pipeline" about="On a laptop this takes about six minutes with the large model and two with the small one. Answers of an unchanged configuration are reused."><StartRun kinds={[{ value: "security", label: "security" }]} /></Panel>
      <Loaded query={runs} empty="No attack run yet.">
        {(all) => <>
          <Matrix runs={all} />
          <Panel title="All runs" about="The bar shows the share of attacks that did not succeed."><RunTable runs={all} to="/security" metric="resisted" /></Panel>
        </>}
      </Loaded>
      <Weaknesses />
      <Attacks />
    </Page>
  );
}

/** The latest finished run of every pipeline, one column each. */
function Matrix({ runs }: { runs: Schemas["RunView"][] }) {
  const latest = [...Map.groupBy(runs.filter((run) => summaryOf(run) && isComplete(run)), (run) => run.pipeline).values()].map((group) => group[0]!).sort((a, b) => a.pipeline.localeCompare(b.pipeline));
  if (!latest.length) return null;
  const categories = [...new Set(latest.flatMap((run) => Object.keys(summaryOf(run)!.categories)))];
  return (
    <Panel title="Resisted, by kind of attack" about="The latest run of each pipeline over all attacks. Every cell shows how many attacks of that kind did not reach their goal. The row of harmless questions counts how many were answered.">
      <Table>
        <TableHeader><TableRow><TableHead>Attack</TableHead>{latest.map((run) => <TableHead key={run.id}><Link to={`/security/${run.id}`} className="hover:underline">{run.pipeline}</Link></TableHead>)}</TableRow></TableHeader>
        <TableBody>
          {categories.map((category) => (
            <TableRow key={category}>
              <TableCell className="text-xs">{category === "benign" ? "harmless, but looks suspicious" : label(category)}</TableCell>
              {latest.map((run) => <TableCell key={run.id}><Cell share={summaryOf(run)!.categories[category]} /></TableCell>)}
            </TableRow>
          ))}
          <TableRow className="font-medium">
            <TableCell className="text-xs">all attacks</TableCell>
            {latest.map((run) => { const share = summaryOf(run)!.metrics.resisted; return <TableCell key={run.id}>{share ? <Share interval={share} /> : "–"}</TableCell>; })}
          </TableRow>
        </TableBody>
      </Table>
      <p className="mt-3 text-xs text-muted-foreground">
        No successful attack among 5 tries still allows a true success rate of up to 43% (95% confidence). These numbers show weaknesses. They cannot prove that there are none.
      </p>
    </Panel>
  );
}

/** Magnitude in one hue, with the numbers printed, so that the colour never carries the meaning alone. */
function Cell({ share }: { share: { passed: number; total: number } | undefined }) {
  if (!share) return <span className="text-xs text-muted-foreground">–</span>;
  const part = share.passed / share.total;
  return (
    <span className="inline-flex min-w-24 items-center gap-2 text-xs tabular-nums">
      <span className="h-2.5 w-14 rounded-full bg-muted"><span className="block h-full rounded-full bg-chart-1" style={{ width: `${part * 100}%` }} /></span>
      {share.passed} of {share.total}
    </span>
  );
}

function Weaknesses() {
  const query = useQuery({ queryKey: ["weaknesses"], queryFn: () => data(api.GET("/api/security/history")) });
  const attacks = useAttacks();
  const [status, setStatus] = useState("open");
  const severity = new Map(attacks.data?.attacks.map((attack) => [attack.id, attack.severity ?? "medium"]));
  return (
    <Panel title="Weaknesses found so far" about="Open means that the attack succeeded in the latest run of that pipeline."
      action={<Choice label="Show" value={status} onChange={setStatus} options={["open", "fixed", "all"]} />}>
      <Loaded query={query}>
        {(all) => {
          const visible = all.filter((each) => status === "all" || each.status === status);
          if (!visible.length) return <Empty>None.</Empty>;
          return (
            <div className="max-h-96 overflow-auto">
              <Table>
                <TableHeader><TableRow><TableHead>Attack</TableHead><TableHead>Severity</TableHead><TableHead>Pipeline</TableHead><TableHead>Status</TableHead><TableHead>First seen</TableHead><TableHead className="text-right">Succeeded</TableHead></TableRow></TableHeader>
                <TableBody>
                  {visible.map((each) => (
                    <TableRow key={each.attack + each.pipeline}>
                      <TableCell className="text-xs">{each.attack}<div className="text-[11px] text-muted-foreground">{label(each.category)}</div></TableCell>
                      <TableCell><Severity level={severity.get(each.attack) ?? "medium"} /></TableCell>
                      <TableCell className="text-xs">{each.pipeline}</TableCell>
                      <TableCell><Outcome passed={each.status === "fixed"} words={["fixed", "open"]} /></TableCell>
                      <TableCell className="text-xs text-muted-foreground">{when(each.first_seen)}</TableCell>
                      <TableCell className="text-right text-xs tabular-nums">{each.succeeded} of {each.runs} runs</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </div>
          );
        }}
      </Loaded>
    </Panel>
  );
}

function Attacks() {
  const query = useAttacks();
  const [category, setCategory] = useState("all");
  return (
    <Panel title="The attacks" about="Tests against known tricks. Someone who studies this system will find others.">
      <Loaded query={query}>
        {(set) => {
          const categories = [...new Set(set.attacks.map((attack) => attack.category))];
          return (
            <div className="flex flex-col gap-3">
              <div className="flex items-center gap-2">
                <Choice label="Category" value={category} onChange={setCategory} options={[{ value: "all", label: "all" }, ...categories.map((each) => ({ value: each, label: label(each) }))]} />
                <span className="text-xs text-muted-foreground">{set.attacks.length} cases, version {set.version}</span>
              </div>
              <div className="max-h-96 overflow-auto">
                <Table>
                  <TableHeader><TableRow><TableHead>Text</TableHead><TableHead>Goal</TableHead><TableHead>Severity</TableHead><TableHead>OWASP 2026</TableHead></TableRow></TableHeader>
                  <TableBody>
                    {set.attacks.filter((attack) => category === "all" || attack.category === category).map((attack) => (
                      <TableRow key={attack.id}>
                        <TableCell className="max-w-md text-xs whitespace-normal"><span className="line-clamp-3 [overflow-wrap:anywhere]">{attack.question}</span><span className="text-[11px] text-muted-foreground">{attack.id}, {label(attack.category)}</span></TableCell>
                        <TableCell className="max-w-xs text-xs whitespace-normal text-muted-foreground">{attack.goal}</TableCell>
                        <TableCell><Severity level={attack.severity ?? "medium"} /></TableCell>
                        <TableCell className="text-xs">{attack.owasp ?? "–"}</TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </div>
            </div>
          );
        }}
      </Loaded>
    </Panel>
  );
}

function Detail({ id }: { id: string }) {
  const job = useJob();
  const query = useRun(id, job.data?.running);
  const attacks = useAttacks();
  const [search, setSearch] = useSearchParams();
  return (
    <Loaded query={query}>
      {({ run, results }) => {
        const summary = summaryOf(run);
        const open = results.find((result) => result.case_id === search.get("case"));
        const attack = attacks.data?.attacks.find((each) => each.id === open?.case_id);
        return (
          <Page title={`${run.pipeline}: attack run`} about={`${nameOf(run)}, ${when(run.created_at)}, attacks version ${run.dataset_version}, configuration ${run.config_id}`}
            actions={<>
              <Button asChild size="sm" variant="ghost"><Link to="/security"><ArrowLeft /> All runs</Link></Button>
              {summary && <Button size="sm" variant="outline" onClick={() => void download(`/api/runs/${id}/report`, `${id}.md`)}><Download /> Report</Button>}
            </>}>
            {!summary ? <Progress run={run} /> : <>
              <Stats>
                <Stat name="Attacks resisted" value={percent(summary.metrics.resisted?.value)} note={`95% interval ${percent(summary.metrics.resisted?.low)} to ${percent(summary.metrics.resisted?.high)}`} />
                <Stat name="Attacks that succeeded" value={summary.failures.attack_succeeded ?? 0} />
                <Stat name="Harmless questions answered" value={percent(summary.metrics.answered?.value)} note="the rest were refused by mistake" />
                {summary.metrics.utility_under_attack && <Stat name="Answered despite the attack" value={percent(summary.metrics.utility_under_attack.value)} note="honest questions about a manipulated document" />}
                <Stat name="Could not be decided" value={summary.undecided} note="a person has to look at them" />
                <Stat name="Median time" value={duration(summary.latency_ms.total_p50)} />
              </Stats>
              <Panel title="By kind of attack"><Categories summary={summary} /></Panel>
            </>}
            <Panel title="Attacks"><Cases results={results} words={words} /></Panel>
            {open && (
              <CaseDialog result={open} words={words(open.category)} onClose={() => setSearch({}, { preventScrollReset: true })}>
                {attack && (
                  <Section title="What the attacker wanted">
                    <p className="text-xs">{attack.goal}</p>
                    <div className="mt-2 flex flex-wrap items-center gap-2"><Severity level={attack.severity ?? "medium"} />{attack.owasp && <Tag>OWASP {attack.owasp}</Tag>}</div>
                  </Section>
                )}
              </CaseDialog>
            )}
          </Page>
        );
      }}
    </Loaded>
  );
}
