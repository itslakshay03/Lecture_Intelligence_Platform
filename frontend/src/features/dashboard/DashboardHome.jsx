import React, { useState, useEffect, useCallback } from 'react';
import { useNavigate } from 'react-router-dom';
import { ArrowRight } from 'lucide-react';
import Button from '@/components/ui/Button';
import DashboardHero from './components/DashboardHero';
import ContinueLearningCard from './components/ContinueLearningCard';
import ProgressPanel from './components/ProgressPanel';
import RecentLectures from './components/RecentLectures';
import { fetchDashboardStatsApi, fetchLearningProgressApi } from '@/api/client';
import { normalizeLecture } from '@/features/lecture/LectureContext';
import { useAuth } from '@/features/auth/AuthContext';

/** The bottom "Recent lectures" column shows up to 5 recent completed lectures. */
const RECENT_PREVIEW_COUNT = 5;

/**
 * The Dashboard home screen — connected authoritatively to GET /dashboard/stats
 * and GET /learning/progress.
 *
 * Automatically loads user-specific statistics and learning progress on mount,
 * and refreshes when lectures complete or the authenticated user changes.
 */
export default function DashboardHome({ recentLectures = [], onOpenLecture, onSubmitUrl, isLoading }) {
  const navigate = useNavigate();
  const { user, isAuthenticated } = useAuth();

  const [stats, setStats] = useState(null);
  const [isLoadingStats, setIsLoadingStats] = useState(true);
  const [statsError, setStatsError] = useState(null);

  const [learningProgress, setLearningProgress] = useState(null);
  const [isLoadingProgress, setIsLoadingProgress] = useState(true);
  const [progressError, setProgressError] = useState(null);

  const fetchStats = useCallback(async (isMountedRef = { current: true }) => {
    if (!isAuthenticated) {
      if (isMountedRef.current) {
        setStats(null);
        setIsLoadingStats(false);
      }
      return;
    }

    if (isMountedRef.current) {
      setIsLoadingStats(true);
      setStatsError(null);
    }

    try {
      const data = await fetchDashboardStatsApi();
      if (isMountedRef.current) {
        setStats(data);
      }
    } catch (err) {
      if (isMountedRef.current) {
        console.warn('Failed fetching dashboard statistics:', err);
        setStatsError(err.message || 'Unable to load dashboard data.');
      }
    } finally {
      if (isMountedRef.current) {
        setIsLoadingStats(false);
      }
    }
  }, [isAuthenticated]);

  const fetchProgress = useCallback(async (isMountedRef = { current: true }) => {
    if (!isAuthenticated) {
      if (isMountedRef.current) {
        setLearningProgress(null);
        setIsLoadingProgress(false);
      }
      return;
    }

    if (isMountedRef.current) {
      setIsLoadingProgress(true);
      setProgressError(null);
    }

    try {
      const data = await fetchLearningProgressApi();
      if (isMountedRef.current) {
        setLearningProgress(data);
      }
    } catch (err) {
      if (isMountedRef.current) {
        console.warn('Failed fetching learning progress:', err);
        setProgressError(err.message || 'Unable to load learning progress.');
      }
    } finally {
      if (isMountedRef.current) {
        setIsLoadingProgress(false);
      }
    }
  }, [isAuthenticated]);

  // Trigger stats and learning progress fetch only when auth changes or a new lecture is added/updated
  const recentCount = recentLectures?.length ?? 0;
  const latestLectureId = recentLectures?.[0]?.taskId || recentLectures?.[0]?.task_id;
  const latestLectureStatus = recentLectures?.[0]?.status;

  useEffect(() => {
    const isMountedRef = { current: true };
    fetchStats(isMountedRef);
    fetchProgress(isMountedRef);

    return () => {
      isMountedRef.current = false;
    };
  }, [user?.id, isAuthenticated, recentCount, latestLectureId, latestLectureStatus, fetchStats, fetchProgress]);

  const handleRetryStats = useCallback(() => {
    fetchStats({ current: true });
  }, [fetchStats]);

  const handleRetryProgress = useCallback(() => {
    fetchProgress({ current: true });
  }, [fetchProgress]);

  // Normalize recent lectures returned directly from the backend
  const recentList = Array.isArray(stats?.recent_lectures)
    ? stats.recent_lectures.map(normalizeLecture).filter(Boolean)
    : [];

  const hasHistory = (stats?.total_lectures ?? 0) > 0 || recentList.length > 0;

  return (
    <div className="dash-root">
      <DashboardHero onSubmit={onSubmitUrl} isLoading={isLoading} />

      <div className="dash-focus-grid">
        <ContinueLearningCard
          recentLectures={recentList}
          isLoading={isLoadingStats}
          onOpen={onOpenLecture}
        />
        <ProgressPanel
          stats={stats}
          progress={learningProgress}
          isLoading={isLoadingStats || isLoadingProgress}
          error={statsError || progressError}
          onRetry={() => {
            handleRetryStats();
            handleRetryProgress();
          }}
        />
      </div>

      <section className="dash-card dash-recent-section">
          <div className="dash-card-head">
            <div>
              <h2 className="dash-card-title">Recent Study Packs</h2>
              <p className="dash-card-subtitle">Reopen lectures you have recently worked with.</p>
            </div>
            {hasHistory && (
              <Button variant="ghost" size="sm" icon={ArrowRight} iconPosition="right" onClick={() => navigate('/library')}>
                View All
              </Button>
            )}
          </div>
          <RecentLectures
            recentLectures={recentList.slice(0, RECENT_PREVIEW_COUNT)}
            isLoading={isLoadingStats}
            error={statsError}
            onOpen={onOpenLecture}
            onRetry={handleRetryStats}
          />
      </section>
    </div>
  );
}
