import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { BookOpenCheck, CircleHelp, HelpCircle, Lightbulb, ListChecks } from 'lucide-react';
import EmptyState from '@/components/ui/EmptyState';
import QuizHeader from './QuizHeader';
import QuestionCard from './QuestionCard';
import QuizNavigation from './QuizNavigation';
import QuestionNavigator from './QuestionNavigator';
import QuizResults from './QuizResults';
import { normalizeQuiz, scoreQuiz } from './lib/quiz';
import { recordLearningActivityApi } from '@/api/client';

const EMPTY_COPY = {
  missing: 'This lecture’s study pack did not include a quiz.',
  empty: 'No quiz questions were generated for this lecture.',
  invalid: 'The quiz data for this lecture is incomplete, so it can’t be shown.',
};

/**
 * Quiz feature. Evaluation is entirely frontend (the backend returns
 * `correct_index` per question and has no submission endpoint) — that existing
 * model is preserved. On submit, records real learning progress activity to backend.
 */
export default function QuizWorkspace({ quiz, taskId = null, onBack }) {
  const rootRef = useRef(null);
  const norm = useMemo(() => normalizeQuiz(quiz), [quiz]);

  const [answers, setAnswers] = useState({});
  const [index, setIndex] = useState(0);
  const [phase, setPhase] = useState('take'); // 'take' | 'results'

  const scrollTop = useCallback(() => {
    rootRef.current?.scrollTo({ top: 0, behavior: 'smooth' });
  }, []);

  useEffect(() => {
    rootRef.current?.querySelector('.quiz-card')?.scrollTo({ top: 0, behavior: 'smooth' });
  }, [index]);

  const select = useCallback(
    (optIdx) => setAnswers((a) => ({ ...a, [index]: optIdx })),
    [index],
  );

  const next = useCallback(() => setIndex((i) => Math.min(i + 1, norm.questions.length - 1)), [norm.questions.length]);
  const prev = useCallback(() => setIndex((i) => Math.max(i - 1, 0)), []);

  const submit = useCallback(() => {
    setPhase('results');
    scrollTop();

    if (norm.questions.length > 0) {
      const s = scoreQuiz(norm.questions, answers);
      recordLearningActivityApi({
        activityType: 'quiz_attempt',
        taskId: taskId || null,
        score: s.percent,
        correctCount: s.correct,
        totalCount: s.total,
        metadata: { answered: s.answered, incorrect: s.incorrect, unanswered: s.unanswered },
      }).catch((err) => {
        console.warn('Failed to record quiz activity:', err);
      });
    }
  }, [norm.questions, answers, taskId, scrollTop]);

  const retry = useCallback(() => {
    setAnswers({});
    setIndex(0);
    setPhase('take');
    scrollTop();
  }, [scrollTop]);

  if (!norm.ok) {
    return (
      <div className="quiz-root" ref={rootRef}>
        <EmptyState
          icon={HelpCircle}
          title="Quiz unavailable"
          description={EMPTY_COPY[norm.reason] || EMPTY_COPY.invalid}
          action={
            onBack ? (
              <button type="button" className="quiz-linkbtn" onClick={onBack}>
                Back to Study Pack
              </button>
            ) : null
          }
        />
      </div>
    );
  }

  const { questions } = norm;
  const answeredCount = Object.keys(answers).length;
  const progressPercent = Math.round((answeredCount / questions.length) * 100);
  const remainingCount = questions.length - answeredCount;

  return (
    <div className={`quiz-root quiz-root--${phase}`} ref={rootRef}>
      {phase === 'results' && (
        <QuizHeader total={questions.length} answered={answeredCount} phase={phase} />
      )}

      {phase === 'take' ? (
        <div className="quiz-take-layout">
          <section className="quiz-main-panel" aria-labelledby="quiz-title">
            <header className="quiz-intro">
              <span className="quiz-intro-icon" aria-hidden="true">
                <BookOpenCheck size={25} />
              </span>
              <div className="quiz-intro-copy">
                <h1 id="quiz-title">Quiz</h1>
                <p>Test your understanding with {questions.length} carefully crafted question{questions.length === 1 ? '' : 's'} from this lecture.</p>
              </div>
              <span className="quiz-mode-badge">
                <ListChecks size={15} /> Lecture practice
              </span>
            </header>

            <div className="quiz-question-stage">
              <QuestionCard
                question={questions[index]}
                index={index}
                total={questions.length}
                selected={answers[index]}
                onSelect={select}
              />
            </div>

            <QuizNavigation
              index={index}
              total={questions.length}
              answeredCount={answeredCount}
              onPrev={prev}
              onNext={next}
              onSubmit={submit}
            />
          </section>

          <aside className="quiz-sidebar" aria-label="Quiz progress and navigation">
            <section className="quiz-side-card">
              <h2><CircleHelp size={17} /> Quiz Progress</h2>
              <div className="quiz-progress-content">
                <div
                  className="quiz-progress-ring"
                  style={{ '--quiz-progress': `${progressPercent * 3.6}deg` }}
                  aria-label={`${progressPercent}% complete`}
                >
                  <span>{progressPercent}%</span>
                </div>
                <div className="quiz-progress-copy">
                  <strong>{answeredCount} of {questions.length} answered</strong>
                  <div className="quiz-progress-track" aria-hidden="true">
                    <span style={{ width: `${progressPercent}%` }} />
                  </div>
                  <small>{remainingCount} question{remainingCount === 1 ? '' : 's'} remaining</small>
                </div>
              </div>
            </section>

            <section className="quiz-side-card quiz-navigator-card">
              <h2><ListChecks size={17} /> Question Navigator</h2>
              <QuestionNavigator
                count={questions.length}
                currentIndex={index}
                answers={answers}
                questions={questions}
                onJump={setIndex}
              />
              <div className="quiz-nav-legend" aria-hidden="true">
                <span><i className="is-current" />Current</span>
                <span><i className="is-answered" />Answered</span>
                <span><i />Not answered</span>
              </div>
            </section>

            <section className="quiz-side-card quiz-tip-card">
              <h2><Lightbulb size={17} /> Quick Tip</h2>
              <p>You can change an answer anytime before submitting. Use the navigator to revisit any question.</p>
            </section>
          </aside>
        </div>
      ) : (
        <QuizResults questions={questions} answers={answers} onRetry={retry} onBack={onBack} />
      )}
    </div>
  );
}
