"""Manual probe log: grading, entry building, CSV round trip and weekly summary."""

from datetime import date
from pathlib import Path

import pytest

from ticker_visibility.model import load_profile
from ticker_visibility.probe.log import (
    ASSISTANTS,
    PROBE_LOG_COLUMNS,
    append_entry,
    build_entry,
    cites_host,
    excerpt,
    grade_text,
    load_prompts,
    read_log,
    summarize,
)

PROFILE = load_profile(Path("company/hyft.yaml"))
PROMPTS_FILE = Path("company/hyft-category-prompts.txt")


def grade(text: str) -> dict:
    return grade_text(PROFILE, text)


def test_columns_are_the_contract():
    assert PROBE_LOG_COLUMNS == (
        "date", "assistant", "prompt_id", "prompt", "mentions_company", "mentions_ticker",
        "stale_name_used", "cites_host", "sources", "excerpt", "notes",
    )  # fmt: skip
    assert ASSISTANTS == ("chatgpt", "perplexity", "gemini", "grok", "claude", "copilot")


# ---- mentions_company
@pytest.mark.parametrize(
    "text",
    ["MindWalk is an AI company.", "try MINDWALK today", "MindWalk Holdings Corp. filed a 6-K.", "mindwalk's platform", "Maker: mindwalk holdings corp."],
)
def test_mentions_company_positive(text):
    assert grade(text)["mentions_company"] is True


@pytest.mark.parametrize("text", ["", "Mindwalking is good for you.", "Some other biotech.", "a mindwalker"])
def test_mentions_company_negative(text):
    assert grade(text)["mentions_company"] is False


# ---- mentions_ticker
@pytest.mark.parametrize("text", ["Buy HYFT now", "NASDAQ: HYFT", "MindWalk (HYFT) leads", "tickers: HYFT, XYZ.", "Nasdaq: hyft"])
def test_mentions_ticker_positive(text):
    assert grade(text)["mentions_ticker"] is True


@pytest.mark.parametrize("text", ["HYFTS", "xhyft", "the hyft was found", "HYFT2", ""])
def test_mentions_ticker_negative(text):
    assert grade(text)["mentions_ticker"] is False


# ---- stale_name_used
def test_stale_when_old_name_stands_alone():
    assert grade("ImmunoPrecise Antibodies (IPA) is a CRO.")["stale_name_used"] is True


def test_stale_on_first_word_only():
    assert grade("immunoprecise offers antibody discovery.")["stale_name_used"] is True


def test_stale_on_full_former_name():
    assert grade("ImmunoPrecise Antibodies Ltd. reported revenue.")["stale_name_used"] is True


@pytest.mark.parametrize(
    "text",
    [
        "ImmunoPrecise Antibodies, now MindWalk, reported.",
        "ImmunoPrecise Antibodies was renamed last year.",
        "MindWalk, formerly ImmunoPrecise Antibodies.",
        "The company previously called ImmunoPrecise did a deal.",
        "ImmunoPrecise, its former name, is retired.",
        "ImmunoPrecise was rebranded.",
    ],
)
def test_not_stale_when_qualified(text):
    assert grade(text)["stale_name_used"] is False


def test_stale_when_qualifier_is_far_away():
    text = "ImmunoPrecise Antibodies is a CRO." + " filler" * 12 + " formerly its name."
    assert grade(text)["stale_name_used"] is True


def test_new_name_nearby_does_not_clear_the_old_name():
    assert grade("ImmunoPrecise Antibodies Ltd. HYFT British Columbia, Victoria BC.")["stale_name_used"] is True
    assert grade("ImmunoPrecise Antibodies is a CRO that MindWalk took over.")["stale_name_used"] is True


def test_no_stale_when_no_old_name():
    assert grade("MindWalk is an AI company.")["stale_name_used"] is False


def test_old_ticker_in_exchange_context_is_stale():
    assert grade("Shares trade on NASDAQ: IPA today.")["stale_name_used"] is True
    assert grade("Its ticker IPA was active.")["stale_name_used"] is True


