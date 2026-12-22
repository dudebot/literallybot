import json
from datetime import datetime
from pathlib import Path
from typing import Dict, Iterator, Optional

TOOL_LOG_DIR = Path('logs/agent_tools')


def record_run(row: Dict, logger=None):
    try:
        TOOL_LOG_DIR.mkdir(parents=True, exist_ok=True)
        with open(TOOL_LOG_DIR / f"{datetime.now():%Y-%m-%d}.jsonl", 'a') as f:
            f.write(json.dumps(row) + '\n')
    except Exception as error:
        if logger is not None:
            logger.warning(f"tool telemetry write failed: {error}")


def iter_runs(since: Optional[str] = None,
              directory: Optional[Path] = None) -> Iterator[Dict]:
    directory = directory or TOOL_LOG_DIR
    if not directory.exists():
        return
    for path in sorted(directory.glob('*.jsonl')):
        if since is not None and path.stem < since:
            continue
        with open(path) as f:
            for line in f:
                try:
                    yield json.loads(line)
                except json.JSONDecodeError:
                    continue
