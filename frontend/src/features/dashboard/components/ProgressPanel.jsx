import React from 'react';
import { Flame, Video, HelpCircle, Layers, LineChart, RotateCcw } from 'lucide-react';

function Metric({ icon: Icon, value, label, detail, accent = false }) {
  return (
    <div className="dash-progress-metric">
      <span className={`dash-progress-metric-icon${accent ? ' is-accent' : ''}`}>
        <Icon size={17} />
      </span>
      <div className="dash-progress-metric-copy">
        <strong>{value}</strong>
        <span>{label}</span>
        {detail && <small>{detail}</small>}
      </div>
    </div>
  );
}

/** One outcome-focused view combining lecture totals and learning activity. */
export default function ProgressPanel({ stats, progress, isLoading = false, error = null, onRetry }) {
  if (isLoading) {
    return (
      <section className="dash-card dash-progress-card" aria-label="Loading progress">
        <div className="dash-card-head">
          <h2 className="dash-card-title">Your Progress</h2>
        </div>
        <div className="dash-progress-metrics is-loading">
          {[1, 2, 3, 4].map((item) => <span key={item} />)}
        </div>
      </section>
    );
  }

  if (error) {
    return (
      <section className="dash-card dash-progress-card">
        <h2 className="dash-card-title">Your Progress</h2>
        <div className="dash-progress-empty">
          <LineChart size={22} />
          <p>Unable to load your learning progress.</p>
          {onRetry && (
            <button type="button" className="lai-btn lai-btn--sm lai-btn--outline" onClick={onRetry}>
              <RotateCcw size={13} /> Retry
            </button>
          )}
        </div>
      </section>
    );
  }

  const lectures = stats?.total_lectures ?? 0;
  const streak = progress?.activity?.current_streak ?? 0;
  const activeDays = progress?.activity?.active_days ?? 0;
  const quizAttempts = progress?.quiz?.attempts ?? 0;
  const quizAccuracy = progress?.quiz?.accuracy ?? 0;
  const flashcardsReviewed = progress?.flashcards?.reviewed ?? 0;
  const flashcardsMastered = progress?.flashcards?.mastered ?? 0;

  return (
    <section className="dash-card dash-progress-card">
      <div className="dash-card-head">
        <div>
          <h2 className="dash-card-title">Your Progress</h2>
          <p className="dash-card-subtitle">Real outcomes from your study activity.</p>
        </div>
        {activeDays > 0 && <span className="dash-progress-active-days">{activeDays} active day{activeDays === 1 ? '' : 's'}</span>}
      </div>

      <div className="dash-progress-metrics">
        <Metric icon={Flame} value={`${streak} day${streak === 1 ? '' : 's'}`} label="Study streak" accent={streak > 0} />
        <Metric icon={Video} value={lectures} label="Lectures completed" />
        <Metric
          icon={HelpCircle}
          value={quizAttempts > 0 ? `${quizAccuracy}%` : '—'}
          label="Quiz accuracy"
          detail={quizAttempts > 0 ? `${quizAttempts} attempt${quizAttempts === 1 ? '' : 's'}` : 'No attempts yet'}
        />
        <Metric
          icon={Layers}
          value={flashcardsReviewed > 0 ? flashcardsMastered : '—'}
          label="Flashcards mastered"
          detail={flashcardsReviewed > 0 ? `${flashcardsReviewed} reviewed` : 'No reviews yet'}
        />
      </div>
    </section>
  );
}
