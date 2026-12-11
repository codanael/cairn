import { defineConfig } from '@hey-api/openapi-ts';

// The client is generated from the committed OpenAPI document (ADR 0002): `npm run api:generate`.
// Each API function is written to its own file (src/app/api/sdk/<name>.gen.ts), so the build puts it in the chunk
// of the pages that use it: a function that only lazy pages use stays out of the first download.
export default defineConfig({
  input: '../openapi.json',
  output: 'src/app/api',
  plugins: [
    '@hey-api/client-fetch',
    '@hey-api/typescript',
    {
      name: '@hey-api/sdk',
      // Not in src/app/api/index.ts: import each function from its own file (see docs/ui-design.md).
      includeInEntry: (symbol) => symbol.meta?.resource !== 'operation',
      $hooks: {
        symbols: {
          getFilePath: (symbol) => (symbol.meta?.resource === 'operation' ? `sdk/${symbol.name}` : undefined),
        },
      },
    },
  ],
});
