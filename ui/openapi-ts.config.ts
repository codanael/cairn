import { defineConfig } from '@hey-api/openapi-ts';

// The client is generated from the committed OpenAPI document (ADR 0002): `npm run api:generate`.
export default defineConfig({
  input: '../openapi.json',
  output: 'src/app/api',
  plugins: ['@hey-api/client-fetch', '@hey-api/typescript', '@hey-api/sdk'],
});
