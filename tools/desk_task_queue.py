"""Private list of planned tasks: who issued them, what they do, their state and the next action.

Reads three local records under the root that run-guards.json already names:
planner claims (issuer), prompt drafts (content) and run-guard records (execution).
Nothing here enters the shared snapshot. Only the Mac window receives the result.
"""
import json
import os
import re
import stat
import subprocess
import tempfile
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .desk_run_guards import CACHE as RUNS_CACHE
from .desk_run_guards import CONFIG, LOCKS, private_json, timestamp

CACHE = 'task-queue-cache.json'
CACHE_FORMAT = 2
CLAIMS = 'planner-claims'
LOOKBACK_DAYS = 7
QUIET = timedelta(hours=2)
MAX_DRAFT, MAX_CLAIM, MAX_NOTICE = 200_000, 200_000, 2_000_000
NOTICES = 30
PLATFORMS = {'codex': 'Codex', 'claude': 'Claude', 'antigravity': 'Antigravity', 'gemini': 'Gemini'}
START = re.compile(r'^msa_start +(?!--)([A-Za-z0-9._-]+)', re.M)
PARENT = re.compile(r'^msa_start +(?!--).*?--continue-of[ =]+([A-Za-z0-9._-]+)', re.M)
MERGE = re.compile(r'^Merge pull request #(\d+) from [^/\s]+/(\S+)')


def _text(value, limit=400):
    return ' '.join(value.split())[:limit] if isinstance(value, str) else ''


def _goal(value):
    return re.sub(r'[\s_-]+', '-', _text(value, 1000).lower())


def _regular(file, limit):
    """Return the stat of a plain, reasonably small file owned by this user, else None."""
    try:
        found = file.lstat()
    except OSError:
        return None
    if not stat.S_ISREG(found.st_mode) or found.st_uid != os.getuid() or found.st_size > limit:
        return None
    return found


def _draft(text):
    """Title, purpose and start code of one prompt. The full text stays in its file."""
    lines = [line.strip() for line in text.splitlines()]
    title = next((line for line in lines if line and not line.startswith(('/', '```', '#'))), '')
    why = ''
    for index, line in enumerate(lines):
        if re.fullmatch(r'#*\s*為什麼要做[:：]?', line):  # noqa: RUF001
            why = next((item for item in lines[index + 1:] if item), '').lstrip('- ')
            break
    found, parent = START.search(text), PARENT.search(text)
    return {'title': _text(title, 200), 'why': _text(why, 600), 'start': found[1] if found else '',
            'parent': parent[1] if parent else ''}


def _drafts(root, since, old, warnings):
    """Newest draft per code; the file name is the claimed code."""
    files, latest = {}, {}
    for folder in sorted(root.glob('next-round-*')):
        match = re.fullmatch(r'next-round-(\d{8})', folder.name)
        if not match or folder.is_symlink() or not folder.is_dir():
            continue
        for file in folder.glob('*.txt'):
            found = _regular(file, MAX_DRAFT)
            if found is None:
                warnings['draft'] += 1
                continue
            at = datetime.fromtimestamp(found.st_mtime, timezone.utc)
            if at < since:
                continue
            key, sig = str(file.relative_to(root)), [found.st_size, found.st_mtime_ns]
            entry = old.get(key)
            if not isinstance(entry, dict) or entry.get('sig') != sig:
                try:
                    entry = {'sig': sig, **_draft(file.read_text(encoding='utf-8'))}
                except (OSError, UnicodeError):
                    warnings['draft'] += 1
                    continue
            files[key] = entry
            code = file.stem.lower()
            if code not in latest or latest[code]['at'] < at:
                latest[code] = {'file': key, 'at': at, **{k: entry[k] for k in ('title', 'why', 'start', 'parent')}}
    return files, latest


