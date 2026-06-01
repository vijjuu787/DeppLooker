from __future__ import annotations

import pickle
from pathlib import Path
from typing import Any, Callable, Dict


def sanitize_cache_key(key: str) -> str:
    return key.replace(" ", "_").replace("/", "_").replace(":", "_")


class ExchangeCache:
    def __init__(self, cache_dir: str = "cache"):
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.memory: Dict[str, Any] = {}

    def get_or_fetch(self, key: str, loader: Callable[[], Any]) -> Any:
        safe_key = sanitize_cache_key(key)
        if safe_key in self.memory:
            return self.memory[safe_key]

        cache_file = self.cache_dir / f"{safe_key}.pkl"
        if cache_file.exists():
            try:
                value = pickle.loads(cache_file.read_bytes())
                self.memory[safe_key] = value
                return value
            except Exception:
                pass

        value = loader()
        self.memory[safe_key] = value
        try:
            cache_file.write_bytes(pickle.dumps(value))
        except Exception:
            pass
        return value
