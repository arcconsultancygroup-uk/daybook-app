# Security

DayBook keeps a person's financial records on their own computer, so security reports matter a great deal.

## Reporting a vulnerability

Report privately through GitHub: the **Security** tab of this repository, then **Report a vulnerability**. Please do not open a public issue. Include the version (see the `BUILD` file in a release, or the commit), steps to reproduce with fictional data, and what an attacker could reach.

We aim to acknowledge reports within five working days and to agree a disclosure date with you.

## Scope

- The local app: sign-in, sessions, paired-device access, imports, the local server.
- The release zip and launchers.

## Design boundaries

- DayBook listens on 127.0.0.1 by default. Phone access needs an explicit `--mesh-host` and device pairing.
- Passwords are stored as scrypt hashes in the data folder. Pairing and Stripe keys live in the macOS Keychain.
- DayBook never moves money and has no bank credentials to steal.
