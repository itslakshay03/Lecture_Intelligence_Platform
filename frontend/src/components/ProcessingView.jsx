import React, { useEffect } from 'react';
import {
  AlertTriangle,
  ArrowLeft,
  BarChart3,
  BookOpenCheck,
  Bot,
  BrainCircuit,
  Check,
  CheckCircle2,
  Circle,
  FileText,
  Lightbulb,
  Loader2,
  Play,
  ShieldCheck,
  Sparkles,
  Target,
} from 'lucide-react';

const STAGES = [
  {
    title: 'Lecture Detected & URL Validated',
    detail: 'Fetching video details and metadata…',
  },
  {
    title: 'Extracting Video Transcript',
    detail: 'Converting speech to text with timestamps…',
  },
  {
    title: 'Generating Study Notes with AI',
    detail: 'Creating clear, structured and grounded notes…',
  },
  {
    title: 'Analyzing Content & Topic Segmentation',
    detail: 'Identifying key concepts and organizing topics…',
  },
  {
    title: 'Formulating Interactive Quiz & Flashcards',
    detail: 'Creating practice questions and recall cards…',
  },
  {
    title: 'Scheduling Spaced Revision Plan',
    detail: 'Building a personalized revision schedule…',
  },
  {
    title: 'Compiling Printable PDF Study Guide',
    detail: 'Preparing your final study materials…',
  },
];

function getProgressState(taskStatus, message) {
  const status = taskStatus?.status;
  const normalized = message.toLowerCase();

  if (status === 'completed') {
    return { activeStage: 7, progress: 100, eta: 'Ready' };
  }
  if (normalized.includes('step 3/3') || normalized.includes('rendering') || normalized.includes('pdf')) {
    return { activeStage: 7, progress: 91, eta: 'Less than a minute left' };
  }
  if (normalized.includes('step 2/3') || normalized.includes('generating') || normalized.includes('ai')) {
    return { activeStage: 3, progress: 57, eta: 'About 1–2 minutes left' };
  }
  if (normalized.includes('step 1/3') || normalized.includes('transcript')) {
    return { activeStage: 2, progress: 28, eta: 'About 2–3 minutes left' };
  }
  return { activeStage: 1, progress: 8, eta: 'Starting now' };
}

function ProcessingIllustration() {
  return (
    <div className="processing-illustration" aria-hidden="true">
      <span className="processing-orbit processing-orbit-one" />
      <span className="processing-orbit processing-orbit-two" />
      <span className="processing-float-icon processing-float-video"><Play size={20} fill="currentColor" /></span>
      <span className="processing-float-icon processing-float-file"><FileText size={22} /></span>
      <span className="processing-float-icon processing-float-brain"><BrainCircuit size={24} /></span>
      <span className="processing-float-icon processing-float-chart"><BarChart3 size={23} /></span>
      <span className="processing-spark processing-spark-one">✦</span>
      <span className="processing-spark processing-spark-two">✦</span>
      <div className="processing-bot-glow" />
      <div className="processing-bot">
        <Bot size={76} strokeWidth={1.75} />
        <BookOpenCheck className="processing-bot-book" size={39} strokeWidth={1.7} />
      </div>
    </div>
  );
}

