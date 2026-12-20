const TIMESTAMP_FIELDS = [
  'start_seconds', 'startSeconds', 'start_time', 'startTime',
  'timestamp', 'time', 'offset', 'seconds', 'sec', 'start',
];

export function normalizeTimestamp(value) {
  if (value === null || value === undefined || typeof value === 'boolean') return null;
  if (typeof value === 'number') return Number.isFinite(value) && value >= 0 ? value : null;

  const raw = String(value).trim();
  if (!raw) return null;
  if (/^\d+(?:\.\d+)?$/.test(raw)) {
    const numeric = Number(raw);
    return Number.isFinite(numeric) ? numeric : null;
  }

  const parts = raw.split(':').map((part) => Number(part.trim()));
  if (![2, 3].includes(parts.length) || parts.some((part) => !Number.isFinite(part) || part < 0)) return null;
  if (parts.length === 2) {
    const [minutes, seconds] = parts;
    return seconds < 60 ? minutes * 60 + seconds : null;
  }
  const [hours, minutes, seconds] = parts;
  return minutes < 60 && seconds < 60 ? hours * 3600 + minutes * 60 + seconds : null;
}

export function timestampFromRecord(record) {
  if (!record || typeof record !== 'object') return null;
  for (const field of TIMESTAMP_FIELDS) {
    if (Object.hasOwn(record, field) && record[field] !== null && record[field] !== undefined) {
      const normalized = normalizeTimestamp(record[field]);
      if (normalized !== null) return normalized;
    }
  }
  return null;
}

export function formatTimestamp(value) {
  const normalized = normalizeTimestamp(value);
  if (normalized === null) return '';
  const total = Math.max(0, Math.floor(normalized));
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const seconds = total % 60;
  return hours > 0
    ? `${hours}:${String(minutes).padStart(2, '0')}:${String(seconds).padStart(2, '0')}`
    : `${String(minutes).padStart(2, '0')}:${String(seconds).padStart(2, '0')}`;
}

export function normalizeTimestampRecords(records, duration = 0) {
  const max = normalizeTimestamp(duration);
  return (Array.isArray(records) ? records : [])
    .map((record) => {
      const seconds = timestampFromRecord(record);
      if (seconds === null || (max !== null && max > 0 && seconds >= max)) return null;
      return {
        ...record,
        sec: Math.floor(seconds),
        start_seconds: Math.floor(seconds),
        time: formatTimestamp(seconds),
      };
    })
    .filter(Boolean)
    .sort((a, b) => a.start_seconds - b.start_seconds);
}
