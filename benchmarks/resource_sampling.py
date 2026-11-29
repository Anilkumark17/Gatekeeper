"""Sample the runner process tree and locally visible GPU memory."""

import os
import shutil
import subprocess
import threading
import time


def _lines(command):
    try:
        output = subprocess.check_output(
            command, text=True, timeout=2, stderr=subprocess.DEVNULL
        )
        return output.splitlines()
    except (OSError, subprocess.SubprocessError):
        return None


class ResourceSampler:
    def __init__(self, interval=1.0):
        self.interval = interval
        self.samples = []
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.nvidia = shutil.which("nvidia-smi")

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *_):
        self.stop.set()
        self.thread.join()

    def _run(self):
        while not self.stop.is_set():
            rows = _lines(["ps", "-axo", "pid=,ppid=,rss="])
            processes = {}
            for row in rows or []:
                pid, parent, rss = map(int, row.split())
                processes[pid] = (parent, rss * 1024)
            root = os.getpid()
            tree = {root}
            while True:
                descendants = {
                    pid for pid, (parent, _) in processes.items() if parent in tree
                }
                if descendants <= tree:
                    break
                tree.update(descendants)
            gpu = (
                _lines(
                    [
                        self.nvidia,
                        "--query-gpu=memory.used",
                        "--format=csv,noheader,nounits",
                    ]
                )
                if self.nvidia
                else None
            )
            self.samples.append(
                {
                    "wall": time.time(),
                    "runner_rss_bytes": processes[root][1]
                    if root in processes
                    else None,
                    "tree_rss_bytes": sum(
                        processes[p][1] for p in tree if p in processes
                    )
                    if root in processes
                    else None,
                    "local_device_vram_bytes": sum(map(int, gpu)) * 1024**2
                    if gpu and all(line.isnumeric() for line in gpu)
                    else None,
                }
            )
            self.stop.wait(self.interval)


def summarize(samples, start=None, end=None):
    selected = [
        row
        for row in samples
        if (start is None or row["wall"] >= start)
        and (end is None or row["wall"] <= end)
    ]
    result = {"samples": len(selected)}
    for key in ("runner_rss_bytes", "tree_rss_bytes", "local_device_vram_bytes"):
        values = [s[key] for s in selected if s[key] is not None]
        result[key] = (
            {"peak": max(values), "mean": sum(values) / len(values)} if values else None
        )
    return result
