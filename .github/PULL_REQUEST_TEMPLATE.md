## What this changes

<!-- One or two sentences. Link the issue if there is one. -->

## Type

- [ ] Bug fix
- [ ] New feature
- [ ] Docs / CI

## Checklist

- [ ] Works against any RecipeSage instance (no personal hostnames, accounts or recipe names in code, defaults, tests or docs)
- [ ] Uses only RecipeSage's public HTTP API
- [ ] Writes change only what was asked and preserve everything else (recipe updates go through the merge helper)
- [ ] No passwords, session tokens, OAuth codes or credential-bearing URLs in logs (INFO+), errors or tool output
- [ ] New settings are in `.env.example` and `docs/configuration.md`
- [ ] Tests added/updated; `./scripts_test.sh` passes
- [ ] Docs updated if behaviour changed; decision record added for design changes
