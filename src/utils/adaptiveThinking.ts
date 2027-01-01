import { DECISION_TEMPLATES } from "../data/decisionTemplates";

export type ThinkingCategory =
  | "general"
  | "financial"
  | "career"
  | "technology"
  | "shopping"
  | "travel"
  | "personal";

export type ThinkingContextInput = {
  prompt?: string;
  title?: string;
  description?: string;
  options?: string[];
  criteria?: string[];
};

export const THINKING_WORDS: Record<ThinkingCategory, readonly string[]> = {
  general: [
    "Thinking...",
    "Weighing...",
    "Comparing...",
    "Evaluating...",
    "Reflecting...",
    "Considering...",
  ],
  financial: [
    "Budgeting...",
    "Estimating...",
    "Calculating...",
    "Balancing...",
  ],
  career: [
    "Exploring...",
    "Forecasting...",
    "Aligning...",
    "Assessing...",
  ],
  technology: [
    "Analyzing...",
    "Comparing...",
    "Evaluating...",
    "Examining...",
  ],
  shopping: [
    "Comparing...",
    "Filtering...",
    "Matching...",
    "Weighing...",
  ],
  travel: [
    "Planning...",
    "Exploring...",
    "Mapping...",
    "Comparing...",
  ],
  personal: [
    "Reflecting...",
    "Considering...",
    "Balancing...",
    "Weighing...",
  ],
};

const TEMPLATE_CATEGORY_MAP: Record<string, ThinkingCategory> = {
  "laptop-comparison": "shopping",
  "smartphone-comparison": "shopping",
  "tech-stack-selection": "technology",
  "job-offer-comparison": "career",
  "college-selection": "career",
};

const CATEGORY_KEYWORDS: Record<Exclude<ThinkingCategory, "general">, readonly string[]> = {
  financial: [
    "budget",
    "cost",
    "price",
    "tuition",
    "fee",
    "fees",
    "salary",
    "pay",
    "invest",
    "investment",
    "loan",
    "mortgage",
    "rent",
    "savings",
    "tax",
    "expense",
    "afford",
    "roi",
    "finance",
    "financial",
    "money",
    "rupee",
    "dollar",
    "usd",
    "inr",
    "eur",
    "currency",
  ],
  career: [
    "job",
    "offer",
    "career",
    "role",
    "company",
    "employer",
    "college",
    "university",
    "degree",
    "school",
    "promotion",
    "interview",
    "internship",
    "work-life",
    "commute",
    "placement",
    "resume",
    "hiring",
    "startup",
  ],
  technology: [
    "react",
    "vue",
    "angular",
    "svelte",
    "python",
    "typescript",
    "javascript",
    "rust",
    "node",
    "framework",
    "library",
    "database",
    "postgres",
    "sql",
    "cloud",
    "aws",
    "vercel",
    "api",
    "stack",
    "software",
    "architecture",
    "deploy",
    "server",
    "maintainability",
    "ecosystem",
    "benchmark",
    "gpu",
    "cpu",
  ],
  shopping: [
    "buy",
    "laptop",
    "phone",
    "smartphone",
    "macbook",
    "iphone",
    "samsung",
    "vivo",
    "pixel",
    "camera",
    "battery",
    "display",
    "portability",
    "headphones",
    "watch",
    "tablet",
    "car",
    "bike",
    "product",
    "brand",
    "warranty",
    "store",
    "purchase",
    "upgrade",
    "model",
  ],
  travel: [
    "travel",
    "trip",
    "flight",
    "hotel",
    "vacation",
    "holiday",
    "destination",
    "city",
    "country",
    "itinerary",
    "airport",
    "train",
    "distance",
    "visa",
    "beach",
    "resort",
    "airbnb",
    "relocate",
    "move",
  ],
  personal: [
    "life",
    "personal",
    "family",
    "health",
    "fitness",
    "habit",
    "relationship",
    "city to live",
    "apartment",
    "home",
    "house",
    "happiness",
    "stress",
    "comfort",
    "sleep",
    "hobby",
    "volunteer",
    "friend",
    "balance",
  ],
};

