"""Prepare a private, offline preview from a pinned local review set."""
import argparse
import hashlib
import json
import os
import stat
from pathlib import Path
from typing import Any, cast

from .desk_acceptance import receipts
from .desk_handoffs import private_sources
from .desk_recheck import proof
from .desk_rounds import read
from .desk_snapshot import package
from .validate import _unique

MANIFEST = "preview-sources.json"
EXTRA_TASKS = "extra-task-sources.json"
INPUTS = ("repo-sources.json", "local-task-sharing.json", "repo-reconciliation.json",
          "repo-acceptance.json", "repo-verdicts.json")


def private_file(file):
    if file.is_symlink() or file.resolve() != file.absolute():
        raise ValueError("來源路徑含符號連結")
    st = file.stat()
    if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
        raise ValueError("來源檔權限或類型不符")
    raw = file.read_bytes()
    if len(raw) != st.st_size or hashlib.sha256(raw).hexdigest() != read(file)[1]["sha"]:
        raise ValueError("來源讀取期間變更")
    return raw


def prepare(source, destination, expected):
    source, destination = Path(source), Path(destination)
    if (not source.is_absolute() or source.resolve() != source or source.is_symlink()
            or source.stat().st_uid != os.getuid() or source.stat().st_mode & 0o077):
        raise ValueError("來源私人目錄不符")
    if not destination.is_absolute() or destination.exists() or destination.parent.resolve() != destination.parent:
        raise ValueError("預覽目的地須為新的本機目錄")
    raw = {name: private_file(source / name) for name in INPUTS}
    index = json.loads(raw["repo-reconciliation.json"], object_pairs_hook=_unique)
    plan_names = set()
    for row in index["plans"]:
        entry = row["proof"]
        name = entry["file"]
        if Path(name).name != name:
            raise ValueError("計畫來源不在私人目錄")
        proof(source, entry)
        plan_names.add(name)
    raw.update({name: private_file(source / name) for name in plan_names})
    for name, data in raw.items():
        if expected.get(name) != hashlib.sha256(data).hexdigest():
            raise ValueError("來源指紋不符：" + name)
    warnings = []
    judged = receipts(source, warnings)
    if warnings or len(judged) != len(json.loads(raw["repo-verdicts.json"], object_pairs_hook=_unique)):
        raise ValueError("驗收索引無法核對")
    feed = private_sources(source, package()["snapshot"]["reports"], online=False)
    if not feed:
        raise ValueError("原來源無法讀取")
    from .desk_roster_overlay import apply_if_present
    feed = apply_if_present(feed, source)
    from .desk_run_guards import apply_if_present as apply_run_guards
    feed = apply_run_guards(feed, source)
    raw_rows = feed.get("rows")
    if not isinstance(raw_rows, list) or any(not isinstance(row, dict) for row in raw_rows):
        raise ValueError("任務列格式不符")
    rows = cast(list[dict[str, Any]], raw_rows)
    by_key = {(r["repo"], r["code"]): r for r in rows}
    states = {"VERIFIED": "accepted", "BLOCKED_UNVERIFIABLE": "unverified", "REFUTED": "refuted"}
    if any(by_key.get(key, {}).get("state") != states[entry[0]["verdict"]]
           for key, entry in judged.items()):
        raise ValueError("歷史判定與來源不符")
    protected = [{"repo": r["repo"], "code": r["code"], "state": r["state"]}
                 for r in rows if r.get("group") in ("review", "plan")]
    configuration = json.loads(raw["repo-sources.json"], object_pairs_hook=_unique)
    configuration["preview_guard_required"] = True
    raw["repo-sources.json"] = (json.dumps(configuration, ensure_ascii=False, indent=2) + "\n").encode()
    destination.mkdir(mode=0o700)
    for name, data in raw.items():
        file = destination / name
        with file.open("xb") as stream:
            os.chmod(file, 0o600)
            stream.write(data)
    manifest = {"format": 1, "sources": {name: hashlib.sha256(data).hexdigest() for name, data in raw.items()},
                "protected": protected}
    target = destination / MANIFEST
    with target.open("x", encoding="utf-8") as stream:
        os.chmod(target, 0o600)
        json.dump(manifest, stream, ensure_ascii=False, indent=2)
    return {"sources": len(raw), "protected": len(protected), "receipts": len(judged)}


def validate_preview(folder, feed):
    """Fail before replacing the last shared snapshot if evidence disappears or changes."""
    file = folder / MANIFEST
    if not file.exists() and not file.is_symlink():
        configuration = json.loads(private_file(folder / "repo-sources.json"), object_pairs_hook=_unique)
        if configuration.get("preview_guard_required") is True:
            raise ValueError("預覽來源清單遺失")
        return
    manifest = json.loads(private_file(file), object_pairs_hook=_unique)
    if manifest.get("format") != 1 or not isinstance(manifest.get("sources"), dict):
        raise ValueError("預覽來源清單格式不符")
    for name, expected in manifest["sources"].items():
        if Path(name).name != name or hashlib.sha256(private_file(folder / name)).hexdigest() != expected:
            raise ValueError("預覽來源已變更或缺失")
    current = {(r["repo"], r["code"]): r for r in feed["rows"]}
    if "archive_keys" in manifest:
        expected_keys = {(r["repo"], r["code"]) for r in manifest["archive_keys"]}
        if not expected_keys <= set(current):
            raise ValueError("歷史帳本缺失，保留上次有效快照")
    extra_file = folder / EXTRA_TASKS
    expected_extra = manifest.get("extra_task_sources_sha256")
    if extra_file.exists() or extra_file.is_symlink():
        actual_extra = hashlib.sha256(private_file(extra_file)).hexdigest()
        if actual_extra != expected_extra:
            raise ValueError("逐項補充來源索引已變更或缺少指紋")
        extra = json.loads(private_file(extra_file), object_pairs_hook=_unique)
        keys = {(r["repo"], r["task_id"]) for r in extra["tasks"]}
        if not keys <= set(current):
            raise ValueError("補充任務來源未能核實，保留上次有效快照")
    elif expected_extra:
        raise ValueError("逐項補充來源索引遺失")
    for row in manifest["protected"]:
        present = current.get((row["repo"], row["code"]), {})
        if (present.get("state") != row["state"]
                and not (present.get("state") == "last" and present.get("last_state") == row["state"])):
            raise ValueError("歷史判定或計畫已變更，保留上次有效快照")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("pins", type=Path, help="local DASH10-HANDOFF/pins.json")
    args = parser.parse_args()
    pins = json.loads(private_file(args.pins), object_pairs_hook=_unique)["sources"]
    expected = {Path(name).name: value for name, value in pins.items()
                if Path(name).parent == args.source}
    print(json.dumps(prepare(args.source, args.destination, expected), ensure_ascii=False))


if __name__ == "__main__":
    main()
