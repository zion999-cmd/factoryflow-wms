import js from '@eslint/js';

export default [
  { ignores: ['dist/**', 'node_modules/**', 'playwright-report/**', 'test-results/**'] },
  js.configs.recommended,
  {
    files: ['**/*.{ts,tsx}'],
    languageOptions: {
      parser: (await import('@typescript-eslint/parser')).default,
      parserOptions: { ecmaVersion: 2022, sourceType: 'module', ecmaFeatures: { jsx: true } },
      globals: {
        window: 'readonly', document: 'readonly', fetch: 'readonly', console: 'readonly',
        localStorage: 'readonly', sessionStorage: 'readonly', setTimeout: 'readonly',
        clearTimeout: 'readonly', crypto: 'readonly', process: 'readonly', URL: 'readonly',
        URLSearchParams: 'readonly', AbortController: 'readonly', AbortSignal: 'readonly',
        Response: 'readonly', React: 'readonly', require: 'readonly', globalThis: 'readonly',
        Event: 'readonly', CustomEvent: 'readonly', KeyboardEvent: 'readonly',
        File: 'readonly', Blob: 'readonly', atob: 'readonly', btoa: 'readonly',
        Buffer: 'readonly',
        navigator: 'readonly',
      },
    },
    plugins: {
      '@typescript-eslint': (await import('@typescript-eslint/eslint-plugin')).default,
      'react-hooks': (await import('eslint-plugin-react-hooks')).default,
    },
    rules: {
      ...(await import('@typescript-eslint/eslint-plugin')).default.configs.recommended.rules,
      'react-hooks/rules-of-hooks': 'error',
      'react-hooks/exhaustive-deps': 'warn',
      'no-unused-vars': 'off',
      '@typescript-eslint/no-unused-vars': ['error', { argsIgnorePattern: '^_' }],
    },
  },
];