def _claim(text):
    events = json.loads(text)['events']
    last = events[-1]
    claim = next(e for e in reversed(events) if e.get('action') == 'claim')
    if not isinstance(last['code'], str) or not last['code']:
        raise ValueError('code')
    return {'code': last['code'], 'issuer': _text(last.get('claimant'), 80),
            'at': timestamp(last['time']).isoformat(), 'topic': _text(claim.get('recipient'), 200),
            'goal': _text(claim.get('goal'), 200), 'active': last.get('action') == 'claim'}


def _claims(root, since, old, warnings):
    """The last event of each claimed topic. Topics released later are kept as withdrawn."""
    files, rows = {}, []
    for file in sorted((root / CLAIMS).glob('*.json')):
        found = _regular(file, MAX_CLAIM)
        if found is None:
            warnings['claim'] += 1
            continue
        sig, entry = [found.st_size, found.st_mtime_ns], old.get(file.name)
        if not isinstance(entry, dict) or entry.get('sig') != sig:
            try:
                entry = {'sig': sig, 'row': _claim(file.read_text(encoding='utf-8'))}
            except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError, StopIteration):
                entry = {'sig': sig, 'row': None}
        files[file.name] = entry
        if entry['row'] is None:
            warnings['claim'] += 1
            continue
        at = timestamp(entry['row']['at'])
        if at >= since:
            rows.append({**entry['row'], 'at': at})
    return files, rows


def _runs(folder, warnings):
    """Registrations and closings already parsed by desk_run_guards during this read."""
    try:
        files = private_json(folder / RUNS_CACHE)['files']
    except (OSError, ValueError, TypeError, KeyError):
        warnings['run'] += 1
        return {}
    runs = {}
    for key, entry in files.items():
        day, code, name = (key.split('/') + ['', ''])[:3]
        data = entry.get('data') if isinstance(entry, dict) else None
        if name != 'owner.json' or code.startswith(LOCKS) or not isinstance(data, dict):
            continue
        try:
            created = timestamp(data.get('created_at'))
        except (ValueError, TypeError, OverflowError):
            continue
        done = files.get(f'{day}/{code}/DONE')
        done = done.get('data') if isinstance(done, dict) and isinstance(done.get('data'), dict) else None
        previous = runs.get(code)
        # A code can be registered on two days; a closing wins, then the newer registration.
        if previous and (bool(previous['done']), previous['created']) > (bool(done), created):
            continue
        runs[code] = {'owner': data, 'created': created, 'done': done, 'day': day[-8:]}
    return runs


def _merges(root, old):
    """Merged pull requests and branches from the local main history. No network."""
    repo = root.parent.parent
    command = ['/usr/bin/git', '--no-optional-locks', '-c', 'core.fsmonitor=false', '-C', str(repo)]
    ref = 'refs/remotes/origin/main'

    def git(*args):
        return subprocess.run([*command, *args], capture_output=True, text=True, timeout=10, check=True).stdout

    try:
        head = git('rev-parse', '--verify', '--quiet', ref).strip()
        if isinstance(old, dict) and old.get('head') == head and isinstance(old.get('rows'), list):
            return old
        rows = []
        for line in git('log', '--first-parent', '--max-count=1500', '--format=%cI%x00%s', ref).splitlines():
            at, _, subject = line.partition('\0')
            match = MERGE.match(subject)
            if match:
                rows.append([int(match[1]), match[2], at])
        return {'head': head, 'rows': rows}
    except (OSError, ValueError, subprocess.SubprocessError):
        return {'head': '', 'rows': []}


def _activity(root, code, run):
    """Last time the task wrote its progress file or output folder."""
    named = run['owner'].get('output_root_path')
    folder = Path(named) if isinstance(named, str) and named else root / f"{code}-{run['day']}"
    times = [run['created'].timestamp()]
    if folder.parent == root and not folder.is_symlink():
        for item in (folder, folder / 'progress.md'):
            try:
                times.append(item.stat().st_mtime)
            except OSError:
                continue
    return datetime.fromtimestamp(max(times), timezone.utc)


