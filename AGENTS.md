# Daybook: rules for every agent

Read this before changing anything. Claude, Codex, GPT, Gemini or any other tool: the same rules apply.

**Task list:** work from the issue or task you were given, one task per commit. Maintainers may keep a private task list beside the repo; follow it when you are pointed to it.

## The gate

Run `python3 scripts/check.py` before every commit. A pre-commit hook runs it too and blocks the commit if it fails. Never bypass the hook (`--no-verify` is forbidden). If a check is wrong, fix the check in the same commit and say why in the message.

The gate covers: code compiles, all tests pass, voice rules, the six-tab design, no outside addresses, no financial data in browser storage, and no personal details in the product.

## Product rules

1. **No personal data in this repo.** Names, ventures, creditors, account names, addresses, platforms, payees and paths live in the owner's private `config.json` (outside the repo). If a feature needs a name, add a config key, read it through `/api/profile`, and give a neutral default. The `example/` folder holds fictional data only.
2. **Local and read only.** Daybook never pays, moves money, cancels, files, or contacts anyone. Keys live in the macOS Keychain, never in config, code or logs.
3. **Every number carries its source** (statement, check-in, feed, or the owner's word) and a date.
4. **Suggestions until confirmed.** Categories, lanes, rules and recurring payments stay suggestions until the owner confirms them.
5. **Money owned by a company is never the owner's.** Company accounts and lanes stay apart; money between the owner and a company is a director's loan, salary or dividend.

## Design rules

1. **Six tabs on the phone bar:** Today, Review, Map, Debts, Analysis, Plan. New views go inside an existing tab as a segment.
2. **Colour language:** one hue per venture, everywhere. Green means money in or positive. Red means overdrawn or short. Amber means needs attention. Purple marks fringe moments. Spending runs cool to hot. Grey means your own money moving. Names always sit beside colours.
3. **Phone first.** Check every change at 375 px wide in light and dark: no sideways scroll, tap targets at least 44 px.
4. **Charts:** a tooltip on every mark, a table view behind each chart, no second y-axis.
5. **Look before calling it done.** Open the screen and check it; a passing test is not proof the screen works.

## Voice rules (interface text and docs)

Plain, direct British English. No exclamation marks. No "excited", "stunning", "game-changer", "unpack". No em dashes in text the owner reads. One negation per code line (write `x === false` or name the condition).

## Working rules

1. Small commits, each with a message that says what changed and why. End messages with the co-author line your tool requires.
2. Add or update a test for every behaviour you change. Fixtures are fictional.
3. Never push. The owner pushes.
4. Never rewrite or revert another agent's work silently. If you disagree with it, say so in the commit message.
5. Update `README.md` when a feature changes what the owner sees.
