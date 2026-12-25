import {
  Activity, Database, FlaskConical, Gauge, LayoutDashboard, type LucideIcon, MessageSquareText, Route, Scale, ShieldAlert, ShieldCheck, Workflow,
} from "lucide-react";
import type { ComponentType } from "react";

type Page = {
  path: string;
  /** More addresses that show the same page, for links to one thing on it. */
  routes?: string[];
  name: string;
  group: "Use" | "Measure" | "Protect" | "Operate";
  icon: LucideIcon;
  load: () => Promise<{ default: ComponentType }>;
};

export const PAGES: Page[] = [
  { path: "/", name: "Overview", group: "Use", icon: LayoutDashboard, load: () => import("./overview") },
  { path: "/playground", name: "RAG playground", group: "Use", icon: MessageSquareText, load: () => import("./playground") },
  { path: "/inspector", routes: ["/inspector/:id"], name: "Pipeline inspector", group: "Use", icon: Workflow, load: () => import("./inspector") },
  { path: "/evaluation", routes: ["/evaluation/:id"], name: "Evaluation lab", group: "Measure", icon: FlaskConical, load: () => import("./evaluation") },
  { path: "/judge", name: "Judge studio", group: "Measure", icon: Scale, load: () => import("./judge") },
  { path: "/datasets", name: "Dataset manager", group: "Measure", icon: Database, load: () => import("./datasets") },
  { path: "/security", routes: ["/security/:id"], name: "Security lab", group: "Protect", icon: ShieldAlert, load: () => import("./security") },
  { path: "/guardrails", name: "Guardrails", group: "Protect", icon: ShieldCheck, load: () => import("./guardrails") },
  { path: "/router", name: "Model router", group: "Operate", icon: Route, load: () => import("./router") },
  { path: "/benchmarks", name: "Inference benchmarks", group: "Operate", icon: Gauge, load: () => import("./benchmarks") },
  { path: "/observability", name: "Observability", group: "Operate", icon: Activity, load: () => import("./observability") },
];
