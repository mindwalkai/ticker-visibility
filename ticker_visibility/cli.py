"""tv: audit, probe, render and serve a ticker's machine-facing presence."""

from __future__ import annotations

import logging
from pathlib import Path

import typer
from rich.console import Console
from rich.table import Table

from ticker_visibility.audit import consolidate, evaluate_gates, overall_score
from ticker_visibility.audit.report import render_report
from ticker_visibility.audit.sources import fetch_all
from ticker_visibility.model import gated_companion, load_profile
from ticker_visibility.render import render_all

app = typer.Typer(help="Make a ticker legible to AI trading bots, signal platforms and assistants.", no_args_is_help=True)
console = Console()

DEFAULT_PROFILE = Path("company/hyft.yaml")
DEFAULT_OUT = Path("out")


@app.callback()
def _setup(verbose: bool = typer.Option(False, "--verbose", "-v")) -> None:
    logging.basicConfig(level=logging.INFO if verbose else logging.WARNING, format="%(levelname)s %(name)s: %(message)s")


@app.command()
def audit(
    profile: Path = typer.Option(DEFAULT_PROFILE, help="Canonical profile YAML"),
    out: Path = typer.Option(DEFAULT_OUT, help="Output directory"),
) -> None:
    """Fetch every public surface, score the hard gates, write a scorecard."""
    p = load_profile(profile)
    console.print(f"Auditing [bold]{p.ticker}[/bold] across EDGAR, Nasdaq, StockAnalysis, Yahoo, Alpaca...")
    records = fetch_all(p.ticker, p.listing.cik)
    obs = consolidate(p.ticker, records, options_listed=p.listing.options_listed)
    results = evaluate_gates(obs)
    table = Table(title=f"{p.ticker} gates, score {overall_score(results)}/100")
    for col in ("Gate", "Status", "Observed", "Threshold"):
        table.add_column(col)
    colors = {"pass": "green", "fail": "red", "warn": "yellow", "unknown": "grey50"}
    for r in results:
        table.add_row(r.gate, f"[{colors[r.status]}]{r.status}[/]", r.observed, r.threshold)
    console.print(table)
    out.mkdir(parents=True, exist_ok=True)
    report_path = out / f"{p.ticker}-scorecard.md"
    report_path.write_text(render_report(obs, results), encoding="utf-8")
    console.print(f"Scorecard written to {report_path}")


@app.command()
def render(
    profile: Path = typer.Option(DEFAULT_PROFILE),
    base_url: str = typer.Option("https://ir.example.com", help="Where the surfaces will be hosted"),
    out: Path = typer.Option(DEFAULT_OUT / "site"),
    agents: bool = typer.Option(
        True, "--agents/--no-agents", help="Include the MCP and A2A discovery files and links to them"
    ),
    agent_base_url: str = typer.Option(
        None, help="Where the MCP server and /.well-known/ files live when that is not base-url (a separate agent host)"
    ),
    gated: bool = typer.Option(
        None, "--gated/--released", help="Leave out share structure, registrations and corrections (default: follow the PRE_Q2_GATE environment variable, gated unless it is 0)"
    ),
) -> None:
    """Write facts.json, facts.md, llms.txt, JSON-LD, agent card, ARD and AI catalog files."""
    from ticker_visibility.server.mcp_server import gated_profile, is_gated

    for name, value in (("base-url", base_url), ("agent-base-url", agent_base_url)):
        if value is not None and not value.startswith(("http://", "https://")):
            raise typer.BadParameter(f"{name} must start with http:// or https://")
    p = load_profile(profile)
    if is_gated() if gated is None else gated:
        p = gated_profile(p)
        console.print("[yellow]Pre-Q2 gate on:[/] share structure, registrations and corrections left out (pass --released to include them)")
    elif p.capital_structure is None:
        console.print(
            f"[yellow]No gated companion:[/] {gated_companion(profile).name} is not next to the profile, "
            "so share structure, registrations and corrections are not in this output"
        )
    for path, body in render_all(p, base_url, agents=agents, agent_base_url=agent_base_url).items():
        target = out / path.lstrip("/")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(body, encoding="utf-8")
        console.print(f"wrote {target}")
    if p.needs_confirmation:
        console.print(f"[yellow]Fields still needing issuer confirmation:[/] {', '.join(p.needs_confirmation)}")


