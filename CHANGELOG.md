# Changelog

All notable changes are listed here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### Changed

- The tests on GitHub run on Linux. On a Mac they run before each release.
- The tests use the current versions of GitHub's checkout and Python steps.

## [0.3.0] - 2026-12-22

### Added

- `agentspend html` writes the report as one HTML page that opens offline and
  has no script.
- `agentspend demo` also writes that page and a file of caps.
- `python -m agentspend.bench` measures the time and memory of a large
  synthetic run.
- [docs/dashboard.md](docs/dashboard.md), on what the page shows.
- The large run of 1,000,000 records in [docs/checks.md](docs/checks.md).

### Changed

- The demo's data changed, so its figures differ from v0.2.0.
- The demo writes over no file that differs from its own. v0.2.0 did.
- `report` no longer keeps the records in memory.
- With only `--since` or only `--until`, a period with no records reads
  `from DATE on` or `up to DATE`.
- Reading a records file is faster.
- The tests on macOS run on Intel machines.
- A file that grows while it is read is read up to where it ended at the start.

### Fixed

- On Linux, two programs that recorded at the same moment could leave blank
  lines in the ledger, and a budget check at that moment could stop with an
  error. No record was lost and no check said yes because of it. v0.2.0's own
  test on Linux failed on this.
- A record that is added while a script replaces the ledger, and holds its lock,
  goes into the new file. Before, it could go into the old one and be lost.

## [0.2.0] - 2026-12-22

### Added

- A reader for one more maker's responses, named in the maker table.
- A call marked as batch, another service tier, fast mode or US region shows
  as unpriced.
- List prices for that maker, each row with its source and date.
- A price and a record field for one-hour cache writes.
- The report counts the records whose cache writes have no split and are
  priced at the five-minute price.
- A price by prompt length.
- Monthly budgets and `agentspend budget check`.
- A budget check says cannot decide when a missing price or a missing cache
  write split could change the answer.
- A ledger in Python that adds records to a records file and checks a budget
  over it.
- Pages in docs on budgets and input formats.
- The record format page covers the new fields and prices.
- [docs/checks.md](docs/checks.md), on how the costs were checked and what the
  checks do not show.

### Changed

- PyYAML 6.0.5 or newer is required, because 6.0.2 has a known
  denial-of-service bug (CVE-2026-142207).
- Every amount in a table has the same number of decimals.
- The ingest summary is named after its records file, as in
  `records.ingest-summary.json`. v0.1.1 used one name per folder, so a report
  could show the counts of another records file.
- Every error of `ingest` has exit code 2.
- An `ingest` run that keeps no record is now an error. In v0.1.1 it looked
  fine.
- A token count given as text must be plain digits.
- `metadata` that is not an object is rejected.
- An `agent`, `project`, `task_id` or `session_id` in `metadata` that is not
  text is rejected. v0.1.1 used another name without saying so.
- When `report` cannot read a line of a records file, its error gives an ingest
  command that writes a clean copy under an unused name.
- Amounts have at most 12 digits before the point.
- Prices and caps have at most 12 decimals.
- A token count is at most 1,000,000,000,000,000.
- A line with a key that stands twice in one object is rejected.
- Top-level fields of a `jsonl` line that the record format does not have are
  counted in the ingest output and summary.

### Fixed

All of these are in v0.1.1 too.

- A very large token count could end a command in an internal error.
- Records files that differ only in their ending, such as `records.json` and
  `records.jsonl`, shared side files, so one run could replace the counts of
  the other. Ingest now refuses that.
- The rows of a table could add up to a cent less or more than its total. The
  demo showed 81.99 under a total of 82.00. They now add up.
- At ingest a record dated before its model's first price row was not counted
  as unpriced.
- Writing the output over the input lost records. Ingest now refuses to write
  over its input or into the input folder.
- One odd line could stop the run. Such a line is now rejected.
- A stopped run could leave part of a records file. The files of ingest are now
  written whole or not at all.
- A price given twice in one row was read as the last one. Such a price file is
  now refused.
- An unknown key in a price row was ignored. Such a price file is now refused.
- The total spend line did not say that rejected lines were left out of it. It
  now says incomplete.
- The next command that the demo printed showed no spend. It now names the
  demo's price file and shows the demo's total.
- A line break in an agent or model name could add lines to the report.
- The report wrote "their cost" for one record and "tasks" for one fully priced
  task.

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
