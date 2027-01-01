"""The packaged skills and their well-known discovery routes (Agent Skills Discovery RFC 0.2.0 and Hermes)."""

import hashlib
from pathlib import Path
from typing import TypedDict

from fastapi import APIRouter
from fastapi.responses import JSONResponse, Response
from mcp.extensions.skills.catalog import SkillCatalog

# read once; also what the MCP Skills extension serves
CATALOG = SkillCatalog(Path(__file__).parent / "skills")
SCHEMA_URL = "https://schemas.agentskills.io/discovery/0.2.0/schema.json"
WELL_KNOWN_PREFIX = "/.well-known/agent-skills"
HERMES_PREFIX = "/.well-known/skills"

# functional syntax because "$schema" is not an identifier
IndexJson = TypedDict("IndexJson", {"$schema": str, "skills": list[dict[str, str]]})


class HermesEntryJson(TypedDict):
    """One skill in the Hermes index.

    Attributes:
        name: Skill name.
        description: When to use the skill.
        files: Paths of all files, relative to the skill directory.
    """

    name: str
    description: str
    files: list[str]


router = APIRouter()


def _sha256(data: bytes) -> str:
    """Format the digest the way the discovery RFC writes it."""
    return f"sha256:{hashlib.sha256(data).hexdigest()}"


def _file(path: str) -> bytes | None:
    """Content of a packaged skill file, given as "<skill>/<file>", or None."""
    content = CATALOG.files.get(path)
    return content.encode("utf-8") if isinstance(content, str) else content


def _skills() -> list[tuple[str, str]]:
    """Name and description of every packaged skill."""
    found = (skill.frontmatter for skill in CATALOG.skills.values())
    return [(str(meta["name"]), str(meta["description"])) for meta in found]


@router.api_route(f"{WELL_KNOWN_PREFIX}/index.json", methods=["GET", "HEAD"])
async def skills_index() -> JSONResponse:
    """List the skills with the digest of their SKILL.md; URLs are relative to this server."""
    body: IndexJson = {
        "$schema": SCHEMA_URL,
        "skills": [
            {
                "name": name,
                "type": "skill-md",
                "description": description,
                "url": f"{WELL_KNOWN_PREFIX}/{name}/SKILL.md",
                "digest": _sha256(_file(f"{name}/SKILL.md") or b""),
            }
            for name, description in _skills()
        ],
    }
    return JSONResponse(body)


@router.api_route(f"{HERMES_PREFIX}/index.json", methods=["GET", "HEAD"])
async def hermes_index() -> JSONResponse:
    """List the skills with their files, as Hermes expects them."""
    entries: list[HermesEntryJson] = [
        {
            "name": name,
            "description": description,
            "files": sorted(
                (path.removeprefix(f"{name}/") for path in CATALOG.files if path.startswith(f"{name}/")),
                key=lambda file: (file != "SKILL.md", file),
            ),
        }
        for name, description in _skills()
    ]
    return JSONResponse({"skills": entries})


@router.api_route(f"{WELL_KNOWN_PREFIX}/{{path:path}}", methods=["GET", "HEAD"])
@router.api_route(f"{HERMES_PREFIX}/{{path:path}}", methods=["GET", "HEAD"])
async def skill_file(path: str) -> Response:
    """Serve one skill file; only paths of the packaged catalog exist."""
    data = _file(path)
    if data is None:
        return Response(status_code=404)
    media_type = "text/markdown" if path.endswith(".md") else "application/octet-stream"
    return Response(data, media_type=media_type, headers={"ETag": f'"{_sha256(data)}"'})
