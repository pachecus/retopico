module.exports = {
    extends: ['@commitlint/config-conventional'],
    rules: {
        // Definir los tipos permitidos
        'type-enum': [
            2,
            'always',
            [
                'build',
                'ci',
                'docs',
                'feat',
                'fix',
                'perf',
                'refactor',
                'style',
                'test',
            ],
        ],
        // Definir los scopes permitidos (opcionales)
        'scope-enum': [
            2,
            'always',
            [
                'db_manager',
                'orchestrador',
                'api',
                'frontend',
            ],
        ],
        // El scope es opcional (0 = disabled/opcional)
        'scope-empty': [0, 'never'],
    },
};