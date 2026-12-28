from collections import OrderedDict
from dataclasses import dataclass


DEFAULT_HISTORY_MIN = 15
DEFAULT_HISTORY_MAX = 30
MAX_HISTORY = 1000
CACHE_SECONDS = 300


def history_bounds(config, ctx):
    minimum = config.get(ctx, "ai_history_min_messages", DEFAULT_HISTORY_MIN)
    maximum = config.get(ctx, "ai_history_max_messages", DEFAULT_HISTORY_MAX)
    try:
        minimum = max(1, min(MAX_HISTORY, int(minimum)))
        maximum = max(minimum, min(MAX_HISTORY, int(maximum)))
    except (TypeError, ValueError, OverflowError):
        minimum, maximum = DEFAULT_HISTORY_MIN, DEFAULT_HISTORY_MAX
    return minimum, maximum


@dataclass
class HistoryState:
    anchor: int
    sent_at: float


class HistoryWindows:
    def __init__(self, capacity=256):
        self.states = OrderedDict()
        self.capacity = capacity

    def previous(self, key, now):
        state = self.states.get(key)
        if state and 0 <= now - state.sent_at < CACHE_SECONDS:
            return state
        self.states.pop(key, None)
        return None

    def choose(self, baseline, extended, previous):
        if previous is None or extended is None:
            return baseline
        return extended

    def commit(self, key, anchor, sent_at):
        for expired in [k for k, state in self.states.items() if state.sent_at + CACHE_SECONDS <= sent_at]:
            del self.states[expired]
        self.states[key] = HistoryState(anchor, sent_at)
        self.states.move_to_end(key)
        while len(self.states) > self.capacity:
            self.states.popitem(last=False)
