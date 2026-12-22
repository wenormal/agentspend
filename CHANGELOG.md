# Changelog

All notable changes are listed here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [0.2.0] - 2026-12-22

### Added

- A reader for one more maker's responses, named in the maker table.
- List prices for that maker, each row with its source and date.
- A price for one-hour cache writes.
- A price by prompt length.
- Monthly budgets and `agentspend budget check`.
- A ledger: a records file with a budget check over it.
- Three pages in docs: budgets and input formats are new, and the record
  format page covers the new fields and prices.

### Changed

- PyYAML 6.0.5 or newer is required, because 6.0.2 has a known
  denial-of-service bug (CVE-2026-142207).
- Every amount in a table has the same number of decimals.
- The ingest summary is named after its records file:
  `records.ingest-summary.json` for `records.jsonl`.
- An ingest run that keeps no record is an error with exit code 2.
- Every error of `ingest` has exit code 2.
- A token count given as text must be plain digits. A `metadata` agent or
  project that is not text, and an empty `service_tier`, `speed` or
  `inference_geo`, are rejected.
- `metadata` that is not an object, and a `task_id` or `session_id` in it that
  is not text, are rejected.
- A price file with a repeated key or an unknown key is refused, with exit
  code 2.
- The total spend line says incomplete when ingest rejected lines.
- The demo's next command names the demo's price file and may take two lines.

### Fixed

- The rows of a table could add up to a cent less or more than its total.
  The demo in v0.1.1 did: 81.99 under a total of 82.00. They now add up.
- At ingest a record dated before a model's first price row was not
  counted as unpriced.
- Writing the output over the input lost records. v0.1.1 has this too.
- One odd line stopped the run and left part of the records file. v0.1.1 has
  this too.
- The report could show the counts of another records file. v0.1.1 has this
  too.
- A run that wrote no record looked fine. v0.1.1 has this too.
- A record added to a file with no line end at its end joined the line
  before it.
- A price given twice in one row was read as the last one, and a key that was
  not known was ignored. v0.1.1 has this too.
- The total spend line did not say that rejected lines were left out of it.
  v0.1.1 has this too.
- The demo in v0.1.1 printed a next command that showed no spend. It now shows
  the demo's total.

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
