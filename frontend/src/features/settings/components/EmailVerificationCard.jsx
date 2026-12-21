import React, { useState } from 'react';
import { MailCheck, MailWarning } from 'lucide-react';
import { resendVerificationApi } from '@/api/client';
import { useAuth } from '@/features/auth/AuthContext';
import Badge from '@/components/ui/Badge';
import Button from '@/components/ui/Button';
import Alert from '@/components/ui/Alert';

/**
 * Settings → Security: shows whether the account's email is verified and lets
 * the user resend the verification link.
 */
export default function EmailVerificationCard() {
  const { user, refreshUser } = useAuth();
  const [isSending, setIsSending] = useState(false);
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');

  const verified = Boolean(user?.email_verified);

  const handleResend = async () => {
    setNotice('');
    setError('');
    setIsSending(true);
    try {
      const data = await resendVerificationApi();
      setNotice(data.message || 'Verification email sent.');
      refreshUser().catch(() => {});
    } catch (err) {
      setError(err.message || 'Could not send the verification email.');
    } finally {
      setIsSending(false);
    }
  };

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '0.85rem' }}>
      {error && (
        <Alert tone="danger" onClose={() => setError('')}>
          {error}
        </Alert>
      )}
      {notice && (
        <Alert tone="info" onClose={() => setNotice('')}>
          {notice}
        </Alert>
      )}

      <div style={{ display: 'flex', alignItems: 'center', gap: '0.75rem', flexWrap: 'wrap' }}>
        {verified ? <MailCheck size={18} style={{ color: 'var(--success)' }} /> : <MailWarning size={18} style={{ color: 'var(--warning)' }} />}
        <span style={{ fontSize: '0.9rem', color: 'var(--text-main)' }}>
          {user?.email || 'Your email address'}
        </span>
        <Badge tone={verified ? 'success' : 'warning'} size="sm">
          {verified ? 'Verified' : 'Not verified'}
        </Badge>
      </div>

      {!verified && (
        <>
          <p style={{ margin: 0, fontSize: '0.82rem', lineHeight: 1.5, color: 'var(--text-muted)' }}>
            You can keep using LectraAI without verifying. Confirming your address only proves the
            email is yours, and stops the reminder banner from appearing.
          </p>
          <div>
            <Button type="button" variant="secondary" size="md" isLoading={isSending} onClick={handleResend}>
              Resend verification email
            </Button>
          </div>
        </>
      )}
    </div>
  );
}
