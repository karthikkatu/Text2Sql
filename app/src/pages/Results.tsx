import { useEffect, useState } from "react";
import { useNavigate } from "react-router";
import { ArrowLeft, Loader2, RefreshCw } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import Sidebar from "@/components/layout/Sidebar";
import { EvaluationService } from "@/services/evaluation";
import type { Difficulty, EvaluationSummary, MethodResult } from "@/services/evaluation";

const DIFFICULTIES: Difficulty[] = ["easy", "medium", "hard", "extra"];

const pct = (x: number | null | undefined, digits = 1) =>
  x === null || x === undefined ? "–" : `${(x * 100).toFixed(digits)}%`;

const signedPct = (x: number) => `${x >= 0 ? "+" : ""}${(x * 100).toFixed(1)}`;

const familyBadge: Record<MethodResult["family"], { label: string; className: string }> = {
  check: { label: "Sanity check", className: "bg-muted text-muted-foreground hover:bg-muted" },
  classical: { label: "Classical", className: "bg-amber-600 hover:bg-amber-700" },
  llm: { label: "LLM", className: "bg-purple-600 hover:bg-purple-700" },
};

/** Accuracy with a thin bar, so the table reads at a glance during a demo. */
const AccuracyCell = ({ value, best }: { value: number | null; best: boolean }) => (
  <div className="flex flex-col gap-1 min-w-[4.5rem]">
    <span className={`tabular-nums ${best ? "font-semibold text-foreground" : ""}`}>{pct(value)}</span>
    <div className="h-1 w-full rounded bg-muted">
      <div className="h-1 rounded bg-purple-600" style={{ width: `${Math.max(0, (value ?? 0) * 100)}%` }} />
    </div>
  </div>
);

