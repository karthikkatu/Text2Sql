import { buildApiUrl } from '@/config/api';

/**
 * Evaluation Service
 * Reads the Spider benchmark summary written by `python -m evaluation.report`.
 */

export type Difficulty = 'easy' | 'medium' | 'hard' | 'extra';

export interface MethodResult {
  method: string;
  name: string;
  family: 'check' | 'classical' | 'llm';
  description: string;
  n: number;
  complete: boolean;
  execution_accuracy: number;
  validity: number;
  by_difficulty: Record<Difficulty, { n: number; ex: number | null }>;
  avg_llm_calls: number;
  avg_prompt_tokens: number;
  avg_completion_tokens: number;
  latency_p50_s: number | null;
  latency_p95_s: number | null;
  off_topic_refusals: number;
  method_errors: number;
}

export interface Hypothesis {
  statement: string;
  comparison: string;
  n: number;
  delta: number;
  ci95: [number, number];
  b_only_correct: number;
  a_only_correct: number;
  supported: boolean;
}

export interface LabelResult {
  model: string;
  cv_f1_mean: number;
  cv_f1_std: number;
  dev: { f1?: number; macro_f1?: number; precision?: number; recall?: number; accuracy: number };
  dev_majority_baseline_accuracy: number;
}

export interface EvaluationSummary {
  generated_at: string;
  benchmark: string;
  sample: { n: number; seed: number; strata: Record<Difficulty, number> };
  metric: string;
  methods: MethodResult[];
  hypothesis: Hypothesis | null;
  structure_classifier: {
    train_questions: number;
    dev_questions: number;
    cv: string;
    features: string;
    labels: Record<string, LabelResult>;
  } | null;
}

export class EvaluationService {
  /** Returns the summary, or null when no results have been built yet. */
  static async getResults(): Promise<EvaluationSummary | null> {
    const response = await fetch(buildApiUrl('/evaluation/results'));
    if (response.status === 404) return null;
    if (!response.ok) throw new Error(`Failed to load results (${response.status})`);
    return response.json();
  }
}
