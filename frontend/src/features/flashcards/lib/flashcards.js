/**
 * Flashcard data helpers. Operates only on the real `flashcards` array from
 * `fetchTaskContent` — nothing is generated or invented.
 *
 * Preferred backend shape: { id, front, back, topic?, explanation? }. Legacy
 * question/answer and term/definition aliases are accepted so saved decks do
 * not disappear during schema upgrades.
 */

/** Strip stray markdown / HTML syntax from a card face. */
export function cleanText(input) {
  if (typeof input !== 'string') return '';
  return input
    .replace(/<[^>]+>/g, '')
    .replace(/\[([^\]]+)\]\([^)]+\)/g, '$1')
    .replace(/^#{1,6}\s+/, '')
    .replace(/^[*\-+]\s+/, '')
    .replace(/^\d+\.\s+/, '')
    .replace(/\*{2,3}([^*]+)\*{2,3}/g, '$1')
    .replace(/_{2,3}([^_]+)_{2,3}/g, '$1')
    .replace(/\*([^*]+)\*/g, '$1')
    .replace(/(?<!\w)_([^_]+)_(?!\w)/g, '$1')
    .replace(/`([^`]+)`/g, '$1')
    .replace(/\s+/g, ' ')
    .trim();
}

/**
 * Validate + normalize. A card is kept only if it has non-empty front and back
 * text. Returns { ok, cards, reason }.
 */
export function normalizeFlashcards(raw) {
  if (!Array.isArray(raw)) return { ok: false, cards: [], reason: 'missing' };
  if (raw.length === 0) return { ok: false, cards: [], reason: 'empty' };

  const cards = [];
  raw.forEach((c, i) => {
    if (!c || typeof c !== 'object') return;
    const front = cleanText(c.front || c.question || c.term || c.prompt);
    const back = cleanText(c.back || c.answer || c.definition || c.response);
    if (!front || !back) return;
    const topic = cleanText(c.topic || c.category || '');
    const explanation = cleanText(c.explanation || '');
    cards.push({
      id: c.id || `fc-${i + 1}`,
      front,
      back,
      ...(topic ? { topic } : {}),
      ...(explanation ? { explanation } : {}),
    });
  });

  if (cards.length === 0) return { ok: false, cards: [], reason: 'invalid' };
  return { ok: true, cards, reason: null };
}

/** marks: { [cardIndex]: 'known' | 'review' } */
export function summarize(marks, total) {
  let known = 0;
  let review = 0;
  Object.values(marks).forEach((m) => {
    if (m === 'known') known += 1;
    else if (m === 'review') review += 1;
  });
  return { known, review, marked: known + review, remaining: total - (known + review), total };
}

/** Index of the first card the user flagged for review, or 0. */
export function firstReviewIndex(marks) {
  const keys = Object.keys(marks)
    .filter((k) => marks[k] === 'review')
    .map(Number)
    .sort((a, b) => a - b);
  return keys.length ? keys[0] : 0;
}
