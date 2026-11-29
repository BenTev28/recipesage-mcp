# Security policy

recipesage-mcp handles RecipeSage credentials. In stdio mode it reads an email and password or a session token from its environment. In HTTP mode (planned) it accepts users' RecipeSage passwords on its login page, exchanges them for session tokens and stores those tokens encrypted.

## Reporting a vulnerability

Please **don't open a public issue**. Use GitHub's private reporting instead: **Security → Report a vulnerability** on this repository. You should get a reply within a week.

Please treat these as vulnerabilities:

- passwords, session tokens, OAuth codes or credential-bearing URLs appearing in logs, error messages or tool output
- ways to act as another user, or to reach RecipeSage data without a valid sign-in
- weaknesses in the OAuth flow (PKCE, redirect handling, token storage, CSRF on the login page)
- tool calls that change or delete data beyond what was asked

## Supported versions

Only the latest release receives fixes.
