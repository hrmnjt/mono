set shell := ["bash", "-euo", "pipefail", "-c"]
set dotenv-load

# Show available recipes
[private]
default:
    @just --list

# Run strict TypeScript typecheck and the Vitest test suite (invented MonoDemo data)
test:
    npm run typecheck && npm test

# Start the local Vite dev server on 127.0.0.1:8321 in Demo Mode (MonoDemo data, sync disabled)
dev:
    npm run dev

# Build the production PWA + Worker bundle
build:
    npm run build

# Print copy-paste steps for one-time Cloudflare D1 and Worker setup
setup-cf:
    #!/usr/bin/env bash
    set -euo pipefail
    cat <<'EOF'
    Cloudflare free-tier setup for mono (run once):

    1. Authenticate the Cloudflare CLI (`cf`):
         npx cf auth login

    2. Create the D1 database (copy the printed database ID):
         npx cf d1 create --name mono-sync

    3. Save CLOUDFLARE_D1_DATABASE_ID in git-ignored .env (or export it in your shell):
         cp .env.example .env

    4. Apply the D1 schema migration remotely:
         just db-migrate

    5. Set a strong bearer token secret for /api/sync/* (e.g. `openssl rand -hex 32`):
         npx cf workers secrets update SYNC_TOKEN --worker mono

    6. Deploy to https://mono.hrmnjt.dev:
         just deploy
    EOF

# Apply forward-only D1 schema migrations remotely
db-migrate:
    #!/usr/bin/env bash
    set -euo pipefail
    if [ -z "${CLOUDFLARE_D1_DATABASE_ID:-}" ] || [ "$CLOUDFLARE_D1_DATABASE_ID" = "REPLACE_WITH_YOUR_D1_DATABASE_ID" ]; then
        echo "Missing CLOUDFLARE_D1_DATABASE_ID (set in .env or environment)." >&2
        exit 1
    fi
    npx cf d1 migrations apply "$CLOUDFLARE_D1_DATABASE_ID" --dir migrations

# Build and deploy the PWA + encrypted sync Worker to https://mono.hrmnjt.dev
deploy:
    #!/usr/bin/env bash
    set -euo pipefail
    if [ -z "${CLOUDFLARE_D1_DATABASE_ID:-}" ] || [ "$CLOUDFLARE_D1_DATABASE_ID" = "REPLACE_WITH_YOUR_D1_DATABASE_ID" ]; then
        echo "Missing CLOUDFLARE_D1_DATABASE_ID (set in .env or environment)." >&2
        echo "Copy .env.example -> .env and set your D1 database ID, or run 'just setup-cf'." >&2
        exit 1
    fi
    npx cf deploy
