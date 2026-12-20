import React, { lazy, Suspense } from 'react';
import { Navigate, Route, Routes } from 'react-router-dom';
import AppShell from '@/layouts/AppShell';
import ProtectedRoute from '@/features/auth/ProtectedRoute';
import PublicOnlyRoute from '@/features/auth/PublicOnlyRoute';
import { LoadingPanel } from '@/components/ui/Spinner';

const DashboardPage = lazy(() => import('@/pages/DashboardPage'));
const LectureProcessingPage = lazy(() => import('@/pages/LectureProcessingPage'));
const LibraryPage = lazy(() => import('@/pages/LibraryPage'));
const StudyToolsPage = lazy(() => import('@/pages/StudyToolsPage'));
const SearchPage = lazy(() => import('@/pages/SearchPage'));
const SettingsPage = lazy(() => import('@/pages/SettingsPage'));
const NotFoundPage = lazy(() => import('@/pages/NotFoundPage'));
const LoginPage = lazy(() => import('@/pages/LoginPage'));
const RegisterPage = lazy(() => import('@/pages/RegisterPage'));

function RouteFallback() {
  return <LoadingPanel label="Loading page…" minHeight="60vh" />;
}

/**
 * Route table for LectraAI.
 *
 * Public routes:
 * - /login: Authentication entry point
 * - /register: User account creation
 *
 * Protected workspace routes (AppShell):
 * - /dashboard, /process, /library, /study-tools, /search, /settings
 *
 * Legacy deep links (/notes, /quiz, etc.) safely redirect to /dashboard.
 */
export default function AppRoutes() {
  return (
    <Suspense fallback={<RouteFallback />}>
      <Routes>
      {/* Public Auth Routes */}
      <Route
        path="login"
        element={
          <PublicOnlyRoute>
            <LoginPage />
          </PublicOnlyRoute>
        }
      />
      <Route
        path="register"
        element={
          <PublicOnlyRoute>
            <RegisterPage />
          </PublicOnlyRoute>
        }
      />

      {/* Protected App Workspace */}
      <Route
        element={
          <ProtectedRoute>
            <AppShell />
          </ProtectedRoute>
        }
      >
        <Route index element={<Navigate to="/dashboard" replace />} />
        <Route path="dashboard" element={<DashboardPage />} />
        <Route path="process" element={<LectureProcessingPage />} />
        <Route path="library" element={<LibraryPage />} />
        <Route path="study-tools" element={<StudyToolsPage />} />
        <Route path="search" element={<SearchPage />} />
        <Route path="settings" element={<SettingsPage />} />

        {/* Legacy deep links — redirect rather than 404 or dead-end stub. */}
        <Route path="notes" element={<Navigate to="/dashboard" replace />} />
        <Route path="quiz" element={<Navigate to="/dashboard" replace />} />
        <Route path="flashcards" element={<Navigate to="/dashboard" replace />} />
        <Route path="revision" element={<Navigate to="/dashboard" replace />} />
        <Route path="interview" element={<Navigate to="/dashboard" replace />} />

        <Route path="*" element={<NotFoundPage />} />
      </Route>
      </Routes>
    </Suspense>
  );
}
