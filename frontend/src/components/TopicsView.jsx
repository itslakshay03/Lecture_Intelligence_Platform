import React from 'react';
import { ArrowRight, FileText, Layers, Play } from 'lucide-react';
import { formatTimestamp } from '@/lib/timestamps';
import { stripInternalMarkers } from '@/features/studypack/lib/notes';

export default function TopicsView({ topics, onViewNotes, onJumpVideo, resolveVideoTimestamp }) {
  if (!topics || topics.length === 0) {
    return (
      <div style={{ padding: '3rem', textAlign: 'center', color: 'var(--text-muted)' }}>
        <Layers size={40} style={{ marginBottom: '1rem' }} />
        <h3>No lecture topics are available.</h3>
      </div>
    );
  }

  return (
    <section className="topics-view" aria-labelledby="topics-view-title">
      <header className="topics-view-header">
        <h2 id="topics-view-title">Lecture Topics</h2>
        <span>{topics.length} topics</span>
      </header>

      <ol className="topics-list">
        {topics.map((topic, index) => {
          const title = stripInternalMarkers(topic.title) || `Lecture topic ${index + 1}`;
          const videoTimestamp = resolveVideoTimestamp?.(topic);
          const canJumpToVideo = Number.isFinite(videoTimestamp);

          return (
            <li className="topics-list-item" key={topic.id || `${topic.title}-${index}`}>
              <span className="topics-list-number">Topic {index + 1}</span>
              <h3>{title}</h3>
              <div className="topics-list-actions">
                <button
                  type="button"
                  className="topics-list-action topics-list-action-notes"
                  onClick={() => onViewNotes?.(topic)}
                  aria-label={`View ${title} in Notes`}
                  title="View this topic in Notes"
                >
                  <FileText size={16} aria-hidden="true" />
                  <span>View in Notes</span>
                  <ArrowRight size={16} aria-hidden="true" />
                </button>
                <button
                  type="button"
                  className="topics-list-action topics-list-action-video"
                  onClick={() => onJumpVideo?.(topic)}
                  aria-label={canJumpToVideo
                    ? `Jump to ${title} in the video at ${formatTimestamp(videoTimestamp)}`
                    : `No video timestamp is available for ${title}`}
                  title={canJumpToVideo
                    ? `Jump to ${formatTimestamp(videoTimestamp)} in the lecture video`
                    : 'No grounded video timestamp is available for this topic'}
                  disabled={!canJumpToVideo}
                >
                  <Play size={15} fill="currentColor" aria-hidden="true" />
                  <span>Jump to Video{canJumpToVideo ? ` · ${formatTimestamp(videoTimestamp)}` : ''}</span>
                </button>
              </div>
            </li>
          );
        })}
      </ol>
    </section>
  );
}
