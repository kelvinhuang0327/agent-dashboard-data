"""Synthetic records only: no real planner names, paths or prompts."""
import json
import os
import subprocess
from datetime import datetime, timedelta, timezone

import pytest

import tools.desk_task_queue as task_queue
from tools.desk_run_guards import apply_if_present
from tools.desk_snapshot import html, package
from tools.desk_task_queue import load_if_present

NOW = datetime(2026, 1, 3, 12, tzinfo=timezone.utc)
DAY = '20260103'
PROMPT = '''/fable-method

{title}
使用一般模式。

msa_start() (
    exit 1
)
msa_start {start} --goal g --check-only

msa_start {start} --goal g

為什麼要做
{why}
'''


@pytest.fixture
def board(tmp_path):
    return Board(tmp_path)


class Board:
    def __init__(self, tmp_path):
        self.repo = tmp_path / 'Example'
        self.root = self.repo / '.task-data' / '_scratch'
        self.root.mkdir(parents=True)
        (self.root / 'planner-claims').mkdir()
        self.folder = tmp_path / 'private'
        self.folder.mkdir(mode=0o700)
        self.write(self.folder / 'run-guards.json', {'format': 1, 'repo': 'Example', 'root': str(self.root),
                                                     'lookback_days': 30})
        self.stamp = NOW.timestamp()

    def write(self, file, value):
        file.write_text(json.dumps(value))
        file.chmod(0o600)

    def claim(self, code, issuer='規劃甲', goal='', topic='', at='2026-01-03T09:00:00+00:00', released=False):
        base = {'code': code, 'claimant': issuer, 'time': at}
        events = [{**base, 'action': 'claim', 'goal': goal, 'recipient': topic, 'draft': None}]
        if released:
            events.append({**base, 'action': 'release'})
        (self.root / 'planner-claims' / f'{code}.json').write_text(json.dumps({'events': events}))

    def draft(self, code, start, title='題目', why='因為需要。', age=0, text=None):
        folder = self.root / f'next-round-{DAY}'
        folder.mkdir(exist_ok=True)
        file = folder / f'{code.lower()}.txt'
        file.write_text(PROMPT.format(title=title, start=start, why=why) if text is None else text)
        os.utime(file, (self.stamp - age, self.stamp - age))
        return file

    def run(self, code, outcome=None, at='2026-01-03T10:00:00+00:00', finished='2026-01-03T11:00:00+00:00',
            progress=None, owner=None, **done):
        folder = self.root / f'run-guard-{DAY}' / code
        folder.mkdir(parents=True)
        record = {'code': code, 'created_at': at, 'goal': '', 'conversation_id': 'codex:0123456789ab', **(owner or {})}
        (folder / 'owner.json').write_text(json.dumps(record))
        if outcome is not None:
            (folder / 'DONE').write_text(json.dumps({'code': code, 'finished_at': finished, 'outcome': outcome, **done}))
        if progress is not None:
            output = self.root / f'{code}-{DAY}'
            output.mkdir()
            (output / 'progress.md').write_text('x')
            for item in (output / 'progress.md', output):
                os.utime(item, (self.stamp - progress, self.stamp - progress))

    def merged(self, *subjects):
        env = {'PATH': '/usr/bin:/bin', 'HOME': str(self.repo), 'GIT_CONFIG_NOSYSTEM': '1'}

        def git(*args):
            subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@example.invalid', '-C', str(self.repo), *args],
                           check=True, capture_output=True, env=env)
        git('init', '-q', '-b', 'main')
        for subject in subjects:
            git('commit', '-q', '--allow-empty', '-m', subject)
        git('update-ref', 'refs/remotes/origin/main', 'HEAD')

    def load(self, rows=()):
        apply_if_present({'rows': [], 'repos': [], 'warnings': []}, self.folder, NOW)
        return load_if_present(self.folder, NOW, rows)

    def row(self, code, rows=()):
        return next(r for r in self.load(rows)['rows'] if r['code'] == code)


def test_absent_sources_leave_the_board_unchanged(tmp_path, board):
    empty = tmp_path / 'other'
    empty.mkdir(mode=0o700)
    assert load_if_present(empty, NOW) is None
    (board.root / 'planner-claims').rmdir()
    assert load_if_present(board.folder, NOW) is None


def test_ready_prompt_has_issuer_content_and_owner_step(board):
    board.claim('ABC1', issuer='規劃甲', topic='新題')
    board.draft('ABC1', 'abc1-do-work', title='ABC1｜做一件事', why='現在太慢。')
    row = board.row('ABC1')
    assert (row['state'], row['who'], row['issuer']) == ('unstarted', 'owner', '規劃甲')
    assert row['title'] == 'ABC1｜做一件事' and row['why'] == '現在太慢。' and row['start'] == 'abc1-do-work'
    assert row['content'].startswith('/fable-method') and row['run'] == ''


