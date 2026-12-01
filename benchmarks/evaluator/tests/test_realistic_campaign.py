import fcntl
from multiprocessing import get_context

import pytest

from benchmarks.evaluator.realistic_campaign import _WorkerLock, run_worker


def wait_for_release(connection):
    with connection:
        if not connection.poll(10):
            raise TimeoutError("Test worker was not released")
        connection.recv_bytes()


def test_spawned_worker_keeps_campaign_locked_after_controller_closes_it(tmp_path):
    path = tmp_path / ".campaign.lock"
    ctx = get_context("spawn")
    receive, release = ctx.Pipe(duplex=False)
    with receive, release, path.open("a") as contender:
        with path.open("a") as controller:
            fcntl.flock(controller, fcntl.LOCK_EX | fcntl.LOCK_NB)
            worker = ctx.Process(
                target=run_worker,
                args=(tmp_path, wait_for_release, (receive,), _WorkerLock(controller.fileno())),
            )
            worker.start()
        try:
            with pytest.raises(BlockingIOError):
                fcntl.flock(contender, fcntl.LOCK_EX | fcntl.LOCK_NB)
            release.send_bytes(b"")
            worker.join(timeout=10)
            assert worker.exitcode == 0
            fcntl.flock(contender, fcntl.LOCK_EX | fcntl.LOCK_NB)
        finally:
            if worker.is_alive():
                worker.kill()
                worker.join()
            worker.close()
