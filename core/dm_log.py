import json
from collections import deque
from pathlib import Path
from typing import Any, Dict, List, Optional

DM_LOG_DIR = Path('logs/dms')


def _dm_file(user_id: int) -> Path:
    return DM_LOG_DIR / f'user_{user_id}.jsonl'


def row_from_message(message, human_user_id: int) -> Dict:
    return {
        "timestamp": message.created_at.astimezone().replace(tzinfo=None).isoformat(),
        "direction": "in" if message.author.id == human_user_id else "out",
        "user_id": human_user_id,
        "author_id": message.author.id,
        "message_id": message.id,
        "content": message.content,
        "attachments": [
            {"filename": a.filename, "url": a.url}
            for a in (message.attachments or [])
        ],
    }


def log_dm(user_id: int, row: Dict):
    DM_LOG_DIR.mkdir(parents=True, exist_ok=True)
    with open(_dm_file(user_id), 'a') as f:
        f.write(json.dumps(row) + '\n')


def load_dms(user_id: int, limit: Optional[int] = None,
             since: Optional[str] = None,
             after_id: Optional[int] = None) -> List[Dict]:
    path = _dm_file(user_id)
    if not path.exists():
        return []

    rows: Any = ([] if (limit is None or after_id is not None)
                 else deque(maxlen=limit))
    with open(path, 'r') as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if after_id is not None:
                try:
                    if int(row.get('message_id') or 0) <= after_id:
                        continue
                except (TypeError, ValueError):
                    continue
            if since is not None and str(row.get('timestamp', '')) <= since:
                continue
            rows.append(row)
            if after_id is not None and limit is not None and len(rows) >= limit:
                break

    return list(rows)


def list_dm_users() -> List[int]:
    if not DM_LOG_DIR.exists():
        return []
    ids = []
    for p in DM_LOG_DIR.glob('user_*.jsonl'):
        try:
            ids.append(int(p.stem[len('user_'):]))
        except ValueError:
            continue
    return sorted(ids)
