import React from 'react';
import { Video, ScrollText, Sparkles } from 'lucide-react';
import LectureInput from './LectureInput';

/** Only real, implemented capabilities — no upload/OCR claims. */
const CAPABILITIES = [
  { label: 'YouTube lectures', icon: Video },
  { label: 'Auto transcript', icon: ScrollText },
  { label: 'Grounded notes, quizzes & flashcards', icon: Sparkles },
];

/**
 * Real, computed greeting (time-of-day) — not a fake personalized name.
 * LectraAI has no user/profile-name field anywhere in the app.
 */
function getGreeting() {
  const hour = new Date().getHours();
  if (hour < 12) return 'Good morning';
  if (hour < 18) return 'Good afternoon';
  return 'Good evening';
}

/**
 * Hero: greeting + tagline + capability pills on the left; a decorative
 * "Learn Smarter, Not Harder" panel + a small supporting tip on the right.
 * No CTA button here — the primary action lives in the Process Lecture
 * card directly below (see DashboardHome).
 */
export default function DashboardHero({ onSubmit, isLoading }) {
  return (
    <header className="dash-hero lai-animate-fade-in">
      <div className="dash-hero-text">
        <span className="dash-hero-eyebrow">{getGreeting()} <span aria-hidden="true">👋</span></span>

        <h1 className="dash-hero-title">
          Turn lectures into AI-powered study material
        </h1>

        <p className="dash-hero-desc">
          Paste a YouTube lecture and generate structured notes, quizzes, flashcards,
          important topics and a personalized revision plan.
        </p>

        <LectureInput onSubmit={onSubmit} isLoading={isLoading} compact />

        <div className="dash-hero-pills">
          {CAPABILITIES.map(({ label, icon: Icon }) => (
            <span key={label} className="dash-hero-pill">
              <Icon size={12} />
              {label}
            </span>
          ))}
        </div>
      </div>

    </header>
  );
}
