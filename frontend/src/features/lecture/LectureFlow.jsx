import React, { lazy, Suspense, useState, useEffect, useCallback, useRef } from 'react';
import DashboardHome from '@/features/dashboard/DashboardHome';
import ProcessLectureHome from '@/features/dashboard/ProcessLectureHome';
import ProcessingView from '@/components/ProcessingView';
import { useToast } from '@/components/ui/Toast';
import { LoadingPanel } from '@/components/ui/Spinner';
import { submitYoutubeUrl, fetchTaskStatus, fetchTaskContent } from '@/api/client';
import { useLectures } from '@/features/lecture/LectureContext';

const LectureWorkspace = lazy(() => import('@/components/LectureWorkspace'));

/**
 * The end-to-end "paste a YouTube URL -> processing -> study workspace" flow.
 *
 * This is the original App.jsx experience preserved intact against the tested
 * backend contract (POST /youtube, GET /tasks/{id}, GET /tasks/{id}/content).
 * Only the outer chrome (sidebar / theme toggle) was lifted out to AppShell;
 * the request/poll/persist logic is backed by SQLite via LectureContext.
 *
 * `homeVariant` picks which presentational component renders during the
 * idle 'hero' state — Dashboard (overview, with a compact inline Process
 * Lecture card) vs. the dedicated Process Lecture page. Both now receive
 * the same real onSubmitUrl/isLoading from this component; submit/poll/
 * persist logic below is identical and shared, only presentation differs.
 */