@app.command()
def probe(
    profile: Path = typer.Option(DEFAULT_PROFILE),
    out: Path = typer.Option(DEFAULT_OUT),
    prompt: list[str] = typer.Option(None, "--prompt", "-p", help="Custom prompt (repeatable). Replaces the default set."),
    prompts_file: Path = typer.Option(None, help="Text file with one prompt per line. Replaces the default set."),
    label: str = typer.Option("probe", help="Suffix for the report file name"),
    scan_sources: bool = typer.Option(False, help="Fetch every cited page and classify how it names the company"),
    old_ticker: list[str] = typer.Option(None, help="Former ticker symbols to look for when scanning sources (repeatable)"),
) -> None:
    """Ask Claude (with web search) what a retail trader would ask, grade the answers against the profile."""
    from ticker_visibility.probe import run_probe
    from ticker_visibility.probe.assistant import render_probe_report
    from ticker_visibility.probe.sources import render_sources_report
    from ticker_visibility.probe.sources import scan_sources as run_scan

    p = load_profile(profile)
    prompts = list(prompt or [])
    if prompts_file:
        prompts += [line.strip() for line in prompts_file.read_text(encoding="utf-8").splitlines() if line.strip() and not line.startswith("#")]
    console.print(f"Probing assistants about [bold]{p.ticker}[/bold] with {len(prompts) or 'the default'} prompts...")
    results = run_probe(p, prompts=prompts or None, request_sources=scan_sources)
    for r in results:
        if r.error or r.grade is None:
            console.print(f"[red]{r.assistant}[/]: {r.prompt[:60]}... {r.error or 'no grade'}")
        else:
            acc = f"{r.accuracy:.0%}" if r.accuracy is not None else "n/a"
            g = r.grade
            console.print(
                f"[green]{r.assistant}[/]: {r.prompt[:60]}... company={g.mentions_company} ticker={g.mentions_ticker} "
                f"stale={g.stale_name_used} accuracy={acc}{' truncated' if r.truncated else ''}"
            )
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"{p.ticker}-{label}.md"
    path.write_text(render_probe_report(p, results), encoding="utf-8")
    console.print(f"Probe report written to {path}")
    if scan_sources:
        from ticker_visibility.probe.sources import save_inputs

        total = len({s.url for r in results for s in r.sources})
        cited = len({s.url for r in results for s in r.sources if s.cited})
        console.print(f"Scanning {total} unique pages ({cited} listed as sources by the assistant)...")
        used_prompts = prompts or [r.prompt for r in results]
        statuses, inputs = run_scan(p, results, list(old_ticker or []), prompts=used_prompts)
        spath = out / f"{p.ticker}-{label}-sources.md"
        spath.write_text(render_sources_report(p, statuses, used_prompts), encoding="utf-8")
        save_inputs(inputs, out / f"{p.ticker}-{label}-sources.json")
        _print_tally(statuses)
        console.print(f"Source report written to {spath}; URL list saved alongside as JSON for rescans")


def _print_tally(statuses) -> None:
    tally = {k: sum(1 for s in statuses if s.status == k) for k in ("stale", "bridged", "current", "neither", "unreachable")}
    console.print(f"Source scan: {tally}")


@app.command()
def rescan(
    report: Path = typer.Argument(..., help="A *-sources.json sidecar, or an older *-sources.md report"),
    profile: Path = typer.Option(DEFAULT_PROFILE),
    old_ticker: list[str] = typer.Option(None, help="Former ticker symbols (repeatable); defaults to the ones saved in the JSON"),
    out: Path = typer.Option(DEFAULT_OUT),
    label: str = typer.Option("rescan", help="Suffix for the new report file name"),
) -> None:
    """Re-fetch and re-classify a saved URL list. No API calls."""
    from ticker_visibility.probe.sources import ScanInput, load_inputs, render_sources_report, save_inputs, scan_inputs

    p = load_profile(profile)
    inputs = load_inputs(report)
    if old_ticker:
        inputs = ScanInput(inputs.ticker, inputs.prompts, list(old_ticker), inputs.sources)
    console.print(f"Rescanning {len(inputs.sources)} pages for [bold]{p.ticker}[/bold] (old tickers: {', '.join(inputs.old_tickers) or 'none'})...")
    statuses = scan_inputs(p, inputs)
    out.mkdir(parents=True, exist_ok=True)
    spath = out / f"{p.ticker}-{label}-sources.md"
    spath.write_text(render_sources_report(p, statuses, inputs.prompts), encoding="utf-8")
    save_inputs(inputs, out / f"{p.ticker}-{label}-sources.json")
    _print_tally(statuses)
    console.print(f"Report written to {spath}")


