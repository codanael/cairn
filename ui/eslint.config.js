// @ts-check
const eslint = require('@eslint/js');
const { defineConfig } = require('eslint/config');
const tseslint = require('typescript-eslint');
const angular = require('angular-eslint');

const TIMERS = ['setTimeout', 'setInterval', 'requestAnimationFrame', 'requestIdleCallback', 'queueMicrotask'];
const TIMER_MESSAGE =
  'Use a helper of src/app/ui/later.ts: focusWhenDrawn or whenDrawn (after Angular has drawn), debounced (typing), ' +
  'after (a delay the person sees) or pause (between two polls). If none fits, fix the cause instead of waiting.';

module.exports = defineConfig([
  { ignores: ['src/app/api/**', 'dist/**', '.angular/**'] },
  {
    files: ['**/*.ts'],
    extends: [eslint.configs.recommended, tseslint.configs.recommended, tseslint.configs.stylistic, angular.configs.tsRecommended],
    processor: angular.processInlineTemplates,
    rules: {
      '@angular-eslint/directive-selector': ['error', { type: 'attribute', prefix: 'app', style: 'camelCase' }],
      // Elements (`app-icon`), or attributes on a native element so it keeps its role (`nav[appSideNav]`).
      '@angular-eslint/component-selector': [
        'error',
        [
          { type: 'element', prefix: 'app', style: 'kebab-case' },
          { type: 'attribute', prefix: 'app', style: 'camelCase' },
        ],
      ],
    },
  },
  {
    // A bare timer hides a timing problem, and the next change copies it (AGENTS.md, "Every correction becomes a check").
    files: ['**/*.ts'],
    ignores: ['src/app/ui/later.ts', '**/*.spec.ts'],
    rules: {
      'no-restricted-globals': ['error', ...TIMERS.map((name) => ({ name, message: TIMER_MESSAGE }))],
      'no-restricted-properties': [
        'error',
        ...['window', 'globalThis', 'self'].flatMap((object) => TIMERS.map((property) => ({ object, property, message: TIMER_MESSAGE }))),
      ],
    },
  },
  {
    files: ['**/*.html'],
    extends: [angular.configs.templateRecommended, angular.configs.templateAccessibility],
  },
]);
