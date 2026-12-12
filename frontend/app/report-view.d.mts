export function reportHref(report: {
  report_id: string;
  analysis_type?: string;
  result?: Record<string, unknown> | null;
}): string;
export function isRetailResult(result: unknown): boolean;
export function createOperationGate(): {
  begin(): { id: number; signal: AbortSignal };
  current(): { id: number; signal: AbortSignal } | null;
  isCurrent(id: number): boolean;
  cancel(): void;
};
export function abortableDelay(milliseconds: number, signal?: AbortSignal): Promise<void>;
export function directionText(
  comparison: { statistical_direction_status: string; contrast_type: string },
  outcome: string,
): string;
export function goalText(
  comparison: { business_goal_status: string; contrast_type: string },
  configured: boolean,
): string;
export function experimentNarrative(summary: {
  primary_outcome: { name: string; business_goal_configured?: boolean };
  comparisons: Array<{
    treatment_arm: string;
    control_arm: string;
    contrast_type: string;
    statistical_direction_status: string;
    business_goal_status: string;
  }>;
}): string;
export function reportFormValues(report: {
  configuration?: { analysis?: Record<string, unknown> };
  result?: { primary_outcome?: { name?: string; minimum_effect_per_person?: number | null } } | null;
}): {
  outcome: "spend" | "conversion" | "visit";
  threshold: string;
  marginPercent: string;
  marginSource: string;
  mensCost: string;
  mensCostSource: string;
  womensCost: string;
  womensCostSource: string;
};
