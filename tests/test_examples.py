"""The recorded usage sample reads cleanly through the generic format."""

from pathlib import Path

from agentspend.ingest import ingest, read_records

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
