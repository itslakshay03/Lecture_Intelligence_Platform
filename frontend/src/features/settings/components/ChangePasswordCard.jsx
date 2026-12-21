import React, { useState } from 'react';
import { KeyRound } from 'lucide-react';
import { changePasswordApi } from '@/api/client';
import Button from '@/components/ui/Button';
import Input from '@/components/ui/Input';
import Alert from '@/components/ui/Alert';

/**
 * Settings → Security: change the password of the signed-in account.
 * The backend verifies the current password before accepting a new one.
 */
export default function ChangePasswordCard() {
  const [currentPassword, setCurrentPassword] = useState('');
  const [newPassword, setNewPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [error, setError] = useState('');
  const [success, setSuccess] = useState('');
  const [isSubmitting, setIsSubmitting] = useState(false);

  const reset = () => {
    setCurrentPassword('');
    setNewPassword('');
    setConfirmPassword('');
  };

  const handleSubmit = async (e) => {
    e.preventDefault();
    setError('');
    setSuccess('');

    if (!currentPassword) {
      setError('Enter your current password.');
      return;
    }
    if (newPassword.length < 8) {
      setError('The new password must be at least 8 characters long.');
      return;
    }
    if (!/[A-Za-z]/.test(newPassword) || !/\d/.test(newPassword)) {
      setError('The new password must contain at least one letter and one number.');
      return;
    }
    if (newPassword !== confirmPassword) {
      setError('The new passwords do not match.');
      return;
    }

    setIsSubmitting(true);
    try {
      const data = await changePasswordApi({ currentPassword, newPassword });
      setSuccess(data.message || 'Password changed successfully.');
      reset();
    } catch (err) {
      setError(err.message || 'Could not change the password.');
    } finally {
      setIsSubmitting(false);
    }
  };

  return (
    <form onSubmit={handleSubmit} style={{ display: 'flex', flexDirection: 'column', gap: '0.85rem' }}>
      {error && (
        <Alert tone="danger" onClose={() => setError('')}>
          {error}
        </Alert>
      )}
      {success && (
        <Alert tone="success" onClose={() => setSuccess('')}>
          {success}
        </Alert>
      )}

      <Input
        label="Current password"
        type="password"
        placeholder="Your current password"
        icon={KeyRound}
        value={currentPassword}
        onChange={(e) => setCurrentPassword(e.target.value)}
        disabled={isSubmitting}
        autoComplete="current-password"
      />
      <Input
        label="New password"
        type="password"
        placeholder="At least 8 characters"
        icon={KeyRound}
        value={newPassword}
        onChange={(e) => setNewPassword(e.target.value)}
        disabled={isSubmitting}
        autoComplete="new-password"
        helperText="At least 8 characters, with letters and numbers."
      />
      <Input
        label="Confirm new password"
        type="password"
        placeholder="Re-enter the new password"
        icon={KeyRound}
        value={confirmPassword}
        onChange={(e) => setConfirmPassword(e.target.value)}
        disabled={isSubmitting}
        autoComplete="new-password"
      />

      <div>
        <Button type="submit" variant="primary" size="md" isLoading={isSubmitting}>
          Change password
        </Button>
      </div>
    </form>
  );
}
