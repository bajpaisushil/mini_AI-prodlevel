import { useMutation, useQueryClient } from "@tanstack/react-query";
import { FileUp, Send, Square, Trash2 } from "lucide-react";
import { type FormEvent, useEffect, useRef, useState } from "react";
import { Link } from "react-router";
import { api, ApiError, data, type Schemas, send, toError, userHeaders } from "@/api/client";
import { useDocuments, useHealth, usePipelines } from "@/api/hooks";
import { ask } from "@/api/stream";
import { Choice, Findings, Loaded, Page, Panel, Problem, Tag } from "@/components/common";
import { isDemo, RecordedQuestions } from "@/components/recorded";
import { sourceId, Sources } from "@/components/sources";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { count, duration, pieces } from "@/lib/format";

type Reply = { pipeline: string; text: string; sources: Schemas["Hit"][]; answer?: Schemas["Answer"]; error?: unknown; state: "waiting" | "active" | "done" };

const EXAMPLES = [
  "How many days of annual leave do full-time employees get?",
  "What does error 1043 on the SensorHub mean?",
  "What is the notice period during probation?",
  "How many offices does the company have in Japan?",
];

export default function Playground() {
  const health = useHealth();
  const pipelines = usePipelines();
  const [question, setQuestion] = useState("");
  const [first, setFirst] = useState("");
  const [second, setSecond] = useState(isDemo ? "light" : "none");
  const [replies, setReplies] = useState<Reply[]>([]);
  const running = useRef<AbortController | null>(null);
  const [busy, setBusy] = useState(false);
  const client = useQueryClient();
  const names = pipelines.data?.map((pipeline) => pipeline.name) ?? [];
  const chosen = first || health.data?.default_pipeline || "";

  useEffect(() => () => running.current?.abort(), []);

  async function submit(event?: FormEvent) {
    event?.preventDefault();
    if (!question.trim() || busy) return;
    const controller = new AbortController();
    running.current = controller;
    setBusy(true);
    const wanted = [chosen, ...(second === "none" ? [] : [second])];
    setReplies(wanted.map((pipeline) => ({ pipeline, text: "", sources: [], state: "waiting" })));
    // One after the other: two answers at once would slow each other down and the times would mean nothing.
    for (const [position, pipeline] of wanted.entries()) {
      const change = (update: (reply: Reply) => Partial<Reply>) =>
        setReplies((all) => all.map((reply, index) => (index === position ? { ...reply, ...update(reply) } : reply)));
      change(() => ({ state: "active" }));
      try {
        for await (const part of ask(question, pipeline, controller.signal)) {
          if (part.type === "retrieved") change(() => ({ sources: part.sources }));
          if (part.type === "text") change((reply) => ({ text: reply.text + part.text }));
          if (part.type === "completed") change(() => ({ answer: part.answer, text: part.answer.text }));
          if (part.type === "error") change(() => ({ error: new ApiError(500, part.code, part.message) }));
        }
      } catch (error) {
        if (!controller.signal.aborted) change(() => ({ error }));
      }
      change(() => ({ state: "done" }));
      if (controller.signal.aborted) break;
    }
    setReplies((all) => all.map((reply) => ({ ...reply, state: "done" })));
    setBusy(false);
    void client.invalidateQueries({ queryKey: ["traces"] });
    void client.invalidateQueries({ queryKey: ["metrics"] });
  }

  return (
    <Page title="RAG playground" about="Ask about your documents. Every answer is written only from the passages below it, and every number in brackets leads to one of them.">
      <div className="grid items-start gap-5 xl:grid-cols-[1fr_22rem]">
        <div className="flex min-w-0 flex-col gap-5">
          <form onSubmit={(event) => void submit(event)} className="rounded-xl border bg-card p-4">
            <Textarea value={question} onChange={(event) => setQuestion(event.target.value)} rows={3} maxLength={4000}
              placeholder="Ask a question about the documents" aria-label="Question"
              onKeyDown={(event) => { if (event.key === "Enter" && !event.shiftKey) { event.preventDefault(); void submit(); } }} />
            <div className="mt-3 flex flex-wrap items-center gap-2">
              <Choice label="Pipeline" value={chosen} onChange={setFirst} options={names} />
              <Choice label="Compare with" value={second} onChange={setSecond} options={["none", ...names.filter((name) => name !== chosen)]} />
              {busy
                ? <Button type="button" variant="outline" className="ml-auto" onClick={() => running.current?.abort()}><Square /> Stop</Button>
                : <Button type="submit" className="ml-auto" disabled={!question.trim() || !chosen}><Send /> Ask</Button>}
            </div>
            <div className="mt-3 flex flex-wrap gap-1.5">
              <RecordedQuestions value={question} onChoose={setQuestion} />
              {!isDemo && EXAMPLES.map((example) => (
                <Button key={example} type="button" size="xs" variant="secondary" className="font-normal" onClick={() => setQuestion(example)}>{example}</Button>
              ))}
            </div>
          </form>
          {replies.length > 0 && (
            <div className={replies.length > 1 ? "grid items-start gap-5 lg:grid-cols-2" : ""}>
              {replies.map((reply) => <ReplyView key={reply.pipeline} reply={reply} />)}
            </div>
          )}
        </div>
        <Documents pipeline={chosen} />
      </div>
    </Page>
  );
}

