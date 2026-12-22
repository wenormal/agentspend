"""The recorded usage sample reads cleanly through the generic format."""

from decimal import Decimal
from pathlib import Path

from agentspend import report
from agentspend.ingest import ingest, read_records
from agentspend.price import default_prices_path, load_prices

SAMPLE = Path(__file__).resolve().parent.parent / "examples" / "recorded-usage-2026-12-20.jsonl"


def test_recorded_sample_ingests_with_the_right_counts(tmp_path):
    out = tmp_path / "out" / "records.jsonl"
    result = ingest(SAMPLE, "jsonl", out)
    assert result.records_written == 12
    assert result.rejected == 0
    assert result.duplicates_dropped == 0
    assert result.missing_call_id == 0
    assert not (out.parent / "records.rejects.jsonl").exists()


def test_recorded_sample_token_totals(tmp_path):
    out = tmp_path / "records.jsonl"
    ingest(SAMPLE, "jsonl", out)
    recs = list(read_records(out, "jsonl"))
    assert len(recs) == 12
    assert sum(r.input_tokens for r in recs) == 24
    assert sum(r.output_tokens for r in recs) == 9182
    assert sum(r.cache_read_tokens for r in recs) == 3738733
    assert sum(r.cache_write_tokens for r in recs) == 83202


def test_recorded_sample_priced_from_the_packaged_file(tmp_path):
    out = tmp_path / "records.jsonl"
    ingest(SAMPLE, "jsonl", out)
    table = load_prices(default_prices_path())
    s = report.summarize(read_records(out), "model", prices=table)
    # one model, one row: 24*4 + 9182*20 + 3738733*0.20 + 83202*5
    # = 96 + 183640 + 747746.6 + 416010 = 1347492.6 per million
    assert s.total == Decimal("1.3474926")
    assert s.priced_records == 12 and s.unpriced == {}
    assert s.cache_writes_unsplit == 12