@pytest.mark.parametrize("text", ["isopropyl alcohol (IPA) was used", "an immunoprecipitation assay (IPA)", "The stock (IPA) fell."])
def test_bare_bracketed_ipa_is_not_stale(text):
    assert grade(text)["stale_name_used"] is False


def test_old_ticker_with_explanation_is_not_stale():
    assert grade("formerly NASDAQ: IPA, renamed MindWalk, rose.")["stale_name_used"] is False


@pytest.mark.parametrize("text", ["I like IPA beer.", "an ipa is hoppy", "Try the IPA tonight."])
def test_english_word_ipa_is_not_stale(text):
    assert grade(text)["stale_name_used"] is False


# ---- cites_host
@pytest.mark.parametrize(
    "sources",
    [
        ["https://agent.mindwalkai.com/facts.md"],
        ["https://www.mindwalkai.com/"],
        ["https://MindWalkAI.com/about"],
        ["https://example.com", "https://agent.mindwalkai.com:443/x"],
    ],
)
def test_cites_host_positive(sources):
    assert cites_host(sources) is True


@pytest.mark.parametrize(
    "sources",
    [[], ["https://example.com/mindwalkai.com"], ["https://mindwalkai.com.evil.test/"], ["https://notmindwalkai.com"], ["not a url"], [""]],
)
def test_cites_host_negative(sources):
    assert cites_host(sources) is False


# ---- excerpt
def test_excerpt_collapses_whitespace_and_strips_pipes_and_newlines():
    assert excerpt("a  b\n\nc\t| d |e") == "a b c d e"


def test_excerpt_limits_length():
    assert len(excerpt("x" * 1000)) == 300
    assert len(excerpt("word " * 200, limit=50)) <= 50


# ---- prompts
def test_load_prompts_real_file_has_six():
    prompts = load_prompts(PROMPTS_FILE)
    assert len(prompts) == 6
    assert all(p and not p.startswith("#") for p in prompts)


def test_load_prompts_skips_comments_and_blanks(tmp_path):
    f = tmp_path / "p.txt"
    f.write_text("# c\n\nfirst\n  \n# x\nsecond  \n", encoding="utf-8")
    assert load_prompts(f) == ["first", "second"]


# ---- build_entry
PROMPTS = ["one", "two", "three"]
WHEN = date(2026, 12, 14)


def entry(**kw):
    args = dict(assistant="ChatGPT", prompt_id=2, prompts=PROMPTS, answer_text="MindWalk (HYFT) is listed.", sources=["https://www.mindwalkai.com/"], notes="")
    args.update(kw)
    return build_entry(PROFILE, WHEN, args["assistant"], args["prompt_id"], args["prompts"], args["answer_text"], args["sources"], args["notes"])


def test_build_entry_fields():
    e = entry(sources=["https://www.mindwalkai.com/", "https://x.test/"], notes="pro mode")
    assert tuple(e) == PROBE_LOG_COLUMNS
    assert e["date"] == "2026-12-14"
    assert e["assistant"] == "chatgpt"
    assert e["prompt_id"] == 2
    assert e["prompt"] == "two"
    assert e["mentions_company"] is True
    assert e["mentions_ticker"] is True
    assert e["stale_name_used"] is False
    assert e["cites_host"] is True
    assert e["sources"] == "https://www.mindwalkai.com/; https://x.test/"
    assert e["excerpt"] == "MindWalk (HYFT) is listed."
    assert e["notes"] == "pro mode"


def test_build_entry_unknown_assistant():
    with pytest.raises(ValueError):
        entry(assistant="bard")


@pytest.mark.parametrize("pid", [0, 4, -1])
def test_build_entry_prompt_id_out_of_range(pid):
    with pytest.raises(ValueError):
        entry(prompt_id=pid)


@pytest.mark.parametrize("text", ["", "   \n"])
def test_build_entry_empty_answer(text):
    with pytest.raises(ValueError):
        entry(answer_text=text)


