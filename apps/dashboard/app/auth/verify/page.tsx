'use client';

import React, { Suspense, useEffect, useRef, useState } from 'react';
import Link from 'next/link';
import { useRouter, useSearchParams } from 'next/navigation';
import { supabase } from '../../../lib/supabase';
import { ShieldCheck, ShieldAlert, Loader2 } from 'lucide-react';

type VerifyState = 'verifying' | 'success' | 'error';

function VerifyEmailInner() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const [state, setState] = useState<VerifyState>('verifying');
  const [message, setMessage] = useState('Verifying your email address…');
  const started = useRef(false);

  useEffect(() => {
    if (started.current) return;
    started.current = true;

    (async () => {
      const tokenHash = searchParams.get('token_hash');
      const type = searchParams.get('type') || 'email';
      const code = searchParams.get('code');

      try {
        if (tokenHash) {
          const { error } = await supabase.auth.verifyOtp({
            token_hash: tokenHash,
            type: type as 'signup' | 'invite' | 'magiclink' | 'recovery' | 'email_change' | 'email',
          });
          if (error) throw error;
        } else if (code) {
          const { error } = await supabase.auth.exchangeCodeForSession(code);
          if (error) throw error;
        } else {
          const { data, error } = await supabase.auth.getSession();
          if (error) throw error;
          if (!data.session) {
            throw new Error('This verification link is missing its token. Request a new email and try again.');
          }
        }

        setState('success');
        setMessage('Your email is verified. You can continue to RISE.');
        if (type === 'recovery') {
          router.push('/auth/reset-password');
        }
      } catch (err) {
        setState('error');
        setMessage(err instanceof Error ? err.message : 'This verification link is invalid or has expired.');
      }
    })();
  }, [router, searchParams]);

  return (
    <div className="flex min-h-screen flex-col justify-center bg-[#F8FAFC] px-4 py-12 text-[#0F172A] sm:px-6 lg:px-8">
      <div className="mx-auto w-full max-w-md rounded-xl border border-[#CBD5E1] bg-white p-8 text-center shadow-xl">
        <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-xl bg-[#E8F0FE] text-[#155EEF]">
          {state === 'verifying' ? (
            <Loader2 className="h-6 w-6 animate-spin" />
          ) : state === 'success' ? (
            <ShieldCheck className="h-6 w-6 text-[#15803D]" />
          ) : (
            <ShieldAlert className="h-6 w-6 text-[#B42318]" />
          )}
        </div>
        <h1 className="mt-4 text-xl font-semibold">
          {state === 'verifying' ? 'Verifying email' : state === 'success' ? 'Email verified' : 'Verification failed'}
        </h1>
        <p className="mt-2 text-sm text-[#475569]" role="status">
          {message}
        </p>
        <div className="mt-6 flex flex-col gap-2">
          {state === 'success' && (
            <Link
              href="/incidents"
              className="rounded-lg bg-[#155EEF] px-4 py-2 text-sm font-medium text-white hover:bg-[#1047C7]"
            >
              Continue to RISE
            </Link>
          )}
          <Link href="/login" className="text-sm text-[#155EEF] hover:underline">
            Back to sign in
          </Link>
        </div>
      </div>
    </div>
  );
}

export default function VerifyEmailPage() {
  return (
    <Suspense fallback={<div className="min-h-screen bg-[#F8FAFC]" />}>
      <VerifyEmailInner />
    </Suspense>
  );
}
