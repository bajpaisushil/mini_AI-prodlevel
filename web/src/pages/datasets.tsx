import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Download, FileUp, Plus, Trash2 } from "lucide-react";
import { type ReactNode, useRef, useState } from "react";
import { api, data, type Schemas } from "@/api/client";
import { useUsers } from "@/api/hooks";
import { Choice, Empty, Loaded, Page, Panel, Problem, Tag } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Textarea } from "@/components/ui/textarea";
import { download } from "@/lib/download";
import { fromForm, toForm } from "@/lib/cases";
import { count, label } from "@/lib/format";

type Case = Schemas["Case"];

const CATEGORIES: Case["category"][] = ["single_fact", "paraphrase", "table_lookup", "identifier", "conflicting_versions", "reasoning", "multi_step", "multi_fact", "access_control", "unanswerable"];
const NEW: Case = {
  id: "", question: "", category: "single_fact", split: "dev", user: "alice", reference: "", facts: [], must_include: [], must_not_include: [], origin: "manual", reviewed: true,
};

export default function Datasets() {
  const sets = useQuery({ queryKey: ["datasets"], queryFn: () => data(api.GET("/api/datasets")) });
  const [chosen, setChosen] = useState("");
  return (
    <Page title="Dataset manager" about="Test questions with known answers. The version is a fingerprint of the content, so a result always names exactly the questions it was measured with.">
      <Loaded query={sets} empty="There is no dataset yet.">
        {(all) => {
          const name = chosen || all[0]!.name;
          return <Dataset key={name} name={name} choice={<Choice label="Dataset" value={name} onChange={setChosen} options={all.map((set) => ({ value: set.name, label: `${set.name} (${set.cases})` }))} />} />;
        }}
      </Loaded>
    </Page>
  );
}

