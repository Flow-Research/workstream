"""Tests for the per-queue Celery worker supervisor."""

from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from app.workers.supervisor import (
    build_celery_command,
    check_health,
    parse_queue_spec,
    run_supervisor,
)


def test_parse_queue_spec_required_and_optional() -> None:
    req = parse_queue_spec("workstream.outbox:outbox:WORKSTREAM_POST_CHECK_CONCURRENCY:2")
    assert req.queue == "workstream.outbox"
    assert req.hostname == "outbox"
    assert req.concurrency_env == "WORKSTREAM_POST_CHECK_CONCURRENCY"
    assert req.default_concurrency == 2
    assert req.flag_env is None
    assert req.is_enabled({}) is True

    opt = parse_queue_spec(
        "WORKSTREAM_EMAIL_ENABLED:workstream.email:email:WORKSTREAM_EMAIL_CONCURRENCY:1",
        optional=True,
    )
    assert opt.flag_env == "WORKSTREAM_EMAIL_ENABLED"
    assert opt.is_enabled({}) is False
    assert opt.is_enabled({"WORKSTREAM_EMAIL_ENABLED": "false"}) is False
    assert opt.is_enabled({"WORKSTREAM_EMAIL_ENABLED": "true"}) is True


def test_parse_queue_spec_rejects_malformed_or_non_positive() -> None:
    with pytest.raises(ValueError):
        parse_queue_spec("workstream.outbox:outbox:ENV")
    with pytest.raises(ValueError):
        parse_queue_spec("workstream.outbox:outbox:ENV:0")


def test_build_celery_command_uses_exclusive_queue_and_env_concurrency(tmp_path: Path) -> None:
    spec = parse_queue_spec("workstream.outbox:outbox:WORKSTREAM_POST_CHECK_CONCURRENCY:2")
    cmd = build_celery_command(
        spec,
        pid_dir=tmp_path,
        env={"WORKSTREAM_POST_CHECK_CONCURRENCY": "4"},
        max_tasks_per_child=150,
        python_executable="python",
    )
    assert cmd == [
        "python",
        "-m",
        "celery",
        "-A",
        "app.workers.celery_app",
        "worker",
        "--pool=prefork",
        "--concurrency=4",
        "--max-tasks-per-child=150",
        "--hostname=outbox@%h",
        "--queues=workstream.outbox",
        f"--pidfile={tmp_path / 'celery-outbox.pid'}",
        "--loglevel=INFO",
    ]


def test_check_health_requires_every_enabled_worker_alive(tmp_path: Path) -> None:
    s1 = parse_queue_spec("workstream.artifacts:artifacts:C1:1")
    s2 = parse_queue_spec("workstream.outbox_scan:outbox-scan:C2:1")
    opt = parse_queue_spec("ENABLE_EMAIL:workstream.email:email:C3:1", optional=True)

    s1.pidfile(tmp_path).write_text(f"{os.getpid()}\n", encoding="utf-8")
    assert check_health([s1, s2, opt], pid_dir=tmp_path, env={}) is False

    s2.pidfile(tmp_path).write_text(f"{os.getpid()}\n", encoding="utf-8")
    assert check_health([s1, s2, opt], pid_dir=tmp_path, env={}) is True

    # When the optional queue is enabled, its pidfile is also required.
    assert check_health([s1, s2, opt], pid_dir=tmp_path, env={"ENABLE_EMAIL": "true"}) is False
    opt.pidfile(tmp_path).write_text(f"{os.getpid()}\n", encoding="utf-8")
    assert check_health([s1, s2, opt], pid_dir=tmp_path, env={"ENABLE_EMAIL": "true"}) is True


def test_run_supervisor_terminates_siblings_when_one_worker_exits(tmp_path: Path) -> None:
    s1 = parse_queue_spec("workstream.a:a:C1:1")
    s2 = parse_queue_spec("workstream.b:b:C2:1")

    proc_a = MagicMock()
    proc_a.poll.return_value = 137
    proc_b = MagicMock()
    proc_b.poll.side_effect = [None, None, 0, 0, 0, 0]

    with patch("app.workers.supervisor.subprocess.Popen", side_effect=[proc_a, proc_b]):
        exit_code = run_supervisor([s1, s2], pid_dir=tmp_path, env={}, max_tasks_per_child=100)

    assert exit_code == 137
    proc_b.terminate.assert_called()


def test_run_supervisor_rejects_duplicate_queues_or_pidfiles(tmp_path: Path) -> None:
    dup_queue = [
        parse_queue_spec("workstream.a:host1:C1:1"),
        parse_queue_spec("workstream.a:host2:C2:1"),
    ]
    with pytest.raises(ValueError, match="duplicate queue"):
        run_supervisor(dup_queue, pid_dir=tmp_path, env={}, max_tasks_per_child=100)

    dup_pid = [
        parse_queue_spec("workstream.a:same:C1:1"),
        parse_queue_spec("workstream.b:same:C2:1"),
    ]
    with pytest.raises(ValueError, match="duplicate worker pidfile"):
        run_supervisor(dup_pid, pid_dir=tmp_path, env={}, max_tasks_per_child=100)
