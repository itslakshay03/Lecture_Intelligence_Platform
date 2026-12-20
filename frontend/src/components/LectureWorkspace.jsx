import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  ArrowLeft,
  FileText,
  HelpCircle,
  Layers,
  Calendar,
  BookOpen,
  Clock3,
  LayoutDashboard,
  Minus,
  Plus,
  Type,
  Video,
} from 'lucide-react';
import Badge from './ui/Badge';
import { LoadingPanel } from './ui/Spinner';
import NotesWorkspace from '@/features/studypack/NotesWorkspace';
import TopicsView from './TopicsView';
import QuizWorkspace from '@/features/quiz/QuizWorkspace';
import FlashcardsWorkspace from '@/features/flashcards/FlashcardsWorkspace';
import RevisionWorkspace from '@/features/revision/RevisionWorkspace';
import InterviewWorkspace from '@/features/interview/InterviewWorkspace';
import LectureOverview from './LectureOverview';
import DownloadPdfButton from '@/features/studypack/DownloadPdfButton';
import {
  NOTES_FONT_SIZE_MIN,
  NOTES_FONT_SIZE_MAX,
  readNotesFontSize,
  writeNotesFontSize,
} from '@/features/studypack/lib/fontSizePref';
import { parseNotes, slugify } from '@/features/studypack/lib/notes';
import {
  formatTimestamp,
  normalizeTimestamp,
  normalizeTimestampRecords,
  timestampFromRecord,
} from '@/lib/timestamps';

function formatHeaderDuration(seconds) {
  const total = Number(seconds);
  if (!Number.isFinite(total) || total <= 0) return null;
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const remainingSeconds = Math.floor(total % 60);
  return hours > 0
    ? `${hours}h ${minutes}m`
    : `${minutes}m ${String(remainingSeconds).padStart(2, '0')}s`;
}

