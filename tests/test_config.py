"""Persistence failure and file-mode checks against real temporary files."""
import json
import os
import stat
from pathlib import Path

import pytest


def disk(config, name='global'):
    return json.loads((Path(config.config_dir) / f'{name}.json').read_text())


def test_mutating_a_loaded_list_then_setting_it_persists(config, config_factory):
    """Catches: Config.set skipping the write when the value compares equal to a mutated reference."""
    config.set(7, 'admins', [1])
    config.flush()
    reopened = config_factory(Path(config.config_dir))
    admins = reopened.get(7, 'admins')
    admins.append(2)
    # get returns a reference: equality-based "unchanged" checks in set lose this write.
    reopened.set(7, 'admins', admins)
    reopened.flush()
    assert disk(reopened, '7') == {'admins': [1, 2]}


def test_failed_replace_preserves_disk_and_pending_write(config, monkeypatch):
    """Catches: a failed write dropping the pending change, damaging the old file, or leaving a .tmp."""
    config.set_global('value', 'old')
    config.flush()
    config.set_global('value', 'new')
    with monkeypatch.context() as patch:
        def fail(*args):
            raise OSError('disk failure')
        patch.setattr('core.config.os.replace', fail)
        with pytest.raises(OSError, match='disk failure'):
            config.flush()
    assert disk(config) == {'value': 'old'}
    assert not list(Path(config.config_dir).glob('*.tmp'))
    config.flush()
    assert disk(config) == {'value': 'new'}


@pytest.mark.skipif(os.name == 'nt', reason='POSIX file modes')
def test_secret_modes_are_tightened_before_writing_even_a_stale_temp_file(
        tmp_path, config_factory, monkeypatch):
    """Catches: the token written before the file is 0600, or the config directory left group/world readable."""
    directory = tmp_path / 'configs'
    directory.mkdir(mode=0o755)
    config = config_factory(directory)
    stale = directory / 'global.json.tmp'
    stale.write_text('{}')
    stale.chmod(0o644)
    real_dump = json.dump
    observed = []

    def inspect_write(value, stream, **kwargs):
        observed.append(stat.S_IMODE(os.fstat(stream.fileno()).st_mode))
        return real_dump(value, stream, **kwargs)

    monkeypatch.setattr('core.config.json.dump', inspect_write)
    config.set_global('discord_token', 'test-secret')
    config.flush()
    assert observed == [0o600]
    assert stat.S_IMODE(directory.stat().st_mode) == 0o700
    assert stat.S_IMODE((directory / 'global.json').stat().st_mode) == 0o600
    assert not stale.exists()


def test_live_reload_survives_undecodable_file_and_picks_up_later_edit(config):
    """Catches: invalid UTF-8 or non-object JSON breaking live settings or blocking later edits."""
    # A UnicodeDecodeError used to escape the reload callback and stop the timer for good.
    path = Path(config.config_dir) / '7.json'

    stamps = iter(range(10, 100, 10))

    def edit(content):
        # Strictly newer mtimes: reload only rereads files that changed.
        path.write_bytes(content)
        os.utime(path, (path.stat().st_mtime + next(stamps),) * 2)
        config._reload_timer.function()

    edit(json.dumps({'admins': [1]}).encode())
    assert config.get(7, 'admins') == [1]
    edit(b'[]')
    assert config.get(7, 'admins') == [1]
    timer = config._reload_timer
    edit(b'\xff\xfe not utf-8')
    assert config._reload_timer is not timer
    edit(json.dumps({'admins': [2]}).encode())
    assert config.get(7, 'admins') == [2]


def test_busy_guild_does_not_postpone_other_settings(config):
    """Catches: unrelated edits continually resetting the save deadline and losing settings on a crash."""
    config.set_global('value', 'saved')
    deadline = config._save_timer
    config.set(7, 'count', 1)
    config.set(7, 'count', 2)
    if not deadline.cancelled:
        deadline.function()
    assert disk(config)['value'] == 'saved'
    assert disk(config, '7')['count'] == 2
