import { cn } from "cn";
import type { Schemas } from "@/api/client";

/** Two lists can be on one page, so the address of a source needs the name of its list. */
export const sourceId = (list: string, number: number) => `source-${list}-${number}`;

/** The passages a model was given, with the ranks and scores that brought them here. */
export function Sources({ list, hits, cited, focus, numbered = true }: {
  list: string; hits: Schemas["Hit"][]; cited?: number[]; focus?: number | null; numbered?: boolean;
}) {
  if (!hits.length) return <p className="text-xs text-muted-foreground">No passage was used.</p>;
  return (
    <ol className="flex flex-col gap-2">
      {hits.map((hit, position) => {
        const number = position + 1;
        const unused = cited && !cited.includes(number);
        return (
          <li key={hit.chunk.id} id={sourceId(list, number)} className={cn("rounded-lg border p-3", focus === number && "ring-2 ring-chart-1", unused && "opacity-70")}>
            <div className="flex flex-wrap items-baseline gap-x-2 text-xs">
              {numbered && <span className="font-semibold tabular-nums">[{number}]</span>}
              <span className="font-medium">{hit.document_title}</span>
              {hit.chunk.heading && <span className="text-muted-foreground">{hit.chunk.heading}</span>}
              {hit.chunk.page != null && <span className="text-muted-foreground">page {hit.chunk.page}</span>}
              {cited && <span className="ml-auto text-muted-foreground">{unused ? "not cited" : "cited"}</span>}
            </div>
            <p className="mt-1.5 max-h-40 overflow-auto text-xs leading-relaxed whitespace-pre-wrap">{hit.chunk.text}</p>
            <Scores hit={hit} />
          </li>
        );
      })}
    </ol>
  );
}

function Scores({ hit }: { hit: Schemas["Hit"] }) {
  const parts = [
    hit.dense_rank != null && `meaning: rank ${hit.dense_rank}, similarity ${hit.dense_score?.toFixed(3)}`,
    hit.lexical_rank != null && `words: rank ${hit.lexical_rank}, score ${hit.lexical_score?.toFixed(1)}`,
    hit.dense_rank != null && hit.lexical_rank != null && `combined ${hit.fused_score?.toFixed(4)}`,
    hit.rerank_score != null && `reranker ${hit.rerank_score.toFixed(2)}`,
  ].filter(Boolean);
  return <div className="mt-2 text-[11px] text-muted-foreground tabular-nums">{parts.join(" · ")} · characters {hit.chunk.start}–{hit.chunk.end}</div>;
}
