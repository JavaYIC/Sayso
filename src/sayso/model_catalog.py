"""Model discovery and backward-compatible reads of the local account cache."""

import json
import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

MODELS = {
    "raw": "gpt-transcribe",
    "direct": "gpt-audio-1.5",
    "cascade": "gpt-6-luna",
}
TEXT_MODELS = (MODELS["cascade"], "gpt-4.1", "gpt-4.1-mini")
MODEL_CHOICES = {
    "direct": (MODELS["direct"], "gpt-audio", "gpt-audio-mini"),
    **dict.fromkeys(("cascade", "translate", "ask", "context"), TEXT_MODELS),
}
MODELS.update({role: choices[0] for role, choices in MODEL_CHOICES.items()})

# Display order for general-purpose use. Keep selection/fallback independent of ordering.
@lru_cache(maxsize=512)
def model_menu_rank(name: str):
    base = name.split(":")[1] if name.startswith("ft:") and name.count(":") >= 2 else name
    family, _, snapshot = base.partition("-20")
    tokens = family.split("-")
    tier = tokens[-1]
    light = {"mini": 1, "nano": 2}.get(tier, 0)
    if family.startswith("gpt-audio"):
        major = 1
        version = re.search(r"audio-(\d+(?:\.\d+)*)", family)
    elif family.startswith("gpt-"):
        version = re.match(r"gpt-(\d+(?:\.\d+)*)", family)
        major = int(version[1].split(".")[0]) * 10 if version else 100
    elif re.match(r"o\d", family):
        major = 45
        version = re.match(r"o(\d+)", family)
    else:
        major, version = 0, None
    numbers = tuple(map(int, version[1].split("."))) if version else (0,)
    variant = {"pro": 4, "astra": 4, "sol": 2, "terra": 1, "luna": 0}.get(tier, 2)
    date = int(snapshot.replace("-", "")) if re.fullmatch(r"\d{2}-\d{2}-\d{2}", snapshot) else 0
    return (-major, light, tuple(-v for v in (*numbers, 0, 0)[:3]), -variant,
            family, name.startswith("ft:"), bool(date), -date, name)


def discover_models(entries) -> dict[str, list[str]]:
    ids = {entry["id"] for entry in entries if isinstance(entry, dict)
           and isinstance(entry.get("id"), str) and 0 < len(entry["id"]) <= 256 and entry["id"].isprintable()}
    roles: dict[str, list[str]] = {role: [] for role in MODELS}
    for name in sorted(ids):
        # The list endpoint supplies identifiers, not modalities or endpoint support.
        base = name.split(":")[1] if name.startswith("ft:") and name.count(":") >= 2 else name
        family = re.sub(r"-\d{4}-\d{2}-\d{2}$", "", base)
        if re.fullmatch(r"gpt-audio(?:-\d+(?:\.\d+)*)?(?:-mini)?", family):
            roles["direct"].append(name)
        elif family in ("whisper-1", "gpt-transcribe", "gpt-4o-transcribe", "gpt-4o-mini-transcribe"):
            roles["raw"].append(name)
        elif re.fullmatch(r"gpt-(?:4o|4\.1|[5-9](?:\.\d+)*)(?:-mini|-nano|-luna|-astra|-sol|-terra|-pro)?|o[134](?:-mini|-pro)?", family):
            for role in ("translate", "ask", "context"):
                roles[role].append(name)
            if base != "gpt-4o-2024-05-13" and family != "o1-mini" and not family.endswith("-pro"):
                roles["cascade"].append(name)
    return roles


@dataclass
class ModelCache:
    selections: dict[str, str] = field(default_factory=lambda: MODELS.copy())
    catalogs: dict[str, dict[str, list[str]]] = field(default_factory=dict)
    preferences: dict[str, dict[str, str]] = field(
        default_factory=lambda: {"selection_translation": {}, "dictation": {}}
    )
    unavailable: bool = False


def _catalog(data):
    """A partially written or outdated catalog must never disable the other accounts."""
    if not isinstance(data, str) or len(data) > 4 * 1024 * 1024:
        return None
    try:
        choices = json.loads(data)
    except (ValueError, RecursionError):
        return None
    if not isinstance(choices, dict) or not MODEL_CHOICES.keys() <= choices.keys():
        return None
    normalized = {}
    for role, default in MODELS.items():
        options = choices.get(role, [default])
        if not isinstance(options, list) or any(
            not isinstance(name, str) or not 0 < len(name) <= 256 or not name.isprintable()
            for name in options
        ):
            return None
        normalized[role] = list(dict.fromkeys(options))
    return normalized


def load_model_cache(path: Path) -> ModelCache:
    cache = ModelCache()
    try:
        if not path.exists():
            return cache
        # Never create, migrate or replace a user's DB just to show the home screen.
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=0.5)) as db:
            tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "selections" in tables:
                for role, model in db.execute("SELECT role, model FROM selections"):
                    if role in MODEL_CHOICES and isinstance(model, str):
                        cache.selections[role] = model
            if "provider_preferences" in tables:
                for feature, name, value in db.execute("SELECT feature, name, value FROM provider_preferences"):
                    if feature in cache.preferences and isinstance(name, str) and isinstance(value, str):
                        cache.preferences[feature][name] = value
            if "catalogs" in tables:
                for identity, data in db.execute("SELECT identity, choices FROM catalogs"):
                    parsed = _catalog(data)
                    if isinstance(identity, str) and parsed is not None:
                        cache.catalogs[identity] = parsed
    except (OSError, sqlite3.Error):
        # Do not silently switch providers if the configured one could not be read.
        return ModelCache(unavailable=True)
    return cache
