"""Off-exchange tape log from FINRA's public datasets: daily TRF volume and the weekly ATS / non-ATS split."""

import csv
from datetime import date
from pathlib import Path

from ticker_visibility.tape import (
    DAILY_TAPE_COLUMNS,
    WEEKLY_COLUMNS,
    build_daily_row,
    build_weekly_row,
    missing_trading_days,
    missing_weeks,
    summarize_regsho,
    summarize_weekly,
)

REGSHO = [
    {"reportingFacilityCode": "NCTRF", "totalParQuantity": 108, "shortParQuantity": 1, "shortExemptParQuantity": 0},
    {"reportingFacilityCode": "NQTRF", "totalParQuantity": 116500.707877, "shortParQuantity": 71844, "shortExemptParQuantity": 0},
    {"reportingFacilityCode": "NYTRF", "totalParQuantity": 1465, "shortParQuantity": 684, "shortExemptParQuantity": 0},
]
WEEKLY = [
    {"summaryTypeCode": "ATS_W_SMBL", "totalWeeklyShareQuantity": 47957, "totalWeeklyTradeCount": 321, "marketParticipantName": None, "MPID": None},
    {"summaryTypeCode": "OTC_W_SMBL", "totalWeeklyShareQuantity": 337839.127859, "totalWeeklyTradeCount": 735, "marketParticipantName": None, "MPID": None},
    {"summaryTypeCode": "OTC_W_SMBL_FIRM", "totalWeeklyShareQuantity": 337839.127859, "totalWeeklyTradeCount": 735, "marketParticipantName": "De Minimis Firms", "MPID": None},
    {"summaryTypeCode": "ATS_W_SMBL_FIRM", "totalWeeklyShareQuantity": 9513, "totalWeeklyTradeCount": 105, "marketParticipantName": "INCR INTELLIGENT CROSS LLC", "MPID": "INCR"},
    {"summaryTypeCode": "ATS_W_SMBL_FIRM", "totalWeeklyShareQuantity": 7581, "totalWeeklyTradeCount": 14, "marketParticipantName": "IATS IBKR ATS", "MPID": "IATS"},
    {"summaryTypeCode": "ATS_W_SMBL_FIRM", "totalWeeklyShareQuantity": 6144, "totalWeeklyTradeCount": 46, "marketParticipantName": "SGMT SIGMA X2", "MPID": "SGMT"},
]


def test_summarize_regsho_sums_facilities_and_rounds():
    s = summarize_regsho(REGSHO)
    assert s == {"offexchange_volume": 118074, "short_volume": 72529, "short_exempt_volume": 0, "facilities": "NCTRF:108; NQTRF:116501; NYTRF:1465"}


def test_summarize_weekly_splits_ats_from_other_otc_and_ranks_venues():
    s = summarize_weekly(WEEKLY)
    assert s["ats_shares"] == 47957 and s["ats_trades"] == 321
    assert s["otc_nonats_shares"] == 337839 and s["otc_nonats_trades"] == 735
    assert s["top_ats_venues"] == "INCR:9513; IATS:7581; SGMT:6144"
    assert s["top_otc_firms"] == "De Minimis Firms:337839"


def test_build_daily_row_computes_offexchange_share():
    row = build_daily_row(date(2026, 12, 2), summarize_regsho(REGSHO), {"close": 0.76, "volume": 179100})
    assert row["date"] == "2026-12-02" and row["consolidated_volume"] == 179100 and row["offexchange_volume"] == 118074
    assert row["offexchange_share"] == round(118074 / 179100, 3)
    assert row["short_share_of_offexchange"] == round(72529 / 118074, 3)
    assert set(row) == set(DAILY_TAPE_COLUMNS)


def test_build_daily_row_without_consolidated_volume_leaves_share_blank():
    row = build_daily_row(date(2026, 12, 2), summarize_regsho(REGSHO), None)
    assert row["consolidated_volume"] == "" and row["offexchange_share"] == "" and row["offexchange_volume"] == 118074
    assert "consolidated volume unavailable" in row["notes"]


def test_build_weekly_row_adds_shares_of_consolidated_week():
    row = build_weekly_row(date(2026, 10, 26), summarize_weekly(WEEKLY), 1_200_000)
    assert row["week_start"] == "2026-10-26" and row["consolidated_volume"] == 1200000
    assert row["offexchange_share"] == round((47957 + 337839) / 1200000, 3)
    assert row["ats_share_of_offexchange"] == round(47957 / (47957 + 337839), 3)
    assert set(row) == set(WEEKLY_COLUMNS)


def test_missing_trading_days_skips_weekends_and_already_logged_days():
    days = missing_trading_days(last_logged=date(2026, 11, 27), through=date(2026, 12, 2))
    assert days == [date(2026, 11, 30), date(2026, 12, 1), date(2026, 12, 2)]
    assert missing_trading_days(last_logged=None, through=date(2026, 12, 2), lookback_days=3) == [date(2026, 11, 30), date(2026, 12, 1), date(2026, 12, 2)]


def test_missing_weeks_lists_mondays_after_last_logged():
    weeks = missing_weeks(last_logged=date(2026, 10, 19), today=date(2026, 12, 3))
    assert weeks[0] == date(2026, 10, 26) and weeks[-1] == date(2026, 11, 23) and all(w.weekday() == 0 for w in weeks)


def test_tape_command_writes_both_csvs(monkeypatch, tmp_path: Path):
    from typer.testing import CliRunner

    from ticker_visibility import cli, tape

    monkeypatch.setattr(tape, "fetch_regsho", lambda ticker, day: REGSHO if day >= date(2026, 12, 1) else [])
    monkeypatch.setattr(tape, "fetch_weekly", lambda ticker, week: WEEKLY if week == date(2026, 10, 26) else [])
    monkeypatch.setattr(tape, "fetch_daily_bars", lambda ticker, start, end: {date(2026, 12, 1): {"close": 0.76, "volume": 337300}, date(2026, 12, 2): {"close": 0.76, "volume": 179100}})
    daily = tmp_path / "tape.csv"
    weekly = tmp_path / "weekly.csv"
    result = CliRunner().invoke(cli.app, ["tape", "--daily-out", str(daily), "--weekly-out", str(weekly), "--today", "2026-12-03", "--lookback-days", "3"])
    assert result.exit_code == 0, result.output
    with daily.open(newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    assert [r["date"] for r in rows] == ["2026-12-01", "2026-12-02"]
    assert rows[1]["offexchange_volume"] == "118074" and rows[1]["offexchange_share"] == str(round(118074 / 179100, 3))
    with weekly.open(newline="", encoding="utf-8") as f:
        wrows = list(csv.DictReader(f))
    assert [r["week_start"] for r in wrows] == ["2026-10-26"]
    assert wrows[0]["ats_shares"] == "47957" and wrows[0]["top_ats_venues"].startswith("INCR:9513")
    # second run adds nothing new
    result = CliRunner().invoke(cli.app, ["tape", "--daily-out", str(daily), "--weekly-out", str(weekly), "--today", "2026-12-03", "--lookback-days", "3"])
    assert result.exit_code == 0, result.output
    with daily.open(newline="", encoding="utf-8") as f:
        assert len(list(csv.DictReader(f))) == 2
