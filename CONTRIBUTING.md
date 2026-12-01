# Contributing to DayBook

Thank you for helping. DayBook is a free, local-first money journal. Contributions of code, tests, bank import formats, lessons, accessibility fixes and plain-English wording are all welcome.

## Before you start

- Read `AGENTS.md`. Its product, design and voice rules apply to people and AI tools alike.
- For anything larger than a small fix, open an issue first so we can agree the approach.
- Be kind. See `CODE_OF_CONDUCT.md`.

## Setting up

```bash
git clone https://github.com/arcconsultancygroup-uk/daybook-app.git
cd daybook-app
python3 server.py --data example     # fictional demo at http://127.0.0.1:9410
python3 -m unittest discover -s tests
```

Standard library only (Python 3.10 or later). `pypdf` is needed only for PDF statements.

## Every change

1. Run `python3 scripts/check.py` before you commit. It compiles the code, runs every test, and checks the voice rules, the six-tab design, outside addresses, browser storage and personal details. The same check runs on every pull request.
2. Add or update a test for each behaviour you change. Use fictional data only.
3. Keep commits small, with a message that says what changed and why.
4. Update `README.md` when what a person sees changes.

## Never

- Real bank statements, names, account numbers or balances anywhere in the repository, including tests, issues and screenshots. Use `example/` and invented figures.
- Code that pays, moves money, cancels or contacts anyone. DayBook prepares; the person acts.
- Keys or tokens in code or config. They belong in the operating system's keychain.
- Calls to outside services that send a person's financial data anywhere.

## Bank import formats

New statement formats are one of the most useful contributions. Add a parser in `core.py`, an invented sample that matches the bank's layout exactly, and a test that imports it and reconciles the closing balance. Never attach a real statement, even a redacted one.

## Licence

DayBook is licensed under the Apache License 2.0. By submitting a contribution you agree it is licensed under the same terms, as section 5 of the licence describes.