def _notices(root):
    """Latest planner announcements, newest first, from the most recent shared README."""
    for folder in sorted(root.glob('next-round-*'), reverse=True):
        file = folder / 'README.md'
        if not re.fullmatch(r'next-round-\d{8}', folder.name) or _regular(file, MAX_NOTICE) is None:
            continue
        try:
            text = file.read_text(encoding='utf-8')
        except (OSError, UnicodeError):
            continue
        parts = re.split(r'^#{2,3} +', text, flags=re.M)[1:]
        rows = []
        for part in reversed(parts[-NOTICES:]):
            head, _, body = part.partition('\n')
            rows.append({'title': _text(head, 200), 'body': body.strip()[:6000]})
        return {'file': str(file.relative_to(root)), 'rows': rows}
    return {'file': '', 'rows': []}


def _platform(owner):
    value = owner.get('conversation_id')
    name, _, identity = value.partition(':') if isinstance(value, str) else ('', '', '')
    return PLATFORMS.get(name, ''), identity[:8]


def _judge(row, run, successor, merged_branch, merged_numbers, closed, last, now):
    """State, reason and next action. Every value comes from a record, never from a guess."""
    done = run['done'] if run else None
    outcome = done.get('outcome') if done else None
    pr = None
    if done and isinstance(done.get('result'), (str, int)) and str(done['result']).isdecimal():
        pr = int(done['result'])
    reason = _text(done.get('reason'), 600) if done else ''
    if reason.casefold() in ('partial', 'blocked', 'failed', 'completed'):
        reason = ''
    step = _text(done.get('next_step'), 600) if done else ''
    row.update(pr=pr, reason=reason, successor=successor or '', stale=False)
    if run is None:
        if not row['active']:
            return 'withdrawn', '', ''
        if row['start']:
            if row['overtaken']:
                row['stale'] = True
                return 'unstarted', 'owner', f"{row['overtaken']}先向出題者確認還需不需要這份稿。"
            return 'unstarted', 'owner', '貼到新對話開工。'
        return ('withdrawn', '', '稿子沒有開工指令，可能已作廢。') if row['draft'] else (
            'claimed', 'planner', '等出題者交稿。')
    if done is None:
        if successor:
            return 'superseded', '', f'已由 {successor} 接手。'
        if merged_branch:
            row['pr'] = merged_branch
            return 'merged', '', 'PR 已合併，只差結案紀錄。'
        if now - last <= QUIET:
            return 'running', '', '執行中，不用處理。'
        return 'quiet', 'check', '超過 2 小時沒有寫入進度。先看原對話是否還在執行，已中斷再開新對話接續。'
    if outcome == 'COMPLETED':
        if pr and pr not in merged_numbers and pr not in closed:
            return 'done', 'owner', f'PR #{pr} 還沒出現在本機主線，請確認是否合併。'
        return 'done', '', ''
    state = {'PARTIAL': 'partial', 'BLOCKED': 'blocked', 'FAILED': 'failed'}.get(outcome, 'unknown')
    if successor:
        return 'superseded', '', f'已由 {successor} 接手。'
    action = step or reason or '結案紀錄沒有寫下一步。'
    settled = merged_branch or (pr if pr in merged_numbers else None)
    if settled:
        row['stale'] = True
        return state, '', f'PR #{settled} 之後已合併，當時寫的下一步可能已過時：{action}'
    return state, 'owner' if done.get('next_by') == 'owner' else 'agent', action


def _save(folder, value):
    fd, name = tempfile.mkstemp(prefix='.task-queue-cache-', dir=folder)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump(value, stream, ensure_ascii=False)
        os.replace(name, folder / CACHE)
    except BaseException:
        Path(name).unlink(missing_ok=True)
        raise


