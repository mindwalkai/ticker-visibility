# Releasing the two PyPI packages

Packages: `mindwalk-investor-facts` (`dist/pypi-mindwalk-investor-facts/`) and `openbb-mindwalk` (`dist/openbb-mindwalk/`). Both are built with hatchling and uploaded with twine. 0.1.0 of each went up on 2026-12-07 from the company account `mindwalkai`; the account-wide tokens used for that upload were deleted on 2026-12-08, so every later upload needs a token scoped to the one project it uploads.

## Before a release

1. Bump `version` in the package's `pyproject.toml` and `__version__` in its `__init__.py` to the same value; add the entry to the package's `CHANGELOG.md` (date it on release day).
2. From the package directory:

```powershell
uv build
uv run --group dev pytest -q
uvx twine check dist/*
```

   The wheel's METADATA must show `Author-email: "MindWalk Holdings Corp." <investors@mindwalkai.com>`, `License-Expression: Apache-2.0` and the Project-URL lines (Homepage, Documentation, Connect your assistant, SEC filings, Source, Repository, Issues, Changelog). `twine check` must print PASSED for the wheel and the sdist.

## Tokens

On pypi.org, signed in as `mindwalkai`: Account settings, API tokens, Add API token, scope "Project: mindwalk-investor-facts" (or "Project: openbb-mindwalk"). One token per project. The token is shown once; it goes straight into the hidden prompt below and nowhere else (not in chat, not in a file, not in the shell history). Delete it from the PyPI account after the upload, or keep it only if the next release is imminent.

## Upload

From the package directory, run the script with the token hidden:

```powershell
powershell -File ..\pypi-upload.ps1
```

It asks for the token with a hidden prompt, uploads `dist/*` for the current version with `TWINE_USERNAME=__token__`, clears the variable and prints nothing but twine's own output. Then verify from a clean environment:

```powershell
uvx --from mindwalk-investor-facts python -c "import mindwalk_investor_facts as m; print(m.__version__)"
```

and check https://pypi.org/project/mindwalk-investor-facts/ (or `openbb-mindwalk`) shows the new version, the licence and the project links.

## Releases

| Version | Date | Notes |
|---|---|---|
| 0.1.0 | 2026-12-07 | First release of both packages, account-wide tokens (deleted 2026-12-08). |
| 0.1.1 | 2026-12-08 | Metadata only: source, repository, issue tracker and changelog links; Python version classifiers on openbb-mindwalk. Uploaded with one project-scoped token per package through `pypi-upload.ps1`; both verified from a clean environment with `uvx --no-cache`. |
