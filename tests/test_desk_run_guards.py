import json
from datetime import datetime, timezone

import tools.desk_run_guards as run_guards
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


def record(root, code, outcome=None, day='20260103', registration=None, **fields):
    d = root / ('run-guard-' + day) / code
    d.mkdir(parents=True)
    owner = {'code': code, 'created_at': day[:4] + '-' + day[4:6] + '-' + day[6:] + 'T10:00:00+00:00', 'goal': 'private goal', 'branch': 'private-branch'}
    owner.update(registration or {})
    (d / 'owner.json').write_text(json.dumps(owner))
    if outcome is not None:
        done = {'code': code, 'finished_at': day[:4] + '-' + day[4:6] + '-' + day[6:] + 'T11:00:00+00:00', 'outcome': outcome, 'reason': 'private reason', 'next_step': 'next action', 'result': '/private/secret'}
        done.update(fields)
        (d / 'DONE').write_text(json.dumps(done))
    return d


def test_outcomes_and_privacy(tmp_path):
    root, folder = setup(tmp_path)
    record(root, 'A', 'COMPLETED')
    record(root, 'B', 'PARTIAL', next_by='owner', reason='partial')
    record(root, 'C', 'BLOCKED', next_by='owner', reason='blocked')
    record(root, 'D', 'FAILED', next_by='owner', reason='failed')
    record(root, 'E', '')
    record(root, 'F', 'BLOCKED', next_step=None, next_by='owner')
    record(root, 'G', 'PARTIAL', next_by='agent')
    feed = {'rows': [{'repo': 'ExampleRepo', 'code': 'A', 'title': 'A', 'state': 'registered', 'offline': True, 'until': '2025-01-01T00:00:00+00:00'}], 'repos': [], 'warnings': []}
    result = apply_if_present(feed, folder, NOW)
    rows = {r['code']: r for r in result['rows']}
    assert {k: r['state'] for k, r in rows.items()} == {'A': 'reported', 'B': 'reported', 'C': 'incomplete', 'D': 'failed', 'E': 'registered', 'F': 'incomplete', 'G': 'reported'}
    assert rows['A']['offline'] is False and rows['A']['until'] is None
    assert '收尾結果：部分完成' in rows['B']['note'] and '原因：缺少原因' in rows['B']['note']
    assert rows['B']['owner_action_required'] is True and rows['B']['next'] == 'next action'
    assert rows['C']['owner_action_required'] is True and rows['C']['next'] == 'next action'
    assert rows['D']['owner_action_required'] is True and rows['D']['next'] == 'next action'
    assert '原因：缺少原因' in rows['C']['note'] and '原因：缺少原因' in rows['D']['note']
    assert rows['F']['owner_action_required'] is False and rows['G']['owner_action_required'] is False
    assert '缺少 outcome' in rows['E']['note'] and rows['G']['state'] == 'reported'
    shared = json.dumps(project(result), ensure_ascii=False)
    for value in ['private goal', 'private reason', 'private-branch', '/private/secret', 'next action']:
        assert value not in shared
    assert '/private/secret' not in json.dumps(result)


def test_owner_actions_exclude_stale_and_keep_uncertain(tmp_path):
    root, folder = setup(tmp_path)
    record(root, 'MERGED', 'PARTIAL', day='20260102', result='42', next_by='owner',
           registration={'branch': 'branch-merged'})
    record(root, 'CONTINUED', 'FAILED', day='20260102', next_by='owner',
           registration={'branch': 'branch-continued'})
    record(root, 'BRANCH', 'BLOCKED', day='20260102', next_by='owner',
           registration={'branch': 'branch-later'})
    record(root, 'UNKNOWN', 'FAILED', day='20260102', result='99', next_by='owner',
           registration={'branch': 'branch-unknown'})
    record(root, 'OPEN_PR', 'PARTIAL', day='20260102', result=43, next_by='owner',
           registration={'branch': 'branch-open'})
    record(root, 'CURRENT', 'BLOCKED', day='20260102', next_by='owner',
           registration={'branch': 'branch-current'})
    record(root, 'FOLLOWUP', day='20260103', registration={
        'branch': 'branch-followup', 'continued_from': 'CONTINUED'})
    record(root, 'LATER', 'COMPLETED', day='20260103', registration={'branch': 'branch-later'})
    feed = {
        'rows': [
            {'repo': 'ExampleRepo', 'code': 'pr-42', 'kind': 'pr', 'origin_kind': 'github_pr',
             'source': 'GitHub PR', 'merged_at': '2026-01-03T09:00:00Z'},
            {'repo': 'ExampleRepo', 'code': 'pr-43', 'kind': 'pr', 'origin_kind': 'github_pr',
             'source': 'GitHub PR', 'merged_at': None},
        ],
        'repos': ['ExampleRepo'], 'warnings': [],
    }
    result = apply_if_present(feed, folder, NOW)
    rows = {r['code']: r for r in result['rows']}
    for code in ('MERGED', 'CONTINUED', 'BRANCH'):
        assert rows[code]['owner_action_required'] is False
        assert '已過時，不列入待本人處理' in rows[code]['note']
    assert 'PR #42 已合併' in rows['MERGED']['note']
    assert '已有後續任務 FOLLOWUP' in rows['CONTINUED']['note']
    assert '同分支有較新的完成紀錄（LATER）' in rows['BRANCH']['note']
    assert rows['UNKNOWN']['owner_action_required'] is True
    assert '未能確認是否已處理' in rows['UNKNOWN']['note']
    assert rows['OPEN_PR']['owner_action_required'] is True
    assert '未能確認是否已處理' not in rows['OPEN_PR']['note']
    assert rows['CURRENT']['owner_action_required'] is True
    owner_total = 6
    listed = sum(row.get('owner_action_required') is True for row in rows.values())
    stale = sum('已過時，不列入待本人處理' in row.get('note', '') for row in rows.values())
    assert owner_total == listed + stale


def test_owner_action_is_kept_unconfirmed_when_source_changes_during_scan(tmp_path, monkeypatch):
    root, folder = setup(tmp_path)
    record(root, 'CHANGED', 'FAILED', next_by='owner', registration={'branch': 'branch-changed'})
    signatures = iter((('before',), ('after',)))
    monkeypatch.setattr(run_guards, '_scan_signature', lambda *_: next(signatures))
    result = apply_if_present({'rows': [], 'repos': [], 'warnings': []}, folder, NOW)
    row = next(item for item in result['rows'] if item['code'] == 'CHANGED')
    assert row['owner_action_required'] is True
    assert '未能確認是否已處理' in row['note']
    assert '收尾紀錄讀取期間有變更' in result['warnings'][0]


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
