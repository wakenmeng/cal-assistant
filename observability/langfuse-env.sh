#!/usr/bin/env bash
# Writes langfuse.env with random local secrets for the self-hosted Langfuse. Safe to re-run:
# it never overwrites an existing file.
set -euo pipefail
cd "$(dirname "$0")"
[ -f langfuse.env ] && { echo "langfuse.env already exists"; exit 0; }
r() { openssl rand -hex "$1"; }
cat > langfuse.env <<ENV
# Generated local secrets for the self-hosted Langfuse in this folder. Not for production.
NEXTAUTH_URL=http://localhost:3100
NEXTAUTH_SECRET=$(r 32)
SALT=$(r 16)
ENCRYPTION_KEY=$(r 32)
POSTGRES_PASSWORD=$(r 16)
DATABASE_URL=postgresql://postgres:\${POSTGRES_PASSWORD}@postgres:5432/postgres
CLICKHOUSE_PASSWORD=$(r 16)
REDIS_AUTH=$(r 16)
MINIO_ROOT_PASSWORD=$(r 16)
LANGFUSE_S3_EVENT_UPLOAD_SECRET_ACCESS_KEY=\${MINIO_ROOT_PASSWORD}
LANGFUSE_S3_MEDIA_UPLOAD_SECRET_ACCESS_KEY=\${MINIO_ROOT_PASSWORD}
LANGFUSE_S3_BATCH_EXPORT_SECRET_ACCESS_KEY=\${MINIO_ROOT_PASSWORD}
# Created on first start, so the app can send traces with no clicking in the UI.
LANGFUSE_INIT_ORG_ID=local-org
LANGFUSE_INIT_ORG_NAME=Local
LANGFUSE_INIT_PROJECT_ID=cal-assistant
LANGFUSE_INIT_PROJECT_NAME=cal-assistant
LANGFUSE_INIT_PROJECT_PUBLIC_KEY=pk-lf-local-$(r 8)
LANGFUSE_INIT_PROJECT_SECRET_KEY=sk-lf-local-$(r 16)
LANGFUSE_INIT_USER_EMAIL=admin@cal-assistant.local
LANGFUSE_INIT_USER_NAME=Local admin
LANGFUSE_INIT_USER_PASSWORD=$(r 12)
ENV
chmod 600 langfuse.env
echo "Wrote observability/langfuse.env"
