import reactHooks from 'eslint-plugin-react-hooks';
import tseslint from 'typescript-eslint';

export default tseslint.config(
    {
        ignores: ['dist/**', 'node_modules/**'],
    },
    ...tseslint.configs.recommended,
    {
        files: ['src/**/*.{ts,tsx}'],
        plugins: {
            'react-hooks': reactHooks,
        },
        rules: {
            ...reactHooks.configs.flat.recommended.rules,
            'no-eval': 'error',
            'no-new-func': 'error',
            'no-restricted-properties': [
                'error',
                {
                    property: 'innerHTML',
                    message: 'Render server strings as text.',
                },
            ],
            'no-restricted-syntax': [
                'error',
                {
                    selector:
                        "JSXAttribute[name.name='dangerouslySetInnerHTML']",
                    message: 'Render server strings as text.',
                },
            ],
        },
    },
);