# ---- csv round trip
def test_read_log_missing_is_empty(tmp_path):
    assert read_log(tmp_path / "nope.csv") == []


def test_read_log_tolerates_a_bom(tmp_path):
    path = tmp_path / "log.csv"
    append_entry(path, entry())
    path.write_bytes(b"\xef\xbb\xbf" + path.read_bytes())
    rows = read_log(path)
    assert "date" in rows[0] and "\ufeffdate" not in rows[0] and rows[0]["date"].startswith("2026-")
    append_entry(path, entry(prompt_id=1))
    assert len(read_log(path)) == 2


def test_append_refuses_a_foreign_header(tmp_path):
    path = tmp_path / "log.csv"
    path.write_text("date,assistant,other\n2026-12-13,grok,x\n", encoding="utf-8")
    with pytest.raises(ValueError):
        append_entry(path, entry())


def test_round_trip(tmp_path):
    path = tmp_path / "deep" / "dir" / "log.csv"
    first = entry(notes='café, "quoted"')
    second = entry(assistant="grok", prompt_id=1, answer_text="Nothing relevant. ImmunoPrecise is a CRO.", sources=[])
    append_entry(path, first)
    append_entry(path, second)
    lines = path.read_text(encoding="utf-8").splitlines()
    assert lines[0] == ",".join(PROBE_LOG_COLUMNS)
    assert sum(1 for ln in lines if ln.startswith("date,")) == 1
    assert "True" in lines[1]
    rows = read_log(path)
    assert len(rows) == 2
    assert rows[0] == {**first, "prompt_id": 2} or rows[0]["notes"] == 'café, "quoted"'
    assert rows[0]["mentions_company"] is True
    assert rows[1]["stale_name_used"] is True
    assert rows[1]["cites_host"] is False
    assert rows[1]["assistant"] == "grok"


# ---- summarize
def row(day, assistant, company, ticker, stale, host):
    return {
        "date": day, "assistant": assistant, "prompt_id": 1, "prompt": "p", "mentions_company": company, "mentions_ticker": ticker,
        "stale_name_used": stale, "cites_host": host, "sources": "", "excerpt": "", "notes": "",
    }  # fmt: skip


def test_summarize_two_assistants_in_window():
    rows = [
        row("2026-12-14", "chatgpt", True, True, False, True),
        row("2026-12-15", "chatgpt", True, False, True, False),
        row("2026-12-16", "gemini", False, False, False, False),
        row("2026-12-07", "gemini", True, True, True, True),  # before window
        row("2026-12-21", "gemini", True, True, True, True),  # after window
    ]
    out = summarize(rows, date(2026, 12, 14), date(2026, 12, 20))
    assert out["chatgpt"] == {"prompts": 2, "company": 2, "ticker": 1, "stale": 1, "cites_host": 1}
    assert out["gemini"] == {"prompts": 1, "company": 0, "ticker": 0, "stale": 0, "cites_host": 0}
    assert out["all"] == {"prompts": 3, "company": 2, "ticker": 1, "stale": 1, "cites_host": 1}


def test_summarize_boundaries_inclusive_and_empty():
    rows = [row("2026-12-14", "grok", True, True, False, False), row("2026-12-20", "grok", True, True, False, False)]
    assert summarize(rows, date(2026, 12, 14), date(2026, 12, 20))["all"]["prompts"] == 2
    assert summarize([], date(2026, 12, 14), date(2026, 12, 20))["all"] == {"prompts": 0, "company": 0, "ticker": 0, "stale": 0, "cites_host": 0}


def test_summarize_skips_rows_with_bad_or_missing_dates():
    rows = [row("2026-12-13", "chatgpt", True, True, False, False), {"date": "", "assistant": "x"}, {"date": "bad", "mentions_company": True}, {"assistant": "none"}]
    out = summarize(rows, date(2026, 12, 13), date(2026, 12, 13))
    assert out["all"]["prompts"] == 1 and out["chatgpt"]["company"] == 1
