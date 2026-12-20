import { readRecentLectures } from './recentLectures';

/**
 * Opens the most recently processed lecture's real Study Pack at the
 * requested tab (Overview by default) via Library's existing content flow.
 */
export function openStudyTool(navigate, tab = 'overview', lecturesList = null) {
  const list = Array.isArray(lecturesList) && lecturesList.length > 0 ? lecturesList : readRecentLectures();
  if (!list || list.length === 0) {
    navigate('/study-tools');
    return;
  }
  const first = list[0];
  const taskId = first.taskId || first.task_id;
  navigate('/study-tools', { state: { openTaskId: taskId, tab } });
}
