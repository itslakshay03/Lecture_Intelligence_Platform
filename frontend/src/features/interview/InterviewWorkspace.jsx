import React, { useMemo, useState } from 'react';
import {
  ArrowRight,
  BookOpen,
  Bookmark,
  ChevronRight,
  Download,
  Lightbulb,
  Search,
  SlidersHorizontal,
  Sparkles,
  Target,
  X,
} from 'lucide-react';
import EmptyState from '@/components/ui/EmptyState';
import InterviewQuestion from './InterviewQuestion';
import { cleanText, normalizeInterview } from './lib/interview';

const EMPTY_COPY = {
  missing: 'This lecture’s study pack does not include important questions.',
  empty: 'No important questions were generated for this lecture.',
  invalid: 'The important-question data for this lecture is incomplete, so it cannot be shown.',
};

const FILTERS = [
  { id: 'all', label: 'All Questions', shortLabel: 'All' },
  { id: 'high', label: 'High Priority' },
  { id: 'medium', label: 'Medium Priority' },
  { id: 'conceptual', label: 'Conceptual' },
];

const TOPIC_COLORS = ['violet', 'teal', 'amber', 'blue', 'rose'];

function comparable(value) {
  return cleanText(value)
    .toLocaleLowerCase()
    .replace(/[^a-z0-9\s]/g, ' ')
    .replace(/\s+/g, ' ')
    .trim();
}

function resolveTopic(question, lectureTopics) {
  if (question.topic) return question.topic;
  const haystack = comparable(`${question.question} ${question.answer}`);
  if (!haystack) return '';

  const matches = lectureTopics
    .map((topic) => cleanText(typeof topic === 'string' ? topic : topic?.title))
    .filter(Boolean)
    .map((title) => ({ title, key: comparable(title) }))
    .filter(({ key }) => key.length >= 3 && haystack.includes(key))
    .sort((a, b) => b.key.length - a.key.length);
  return matches[0]?.title || '';
}

function FilterButton({ filter, active, count, compact = false, onClick }) {
  return (
    <button
      type="button"
      className={`iv-filter iv-filter--${filter.id}${active ? ' is-active' : ''}${compact ? ' is-compact' : ''}`}
      aria-pressed={active}
      onClick={onClick}
    >
      {compact ? (filter.shortLabel || filter.label) : filter.label}
      <span>{count}</span>
    </button>
  );
}

