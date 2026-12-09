# Contributing

Thanks for taking an interest. Issues and pull requests are welcome.

## Reporting a problem
Open an issue with what you ran, what you expected and what happened. Include versions (Node or Python, OS) and any error text, with tokens and personal data removed.

## Making a change
1. Fork the repo and create a branch from `main`.
2. Keep the change small and focused on one thing.
3. Run the checks before you open the pull request:

```bash
python3 -m venv .venv && .venv/bin/pip install pytest
(cd fixtures/vitest && npm install)
python3 -m unittest discover -s tests -v
```

4. Add or update tests for behaviour you change. Every guard in this repo should have a test that fails when the guard is removed.
5. Explain the why in the pull request description.

## Style
- Plain English in docs and messages; say what a thing does, not how good it is.
- No new runtime dependencies without a reason written in the pull request.

## Security issues
Do not open a public issue for a vulnerability. See [SECURITY.md](SECURITY.md).

## Licence
By contributing you agree your work is released under this repo's [MIT licence](LICENSE).