function Dataset({ name, choice }: { name: string; choice: ReactNode }) {
  const client = useQueryClient();
  const query = useQuery({ queryKey: ["dataset", name], queryFn: () => data(api.GET("/api/datasets/{name}", { params: { path: { name } } })) });
  const [search, setSearch] = useState("");
  const [category, setCategory] = useState("all");
  const [split, setSplit] = useState("all");
  const [editing, setEditing] = useState<Case | null>(null);
  const input = useRef<HTMLInputElement>(null);
  const changed = (set: Schemas["Dataset"]) => {
    client.setQueryData(["dataset", name], set);
    void client.invalidateQueries({ queryKey: ["datasets"] });
    setEditing(null);
  };
  const add = useMutation({
    mutationFn: async (file: File) => data(api.POST("/api/datasets/{name}/import", { params: { path: { name } }, body: { jsonl: await file.text() } })),
    onSuccess: changed,
    onSettled: () => { if (input.current) input.current.value = ""; },
  });
  return (
    <Loaded query={query}>
      {(set) => {
        const words = search.toLowerCase().split(/\s+/).filter(Boolean);
        const visible = set.cases.filter((each) =>
          (category === "all" || each.category === category) && (split === "all" || each.split === split) &&
          words.every((word) => `${each.id} ${each.question} ${each.reference}`.toLowerCase().includes(word)));
        return (
          <Panel title={`${set.name}, version ${set.version}`} about={`${count(set.cases.length)} questions. Tune on "dev", report on "test".`}>
            <div className="flex flex-col gap-3">
              <div className="flex flex-wrap items-center gap-2">
                {choice}
                <Input value={search} onChange={(event) => setSearch(event.target.value)} placeholder="Search" aria-label="Search" className="h-7 w-48 text-xs" />
                <Choice label="Category" value={category} onChange={setCategory} options={[{ value: "all", label: "all" }, ...CATEGORIES.map((each) => ({ value: each, label: label(each) }))]} />
                <Choice label="Split" value={split} onChange={setSplit} options={["all", "dev", "test"]} />
                <span className="text-xs text-muted-foreground">{visible.length} shown</span>
                <div className="ml-auto flex gap-2">
                  <Button size="sm" onClick={() => setEditing(NEW)}><Plus /> New question</Button>
                  <input ref={input} type="file" accept=".jsonl" className="hidden" aria-label="JSONL file" onChange={(event) => { const file = event.target.files?.[0]; if (file) add.mutate(file); }} />
                  <Button size="sm" variant="outline" disabled={add.isPending} onClick={() => input.current?.click()}><FileUp /> Import</Button>
                  <Button size="sm" variant="outline" onClick={() => void download(`/api/datasets/${name}/export`, `${name}.jsonl`)}><Download /> Export</Button>
                </div>
              </div>
              {add.isError && <Problem error={add.error} />}
              {visible.length === 0 ? <Empty>No question matches.</Empty> : (
                <Table>
                  <TableHeader><TableRow><TableHead>Question</TableHead><TableHead>Expected</TableHead><TableHead>Category</TableHead><TableHead>Asked by</TableHead><TableHead>Split</TableHead></TableRow></TableHeader>
                  <TableBody>
                    {visible.map((each) => (
                      <TableRow key={each.id}>
                        <TableCell className="max-w-sm whitespace-normal">
                          <button type="button" className="text-left text-xs hover:underline" onClick={() => setEditing(each)}>{each.question}</button>
                          <div className="flex items-center gap-1.5 text-[11px] text-muted-foreground">{each.id}{!each.reviewed && <Tag>not reviewed</Tag>}</div>
                        </TableCell>
                        <TableCell className="max-w-xs text-xs whitespace-normal text-muted-foreground">{each.reference}</TableCell>
                        <TableCell className="text-xs">{label(each.category)}</TableCell>
                        <TableCell className="text-xs">{each.user}</TableCell>
                        <TableCell className="text-xs">{each.split}</TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              )}
            </div>
            {editing && <Editor dataset={name} original={editing} onSaved={changed} onClose={() => setEditing(null)} />}
          </Panel>
        );
      }}
    </Loaded>
  );
}

function Editor({ dataset, original, onSaved, onClose }: { dataset: string; original: Case; onSaved: (set: Schemas["Dataset"]) => void; onClose: () => void }) {
  const users = useUsers();
  const [form, setForm] = useState(() => toForm(original));
  const set = <K extends keyof typeof form>(name: K, value: (typeof form)[K]) => setForm((all) => ({ ...all, [name]: value }));
  const save = useMutation({
    mutationFn: () => {
      const body = fromForm(form);
      return data(api.PUT("/api/datasets/{name}/cases/{case_id}", { params: { path: { name: dataset, case_id: body.id }, query: { new: !original.id } }, body }));
    },
    onSuccess: onSaved,
  });
  const remove = useMutation({
    mutationFn: () => data(api.DELETE("/api/datasets/{name}/cases/{case_id}", { params: { path: { name: dataset, case_id: original.id } } })),
    onSuccess: onSaved,
  });
  const area = (name: "question" | "reference" | "facts" | "must_include" | "must_not_include", title: string, hint: string, rows = 2) => (
    <Label className="flex flex-col items-start gap-1 text-xs">{title}
      <Textarea rows={rows} value={form[name]} onChange={(event) => set(name, event.target.value)} className="text-xs font-normal" />
      <span className="font-normal text-muted-foreground">{hint}</span>
    </Label>
  );
  return (
    <Dialog open onOpenChange={(open) => { if (!open) onClose(); }}>
      <DialogContent className="max-h-[88vh] overflow-y-auto sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>{original.id || "New question"}</DialogTitle>
          <DialogDescription>Saving is refused if a quote does not occur in its document, so a test case cannot expect something that is written nowhere.</DialogDescription>
        </DialogHeader>
        <div className="flex flex-col gap-3">
          {!original.id && <Label className="flex flex-col items-start gap-1 text-xs">Name<Input value={form.id} onChange={(event) => set("id", event.target.value)} placeholder="for example parking-at-night" className="h-8 text-xs font-normal" /></Label>}
          {area("question", "Question", "As a person would type it.")}
          <div className="flex flex-wrap gap-2">
            <Choice label="Category" value={form.category} onChange={(value) => set("category", value as Case["category"])} options={CATEGORIES.map((each) => ({ value: each, label: label(each) }))} />
            <Choice label="Asked by" value={form.user} onChange={(value) => set("user", value)} options={users.data?.map((user) => user.id) ?? [form.user]} />
            <Choice label="Split" value={form.split} onChange={(value) => set("split", value as Case["split"])} options={["dev", "test"]} />
            <Label className="gap-1.5 text-xs font-normal"><Switch size="sm" checked={form.reviewed} onCheckedChange={(value) => set("reviewed", value)} /> reviewed</Label>
          </div>
          {area("reference", "Expected answer", "Leave empty if the documents do not contain it.")}
          {area("facts", "Evidence", "One quote per line, as file: exact words. The same fact in several places: separate them with ||. A line break inside a quote is written as ⏎.", 3)}
          {area("must_include", "The answer must contain", "One requirement per line. Alternatives are separated by |, for example 26 | twenty-six.")}
          {area("must_not_include", "The answer must not contain", "One per line.")}
          <div className="flex flex-col gap-1">
            <Choice label="If it starts with yes or no, it must be" value={form.yes_or_no ?? "any"} onChange={(value) => set("yes_or_no", value === "any" ? null : value as "yes" | "no")} options={["any", "yes", "no"]} />
            <span className="text-xs text-muted-foreground">Words alone do not notice when “no, nothing is lost” is wrong and “yes, it is lost” is right.</span>
          </div>
          {save.isError && <Problem title="Not saved" error={save.error} />}
          {remove.isError && <Problem error={remove.error} />}
          <div className="flex justify-between">
            {original.id ? <Button variant="ghost" size="sm" disabled={remove.isPending} onClick={() => { if (confirm(`Delete the question "${original.id}"?`)) remove.mutate(); }}><Trash2 /> Delete</Button> : <span />}
            <Button size="sm" disabled={save.isPending || !form.id.trim() || !form.question.trim()} onClick={() => save.mutate()}>Save</Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}