def load_if_present(folder, now=None, pull_requests=()):
    """Return the private list, or None when this board has no planner records.

    pull_requests: task feed rows; only the closed state of this repo's pull requests is used.
    """
    folder = Path(folder)
    config_file = folder / CONFIG
    if not config_file.exists():
        return None
    config = private_json(config_file)
    root = Path(config['root'])
    if not (root / CLAIMS).is_dir() or root.resolve() != root:
        return None
    now = timestamp(now) if isinstance(now, str) else (now or datetime.now(timezone.utc))
    since = now - timedelta(days=LOOKBACK_DAYS)
    try:
        cache = private_json(folder / CACHE)
        cache = cache if isinstance(cache, dict) and cache.get('root') == str(root) \
            and cache.get('format') == CACHE_FORMAT else {}
    except (OSError, ValueError):
        cache = {}
    warnings = Counter()
    old = cache.get('drafts')
    files, drafts = _drafts(root, since, old if isinstance(old, dict) else {}, warnings)
    known = cache.get('claims')
    claim_files, claims = _claims(root, since, known if isinstance(known, dict) else {}, warnings)
    runs = _runs(folder, warnings)
    merges = _merges(root, cache.get('merges'))
    fresh = {'format': CACHE_FORMAT, 'root': str(root), 'drafts': files, 'claims': claim_files, 'merges': merges}
    if fresh != cache:
        _save(folder, fresh)

    by_goal, by_code, successors = {}, {code.lower(): code for code in runs}, {}
    for code, run in sorted(runs.items(), key=lambda item: item[1]['created']):
        goal = _goal(run['owner'].get('goal'))
        if goal:
            by_goal[goal] = code
        parent = run['owner'].get('continued_from')
        if isinstance(parent, str) and parent:
            successors[parent] = code
    branches = {}
    for number, branch, at in merges['rows']:
        branches.setdefault(branch, (number, at))
    numbers = {row[0] for row in merges['rows']}
    closed = {int(row['code'][3:]) for row in pull_requests
              if isinstance(row, dict) and row.get('kind') == 'pr' and row.get('repo') == config.get('repo')
              and row.get('pr_state') == 'closed' and re.fullmatch(r'pr-\d+', str(row.get('code')))}

    def executed(claim, draft):
        """Prefer the start code in the prompt, then an identical goal, then the same code."""
        if draft and draft['start'] in runs:
            return draft['start']
        found = by_goal.get(_goal(claim['goal'])) or by_code.get(claim['code'].lower())
        # A claim made after the work finished describes a new task, not the old one.
        return found if found and runs[found]['created'] >= claim['at'] - timedelta(minutes=5) else None

    rows, used = {}, {}
    for claim in sorted(claims, key=lambda item: item['at']):
        draft = drafts.get(claim['code'].lower())
        code = executed(claim, draft)
        key = code or 'claim:' + claim['code'].lower()
        previous = rows.get(key)
        rows[key] = {
            'code': claim['code'], 'issuer': claim['issuer'] or '未記錄', 'issued': claim['at'],
            'title': (draft or {}).get('title') or claim['topic'] or claim['goal'],
            'topic': claim['topic'], 'why': (draft or {}).get('why', ''), 'goal': claim['goal'],
            'start': (draft or {}).get('start', ''), 'draft': (draft or {}).get('file', ''),
            'active': claim['active'], 'continues': (draft or {}).get('parent', ''),
            'also': sorted(set((previous or {}).get('also', [])) | ({previous['code']} if previous else set()))}
        used[key] = code
    starts = {draft['start']: (name, draft) for name, draft in drafts.items() if draft['start']}
    for code, run in runs.items():
        if code in rows or run['created'] < since:
            continue
        name, draft = starts.get(code, ('', None))
        rows[code] = {'code': name.upper() or code, 'issuer': '未記錄', 'issued': None,
                      'title': (draft or {}).get('title') or _text(run['owner'].get('goal'), 200) or code,
                      'topic': '', 'why': (draft or {}).get('why', ''), 'goal': _text(run['owner'].get('goal'), 200),
                      'start': code, 'draft': (draft or {}).get('file', ''), 'active': True, 'continues': '', 'also': []}
        used[code] = code

    def ancestor(code):
        """The nearest earlier attempt that has a claim; a continuation rarely gets its own."""
        seen = {code}
        while code in runs:
            code = runs[code]['owner'].get('continued_from')
            if not isinstance(code, str) or code in seen:
                return None
            seen.add(code)
            if code in rows and rows[code]['issued'] is not None:
                return rows[code]
        return None

    def merge_of(code):
        run = runs[code]
        found = branches.get(run['owner'].get('branch')) if isinstance(run['owner'].get('branch'), str) else None
        # An older merge of a reused branch name is not this run's work.
        return found if found and timestamp(found[1]) >= run['created'] else None

    def overtaken(row, parent):
        """What happened to the attempt this prompt continues after the prompt was issued."""
        if parent not in runs or row['issued'] is None:
            return ''
        heir = successors.get(parent)
        if heir and runs[heir]['created'] > row['issued']:
            return f'出題後，前一棒已由 {heir} 接手；'
        merged = merge_of(parent)
        if merged and timestamp(merged[1]) > row['issued']:
            return f'出題後，前一棒的 PR #{merged[0]} 已合併；'
        done = runs[parent]['done']
        try:
            if done and done.get('outcome') == 'COMPLETED' and timestamp(done.get('finished_at')) > row['issued']:
                return '出題後，前一棒已完成；'
        except (ValueError, TypeError, OverflowError):
            pass
        return ''

    result = []
    for row in [row for row in rows.values() if row['issued'] is None]:
        row['source'] = ancestor(row['start'])
    for key, row in rows.items():
        source = row.pop('source', None)
        row['inherited'] = bool(source)
        if source:
            row['issuer'] = source['issuer']
            if row['title'] in (row['goal'], row['start']):
                row['title'] = source['title']
            row['why'] = row['why'] or source['why']
        code = used[key]
        run = runs.get(code) if code else None
        last = _activity(root, code, run) if run and run['done'] is None else None
        merged = merge_of(code) if run else None
        waiting = row.pop('continues')
        row['overtaken'] = '' if run else overtaken(row, waiting)
        state, who, action = _judge(row, run, successors.get(code), merged and merged[0], numbers,
                                    closed, last, now)
        platform, conversation = _platform(run['owner']) if run else ('', '')
        finished = None
        if run and run['done']:
            try:
                finished = timestamp(run['done'].get('finished_at'))
            except (ValueError, TypeError, OverflowError):
                warnings['run'] += 1
        moment = finished or last or (run and run['created']) or row['issued']
        content = ''
        if state in ('unstarted', 'running') and row['draft']:
            # Ended tasks keep only the summary, so each refresh stays small.
            try:
                content = (root / row['draft']).read_text(encoding='utf-8')
            except (OSError, UnicodeError):
                warnings['draft'] += 1
        issued = row.pop('issued')
        row.pop('active')
        row.pop('overtaken')
        row.update(run=code or '', state=state, who=who, action=action, platform=platform,
                   conversation=conversation, content=content,
                   parent=_text(run['owner'].get('continued_from'), 200) if run else waiting,
                   issued=issued.isoformat() if issued else None,
                   started=run['created'].isoformat() if run else None,
                   finished=finished.isoformat() if finished else None,
                   last=last.isoformat() if last else None, moment=moment.isoformat())
        result.append(row)
    result.sort(key=lambda row: row['moment'], reverse=True)
    names = {'claim': '認領紀錄', 'draft': '稿子', 'run': '執行紀錄'}
    return {'format': 1, 'repo': config.get('repo') or '', 'days': LOOKBACK_DAYS, 'rows': result,
            'notices': _notices(root), 'main': merges['head'][:8],
            'warnings': [f'{names[kind]}有 {count} 筆無法讀取，沒有列入。' for kind, count in warnings.items()]}
