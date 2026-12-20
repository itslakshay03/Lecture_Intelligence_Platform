import React, { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { Clock, ArrowRight, BookOpen, PlayCircle, Sparkles } from 'lucide-react';
import Button from '@/components/ui/Button';
import Badge from '@/components/ui/Badge';
import EmptyState from '@/components/ui/EmptyState';
import { youtubeThumb, formatWhen } from '../lib/recentLectures';

function RowThumb({ videoId }) {
  const src = youtubeThumb(videoId);
  const [failed, setFailed] = useState(false);

  if (!src || failed) {
    return (
      <div className="dash-recent-thumb dash-recent-thumb--fallback">
        <PlayCircle size={18} />
      </div>
    );
  }
  return (
    <img
      src={src}
      alt=""
      loading="lazy"
      onError={() => setFailed(true)}
      className="dash-recent-thumb"
    />
  );
}

/**
 * Compact row list — displays real recent completed lectures returned from
 * the authenticated backend. Supports loading and error states.
 */
export default function RecentLectures({ recentLectures = [], isLoading = false, error = null, onOpen, onRetry }) {
  const navigate = useNavigate();

  if (isLoading) {
    return (
      <div className="dash-recent-list">
        {[1, 2].map((n) => (
          <div key={n} className="dash-recent-row" style={{ opacity: 0.6 }}>
            <div className="dash-recent-thumb" style={{ background: 'var(--border-color)', borderRadius: '4px' }} />
            <div className="dash-recent-info" style={{ gap: '6px' }}>
              <span style={{ display: 'inline-block', height: '14px', width: '120px', background: 'var(--border-color)', borderRadius: '4px' }} />
              <span style={{ display: 'inline-block', height: '10px', width: '60px', background: 'var(--border-color)', borderRadius: '4px' }} />
            </div>
          </div>
        ))}
      </div>
    );
  }

  if (error) {
    return (
      <div className="dash-progress-empty" style={{ borderColor: 'var(--accent-border, #e2e8f0)' }}>
        <BookOpen size={22} style={{ color: 'var(--text-light)' }} />
        <p>Unable to load recent lectures.</p>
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
    );
  }

  if (recentLectures.length === 0) {
    return (
      <EmptyState
        icon={BookOpen}
        compact
        title="Your learning history will appear here"
        description="Process a YouTube lecture and its study pack shows up here for one-click access."
        action={
          <Button variant="primary" size="sm" icon={Sparkles} onClick={() => navigate('/process')}>
            Process your first lecture
          </Button>
        }
      />
    );
  }

  return (
    <div className="dash-recent-list">
      {recentLectures.map((item, idx) => {
        const vid = item.videoId || item.video_id;
        const tid = item.taskId || item.task_id;
        return (
          <div key={tid || vid || idx} className="dash-recent-row">
            <RowThumb videoId={vid} />

            <div className="dash-recent-info">
              <span className="dash-recent-title lai-line-clamp-2">{item.title || 'Untitled Study Pack'}</span>
              <span className="dash-recent-meta">
                <Badge variant="success" size="sm">Completed</Badge>
                <span className="dash-recent-when">
                  <Clock size={11} /> {formatWhen(item)}
                </span>
              </span>
            </div>

            <Button variant="outline" size="sm" icon={ArrowRight} iconPosition="right" onClick={() => onOpen(item)}>
              Open Study Pack
            </Button>
          </div>
        );
      })}
    </div>
  );
}
