"""Validate the ChatGPT plugin package and zip it.

Run from this directory:

    uv run --no-project --with jsonschema --with pillow python -I build.py

Checks the manifest against the Agent Plugins 1.0.0 schemas (fetched once into
schemas/), the OpenAI submission limits from the plugin submission guide, the
icon files, and that every referenced path exists. Then writes
mindwalk-investor-facts-<version>.zip next to this file with the package at the
ZIP root, as the upload expects.
"""

from __future__ import annotations

import copy
import json
import re
import sys
import urllib.request
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCHEMA_DIR = HERE / "schemas"
SCHEMA_URLS = {
    "plugin.schema.json": "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json",
    "mcp.schema.json": "https://agent-plugins.org/schemas/1.0.0/mcp.schema.json",
}
USER_AGENT = "ticker-visibility/0.1 (https://www.mindwalkai.com)"
PACKAGE_FILES = ("plugin.json", "mcp.json")
PACKAGE_DIRS = ("skills", "assets")

# Submission limits, from developers.openai.com/plugins/deploy/submission (read 2026-12-10).
LIMITS = {
    "name": 64,
    "description": 4000,
    "author.name": 120,
    "author.email": 320,
    "author.url": 2048,
    "homepage": 2048,
    "keywords": 25,
    "interface.displayName": 30,
    "interface.shortDescription": 30,
    "interface.longDescription": 4000,
    "interface.developerName": 80,
    "interface.capabilities": 20,
    "interface.capabilities[]": 120,
    "interface.defaultPrompt": 3,
    "interface.defaultPrompt[]": 128,
    "interface.websiteURL": 1024,
    "interface.supportURL": 1024,
    "interface.privacyPolicyURL": 1024,
    "interface.termsOfServiceURL": 1024,
}
REQUIRED_LISTING_URLS = ("websiteURL", "supportURL", "privacyPolicyURL", "termsOfServiceURL")
POSITIVE_CASES = 5
NEGATIVE_CASES = 3
NAME_SHAPE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
COLOR_SHAPE = re.compile(r"^#[0-9A-Fa-f]{6}$")
MIN_ICON_PX = 48
MAX_ICON_PX = 4096
MAX_ICON_BYTES = 5 * 1024 * 1024
BANNED_NAME_SUFFIXES = ("mcp", "mcp server", "plugin")


def fetch_schemas() -> dict[str, dict]:
    SCHEMA_DIR.mkdir(exist_ok=True)
    schemas = {}
    for file_name, url in SCHEMA_URLS.items():
        path = SCHEMA_DIR / file_name
        if not path.exists():
            request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(request, timeout=30) as response:
                path.write_bytes(response.read())
        schemas[file_name] = json.loads(path.read_text(encoding="utf-8"))
    return schemas


def load_json(name: str) -> dict:
    return json.loads((HERE / name).read_text(encoding="utf-8"))


def check_schema(instance: dict, schema: dict, label: str, errors: list[str]) -> None:
    import jsonschema

    validator = jsonschema.Draft202012Validator(schema)
    for error in sorted(validator.iter_errors(instance), key=lambda e: list(e.path)):
        errors.append(f"{label}: {'/'.join(str(p) for p in error.path) or '<root>'}: {error.message}")


def check_length(value, key: str, errors: list[str]) -> None:
    limit = LIMITS[key]
    if isinstance(value, list):
        if len(value) > limit:
            errors.append(f"{key}: {len(value)} items, limit {limit}")
        item_key = key + "[]"
        if item_key in LIMITS:
            for item in value:
                if len(item) > LIMITS[item_key]:
                    errors.append(f"{item_key}: {len(item)} characters, limit {LIMITS[item_key]}: {item[:40]}...")
    elif value is not None and len(value) > limit:
        errors.append(f"{key}: {len(value)} characters, limit {limit}")


