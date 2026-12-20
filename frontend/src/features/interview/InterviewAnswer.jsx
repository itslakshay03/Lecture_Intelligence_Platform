import React from 'react';
import { CircleAlert, Lightbulb } from 'lucide-react';
import MarkdownBody from '@/features/studypack/MarkdownBody';

/** The complete lecture-grounded answer; Markdown is rendered without truncation. */
export default function InterviewAnswer({ answer }) {
  return (
    <div className="iv-answer-body">
      <div className="iv-answer-icon" aria-hidden="true"><Lightbulb size={17} /></div>
      <div className="iv-answer-content">
        <span className="iv-answer-label">Answer</span>
        {answer ? (
          <div className="iv-answer-markdown">
            <MarkdownBody>{answer}</MarkdownBody>
          </div>
        ) : (
          <p className="iv-answer-empty">
            <CircleAlert size={15} /> No answer was provided for this question.
          </p>
        )}
      </div>
    </div>
  );
}
