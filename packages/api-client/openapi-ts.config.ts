import { defineConfig } from '@hey-api/openapi-ts'

// Everything in src/ is generated from openapi.json. Don't edit it by hand:
// run `pnpm generate:api` from the repo root.
export default defineConfig({
  input: './openapi.json',
  output: './src',
  plugins: ['@hey-api/client-fetch', '@hey-api/typescript', '@hey-api/sdk'],
})