export default function InterviewWorkspace({ interview, topics = [], lectureTitle = 'Lecture' }) {
  const norm = useMemo(() => normalizeInterview(interview), [interview]);
  const questions = useMemo(
    () => norm.questions.map((question, index) => ({
      ...question,
      number: index + 1,
      resolvedTopic: resolveTopic(question, topics),
    })),
    [norm.questions, topics],
  );

  const [activeFilter, setActiveFilter] = useState('all');
  const [topicFilter, setTopicFilter] = useState('');
  const [query, setQuery] = useState('');
  const [sortBy, setSortBy] = useState('number');
  const [expanded, setExpanded] = useState(() => new Set());

  const counts = useMemo(() => questions.reduce((result, item) => {
    result[item.category] += 1;
    result.all += 1;
    return result;
  }, { all: 0, high: 0, medium: 0, conceptual: 0 }), [questions]);

  const topicGroups = useMemo(() => {
    const grouped = new Map();
    questions.forEach((question) => {
      if (!question.resolvedTopic) return;
      grouped.set(question.resolvedTopic, (grouped.get(question.resolvedTopic) || 0) + 1);
    });
    return [...grouped.entries()]
      .map(([name, count]) => ({ name, count }))
      .sort((a, b) => b.count - a.count || a.name.localeCompare(b.name));
  }, [questions]);

  const filteredQuestions = useMemo(() => {
    const needle = comparable(query);
    const matches = questions.filter((question) => {
      if (activeFilter !== 'all' && question.category !== activeFilter) return false;
      if (topicFilter && question.resolvedTopic !== topicFilter) return false;
      if (!needle) return true;
      return comparable(`${question.question} ${question.answer} ${question.resolvedTopic}`).includes(needle);
    });
    const priorityRank = { high: 0, medium: 1, conceptual: 2 };
    return [...matches].sort((a, b) => {
      if (sortBy === 'priority') return priorityRank[a.category] - priorityRank[b.category] || a.number - b.number;
      if (sortBy === 'topic') return (a.resolvedTopic || 'Uncategorized').localeCompare(b.resolvedTopic || 'Uncategorized') || a.number - b.number;
      return a.number - b.number;
    });
  }, [questions, activeFilter, topicFilter, query, sortBy]);

  const clearFilters = () => {
    setActiveFilter('all');
    setTopicFilter('');
    setQuery('');
  };

  const toggleQuestion = (id) => {
    setExpanded((current) => {
      const next = new Set(current);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const printQuestions = () => {
    const printWindow = window.open('', '_blank');
    if (!printWindow) return;
    printWindow.opener = null;
    const documentRef = printWindow.document;
    documentRef.title = `${lectureTitle} - Important Questions`;
    const style = documentRef.createElement('style');
    style.textContent = 'body{font-family:Arial,sans-serif;color:#172033;max-width:850px;margin:40px auto;padding:0 24px;line-height:1.55}h1{margin-bottom:4px}header p{color:#5d6678;margin-top:0}.question{break-inside:avoid;margin:24px 0;padding-top:18px;border-top:1px solid #d9deea}.question h2{font-size:17px;margin:0 0 7px}.meta{font-size:12px;color:#5b55d8;font-weight:700;margin-bottom:10px}.answer{white-space:pre-wrap;font-size:14px}@media print{body{margin:0;max-width:none}.question{break-inside:avoid}}';
    documentRef.head.appendChild(style);
    const header = documentRef.createElement('header');
    const titleNode = documentRef.createElement('h1');
    titleNode.textContent = 'Important Questions';
    const lectureNode = documentRef.createElement('p');
    lectureNode.textContent = lectureTitle;
    header.append(titleNode, lectureNode);
    documentRef.body.appendChild(header);
    questions.forEach((question) => {
      const section = documentRef.createElement('section');
      section.className = 'question';
      const heading = documentRef.createElement('h2');
      heading.textContent = `${String(question.number).padStart(2, '0')}. ${question.question}`;
      const meta = documentRef.createElement('div');
      meta.className = 'meta';
      meta.textContent = [question.categoryLabel, question.resolvedTopic].filter(Boolean).join(' • ');
      const answer = documentRef.createElement('div');
      answer.className = 'answer';
      answer.textContent = question.answer || 'No answer was provided.';
      section.append(heading, meta, answer);
      documentRef.body.appendChild(section);
    });
    documentRef.close();
    printWindow.focus();
    window.setTimeout(() => printWindow.print(), 250);
  };

  if (!norm.ok) {
    return (
      <div className="iv-root">
        <EmptyState
          icon={BookOpen}
          title="Important questions unavailable"
          description={EMPTY_COPY[norm.reason] || EMPTY_COPY.invalid}
        />
      </div>
    );
  }

  return (
    <div className="iv-root">
      <div className="iv-layout">
        <section className="iv-main" aria-labelledby="important-questions-title">
          <div className="iv-heading iv-heading--with-search">
            <div className="iv-heading-copy">
              <span className="iv-heading-icon"><BookOpen size={28} /></span>
              <div>
                <h2 id="important-questions-title">Important Questions</h2>
                <p>Key exam-focused questions with detailed answers from this lecture.</p>
              </div>
            </div>
            <label className="iv-search iv-search--heading">
              <Search size={17} aria-hidden="true" />
              <span className="sr-only">Search important questions or topics</span>
              <input
                type="search"
                value={query}
                onChange={(event) => setQuery(event.target.value)}
                placeholder="Search questions or topics..."
              />
              {query && <button type="button" onClick={() => setQuery('')} aria-label="Clear search"><X size={15} /></button>}
            </label>
          </div>

          <div className="iv-toolbar">
            <div className="iv-filter-row" role="group" aria-label="Filter important questions">
              {FILTERS.map((filter) => (
                <FilterButton
                  key={filter.id}
                  filter={filter}
                  active={activeFilter === filter.id}
                  count={counts[filter.id]}
                  onClick={() => setActiveFilter(filter.id)}
                />
              ))}
            </div>
            <label className="iv-sort">
              <SlidersHorizontal size={15} />
              <span>Sort by</span>
              <select value={sortBy} onChange={(event) => setSortBy(event.target.value)} aria-label="Sort important questions">
                <option value="number">Question No.</option>
                <option value="priority">Priority</option>
                <option value="topic">Topic</option>
              </select>
            </label>
          </div>

          {topicFilter && (
            <div className="iv-active-topic">
              Showing topic: <strong>{topicFilter}</strong>
              <button type="button" onClick={() => setTopicFilter('')}><X size={14} /> Clear</button>
            </div>
          )}

          <div className="iv-question-list" aria-live="polite">
            {filteredQuestions.length ? filteredQuestions.map((question) => (
              <InterviewQuestion
                key={question.id}
                question={question}
                number={question.number}
                expanded={expanded.has(question.id)}
                onToggle={() => toggleQuestion(question.id)}
              />
            )) : (
              <div className="iv-no-results">
                <Search size={28} />
                <h3>No matching questions</h3>
                <p>Try another search or clear the selected filters.</p>
                <button type="button" onClick={clearFilters}>Clear filters</button>
              </div>
            )}
          </div>
        </section>

        <aside className="iv-sidebar" aria-label="Important questions tools">
          {topicGroups.length > 0 && (
            <section className="iv-side-card">
              <div className="iv-side-heading">
                <h3><Target size={20} /> Topics in this Lecture</h3>
                <span>{topicGroups.length} topics <ChevronRight size={14} /></span>
              </div>
              <div className="iv-topic-list">
                {topicGroups.map((topic, index) => (
                  <button
                    key={topic.name}
                    type="button"
                    className={`iv-topic iv-topic--${TOPIC_COLORS[index % TOPIC_COLORS.length]}${topicFilter === topic.name ? ' is-active' : ''}`}
                    aria-pressed={topicFilter === topic.name}
                    onClick={() => setTopicFilter((current) => current === topic.name ? '' : topic.name)}
                  >
                    <BookOpen size={14} />
                    <span>{topic.name}</span>
                    <strong>{topic.count}</strong>
                    <ChevronRight size={14} />
                  </button>
                ))}
              </div>
            </section>
          )}

          <section className="iv-side-card">
            <h3><Sparkles size={19} /> Quick Actions</h3>
            <div className="iv-quick-actions">
              <button type="button" className="iv-action iv-action--revision" disabled title="Persistent question revision is not available yet">
                <Bookmark size={22} />
                <span><strong>Add to Revision</strong><small>Coming soon</small></span>
                <ArrowRight size={15} />
              </button>
              <button type="button" className="iv-action iv-action--download" onClick={printQuestions}>
                <Download size={22} />
                <span><strong>Download PDF</strong><small>Print all Q&amp;A</small></span>
                <ArrowRight size={15} />
              </button>
            </div>
          </section>

          <section className="iv-side-card iv-tips-card">
            <h3><Lightbulb size={19} /> Study Tips</h3>
            <ul>
              <li>Focus more on High Priority questions.</li>
              <li>Revise definitions, diagrams and applications.</li>
              <li>Try to explain answers in your own words.</li>
              <li>Use these questions for quick revision.</li>
            </ul>
          </section>
        </aside>
      </div>
    </div>
  );
}
