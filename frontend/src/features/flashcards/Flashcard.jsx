import React from 'react';
import { BookOpen, HelpCircle, Lightbulb } from 'lucide-react';

/**
 * A single flip card. Click / Enter / Space flips it. Both faces are in the
 * DOM for the 3D effect, but the hidden face is aria-hidden so a screen reader
 * only reads what's visible; a polite live region announces the flip.
 */
export default function Flashcard({ card, index, total, flipped, onFlip, mark }) {
  const handleKey = (e) => {
    if (e.key === 'Enter' || e.key === ' ' || e.key === 'Spacebar') {
      e.preventDefault();
      onFlip();
    }
  };

  return (
    <div className="fc-stage">
      <div
        className="fc-card"
        role="button"
        tabIndex={0}
        aria-pressed={flipped}
        aria-label={`Flashcard ${index + 1} of ${total}. Currently showing the ${
          flipped ? 'answer' : 'question'
        }. Press Enter or Space to flip.`}
        onClick={onFlip}
        onKeyDown={handleKey}
      >
        <div className={`fc-inner${flipped ? ' is-flipped' : ''}`}>
          {/* Front */}
          <div className="fc-face fc-front" aria-hidden={flipped}>
            <div className="fc-face-head">
              <span className="fc-face-label">
                <HelpCircle size={14} /> Question {index + 1} of {total}
              </span>
              {card.topic && <span className="fc-topic-badge"><BookOpen size={14} /> Topic: {card.topic}</span>}
              <span className="fc-face-count" aria-label={mark ? `Marked ${mark}` : undefined}>
                {mark && <span className={`fc-mark-dot fc-mark-dot--${mark}`} aria-hidden="true" />}
              </span>
            </div>
            <div className="fc-face-body">
              <span className="fc-question-orb" aria-hidden="true"><HelpCircle size={44} /></span>
              <p className="fc-front-text">{card.front}</p>
            </div>
          </div>

          {/* Back */}
          <div className="fc-face fc-back" aria-hidden={!flipped}>
            <div className="fc-face-head">
              <span className="fc-face-label">
                <Lightbulb size={14} /> Answer {index + 1} of {total}
              </span>
              {card.topic && <span className="fc-topic-badge"><BookOpen size={14} /> Topic: {card.topic}</span>}
            </div>
            <div className="fc-face-body fc-face-body--scroll">
              <p className="fc-back-text">{card.back}</p>
              {card.explanation && <p className="fc-card-explanation">{card.explanation}</p>}
            </div>
          </div>
        </div>
      </div>

      <span className="lai-sr-only" aria-live="polite">
        {flipped ? `Answer: ${card.back}` : `Question ${index + 1} of ${total}: ${card.front}`}
      </span>
    </div>
  );
}
