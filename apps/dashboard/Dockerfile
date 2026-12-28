# Dashboard Dockerfile — standalone Next.js server container
# next.config.js sets output:'standalone', so this produces a minimal Node.js
# image (no dev dependencies) using the .next/standalone server bundle.
#
# Build from the monorepo root:
#   docker build -f apps/dashboard/Dockerfile -t rise-dashboard .

FROM node:22-alpine AS builder

WORKDIR /app

# Install pnpm
RUN corepack enable && corepack prepare pnpm@latest --activate

# Copy workspace manifests first (better layer caching)
COPY package.json pnpm-lock.yaml pnpm-workspace.yaml ./
COPY apps/dashboard/package.json ./apps/dashboard/

# Install only dashboard dependencies
RUN pnpm install --frozen-lockfile --filter rise-dashboard

# Copy dashboard source
COPY apps/dashboard ./apps/dashboard
# next.config.js needs __dirname resolved at the workspace root level
COPY . .

# Build-time public configuration (required for non-localhost deployments;
# next.config.js rewrites /api/v1/* using NEXT_PUBLIC_API_URL at build time).
ARG NEXT_PUBLIC_API_URL=http://localhost:8000
ARG NEXT_PUBLIC_SUPABASE_URL=
ARG NEXT_PUBLIC_SUPABASE_ANON_KEY=
ENV NEXT_PUBLIC_API_URL=$NEXT_PUBLIC_API_URL
ENV NEXT_PUBLIC_SUPABASE_URL=$NEXT_PUBLIC_SUPABASE_URL
ENV NEXT_PUBLIC_SUPABASE_ANON_KEY=$NEXT_PUBLIC_SUPABASE_ANON_KEY

# Build — produces .next/standalone
RUN pnpm --filter rise-dashboard build

# Production stage — only the standalone bundle + public assets
FROM node:22-alpine AS runner

WORKDIR /app

ENV NODE_ENV=production
ENV PORT=3000

# Non-root user
RUN addgroup --system --gid 1001 nodejs && \
    adduser --system --uid 1001 nextjs

COPY --from=builder /app/apps/dashboard/.next/standalone ./
COPY --from=builder /app/apps/dashboard/.next/static ./apps/dashboard/.next/static
COPY --from=builder /app/apps/dashboard/public ./apps/dashboard/public

RUN chown -R nextjs:nodejs /app
USER nextjs

EXPOSE 3000

CMD ["node", "apps/dashboard/server.js"]