@app.command()
def serve(
    profile: Path = typer.Option(DEFAULT_PROFILE, envvar="TV_PROFILE"),
    base_url: str = typer.Option("http://127.0.0.1:8000", envvar="TV_BASE_URL", help="Public URL of this server; written into every link it serves"),
    transport: str = typer.Option("streamable-http", help="streamable-http or stdio"),
    host: str = typer.Option("127.0.0.1", envvar="TV_HOST", help="Bind address. Use 0.0.0.0 inside a container; the platform's proxy terminates TLS"),
    port: int = typer.Option(8000, envvar="PORT", help="Listen port; hosting platforms usually set PORT"),
    stateless: bool = typer.Option(
        True, "--stateless/--sessions", help="Stateless streamable HTTP: no session table, safe behind load balancers and for bot traffic"
    ),
) -> None:
    """Run the investor-facts MCP server, with the discovery files and facts under the same host."""
    import uvicorn

    from ticker_visibility.server import build_server, http_app

    # The per-request "mcp method=... client=... ua=..." lines are INFO; keep them on whatever the global level.
    logging.getLogger("ticker_visibility.server").setLevel(logging.INFO)
    server = build_server(profile, base_url, warm=True)
    if transport == "stdio":
        server.run(transport="stdio")
    else:
        # Built here rather than through server.run so the GET guard wraps the transport (see http_app).
        uvicorn.run(http_app(server, host=host, stateless=stateless), host=host, port=port)


@app.command()
def metrics(
    profile: Path = typer.Option(DEFAULT_PROFILE, envvar="TV_PROFILE"),
    metrics_url: str = typer.Option("https://agent.mindwalkai.com/metrics.json", envvar="TV_METRICS_URL", help="The server's counters endpoint"),
    probe_report: Path = typer.Option(None, help="Latest category probe report; default out/<TICKER>-category.md. Its Summary table feeds the probe columns"),
    out: Path = typer.Option(None, help="CSV that gets one row per run; default out/metrics/<TICKER>-daily.csv"),
) -> None:
    """Append today's row to the daily metrics log: server calls, assistant visibility, price and volume."""
    from datetime import UTC, datetime

    from ticker_visibility.metrics import append_row, build_row, fetch_market, fetch_metrics, parse_probe_summary, read_last_row

    p = load_profile(profile)
    probe_report = probe_report or DEFAULT_OUT / f"{p.ticker}-category.md"
    out = out or DEFAULT_OUT / "metrics" / f"{p.ticker}-daily.csv"
    report = probe_report.read_text(encoding="utf-8") if probe_report.exists() else None
    row = build_row(datetime.now(UTC).date(), fetch_metrics(metrics_url), fetch_market(p.ticker), parse_probe_summary(report), read_last_row(out))
    append_row(out, row)
    summary = f"requests today {row['mcp_requests_today']}, tool calls today {row['mcp_tool_calls_today']}, price {row['price']}, volume {row['day_volume']}"
    console.print(f"wrote {out}: {summary}" + (f" ({row['notes']})" if row["notes"] else ""))


@app.command()
def tape(
    profile: Path = typer.Option(DEFAULT_PROFILE, envvar="TV_PROFILE"),
    daily_out: Path = typer.Option(None, help="Daily off-exchange volume from FINRA Reg SHO files; default out/metrics/<TICKER>-tape-daily.csv"),
    weekly_out: Path = typer.Option(None, help="Weekly ATS and non-ATS split from FINRA OTC transparency; default out/metrics/<TICKER>-offexchange-weekly.csv"),
    today: str = typer.Option(None, help="Override the run date (YYYY-MM-DD), mainly for tests"),
    lookback_days: int = typer.Option(10, help="Days to backfill when the daily file is new"),
) -> None:
    """Append the off-exchange tape rows FINRA has published since the last run: daily TRF volume, weekly ATS split."""
    from datetime import UTC, date, datetime

    from ticker_visibility.tape import update_daily, update_weekly

    p = load_profile(profile)
    daily_out = daily_out or DEFAULT_OUT / "metrics" / f"{p.ticker}-tape-daily.csv"
    weekly_out = weekly_out or DEFAULT_OUT / "metrics" / f"{p.ticker}-offexchange-weekly.csv"
    run_date = date.fromisoformat(today) if today else datetime.now(UTC).date()
    daily = update_daily(p.ticker, daily_out, run_date, lookback_days)
    weekly = update_weekly(p.ticker, weekly_out, run_date)
    console.print(f"daily rows added: {len(daily)}" + (f" (latest {daily[-1]['date']}: off-exchange {daily[-1]['offexchange_volume']} of {daily[-1]['consolidated_volume']})" if daily else ""))
    console.print(f"weekly rows added: {len(weekly)}" + (f" (latest week {weekly[-1]['week_start']}: ATS {weekly[-1]['ats_shares']}, other OTC {weekly[-1]['otc_nonats_shares']})" if weekly else ""))


if __name__ == "__main__":
    app()


