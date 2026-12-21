import React, { useState } from 'react';
import { MailWarning, X } from 'lucide-react';
import { resendVerificationApi } from '@/api/client';
import { useAuth } from '@/features/auth/AuthContext';

/**
 * Non-blocking reminder shown across the workspace while the signed-in
 * account's email is unverified. Dismissing hides it for this session only.
 */
export default function EmailVerificationBanner() {
  const { user } = useAuth();
  const [isSending, setIsSending] = useState(false);
  const [sent, setSent] = useState('');
  const [error, setError] = useState('');
  const [isDismissed, setIsDismissed] = useState(false);

  if (!user || user.email_verified || isDismissed) {
    return null;
  }

  const handleResend = async () => {
    setError('');
    setIsSending(true);
    try {
      const data = await resendVerificationApi();
      setSent(data.message || 'Verification email sent.');
    } catch (err) {
      setError(err.message || 'Could not send the verification email.');
    } finally {
      setIsSending(false);
    }
  };

  return (
    <div
      role="status"
      style={{
        display: 'flex',
        alignItems: 'center',
        gap: '0.75rem',
        flexWrap: 'wrap',
        padding: '0.65rem 1.25rem',
        backgroundColor: 'var(--warning-light)',
        borderBottom: '1px solid #fde68a',
        color: 'var(--text-main)',
        fontSize: '0.85rem',
      }}
    >
      <MailWarning size={16} style={{ color: 'var(--warning)', flexShrink: 0 }} />
      <span style={{ flex: 1, minWidth: 220 }}>
        {sent || error || (
          <>
            Verify your email address ({user.email}) to secure your account. You can keep using
            LectraAI in the meantime.
          </>
        )}
      </span>

      {!sent && (
        <button
          type="button"
          onClick={handleResend}
          disabled={isSending}
          style={{
            border: '1px solid var(--border-color)',
            backgroundColor: 'var(--bg-card)',
            color: 'var(--text-main)',
            borderRadius: 'var(--radius-sm)',
            padding: '0.3rem 0.7rem',
            fontSize: '0.8rem',
            fontWeight: 600,
            cursor: isSending ? 'progress' : 'pointer',
          }}
        >
          {isSending ? 'Sending…' : 'Resend link'}
        </button>
      )}

      <button
        type="button"
        onClick={() => setIsDismissed(true)}
        aria-label="Dismiss verification reminder"
        style={{
          border: 'none',
          background: 'transparent',
          color: 'var(--text-muted)',
          cursor: 'pointer',
          display: 'flex',
          padding: 2,
        }}
      >
        <X size={16} />
      </button>
    </div>
  );
}