def test_claim_without_prompt_waits_for_the_planner(board):
    board.claim('ABC2', topic='只有題目')
    row = board.row('ABC2')
    assert (row['state'], row['who'], row['title']) == ('claimed', 'planner', '只有題目')


def test_voided_prompt_and_released_claim_cannot_be_started(board):
    board.claim('OLD1')
    board.draft('OLD1', '', text='這份稿作廢，請改用新版。')
    board.claim('OLD2', released=True)
    board.draft('OLD2', 'old2-work')
    rows = {r['code']: r for r in board.load()['rows']}
    assert rows['OLD1']['state'] == rows['OLD2']['state'] == 'withdrawn'
    assert not rows['OLD1']['content'] and not rows['OLD2']['content']


@pytest.mark.parametrize('how', ['prompt', 'goal', 'code'])
def test_claim_is_joined_to_its_execution(board, how):
    code = 'abc3' if how == 'code' else 'abc3-long-name'
    board.claim('ABC3', goal='Make it_fast' if how == 'goal' else '')
    if how == 'prompt':
        board.draft('ABC3', code)
    board.run(code, progress=60, owner={'goal': 'make-it-fast'} if how == 'goal' else None)
    rows = board.load()['rows']
    assert len(rows) == 1
    assert (rows[0]['run'], rows[0]['state'], rows[0]['platform'], rows[0]['issuer']) == (code, 'running', 'Codex', '規劃甲')


def test_claim_made_after_the_work_is_not_that_work(board):
    board.run('done-before', 'COMPLETED', at='2026-01-03T01:00:00+00:00', finished='2026-01-03T02:00:00+00:00',
              owner={'goal': 'same goal'})
    board.claim('NEW1', goal='same goal')
    rows = {r['code']: r for r in board.load()['rows']}
    assert rows['NEW1']['state'] == 'claimed' and rows['done-before']['state'] == 'done'


def test_quiet_task_is_checked_not_declared_dead(board):
    board.run('slow', progress=3 * 3600, at='2026-01-03T01:00:00+00:00')
    row = board.row('slow')
    assert (row['state'], row['who']) == ('quiet', 'check')


@pytest.mark.parametrize('outcome,state', [('PARTIAL', 'partial'), ('BLOCKED', 'blocked'), ('FAILED', 'failed')])
@pytest.mark.parametrize('next_by,who', [('owner', 'owner'), ('agent', 'agent'), (None, 'agent')])
def test_unfinished_work_names_who_acts_next(board, outcome, state, next_by, who):
    board.run('stop', outcome, next_by=next_by, next_step='接著做第二步', reason='缺資料')
    row = board.row('stop')
    assert (row['state'], row['who'], row['action'], row['reason']) == (state, who, '接著做第二步', '缺資料')


def test_missing_next_step_is_said_plainly(board):
    board.run('stop', 'PARTIAL', reason='partial', next_by='agent')
    row = board.row('stop')
    assert row['action'] == '結案紀錄沒有寫下一步。' and row['reason'] == ''


def test_successor_replaces_the_old_action_and_inherits_the_issuer(board):
    board.claim('CHN1', issuer='規劃乙')
    board.draft('CHN1', 'chain', title='CHN1｜原題')
    board.run('chain', 'BLOCKED', next_by='owner', next_step='舊動作')
    board.run('chain-c2', progress=60, owner={'continued_from': 'chain', 'goal': 'g'})
    rows = {r['run']: r for r in board.load()['rows']}
    assert (rows['chain']['state'], rows['chain']['who'], rows['chain']['successor']) == ('superseded', '', 'chain-c2')
    second = rows['chain-c2']
    assert (second['issuer'], second['inherited'], second['title'], second['parent']) == ('規劃乙', True, 'CHN1｜原題', 'chain')
    assert rows['chain']['inherited'] is False


@pytest.mark.parametrize('what', ['heir', 'merged', 'done'])
def test_prompt_whose_previous_attempt_moved_on_asks_to_check_first(board, what):
    board.run('base', 'COMPLETED' if what == 'done' else 'PARTIAL', at='2026-01-03T01:00:00+00:00',
              finished='2026-01-03T11:00:00+00:00', owner={'branch': 'v2/base'})
    board.claim('NEXT', at='2026-01-03T09:00:00+00:00')
    board.draft('NEXT', 'base-c2 --continue-of base')
    if what == 'heir':
        board.run('base-other', progress=60, at='2026-01-03T10:00:00+00:00', owner={'continued_from': 'base'})
    if what == 'merged':
        board.merged('Merge pull request #5 from someone/v2/base')
    row = board.row('NEXT')
    assert (row['state'], row['start'], row['parent'], row['stale']) == ('unstarted', 'base-c2', 'base', True)
    assert {'heir': 'base-other', 'merged': 'PR #5', 'done': '前一棒已完成'}[what] in row['action']


