import React, { useState } from 'react';
import { Link } from 'react-router-dom';
import { Mail, Send } from 'lucide-react';
import { forgotPasswordApi } from '@/api/client';
import AuthShell from './AuthShell';
import Button from '@/components/ui/Button';
import Input from '@/components/ui/Input';
import Alert from '@/components/ui/Alert';

/**
 * "Forgot password" — asks for an email and always shows the same confirmation,
 * so the page never reveals whether an account exists.
 */
export default function ForgotPasswordPage() {
  const [email, setEmail] = useState('');
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');
  const [isSubmitting, setIsSubmitting] = useState(false);

  const handleSubmit = async (e) => {
    e.preventDefault();
    if (!email.trim()) {
      setError('Please enter your email address.');
      return;
    }

    setError('');
    setIsSubmitting(true);
    try {
      const data = await forgotPasswordApi({ email: email.trim() });
      setMessage(data.message || 'If an account with that email exists, a reset link has been sent.');
    } catch (err) {
      setError(err.message || 'Could not start the password reset. Please try again.');
    } finally {
      setIsSubmitting(false);
    }
  };

  return (
    <AuthShell
      title="Reset your password"
      description="Enter the email you signed up with and we will send you a link to choose a new password."
      footer={
        <>
          Remembered it?{' '}
          <Link to="/login" style={{ color: 'var(--accent-primary)', fontWeight: 600, textDecoration: 'none' }}>
            Back to sign in
          </Link>
        </>
      }
    >
      {message ? (
        <Alert tone="success" title="Check your inbox">
          {message}
        </Alert>
      ) : (
        <form onSubmit={handleSubmit} style={{ display: 'flex', flexDirection: 'column', gap: '1rem' }}>
          {error && (
            <Alert tone="danger" onClose={() => setError('')}>
              {error}
            </Alert>
          )}

          <Input
            label="Email"
            type="email"
            placeholder="student@example.com"
            icon={Mail}
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            disabled={isSubmitting}
            required
            autoComplete="email"
            autoFocus
          />

          <Button
            type="submit"
            variant="primary"
            size="lg"
            isLoading={isSubmitting}
            icon={Send}
            style={{ width: '100%', marginTop: '0.5rem' }}
          >
            Send reset link
          </Button>
        </form>
      )}
    </AuthShell>
  );
}
