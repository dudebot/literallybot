import itertools
import json
import math
import time
import uuid
from collections import deque
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Dict, Optional

from core.jsonl import append_row
from core.llm.usage import UNKNOWN_REQUEST_USD, valid_usd

SPEND_LOG_DIR = Path('logs/ai_spend')
LIMITS_KEY = "ai_budget"
DAY = 86400
MONTH = 30 * DAY
DEFAULT_LIMITS = {"server_day": 1.0, "server_month": 2.5, "bot_month": 4.5}
BUSY_RETRY_SECONDS = 60


@dataclass
class Refusal:
    scope: str
    reason: str
    retry_at: Optional[int] = None


class SpendLedger:
    def __init__(self, config, logger, directory=SPEND_LOG_DIR, clock=time.time):
        self.config = config
        self.logger = logger
        self.directory = Path(directory)
        self.clock = clock
        self._charges = deque()
        self._holds: Dict[str, tuple] = {}
        self._load()

    def _path(self, ts):
        return self.directory / f"{datetime.fromtimestamp(ts):%Y-%m-%d}.jsonl"

    def _load(self):
        now = self.clock()
        oldest = self._path(now - MONTH).stem
        charges, holds, bad = [], {}, 0
        for path in sorted(self.directory.glob('*.jsonl')):
            if path.stem < oldest:
                continue
            with open(path, encoding='utf-8', errors='replace') as rows:
                for line in rows:
                    if not line.strip():
                        continue
                    try:
                        row = json.loads(line)
                        if "release" in row:
                            holds.pop(row["release"], None)
                            continue
                        entry = (float(row["ts"]), row["guild_id"], valid_usd(row["usd"]),
                                 bool(row.get("exempt")))
                        if entry[2] is None:
                            raise ValueError
                        if "hold" in row:
                            holds[row["hold"]] = entry
                        else:
                            charges.append(entry)
                    except (ValueError, KeyError, TypeError):
                        bad += 1
        self._charges.extend(sorted([*charges, *holds.values()], key=lambda entry: entry[0]))
        if bad:
            self.logger.warning("AI spend log: skipped %d unreadable row(s)", bad)

    def _write(self, ts, row):
        try:
            append_row(self._path(ts), row)
        except OSError as error:
            self.logger.error("AI spend not saved, so a restart would forget it: %s", error)

    def limits(self, guild_id: Optional[int]) -> Dict[str, float]:
        stored = self.config.get_global(LIMITS_KEY)
        stored = stored if isinstance(stored, dict) else {}
        limits = {}
        for name, default in DEFAULT_LIMITS.items():
            value = valid_usd(stored.get(name))
            limits[name] = default if value is None else value
        own = self.config.get(guild_id, LIMITS_KEY) if guild_id is not None else None
        for name in ("server_day", "server_month"):
            value = valid_usd(own.get(name)) if isinstance(own, dict) else None
            if value is not None:
                limits[name] = value
        return limits

    def _recent(self, seconds, guild_id, exempt=False):
        now = self.clock()
        while self._charges and self._charges[0][0] <= now - MONTH:
            self._charges.popleft()
        return [(ts, usd) for ts, guild, usd, free_of_limits in self._charges
                if ts > now - seconds and guild_id in (None, guild) and free_of_limits == exempt]

    def spent(self, seconds: int, guild_id: Optional[int] = None, *, exempt: bool = False) -> float:
        return math.fsum(usd for _ts, usd in self._recent(seconds, guild_id, exempt))

    def charge(self, guild_id: Optional[int], usage, *, exempt: bool = False) -> None:
        now = self.clock()
        self._charges.append((now, guild_id, usage.cost_usd, exempt))
        self._write(now, {"ts": now, "guild_id": guild_id, "usd": usage.cost_usd,
                          "source": usage.cost_source, "provider": usage.provider,
                          "model": usage.model, "exempt": exempt})

    def hold(self, guild_id: int) -> str:
        now, key = self.clock(), uuid.uuid4().hex
        self._holds[key] = (now, guild_id, UNKNOWN_REQUEST_USD)
        self._write(now, {"ts": now, "guild_id": guild_id, "usd": UNKNOWN_REQUEST_USD, "hold": key})
        return key

    def release(self, key: Optional[str]) -> None:
        if self._holds.pop(key, None) is not None:
            self._write(self.clock(), {"release": key})

    def refusal(self, guild_id: int) -> Optional[Refusal]:
        limits = self.limits(guild_id)
        now = self.clock()
        refusals = [self._check(scope, seconds, limit, guild, now) for scope, seconds, limit, guild in (
            ("server", DAY, limits["server_day"], guild_id),
            ("server", MONTH, limits["server_month"], guild_id),
            ("bot", MONTH, limits["bot_month"], None),
        )]
        return max(filter(None, refusals), default=None,
                   key=lambda refusal: math.inf if refusal.retry_at is None else refusal.retry_at)

    def _check(self, scope, seconds, limit, guild_id, now):
        if limit <= 0:
            return Refusal(scope, "zero")
        charges = self._recent(seconds, guild_id)
        left = list(itertools.accumulate((usd for _ts, usd in reversed(charges)), initial=0.0))
        if left[-1] >= limit:
            fitting = sum(total < limit for total in left)
            ts = charges[len(charges) - fitting][0]
            return Refusal(scope, "spent", math.ceil(ts + seconds))
        held = sum(usd for _ts, guild, usd in self._holds.values() if guild_id in (None, guild))
        if left[-1] + held >= limit:
            return Refusal(scope, "busy", math.ceil(now + BUSY_RETRY_SECONDS))
        return None
