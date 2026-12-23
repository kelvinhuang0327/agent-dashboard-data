"""Overlay local run-guard observations on the private task feed."""
import json
import os
import re
import stat
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .desk_rounds import check_id, clean
from .validate import _unique

CONFIG = 'run-guards.json'
CACHE = 'run-guards-cache.json'
LOCKS = ('pr-', 'branch-', 'output-', 'goal-', 'continued-')


def timestamp(value):
    if not isinstance(value, str):
        raise ValueError('timestamp')
    value = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if value.tzinfo is None:
        raise ValueError('timezone')
    return value.astimezone(timezone.utc)


def private_json(path):
    st = path.lstat()
    if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077 or st.st_size > 20_000_000:
        raise ValueError('private file')
    return json.loads(path.read_text(encoding='utf-8'), object_pairs_hook=_unique)


def apply_if_present(feed, folder, now=None):
    folder = Path(folder)
    config_file = folder / CONFIG
    if not config_file.exists() and not config_file.is_symlink():
        return feed
    config = private_json(config_file)
    if (not isinstance(config, dict) or config.get('format') != 1 or
        not isinstance(config.get('root'), str) or not Path(config['root']).is_absolute() or
        not isinstance(config.get('lookback_days'), int) or isinstance(config['lookback_days'], bool) or
        not 1 <= config['lookback_days'] <= 3660):
        raise ValueError('invalid run guard configuration')
    repo = check_id(config.get('repo'))
    root = Path(config['root'])
    if root.resolve() != root or not root.is_dir():
        raise ValueError('invalid run guard root')
    now = timestamp(now) if isinstance(now, str) else (now or datetime.now(timezone.utc))
    cache_file = folder / CACHE
    try:
        cache = private_json(cache_file)
        if not isinstance(cache, dict) or cache.get('root') != str(root) or not isinstance(cache.get('files'), dict):
            cache = {}
    except (OSError, ValueError, TypeError):
        cache = {}
    old = cache.get('files', {})
    files = {}
    warnings = {'json': 0, 'symlink': 0, 'identity': 0, 'time': 0}

    def read(file):
        try:
            st = file.lstat()
        except FileNotFoundError:
            return None
        if not stat.S_ISREG(st.st_mode):
            warnings['symlink'] += 1
            return None
        key = str(file.relative_to(root))
        sig = [st.st_size, st.st_mtime_ns]
        previous = old.get(key, {})
        if isinstance(previous, dict) and previous.get('sig') == sig:
            entry = previous
        else:
            try:
                if st.st_size > 2_000_000:
                    raise ValueError('size')
                data = json.loads(file.read_text(encoding='utf-8'), object_pairs_hook=_unique)
                if not isinstance(data, dict):
                    raise ValueError('object')
                if file.stat().st_mtime_ns != st.st_mtime_ns or file.stat().st_size != st.st_size:
                    raise ValueError('changed')
                entry = {'sig': sig, 'data': data}
            except (OSError, ValueError, UnicodeError):
                entry = {'sig': sig, 'error': True}
        files[key] = entry
        if entry.get('error'):
            warnings['json'] += 1
            return None
        return entry.get('data')

    records = {}
    for day in sorted(root.iterdir()):
        match = re.fullmatch(r'run-guard-(\d{8})', day.name)
        if not match:
            continue
        try:
            date = datetime.strptime(match[1], '%Y%m%d').date()
        except ValueError:
            warnings['time'] += 1
            continue
        if date < (now - timedelta(days=config['lookback_days'])).date() or date > now.date():
            continue
        if day.is_symlink():
            warnings['symlink'] += 1
            continue
        if not day.is_dir():
            continue
        for directory in day.iterdir():
            if directory.name.startswith(LOCKS):
                continue
            if directory.is_symlink():
                warnings['symlink'] += 1
                continue
            if not directory.is_dir():
                continue
            try:
                check_id(directory.name)
            except ValueError:
                warnings['identity'] += 1
                continue
            owner = read(directory / 'owner.json')
            if owner is None:
                continue
            if owner.get('code') != directory.name:
                warnings['identity'] += 1
                continue
            try:
                created = timestamp(owner.get('created_at'))
            except (ValueError, TypeError, OverflowError):
                warnings['time'] += 1
                continue
            done_file = directory / 'DONE'
            done = read(done_file)
            if done is None and os.path.lexists(done_file):
                continue
            finished = None
            if done is not None:
                if done.get('code') != directory.name:
                    warnings['identity'] += 1
                    continue
                try:
                    finished = timestamp(done.get('finished_at'))
                except (ValueError, TypeError, OverflowError):
                    warnings['time'] += 1
                    continue
            records.setdefault(directory.name, []).append((owner, created, done, finished))
    # Cache contains private records. Replace atomically without following existing links.
    fd, tmp_name = tempfile.mkstemp(prefix='.run-guards-cache-', dir=folder)
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump({'format': 1, 'root': str(root), 'files': files}, stream, ensure_ascii=False)
        os.replace(tmp, cache_file)
    except BaseException:
        if tmp.exists():
            tmp.unlink()
        raise

    rows = list(feed['rows'])
    indexes = {(r.get('repo'), r.get('code')): i for i, r in enumerate(rows)
               if r.get('kind', 'task') == 'task'}
    for code, editions in records.items():
        completed = sorted((e for e in editions if e[3] is not None), key=lambda e: e[3])
        selected = completed[-1] if completed else max(editions, key=lambda e: e[1])
        owner, created, done, finished = selected
        index = indexes.get((repo, code))
        if index is None and not completed and created < now - timedelta(hours=24):
            continue
        if index is None:
            row = {'repo': repo, 'code': code, 'title': clean(owner.get('goal')) or code,
                   'state': 'registered', 'refs': []}
        else:
            row = dict(rows[index])
        prior_state = row.get('state')
        if prior_state == 'accepted':
            continue
        if prior_state == 'last' and row.get('last_state') not in ('registered', 'unknown', None):
            prior_state = row.get('last_state')
        if prior_state not in ('registered', 'unknown', 'last', None):
            try:
                existing_at = timestamp(row.get('observed') or row.get('observed_at'))
            except (ValueError, TypeError, OverflowError):
                continue
            if finished is None or existing_at >= finished:
                continue
        outcome = done.get('outcome') if done else None
        result_path = done.get('result') if done else None
        def safe_private(value, limit=200):
            value = clean(value, limit)
            return '' if isinstance(result_path, str) and result_path and result_path in value else value
        reason = safe_private(done.get('reason'), 340) if done else ''
        next_step = safe_private(done.get('next_step'), 340) if done else ''
        state = {'COMPLETED': 'reported', 'PARTIAL': 'reported', 'FAILED': 'failed'}.get(outcome)
        if outcome == 'BLOCKED':
            state = 'blocked' if reason and next_step else 'incomplete'
        note = ('收尾結果：部分完成' + ('；原因：' + reason if reason else '；缺少原因') if outcome == 'PARTIAL'
                else '尚無收尾紀錄' if done is None else '收尾紀錄缺少 outcome' if not outcome
                else '收尾結果：' + (outcome if outcome in ('COMPLETED', 'BLOCKED', 'FAILED') else '未知'))
        if outcome == 'BLOCKED' and state == 'incomplete':
            note += '；缺少原因或下一步'
        if isinstance(result_path, str) and result_path and result_path in row.get('title', ''):
            row['title'] = code
        goal = safe_private(owner.get('goal'), 340)
        if goal:
            note += '；目標：' + goal
        branch = safe_private(owner.get('branch'), 200)
        if branch:
            note += '；分支：' + branch
        # A public identity can itself equal private source text. Keep that row local.
        private_values = [value for edition in editions for value in
                          (edition[0].get('goal'), edition[0].get('branch'),
                           (edition[2] or {}).get('reason'), (edition[2] or {}).get('result'))
                          if isinstance(value, str) and value]
        if any(value in code or value in repo for value in private_values):
            row['_run_guard_omit_shared'] = True
        row.update(state=state or 'registered', note=note, registered=created.isoformat(),
                   offline=False, until=None, published=None, _run_guard_private=True)
        if done and finished:
            row['observed'] = finished.isoformat()
        if outcome == 'BLOCKED':
            row['blocker'], row['next'] = reason, next_step
        if len(completed) > 1:
            row['timeline'] = list(row.get('timeline', [])) + [
                {'attempt': None, 'observed': e[3].isoformat(), 'provider': '', 'actor': '',
                 'state': str(e[2].get('outcome') or 'registered'), 'revision': '', 'pin': ''}
                for e in completed[:-1]]
        if index is None:
            rows.append(row)
        else:
            rows[index] = row
    result = dict(feed, rows=rows, repos=sorted(set(feed.get('repos', [])) | {repo}))
    result['warnings'] = list(feed.get('warnings', [])) + [
        f'收尾紀錄略過：{name} {count} 筆' for name, count in warnings.items() if count]
    return result
