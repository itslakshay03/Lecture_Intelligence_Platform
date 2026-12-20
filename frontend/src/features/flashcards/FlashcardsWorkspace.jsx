import React, { useCallback, useMemo, useRef, useState, useEffect } from 'react';
import {
  BarChart3,
  BookOpen,
  Check,
  Eye,
  EyeOff,
  GalleryHorizontalEnd,
  Layers,
  RotateCcw,
  Settings2,
  SkipForward,
} from 'lucide-react';
import EmptyState from '@/components/ui/EmptyState';
import Flashcard from './Flashcard';
import FlashcardNavigation from './FlashcardNavigation';
import FlashcardCompletion from './FlashcardCompletion';
import { normalizeFlashcards, summarize, firstReviewIndex } from './lib/flashcards';
import { recordLearningActivityApi } from '@/api/client';

const EMPTY_COPY = {
  missing: 'This lecture’s study pack did not include flashcards.',
  empty: 'No flashcards were generated for this lecture.',
  invalid: 'The flashcard data for this lecture is incomplete, so it can’t be shown.',
};

function readDeckProgress(storageKey, total) {
  if (!storageKey || typeof window === 'undefined') return { marks: {}, studied: {} };
  try {
    const saved = JSON.parse(window.localStorage.getItem(storageKey) || '{}');
    const validIndex = (key) => Number.isInteger(Number(key)) && Number(key) >= 0 && Number(key) < total;
    const marks = Object.fromEntries(Object.entries(saved.marks || {}).filter(([key, value]) => (
      validIndex(key) && (value === 'known' || value === 'review')
    )));
    const studied = Object.fromEntries(Object.entries(saved.studied || {}).filter(([key, value]) => (
      validIndex(key) && value === true
    )));
    return { marks, studied };
  } catch {
    return { marks: {}, studied: {} };
  }
}

/**
 * Flashcards feature. The cards come straight from `studyPack.flashcards`.
 * Upon completing a review session, records real learning progress activity to the backend.
 */
