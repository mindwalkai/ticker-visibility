# ChatGPT plugin package: MindWalk Investor Facts

The package OpenAI's plugin directory takes (ChatGPT and Codex share it): a portable Agent Plugins manifest, the MCP configuration pointing at the hosted server, one onboarding skill and the icons. Nothing in here runs; the server stays at https://agent.mindwalkai.com/mcp.

Route history: the Custom GPT route closed on 2026-12-10 because OpenAI retires custom GPTs on 2026-12-11 and points builders with custom actions to an MCP server instead. The ChatGPT apps directory form was replaced by this ZIP upload at https://platform.openai.com/plugins.

## Layout

```
plugin.json                 identity, listing text, review cases, release notes (extensions.com.openai)
mcp.json                    one streamable-http server, auth type none
skills/get-started/SKILL.md onboarding skill: how to answer from the filed record, what it never does
assets/logo.png             512 px hexagon mark (listing icon)
assets/icon.png             same file (composer icon)
build.py                    validation against the Agent Plugins 1.0.0 schemas and the submission limits, then the ZIP
test_build.py               tests for the builder and the package content
schemas/                    cached schemas (fetched by build.py, not shipped)
```

## Build

```
uv run --no-project --with jsonschema --with pillow python -I build.py
uv run --no-project --with jsonschema --with pillow --with pytest python -I -m pytest test_build.py -q
```

The ZIP lands next to this file as `mindwalk-investor-facts-<version>.zip` with the package at the ZIP root. Bump `version` in plugin.json for every re-upload; metadata and skill changes need a new ZIP, tool changes on the server do not (OpenAI rescans the server daily).

## Submission steps and who does what

1. Verified developer identity on the OpenAI Platform organization (Settings, Organization, Verifications; Business). The user's step.
2. Upload the ZIP at platform.openai.com/plugins, choose the developer identity. Creates a draft.
3. Metadata and skills checks run on the upload; fix findings in the package, bump the version, re-upload.
4. MCPs: Connect the server. The portal shows a domain-verification token to host as plain text at `https://agent.mindwalkai.com/.well-known/openai-apps-challenge`. The server serves it from the `OPENAI_APPS_CHALLENGE` environment variable once that release is deployed (same pattern as the Glama claim). Then the tool scan runs.
5. Review details: the five positive and three negative cases are imported from plugin.json. The video walkthrough URL (`review.demo_recording_url`) is required for MCP review and is not in the package yet: record a short screen capture of the test prompts in ChatGPT and put its URL in plugin.json, or paste it in the dashboard.
6. Submit for review, with the policy attestations. The user's click.
7. After approval, Publish. The user's click. Then add the directory link to the connect page's ChatGPT recipe and the "Where it is listed" section.

## Choices made in the copy

- Category Finance (the directory's own list, read 2026-12-10).
- Terms of service URL points at the website's legal notice, the only terms-like page the site has; the dashboard may ask for a proper terms page.
- Support URL is the website contact page.
- Brand colours are the purple and cyan of the hexagon mark.
- Listing text follows the Communications Bible: Section 38 verbatim, no em dashes, no price or advice language except to exclude it.
