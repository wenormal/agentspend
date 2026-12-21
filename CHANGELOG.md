# Changelog

All notable changes are listed here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [0.1.1] - 2026-12-21

### Added

- Add a recorded usage sample and its row in the README maker table.

## [0.1.0] - 2026-12-21

### Added

- Read generic JSONL usage records and one more usage format, the one
  listed in the README maker table.
- Reject bad lines with their line numbers, drop duplicate call ids and
  flag records with no call id.
- Price records with a dated price table. No real prices ship; you add rows.
- A model with no price is reported as unpriced and the total says
  incomplete. It is never priced at 0.
- `agentspend report` by agent, project, model, day or task, with date
  bounds and a row limit.
- `agentspend demo` on 4,000 synthetic records.
- Continuous integration on Linux and macOS for Python 3.10 and 3.12.
