import React, { useEffect, useRef, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { CheckCircle2, XCircle } from 'lucide-react';
import { verifyEmailApi } from '@/api/client';
import { useAuth } from './AuthContext';
import AuthShell from './AuthShell';
import { LoadingPanel } from '@/components/ui/Spinner';
import Alert from '@/components/ui/Alert';

/**
 * Landing page for the verification link (/verify-email?token=...).
 * Verification never blocks the app; this page only reports the result.
 */
export default function VerifyEmailPage() {
  const [searchParams] = useSearchParams();
  const token = searchParams.get('token') || '';
  const { isAuthenticated, refreshUser } = useAuth();

  const [status, setStatus] = useState(token ? 'verifying' : 'missing');
  const [error, setError] = useState('');
  const hasRequested = useRef(false);

  useEffect(() => {
    if (!token || hasRequested.current) return;
    hasRequested.current = true;

    let isMounted = true;
    (async () => {
      try {
        await verifyEmailApi({ token });
        if (!isMounted) return;
        setStatus('verified');
        // Drop the banner for the signed-in user without a page reload.
        if (isAuthenticated) {
          refreshUser().catch(() => {});
        }
      } catch (err) {
        if (!isMounted) return;
        setError(err.message || 'This verification link is invalid or has expired.');
        setStatus('failed');
      }
    })();

    return () => {
      isMounted = false;
    };
  }, [token, isAuthenticated, refreshUser]);

  const homeLink = (
    <Link
      to={isAuthenticated ? '/dashboard' : '/login'}
      style={{ color: 'var(--accent-primary)', fontWeight: 600, textDecoration: 'none' }}
    >
      {isAuthenticated ? 'Go to your dashboard' : 'Go to sign in'}
    </Link>
  );

  if (status === 'verifying') {
    return (
      <AuthShell title="Verifying your email" description="One moment while we confirm the link.">
        <LoadingPanel label="Verifying…" minHeight={120} />
      </AuthShell>
    );
  }

  if (status === 'verified') {
    return (
      <AuthShell title="Email verified" description="Thanks — your email address is confirmed." footer={homeLink}>
        <Alert tone="success" icon={CheckCircle2} title="You're all set">
          Your account now shows a verified email address.
        </Alert>
      </AuthShell>
    );
  }

  return (
    <AuthShell
      title={status === 'missing' ? 'This link is incomplete' : 'We could not verify this link'}
      description={
        status === 'missing'
          ? 'The verification link is missing its token.'
          : 'The link may have expired or already been used.'
      }
      footer={homeLink}
    >
      <Alert tone="danger" icon={XCircle} title="Verification failed">
        {error || 'Open the link from your verification email, or resend it from Settings.'}
      </Alert>
    </AuthShell>
  );
}
