import React from 'react';
import './globals.css';
import { AuthProvider } from '../lib/auth-context';
import { AuthGuard } from '../components/auth-guard';

export const metadata = {
  title: 'RISE — Autonomous Incident Remediation System',
  description: 'Real-time Incident Command Center, Agent Pipeline Diagnostics, and Human Approval Control Plane',
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en" className="scroll-smooth">
      <head>
        <link rel="preconnect" href="https://fonts.googleapis.com" />
        <link rel="preconnect" href="https://fonts.gstatic.com" crossOrigin="anonymous" />
        <link
          rel="stylesheet"
          href="https://fonts.googleapis.com/css2?family=Fraunces:ital,opsz,wght@0,9..144,400;0,9..144,600;0,9..144,700;1,9..144,400&family=Hanken+Grotesk:wght@400;500;600;700&family=JetBrains+Mono:wght@400;500;700&display=swap"
        />
      </head>
      <body className="min-h-screen antialiased bg-[#F8FAFC] text-[#0F172A] font-body">
        <AuthProvider>
          <AuthGuard>{children}</AuthGuard>
        </AuthProvider>
      </body>
    </html>
  );
}