export default function FlashcardsWorkspace({ flashcards, taskId = null, onBack }) {
  const rootRef = useRef(null);
  const recordedRef = useRef(false);
  const norm = useMemo(() => normalizeFlashcards(flashcards), [flashcards]);
  const total = norm.cards.length;
  const storageKey = taskId ? `lectraai:flashcards:${taskId}` : null;
  const initialProgress = useMemo(() => readDeckProgress(storageKey, total), [storageKey, total]);

  const [index, setIndex] = useState(0);
  const [flipped, setFlipped] = useState(false);
  const [marks, setMarks] = useState(() => initialProgress.marks); // { [i]: 'known' | 'review' }
  const [studied, setStudied] = useState(() => initialProgress.studied); // unique cards revealed/graded
  const [phase, setPhase] = useState('study'); // 'study' | 'done'
  const [viewMode, setViewMode] = useState('study'); // 'study' | 'browse'

  const summary = useMemo(() => summarize(marks, total), [marks, total]);
  const studiedCount = Object.keys(studied).length;
  const progressPercent = total ? Math.round((studiedCount / total) * 100) : 0;
  const accuracy = summary.marked ? Math.round((summary.known / summary.marked) * 100) : null;
  const topicGroups = useMemo(() => {
    const grouped = new Map();
    norm.cards.forEach((card, cardIndex) => {
      if (!card.topic) return;
      const current = grouped.get(card.topic) || [];
      current.push(cardIndex);
      grouped.set(card.topic, current);
    });
    return Array.from(grouped, ([topic, indices]) => ({ topic, indices }));
  }, [norm.cards]);

  useEffect(() => {
    if (!storageKey || typeof window === 'undefined') return;
    window.localStorage.setItem(storageKey, JSON.stringify({ marks, studied }));
  }, [storageKey, marks, studied]);

  useEffect(() => {
    if (phase === 'done' && !recordedRef.current && summary.marked > 0) {
      recordedRef.current = true;
      recordLearningActivityApi({
        activityType: 'flashcard_review',
        taskId: taskId || null,
        correctCount: summary.known,
        totalCount: summary.marked,
        metadata: { known: summary.known, review: summary.review, total: summary.total },
      }).catch((err) => {
        console.warn('Failed to record flashcard activity:', err);
      });
    }
  }, [phase, summary, taskId]);

  const scrollTop = useCallback(() => {
    rootRef.current?.scrollTo({ top: 0, behavior: 'smooth' });
  }, []);

  const goTo = useCallback((i) => {
    setIndex(i);
    setFlipped(false);
  }, []);

  const flip = useCallback(() => {
    if (!flipped) setStudied((items) => ({ ...items, [index]: true }));
    setFlipped((value) => !value);
  }, [flipped, index]);

  const prev = useCallback(() => {
    setFlipped(false);
    setIndex((i) => (i > 0 ? i - 1 : i));
  }, []);

  const next = useCallback(() => {
    if (index >= total - 1) {
      setPhase('done');
      scrollTop();
      return;
    }
    setFlipped(false);
    setIndex((i) => i + 1);
  }, [index, total, scrollTop]);

  const mark = useCallback(
    (value) => {
      setStudied((items) => ({ ...items, [index]: true }));
      setMarks((m) => {
        const nextM = { ...m };
        if (value == null) delete nextM[index];
        else nextM[index] = value;
        return nextM;
      });
    },
    [index],
  );

  const studyAgain = useCallback(() => {
    recordedRef.current = false;
    setIndex(0);
    setFlipped(false);
    setMarks({});
    setStudied({});
    setPhase('study');
    setViewMode('study');
    scrollTop();
  }, [scrollTop]);

  const review = useCallback(() => {
    recordedRef.current = false;
    setPhase('study');
    goTo(firstReviewIndex(marks));
    scrollTop();
  }, [marks, goTo, scrollTop]);

  useEffect(() => {
    const handleKeyboard = (event) => {
      if (event.defaultPrevented || phase !== 'study' || viewMode !== 'study') return;
      const target = event.target;
      const isInteractive = target instanceof Element && target.closest(
        'button, a, input, textarea, select, [contenteditable="true"], [role="button"]',
      );
      if (isInteractive) return;

      if (event.key === 'ArrowLeft') {
        event.preventDefault();
        prev();
      } else if (event.key === 'ArrowRight') {
        event.preventDefault();
        next();
      } else if (event.key === ' ' || event.key === 'Enter') {
        event.preventDefault();
        flip();
      }
    };
    window.addEventListener('keydown', handleKeyboard);
    return () => window.removeEventListener('keydown', handleKeyboard);
  }, [phase, viewMode, prev, next, flip]);

  if (!norm.ok) {
    return (
      <div className="fc-root" ref={rootRef}>
        <EmptyState
          icon={Layers}
          title="Flashcards unavailable"
          description={EMPTY_COPY[norm.reason] || EMPTY_COPY.invalid}
          action={
            onBack ? (
              <button type="button" className="fc-linkbtn" onClick={onBack}>
                Back to Study Pack
              </button>
            ) : null
          }
        />
      </div>
    );
  }

  const { cards } = norm;

  return (
    <div className={`fc-root fc-root--${phase}`} ref={rootRef}>
      {phase === 'done' ? (
        <FlashcardCompletion
          total={total}
          summary={summary}
          hasReview={summary.review > 0}
          onStudyAgain={studyAgain}
          onReview={review}
          onBack={onBack}
        />
      ) : (
        <div className="fc-workspace-layout">
          <section className="fc-main-panel" aria-labelledby="flashcards-title">
            <header className="fc-workspace-header">
              <span className="fc-workspace-icon" aria-hidden="true"><GalleryHorizontalEnd size={25} /></span>
              <div className="fc-workspace-copy">
                <h1 id="flashcards-title">Flashcards</h1>
                <p>Active recall flashcards to help you remember key concepts from this lecture.</p>
              </div>
              <div className="fc-mode-switch" role="group" aria-label="Flashcard view mode">
                <button type="button" className={viewMode === 'study' ? 'is-active' : ''} onClick={() => setViewMode('study')}>
                  Study
                </button>
                <button type="button" className={viewMode === 'browse' ? 'is-active' : ''} onClick={() => setViewMode('browse')}>
                  Browse
                </button>
              </div>
            </header>

            {viewMode === 'study' ? (
              <>
                <div className="fc-study-area">
                  <Flashcard
                    card={cards[index]}
                    index={index}
                    total={total}
                    flipped={flipped}
                    onFlip={flip}
                    mark={marks[index]}
                  />
                </div>
                <FlashcardNavigation
                  index={index}
                  total={total}
                  marks={marks}
                  onPrev={prev}
                  onNext={next}
                  onJump={goTo}
                />
              </>
            ) : (
              <div className="fc-browse-grid" aria-label="Browse flashcards">
                {cards.map((card, cardIndex) => (
                  <button
                    key={card.id}
                    type="button"
                    className={`fc-browse-card${cardIndex === index ? ' is-current' : ''}`}
                    onClick={() => { goTo(cardIndex); setViewMode('study'); }}
                  >
                    <span>Question {cardIndex + 1}</span>
                    <strong>{card.front}</strong>
                    <small>{card.topic || (marks[cardIndex] === 'known' ? 'Known' : marks[cardIndex] === 'review' ? 'Needs review' : 'Open card')}</small>
                  </button>
                ))}
              </div>
            )}
          </section>

          <aside className="fc-sidebar" aria-label="Flashcard progress and controls">
            <section className="fc-side-card">
              <div className="fc-side-heading">
                <h2><BarChart3 size={18} /> Progress</h2>
                <strong>{studiedCount} / {total}</strong>
              </div>
              <div className="fc-progress-layout">
                <div
                  className="fc-progress-ring"
                  style={{ '--fc-progress': `${progressPercent * 3.6}deg` }}
                  aria-label={`${progressPercent}% of cards studied`}
                >
                  <span>{progressPercent}%</span>
                </div>
                <dl className="fc-progress-stats">
                  <div><dt>Cards studied</dt><dd>{studiedCount}</dd></div>
                  <div><dt>Cards remaining</dt><dd>{total - studiedCount}</dd></div>
                  <div><dt>Accuracy</dt><dd className={accuracy === null ? '' : 'is-positive'}>{accuracy === null ? 'Not graded' : `${accuracy}%`}</dd></div>
                </dl>
              </div>
            </section>

            <section className="fc-side-card">
              <div className="fc-side-heading"><h2><Settings2 size={18} /> Study Controls</h2></div>
              <div className="fc-control-grid">
                <button type="button" className="fc-control fc-control--reveal" onClick={flip}>
                  {flipped ? <EyeOff size={20} /> : <Eye size={20} />}
                  <span><strong>{flipped ? 'Hide Answer' : 'Show Answer'}</strong><small>{flipped ? 'Return to question' : 'Click or press Space'}</small></span>
                </button>
                <button type="button" className={`fc-control fc-control--known${marks[index] === 'known' ? ' is-active' : ''}`} onClick={() => mark(marks[index] === 'known' ? null : 'known')}>
                  <Check size={20} />
                  <span><strong>Mark as Known</strong><small>I remember this</small></span>
                </button>
                <button type="button" className={`fc-control fc-control--review${marks[index] === 'review' ? ' is-active' : ''}`} onClick={() => mark(marks[index] === 'review' ? null : 'review')}>
                  <RotateCcw size={20} />
                  <span><strong>Need Review</strong><small>Show again later</small></span>
                </button>
                <button type="button" className="fc-control fc-control--skip" onClick={next}>
                  <SkipForward size={20} />
                  <span><strong>Skip Card</strong><small>Move to next</small></span>
                </button>
              </div>
            </section>

            {topicGroups.length > 0 && (
              <section className="fc-side-card">
                <div className="fc-side-heading"><h2><Layers size={18} /> Related Topics</h2></div>
                <div className="fc-topic-list">
                  {topicGroups.map(({ topic, indices }, topicIndex) => (
                    <button
                      key={topic}
                      type="button"
                      style={{ '--fc-topic-index': topicIndex }}
                      onClick={() => { goTo(indices[0]); setViewMode('study'); }}
                    >
                      <BookOpen size={16} /><span>{topic}</span><strong>{indices.length}</strong>
                    </button>
                  ))}
                </div>
              </section>
            )}
          </aside>
        </div>
      )}
    </div>
  );
}
