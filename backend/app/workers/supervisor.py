"""Supervisor that runs one exclusive Celery prefork worker process per queue."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
from typing import Mapping, Sequence


_TRUTHY_FLAGS = frozenset({"1", "true", "yes", "on"})
_POLL_INTERVAL_SECONDS = 0.5


@dataclass(frozen=True, slots=True)
class QueueWorkerSpec:
    """Declarative specification for one exclusive per-queue Celery worker."""

    queue: str
    hostname: str
    concurrency_env: str
    default_concurrency: int
    flag_env: str | None = None

    def is_enabled(self, env: Mapping[str, str]) -> bool:
        if self.flag_env is None:
            return True
        return env.get(self.flag_env, "").strip().lower() in _TRUTHY_FLAGS

    def resolve_concurrency(self, env: Mapping[str, str]) -> int:
        return _parse_positive_int(
            env.get(self.concurrency_env),
            default=self.default_concurrency,
            label=self.concurrency_env,
        )

    def pidfile(self, pid_dir: Path) -> Path:
        return pid_dir / f"celery-{self.hostname}.pid"


def _parse_positive_int(raw: str | None, *, default: int, label: str) -> int:
    if raw is None or not raw.strip():
        return default
    try:
        value = int(raw.strip())
    except ValueError as exc:
        raise ValueError(f"{label} must be a positive integer") from exc
    if value < 1:
        raise ValueError(f"{label} must be >= 1")
    return value


def parse_queue_spec(raw: str, *, optional: bool = False) -> QueueWorkerSpec:
    """Parse a colon-delimited queue worker specification."""
    parts = [part.strip() for part in raw.split(":")]
    expected = 5 if optional else 4
    if len(parts) != expected or any(not part for part in parts):
        fmt = (
            "FLAG_ENV:QUEUE:HOSTNAME:CONCURRENCY_ENV:DEFAULT_CONCURRENCY"
            if optional
            else "QUEUE:HOSTNAME:CONCURRENCY_ENV:DEFAULT_CONCURRENCY"
        )
        raise ValueError(f"invalid queue spec {raw!r}; expected {fmt}")
    if optional:
        flag_env, queue, hostname, concurrency_env, default_raw = parts
    else:
        flag_env = None
        queue, hostname, concurrency_env, default_raw = parts
    default_concurrency = _parse_positive_int(
        default_raw, default=0, label=f"{queue} default concurrency"
    )
    return QueueWorkerSpec(
        queue=queue,
        hostname=hostname,
        concurrency_env=concurrency_env,
        default_concurrency=default_concurrency,
        flag_env=flag_env,
    )


def build_celery_command(
    spec: QueueWorkerSpec,
    *,
    pid_dir: Path,
    env: Mapping[str, str],
    max_tasks_per_child: int,
    python_executable: str = sys.executable,
) -> list[str]:
    """Build the exclusive single-queue prefork Celery worker command."""
    concurrency = spec.resolve_concurrency(env)
    return [
        python_executable,
        "-m",
        "celery",
        "-A",
        "app.workers.celery_app",
        "worker",
        "--pool=prefork",
        f"--concurrency={concurrency}",
        f"--max-tasks-per-child={max_tasks_per_child}",
        f"--hostname={spec.hostname}@%h",
        f"--queues={spec.queue}",
        f"--pidfile={spec.pidfile(pid_dir)}",
        "--loglevel=INFO",
    ]


def check_health(specs: Sequence[QueueWorkerSpec], *, pid_dir: Path, env: Mapping[str, str]) -> bool:
    """Return True only when every enabled queue worker has a live PID."""
    active = [spec for spec in specs if spec.is_enabled(env)]
    if not active:
        return False
    for spec in active:
        pidfile = spec.pidfile(pid_dir)
        try:
            pid = int(pidfile.read_text(encoding="utf-8").strip())
        except (OSError, ValueError):
            return False
        if pid < 1:
            return False
        try:
            os.kill(pid, 0)
        except OSError:
            return False
    return True


def _terminate_children(children: Mapping[str, subprocess.Popen[bytes]]) -> None:
    for proc in children.values():
        if proc.poll() is None:
            try:
                proc.terminate()
            except OSError:
                pass


def _wait_children(children: Mapping[str, subprocess.Popen[bytes]]) -> None:
    for proc in children.values():
        if proc.poll() is None:
            proc.wait()


def validate_unique_specs(specs: Sequence[QueueWorkerSpec], *, pid_dir: Path) -> None:
    """Reject duplicate queue names or colliding pidfile paths before spawning."""
    seen_queues: set[str] = set()
    seen_pidfiles: set[Path] = set()
    for spec in specs:
        if spec.queue in seen_queues:
            raise ValueError(f"duplicate queue spec: {spec.queue!r}")
        seen_queues.add(spec.queue)
        pidfile = spec.pidfile(pid_dir)
        if pidfile in seen_pidfiles:
            raise ValueError(f"duplicate worker pidfile: {pidfile}")
        seen_pidfiles.add(pidfile)


def run_supervisor(
    specs: Sequence[QueueWorkerSpec],
    *,
    pid_dir: Path,
    env: Mapping[str, str],
    max_tasks_per_child: int,
) -> int:
    """Spawn one exclusive Celery worker per enabled queue and supervise them."""
    active = [spec for spec in specs if spec.is_enabled(env)]
    if not active:
        print("worker supervisor has no enabled queues", file=sys.stderr)
        return 1
    validate_unique_specs(active, pid_dir=pid_dir)

    pid_dir.mkdir(parents=True, exist_ok=True)
    children: dict[str, subprocess.Popen[bytes]] = {}
    shutting_down = False

    def _handle_signal(_signum: int, _frame: object) -> None:
        nonlocal shutting_down
        if not shutting_down:
            shutting_down = True
            _terminate_children(children)

    prev_sigterm = signal.signal(signal.SIGTERM, _handle_signal)
    prev_sigint = signal.signal(signal.SIGINT, _handle_signal)

    try:
        for spec in active:
            if shutting_down:
                break
            spec.pidfile(pid_dir).unlink(missing_ok=True)
            command = build_celery_command(
                spec,
                pid_dir=pid_dir,
                env=env,
                max_tasks_per_child=max_tasks_per_child,
            )
            children[spec.queue] = subprocess.Popen(command)
            if shutting_down:
                _terminate_children(children)
                break

        while True:
            exited = {
                queue: code
                for queue, proc in children.items()
                if (code := proc.poll()) is not None
            }
            if shutting_down:
                _wait_children(children)
                return 0
            if exited:
                failed_queue, exit_code = next(iter(exited.items()))
                print(
                    f"queue worker {failed_queue!r} exited unexpectedly with code {exit_code}",
                    file=sys.stderr,
                )
                _terminate_children(children)
                _wait_children(children)
                return exit_code if exit_code != 0 else 1
            time.sleep(_POLL_INTERVAL_SECONDS)
    finally:
        _terminate_children(children)
        _wait_children(children)
        signal.signal(signal.SIGTERM, prev_sigterm)
        signal.signal(signal.SIGINT, prev_sigint)


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--pid-dir",
        type=Path,
        default=Path("/tmp/workstream-workers"),
        help="Directory holding per-queue Celery pidfiles.",
    )
    parser.add_argument(
        "--max-tasks-per-child-env",
        default="WORKSTREAM_CELERY_MAX_TASKS_PER_CHILD",
        help="Environment variable overriding --max-tasks-per-child.",
    )
    parser.add_argument(
        "--default-max-tasks-per-child",
        type=int,
        default=100,
        help="Default --max-tasks-per-child for each Celery prefork child.",
    )
    parser.add_argument(
        "--queue",
        action="append",
        default=[],
        help="Required queue spec: QUEUE:HOSTNAME:CONCURRENCY_ENV:DEFAULT_CONCURRENCY",
    )
    parser.add_argument(
        "--optional-queue",
        action="append",
        default=[],
        help="Optional queue spec: FLAG_ENV:QUEUE:HOSTNAME:CONCURRENCY_ENV:DEFAULT_CONCURRENCY",
    )
    parser.add_argument(
        "--healthcheck",
        action="store_true",
        help="Verify every enabled queue worker PID is alive and exit.",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    specs = [parse_queue_spec(raw, optional=False) for raw in args.queue]
    specs.extend(parse_queue_spec(raw, optional=True) for raw in args.optional_queue)
    env = os.environ
    if args.healthcheck:
        return 0 if check_health(specs, pid_dir=args.pid_dir, env=env) else 1
    max_tasks_per_child = _parse_positive_int(
        env.get(args.max_tasks_per_child_env),
        default=args.default_max_tasks_per_child,
        label=args.max_tasks_per_child_env,
    )
    return run_supervisor(
        specs,
        pid_dir=args.pid_dir,
        env=env,
        max_tasks_per_child=max_tasks_per_child,
    )


if __name__ == "__main__":
    raise SystemExit(main())
