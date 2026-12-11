// ESLint configuration: correctness rules from @eslint/js and a consistent
// code style (2-space indent, single quotes, no semicolons) from
// @stylistic. Install once with `npm ci --prefix tools/lint`, then run
// `npm run lint`; `npm run lint -- --fix` applies the style.
import js from '@eslint/js'
import stylistic from '@stylistic/eslint-plugin'
import globals from 'globals'

export default [
  {
    ignores: [
      'node_modules/',
      '.runtime/',
      'assets/',
      'services/tianai/target/',
      'tools/legacy/',
      // Build outputs (see package.json "build").
      'form.js',
      'settings/native.js',
      'settings/isolated-test.js',
      'settings/test-frame.js'
    ]
  },
  js.configs.recommended,
  stylistic.configs.customize({
    indent: 2,
    quotes: 'single',
    semi: false,
    jsx: true,
    braceStyle: '1tbs',
    commaDangle: 'never'
  }),
  {
    files: ['**/*.{js,jsx,mjs}'],
    languageOptions: {
      ecmaVersion: 'latest',
      sourceType: 'module',
      parserOptions: { ecmaFeatures: { jsx: true } },
      globals: { ...globals.node }
    },
    rules: {
      // The classic JSX transform needs React in scope.
      'no-unused-vars': ['error', { varsIgnorePattern: '^React$', caughtErrors: 'none' }],
      // Splitting JSX text changes rendered whitespace.
      '@stylistic/jsx-one-expression-per-line': 'off'
    }
  },
  {
    // Browser bundles, and browser-side callbacks in the Playwright tests.
    files: ['form.jsx', 'ui/**', 'settings/**/*.jsx', 'settings/test-bridge.js', 'test/browser*.js'],
    languageOptions: { globals: { ...globals.browser } }
  }
]
