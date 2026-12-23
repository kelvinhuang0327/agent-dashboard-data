from tools.desk_snapshot import package
from tools.desk_inbox_bridge import _safe_event


def test_snapshot_preserves_owner_action_without_changing_versions():
    from tools.desk_snapshot import load_data, safe
    from tools.desk_snapshot import ROOT, digest, sections
    raw = load_data(safe(ROOT / 'data/dashboard.json'))
    rows = {r['id']: r for r in raw['decisions']}
    actual = package()['snapshot']['decisions']
    for item in actual:
        original = rows[item['id']]
        assert item.get('owner_action_required') == original.get('owner_action_required')
        assert item['version'] == digest([item['id'], sections(original, rows)])


def test_imported_reports_identify_task_in_all_states():
    base = dict(task_id='T42', attempt=1, repo='Example', source_provider='codex', actor='worker', executor='worker', observed_at='2026-12-20T10:00:00Z', published_at='2026-12-20T10:00:00Z', revision=None, scope='scope')
    for state in ('FAILED', 'NOT_RUN', 'REPORTED'):
        assert 'T42' in _safe_event(dict(base, state=state))['summary']


def test_four_platform_inbox_reports_keep_distinct_projected_names(tmp_path):
    from tools.desk_report_inbox import append_once, normalize_report
    from tools.desk_inbox_bridge import inbox_events
    from tools.desk_handoffs import collect
    from tools.desk_task_projection import project
    from tools.desk_snapshot import package
    for index, provider in enumerate(('codex', 'claude', 'gemini', 'dot')):
        row = dict(repo='ExampleRepo', task_id=f'TASK-{index}', attempt=1,
                   revision='a' * 40, scope='scope-v1', source_provider=provider,
                   actor='worker', executor='worker', observed_at='2026-12-20T10:00:00+08:00',
                   source_ref=f'report:task-{index}', state='REPORTED', summary='private')
        append_once(tmp_path / 'task-reports.jsonl', normalize_report(row, '2026-12-20T10:02:00+08:00'))
    events = inbox_events(tmp_path, {'ExampleRepo'})
    assert len(events) == 4
    feed = collect({'workspace': str(tmp_path), 'repos': ['ExampleRepo'], 'inbox': True},
                   {**package()['snapshot']['reports'], 'tasks': {}}, private_dir=tmp_path)
    rows = project(feed)['rows']
    assert len(rows) == 4
    assert len({row['title'] for row in rows}) == 4
    assert {row['provider'] for row in rows} == {'codex', 'claude', 'gemini', 'dot'}
