# Changelog

All notable changes are listed here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [0.2.0] - 2026-12-22

### Added

- A reader for one more maker's responses, named in the maker table. A call
  marked as batch, another service tier, fast mode or US region shows as
  unpriced.
- List prices for that maker, each row with its source and date.
- A price and a record field for one-hour cache writes. The report counts the
  records whose cache writes have no split and are priced at the five-minute
  price.
- A price by prompt length.
- Monthly budgets, `agentspend budget check` and a ledger in Python that adds
  records to a records file and checks a budget over it. The check says cannot
  decide when a missing price or a missing cache write split could change the
  answer.
- Pages in docs on budgets and input formats. The record format page covers the
  new fields and prices.

### Changed

- PyYAML 6.0.5 or newer is required, because 6.0.2 has a known
  denial-of-service bug (CVE-2026-142207).
- Every amount in a table has the same number of decimals.
- The ingest summary is named after its records file:
  `records.ingest-summary.json` for `records.jsonl`. With one name for a whole
  folder, the report could show the counts of another records file. v0.1.1 has
  this too.
- Every error of `ingest` has exit code 2. A run that keeps no record is now
  an error; in v0.1.1 it looked fine.
- A token count given as text must be plain digits.
- `metadata` that is not an object, and an `agent`, `project`, `task_id` or
  `session_id` in it that is not text, are rejected. v0.1.1 used another name
  without saying so.
- When `report` cannot read a line of a records file, its error gives an ingest
  command that writes a clean copy under an unused name.
- Amounts have at most 12 digits before the point, prices and caps at most 12
  decimals, and a token count is at most 1,000,000,000,000,000.
- A line with a key that stands twice in one object is rejected.
- Top-level fields of a `jsonl` line that the record format does not have are
  counted in the ingest output and summary.

### Fixed

- A very large token count could end a command in an internal error. v0.1.1 has
  this too.
- Records files that differ only in their ending, such as `records.json` and
  `records.jsonl`, shared side files, so a run could replace the counts of the
  other. v0.1.1 has this too.
- The rows of a table could add up to a cent less or more than its total. The
  demo in v0.1.1 did: 81.99 under a total of 82.00. They now add up.
- At ingest a record dated before its model's first price row was not counted
  as unpriced. v0.1.1 has this too.
- Writing the output over the input lost records. Ingest now refuses to write
  over its input or into the input folder. v0.1.1 has this too.
- One odd line could stop the run and leave part of a records file. The line is
  now rejected, and the files of ingest are written whole or not at all. v0.1.1
  has this too.
- A price given twice in one row was read as the last one, and an unknown key
  was ignored. Such a price file is now refused. v0.1.1 has this too.
- The total spend line did not say that rejected lines were left out of it. It
  now says incomplete. v0.1.1 has this too.
- The next command that the demo printed showed no spend. It now names the
  demo's price file, shows the demo's total and may take two lines. v0.1.1 has
  this too.
- A line break in an agent or model name could add lines to the report. v0.1.1
  has this too.
- The report wrote "their cost" for one record and "tasks" for one fully priced
  task. v0.1.1 has this too.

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