function tokenizeText(input: string): string {
  return ` ${input.toLowerCase().replace(/[^a-z0-9-]+/g, " ").trim()} `;
}

function countKeywordHits(haystack: string, keywords: readonly string[]): number {
  let score = 0;
  for (const kw of keywords) {
    if (kw.includes(" ")) {
      if (haystack.includes(kw)) score += 2;
    } else if (haystack.includes(` ${kw} `)) {
      score += 1;
    }
  }
  return score;
}

/**
 * Deterministically select a thinking-word category from the current decision
 * context and prompt, reusing built-in template categories when matched.
 */
export function detectThinkingCategory(input: ThinkingContextInput): ThinkingCategory {
  const combined = [
    input.prompt ?? "",
    input.title ?? "",
    input.description ?? "",
    ...(input.options ?? []),
    ...(input.criteria ?? []),
  ].join(" ");

  if (!combined.trim()) {
    return "general";
  }

  const haystack = tokenizeText(combined);
  const scores: Record<Exclude<ThinkingCategory, "general">, number> = {
    financial: countKeywordHits(haystack, CATEGORY_KEYWORDS.financial),
    career: countKeywordHits(haystack, CATEGORY_KEYWORDS.career),
    technology: countKeywordHits(haystack, CATEGORY_KEYWORDS.technology),
    shopping: countKeywordHits(haystack, CATEGORY_KEYWORDS.shopping),
    travel: countKeywordHits(haystack, CATEGORY_KEYWORDS.travel),
    personal: countKeywordHits(haystack, CATEGORY_KEYWORDS.personal),
  };

  // Boost based on matching built-in decision template titles/criteria.
  const lowerTitle = (input.title ?? "").trim().toLowerCase();
  const criteriaSet = new Set(
    (input.criteria ?? []).map((c) => c.trim().toLowerCase()).filter(Boolean),
  );
  for (const tpl of DECISION_TEMPLATES) {
    const mapped = TEMPLATE_CATEGORY_MAP[tpl.id];
    if (!mapped || mapped === "general") continue;
    if (lowerTitle && tpl.suggestedTitle.toLowerCase() === lowerTitle) {
      scores[mapped] += 3;
      continue;
    }
    const overlap = tpl.criteria.filter((c) => criteriaSet.has(c.name.toLowerCase())).length;
    if (overlap >= 3) {
      scores[mapped] += 2;
    }
  }

  const priorityOrder: Exclude<ThinkingCategory, "general">[] = [
    "travel",
    "technology",
    "career",
    "shopping",
    "financial",
    "personal",
  ];

  let bestCategory: ThinkingCategory = "general";
  let bestScore = 0;
  for (const cat of priorityOrder) {
    if (scores[cat] > bestScore) {
      bestScore = scores[cat];
      bestCategory = cat;
    }
  }
  return bestScore > 0 ? bestCategory : "general";
}

/**
 * Return the ordered contextual loading word list for a decision context.
 * Guaranteed non-empty with no consecutive duplicate entries.
 */
export function getThinkingWords(input: ThinkingContextInput): {
  category: ThinkingCategory;
  words: string[];
} {
  const category = detectThinkingCategory(input);
  const words = [...THINKING_WORDS[category]];
  return { category, words };
}

/**
 * Pick the next index in a word list without repeating the immediately previous word.
 */
export function getNextThinkingIndex(currentIndex: number, words: readonly string[]): number {
  if (words.length <= 1) return 0;
  const currentWord = words[currentIndex % words.length];
  let next = (currentIndex + 1) % words.length;
  let guard = 0;
  while (words[next] === currentWord && guard < words.length) {
    next = (next + 1) % words.length;
    guard += 1;
  }
  return next;
}