export default function ProcessingView({ taskStatus, onCancel }) {
  const statusMessage = taskStatus?.message || 'Initializing lecture analysis…';
  const isFailed = taskStatus?.status === 'failed';
  const isComplete = taskStatus?.status === 'completed';
  const { activeStage, progress, eta } = getProgressState(taskStatus, statusMessage);
  const currentStage = STAGES[activeStage - 1];

  useEffect(() => {
    document.documentElement.classList.add('lai-processing-active');
    document.body.classList.add('lai-processing-active');
    return () => {
      document.documentElement.classList.remove('lai-processing-active');
      document.body.classList.remove('lai-processing-active');
    };
  }, []);

  if (isFailed) {
    return (
      <div className="processing-viewport">
        <section className="processing-error" role="alert">
          <span className="processing-error-icon"><AlertTriangle size={38} /></span>
          <h1>Processing Interrupted</h1>
          <p>{taskStatus?.error || 'The background task encountered an issue while generating your study pack.'}</p>
          <button type="button" onClick={onCancel}>
            <ArrowLeft size={18} /> Try Another Video
          </button>
        </section>
      </div>
    );
  }

  return (
    <div className="processing-viewport">
      <section className={`processing-shell${isComplete ? ' is-complete' : ''}`} aria-live="polite">
        <header className="processing-hero">
          <div className="processing-hero-copy">
            <span className="processing-step-pill">
              <Sparkles size={15} /> Step {activeStage} of {STAGES.length}
            </span>
            <h1>
              {isComplete ? 'Your Study Pack is ' : 'Generating Your '}
              <span>{isComplete ? 'Ready!' : 'Study Pack'}</span>
            </h1>
            <p>
              {isComplete
                ? 'Your lecture has been successfully processed.'
                : 'LectraAI is converting the video lecture into a grounded, exam-ready study guide.'}
            </p>
          </div>
          {isComplete ? (
            <div className="processing-complete-mark"><Check size={50} strokeWidth={2.4} /></div>
          ) : (
            <ProcessingIllustration />
          )}
        </header>

        <div className="processing-panel">
          <div className="processing-progress-head">
            <span>Processing Progress</span>
            <strong>{progress}%</strong>
          </div>
          <div
            className="processing-progress-track"
            role="progressbar"
            aria-label="Study pack processing progress"
            aria-valuemin="0"
            aria-valuemax="100"
            aria-valuenow={progress}
          >
            <span style={{ width: `${progress}%` }} />
          </div>

          <div className="processing-live-status">
            {isComplete
              ? <CheckCircle2 size={21} />
              : <Loader2 size={21} className="animate-spin" />}
            <strong>{isComplete ? 'Study pack generated successfully' : statusMessage}</strong>
            <span>{eta}</span>
          </div>

          <div className="processing-body">
            <ol className="processing-timeline" aria-label="Study pack generation stages">
              {STAGES.map((stage, index) => {
                const number = index + 1;
                const done = isComplete || number < activeStage;
                const current = !isComplete && number === activeStage;
                return (
                  <li
                    key={stage.title}
                    className={`${done ? 'is-done' : ''}${current ? ' is-current' : ''}`}
                  >
                    <span className="processing-stage-node">
                      {done ? <Check size={16} strokeWidth={3} /> : current ? <Loader2 size={17} className="animate-spin" /> : <Circle size={10} fill="currentColor" />}
                    </span>
                    <span className="processing-stage-number">{number}</span>
                    <span className="processing-stage-copy">
                      <strong>{stage.title}</strong>
                      <small>{stage.detail}</small>
                    </span>
                  </li>
                );
              })}
            </ol>

            <aside className="processing-insight">
              <div className="processing-now">
                <div className="processing-aside-title"><Sparkles size={18} /><strong>What’s happening now?</strong></div>
                <h2>{currentStage.title}</h2>
                <p>{currentStage.detail} LectraAI keeps each result connected to the original lecture for better accuracy.</p>
              </div>

              <div className="processing-benefits">
                <div><FileText size={23} /><span><strong>Structured, accurate notes</strong><small>Based on the actual lecture content</small></span></div>
                <div><Target size={23} /><span><strong>Topic-wise organization</strong><small>Key concepts automatically identified</small></span></div>
                <div><ShieldCheck size={23} /><span><strong>Complete practice materials</strong><small>Quiz, flashcards and revision plan</small></span></div>
              </div>

              <div className="processing-reminder">
                <Lightbulb size={23} />
                <span><strong>Keep this page open</strong><small>You’ll be redirected automatically when your study pack is ready.</small></span>
              </div>
            </aside>
          </div>
        </div>
      </section>
    </div>
  );
}
