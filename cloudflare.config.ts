import { bindings, defineConfig } from 'cf/config';

const env = (globalThis as { process?: { env?: Record<string, string | undefined> } }).process?.env;
const d1Id = env?.CLOUDFLARE_D1_DATABASE_ID?.trim();

export default defineConfig({
  worker: {
    name: 'mono',
    compatibilityDate: '2025-12-01',
    entrypoint: 'src/worker/index.ts',
    workersDev: false,
    assets: {
      notFoundHandling: 'single-page-application',
      runWorkerFirst: true,
    },
    // Custom domain (mono.hrmnjt.dev) is managed manually in Cloudflare so CI
    // tokens never need Zone/DNS permissions on hrmnjt.dev.
    env: {
      DB: bindings.d1({
        name: 'mono-sync',
        ...(d1Id ? { id: d1Id } : {}),
      }),
      ASSETS: bindings.assets(),
    },
  },
});
