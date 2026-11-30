"""Perfiles de optimización por juego (qué ajustes usar en cada uno)."""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

from app.core.gaming.tweaks import TWEAKS


@dataclass
class GameProfile:
    game_id: str
    tweaks: dict[str, bool] = field(default_factory=dict)
    auto: bool = False          # activar el modo gaming solo al detectar el juego (lo elige el usuario)

    def enabled(self, tweak_id: str) -> bool:
        if tweak_id in self.tweaks:
            return self.tweaks[tweak_id]
        t = next((t for t in TWEAKS if t.id == tweak_id), None)
        return bool(t and t.default_on)


class ProfileStore:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._profiles: dict[str, GameProfile] = {}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            for p in data.get("profiles", []):
                self._profiles[p["game_id"]] = GameProfile(**p)
        except (OSError, ValueError, TypeError, KeyError):
            pass

    def get(self, game_id: str) -> GameProfile:
        return self._profiles.get(game_id) or GameProfile(game_id)

    def save(self, profile: GameProfile) -> None:
        self._profiles[profile.game_id] = profile
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"profiles": [asdict(p) for p in self._profiles.values()]}, indent=1),
                       encoding="utf-8")
        tmp.replace(self.path)
