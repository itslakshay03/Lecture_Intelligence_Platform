import React from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import remarkMath from 'remark-math';
import rehypeKatex from 'rehype-katex';
import { ExternalLink } from 'lucide-react';
import MermaidRenderer from '@/components/MermaidRenderer';
import { resolveMediaUrl } from '@/api/client';
import CodeBlock from './CodeBlock';
import { matchCallout, slugify, stripLeadingEmoji } from './lib/notes';

const REMARK = [remarkGfm, remarkMath];
const REHYPE = [rehypeKatex];

/**
 * Study notes from older generations sometimes contain raw LaTex commands
 * (for example `\\sqrt{5}` or `p^2`) without Markdown math delimiters.
 * remark-math correctly renders delimited expressions only, so normalise the
 * legacy form before rendering. Code fences and already-delimited math stay
 * untouched.
 */
function normalizeMathMarkdown(markdown = '') {
  const source = String(markdown)
    // MathJax delimiters emitted by earlier prompts are converted to the
    // dollar delimiters understood by remark-math.
    .replace(/\\\[([\s\S]*?)\\\]/g, (_, expression) => `\n$$${expression.trim()}$$\n`)
    .replace(/\\\(([^\n]*?)\\\)/g, (_, expression) => `$${expression.trim()}$`);

  return source.split(/(```[\s\S]*?```)/g).map((part, index) => {
    if (index % 2 === 1) return part;

    const protectedMath = [];
    const protect = (value) => {
      protectedMath.push(value);
      return `@@LECTRA_MATH_${protectedMath.length - 1}@@`;
    };

    // Do not alter expressions that already have valid math delimiters.
    let normalised = part.replace(/\$\$[\s\S]*?\$\$|\$[^$\n]+\$/g, protect);

    // Fractions are handled before roots so nested forms such as
    // \frac{1}{\sqrt{2}} remain one valid KaTeX expression.
    normalised = normalised.replace(
      /\\frac\{(?:[^{}]|\{[^{}]*\})*\}\{(?:[^{}]|\{[^{}]*\})*\}/g,
      (expression) => protect(`$${expression}$`),
    );
    normalised = normalised.replace(
      /\\sqrt(?:\[[^\]]+\])?\{[^{}]+\}/g,
      (expression) => protect(`$${expression}$`),
    );
    normalised = normalised.replace(
      /\\(?:implies|iff|leq|geq|neq|approx|times|cdot|div|pm|infty|ldots|dots|therefore|because|Rightarrow|Leftarrow)\b/g,
      (expression) => protect(`$${expression}$`),
    );
    // Render common variable powers as superscripts: p^2, q^{2}, 5q^2, etc.
    normalised = normalised.replace(
      /\b(?:[A-Za-z]|\d+[A-Za-z])(?:_[A-Za-z0-9]+)?\^(?:\{[^{}]+\}|\d+)\b/g,
      (expression) => protect(`$${expression}$`),
    );

    return normalised.replace(/@@LECTRA_MATH_(\d+)@@/g, (_, position) => protectedMath[Number(position)]);
  }).join('');
}

function flatten(children) {
  return React.Children.toArray(children)
    .map((c) => (typeof c === 'string' ? c : typeof c === 'number' ? String(c) : c?.props?.children ? flatten(c.props.children) : ''))
    .join('');
}

const components = {
  // react-markdown v10 wraps fenced code in <pre>; we render our own container.
  pre: ({ children }) => <>{children}</>,

  code({ node, className, children, ...props }) {
    void node;
    const match = /language-(\w+)/.exec(className || '');
    const raw = String(children).replace(/\n$/, '');
    const isBlock = Boolean(match) || raw.includes('\n');

    if (match && match[1] === 'mermaid') return <MermaidRenderer code={raw} />;

    if (!isBlock) {
      return (
        <code className="sp-inline-code" {...props}>
          {children}
        </code>
      );
    }
    return <CodeBlock code={raw} language={match ? match[1] : ''} />;
  },

  h3({ children }) {
    const text = flatten(children);
    const callout = matchCallout(text);
    if (callout) {
      return (
        <div className={`callout-box ${callout.cls} sp-callout`}>
          <h4 className="sp-callout-title">{text}</h4>
        </div>
      );
    }
    return (
      <h3 id={`sp-${slugify(text)}`} className="sp-h3">
        {stripLeadingEmoji(text) === text ? children : text}
      </h3>
    );
  },

  h4: ({ children }) => <h4 className="sp-h4">{children}</h4>,

  // On-screen frames from the lecture are served by the backend under /frames.
  img: ({ src, alt, title }) => (
    <img
      className="sp-frame"
      src={resolveMediaUrl(src)}
      alt={alt || 'Frame from the lecture'}
      title={title || alt || ''}
      loading="lazy"
    />
  ),

  table: ({ children }) => (
    <div className="sp-table-wrap">
      <table>{children}</table>
    </div>
  ),

  a({ href, children }) {
    const external = /^https?:\/\//i.test(href || '');
    return (
      <a
        href={href}
        className="sp-link"
        {...(external ? { target: '_blank', rel: 'noopener noreferrer' } : {})}
      >
        {children}
        {external && <ExternalLink size={12} style={{ marginLeft: 2, verticalAlign: 'middle' }} />}
      </a>
    );
  },

  blockquote: ({ children }) => <blockquote className="sp-quote">{children}</blockquote>,
};

/** Renders one chunk of study-pack markdown with the Study Pack styling. */
export default function MarkdownBody({ children }) {
  return (
    <ReactMarkdown remarkPlugins={REMARK} rehypePlugins={REHYPE} components={components}>
      {normalizeMathMarkdown(children)}
    </ReactMarkdown>
  );
}
