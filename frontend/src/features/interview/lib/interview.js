/**
 * Important-question helpers. They only normalize the selected lecture's
 * `interview_questions` payload; no questions or answers are generated here.
 */

const BUCKETS = [
  { key: 'basic', difficultyLabel: 'Basic', category: 'conceptual', categoryLabel: 'Conceptual' },
  { key: 'intermediate', difficultyLabel: 'Intermediate', category: 'medium', categoryLabel: 'Medium Priority' },
  { key: 'advanced', difficultyLabel: 'Advanced', category: 'high', categoryLabel: 'High Priority' },
];

const CATEGORIES = {
  high: { category: 'high', categoryLabel: 'High Priority' },
  medium: { category: 'medium', categoryLabel: 'Medium Priority' },
  conceptual: { category: 'conceptual', categoryLabel: 'Conceptual' },
};

/** Strip stray markdown / HTML from fields that must remain plain text. */
export function cleanText(input) {
  if (typeof input !== 'string') return '';
  return input
    .replace(/<[^>]+>/g, '')
    .replace(/\[([^\]]+)\]\([^)]+\)/g, '$1')
    .replace(/^#{1,6}\s+/, '')
    .replace(/\*{2,3}([^*]+)\*{2,3}/g, '$1')
    .replace(/\*([^*]+)\*/g, '$1')
    .replace(/`([^`]+)`/g, '$1')
    .replace(/\s+/g, ' ')
    .trim();
}

/** Preserve answer structure for safe Markdown rendering. */
function cleanMarkdown(input) {
  if (typeof input !== 'string') return '';
  return input.trim();
}

function normalizeCategory(item, fallback) {
  const raw = cleanText(item?.priority || item?.category).toLowerCase();
  if (raw.includes('high') || raw === 'advanced') return CATEGORIES.high;
  if (raw.includes('medium') || raw === 'intermediate') return CATEGORIES.medium;
  if (raw.includes('concept') || raw === 'basic') return CATEGORIES.conceptual;
  return CATEGORIES[fallback.category];
}

/**
 * Flatten legacy difficulty buckets while preserving full Markdown answers.
 * Legacy classification is deterministic: Advanced -> High Priority,
 * Intermediate -> Medium Priority, Basic -> Conceptual. Explicit metadata wins.
 */
export function normalizeInterview(raw) {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) {
    return { ok: false, questions: [], counts: null, reason: 'missing' };
  }

  const hasAnyArray = BUCKETS.some(({ key }) => Array.isArray(raw[key]));
  if (!hasAnyArray) return { ok: false, questions: [], counts: null, reason: 'missing' };

  const questions = [];
  const counts = {
    basic: 0,
    intermediate: 0,
    advanced: 0,
    high: 0,
    medium: 0,
    conceptual: 0,
    total: 0,
  };

  BUCKETS.forEach((bucket) => {
    const list = Array.isArray(raw[bucket.key]) ? raw[bucket.key] : [];
    list.forEach((item, index) => {
      if (!item || typeof item !== 'object') return;
      const question = cleanText(item.question);
      if (!question) return;
      const classification = normalizeCategory(item, bucket);
      questions.push({
        id: String(item.id || `${bucket.key}-${index + 1}`),
        question,
        answer: cleanMarkdown(item.answer),
        topic: cleanText(item.topic || item.topic_name),
        difficulty: bucket.key,
        difficultyLabel: bucket.difficultyLabel,
        ...classification,
      });
      counts[bucket.key] += 1;
      counts[classification.category] += 1;
      counts.total += 1;
    });
  });

  if (questions.length === 0) return { ok: false, questions: [], counts, reason: 'empty' };
  return { ok: true, questions, counts, reason: null };
}
