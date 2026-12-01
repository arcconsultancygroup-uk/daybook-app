# DayBook

A private, phone-first money journal you open in the morning and close at night. It reads your bank statements, has you check every line, reconciles each account to the penny, maps where your money flows, and teaches you one thing a day. It runs on your own computer and keeps your ledger there. The only outside calls are ones you switch on: optional Stripe payout reads, and optional phone access over your own private network.

**Free to use and open source** under the Apache License 2.0. No subscription, no adverts, no bank logins.

- **Use it:** set up and download at https://daybook.andrereid.co.uk (a free account gives you the download and release news if you want it).
- **Build it:** clone this repository and run `python3 launch.py`, or `python3 server.py --data example` for a fictional demo.
- **Join in:** read `CONTRIBUTING.md`, open an issue, or pick one labelled `import` or `idea`. Report security problems privately (see `SECURITY.md`).

## What it does

- **Today:** start the day (balances, what is due, one move, one lesson, an intention) and close it (today's money, end balances, how it felt). Streak and a seven-day record.
- **Review:** every transaction is new, flagged, checked or reconciled. Swipe right to check, left to flag; rules learn from your choices; reconcile each account to its statement and lock the period.
- **Map:** a flow diagram of money in, through your accounts, and out; a routing blueprint to plan where each pound goes; your accounts with balance trends; your ventures, each with its own colour.
- **Debts:** every creditor, letter status, and the Debt Relief Order test (England and Wales limits).
- **Analysis:** charts, patterns, and pictures (where £100 goes, debt as coins, spending tiles).

## Run it

**Everyday use.** Double-click `Start DayBook` (`Start DayBook.command` on a Mac, `Start DayBook.bat` on Windows; `sh start-daybook.sh` on Linux), or run:

```bash
python3 launch.py
```

The first time, Daybook creates a data folder at `~/Daybook`, asks you to choose a Daybook password, and opens http://127.0.0.1:9410. Use `--data <folder>` for another place. Later runs just open Daybook. Only macOS has been rehearsed end to end; Windows and Linux need Python 3.10 or later and are untested.

**Set up for you.** When you answer the setup questions on the DayBook website, your browser puts your answers inside the download as `daybook-starter.json`, so the zip arrives ready. They never pass through the website's server. On the first run Daybook reads that file beside `launch.py` (or in your Downloads folder, or pass `--starter <file>`). It reads choices only: your first name, which banks, whose money you look after, your goals and when you check in. From these it sets up accounts, ventures and lanes, your first moves, and which lesson tracks come first. It never reads balances, account numbers or passwords, ignores anything it does not recognise, and never overwrites an existing setup.

**Demo.** `python3 server.py --data example` starts a fictional demo. For your own data, keep the data folder outside this repo.

To use it from a phone on a private ZeroTier network, add `--mesh-host <this computer's ZeroTier address>`. Phones pair once by scanning a code shown on the computer; the pairing key lives in the macOS Keychain.

## Imports

CSV from Lloyds, Monzo, Revolut, Tide and most UK banks, and Lloyds PDF statements. Importing the same file twice is safe.

## Principles

- Local first. No analytics. Your ledger stays on your computer; outside calls happen only when you switch on a feature that needs one (Stripe reads, phone pairing).
- Read only. Daybook never pays, moves money, cancels, sends or files anything. It prepares; you act.
- Every figure shows where it came from.
- Lessons are general education, not financial advice.

## Routing and Stripe

Routing stores a separate path and pot plan per venture. Use **Optimize from Daybook** for a draft based on imported receipts and confirmed outgoings. Review the draft before saving it.

For optional payout reads, create a Stripe restricted key for the intended account with Payouts set to Read. In macOS Keychain Access, add a password item named `Daybook Stripe` and set the account name to the venture ID. Store the restricted key in the password field. Then select **Read recent Stripe payouts** in the venture’s routing view. Daybook reads up to ten payouts on request. Stripe test data is labelled in the view.

**Payouts into lanes.** Give the restricted key Balance: Read as well. Tag each Stripe product, price or payment link with metadata `daybook_lane` set to a lane id. **Split into lanes** on a payout reads its payments, groups them by tag (fees stay in the lane that earned the sale; untagged payments fall into the default lane and are counted), and finds the bank line it landed as: same amount, from Stripe, within three days of arrival. **Confirm this split** records it against that line. The lane totals then appear under **Stripe money by lane**. Nothing moves money.

Config keys (private config): `stripe_accounts` maps a venture to `payout_account`, `default_lane`, or `account` to share another venture's Stripe account (one account per legal owner, so sole-trade ventures can share one). `platform_lanes` maps payer text to a lane, so money in from an outside platform is suggested into its lane on import.

The reusable `<node-path-editor>` lives in `static/node-path-editor.js` and uses `static/node-path-editor.css`. Call `configure(types, nodes)` with node descriptors and an ordered array of `{type, value}` entries. Read `editor.nodes` on save. The host owns validation and storage. The component draws a directed path and supports node addition, removal, and rearrangement.

## Release

`python3 scripts/release.py` builds `dist/daybook-<version>.zip` from committed files only, after the quality gate passes, and writes its SHA-256. Tests, scripts and agent notes are left out. Publishing the zip is the owner's act.

## Tests

```bash
python3 -m unittest discover -s tests
```

Standard library only (Python 3.10+). `pypdf` is needed only for PDF statements.

## Licence and community

Apache License 2.0: see `LICENSE` and `NOTICE`. Contributions are welcome under the same licence; see `CONTRIBUTING.md` and `CODE_OF_CONDUCT.md`. Early release: expect rough edges, and tell us about them.

## Status

Early release. Analysis opens on an Overview with DB-backed period movement, period-over-period category changes (tap any row to open the matching transactions in Review and return to the same scope and period), account coverage, a factual government housing calculator (LHA / direct-to-landlord vs to-tenant), a simple three-step account setup, and a four-tier monthly budget calculator. Review shows confirmed Stripe splits on their bank lines. Physical assets record quantity, purchase history and current unit value. In Map, choose Routing, then Account paths to set four percentages for a venture. Licensed under Apache 2.0. The name is subject to a UK trade mark check.

## Net worth

Map opens with a personal balance sheet in layers: cash, money owed to you (including director's loans a company owes you), things you own (kit you lend to a venture stays yours), your share of each company's net assets, and everything you owe, counted once. Three figures sit together: on evidence, with intellectual property at evidenced value only (a sale, licence, signed offer or earnings), and what changes if a Debt Relief Order is approved. Contingent items, pensions and children's money stay outside the totals. Intellectual property moves through five stages, from captured to earning, each with a next step.

For physical assets, record quantity, the total price paid, the purchase date and today’s value per item. The balance sheet multiplies the current unit value by quantity. Purchase details can be left blank.

### Spending calendar and chart keys

In Analysis, choose Calendar, an account and a month. Select a day for its amounts, payees, statement sources and review status. Day cells range from cool stone through gold to warm clay within the selected month, dashed blue marks show predicted spending, and green dots show incoming payments. Predictions use scheduled payments and current, owner-confirmed recurring patterns with dates, from today through the end of the second following month. The calendar shows the dates covered by the forecast. Empty dates have no available entries. The Charts view includes chart-specific keys, explanations and tables.


### Reading DayBook’s colours

The six sections each have an accent on their icon, heading and selected controls. Light mode uses white cards and a paper background. Dark mode uses charcoal surfaces. Financial colours carry separate meanings: a cool-to-warm scale for recorded spending, green for money in, red for negative values, grey for own transfers, dashed blue for forecast payments and purple diamonds for unusually high days. A dotted line shows the recorded average. Chart keys and tables explain the marks and give exact values.

## Private sign-in

DayBook uses the same square page-fold D and blue ink at sign-in and inside the ledger. Today shows dates for the seven-day check-in and puts the balance summary beside the check-in on wider screens. The six sections sit in a sidebar on wide screens and stay in the bottom bar on phones. Sign-in follows the saved light or dark theme.

On the host Mac, open Daybook and choose **Use Touch ID or Mac password**. The operating system handles the prompt. Open **Profile → Sign-in settings** to set a Daybook password and create one-time links. A link expires after five minutes and can be used once. On a paired device, sign in using the Daybook password or a link issued for that address. **Profile → Log out** ends that browser's session.

If the Mac prompt is unavailable, run `python3 access.py --data <private-folder>` in your own Terminal to set a password. Restart the service after a Terminal password reset.

Use the top-right **Profile** badge to manage the photo, financial accounts, payment card labels and feature shortcuts. An archived account retains its statement history. Under **Review → Ledgers**, pick an account and month and open a row to see its statement source, status and balance where recorded. **Plan → Ask Daybook** uses the installed local Ollama model `qwen2.5:3b` and a dated summary of the selected ledger scope. The evidence beside each answer comes directly from Daybook.

**Plan → Planning tools** opens the Month planner and Subscriptions. The private profile can add a dedicated hire planner and local work scenarios under Personal scenarios. Saved scenarios are available inside their original planners.

**Analysis → Overview** shows reconciliation coverage for both windows. Its monthly budget table compares the saved personal plan with recorded activity in the latest imported personal month. Spend without a recognised budget tier is shown on its own line.

**Map → Inventory** reuses physical asset records. Search by item, location, owner or venture, group items into bundles and record loans, hires and returns. **Analysis → Inventory** shows evidenced resale values and opens the matching records for each count or group. Each custody entry applies to the full quantity on its asset record.