const Results = () => {
  const navigate = useNavigate();
  const [summary, setSummary] = useState<EvaluationSummary | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = async () => {
    setLoading(true);
    setError(null);
    try {
      setSummary(await EvaluationService.getResults());
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load results");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void load();
  }, []);

  const methods = summary?.methods.filter((m) => m.family !== "check") ?? [];
  const sanity = summary?.methods.find((m) => m.family === "check");
  const bestEx = Math.max(0, ...methods.map((m) => m.execution_accuracy));
  const bestByDiff = Object.fromEntries(
    DIFFICULTIES.map((d) => [d, Math.max(0, ...methods.map((m) => m.by_difficulty[d]?.ex ?? 0))]),
  ) as Record<Difficulty, number>;
  const hyp = summary?.hypothesis;
  const sc = summary?.structure_classifier;

  return (
    <div className="flex h-screen bg-background text-foreground overflow-hidden">
      <Sidebar />
      <div className="flex flex-1 flex-col overflow-hidden md:ml-16">
        <header className="border-b border-border bg-background">
          <div className="flex items-center justify-between gap-4 p-4 md:p-6">
            <div className="flex items-center gap-3 min-w-0">
              <Button variant="ghost" size="icon" onClick={() => navigate("/")} aria-label="Back to chat">
                <ArrowLeft className="h-5 w-5" />
              </Button>
              <div className="min-w-0">
                <h1 className="text-xl font-semibold">Benchmark results</h1>
                <p className="text-sm text-muted-foreground truncate">
                  {summary
                    ? `${summary.benchmark} · stratified sample of ${summary.sample.n} questions (seed ${summary.sample.seed})`
                    : "Spider 1.0 dev"}
                </p>
              </div>
            </div>
            <Button variant="outline" size="sm" onClick={() => void load()} disabled={loading} data-testid="results-refresh">
              <RefreshCw className={`h-4 w-4 mr-2 ${loading ? "animate-spin" : ""}`} />
              Refresh
            </Button>
          </div>
        </header>

        <main className="flex-1 overflow-y-auto p-4 md:p-6">
          <div className="mx-auto max-w-6xl space-y-6">
            {loading && !summary && (
              <div className="flex items-center gap-2 text-muted-foreground">
                <Loader2 className="h-4 w-4 animate-spin" /> Loading results…
              </div>
            )}
            {error && <p className="text-destructive">{error}</p>}
            {!loading && !error && !summary && (
              <Card>
                <CardHeader>
                  <CardTitle>No results yet</CardTitle>
                  <CardDescription>
                    Run the evaluation, then <code>uv run python -m evaluation.report</code>, and refresh.
                  </CardDescription>
                </CardHeader>
              </Card>
            )}

            {summary && (
              <>
                {methods.length > 0 && (
                  <div className="grid gap-4 sm:grid-cols-3">
                    {methods.slice(0, 3).map((m) => (
                      <Card key={m.method}>
                        <CardHeader className="pb-2">
                          <CardDescription>{m.name}</CardDescription>
                          <CardTitle className="text-3xl tabular-nums">{pct(m.execution_accuracy)}</CardTitle>
                        </CardHeader>
                        <CardContent className="text-xs text-muted-foreground">
                          execution accuracy · {m.avg_llm_calls} LLM calls/question
                        </CardContent>
                      </Card>
                    ))}
                  </div>
                )}

                <Card>
                  <CardHeader>
                    <CardTitle>Execution accuracy by method</CardTitle>
                    <CardDescription>{summary.metric}</CardDescription>
                  </CardHeader>
                  <CardContent>
                    <Table data-testid="results-table">
                      <TableHeader>
                        <TableRow>
                          <TableHead>Method</TableHead>
                          <TableHead>Overall</TableHead>
                          {DIFFICULTIES.map((d) => (
                            <TableHead key={d} className="capitalize">
                              {d} <span className="text-xs font-normal">({summary.sample.strata[d]})</span>
                            </TableHead>
                          ))}
                          <TableHead>Valid SQL</TableHead>
                          <TableHead className="text-right">LLM calls</TableHead>
                          <TableHead className="text-right">Tokens</TableHead>
                          <TableHead className="text-right">Latency p50 / p95</TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {methods.map((m) => (
                          <TableRow key={m.method}>
                            <TableCell className="min-w-[14rem]">
                              <div className="flex items-center gap-2">
                                <span className="font-medium">{m.name}</span>
                                <Badge className={familyBadge[m.family].className}>{familyBadge[m.family].label}</Badge>
                              </div>
                              <p className="text-xs text-muted-foreground mt-1">{m.description}</p>
                              {!m.complete && (
                                <p className="text-xs text-amber-600 mt-1">
                                  Partial: {m.n} of {summary.sample.n} questions
                                </p>
                              )}
                            </TableCell>
                            <TableCell>
                              <AccuracyCell value={m.execution_accuracy} best={m.execution_accuracy === bestEx} />
                            </TableCell>
                            {DIFFICULTIES.map((d) => (
                              <TableCell key={d}>
                                <AccuracyCell
                                  value={m.by_difficulty[d]?.ex ?? null}
                                  best={(m.by_difficulty[d]?.ex ?? -1) === bestByDiff[d]}
                                />
                              </TableCell>
                            ))}
                            <TableCell className="tabular-nums">{pct(m.validity)}</TableCell>
                            <TableCell className="text-right tabular-nums">{m.avg_llm_calls}</TableCell>
                            <TableCell className="text-right tabular-nums">
                              {Math.round(m.avg_prompt_tokens + m.avg_completion_tokens).toLocaleString()}
                            </TableCell>
                            <TableCell className="text-right tabular-nums whitespace-nowrap">
                              {m.latency_p50_s?.toFixed(2)}s / {m.latency_p95_s?.toFixed(2)}s
                            </TableCell>
                          </TableRow>
                        ))}
                      </TableBody>
                    </Table>
                    {sanity && (
                      <p className="mt-3 text-xs text-muted-foreground">
                        Sanity check: gold SQL scored against itself gives {pct(sanity.execution_accuracy)} on{" "}
                        {sanity.n} questions. Token and latency figures for LLM methods are per question.
                      </p>
                    )}
                  </CardContent>
                </Card>

                {hyp && (
                  <Card>
                    <CardHeader>
                      <CardTitle>Pre-registered hypothesis</CardTitle>
                      <CardDescription>{hyp.statement}</CardDescription>
                    </CardHeader>
                    <CardContent className="space-y-2 text-sm">
                      <p>
                        Difference (pipeline − variant A):{" "}
                        <span className="font-semibold tabular-nums">{signedPct(hyp.delta)} points</span>, 95% paired
                        bootstrap CI{" "}
                        <span className="tabular-nums">
                          [{signedPct(hyp.ci95[0])}, {signedPct(hyp.ci95[1])}]
                        </span>{" "}
                        over {hyp.n} questions.
                      </p>
                      <p className="text-muted-foreground">
                        Pipeline right where variant A was wrong: {hyp.b_only_correct}. Variant A right where the
                        pipeline was wrong: {hyp.a_only_correct}.
                      </p>
                      <Badge className={hyp.supported ? "bg-green-600 hover:bg-green-700" : "bg-muted text-foreground hover:bg-muted"}>
                        {hyp.supported ? "Supported (≥ +5 points)" : "Not supported at +5 points"}
                      </Badge>
                    </CardContent>
                  </Card>
                )}

                {sc && (
                  <Card>
                    <CardHeader>
                      <CardTitle>Classical structure classifiers</CardTitle>
                      <CardDescription>
                        Predicting the query sketch from the question alone. Trained on {sc.train_questions.toLocaleString()} train
                        questions ({sc.cv}), scored on all {sc.dev_questions.toLocaleString()} dev questions. Features: {sc.features}.
                      </CardDescription>
                    </CardHeader>
                    <CardContent>
                      <Table>
                        <TableHeader>
                          <TableRow>
                            <TableHead>Label</TableHead>
                            <TableHead>Model</TableHead>
                            <TableHead className="text-right">CV F1 (train)</TableHead>
                            <TableHead className="text-right">Dev F1</TableHead>
                            <TableHead className="text-right">Dev precision / recall</TableHead>
                            <TableHead className="text-right">Dev accuracy</TableHead>
                            <TableHead className="text-right">Majority baseline</TableHead>
                          </TableRow>
                        </TableHeader>
                        <TableBody>
                          {Object.entries(sc.labels).map(([label, r]) => (
                            <TableRow key={label}>
                              <TableCell className="font-medium">
                                {label.replace("_", " ")}
                                {r.dev.macro_f1 !== undefined && (
                                  <span className="text-xs text-muted-foreground"> (macro F1)</span>
                                )}
                              </TableCell>
                              <TableCell className="text-muted-foreground">{r.model.replace("_", " ")}</TableCell>
                              <TableCell className="text-right tabular-nums">
                                {r.cv_f1_mean.toFixed(3)} ± {r.cv_f1_std.toFixed(3)}
                              </TableCell>
                              <TableCell className="text-right tabular-nums font-medium">
                                {(r.dev.f1 ?? r.dev.macro_f1 ?? 0).toFixed(3)}
                              </TableCell>
                              <TableCell className="text-right tabular-nums">
                                {r.dev.precision !== undefined
                                  ? `${r.dev.precision.toFixed(3)} / ${r.dev.recall?.toFixed(3)}`
                                  : "–"}
                              </TableCell>
                              <TableCell className="text-right tabular-nums">{pct(r.dev.accuracy)}</TableCell>
                              <TableCell className="text-right tabular-nums text-muted-foreground">
                                {pct(r.dev_majority_baseline_accuracy)}
                              </TableCell>
                            </TableRow>
                          ))}
                        </TableBody>
                      </Table>
                    </CardContent>
                  </Card>
                )}

                <p className="text-xs text-muted-foreground">
                  Generated {new Date(summary.generated_at).toLocaleString()}.
                </p>
              </>
            )}
          </div>
        </main>
      </div>
    </div>
  );
};

export default Results;
