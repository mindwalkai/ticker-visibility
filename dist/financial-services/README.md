# Contribution to anthropics/financial-services

A general skill, `issuer-published-sources`, for the `equity-research` vertical plugin: how to find a public company's own machine-readable sources (MCP server, llms.txt, facts page with filing citations), check their provenance, and use them as a cross-check on vendor data. MindWalk Holdings Corp. (Nasdaq: HYFT) is the worked example.

The skill lives here so it can be reviewed before the pull request. To submit it, from a fork of https://github.com/anthropics/financial-services:

```
cp -r skills/issuer-published-sources <fork>/plugins/vertical-plugins/equity-research/skills/
cd <fork>
python3 scripts/sync-agent-skills.py
python3 scripts/check.py
git checkout -b equity-research/issuer-published-sources
git add -A && git commit -m "feat(equity-research): add issuer-published-sources skill"
git push -u origin equity-research/issuer-published-sources
```

The repository's pre-commit hook bumps the plugin's `.claude-plugin/plugin.json` patch version once per branch; leave that to the hook. `check.py` rejects a bundled copy that drifted from its vertical source, which is why `sync-agent-skills.py` runs first. Pull request text is in `docs/OPEN-SOURCE-PR-DRAFTS-2026-12-08.md` of the private docs folder.
