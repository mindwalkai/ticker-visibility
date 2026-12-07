"""Markdown scorecard from gate results."""

from __future__ import annotations

from datetime import UTC, datetime

from .gates import GateResult, overall_score, prioritized_actions
from .observations import Observation

_ICON = {"pass": "PASS", "fail": "FAIL", "warn": "WARN", "unknown": "?"}


def _cell(value: object, limit: int = 200) -> str:
    """Escape vendor text for a markdown table cell."""
    text = str(value).replace("\n", " ").replace("|", "\\|").replace("<", "&lt;").replace(">", "&gt;")
    return text if len(text) <= limit else text[:limit] + "..."


def render_report(obs: Observation, results: list[GateResult]) -> str:
    score = overall_score(results)
    now = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    lines = [
        f"# Visibility scorecard: {obs.ticker}",
        "",
        f"Generated {now}. Score **{score}/100** (weighted; unknown gates count as zero until fetched).",
        "",
        "## Snapshot",
        "",
        "| Metric | Value |",
        "|---|---|",
        f"| Price | {obs.price if obs.price is not None else 'unknown'} |",
        f"| Average volume (shares) | {int(obs.avg_volume_shares) if obs.avg_volume_shares else 'unknown'} |",
        f"| Dollar volume / day | {int(obs.dollar_volume) if obs.dollar_volume else 'unknown'} |",
        f"| Market cap | {int(obs.market_cap) if obs.market_cap else 'unknown'} |",
        f"| Filer type | {obs.filer_type or 'unknown'} |",
        f"| Reporting currency | {obs.reporting_currency or 'unknown'} |",
        f"| Next earnings | {_cell(obs.next_earnings_date or 'none')} ({'confirmed' if obs.next_earnings_confirmed else 'estimated or unknown'}) |",
        "",
        "## Gates",
        "",
        "| Gate | Audience | Status | Observed | Threshold | Weight |",
        "|---|---|---|---|---|---|",
    ]
    lines += [f"| {r.gate} | {r.audience} | {_ICON[r.status]} | {_cell(r.observed)} | {_cell(r.threshold)} | {r.weight} |" for r in results]
    lines += ["", "## What to do, in order", ""]
    for i, r in enumerate(prioritized_actions(results), 1):
        lines.append(f"{i}. **{r.gate}** ({_ICON[r.status]}, weight {r.weight}): {r.action}")
    lines += ["", "## Surfaces", ""]
    for rec in obs.records:
        state = "ok" if rec.ok else ("skipped: " if rec.skipped else "failed: ") + _cell(rec.error)
        lines.append(f"- **{rec.surface}** ({state}) {rec.url}")
        if rec.ok:
            missing = ", ".join(rec.missing()) or "none"
            lines.append(f"  - completeness {rec.completeness():.0%}; missing: {missing}")
            for key in ("name", "headquarters", "country", "sector", "industry", "description"):
                if rec.present(key):
                    lines.append(f"  - {key}: {_cell(rec.fields[key], 160)}")
    lines.append("")
    return "\n".join(lines)
