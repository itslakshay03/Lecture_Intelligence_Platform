import React from 'react';
import { BookOpen, ChevronDown } from 'lucide-react';
import InterviewAnswer from './InterviewAnswer';

export default function InterviewQuestion({ question, number, expanded, onToggle }) {
  const headingId = `important-question-${question.id}`;
  const regionId = `important-answer-${question.id}`;

  return (
    <article className={`iv-question-card${expanded ? ' is-expanded' : ''}`}>
      <button
        id={headingId}
        type="button"
        className="iv-question-trigger"
        aria-expanded={expanded}
        aria-controls={regionId}
        onClick={onToggle}
      >
        <span className="iv-number" aria-hidden="true">{String(number).padStart(2, '0')}</span>
        <span className="iv-question-copy">
          <span className="iv-question-text">{question.question}</span>
          <span className="iv-question-meta">
            <span className={`iv-tag iv-tag--${question.category}`}>{question.categoryLabel}</span>
            {question.resolvedTopic && (
              <span className="iv-tag iv-tag--topic"><BookOpen size={12} /> {question.resolvedTopic}</span>
            )}
          </span>
        </span>
        <ChevronDown className="iv-chevron" size={18} aria-hidden="true" />
      </button>
      <div
        id={regionId}
        className="iv-answer-region"
        role="region"
        aria-labelledby={headingId}
        hidden={!expanded}
      >
        <InterviewAnswer answer={question.answer} />
      </div>
    </article>
  );
}
