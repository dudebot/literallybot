import os, json
from threading import Timer, Lock

DIR_MODE = 0o700
FILE_MODE = 0o600


def _harden(path, mode):
    try:
        os.chmod(path, mode)
    except OSError:
        pass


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
        _harden(self.config_dir, DIR_MODE)
        self._configs = {}
        self._dirty_configs = set()
        self._file_mtimes = {}
        self._save_timer = None
        self._reload_timer = None
        self._save_delay = 5.0
        self._reload_delay = 2.0
        self._lock = Lock()
        self._data_lock = Lock()
        self._load_all()
        self._schedule_reload()

    def _load_all(self):
        for fname in os.listdir(self.config_dir):
            if not fname.endswith('.json'):
                continue
            path = os.path.join(self.config_dir, fname)
            data = _read_document(path)
            config_id = fname[:-5]
            self._configs[config_id] = data
            self._file_mtimes[config_id] = os.path.getmtime(path)

        if 'global' not in self._configs:
            self._configs['global'] = {}
            self._immediate_save('global')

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

    def _immediate_save(self, config_id):
        fname = f'{config_id}.json'
        path = os.path.join(self.config_dir, fname)
        temp_path = path + '.tmp'

        try:
            fd = os.open(temp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, FILE_MODE)
            with os.fdopen(fd, 'w', encoding='utf-8') as f:
                try:
                    os.fchmod(f.fileno(), FILE_MODE)
                except (OSError, AttributeError):
                    pass
                json.dump(self._configs.get(config_id, {}), f, indent=4)

            os.replace(temp_path, path)
            _harden(path, FILE_MODE)

            self._file_mtimes[config_id] = os.path.getmtime(path)

        except Exception as e:
            if os.path.exists(temp_path):
                try:
                    os.remove(temp_path)
                except:
                    pass
            raise e

    def _schedule_save(self):
        with self._lock:
            if self._save_timer:
                return
            self._save_timer = Timer(self._save_delay, self._timer_flush)
            self._save_timer.daemon = True
            self._save_timer.start()

    def _timer_flush(self):
        with self._lock:
            self._save_timer = None
            self._flush_all()

    def _flush_all(self):
        with self._data_lock:
            for config_id in list(self._dirty_configs):
                self._immediate_save(config_id)
                self._dirty_configs.discard(config_id)

    def flush(self):
        with self._lock:
            if self._save_timer:
                self._save_timer.cancel()
                self._save_timer = None
            self._flush_all()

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
        config_id = self._resolve_config_id(ctx, scope)
        with self._data_lock:
            cfg = self._configs.setdefault(config_id, {})
            cfg[key] = value
            self._dirty_configs.add(config_id)
        self._schedule_save()

    def rem(self, ctx, key, scope='guild'):
        config_id = self._resolve_config_id(ctx, scope)
        with self._data_lock:
            if config_id in self._configs and key in self._configs[config_id]:
                del self._configs[config_id][key]
                self._dirty_configs.add(config_id)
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
        from copy import deepcopy
        config_id = self._resolve_config_id(ctx, 'user')
        with self._lock:
            with self._data_lock:
                previous = self._configs.get(config_id)
                updated = deepcopy(previous or {})
                result = mutate(updated)
                self._configs[config_id] = updated
                try:
                    self._immediate_save(config_id)
                except Exception:
                    if previous is None:
                        self._configs.pop(config_id, None)
                    else:
                        self._configs[config_id] = previous
                    raise
                self._dirty_configs.discard(config_id)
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
            if self._reload_timer:
                self._reload_timer.cancel()
            self._reload_timer = Timer(self._reload_delay, self._timer_reload)
            self._reload_timer.daemon = True
            self._reload_timer.start()

    def _timer_reload(self):
        try:
            with self._lock:
                self._check_external_changes()
        finally:
            self._schedule_reload()

    def _merge_configs(self, config_id, external_data):
        with self._data_lock:
            self._configs[config_id] = external_data.copy()
            self._dirty_configs.discard(config_id)

    def _check_external_changes(self):
        for fname in os.listdir(self.config_dir):
            if not fname.endswith('.json'):
                continue

            config_id = fname[:-5]
            path = os.path.join(self.config_dir, fname)

            try:
                current_mtime = os.path.getmtime(path)

                is_new = config_id not in self._file_mtimes
                is_modified = not is_new and current_mtime > self._file_mtimes[config_id]

                if is_new or is_modified:
                    external_data = _read_document(path)

                    self._merge_configs(config_id, external_data)

                    self._file_mtimes[config_id] = current_mtime

                    action = "Loaded new" if is_new else "Reloaded"
                    print(f"[Config] {action} {config_id}.json due to external changes")

            except (OSError, ValueError) as e:
                print(f"[Config] Error reloading {config_id}.json: {e}")

    def shutdown(self):
        with self._lock:
            if self._save_timer:
                self._save_timer.cancel()
                self._save_timer = None
            if self._reload_timer:
                self._reload_timer.cancel()
                self._reload_timer = None
            self._flush_all()
