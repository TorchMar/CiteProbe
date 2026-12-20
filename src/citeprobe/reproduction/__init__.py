"""Download immutable datasets and verify isolated experiment runs."""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
REPO = "TorchMar/CiteProbe"
SCHOLARS = ("wang_rui", "chen_lu")


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def check(path: Path, asset: dict[str, Any], prefix: str = "") -> None:
    if (
        not path.is_file()
        or path.stat().st_size != asset[prefix + "size"]
        or digest(path) != asset[prefix + "sha256"]
    ):
        raise ValueError(f"Missing or corrupted {path.name}. Run citeprobe data fetch --all")


def install(target: Path, asset: dict[str, Any], release: str) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        archive = Path(tmp) / (target.name + ".gz")
        subprocess.run(
            ["gh", "release", "download", release, "--repo", REPO, "--pattern", archive.name, "--dir", tmp],
            check=True,
        )
        check(archive, asset, "compressed_")
        staged = Path(tmp) / target.name
        with gzip.open(archive, "rb") as source, staged.open("wb") as out:
            shutil.copyfileobj(source, out)
        check(staged, asset)
        staged.replace(target)


def validate(run: Path, case: dict[str, Any]) -> None:
    for name, expected in case["outputs"].items():
        data = json.loads((run / name).read_text(encoding="utf8"))
        if name == "part_a/ecosystem_impact.json":
            data.pop("generated_at", None)
        actual = hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        if actual != expected:
            raise ValueError(f"Regression in {run / name}")
    if "methods" in case:
        stats = json.loads((run / "coverage_stats.json").read_text(encoding="utf8"))["per_work"]
        methods = sum(row["method_adoption_count"] + row["method_extension_count"] for row in stats)
        if (
            methods != case["methods"]
            or not json.loads((run / "audit_report.json").read_text(encoding="utf8"))["passed"]
        ):
            raise ValueError(f"Metrics or audit failed for {run}")
        print(f"[PASS] {run.name}: {methods} method adoptions/extensions", flush=True)
    else:
        print(f"[PASS] {run.name}: historical retrieval only", flush=True)


def reproduce(name: str, case: dict[str, Any], db: Path, output: Path) -> None:
    env = {
        k: v
        for k, v in os.environ.items()
        if k.upper() in {"PATH", "SYSTEMROOT", "TEMP", "TMP", "HOME", "USERPROFILE", "LANG", "LC_ALL"}
    }
    env.update(
        CITEPROBE_ISOLATED="1",
        LLM_FAST_MODEL="deepseek-chat",
        LLM_REASON_MODEL=case["reason_model"],
        PYTHONPATH=str(ROOT / "src"),
        PYTHONHASHSEED="0",
    )
    cmd = [
        sys.executable,
        "-B",
        "-X",
        "utf8",
        "-m",
        "citeprobe.reproduction.worker",
        "run",
        "--config",
        case["config"],
        "--cache-db",
        str(db),
        "--out-root",
        str(output),
        "--run-id",
        name,
        "--replay-from-cache",
        "--part",
        "all" if "methods" in case else "a",
    ]
    if "selection" in case:
        cmd += ["--selection-from", case["selection"]]
    subprocess.run(cmd, cwd=ROOT, env=env, check=True)
    validate(output / (name + "_raw"), case)


def execute(args: argparse.Namespace) -> int:
    try:
        manifest = json.loads((ROOT / "experiments/manifest.json").read_text(encoding="utf8"))
        cache = ROOT / ".cache" / manifest["release"]
        assets = {}
        for key, meta in manifest["assets"].items():
            if args.scholar and not key.startswith(args.scholar + "_"):
                continue
            path = cache / (key + ".sqlite3")
            try:
                check(path, meta)
            except ValueError:
                if args.action != "fetch":
                    raise
                install(path, meta, manifest["release"])
            assets[key] = path
            print(f"[OK] {key} SHA-256", flush=True)
        if args.command == "reproduce":
            (ROOT / "runs").mkdir(exist_ok=True)
            output = Path(tempfile.mkdtemp(prefix="replay_", dir=ROOT / "runs"))
            print(f"Output: {output}", flush=True)
            for name, case in manifest["cases"].items():
                if case["asset"] in assets:
                    reproduce(name, case, assets[case["asset"]], output)
        return 0
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1


def register(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    for command in ("data", "doctor", "reproduce"):
        parser = sub.add_parser(
            command,
            help={
                "data": "Fetch or verify versioned caches",
                "doctor": "Check offline datasets",
                "reproduce": "Run and validate offline experiments",
            }[command],
        )
        if command == "data":
            parser.add_argument("action", choices=["fetch", "verify"])
        group = parser.add_mutually_exclusive_group(required=command == "reproduce")
        group.add_argument("--all", action="store_true")
        group.add_argument("--scholar", choices=SCHOLARS)
        parser.set_defaults(func=execute, action="verify")