def check_manifest(manifest: dict, errors: list[str]) -> None:
    name = manifest.get("name", "")
    if not NAME_SHAPE.match(name):
        errors.append(f"name: '{name}' must be lowercase letters, numbers and single hyphens")
    check_length(name, "name", errors)
    check_length(manifest.get("description"), "description", errors)
    author = manifest.get("author", {})
    for field in ("name", "email", "url"):
        check_length(author.get(field), f"author.{field}", errors)
    check_length(manifest.get("homepage"), "homepage", errors)
    check_length(manifest.get("keywords", []), "keywords", errors)
    if not re.fullmatch(r"\d+\.\d+\.\d+", manifest.get("version", "")):
        errors.append("version: use an explicit semantic version such as 1.0.0")

    openai = manifest.get("extensions", {}).get("com.openai", {})
    interface = openai.get("interface", {})
    for field in ("displayName", "shortDescription", "longDescription", "developerName", "category"):
        if not interface.get(field):
            errors.append(f"interface.{field}: required")
    for field in ("displayName", "shortDescription", "longDescription", "developerName", "capabilities", "defaultPrompt"):
        check_length(interface.get(field), f"interface.{field}", errors)
    display = interface.get("displayName", "").lower()
    for suffix in BANNED_NAME_SUFFIXES:
        if display.endswith(suffix):
            errors.append(f"interface.displayName: must not end with '{suffix}' (plugin guidelines)")
    for field in REQUIRED_LISTING_URLS:
        url = interface.get(field)
        if not url:
            errors.append(f"interface.{field}: required for MCP review")
            continue
        if not url.startswith("https://"):
            errors.append(f"interface.{field}: must be HTTPS")
        check_length(url, f"interface.{field}", errors)
    for field in ("brandColor", "brandColorDark"):
        value = interface.get(field)
        if value and not COLOR_SHAPE.match(value):
            errors.append(f"interface.{field}: '{value}' is not #RRGGBB")
    if "logo" not in interface:
        errors.append("interface.logo: the dashboard requires a primary app icon before submission")

    for field in ("composerIcon", "composerIconDark", "logo", "logoDark"):
        rel = interface.get(field)
        if rel:
            check_icon(rel, f"interface.{field}", errors)
    onboarding = openai.get("onboardingSkill")
    if onboarding:
        check_relative_path(onboarding, "onboardingSkill", errors)
        skill = HERE / onboarding
        if skill.exists():
            check_skill(skill, errors)

    review = openai.get("review", {})
    cases = review.get("test_cases", {})
    positive = cases.get("positive", [])
    negative = cases.get("negative", [])
    if len(positive) != POSITIVE_CASES:
        errors.append(f"review.test_cases.positive: {len(positive)} cases, initial MCP review needs exactly {POSITIVE_CASES}")
    if len(negative) != NEGATIVE_CASES:
        errors.append(f"review.test_cases.negative: {len(negative)} cases, initial MCP review needs exactly {NEGATIVE_CASES}")
    for i, case in enumerate(positive):
        for field in ("description", "prompt", "tools_triggered", "expected_behavior"):
            if not case.get(field):
                errors.append(f"review.test_cases.positive[{i}].{field}: required")
    for i, case in enumerate(negative):
        for field in ("description", "prompt"):
            if not case.get(field):
                errors.append(f"review.test_cases.negative[{i}].{field}: required")
    for banned in ("test_credentials", "reviewer_instructions"):
        if banned in review:
            errors.append(f"review.{banned}: the ZIP rejects this field; use the dashboard form")
    if "hooks" in openai or (HERE / "hooks").exists():
        errors.append("lifecycle hooks make the plugin ineligible for the public directory")
    if "apps" in openai or (HERE / ".app.json").exists():
        errors.append("app references (.app.json) cannot be submitted; declare the server in mcp.json")


def check_relative_path(rel: str, label: str, errors: list[str]) -> None:
    if not rel.startswith("./"):
        errors.append(f"{label}: '{rel}' must start with ./")
    if ".." in rel.split("/"):
        errors.append(f"{label}: '{rel}' must stay inside the plugin root")
    if not (HERE / rel).exists():
        errors.append(f"{label}: '{rel}' does not exist")


def check_icon(rel: str, label: str, errors: list[str]) -> None:
    check_relative_path(rel, label, errors)
    path = HERE / rel
    if not path.exists():
        return
    if path.stat().st_size > MAX_ICON_BYTES:
        errors.append(f"{label}: larger than 5 MiB")
    if path.suffix.lower() == ".svg":
        return
    from PIL import Image

    with Image.open(path) as image:
        width, height = image.size
    if width != height:
        errors.append(f"{label}: {width}x{height} is not square")
    if width < MIN_ICON_PX:
        errors.append(f"{label}: {width}px is below the {MIN_ICON_PX}px minimum")
    if width > MAX_ICON_PX:
        errors.append(f"{label}: {width}px is above the {MAX_ICON_PX}px maximum")