export default function LectureWorkspace({ studyPack, taskId, onBack, activeTabOverride = null, backLabel = 'Back to Dashboard' }) {
  const [activeTab, setActiveTab] = useState(activeTabOverride || 'overview');
  const [seekTime, setSeekTime] = useState(0);
  const [seekRequest, setSeekRequest] = useState(0);
  const [isPlaying, setIsPlaying] = useState(false);
  const [notesFontSize, setNotesFontSize] = useState(readNotesFontSize);
  const contentScrollRef = useRef(null);

  useEffect(() => {
    setActiveTab(activeTabOverride || 'overview');
    setSeekTime(0);
    setSeekRequest(0);
    setIsPlaying(false);
  }, [studyPack?.video_id, activeTabOverride]);

  useEffect(() => {
    contentScrollRef.current?.scrollTo({ top: 0, behavior: 'smooth' });
  }, [activeTab]);

  useEffect(() => {
    writeNotesFontSize(notesFontSize);
  }, [notesFontSize]);

  // Real slugs of the rendered Notes sections — used to make revision-plan
  // topics clickable only when they genuinely map to a section. Kept above the
  // early return so the Hook order is stable.
  const noteSections = useMemo(
    () => parseNotes(studyPack?.notes_markdown || '').sections,
    [studyPack],
  );

  if (!studyPack) {
    return <LoadingPanel label="Loading your study pack…" minHeight="60vh" />;
  }

  const { video_id, title, topics, quiz, flashcards, revision_plan, interview_questions } = studyPack;
  const sourceMetadata = studyPack.video_metadata || studyPack.source_metadata || studyPack.metadata || {};
  const channel = studyPack.channel || studyPack.channel_name || sourceMetadata.channel || sourceMetadata.channel_name;
  const subject = studyPack.subject || sourceMetadata.subject;
  const headerDuration = studyPack.video_duration_formatted || formatHeaderDuration(studyPack.video_duration);
  const thumbnailUrl = video_id ? `https://i.ytimg.com/vi/${video_id}/mqdefault.jpg` : null;

  const resolveTopicToNotes = (topicText) => {
    const s = slugify(topicText || '');
    if (!s) return null;
    const matchingSection = noteSections.find((section) => section.slug === s)
      || noteSections.find((section) => (
        section.slug.length > 8 && s.includes(section.slug)
      ) || (
        s.length > 8 && section.slug.includes(s)
      ));
    return matchingSection?.slug || null;
  };
  const openNotesAnchor = (slug) => {
    setActiveTab('notes');
    // Keep cross-tab navigation inside the Notes pane so the app shell stays put.
    const scrollToSection = () => {
      const node = document.getElementById(slug);
      const scroller = node?.closest('.sp-content');
      if (!node || !scroller) return;
      const top = scroller.scrollTop
        + node.getBoundingClientRect().top
        - scroller.getBoundingClientRect().top
        - 16;
      scroller.scrollTo({ top: Math.max(0, top), behavior: 'smooth' });
    };
    window.setTimeout(scrollToSection, 120);
    window.setTimeout(scrollToSection, 380);
  };
  // Calculated resource counts
  const totalQuiz = quiz?.length || 0;
  const totalFlashcards = flashcards?.length || 0;
  const totalTopics = topics?.length || 0;
  const totalRevision = revision_plan?.length || 0;
  const totalInterview = (interview_questions?.basic?.length || 0) + (interview_questions?.intermediate?.length || 0) + (interview_questions?.advanced?.length || 0);

  const navTabs = [
    { id: 'overview', label: 'Overview', icon: LayoutDashboard, count: null },
    { id: 'notes', label: 'Notes', icon: FileText, count: null },
    { id: 'topics', label: 'Topics', icon: Layers, count: totalTopics },
    { id: 'quiz', label: 'Quiz', icon: HelpCircle, count: totalQuiz },
    { id: 'flashcards', label: 'Flashcards', icon: Layers, count: totalFlashcards },
    { id: 'revision', label: 'Revision', icon: Calendar, count: totalRevision },
    { id: 'interview', label: 'Important Questions', icon: BookOpen, count: totalInterview }
  ];

  // Video Seek Handler
  const handleSeek = (seconds) => {
    const normalized = normalizeTimestamp(seconds);
    if (normalized === null || (studyPack.video_duration > 0 && normalized >= studyPack.video_duration)) return;
    setSeekTime(Math.floor(normalized));
    setSeekRequest((request) => request + 1);
    setIsPlaying(true);
    setActiveTab('overview');
  };

  const iframeSrc = video_id
    ? `https://www.youtube.com/embed/${video_id}?autoplay=${isPlaying ? 1 : 0}&start=${seekTime}&playsinline=1&rel=0&enablejsapi=1&lectra_seek=${seekRequest}`
    : null;

  // Keep only grounded timestamps supplied by the backend, or explicit timing
  // attached to topics. Never manufacture evenly distributed timestamps.
  const getLectureContentMap = () => {
    const videoDuration = studyPack?.video_duration || 0;
    const canonical = Array.isArray(studyPack?.content_map) ? studyPack.content_map : null;
    if (canonical) {
      return canonical.map((item) => {
        const seconds = timestampFromRecord(item);
        const valid = seconds !== null && (videoDuration <= 0 || seconds < videoDuration);
        return {
          ...item,
          label: item?.label || item?.title || 'Lecture section',
          sec: valid ? Math.floor(seconds) : null,
          start_seconds: valid ? Math.floor(seconds) : null,
          time: valid ? formatTimestamp(seconds) : null,
        };
      }).filter((item) => item.sec !== null);
    }

    const grounded = normalizeTimestampRecords(studyPack?.timestamps, videoDuration);
    if (grounded.length > 0) return grounded;
    return (topics || []).map((topic) => {
      const seconds = timestampFromRecord(topic);
      const valid = seconds !== null && (videoDuration <= 0 || seconds < videoDuration);
      return {
        label: topic?.title || 'Lecture section',
        description: topic?.key_points?.[0] || '',
        sec: valid ? Math.floor(seconds) : null,
        start_seconds: valid ? Math.floor(seconds) : null,
        time: valid ? formatTimestamp(seconds) : null,
      };
    });
  };

  const contentMap = getLectureContentMap();

  // A topic can carry its own grounded timestamp or match a timestamped
  // content-map section. We deliberately do not invent a time when neither is
  // available, because an inaccurate video jump is worse than a disabled one.
  const resolveTopicTimestamp = (topic) => {
    const videoDuration = studyPack?.video_duration || 0;
    const directSeconds = timestampFromRecord(topic);
    if (directSeconds !== null && (videoDuration <= 0 || directSeconds < videoDuration)) {
      return Math.floor(directSeconds);
    }

    const topicSlug = slugify(topic?.title || '');
    if (!topicSlug) return null;
    const matchingSection = contentMap.find((item) => {
      const sectionSlug = slugify(item?.label || item?.title || '');
      return sectionSlug === topicSlug
        || (sectionSlug.length > 8 && topicSlug.includes(sectionSlug))
        || (topicSlug.length > 8 && sectionSlug.includes(topicSlug));
    });
    return matchingSection?.sec ?? null;
  };

  return (
    <div style={{
      display: 'flex',
      flexDirection: 'column',
      height: 'calc(100dvh - var(--topbar-height))',
      minHeight: 0,
      overflow: 'hidden',
      backgroundColor: 'var(--bg-main)'
    }}>
      {/* Lecture identity and the study tools form one compact, two-row header. */}
      <header className="workspace-header">
        <div className="workspace-header-main">
          <div className="workspace-title-row">
            {onBack && (
              <button
                onClick={onBack}
                className="workspace-back-button"
                aria-label={backLabel}
                title={backLabel}
              >
                <ArrowLeft size={14} /> {backLabel}
              </button>
            )}

            <div className="workspace-thumb" aria-hidden="true">
              {thumbnailUrl && (
                <img
                  src={thumbnailUrl}
                  alt=""
                  onError={(event) => { event.currentTarget.style.display = 'none'; }}
                />
              )}
              <Video size={20} />
            </div>

            <div className="workspace-title-copy">
              <div className="workspace-title-line">
                <h1 title={title || 'Lecture Study Workspace'}>
                  {title || 'Lecture Study Workspace'}
                </h1>
                <Badge variant="indigo" className="workspace-source-badge">YouTube Lecture</Badge>
              </div>
              <div className="workspace-lecture-meta" aria-label="Lecture details">
                {subject && <span><BookOpen size={13} /> {subject}</span>}
                {channel && <span><Video size={13} /> {channel}</span>}
                {headerDuration && <span><Clock3 size={13} /> {headerDuration}</span>}
              </div>
            </div>
          </div>

          {activeTab === 'notes' && (
            <div className="workspace-notes-actions" aria-label="Notes reading controls">
              <span className="sp-reading-size-label">
                <Type size={14} /> Text size
              </span>
              <div className="sp-fontctl" role="group" aria-label="Text size">
                <button
                  type="button"
                  onClick={() => setNotesFontSize((size) => Math.max(NOTES_FONT_SIZE_MIN, size - 1))}
                  aria-label="Smaller text"
                  disabled={notesFontSize <= NOTES_FONT_SIZE_MIN}
                >
                  <Minus size={14} />
                </button>
                <span>{notesFontSize}px</span>
                <button
                  type="button"
                  onClick={() => setNotesFontSize((size) => Math.min(NOTES_FONT_SIZE_MAX, size + 1))}
                  aria-label="Larger text"
                  disabled={notesFontSize >= NOTES_FONT_SIZE_MAX}
                >
                  <Plus size={14} />
                </button>
              </div>
              {taskId && <DownloadPdfButton taskId={taskId} className="workspace-download-button" />}
            </div>
          )}
        </div>

        <nav className="workspace-tabs lai-no-scrollbar" aria-label="Study tools">
          {navTabs.map((tab) => {
            const Icon = tab.icon;
            const isActive = activeTab === tab.id;
            return (
              <button
                key={tab.id}
                onClick={() => setActiveTab(tab.id)}
                className={`workspace-tab${isActive ? ' is-active' : ''}`}
              >
                <Icon size={15} />
                <span>{tab.label}</span>
                {tab.count !== null && (
                  <span className="workspace-tab-count">
                    {tab.count}
                  </span>
                )}
              </button>
            );
          })}
        </nav>
      </header>

      {/* 3. Main Workspace Area */}
      <main
        ref={contentScrollRef}
        style={{
          flex: 1,
          minHeight: 0,
          overflowY: ['notes', 'quiz', 'flashcards', 'interview'].includes(activeTab) ? 'hidden' : 'auto',
          overscrollBehavior: 'contain',
          scrollbarGutter: 'stable'
        }}
      >
        {/* Overview: lecture structure first, source video second */}
        {activeTab === 'overview' && (
          <LectureOverview
            studyPack={studyPack}
            contentMap={contentMap}
            iframeSrc={iframeSrc}
            seekTime={seekTime}
            isPlaying={isPlaying}
            onSeek={handleSeek}
          />
        )}

        {/* Resource Tabs Renderers */}
        {activeTab === 'notes' && (
          <NotesWorkspace studyPack={studyPack} taskId={taskId} onSeek={handleSeek} fontSize={notesFontSize} />
        )}
        {activeTab === 'topics' && (
          <TopicsView
            topics={topics}
            resolveVideoTimestamp={resolveTopicTimestamp}
            onViewNotes={(topic) => {
              const notesSlug = resolveTopicToNotes(topic?.title);
              if (notesSlug) openNotesAnchor(notesSlug);
              else setActiveTab('notes');
            }}
            onJumpVideo={(topic) => {
              const seconds = resolveTopicTimestamp(topic);
              if (seconds !== null) handleSeek(seconds);
            }}
          />
        )}
        {activeTab === 'quiz' && (
          <QuizWorkspace quiz={quiz} taskId={taskId} onBack={() => setActiveTab('overview')} />
        )}
        {activeTab === 'flashcards' && (
          <FlashcardsWorkspace key={taskId || video_id} flashcards={flashcards} taskId={taskId} onBack={() => setActiveTab('overview')} />
        )}
        {activeTab === 'revision' && (
          <RevisionWorkspace
            revision={revision_plan}
            onBack={() => setActiveTab('overview')}
            onResolveTopic={resolveTopicToNotes}
            onOpenNotesAnchor={openNotesAnchor}
          />
        )}
        {activeTab === 'interview' && (
          <InterviewWorkspace interview={interview_questions} topics={topics} lectureTitle={title} />
        )}
      </main>
    </div>
  );
}
