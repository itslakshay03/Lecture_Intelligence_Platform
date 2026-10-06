import React from 'react';
import { Video, Sparkles, Clock, LineChart } from 'lucide-react';
import { formatLastActivity } from '../lib/recentLectures';

/**
 * ProgressPanel — Displays real user-specific dashboard statistics
 * retrieved authoritatively from GET /dashboard/stats.
 *
 * All figures (total_lectures, total_study_tools, last_activity) come directly
 * from the database/study pack inspection; no client-side multiplication or
 * fake numbers are used.
 */
export default function ProgressPanel({ stats, isLoading = false, error = null, onRetry }) {
  if (isLoading) {
    return (
      <div className="dash-progress">
        <div className="dash-progress-list">
          {[1, 2, 3].map((n) => (
            <div key={n} className="dash-progress-row" style={{ opacity: 0.6 }}>
              <span className="dash-progress-icon" />
              <div className="dash-progress-meta" style={{ gap: '6px' }}>
                <span
                  className="dash-progress-value"
                  style={{ display: 'inline-block', height: '16px', width: '36px', background: 'var(--border-color)', borderRadius: '4px' }}
                />
                <span
                  className="dash-progress-label"
                  style={{ display: 'inline-block', height: '10px', width: '90px', background: 'var(--border-color)', borderRadius: '4px' }}
                />
              </div>
            </div>
          ))}
        </div>
      </div>
    );
  }

  if (error) {
    return (
      <div className="dash-progress">
        <div className="dash-progress-empty">
          <LineChart size={22} style={{ color: 'var(--text-light)' }} />
          <p>Unable to load dashboard data.</p>
          {onRetry && (
            <button
              type="button"
              className="lai-btn lai-btn--sm lai-btn--outline"
              onClick={onRetry}
              style={{ marginTop: '0.4rem', fontSize: '0.75rem', padding: '0.25rem 0.6rem' }}
            >
              Retry
            </button>
          )}
        </div>
      </div>
    );
  }

  const totalLectures = stats?.total_lectures ?? 0;
  const totalStudyTools = stats?.total_study_tools ?? 0;
  const lastActivity = stats?.last_activity ?? null;

  if (totalLectures === 0) {
    return (
      <div className="dash-progress">
        <div className="dash-progress-empty">
          <LineChart size={22} style={{ color: 'var(--text-light)' }} />
          <p>Process your first lecture to see progress here.</p>
        </div>
      </div>
    );
  }

  return (
    <div className="dash-progress">
      <div className="dash-progress-list">
        <div className="dash-progress-row">
          <span className="dash-progress-icon">
            <Video size={16} />
          </span>
          <div className="dash-progress-meta">
            <span className="dash-progress-value">{totalLectures}</span>
            <span className="dash-progress-label">Lectures processed</span>
          </div>
        </div>

        <div className="dash-progress-row">
          <span className="dash-progress-icon">
            <Sparkles size={16} />
          </span>
          <div className="dash-progress-meta">
            <span className="dash-progress-value">{totalStudyTools}</span>
            <span
              className="dash-progress-label"
              title="Verified generated tools across notes, quiz, flashcards, revision plan, interview questions, and key concepts."
            >
              Study tools generated
            </span>
          </div>
        </div>

        <div className="dash-progress-row">
          <span className="dash-progress-icon">
            <Clock size={16} />
          </span>
          <div className="dash-progress-meta">
            <span className="dash-progress-value dash-progress-value--sm">
              {formatLastActivity(lastActivity)}
            </span>
            <span className="dash-progress-label">Last activity</span>
          </div>
        </div>
      </div>
    </div>
  );
}
