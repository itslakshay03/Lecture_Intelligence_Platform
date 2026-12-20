import React, { useMemo } from 'react';
import {
  ArrowRight,
  BookOpen,
  CalendarDays,
  Clock3,
  Cpu,
  Database,
  ExternalLink,
  GitBranch,
  HardDrive,
  Layers,
  Lightbulb,
  List,
  Monitor,
  Play,
  PlayCircle,
  Settings,
  Timer,
  Video,
  Zap,
} from 'lucide-react';
import { slugify, stripInternalMarkers, stripLeadingEmoji } from '@/features/studypack/lib/notes';

function cleanText(value = '') {
  return stripInternalMarkers(value)
    .replace(/\[?\s*(?:\u23f1\ufe0f?\s*)?\d{1,2}:\d{2}(?::\d{2})?\s*\]?/g, '')
    .replace(/[*_`#]/g, '')
    .replace(/\s+/g, ' ')
    .trim();
}

function formatDuration(seconds) {
  const total = Number(seconds);
  if (!Number.isFinite(total) || total <= 0) return '';
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const secs = Math.floor(total % 60);
  return hours > 0
    ? `${hours}:${String(minutes).padStart(2, '0')}:${String(secs).padStart(2, '0')}`
    : `${minutes}:${String(secs).padStart(2, '0')}`;
}

function buildConcepts(topics = []) {
  // A generated topic is the pipeline's semantic unit for material actually
  // taught in the lecture. Bold phrases inside a topic are often attributes,
  // values, or examples ("4-bit", "Total Fields", etc.), not independent
  // concepts, so counting them inflated the result and previously hit a
  // hard-coded 16-card ceiling on almost every long lecture.
  const values = topics
    .map((topic) => cleanText(stripLeadingEmoji(topic?.title || '')))
    .filter(Boolean);
  const seen = new Set();
  return values.filter((value) => {
    const key = value
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, ' ')
      .trim();
    if (!key) return false;
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}

function findTopicForTimestamp(topics, label) {
  const target = slugify(label || '');
  if (!target) return null;
  return topics.find((topic) => {
    const topicSlug = slugify(topic?.title || '');
    return topicSlug === target || topicSlug.includes(target) || target.includes(topicSlug);
  }) || null;
}

function conceptIconFor(label) {
  const value = label.toLowerCase();
  if (/time|schedul/.test(value)) return CalendarDays;
  if (/cpu|processor/.test(value)) return Cpu;
  if (/input|output|i\/o|storage|memory/.test(value)) return HardDrive;
  if (/database|data/.test(value)) return Database;
  if (/process|workflow/.test(value)) return GitBranch;
  if (/execut|preempt|interrupt/.test(value)) return Zap;
  if (/system|operating/.test(value)) return Monitor;
  if (/layer|tier|architect|multi/.test(value)) return Layers;
  if (/setting|mechanic/.test(value)) return Settings;
  if (/duration|clock/.test(value)) return Timer;
  return BookOpen;
}

export default function LectureOverview({ studyPack, contentMap = [], iframeSrc, seekTime, isPlaying, onSeek }) {
  const topicData = studyPack?.topics;
  const topics = useMemo(() => (Array.isArray(topicData) ? topicData : []), [topicData]);
  const concepts = useMemo(() => buildConcepts(topics), [topics]);
  const videoId = studyPack?.video_id;
  const duration = studyPack?.video_duration_formatted || formatDuration(studyPack?.video_duration);
  const metadata = studyPack?.video_metadata || studyPack?.source_metadata || studyPack?.metadata || {};
  const channel = studyPack?.channel || studyPack?.channel_name || metadata?.channel || metadata?.channel_name;
  const subject = studyPack?.subject || metadata?.subject;
  const details = [
    duration && { label: 'Duration', value: duration, icon: Clock3 },
    channel && { label: 'Channel', value: channel, icon: Video },
    subject && { label: 'Subject', value: subject, icon: BookOpen },
  ].filter(Boolean);
  const toneNames = ['violet', 'rose', 'emerald', 'amber', 'blue', 'cyan'];

  return (
    <div className="ov-root">
      <div className="ov-layout">
        <section className="ov-card ov-map" aria-labelledby="ov-map-title">
          <header className="ov-section-head">
            <div className="ov-heading-copy">
              <span className="ov-heading-icon" aria-hidden="true"><List size={23} /></span>
              <div>
                <h2 id="ov-map-title">Lecture Content Map</h2>
                <p>Everything discussed in this lecture, organized by timestamp.</p>
              </div>
            </div>
            {contentMap.length > 0 && (
              <span className="ov-section-count">{contentMap.length} sections</span>
            )}
          </header>

          {contentMap.length > 0 ? (
            <ol
              className="ov-map-list"
              tabIndex={0}
              aria-label="Timestamped lecture sections"
            >
              {contentMap.map((item, index) => {
                const topic = findTopicForTimestamp(topics, item.label);
                const description = cleanText(item?.description || topic?.key_points?.[0] || '');
                const hasTimestamp = item.sec !== null && item.sec !== undefined;
                const active = hasTimestamp && isPlaying && seekTime === item.sec;

                return (
                  <li className={`ov-map-row${active ? ' is-active' : ''}${hasTimestamp ? '' : ' is-untimed'}`} key={`${item.sec ?? 'untimed'}-${item.label}-${index}`}>
                    <span className="ov-map-index">{String(index + 1).padStart(2, '0')}</span>
                    {hasTimestamp ? (
                      <button
                        type="button"
                        className="ov-time-button"
                        onClick={() => onSeek(item.sec)}
                        aria-label={`Play ${item.label} at ${item.time}`}
                      >
                        <Play size={11} fill="currentColor" aria-hidden="true" />
                        {item.time}
                      </button>
                    ) : (
                      <span className="ov-time-missing">No timestamp</span>
                    )}
                    <div className="ov-map-copy">
                      <h3>{item.label}</h3>
                      {description && <p>{description}</p>}
                    </div>
                    {hasTimestamp && (
                      <button type="button" className="ov-play-button" onClick={() => onSeek(item.sec)}>
                        <Play size={13} fill="currentColor" aria-hidden="true" />
                        <span>Play</span>
                        <ArrowRight size={15} aria-hidden="true" />
                      </button>
                    )}
                  </li>
                );
              })}
            </ol>
          ) : (
            <div className="ov-empty-map">Grounded timestamps are not available for this lecture.</div>
          )}
        </section>

        <section className="ov-card ov-source" aria-labelledby="ov-source-title">
          <header className="ov-source-head">
            <div className="ov-heading-copy">
              <span className="ov-heading-icon" aria-hidden="true"><Video size={21} /></span>
              <h2 id="ov-source-title">Source Lecture</h2>
            </div>
            {duration && (
              <span className="ov-duration"><Clock3 size={13} aria-hidden="true" /> {duration}</span>
            )}
          </header>

          {videoId ? (
            <div className="ov-player">
              <iframe
                key={`${videoId}-${seekTime}-${isPlaying ? 'playing' : 'paused'}`}
                src={iframeSrc}
                title="Source YouTube lecture"
                allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture"
                allowFullScreen
              />
            </div>
          ) : (
            <div className="ov-player-empty">
              <PlayCircle size={32} aria-hidden="true" />
              <span>No source video is available.</span>
            </div>
          )}

          {videoId && (
            <a className="ov-youtube-button" href={`https://www.youtube.com/watch?v=${videoId}${seekTime > 0 ? `&t=${seekTime}s` : ''}`} target="_blank" rel="noreferrer">
              <Play size={13} fill="currentColor" aria-hidden="true" />
              Watch on YouTube
              <ExternalLink size={14} aria-hidden="true" />
            </a>
          )}
        </section>

        <section className="ov-card ov-concepts" aria-labelledby="ov-concepts-title">
          <header className="ov-section-head ov-concepts-head">
            <div className="ov-heading-copy">
              <span className="ov-heading-icon ov-heading-icon-warm" aria-hidden="true"><Lightbulb size={23} /></span>
              <div>
                <h2 id="ov-concepts-title">Concepts Covered</h2>
                <p>Key concepts discussed in this lecture (extracted from transcript).</p>
              </div>
            </div>
            {concepts.length > 0 && <span className="ov-section-count">{concepts.length} concepts</span>}
          </header>

          {concepts.length > 0 ? (
            <div className="ov-concept-grid">
              {concepts.map((concept, index) => {
                const Icon = conceptIconFor(concept);
                return (
                  <article className={`ov-concept-card ov-tone-${toneNames[index % toneNames.length]}`} key={concept}>
                    <Icon size={20} aria-hidden="true" />
                    <span>{concept}</span>
                    <small>{index + 1}</small>
                  </article>
                );
              })}
            </div>
          ) : (
            <p className="ov-muted-copy">No separate concept list was extracted for this lecture.</p>
          )}
        </section>

        {details.length > 0 && (
          <section className="ov-card ov-details" aria-labelledby="ov-details-title">
            <header className="ov-source-head">
              <div className="ov-heading-copy">
                <span className="ov-heading-icon" aria-hidden="true"><BookOpen size={21} /></span>
                <h2 id="ov-details-title">Lecture Details</h2>
              </div>
            </header>
            <dl className="ov-detail-list">
              {details.map(({ label, value, icon: Icon }) => (
                <div className="ov-detail-row" key={label}>
                  <dt><Icon size={17} aria-hidden="true" /> {label}</dt>
                  <dd>{value}</dd>
                </div>
              ))}
            </dl>
          </section>
        )}
      </div>
    </div>
  );
}