def check_skill(path: Path, errors: list[str]) -> None:
    text = path.read_text(encoding="utf-8")
    match = re.match(r"^---\n(.*?)\n---\n", text, flags=re.S)
    if not match:
        errors.append(f"{path.name}: missing YAML front matter")
        return
    header = match.group(1)
    for field in ("name", "description"):
        if not re.search(rf"^{field}:\s*\S", header, flags=re.M):
            errors.append(f"{path.name}: front matter needs a non-empty {field}")
    folder_name = path.parent.name
    name_match = re.search(r"^name:\s*(\S+)", header, flags=re.M)
    if name_match and name_match.group(1) != folder_name:
        errors.append(f"{path.name}: name '{name_match.group(1)}' differs from folder '{folder_name}'")


def check_mcp(config: dict, schema: dict, errors: list[str]) -> None:
    servers = config.get("mcpServers", {})
    if len(servers) != 1:
        errors.append(f"mcp.json: {len(servers)} servers declared; the plugin connects exactly one")
    # The 1.0.0 schema forbids extra keys on a server entry, yet OpenAI's submission
    # example puts the auth declaration under extensions.com.openai on that entry.
    # Validate the portable part strictly and the OpenAI part by hand.
    portable = copy.deepcopy(config)
    for name, server in servers.items():
        openai = server.get("extensions", {}).get("com.openai", {})
        auth = openai.get("auth", {})
        if auth.get("type") not in ("none", "oauth", "mixed"):
            errors.append(f"mcp.json[{name}]: extensions.com.openai.auth.type must be none, oauth or mixed")
        if auth.get("type") in ("oauth", "mixed"):
            for field in ("authorizationUrl", "tokenUrl"):
                if not auth.get(field):
                    errors.append(f"mcp.json[{name}]: auth.{field} required for {auth['type']}")
            if not auth.get("client", {}).get("mode"):
                errors.append(f"mcp.json[{name}]: auth.client.mode required for {auth['type']}")
        if server.get("headers"):
            errors.append(f"mcp.json[{name}]: public submissions do not accept server headers")
        if not server.get("url", "").startswith("https://"):
            errors.append(f"mcp.json[{name}]: url must be HTTPS")
        portable["mcpServers"][name].pop("extensions", None)
    check_schema(portable, schema, "mcp.json", errors)


def no_em_dashes(errors: list[str]) -> None:
    """Communications Bible: no em dashes or double hyphens in anything external."""
    for path in [HERE / "plugin.json", *HERE.glob("skills/**/*.md")]:
        lines = path.read_text(encoding="utf-8").splitlines()
        text = "\n".join(line for line in lines if line.strip() != "---")  # YAML front-matter fences
        if "—" in text or "--" in text:
            errors.append(f"{path.relative_to(HERE)}: contains an em dash or a double hyphen")


def validate() -> list[str]:
    errors: list[str] = []
    schemas = fetch_schemas()
    manifest = load_json("plugin.json")
    config = load_json("mcp.json")
    check_schema(manifest, schemas["plugin.schema.json"], "plugin.json", errors)
    check_manifest(manifest, errors)
    check_mcp(config, schemas["mcp.schema.json"], errors)
    no_em_dashes(errors)
    return errors


def build_zip() -> Path:
    manifest = load_json("plugin.json")
    out = HERE / f"{manifest['name']}-{manifest['version']}.zip"
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name in PACKAGE_FILES:
            archive.write(HERE / name, name)
        for folder in PACKAGE_DIRS:
            for path in sorted((HERE / folder).rglob("*")):
                if path.is_file():
                    archive.write(path, path.relative_to(HERE).as_posix())
    return out


def main() -> int:
    errors = validate()
    if errors:
        print("Package has problems:")
        for error in errors:
            print(f"  - {error}")
        return 1
    out = build_zip()
    with zipfile.ZipFile(out) as archive:
        names = archive.namelist()
    print(f"OK: {out.name} ({out.stat().st_size:,} bytes, {len(names)} files)")
    for name in names:
        print(f"  {name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
