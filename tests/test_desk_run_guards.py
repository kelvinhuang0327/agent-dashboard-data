import json
from datetime import datetime, timezone
from pathlib import Path

from tools.desk_run_guards import apply_if_present
from tools.desk_task_projection import project

NOW = datetime(2026, 1, 3, 12, tzinfo=timezone.utc)


def setup(tmp_path):
    root = tmp_path / 'guards'
    root.mkdir()
    folder = tmp_path / 'private'
    folder.mkdir(mode=0o700)
    config = folder / 'run-guards.json'
    config.write_text(json.dumps({'format': 1, 'repo': 'ExampleRepo', 'root': str(root), 'lookback_days': 30}))
    config.chmod(0o600)
    return root, folder


def record(root, code, outcome=None, day='20260103', **fields):
    d = root / ('run-guard-' + day) / code
    d.mkdir(parents=True)
    (d / 'owner.json').write_text(json.dumps({'code': code, 'created_at': day[:4] + '-' + day[4:6] + '-' + day[6:] + 'T10:00:00+00:00', 'goal': 'private goal', 'branch': 'private-branch'}))
    if outcome is not None:
        done = {'code': code, 'finished_at': day[:4] + '-' + day[4:6] + '-' + day[6:] + 'T11:00:00+00:00', 'outcome': outcome, 'reason': 'private reason', 'next_step': 'next action', 'result': '/private/secret'}
        done.update(fields)
        (d / 'DONE').write_text(json.dumps(done))
    return d


def test_outcomes_and_privacy(tmp_path):
    root, folder = setup(tmp_path)
    for code, outcome in [('A', 'COMPLETED'), ('B', 'PARTIAL'), ('C', 'BLOCKED'), ('D', 'FAILED'), ('E', '')]:
        record(root, code, outcome)
    record(root, 'F', 'BLOCKED', next_step=None)
    record(root, 'G')
    feed = {'rows': [{'repo': 'ExampleRepo', 'code': 'A', 'title': 'A', 'state': 'registered', 'offline': True, 'until': '2025-01-01T00:00:00+00:00'}], 'repos': [], 'warnings': []}
    result = apply_if_present(feed, folder, NOW)
    rows = {r['code']: r for r in result['rows']}
    assert {k: r['state'] for k, r in rows.items()} == {'A': 'reported', 'B': 'reported', 'C': 'blocked', 'D': 'failed', 'E': 'registered', 'F': 'incomplete', 'G': 'registered'}
    assert rows['A']['offline'] is False and rows['A']['until'] is None
    assert '收尾結果：部分完成' in rows['B']['note'] and 'private reason' in rows['B']['note']
    assert '缺少 outcome' in rows['E']['note'] and '尚無收尾紀錄' in rows['G']['note']
    shared = json.dumps(project(result), ensure_ascii=False)
    for value in ['private goal', 'private reason', 'private-branch', '/private/secret']:
        assert value not in shared
    assert '/private/secret' not in json.dumps(result)


def test_latest_existing_and_multiple_days(tmp_path):
    root, folder = setup(tmp_path)
    record(root, 'A', 'FAILED', day='20260102')
    record(root, 'A', 'COMPLETED')
    record(root, 'B', 'FAILED')
    record(root, 'C', 'COMPLETED')
    feed = {'rows': [{'repo': 'ExampleRepo', 'code': 'B', 'state': 'reported', 'observed': '2026-01-03T11:30:00+00:00'}, {'repo': 'ExampleRepo', 'code': 'C', 'state': 'accepted'}, {'repo': 'Other', 'code': 'A', 'state': 'registered'}], 'repos': ['Other'], 'warnings': []}
    result = apply_if_present(feed, folder, NOW)
    assert result['rows'][:3] == feed['rows']
    a = result['rows'][3]
    assert a['state'] == 'reported' and a['timeline'][0]['state'] == 'FAILED'
    assert a['timeline'][0]['attempt'] is None
    assert apply_if_present(feed, folder, NOW) == result


def test_bad_records_locks_and_missing_config(tmp_path):
    root, folder = setup(tmp_path)
    feed = {'rows': [], 'repos': [], 'warnings': []}
    for name in ('pr-42', 'branch-test', 'output-test'):
        record(root, name, 'COMPLETED')
    bad = record(root, 'BAD', 'COMPLETED')
    (bad / 'DONE').write_text('{')
    mismatch = record(root, 'MISMATCH', 'COMPLETED')
    (mismatch / 'DONE').write_text(json.dumps({'code': 'WRONG', 'finished_at': '2026-01-03T11:00:00+00:00'}))
    record(root, 'TIME', 'FAILED', finished_at='yesterday')
    good = record(root, 'LINK', 'FAILED')
    (good / 'DONE').unlink()
    (good / 'DONE').symlink_to(bad / 'owner.json')
    result = apply_if_present(feed, folder, NOW)
    assert all(name not in {r['code'] for r in result['rows']} for name in ('MISMATCH', 'TIME', 'pr-42', 'branch-test', 'output-test'))
    assert len(result['warnings']) == 4
    (folder / 'run-guards.json').unlink()
    assert apply_if_present(feed, folder, NOW) is feed


def test_cache_reloads_changed_files_and_recent_only(tmp_path):
    root, folder = setup(tmp_path)
    old = record(root, 'OLD', day='20260101')
    recent = record(root, 'NEW')
    feed = {'rows': [], 'repos': [], 'warnings': []}
    assert [r['code'] for r in apply_if_present(feed, folder, NOW)['rows']] == ['NEW']
    (recent / 'DONE').write_text(json.dumps({'code': 'NEW', 'finished_at': '2026-01-03T11:00:00+00:00', 'outcome': 'FAILED'}))
    (old / 'DONE').write_text(json.dumps({'code': 'OLD', 'finished_at': '2026-01-01T11:00:00+00:00', 'outcome': 'COMPLETED'}))
    rows = {r['code']: r['state'] for r in apply_if_present(feed, folder, NOW)['rows']}
    assert rows == {'OLD': 'reported', 'NEW': 'failed'}


def test_private_goal_identical_to_identity_is_not_shared(tmp_path):
    root, folder = setup(tmp_path)
    d = record(root, 'private-goal', 'COMPLETED')
    owner = json.loads((d / 'owner.json').read_text())
    owner['goal'] = 'private-goal'
    (d / 'owner.json').write_text(json.dumps(owner))
    result = apply_if_present({'rows': [], 'repos': [], 'warnings': []}, folder, NOW)
    assert len(result['rows']) == 1
    assert project(result)['rows'] == []