function ReplyView({ reply }: { reply: Reply }) {
  const { answer, sources } = reply;
  const [focus, setFocus] = useState<number | null>(null);
  const stats = answer?.stats;
  return (
    <Panel title={reply.pipeline}
      action={answer?.trace_id && <Link to={`/inspector/${answer.trace_id}`} className="text-xs underline">Inspect every step</Link>}>
      <div className="flex flex-col gap-4">
        {reply.error ? <Problem error={reply.error} /> : (
          <div className="text-sm leading-relaxed whitespace-pre-wrap" aria-live="polite">
            {pieces(reply.text).map((piece, position) =>
              piece.source && piece.source <= sources.length
                ? <button key={position} type="button" className="mx-0.5 rounded bg-accent px-1 text-xs font-medium hover:bg-chart-1 hover:text-white"
                    onClick={() => { setFocus(piece.source!); document.getElementById(sourceId(reply.pipeline, piece.source!))?.scrollIntoView({ behavior: "smooth", block: "nearest" }); }}>{piece.text}</button>
                : <span key={position}>{piece.source ? `[${piece.text}]` : piece.text}</span>)}
            {reply.state === "waiting" && <span className="text-muted-foreground">Waiting for the other answer, so that both have the computer to themselves.</span>}
            {reply.state === "active" && <span className="text-muted-foreground">{reply.text ? " …" : sources.length ? "Reading the sources …" : "Searching …"}</span>}
            {reply.state === "done" && !answer && <span className="text-muted-foreground">{reply.text ? " (stopped)" : "Stopped before there was an answer."}</span>}
          </div>
        )}
        {answer && (
          <div className="flex flex-wrap gap-1.5 text-xs">
            {answer.blocked && <Tag>blocked by a guardrail</Tag>}
            {answer.abstained && <Tag>says that the documents do not contain it</Tag>}
            {answer.cached && <Tag>from the cache</Tag>}
            {answer.truncated && <Tag>cut off at the length limit</Tag>}
            {(answer.invalid_citations?.length ?? 0) > 0 && <Tag>cites sources that do not exist: {answer.invalid_citations?.join(", ")}</Tag>}
            {stats && <>
              <Tag>{stats.model}</Tag>
              <Tag>first words after {duration(answer.first_text_ms)}</Tag>
              <Tag>{duration(answer.total_ms)} in total</Tag>
              <Tag>read {count(stats.prompt_tokens ?? 0)} tokens, {count(stats.cached_prompt_tokens ?? 0)} of them reused</Tag>
              <Tag>wrote {count(stats.output_tokens ?? 0)}</Tag>
            </>}
          </div>
        )}
        {answer?.route && <p className="text-xs"><span className="font-medium">Model choice: </span>{answer.route.reason}{answer.route.fallback_from && ` (instead of ${answer.route.fallback_from}, which failed)`}</p>}
        {answer && (answer.findings?.length ?? 0) > 0 && <Findings findings={answer.findings ?? []} />}
        {sources.length > 0 && (
          <div>
            <h3 className="mb-2 text-xs font-medium">Sources given to the model</h3>
            <Sources list={reply.pipeline} hits={sources} cited={answer && !answer.cached ? answer.citations?.map((citation) => citation.number) : undefined} focus={focus} />
          </div>
        )}
      </div>
    </Panel>
  );
}

