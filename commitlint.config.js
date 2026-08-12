module.exports = {
    extends: ['@commitlint/config-conventional'],
    rules: {
        // Definir los tipos permitidos
        'type-enum': [
            2,
            'always',
            [
                'docs',
                'ci',
                'feat',
                'fix',
                'refactor',
                'ui',
                'test',
            ],
        ],
        // Definir los scopes permitidos (opcionales)
        'scope-enum': [
            2,
            'always',
            [
                'mariadb',
                'db_manager',
                'orchestrador',
                'api',
                'frontend',
                'config',
            ],
        ],
        // El scope es opcional (0 = disabled/opcional)
        'scope-empty': [0, 'never'],
        'subject-case': [0],
    },
};
