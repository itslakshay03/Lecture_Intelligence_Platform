import React, { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { ArrowRight, PlayCircle, Sparkles, CheckCircle2 } from 'lucide-react';
import Button from '@/components/ui/Button';
import Badge from '@/components/ui/Badge';
import { youtubeThumb, formatWhen } from '../lib/recentLectures';

/**
 * Large "resume" card for the most recent real lecture.
 * Only displays authenticated backend data. Supports loading state.
 */
export default function ContinueLearningCard({ recentLectures = [], isLoading = false, onOpen }) {
  const navigate = useNavigate();
  const [thumbFailed, setThumbFailed] = useState(false);
  const lecture = recentLectures && recentLectures.length > 0 ? recentLectures[0] : null;
  const videoId = lecture?.videoId || lecture?.video_id;

  if (isLoading) {
    return (
      <section className="dash-card dash-continue" style={{ opacity: 0.7 }}>
        <div className="dash-card-head">
          <h2 className="dash-card-title">Continue Studying</h2>
        </div>
        <div className="dash-continue-body">
          <div className="dash-continue-thumb" style={{ background: 'var(--border-color)', borderRadius: '6px' }} />
          <div className="dash-continue-info" style={{ gap: '8px' }}>
            <span style={{ display: 'inline-block', height: '14px', width: '100px', background: 'var(--border-color)', borderRadius: '4px' }} />
            <span style={{ display: 'inline-block', height: '20px', width: '220px', background: 'var(--border-color)', borderRadius: '4px' }} />
            <span style={{ display: 'inline-block', height: '12px', width: '140px', background: 'var(--border-color)', borderRadius: '4px' }} />
          </div>
        </div>
      </section>
    );
  }

  return (
    <section className="dash-card dash-continue">
      <div className="dash-card-head">
        <div>
          <h2 className="dash-card-title">Continue Studying</h2>
          <p className="dash-card-subtitle">Pick up where you left off.</p>
        </div>
      </div>

      {!lecture ? (
        <div className="dash-continue-empty">
          <PlayCircle size={26} style={{ color: 'var(--text-light)' }} />
          <p>No lectures yet. Process your first one to see it here.</p>
        </div>
      ) : (
        <div className="dash-continue-body">
          <div className="dash-continue-thumb">
            {youtubeThumb(videoId) && !thumbFailed ? (
              <img
                src={youtubeThumb(videoId)}
                alt=""
                loading="lazy"
                onError={() => setThumbFailed(true)}
              />
            ) : (
              <PlayCircle size={30} />
            )}
          </div>

          <div className="dash-continue-info">
            <div className="dash-continue-badges">
              <Badge variant="indigo" size="sm">YouTube Lecture</Badge>
              <Badge variant="success" size="sm">Completed</Badge>
            </div>
            <h3 className="dash-continue-lecture-title lai-line-clamp-2">
              {lecture.title || 'Untitled Study Pack'}
            </h3>
            <span className="dash-continue-when">Last studied {formatWhen(lecture)}</span>
            <span className="dash-continue-ready"><CheckCircle2 size={13} /> Study pack ready</span>

            <Button
              variant="primary"
              size="sm"
              icon={ArrowRight}
              iconPosition="right"
              onClick={() => onOpen(lecture)}
              style={{ alignSelf: 'flex-start', marginTop: '0.4rem' }}
            >
              Continue Studying
            </Button>
          </div>
        </div>
      )}

      {!lecture && (
        <Button
          variant="primary"
          size="sm"
          icon={Sparkles}
          onClick={() => navigate('/process')}
          style={{ alignSelf: 'flex-start' }}
        >
          Add Your First Lecture
        </Button>
      )}
    </section>
  );
}
