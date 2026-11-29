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
                'chore',
            ],
        ],
        // Definir los scopes permitidos (opcionales)
        'scope-enum': [
            2,
            'always',
            [
                'frontend',
                'api',
                'db_manager',
                'mariadb',
                'orchestrator',
                'cluster',
                'nlp',
                'collection',
                'preprocessing',
                'evaluation',
                'config',
            ],
        ],
        // El scope es opcional (0 = disabled/opcional)
        'scope-empty': [0, 'never'],
        'subject-case': [0],
    },
};
