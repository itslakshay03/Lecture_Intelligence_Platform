import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { FileText, Clock, AlertTriangle } from 'lucide-react';
import EmptyState from '@/components/ui/EmptyState';
import useMediaQuery from '@/hooks/useMediaQuery';
import MarkdownBody from './MarkdownBody';
import NotesErrorBoundary from './NotesErrorBoundary';
import TableOfContents from './TableOfContents';
import ImportantTopics from './ImportantTopics';
import KeyMoments from './KeyMoments';
import DownloadPdfButton from './DownloadPdfButton';
import { parseNotes, tocFromParsed } from './lib/notes';

export default function NotesWorkspace({ studyPack, taskId, onSeek, fontSize = 15 }) {
  const contentRef = useRef(null);
  const isNarrow = useMediaQuery('(max-width: 1024px)');

  const markdown = studyPack?.notes_markdown || '';
  const parsed = useMemo(() => parseNotes(markdown), [markdown]);
  const toc = useMemo(() => tocFromParsed(parsed), [parsed]);
  const sectionSlugs = useMemo(() => new Set(parsed.sections.map((s) => s.slug)), [parsed]);

  const [activeId, setActiveId] = useState(toc[0]?.id || null);
  const readingMinutes = useMemo(() => {
    const words = (markdown.match(/\S+/g) || []).length;
    return Math.max(1, Math.round(words / 200));
  }, [markdown]);

  // Section scroll-spy against the Notes-only scroll container.
  useEffect(() => {
    const scroller = contentRef.current;
    if (!scroller) return undefined;

    const ids = toc.map((t) => t.id);
    const observer = new IntersectionObserver(
      (entries) => {
        const visible = entries
          .filter((e) => e.isIntersecting)
          .sort((a, b) => a.boundingClientRect.top - b.boundingClientRect.top);
        if (visible[0]) setActiveId(visible[0].target.id);
      },
      { root: scroller, rootMargin: '-16px 0px -70% 0px', threshold: 0 },
    );
    ids.forEach((id) => {
      const node = document.getElementById(id);
      if (node) observer.observe(node);
    });

    return () => {
      observer.disconnect();
    };
  }, [toc]);

  const handleNavigate = useCallback((id) => {
    const node = document.getElementById(id);
    const scroller = contentRef.current;
    if (!node || !scroller) return;

    const top = scroller.scrollTop
      + node.getBoundingClientRect().top
      - scroller.getBoundingClientRect().top
      - 16;
    scroller.scrollTo({ top: Math.max(0, top), behavior: 'smooth' });
    setActiveId(id);
  }, []);

  if (!markdown.trim()) {
    return (
      <div style={{ maxWidth: 720, margin: '0 auto', padding: '2.5rem 1.25rem' }}>
        <EmptyState
          icon={FileText}
          title="Notes aren't available for this lecture"
          description="The study pack was created but no notes content came back. You can still download the PDF or explore the other tabs."
          action={taskId ? <DownloadPdfButton taskId={taskId} variant="primary" label="Download PDF" /> : null}
        />
      </div>
    );
  }

  const hasSections = parsed.sections.length > 0;

  return (
    <div className="sp-root">
      <div className="sp-body">
        {!isNarrow && <TableOfContents entries={toc} activeId={activeId} onNavigate={handleNavigate} variant="sidebar" />}

        <div className="sp-content" ref={contentRef} style={{ fontSize: `${fontSize}px` }}>
          {/* Notes meta strip */}
          <div className="sp-meta">
            <span className="sp-meta-eyebrow">
              <FileText size={13} /> AI study notes
            </span>
            {hasSections && <span>{parsed.sections.length} sections</span>}
            <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
              <Clock size={12} /> {readingMinutes} min read
            </span>
          </div>

          {studyPack?.degraded && (
            <div className="sp-degraded" role="status">
              <AlertTriangle size={16} />
              <div>
                <strong>Degraded notes.</strong>{' '}
                {studyPack.degraded_notice
                  || 'The AI notes model did not respond, so this is a raw transcript extract rather than structured notes. Regenerate this lecture before studying from it.'}
              </div>
            </div>
          )}

          {isNarrow && toc.length >= 2 && (
            <div style={{ marginBottom: '1.25rem' }}>
              <TableOfContents entries={toc} activeId={activeId} onNavigate={handleNavigate} variant="inline" />
            </div>
          )}

          {!hasSections ? (
            <NotesErrorBoundary fallbackText={markdown}>
              <section id="sp-overview" className="sp-notes">
                <MarkdownBody>{parsed.intro || markdown}</MarkdownBody>
              </section>
            </NotesErrorBoundary>
          ) : (
            <>
              {parsed.intro && (
                <section id="sp-overview" className="sp-notes sp-intro">
                  <NotesErrorBoundary fallbackText={parsed.intro}>
                    <MarkdownBody>{parsed.intro}</MarkdownBody>
                  </NotesErrorBoundary>
                </section>
              )}

              {studyPack?.topics?.length > 0 && (
                <section className="sp-block">
                  <h2 className="sp-block-title">What this lecture covers</h2>
                  <ImportantTopics
                    topics={studyPack.topics}
                    sectionSlugs={sectionSlugs}
                    onJump={handleNavigate}
                  />
                </section>
              )}

              {Array.isArray(studyPack?.timestamps) && studyPack.timestamps.length > 1 && (
                <section className="sp-block">
                  <h2 className="sp-block-title">
                    Key moments <span className="sp-block-sub">— jump to the video</span>
                  </h2>
                  <KeyMoments
                    timestamps={studyPack.timestamps}
                    duration={studyPack.video_duration || 0}
                    onSeek={onSeek}
                  />
                </section>
              )}

              {parsed.sections.map((s, i) => (
                <section key={s.slug} id={s.slug} className="sp-section">
                  <div className="sp-section-head">
                    <span className="sp-section-num">{i + 1}</span>
                    <h2 className="sp-section-title">{s.heading}</h2>
                  </div>
                  <div className="sp-notes sp-section-body">
                    <NotesErrorBoundary fallbackText={s.body}>
                      <MarkdownBody>{s.body}</MarkdownBody>
                    </NotesErrorBoundary>
                  </div>
                </section>
              ))}
            </>
          )}
        </div>
      </div>
    </div>
  );
}
