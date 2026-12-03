module.exports = {
    extends: ['@commitlint/config-conventional'],
    rules: {
      'body-max-line-length': [1, 'always', 200],
      'header-max-length': [1, 'always', 150],
    },
    // Dependabot writes "chore(deps): Bump x from 1 to 2", capitalised,
    // which subject-case refuses; its type and scope are still conventional.
    ignores: [(message) => /^chore\(deps(-dev)?\): Bump /.test(message)],
  };