def test_prompt_written_after_the_previous_attempt_ended_is_ready(board):
    board.run('base', 'COMPLETED', at='2026-01-03T01:00:00+00:00', finished='2026-01-03T02:00:00+00:00')
    board.claim('NEXT', at='2026-01-03T09:00:00+00:00')
    board.draft('NEXT', 'base-c2 --continue-of base')
    row = board.row('NEXT')
    assert row['action'] == '貼到新對話開工。' and row['stale'] is False


def test_continuation_loop_does_not_hang(board):
    board.run('a', progress=60, owner={'continued_from': 'b'})
    board.run('b', progress=60, owner={'continued_from': 'a'})
    assert {r['issuer'] for r in board.load()['rows']} == {'未記錄'}


def test_finished_work_asks_only_for_an_unmerged_open_pull_request(board):
    for number in (7, 8, 9):
        board.run(f'pr{number}', 'COMPLETED', result=str(number))
    board.merged('Merge pull request #7 from someone/branch-7')
    closed = {'kind': 'pr', 'repo': 'Example', 'code': 'pr-8', 'pr_state': 'closed'}
    rows = {r['code']: r for r in board.load([closed])['rows']}
    assert [rows[f'pr{n}']['who'] for n in (7, 8, 9)] == ['', '', 'owner']


def test_merged_branch_without_closing_record_is_not_running(board):
    board.run('open', progress=60, at='2026-01-02T00:00:00+00:00', owner={'branch': 'v2/open'})
    board.merged('Merge pull request #12 from someone/v2/open')
    # The merge must be later than the registration, or a reused branch name would mislead.
    row = board.row('open')
    assert (row['state'], row['pr']) == ('merged', 12)


def test_step_written_before_the_merge_is_marked_outdated(board):
    board.run('late', 'PARTIAL', next_by='owner', next_step='等 CI', result='15')
    board.merged('Merge pull request #15 from someone/late')
    row = board.row('late')
    assert row['stale'] is True and row['who'] == '' and '可能已過時' in row['action'] and '等 CI' in row['action']


def test_damaged_records_are_counted_and_skipped(board):
    board.claim('GOOD')
    (board.root / 'planner-claims' / 'bad.json').write_text('{')
    (board.root / 'planner-claims' / 'empty.json').write_text('{"events": []}')
    link = board.root / 'planner-claims' / 'link.json'
    link.symlink_to(board.root / 'planner-claims' / 'GOOD.json')
    result = board.load()
    assert [r['code'] for r in result['rows']] == ['GOOD']
    assert result['warnings'] == ['認領紀錄有 3 筆無法讀取，沒有列入。']
    # The count must survive a cached second read.
    assert board.load()['warnings'] == result['warnings']


def test_output_folder_outside_the_root_is_never_read(board, tmp_path):
    outside = tmp_path / 'outside'
    outside.mkdir()
    os.utime(outside, (board.stamp, board.stamp))
    board.run('far', at='2026-01-03T01:00:00+00:00', owner={'output_root_path': str(outside)})
    assert board.row('far')['state'] == 'quiet'


def test_changed_draft_and_claim_are_read_again(board):
    board.claim('EDIT', issuer='甲')
    file = board.draft('EDIT', 'edit-work', title='第一版')
    assert board.row('EDIT')['title'] == '第一版'
    file.write_text(PROMPT.format(title='第二版標題', start='edit-work', why='x'))
    os.utime(file, (board.stamp - 1, board.stamp - 1))
    board.claim('EDIT', issuer='乙方規劃')
    row = board.row('EDIT')
    assert (row['title'], row['issuer']) == ('第二版標題', '乙方規劃')
    assert (board.folder / task_queue.CACHE).stat().st_mode & 0o077 == 0


def test_old_records_leave_the_list(board):
    old = (NOW - timedelta(days=task_queue.LOOKBACK_DAYS, hours=1)).isoformat()
    board.claim('PAST', at=old)
    board.run('past-run', 'COMPLETED', at=old, finished=old)
    assert board.load()['rows'] == []


def test_notices_are_newest_first(board):
    folder = board.root / f'next-round-{DAY}'
    folder.mkdir()
    (folder / 'README.md').write_text('# 標題\n\n## 甲｜早上\n\n- 一\n\n## 乙｜中午\n\n- 二\n')
    notices = board.load()['notices']
    assert [n['title'] for n in notices['rows']] == ['乙｜中午', '甲｜早上'] and notices['rows'][0]['body'] == '- 二'


def test_page_code_stays_out_of_the_shared_view():
    assert '共用清單' in html() and '共用清單' not in html(package())
