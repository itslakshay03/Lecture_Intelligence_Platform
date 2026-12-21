import React, { useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { Lock, ShieldCheck } from 'lucide-react';
import { resetPasswordApi } from '@/api/client';
import AuthShell from './AuthShell';
import Button from '@/components/ui/Button';
import Input from '@/components/ui/Input';
import Alert from '@/components/ui/Alert';

/**
 * "Choose a new password" — the page a reset email links to
 * (/reset-password?token=...). The token is single use and expires in 30 minutes.
 */
export default function ResetPasswordPage() {
  const [searchParams] = useSearchParams();
  const token = searchParams.get('token') || '';

  const [password, setPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [error, setError] = useState('');
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [isDone, setIsDone] = useState(false);

  const handleSubmit = async (e) => {
    e.preventDefault();

    if (password.length < 8) {
      setError('Password must be at least 8 characters long.');
      return;
    }
    if (!/[A-Za-z]/.test(password) || !/\d/.test(password)) {
      setError('Password must contain at least one letter and one number.');
      return;
    }
    if (password !== confirmPassword) {
      setError('Passwords do not match.');
      return;
    }

    setError('');
    setIsSubmitting(true);
    try {
      await resetPasswordApi({ token, newPassword: password });
      setIsDone(true);
    } catch (err) {
      setError(err.message || 'Could not reset the password. Please request a new link.');
    } finally {
      setIsSubmitting(false);
    }
  };

  if (!token) {
    return (
      <AuthShell
        title="This link is incomplete"
        description="The reset link is missing its token."
        footer={
          <Link to="/forgot-password" style={{ color: 'var(--accent-primary)', fontWeight: 600, textDecoration: 'none' }}>
            Request a new reset link
          </Link>
        }
      >
        <Alert tone="danger">Open the link from your reset email, or request a fresh one.</Alert>
      </AuthShell>
    );
  }

  if (isDone) {
    return (
      <AuthShell
        title="Password updated"
        description="You can now sign in with your new password."
        footer={
          <Link to="/login" style={{ color: 'var(--accent-primary)', fontWeight: 600, textDecoration: 'none' }}>
            Go to sign in
          </Link>
        }
      >
        <Alert tone="success" title="All set">
          Your password has been changed and the reset link is no longer valid.
        </Alert>
      </AuthShell>
    );
  }

  return (
    <AuthShell
      title="Choose a new password"
      description="Pick something you have not used before. The link works once."
      footer={
        <Link to="/login" style={{ color: 'var(--accent-primary)', fontWeight: 600, textDecoration: 'none' }}>
          Back to sign in
        </Link>
      }
    >
      <form onSubmit={handleSubmit} style={{ display: 'flex', flexDirection: 'column', gap: '1rem' }}>
        {error && (
          <Alert tone="danger" onClose={() => setError('')}>
            {error}
          </Alert>
        )}

        <Input
          label="New password"
          type="password"
          placeholder="At least 8 characters"
          icon={Lock}
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          disabled={isSubmitting}
          required
          autoComplete="new-password"
          helperText="At least 8 characters, with letters and numbers."
          autoFocus
        />

        <Input
          label="Confirm new password"
          type="password"
          placeholder="Re-enter your new password"
          icon={Lock}
          value={confirmPassword}
          onChange={(e) => setConfirmPassword(e.target.value)}
          disabled={isSubmitting}
          required
          autoComplete="new-password"
        />

        <Button
          type="submit"
          variant="primary"
          size="lg"
          isLoading={isSubmitting}
          icon={ShieldCheck}
          style={{ width: '100%', marginTop: '0.5rem' }}
        >
          Update password
        </Button>
      </form>
    </AuthShell>
  );
}
