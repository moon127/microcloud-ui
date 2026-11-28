import js from '@eslint/js'
import globals from 'globals'
import reactHooks from 'eslint-plugin-react-hooks'
import reactRefresh from 'eslint-plugin-react-refresh'
import tseslint from 'typescript-eslint'

export default tseslint.config(
  { ignores: ['dist', 'coverage'] },
  {
    extends: [js.configs.recommended, ...tseslint.configs.recommended],
    files: ['**/*.{ts,tsx}'],
    languageOptions: {
      ecmaVersion: 2022,
      globals: globals.browser,
    },
    plugins: {
      'react-hooks': reactHooks,
      'react-refresh': reactRefresh,
    },
    rules: {
      // includes the React Compiler rules (set-state-in-effect, refs, ...)
      ...reactHooks.configs.recommended.rules,
      'react-refresh/only-export-components': [
        'warn',
        { allowConstantExport: true },
      ],
      // an experimental feature is reached only through src/experimental/index.ts, so it
      // can be taken out whole (D101)
      'no-restricted-imports': [
        'error',
        {
          patterns: [
            {
              group: ['**/experimental/*', '!**/experimental/index'],
              message: 'Reach experimental features only through src/experimental/index.ts (D101).',
            },
          ],
        },
      ],
    },
  },
  {
    // a feature's own folder, and the list, may import from it
    files: ['src/experimental/**/*.{ts,tsx}'],
    rules: { 'no-restricted-imports': 'off' },
  },
  {
    // the screenshots' demo data may take a feature's own demo module (a marked line)
    files: ['screenshots/**/*.ts'],
    rules: {
      'no-restricted-imports': [
        'error',
        {
          patterns: [
            {
              // anything in a feature's folder but its demo.ts
              regex: '/experimental/(?!index$)[^/]+(/(?!demo\\.ts$).*)?$',
              message: 'Reach experimental features only through src/experimental/index.ts (D101).',
            },
          ],
        },
      ],
    },
  },
)
