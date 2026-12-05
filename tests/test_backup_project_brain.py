"""A Brain inside a project directory: back up `.urdyn/`, restore it in place,
never move, read or rewrite a project file."""
import json
import os
import subprocess

import pytest

from urdyn import Urdyn
from urdyn.backup import BackupError, create_backup, in_project, recover_interrupted_restore, restore_backup


def _areas(root):
    return root.parent / ('.' + root.name + '.stage'), root.parent / ('.' + root.name + '.rollback')


def _project(tmp_path, profile='general'):
    root = tmp_path / 'osteria'
    root.mkdir()
    (root / 'menu.md').write_text('# Menu\n\nTagliatelle al ragù.\n')
    (root / 'src').mkdir()
    (root / 'src' / 'app.py').write_text('print("ciao")\n')
    brain = Urdyn.create(root, profile)
    brain.remember('Il pane arriva alle sei.', kind='note')
    return root, brain


def _snapshot(root):
    """Every project file outside .urdyn with its bytes and inode."""
    out = {}
    for path in sorted(root.rglob('*')):
        relative = path.relative_to(root).as_posix()
        if relative.split('/')[0] in {'.urdyn', '.git'} or not path.is_file():
            continue
        out[relative] = (path.read_bytes(), path.stat().st_ino)
    return out


def test_backup_and_restore_in_place_keep_project_files(tmp_path):
    root, brain = _project(tmp_path)
    archive = tmp_path / 'osteria.zip'
    assert in_project(root)
    assert json.loads(create_backup(root, archive))['files'] == ['.urdyn/manifest.json', '.urdyn/memory.db']
    brain.remember('Il forno si pulisce il lunedì.', kind='note')
    before = _snapshot(root)
    result = json.loads(restore_backup(root, archive))
    assert result['restored'] and result['layout'] == 'project' and result['previous_brain_retained']
    assert _snapshot(root) == before  # same bytes, same inodes: nothing moved
    restored = Urdyn.open(root)
    texts = [m.content for m in restored.state()]
    assert 'Il pane arriva alle sei.' in texts and 'Il forno si pulisce il lunedì.' not in texts
    stage, rollback = _areas(root)
    assert result['previous_brain'] == str(rollback / '.urdyn')
    previous = Urdyn.open(rollback)
    assert 'Il forno si pulisce il lunedì.' in [m.content for m in previous.state()]
    assert not stage.exists()
    assert sorted(p.name for p in root.iterdir()) == ['.gitignore', '.urdyn', 'menu.md', 'src']


def test_a_second_restore_waits_for_the_previous_brain_to_be_cleared(tmp_path):
    root, _ = _project(tmp_path)
    archive = tmp_path / 'osteria.zip'
    create_backup(root, archive)
    restore_backup(root, archive)
    with pytest.raises(BackupError, match='rollback'):
        restore_backup(root, archive)


def test_restore_into_a_project_that_lost_its_brain(tmp_path):
    root, _ = _project(tmp_path)
    archive = tmp_path / 'osteria.zip'
    create_backup(root, archive)
    import shutil
    shutil.rmtree(root / '.urdyn')
    before = _snapshot(root)
    result = json.loads(restore_backup(root, archive))
    assert result['previous_brain_retained'] is False and not _areas(root)[1].exists()
    assert _snapshot(root) == before
    assert [m.content for m in Urdyn.open(root).state()] == ['Il pane arriva alle sei.']


def test_restore_areas_are_ignored_by_git(tmp_path):
    """Even when the project's parent is itself a Git work tree."""
    if subprocess.run(['git', '--version'], capture_output=True).returncode != 0:
        pytest.skip('git not available')
    subprocess.run(['git', 'init', '-q', str(tmp_path)], check=True)
    root, _ = _project(tmp_path)
    archive = tmp_path / 'osteria.zip'
    create_backup(root, archive)
    restore_backup(root, archive)
    status = subprocess.run(['git', '-C', str(root), 'status', '--porcelain', '--untracked-files=all'],
                            capture_output=True, text=True, check=True).stdout
    assert '.urdyn' not in status and '.osteria.' not in status and 'osteria/menu.md' in status


def test_derived_files_are_not_archived_and_journals_refuse(tmp_path):
    root, _ = _project(tmp_path, 'dev')
    (root / '.urdyn' / 'watcher.json').write_text('{}')
    (root / '.urdyn' / 'semantic_index.db').write_bytes(b'derived')
    archive = tmp_path / 'dev.zip'
    assert '.urdyn/watcher.json' not in json.loads(create_backup(root, archive))['files']
    (root / '.urdyn' / 'memory.db-wal').write_bytes(b'')
    with pytest.raises(BackupError, match='in use'):
        create_backup(root, tmp_path / 'dev2.zip')


def test_running_watcher_refuses(tmp_path):
    fcntl = pytest.importorskip('fcntl')
    root, _ = _project(tmp_path, 'dev')
    fd = os.open(root / '.urdyn' / 'watcher.lock', os.O_RDWR | os.O_CREAT, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(BackupError, match='urdyn watch stop'):
            create_backup(root, tmp_path / 'w.zip')
    finally:
        os.close(fd)


def test_restore_never_replaces_another_brain_in_a_project(tmp_path):
    root, _ = _project(tmp_path)
    other = Urdyn.create(tmp_path / 'other', 'general')
    archive = tmp_path / 'other.zip'
    create_backup(other.path, archive)
    with pytest.raises(BackupError, match='different Brain'):
        restore_backup(root, archive)
    assert not any(area.exists() for area in _areas(root))


def test_interrupted_restore_is_recovered(tmp_path):
    root, _ = _project(tmp_path)
    # simulate a crash after .urdyn moved aside and before the new one moved in
    rollback = _areas(root)[1]
    rollback.mkdir()
    os.replace(root / '.urdyn', rollback / '.urdyn')
    recover_interrupted_restore(root)
    assert [m.content for m in Urdyn.open(root).state()] == ['Il pane arriva alle sei.']


def test_a_brain_directory_still_restores_as_a_whole(tmp_path):
    brain = Urdyn.create(tmp_path / 'brain', 'general')
    brain.remember('Nota.', kind='note')
    archive = tmp_path / 'b.zip'
    create_backup(brain.path, archive)
    assert not in_project(brain.path)
    result = json.loads(restore_backup(brain.path, archive))
    assert result['restored'] and 'layout' not in result