@app.command()
def preflight(
    profile: Path = typer.Option(DEFAULT_PROFILE),
    quarter_end: str = typer.Option(None, help="Quarter end as YYYY-MM-DD; default is the latest fiscal quarter end on or before today"),
    out: Path = typer.Option(None, help="Also write the report here"),
) -> None:
    """Results-day check: is the quarter's 6-K on EDGAR, what does it report, which profile fields still describe the old quarter."""
    from datetime import date

    from ticker_visibility.preflight import latest_quarter_end, run

    p = load_profile(profile)
    end = date.fromisoformat(quarter_end) if quarter_end else latest_quarter_end(date.today(), p.reporting.fiscal_year_end)
    report = run(p, profile, end)
    console.print(report, markup=False, highlight=False)
    if out:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(report, encoding="utf-8")
        console.print(f"written to {out}")


@app.command()
def digest(
    profile: Path = typer.Option(DEFAULT_PROFILE, envvar="TV_PROFILE"),
    metrics_dir: Path = typer.Option(None, help="Folder holding the daily, tape, off-exchange and probe logs; default out/metrics"),
    out: Path = typer.Option(None, help="Markdown digest to write; default out/metrics/<TICKER>-weekly-<week-ending>.md"),
    week_ending: str = typer.Option(None, help="Last day of the week to report (YYYY-MM-DD); default yesterday"),
    metrics_url: str = typer.Option("https://agent.mindwalkai.com/metrics.json", envvar="TV_METRICS_URL", help="The server's counters endpoint"),
    offline: bool = typer.Option(False, help="Build the digest from the local logs only; no network calls"),
    ga4_key_file: Path = typer.Option(None, envvar="TV_GA4_KEY_FILE", help="Service account JSON key with Viewer access to the GA4 property; never printed"),
    ga4_property: str = typer.Option(None, envvar="TV_GA4_PROPERTY", help="Numeric GA4 property id of the investor site"),
) -> None:
    """Write the weekly digest: server traffic, assistants, distribution counters, the investor site, the tape, week over week."""
    from datetime import UTC, date, datetime, timedelta

    from ticker_visibility.digest import write_digest

    p = load_profile(profile)
    metrics_dir = metrics_dir or DEFAULT_OUT / "metrics"
    end = date.fromisoformat(week_ending) if week_ending else datetime.now(UTC).date() - timedelta(days=1)
    out = out or metrics_dir / f"{p.ticker}-weekly-{end.isoformat()}.md"
    path, summary = write_digest(p, metrics_dir, out, end, metrics_url=metrics_url, offline=offline, ga4_key_file=ga4_key_file, ga4_property=ga4_property)
    console.print(f"wrote {path}: {summary}", markup=False, highlight=False)


@app.command(name="probe-log")
def probe_log(
    assistant: str = typer.Argument(help="Which assistant answered: chatgpt, perplexity, gemini, grok, claude, copilot"),
    prompt_id: int = typer.Argument(help="1-based line number of the prompt in the prompts file"),
    answer_file: Path = typer.Argument(help="Text file holding the assistant's full answer as shown"),
    profile: Path = typer.Option(DEFAULT_PROFILE, envvar="TV_PROFILE"),
    prompts_file: Path = typer.Option(Path("company/hyft-category-prompts.txt"), help="The prompt set; one per line, # comments ignored"),
    source: list[str] = typer.Option(None, "--source", "-s", help="A URL the assistant listed as a source (repeatable)"),
    out: Path = typer.Option(None, help="CSV log; default out/metrics/<TICKER>-probe-log.csv"),
    run_date: str = typer.Option(None, help="Override the run date (YYYY-MM-DD)"),
    notes: str = typer.Option("", help="Free text, e.g. the assistant's mode or model"),
) -> None:
    """Record one assistant answer from a manual probe run and grade it: company named, ticker given, stale name used, our host cited."""
    from datetime import UTC, date, datetime

    from ticker_visibility.probe.log import append_entry, build_entry, load_prompts

    p = load_profile(profile)
    out = out or DEFAULT_OUT / "metrics" / f"{p.ticker}-probe-log.csv"
    prompts = load_prompts(prompts_file)
    when = date.fromisoformat(run_date) if run_date else datetime.now(UTC).date()
    entry = build_entry(p, when, assistant, prompt_id, prompts, answer_file.read_text(encoding="utf-8"), list(source or []), notes)
    append_entry(out, entry)
    console.print(
        f"logged {entry['assistant']} prompt {entry['prompt_id']}: company={entry['mentions_company']} ticker={entry['mentions_ticker']} "
        f"stale={entry['stale_name_used']} cites_host={entry['cites_host']} -> {out}",
        markup=False,
    )