export default function LectureFlow({ homeVariant = 'dashboard' }) {
  const toast = useToast();
  const { lectures: cloudLectures, refreshLectures, addOrUpdateLecture } = useLectures();

  const [view, setView] = useState('hero'); // 'hero' | 'processing' | 'dashboard'
  const [currentTaskId, setCurrentTaskId] = useState(null);
  const [taskStatus, setTaskStatus] = useState(null);
  const [studyPack, setStudyPack] = useState(null);
  const [isLoading, setIsLoading] = useState(false);
  const activeTaskRef = useRef(null);
  const contentRequestRef = useRef({ sequence: 0, controller: null });
  const submitSequenceRef = useRef(0);

  // True only while reopening an already-completed lecture from Dashboard
  // (Continue Learning / Recent Lectures) — a lightweight loading state,
  // distinct from the full multi-stage ProcessingView used for a fresh
  // submission, so re-clicking a card mid-fetch can't fire a second fetch.
  const [isOpeningRecent, setIsOpeningRecent] = useState(false);

  const loadCompletedTask = useCallback(
    async (taskId) => {
      const sequence = contentRequestRef.current.sequence + 1;
      contentRequestRef.current.controller?.abort();
      const controller = new AbortController();
      contentRequestRef.current = { sequence, controller };
      try {
        setTaskStatus({ status: 'processing', message: 'Loading Study Pack...' });
        const pack = await fetchTaskContent(taskId, { signal: controller.signal });
        if (
          controller.signal.aborted
          || contentRequestRef.current.sequence !== sequence
          || activeTaskRef.current !== taskId
        ) return;
        setStudyPack(pack);
        setView('dashboard');

        const now = new Date();
        const newItem = {
          taskId,
          videoId: pack.video_id,
          title: pack.title || 'Untitled Study Pack',
          createdAt: now.toLocaleDateString('en-US', {
            month: 'short',
            day: 'numeric',
            hour: '2-digit',
            minute: '2-digit',
          }),
          createdAtISO: now.toISOString(),
          resources: ['notes', 'quiz', 'flashcards', 'revision', 'interview'],
        };

        // Update centralized cloud lecture state
        addOrUpdateLecture(newItem);
        refreshLectures();
      } catch (err) {
        if (err?.name === 'AbortError' || controller.signal.aborted) return;
        console.error('Failed loading task content:', err);
        setTaskStatus({ status: 'failed', error: 'Failed to retrieve generated Study Pack data.' });
        toast.error('Could not load study pack', err.message);
      }
    },
    [toast, addOrUpdateLecture, refreshLectures],
  );

  const handleSubmitUrl = useCallback(
    async (url, forceRefresh) => {
      const submitSequence = submitSequenceRef.current + 1;
      submitSequenceRef.current = submitSequence;
      setIsLoading(true);
      setTaskStatus({ status: 'pending', message: 'Submitting request...' });
      setView('processing');

      try {
        const res = await submitYoutubeUrl(url, forceRefresh);
        if (submitSequenceRef.current !== submitSequence) return;
        activeTaskRef.current = res.task_id;
        setCurrentTaskId(res.task_id);

        if (res.status === 'completed') {
          await loadCompletedTask(res.task_id);
        }
      } catch (err) {
        if (submitSequenceRef.current !== submitSequence) return;
        console.error('Submit error:', err);
        setTaskStatus({
          status: 'failed',
          error: err.message || 'Failed to connect to backend server.',
        });
        toast.error('Submission failed', err.message || 'Could not reach the backend.');
      } finally {
        if (submitSequenceRef.current === submitSequence) setIsLoading(false);
      }
    },
    [loadCompletedTask, toast],
  );

  // Poll task status while processing.
  useEffect(() => {
    if (!currentTaskId || view !== 'processing') return undefined;

    const interval = setInterval(async () => {
      const pollingTaskId = currentTaskId;
      try {
        const status = await fetchTaskStatus(pollingTaskId);
        if (activeTaskRef.current !== pollingTaskId) return;
        setTaskStatus(status);

        if (status.status === 'completed') {
          clearInterval(interval);
          await loadCompletedTask(pollingTaskId);
        } else if (status.status === 'failed') {
          clearInterval(interval);
        }
      } catch (err) {
        if (activeTaskRef.current !== pollingTaskId) return;
        console.error('Polling error:', err);
        setTaskStatus({ status: 'failed', error: 'Lost connection to processing task.' });
        clearInterval(interval);
      }
    }, 2000);

    return () => clearInterval(interval);
  }, [currentTaskId, view, loadCompletedTask]);

  const handleNewPack = useCallback(() => {
    submitSequenceRef.current += 1;
    contentRequestRef.current.controller?.abort();
    contentRequestRef.current.sequence += 1;
    activeTaskRef.current = null;
    setCurrentTaskId(null);
    setTaskStatus(null);
    setStudyPack(null);
    setView('hero');
  }, []);

  const handleOpenRecentLecture = useCallback(
    async (item) => {
      if (!item.taskId || isOpeningRecent) return;
      setIsOpeningRecent(true);
      activeTaskRef.current = item.taskId;
      setCurrentTaskId(item.taskId);
      try {
        await loadCompletedTask(item.taskId);
      } finally {
        setIsOpeningRecent(false);
      }
    },
    [loadCompletedTask, isOpeningRecent],
  );

  return (
    <>
      {view === 'hero' && isOpeningRecent && <LoadingPanel label="Opening study pack…" minHeight="60vh" />}

      {view === 'hero' && !isOpeningRecent && (
        homeVariant === 'process' ? (
          <ProcessLectureHome onSubmitUrl={handleSubmitUrl} isLoading={isLoading} />
        ) : (
          <DashboardHome
            recentLectures={cloudLectures}
            onOpenLecture={handleOpenRecentLecture}
            onSubmitUrl={handleSubmitUrl}
            isLoading={isLoading}
          />
        )
      )}

      {view === 'processing' && (
        <ProcessingView taskStatus={taskStatus} onCancel={handleNewPack} />
      )}

      {view === 'dashboard' && (
        <Suspense fallback={<LoadingPanel label="Opening study workspace…" minHeight="60vh" />}>
          <LectureWorkspace
            studyPack={studyPack}
            taskId={currentTaskId}
            onBack={handleNewPack}
            activeTabOverride={null}
          />
        </Suspense>
      )}
    </>
  );
}
