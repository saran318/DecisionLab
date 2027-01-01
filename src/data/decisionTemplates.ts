import { createDecisionId, type Criterion, type Draft } from "../decisionState";

export type TemplateCriterion = Criterion & {
  suggestedWeight: number;
  measurement: string;
};

export type DecisionTemplate = {
  id: string;
  name: string;
  description: string;
  suggestedTitle: string;
  icon: "Laptop" | "GraduationCap" | "Code2" | "BriefcaseBusiness" | "Smartphone";
  criteria: readonly TemplateCriterion[];
};

export const DECISION_TEMPLATES: readonly DecisionTemplate[] = [
  {
    id: "laptop-comparison",
    name: "Laptop Comparison",
    description: "Compare laptops based on price, performance, battery life and everyday usability.",
    suggestedTitle: "Choose the best laptop",
    icon: "Laptop",
    criteria: [
      { name: "Price", direction: "lower_is_better", suggestedWeight: 3, measurement: "Consistent currency" },
      { name: "Performance", direction: "higher_is_better", suggestedWeight: 3, measurement: "Consistent benchmark or 1–10 rating" },
      { name: "Battery Life", direction: "higher_is_better", suggestedWeight: 2, measurement: "Hours" },
      { name: "Portability", direction: "higher_is_better", suggestedWeight: 1, measurement: "1–10 rating" },
      { name: "Display Quality", direction: "higher_is_better", suggestedWeight: 1, measurement: "1–10 rating" },
    ],
  },
  {
    id: "college-selection",
    name: "College Selection",
    description: "Compare colleges according to academic preferences, affordability and accessibility.",
    suggestedTitle: "Choose the best college",
    icon: "GraduationCap",
    criteria: [
      { name: "Academic Quality", direction: "higher_is_better", suggestedWeight: 3, measurement: "1–10 rating" },
      { name: "Tuition Fees", direction: "lower_is_better", suggestedWeight: 2, measurement: "Annual fees in consistent currency" },
      { name: "Placement Opportunities", direction: "higher_is_better", suggestedWeight: 2, measurement: "Consistent percentage or rating" },
      { name: "Travel Distance", direction: "lower_is_better", suggestedWeight: 1, measurement: "Kilometres" },
      { name: "Course Suitability", direction: "higher_is_better", suggestedWeight: 2, measurement: "1–10 rating" },
    ],
  },
  {
    id: "tech-stack-selection",
    name: "Technology Stack Selection",
    description: "Compare technologies based on development requirements, experience and long-term maintenance.",
    suggestedTitle: "Choose a technology stack",
    icon: "Code2",
    criteria: [
      { name: "Development Speed", direction: "higher_is_better", suggestedWeight: 3, measurement: "1–10 rating" },
      { name: "Learning Difficulty", direction: "lower_is_better", suggestedWeight: 2, measurement: "1–10 rating" },
      { name: "Maintainability", direction: "higher_is_better", suggestedWeight: 2, measurement: "1–10 rating" },
      { name: "Ecosystem Support", direction: "higher_is_better", suggestedWeight: 2, measurement: "1–10 rating" },
      { name: "Performance", direction: "higher_is_better", suggestedWeight: 1, measurement: "Consistent benchmark or rating" },
    ],
  },
  {
    id: "job-offer-comparison",
    name: "Job Offer Comparison",
    description: "Compare employment opportunities according to compensation, career development and personal preferences.",
    suggestedTitle: "Compare job offers",
    icon: "BriefcaseBusiness",
    criteria: [
      { name: "Salary", direction: "higher_is_better", suggestedWeight: 3, measurement: "Annual compensation in consistent currency" },
      { name: "Career Growth", direction: "higher_is_better", suggestedWeight: 3, measurement: "1–10 rating" },
      { name: "Work-Life Balance", direction: "higher_is_better", suggestedWeight: 2, measurement: "1–10 rating" },
      { name: "Commute Time", direction: "lower_is_better", suggestedWeight: 1, measurement: "Minutes" },
      { name: "Job Stability", direction: "higher_is_better", suggestedWeight: 1, measurement: "1–10 rating" },
    ],
  },
  {
    id: "smartphone-comparison",
    name: "Smartphone Comparison",
    description: "Compare smartphones based on budget, performance and daily usage requirements.",
    suggestedTitle: "Choose the best smartphone",
    icon: "Smartphone",
    criteria: [
      { name: "Price", direction: "lower_is_better", suggestedWeight: 3, measurement: "Consistent currency" },
      { name: "Performance", direction: "higher_is_better", suggestedWeight: 2, measurement: "Consistent benchmark or rating" },
      { name: "Camera Quality", direction: "higher_is_better", suggestedWeight: 2, measurement: "1–10 rating" },
      { name: "Battery Life", direction: "higher_is_better", suggestedWeight: 2, measurement: "Hours" },
      { name: "Display Quality", direction: "higher_is_better", suggestedWeight: 1, measurement: "1–10 rating" },
    ],
  },
];

/**
 * Create an independent, unapproved Draft copy from a built-in template.
 * Alternatives and evaluation values are intentionally left empty.
 */
export function instantiateTemplateDraft(template: DecisionTemplate): Draft {
  const criteria: Criterion[] = template.criteria.map((c) => ({
    name: c.name,
    direction: c.direction,
  }));
  const weights: Record<string, number> = {};
  for (const c of template.criteria) {
    weights[c.name] = Number(c.suggestedWeight);
  }
  return {
    decision_id: createDecisionId(),
    title: template.suggestedTitle,
    description: template.description,
    options: ["", ""],
    criteria,
    values: {},
    weights,
  };
}
