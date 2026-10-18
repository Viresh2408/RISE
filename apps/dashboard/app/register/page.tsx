'use client';

import React, { useState } from 'react';
import Link from 'next/link';
import { Navbar } from '../../components/navbar';
import { supabase } from '../../lib/supabase';

export default function RegisterPage() {
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [confirmation, setConfirmation] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  async function register(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setErrorMsg(null);
    setNotice(null);

    if (password !== confirmation) {
      setErrorMsg('Passwords do not match.');
      return;
    }

    setSubmitting(true);
    try {
      const { data, error } = await supabase.auth.signUp({
        email: email.trim(),
        password,
      });
      if (error) throw error;

      if (!data.user) {
        setErrorMsg('Supabase did not return a user. Check the Auth configuration and try again.');
      } else if (data.session) {
        setNotice('Account created and an active session was returned. You can now sign in to the RISE console.');
      } else {
        setNotice('Account created. Check your email for the confirmation link before signing in.');
      }
      setPassword('');
      setConfirmation('');
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Registration failed.');
    } finally {
      setSubmitting(false);
    }
  }

  async function registerWithGithub() {
    setErrorMsg(null);
    setNotice(null);
    setSubmitting(true);
    try {
      const { error } = await supabase.auth.signInWithOAuth({
        provider: 'github',
        options: { redirectTo: `${window.location.origin}/projects` },
      });
      if (error) throw error;
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'GitHub registration is unavailable.');
      setSubmitting(false);
    }
  }

  return (
    <div className="min-h-screen bg-[#F8FAFC] text-[#0F172A]">
      <Navbar />
      <main className="mx-auto max-w-md px-4 py-16">
        <div className="rounded-lg border border-[#CBD5E1] bg-white p-8">
          <h1 className="text-2xl font-semibold">Create your account</h1>
          <p className="mt-2 text-sm text-[#475569]">
            Registration is handled by Supabase Auth. Your password is sent directly to the configured Auth provider and is not stored by RISE.
          </p>

          {errorMsg && (
            <div className="mt-5 rounded-lg border border-[#B42318] bg-white p-3 text-sm text-[#B42318]" role="alert">
              {errorMsg}
            </div>
          )}
          {notice && (
            <div className="mt-5 rounded-lg border border-[#15803D] bg-[#F0FDF4] p-3 text-sm text-[#166534]" role="status" aria-live="polite">
              {notice}
            </div>
          )}

          <form className="mt-6 space-y-4" onSubmit={(event) => void register(event)}>
            <label className="block text-sm font-medium">
              Email
              <input
                type="email"
                autoComplete="email"
                required
                value={email}
                onChange={(event) => setEmail(event.target.value)}
                className="mt-1 w-full rounded-lg border border-[#CBD5E1] px-3 py-2"
                placeholder="you@example.com"
              />
            </label>
            <label className="block text-sm font-medium">
              Password
              <input
                type="password"
                autoComplete="new-password"
                minLength={8}
                required
                value={password}
                onChange={(event) => setPassword(event.target.value)}
                className="mt-1 w-full rounded-lg border border-[#CBD5E1] px-3 py-2"
              />
            </label>
            <label className="block text-sm font-medium">
              Confirm password
              <input
                type="password"
                autoComplete="new-password"
                minLength={8}
                required
                value={confirmation}
                onChange={(event) => setConfirmation(event.target.value)}
                className="mt-1 w-full rounded-lg border border-[#CBD5E1] px-3 py-2"
              />
            </label>
            <button type="submit" disabled={submitting} className="w-full rounded-lg bg-[#155EEF] px-4 py-2 text-sm font-medium text-white hover:bg-[#1047C7] disabled:opacity-50">
              {submitting ? 'Creating account…' : 'Create account'}
            </button>
          </form>

          <div className="my-5 flex items-center gap-3 text-xs text-[#475569]">
            <span className="h-px flex-1 bg-[#CBD5E1]" />
            <span>or</span>
            <span className="h-px flex-1 bg-[#CBD5E1]" />
          </div>

          <button type="button" onClick={() => void registerWithGithub()} disabled={submitting} className="w-full rounded-lg border border-[#CBD5E1] px-4 py-2 text-sm hover:bg-[#E8F0FE] disabled:opacity-50">
            Continue with GitHub
          </button>
          <p className="mt-6 text-center text-sm text-[#475569]">
            Already have an account?{' '}
            <Link href="/login" className="font-medium text-[#155EEF] hover:underline">Sign in</Link>
          </p>
        </div>
      </main>
    </div>
  );
}
