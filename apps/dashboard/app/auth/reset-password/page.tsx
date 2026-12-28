'use client';

import React, { Suspense, useEffect, useRef, useState } from 'react';
import Link from 'next/link';
import { useRouter, useSearchParams } from 'next/navigation';
import { supabase } from '../../../lib/supabase';
import { KeyRound, Mail, ShieldAlert, ShieldCheck } from 'lucide-react';

type Mode = 'loading' | 'request' | 'update' | 'sent' | 'updated' | 'error';

function ResetPasswordInner() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const [mode, setMode] = useState<Mode>('loading');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [confirm, setConfirm] = useState('');
  const [message, setMessage] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const started = useRef(false);

  useEffect(() => {
    if (started.current) return;
    started.current = true;

    (async () => {
      const tokenHash = searchParams.get('token_hash');
      const type = searchParams.get('type') || 'recovery';
      const code = searchParams.get('code');

      try {
        if (tokenHash) {
          const { error } = await supabase.auth.verifyOtp({
            token_hash: tokenHash,
            type: type as 'signup' | 'invite' | 'magiclink' | 'recovery' | 'email_change' | 'email',
          });
          if (error) throw error;
          setMode('update');
          return;
        }
        if (code) {
          const { error } = await supabase.auth.exchangeCodeForSession(code);
          if (error) throw error;
          setMode('update');
          return;
        }
        const { data } = await supabase.auth.getSession();
        setMode(data.session ? 'update' : 'request');
      } catch (err) {
        setMode('error');
        setMessage(err instanceof Error ? err.message : 'This reset link is invalid or has expired.');
      }
    })();
  }, [searchParams]);

  async function requestReset(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setMessage(null);
    try {
      const redirectTo = `${window.location.origin}/auth/reset-password`;
      const { error } = await supabase.auth.resetPasswordForEmail(email.trim(), { redirectTo });
      if (error) throw error;
      setMode('sent');
    } catch (err) {
      setMode('error');
      setMessage(err instanceof Error ? err.message : 'Could not send the reset email.');
    } finally {
      setBusy(false);
    }
  }

  async function updatePassword(e: React.FormEvent) {
    e.preventDefault();
    setMessage(null);
    if (password.length < 8) {
      setMessage('Use at least 8 characters.');
      return;
    }
    if (password !== confirm) {
      setMessage('Passwords do not match.');
      return;
    }
    setBusy(true);
    try {
      const { error } = await supabase.auth.updateUser({ password });
      if (error) throw error;
      setMode('updated');
      setPassword('');
      setConfirm('');
      setTimeout(() => router.push('/incidents'), 1200);
    } catch (err) {
      setMessage(err instanceof Error ? err.message : 'Could not update the password.');
    } finally {
      setBusy(false);
    }
  }

  const heading =
    mode === 'sent'
      ? 'Check your email'
      : mode === 'updated'
        ? 'Password updated'
        : mode === 'update'
          ? 'Choose a new password'
          : mode === 'error'
            ? 'Reset unavailable'
            : 'Reset your password';

  return (
    <div className="flex min-h-screen flex-col justify-center bg-[#F8FAFC] px-4 py-12 text-[#0F172A] sm:px-6 lg:px-8">
      <div className="mx-auto w-full max-w-md rounded-xl border border-[#CBD5E1] bg-white p-8 shadow-xl">
        <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-xl bg-[#E8F0FE] text-[#155EEF]">
          {mode === 'updated' ? (
            <ShieldCheck className="h-6 w-6 text-[#15803D]" />
          ) : mode === 'error' ? (
            <ShieldAlert className="h-6 w-6 text-[#B42318]" />
          ) : mode === 'sent' ? (
            <Mail className="h-6 w-6" />
          ) : (
            <KeyRound className="h-6 w-6" />
          )}
        </div>
        <h1 className="mt-4 text-center text-xl font-semibold">{heading}</h1>

        {message && (
          <p
            className={`mt-3 rounded-lg border p-3 text-sm ${mode === 'error' ? 'border-[#B42318] bg-[#FEE4E2] text-[#B42318]' : 'border-[#CBD5E1] bg-[#F8FAFC] text-[#475569]'}`}
            role={mode === 'error' ? 'alert' : 'status'}
          >
            {message}
          </p>
        )}

        {mode === 'loading' && <p className="mt-3 text-center text-sm text-[#475569]">Checking your reset link…</p>}

        {mode === 'request' && (
          <form className="mt-6 space-y-4" onSubmit={requestReset}>
            <p className="text-sm text-[#475569]">Enter the email for your account and we will send a reset link.</p>
            <input
              type="email"
              required
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="you@example.com"
              aria-label="Email address"
              className="w-full rounded-lg border border-[#CBD5E1] bg-[#F8FAFC] px-3.5 py-2.5 text-sm focus:border-[#155EEF] focus:outline-none focus:ring-2 focus:ring-[#155EEF]/20"
            />
            <button
              type="submit"
              disabled={busy}
              className="w-full rounded-lg bg-[#155EEF] px-4 py-2.5 text-sm font-medium text-white hover:bg-[#1047C7] disabled:opacity-50"
            >
              {busy ? 'Sending…' : 'Send reset link'}
            </button>
          </form>
        )}

        {mode === 'sent' && (
          <p className="mt-3 text-center text-sm text-[#475569]">
            If that address has an account, a reset link is on its way. The link expires shortly.
          </p>
        )}

        {mode === 'update' && (
          <form className="mt-6 space-y-4" onSubmit={updatePassword}>
            <input
              type="password"
              required
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="New password"
              aria-label="New password"
              className="w-full rounded-lg border border-[#CBD5E1] bg-[#F8FAFC] px-3.5 py-2.5 text-sm focus:border-[#155EEF] focus:outline-none focus:ring-2 focus:ring-[#155EEF]/20"
            />
            <input
              type="password"
              required
              value={confirm}
              onChange={(e) => setConfirm(e.target.value)}
              placeholder="Confirm new password"
              aria-label="Confirm new password"
              className="w-full rounded-lg border border-[#CBD5E1] bg-[#F8FAFC] px-3.5 py-2.5 text-sm focus:border-[#155EEF] focus:outline-none focus:ring-2 focus:ring-[#155EEF]/20"
            />
            <button
              type="submit"
              disabled={busy}
              className="w-full rounded-lg bg-[#155EEF] px-4 py-2.5 text-sm font-medium text-white hover:bg-[#1047C7] disabled:opacity-50"
            >
              {busy ? 'Updating…' : 'Update password'}
            </button>
          </form>
        )}

        <div className="mt-6 text-center">
          <Link href="/login" className="text-sm text-[#155EEF] hover:underline">
            Back to sign in
          </Link>
        </div>
      </div>
    </div>
  );
}

export default function ResetPasswordPage() {
  return (
    <Suspense fallback={<div className="min-h-screen bg-[#F8FAFC]" />}>
      <ResetPasswordInner />
    </Suspense>
  );
}
