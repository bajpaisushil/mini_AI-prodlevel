/** Only for the online demo: what it is, and which questions it can answer. The normal interface contains none of this. */
import { useQuery } from "@tanstack/react-query";
import { useEffect } from "react";
import { currentUser } from "@/api/client";
import { QUESTION } from "@/lib/examples";

const PROJECT = "https://github.com/bajpaisushil/mini_AI-prodlevel";

export const isDemo = import.meta.env.MODE === "demo";

const useRecording = () => {
  const user = currentUser.get();
  return useQuery({ queryKey: ["recording", user], queryFn: async () => (await import("@/api/demo")).recordingFor(user) });
};

export function DemoNotice() {
  const recording = useRecording();
  const day = recording.data && new Date(recording.data.recorded_at).toLocaleDateString("en-GB", { day: "numeric", month: "long", year: "numeric" });
  return (
    <span className="text-xs text-muted-foreground">
      <b className="font-medium text-foreground">Online demo.</b> Recorded on a laptop{day && ` on ${day}`}, no model is running here.{" "}
      <a href={`${PROJECT}#quickstart`} target="_blank" rel="noreferrer" className="underline">Run it yourself</a>
    </span>
  );
}

function Questions({ value, onChoose }: { value: string; onChoose: (question: string) => void }) {
  const questions = useRecording().data?.questions;
  useEffect(() => {
    if (questions?.length && !value) onChoose(questions.includes(QUESTION) ? QUESTION : questions[0]!);
    // Only when the page opens: whoever empties the field wants to type something.
  }, [questions]);
  if (!questions) return null;
  if (!questions.length) return <p className="text-xs text-muted-foreground">No question was recorded for this user. Choose another one in the top right corner.</p>;
  return (
    <label className="flex w-full min-w-0 items-center gap-2 text-xs text-muted-foreground">
      <span className="shrink-0">{questions.length} recorded questions</span>
      <select value={questions.includes(value) ? value : ""} onChange={(event) => onChoose(event.target.value)}
        className="h-7 w-full min-w-0 rounded-md border bg-background px-2 text-foreground">
        <option value="" disabled>Choose one</option>
        {questions.map((question) => <option key={question}>{question}</option>)}
      </select>
    </label>
  );
}

/** The demo cannot answer just any question, so it offers those that it can. */
export const RecordedQuestions = import.meta.env.MODE === "demo" ? Questions : () => null;
