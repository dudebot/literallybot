import json
import logging
import os
import tempfile
import time
from copy import deepcopy
from threading import Timer, Lock

logger = logging.getLogger(__name__)

DIR_MODE = 0o700
FILE_MODE = 0o600


def harden(path, mode):
    try:
        os.chmod(path, mode)
    except OSError:
        pass


def _signature(path):
    info = os.stat(path)
    return info.st_mtime_ns, info.st_size, info.st_ino


def _read_document(path):
    try:
        with open(path, encoding='utf-8') as stream:
            data = json.load(stream)
    except ValueError as exc:
        raise ValueError(f"Config file {path} is not valid UTF-8 JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"Config file {path} must contain a JSON object")
    return data


class Config:
    def __init__(self, config_dir='configs'):
        self.config_dir = config_dir
        os.makedirs(self.config_dir, mode=DIR_MODE, exist_ok=True)
        harden(self.config_dir, DIR_MODE)
        self._configs = {}
        self._unsaved = {}
        self._signatures = {}
        self._problems = {}
        self._save_timer = None
        self._reload_timer = None
        self._closed = False
        self._save_delay = 5.0
        self._reload_delay = 2.0
        self._lock = Lock()
        self._file_lock = Lock()
        self._data_lock = Lock()
        self._load_all()
        self._schedule_reload()

    def _load_all(self):
        for fname in os.listdir(self.config_dir):
            path = os.path.join(self.config_dir, fname)
            if '.json.' in fname and fname.endswith('.tmp'):
                self._remove_abandoned(path)
            if not fname.endswith('.json'):
                continue
            harden(path, FILE_MODE)
            config_id = fname[:-5]
            self._signatures[config_id] = _signature(path)
            self._configs[config_id] = _read_document(path)

        if 'global' not in self._configs:
            self._configs['global'] = {}
            self._write('global', '{}')

    @staticmethod
    def _remove_abandoned(path):
        try:
            if time.time() - os.path.getmtime(path) > 60:
                os.remove(path)
        except OSError:
            pass

    def _resolve_config_id(self, ctx, scope='guild'):
        if scope == 'global' or ctx is None:
            return 'global'
        elif scope == 'user':
            if hasattr(ctx, 'id'):
                return f'user_{ctx.id}'
            elif isinstance(ctx, int):
                return f'user_{ctx}'
            else:
                raise ValueError("Cannot resolve user context")
        elif scope == 'guild':
            if hasattr(ctx, 'guild') and getattr(ctx.guild, 'id', None) is not None:
                return str(ctx.guild.id)
            elif isinstance(ctx, int):
                return str(ctx)
            else:
                return 'global'
        else:
            raise ValueError(f"Invalid scope: {scope}")

    def _path(self, config_id):
        return os.path.join(self.config_dir, f'{config_id}.json')

    def _write(self, config_id, text):
        path = self._path(config_id)
        fd, temp_path = tempfile.mkstemp(
            prefix=f'{config_id}.json.', suffix='.tmp', dir=self.config_dir)
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as f:
                f.write(text)
                f.flush()
                os.fsync(f.fileno())
            signature = _signature(temp_path)
            os.replace(temp_path, path)
        except BaseException:
            try:
                os.remove(temp_path)
            except OSError:
                pass
            raise
        self._signatures[config_id] = signature

    def _changed_on_disk(self, config_id):
        try:
            return _signature(self._path(config_id)) != self._signatures.get(config_id)
        except OSError:
            return False

    def _report(self, config_id, problem):
        if problem != self._problems.get(config_id):
            if problem:
                logger.error("Config %s.json: %s", config_id, problem)
            else:
                logger.info("Config %s.json: the problem above is over", config_id)
        self._problems[config_id] = problem

    def _save(self, config_id):
        with self._file_lock:
            if self._changed_on_disk(config_id):
                self._reload(config_id)
            with self._data_lock:
                if config_id not in self._unsaved:
                    return
                text = json.dumps(self._configs[config_id], indent=4)
                keys = self._unsaved.pop(config_id)
            try:
                self._write(config_id, text)
            except BaseException:
                with self._data_lock:
                    self._unsaved.setdefault(config_id, set()).update(keys)
                raise
            self._report(config_id, None)

    def _schedule_save(self):
        with self._lock:
            if self._save_timer or self._closed:
                return
            self._save_timer = Timer(self._save_delay, self._timer_flush)
            self._save_timer.daemon = True
            self._save_timer.start()

    def _timer_flush(self):
        with self._lock:
            self._save_timer = None
        if self._flush_all():
            self._schedule_save()

    def _flush_all(self):
        with self._file_lock, self._data_lock:
            pending = list(self._unsaved)
        failed = None
        for config_id in pending:
            try:
                self._save(config_id)
            except Exception as exc:
                reason = getattr(exc, "strerror", None) or exc
                self._report(config_id, f"not saved: {type(exc).__name__}: {reason}")
                failed = exc
            time.sleep(0.001)
        return failed

    def flush(self):
        failed = self._flush_all()
        if failed:
            self._schedule_save()
            raise failed

    def guild_ids(self):
        with self._data_lock:
            return [int(cid) for cid in self._configs if cid.isdigit()]

    def global_keys(self):
        config_id = self._resolve_config_id(None, 'global')
        with self._data_lock:
            return list(self._configs.get(config_id, {}).keys())

    def get(self, ctx, key, default=None, scope='guild'):
        config_id = self._resolve_config_id(ctx, scope)
        with self._data_lock:
            cfg = self._configs.get(config_id, {})
            return cfg.get(key, default)

    def set(self, ctx, key, value, scope='guild'):
        json.dumps({key: value})
        config_id = self._resolve_config_id(ctx, scope)
        with self._data_lock:
            cfg = self._configs.setdefault(config_id, {})
            cfg[key] = value
            self._unsaved.setdefault(config_id, set()).add(key)
        self._schedule_save()

    def rem(self, ctx, key, scope='guild'):
        config_id = self._resolve_config_id(ctx, scope)
        with self._data_lock:
            if config_id in self._configs and key in self._configs[config_id]:
                del self._configs[config_id][key]
                self._unsaved.setdefault(config_id, set()).add(key)
                removed = True
            else:
                removed = False
        if removed:
            self._schedule_save()
        return removed

    def has(self, ctx, key, scope='guild'):
        config_id = self._resolve_config_id(ctx, scope)
        with self._data_lock:
            return key in self._configs.get(config_id, {})

    def get_user(self, ctx, key, default=None):
        return self.get(ctx, key, default, scope='user')

    def set_user(self, ctx, key, value):
        self.set(ctx, key, value, scope='user')

    def update_user(self, ctx, mutate):
        config_id = self._resolve_config_id(ctx, 'user')
        with self._file_lock:
            if self._changed_on_disk(config_id):
                self._reload(config_id)
            with self._data_lock:
                previous = self._configs.get(config_id)
                updated = deepcopy(previous or {})
                result = mutate(updated)
                self._configs[config_id] = updated
                try:
                    self._write(config_id, json.dumps(updated, indent=4))
                except Exception:
                    if previous is None:
                        self._configs.pop(config_id, None)
                    else:
                        self._configs[config_id] = previous
                    raise
                self._unsaved.pop(config_id, None)
                return result

    def rem_user(self, ctx, key):
        return self.rem(ctx, key, scope='user')

    def has_user(self, ctx, key):
        return self.has(ctx, key, scope='user')

    def get_global(self, key, default=None):
        return self.get(None, key, default, scope='global')

    def set_global(self, key, value):
        self.set(None, key, value, scope='global')

    def rem_global(self, key):
        return self.rem(None, key, scope='global')

    def has_global(self, key):
        return self.has(None, key, scope='global')

    def _schedule_reload(self):
        with self._lock:
            if self._closed:
                return
            self._reload_timer = Timer(self._reload_delay, self._timer_reload)
            self._reload_timer.daemon = True
            self._reload_timer.start()

    def _timer_reload(self):
        try:
            self._check_external_changes()
        finally:
            self._schedule_reload()

    def _reload(self, config_id):
        path = self._path(config_id)
        try:
            signature = _signature(path)
            data = _read_document(path)
        except (OSError, ValueError) as exc:
            self._report(config_id, f"external change not loaded, and the next save replaces it: {exc}")
            return
        with self._data_lock:
            current = self._configs.get(config_id, {})
            for key in self._unsaved.get(config_id, ()):
                if key in current:
                    data[key] = current[key]
                else:
                    data.pop(key, None)
            self._configs[config_id] = data
        self._signatures[config_id] = signature
        self._report(config_id, None)
        logger.info("Loaded %s.json after an external change", config_id)

    def _check_external_changes(self):
        for fname in os.listdir(self.config_dir):
            if fname.endswith('.json'):
                with self._file_lock:
                    if self._changed_on_disk(fname[:-5]):
                        self._reload(fname[:-5])

    def shutdown(self):
        with self._lock:
            self._closed = True
            for timer in (self._save_timer, self._reload_timer):
                if timer:
                    timer.cancel()
            self._save_timer = self._reload_timer = None
        self._flush_all()