function Documents({ pipeline }: { pipeline: string }) {
  const documents = useDocuments();
  const client = useQueryClient();
  const [readers, setReaders] = useState("");
  const input = useRef<HTMLInputElement>(null);
  const refresh = () => client.invalidateQueries({ queryKey: ["documents"] });
  const upload = useMutation({
    mutationFn: async (file: File) => {
      const form = new FormData();
      form.set("file", file);
      if (pipeline) form.set("pipeline", pipeline);
      for (const reader of readers.split(",").map((each) => each.trim()).filter(Boolean)) form.append("readers", reader);
      const response = await send("/api/documents", { method: "POST", body: form, headers: userHeaders() });
      if (!response.ok) throw await toError(response);
      return (await response.json()) as Schemas["Uploaded"];
    },
    onSettled: () => { if (input.current) input.current.value = ""; void refresh(); },
  });
  const remove = useMutation({
    mutationFn: (id: string) => data(api.DELETE("/api/documents/{document_id}", { params: { path: { document_id: id } } })),
    onSuccess: refresh,
  });
  return (
    <Panel title="Documents you may read" about="PDF, Markdown or text. Nobody else in the list of users sees them unless you say so.">
      <div className="flex flex-col gap-3">
        <div className="grid gap-1.5">
          <Label htmlFor="readers" className="text-xs">Who may read it</Label>
          <Input id="readers" value={readers} onChange={(event) => setReaders(event.target.value)} placeholder="only you, or: everyone, group:support" className="h-8 text-xs" />
        </div>
        <input ref={input} type="file" accept=".pdf,.md,.markdown,.txt" className="hidden" aria-label="File"
          onChange={(event) => { const file = event.target.files?.[0]; if (file) upload.mutate(file); }} />
        <Button variant="outline" size="sm" disabled={upload.isPending} onClick={() => input.current?.click()}>
          <FileUp /> {upload.isPending ? "Reading the file" : "Upload a document"}
        </Button>
        {upload.isError && <Problem error={upload.error} />}
        {upload.data && (
          <p className="text-xs text-muted-foreground">
            {upload.data.created ? `${upload.data.document.title}: split into ${upload.data.chunk_count} passages.` : `${upload.data.document.title} was already here.`}
            {upload.data.document.warnings?.map((warning) => ` ${warning}.`)}
          </p>
        )}
        {remove.isError && <Problem error={remove.error} />}
        <Loaded query={documents} empty={<>No documents yet. Upload one, or run <code>lab demo</code>.</>}>
          {(all) => (
            <ul className="flex flex-col divide-y">
              {all.map((document) => (
                <li key={document.id} className="flex items-start gap-2 py-2">
                  <div className="min-w-0 flex-1">
                    <Link to={`/inspector?document=${document.id}`} className="block truncate text-xs font-medium hover:underline">{document.title}</Link>
                    <div className="text-[11px] text-muted-foreground">by {document.owner_id}, for {document.readers.join(", ")}</div>
                  </div>
                  <Button size="icon-xs" variant="ghost" aria-label={`Delete ${document.title}`} disabled={remove.isPending}
                    onClick={() => { if (confirm(`Delete "${document.title}" and everything that was derived from it?`)) remove.mutate(document.id); }}>
                    <Trash2 />
                  </Button>
                </li>
              ))}
            </ul>
          )}
        </Loaded>
      </div>
    </Panel>
  );
}

