import { defineConfig } from 'vite';

import { cloudflare } from "@cloudflare/vite-plugin";

export default defineConfig({
  publicDir: 'public',

  build: {
    outDir: 'dist',
    emptyOutDir: true,
    target: 'es2022',
    sourcemap: true,
  },

  server: {
    host: '127.0.0.1',
    port: 8321,
    strictPort: true,
  },

  plugins: [cloudflare()]
});
