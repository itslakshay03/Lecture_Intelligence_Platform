import React from 'react';
import { Flame, HelpCircle, Layers, Calendar, RotateCcw } from 'lucide-react';

/**
 * MasteryCard — Displays real user learning progress and streak data
 * retrieved authoritatively from GET /learning/progress.
 *
 * Replaces the old static/hardcoded graph with genuine database-backed metrics:
 * - Current learning streak (consecutive active UTC days)
 * - Quiz accuracy and total completed attempts
 * - Flashcard reviews and mastery count
 * - Total active study days
 */
export default function MasteryCard({ progress, isLoading = false, error = null, onRetry }) {
  if (isLoading) {
    return (
      <div className="dash-card dash-mastery" style={{ opacity: 0.7 }}>
        <div className="dash-mastery-glow" aria-hidden="true" />
        <span className="dash-mastery-icon" style={{ background: 'var(--border-color)' }} />
        <div style={{ display: 'flex', flexDirection: 'column', gap: '8px', marginTop: '0.5rem' }}>
          <span style={{ display: 'inline-block', height: '18px', width: '120px', background: 'var(--border-color)', borderRadius: '4px' }} />
          <span style={{ display: 'inline-block', height: '12px', width: '180px', background: 'var(--border-color)', borderRadius: '4px' }} />
        </div>
        <div style={{ display: 'flex', flexDirection: 'column', gap: '6px', marginTop: '1rem' }}>
          {[1, 2, 3].map((n) => (
            <div key={n} style={{ height: '24px', width: '100%', background: 'var(--border-color)', borderRadius: '4px' }} />
          ))}
        </div>
      </div>
    );
  }

  if (error) {
    return (
      <div className="dash-card dash-mastery">
        <div className="dash-progress-empty" style={{ borderColor: 'transparent', padding: '1rem 0' }}>
          <Flame size={24} style={{ color: 'var(--text-light)' }} />
          <p style={{ margin: '0.4rem 0 0 0', fontSize: '0.85rem' }}>Unable to load learning progress.</p>
          {onRetry && (
            <button
              type="button"
              className="lai-btn lai-btn--sm lai-btn--outline"
              onClick={onRetry}
              style={{ marginTop: '0.5rem', fontSize: '0.75rem', padding: '0.25rem 0.6rem' }}
            >
              <RotateCcw size={12} style={{ marginRight: '4px' }} />
              Retry
            </button>
          )}
        </div>
      </div>
    );
  }

  const streak = progress?.activity?.current_streak ?? 0;
  const activeDays = progress?.activity?.active_days ?? 0;
  const quizAttempts = progress?.quiz?.attempts ?? 0;
  const quizAccuracy = progress?.quiz?.accuracy ?? 0;
  const fcReviewed = progress?.flashcards?.reviewed ?? 0;
  const fcMastered = progress?.flashcards?.mastered ?? 0;

  const hasActivity = streak > 0 || activeDays > 0 || quizAttempts > 0 || fcReviewed > 0;

  return (
    <div className="dash-card dash-mastery">
      <div className="dash-mastery-glow" aria-hidden="true" />
      <div className="dash-mastery-glow dash-mastery-glow--top" aria-hidden="true" />

      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', width: '100%' }}>
        <span className="dash-mastery-icon">
          <Flame size={20} />
        </span>
        <span
          style={{
            fontSize: '0.75rem',
            fontWeight: '700',
            padding: '2px 8px',
            borderRadius: 'var(--radius-full, 9999px)',
            backgroundColor: streak > 0 ? 'rgba(239, 68, 68, 0.12)' : 'var(--bg-card)',
            color: streak > 0 ? '#ef4444' : 'var(--text-muted)',
            border: '1px solid var(--border-color)',
            display: 'inline-flex',
            alignItems: 'center',
            gap: '4px',
          }}
        >
          {streak > 0 ? `${streak} Day Streak 🔥` : '0 Day Streak'}
        </span>
      </div>

      <h2 className="dash-mastery-title" style={{ marginTop: '0.5rem' }}>
        Learning Progress
      </h2>
      <p className="dash-mastery-desc">
        {hasActivity
          ? 'Tracked learning metrics across quizzes, flashcards, and study sessions.'
          : 'Complete quizzes and flashcards to build your learning streak.'}
      </p>

      <div className="dash-mastery-metrics" style={{ display: 'flex', flexDirection: 'column', gap: '0.5rem', marginTop: '0.75rem', width: '100%' }}>
        {/* Metric 1: Quiz Accuracy & Attempts */}
        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            padding: '0.45rem 0.6rem',
            borderRadius: 'var(--radius-sm)',
            backgroundColor: 'var(--bg-card)',
            border: '1px solid var(--border-color)',
            fontSize: '0.8rem',
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: '0.45rem' }}>
            <HelpCircle size={14} style={{ color: 'var(--accent-primary)' }} />
            <span style={{ fontWeight: '600', color: 'var(--text-main)' }}>Quiz Accuracy</span>
          </div>
          <span style={{ fontWeight: '700', color: quizAttempts > 0 ? 'var(--text-main)' : 'var(--text-muted)' }}>
            {quizAttempts > 0 ? `${quizAccuracy}% (${quizAttempts} attempt${quizAttempts === 1 ? '' : 's'})` : 'No attempts yet'}
          </span>
        </div>

        {/* Metric 2: Flashcards Mastered */}
        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            padding: '0.45rem 0.6rem',
            borderRadius: 'var(--radius-sm)',
            backgroundColor: 'var(--bg-card)',
            border: '1px solid var(--border-color)',
            fontSize: '0.8rem',
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: '0.45rem' }}>
            <Layers size={14} style={{ color: 'var(--accent-primary)' }} />
            <span style={{ fontWeight: '600', color: 'var(--text-main)' }}>Flashcards Mastered</span>
          </div>
          <span style={{ fontWeight: '700', color: fcReviewed > 0 ? 'var(--text-main)' : 'var(--text-muted)' }}>
            {fcReviewed > 0 ? `${fcMastered} / ${fcReviewed} cards` : 'No reviews yet'}
          </span>
        </div>

        {/* Metric 3: Active Days */}
        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            padding: '0.45rem 0.6rem',
            borderRadius: 'var(--radius-sm)',
            backgroundColor: 'var(--bg-card)',
            border: '1px solid var(--border-color)',
            fontSize: '0.8rem',
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: '0.45rem' }}>
            <Calendar size={14} style={{ color: 'var(--accent-primary)' }} />
            <span style={{ fontWeight: '600', color: 'var(--text-main)' }}>Active Days</span>
          </div>
          <span style={{ fontWeight: '700', color: activeDays > 0 ? 'var(--text-main)' : 'var(--text-muted)' }}>
            {activeDays} day{activeDays === 1 ? '' : 's'}
          </span>
        </div>
      </div>
    </div>
  );
}
