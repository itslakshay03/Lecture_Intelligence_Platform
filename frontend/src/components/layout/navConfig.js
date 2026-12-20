import {
  LayoutDashboard,
  Sparkles,
  Library,
  Settings,
  Layers,
} from 'lucide-react';

/**
 * Single source of truth for shell navigation + route metadata.
 *
 * PRIMARY_NAV — real routes, rendered as ordinary links in both the desktop
 * TopNav and the mobile drawer (Sidebar).
 *
 * STUDY_TOOLS_NAV opens the latest real Study Pack at its Overview. From
 * there, the workspace's own tab bar provides Notes, Topics, Quiz,
 * Flashcards, Revision, and Important Questions in one place.
 *
 * UTILITY_NAV — Search + Profile, rendered on the right of the TopNav and
 * inside the mobile drawer.
 */
export const PRIMARY_NAV = [
  {
    id: 'dashboard',
    label: 'Dashboard',
    to: '/dashboard',
    icon: LayoutDashboard,
    title: 'Dashboard',
    subtitle: 'Turn a lecture into a complete study pack',
  },
  {
    id: 'library',
    label: 'Library',
    to: '/library',
    icon: Library,
    title: 'Lecture Library',
    subtitle: 'Every study pack you have generated',
  },
];

export const NEW_LECTURE_NAV = {
  id: 'process',
  label: 'New Lecture',
  to: '/process',
  icon: Sparkles,
  title: 'New Lecture',
  subtitle: 'Paste a YouTube URL to generate a study pack',
};

export const STUDY_TOOLS_NAV = {
  id: 'study-tools',
  label: 'Study Tools',
  to: '/study-tools',
  icon: Layers,
  tab: 'overview',
  title: 'Study Tools',
  subtitle: 'Notes, quizzes, flashcards, revision, and important questions',
};

export const UTILITY_NAV = [
  {
    id: 'settings',
    label: 'Profile',
    to: '/settings',
    icon: Settings,
    title: 'Settings',
    subtitle: 'Preferences and appearance',
  },
];

const ROUTABLE_NAV_ITEMS = [...PRIMARY_NAV, NEW_LECTURE_NAV, STUDY_TOOLS_NAV, ...UTILITY_NAV];

export function findNavByPath(pathname) {
  return (
    ROUTABLE_NAV_ITEMS.find((item) => pathname === item.to || pathname.startsWith(`${item.to}/`)) ||
    null
  );
}
