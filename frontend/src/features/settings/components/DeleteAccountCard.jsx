import React, { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { Trash2, AlertTriangle } from 'lucide-react';
import { deleteAccountApi } from '@/api/client';
import { useAuth } from '@/features/auth/AuthContext';
import Button from '@/components/ui/Button';
import Input from '@/components/ui/Input';
import Alert from '@/components/ui/Alert';

/**
 * Settings → Security: permanent account deletion.
 * The password confirms the intent; the backend then removes the account,
 * its lectures, learning activity and generated files.
 */
export default function DeleteAccountCard() {
  const { logout, user } = useAuth();
  const navigate = useNavigate();

  const [isConfirming, setIsConfirming] = useState(false);
  const [password, setPassword] = useState('');
  const [error, setError] = useState('');
  const [isSubmitting, setIsSubmitting] = useState(false);

  const handleDelete = async (e) => {
    e.preventDefault();
    if (!password) {
      setError('Enter your password to confirm.');
      return;
    }

    setError('');
    setIsSubmitting(true);
    try {
      await deleteAccountApi({ password });
      setPassword('');
      await logout();
      navigate('/login', {
        replace: true,
        state: { notice: 'Your account and its data have been deleted.' },
      });
    } catch (err) {
      setError(err.message || 'Could not delete the account.');
      setIsSubmitting(false);
    }
  };

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '0.85rem' }}>
      <Alert tone="warning" icon={AlertTriangle} title="This cannot be undone">
        Deleting your account removes your lectures, notes, quiz history and generated study packs.
        {user?.email ? ` The account for ${user.email} will be deleted permanently.` : ''}
      </Alert>

      {error && (
        <Alert tone="danger" onClose={() => setError('')}>
          {error}
        </Alert>
      )}

      {!isConfirming ? (
        <div>
          <Button
            type="button"
            variant="danger"
            size="md"
            icon={Trash2}
            onClick={() => setIsConfirming(true)}
          >
            Delete my account
          </Button>
        </div>
      ) : (
        <form onSubmit={handleDelete} style={{ display: 'flex', flexDirection: 'column', gap: '0.75rem' }}>
          <Input
            label="Confirm with your password"
            type="password"
            placeholder="Your current password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            disabled={isSubmitting}
            autoComplete="current-password"
            autoFocus
          />
          <div style={{ display: 'flex', gap: '0.6rem', flexWrap: 'wrap' }}>
            <Button type="submit" variant="danger" size="md" icon={Trash2} isLoading={isSubmitting}>
              Permanently delete
            </Button>
            <Button
              type="button"
              variant="ghost"
              size="md"
              disabled={isSubmitting}
              onClick={() => {
                setIsConfirming(false);
                setPassword('');
                setError('');
              }}
            >
              Cancel
            </Button>
          </div>
        </form>
      )}
    </div>
  );
}
