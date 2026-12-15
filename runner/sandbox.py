"""Runs one untrusted process with hard limits.

In the worker image the worker is root and candidate code runs as the
`sandbox` user (RUNNER_SANDBOX_USER). That user cannot read the worker's
environment, where the task's AWS credentials URL lives, cannot write outside
its own work folder, and is capped at a few processes. Outside the image
(a laptop) the code runs as you, with the same limits but none of that
isolation, so only run your own code there.

Fargate has no privileged mode, so there is no nsjail or seccomp here; the
network is closed off by the VPC instead (infra/runner.yaml).
"""
from __future__ import annotations

import contextlib
import os
import pwd
import resource
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from typing import Iterator, List, Optional

_LINUX = sys.platform.startswith("linux")
_NOFILE = 128
_PR_SET_NO_NEW_PRIVS = 38

# Looked up before any fork: the child should only make system calls.
_prctl = None
if _LINUX:
    import ctypes

    _prctl = ctypes.CDLL(None, use_errno=True).prctl


@dataclass
class Outcome:
    exit_code: Optional[int]  # None when a signal ended it
    signal: Optional[int]
    timed_out: bool
    stdout: bytes  # at most read_bytes
    stderr: bytes
    stdout_size: int
    runtime_ms: int
    memory_kb: int


def _set(limit, value):
    try:
        resource.setrlimit(limit, (value, value))
    except (ValueError, OSError):
        pass  # macOS refuses some limits; the image is Linux


class Sandbox:
    def __init__(self, user: Optional[str] = None):
        self.isolated = bool(user)
        self.uid = self.gid = None
        if user:
            if os.geteuid() != 0:
                raise RuntimeError("RUNNER_SANDBOX_USER is set, so the runner must start as root.")
            entry = pwd.getpwnam(user)
            self.uid, self.gid = entry.pw_uid, entry.pw_gid
            if self.uid == 0:
                raise RuntimeError("The sandbox user must not be root.")
        # Holds stdin and output files. Only the worker can open it, so
        # candidate code never sees another test's input.
        self._io = tempfile.mkdtemp(prefix="runner-io-")
        os.chmod(self._io, 0o700)

    @classmethod
    def from_env(cls) -> "Sandbox":
        return cls(os.environ.get("RUNNER_SANDBOX_USER") or None)

    def close(self):
        shutil.rmtree(self._io, ignore_errors=True)

    @contextlib.contextmanager
    def workdir(self) -> Iterator[str]:
        path = tempfile.mkdtemp(prefix="run-")
        try:
            if self.isolated:
                os.chown(path, self.uid, self.gid)
            os.chmod(path, 0o700)
            yield path
        finally:
            self.kill_leftovers()
            shutil.rmtree(path, ignore_errors=True)

    def give(self, path: str):
        """Hands a file the worker wrote to the sandbox user."""
        if self.isolated:
            os.chown(path, self.uid, self.gid)

    def seal(self, path: str):
        """After the build: tests may read the folder but not add to it."""
        if self.isolated:
            os.chown(path, 0, 0)
        os.chmod(path, 0o755)

    def run(
        self,
        command: List[str],
        cwd: str,
        stdin: bytes,
        seconds: float,
        memory_bytes: Optional[int],
        max_processes: int,
        file_bytes: int,
        read_bytes: int,
    ) -> Outcome:
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "LANG": "C.UTF-8", "HOME": cwd, "TMPDIR": cwd}
        with tempfile.TemporaryFile(dir=self._io) as fin, \
                tempfile.TemporaryFile(dir=self._io) as fout, \
                tempfile.TemporaryFile(dir=self._io) as ferr:
            fin.write(stdin)
            fin.seek(0)
            start = time.monotonic()
            proc = subprocess.Popen(
                command, cwd=cwd, stdin=fin, stdout=fout, stderr=ferr, env=env, close_fds=True,
                start_new_session=True,
                preexec_fn=self._child_setup(seconds, memory_bytes, max_processes, file_bytes),
            )
            status, usage, timed_out = self._wait(proc.pid, start + seconds)
            runtime_ms = int((time.monotonic() - start) * 1000)
            proc.returncode = status  # already reaped by wait4
            self._kill_group(proc.pid)
            if self.isolated:
                self.kill_leftovers()

            fout.seek(0, os.SEEK_END)
            stdout_size = fout.tell()
            fout.seek(0)
            ferr.seek(0)
            stdout, stderr = fout.read(read_bytes), ferr.read(read_bytes)

        sig = os.WTERMSIG(status) if os.WIFSIGNALED(status) else None
        if sig == signal.SIGXCPU:
            timed_out = True
        rss = usage.ru_maxrss if _LINUX else usage.ru_maxrss // 1024  # macOS reports bytes
        return Outcome(
            exit_code=os.WEXITSTATUS(status) if os.WIFEXITED(status) else None,
            signal=sig, timed_out=timed_out, stdout=stdout, stderr=stderr,
            stdout_size=stdout_size, runtime_ms=runtime_ms, memory_kb=int(rss),
        )

    def _child_setup(self, seconds, memory_bytes, max_processes, file_bytes):
        isolated, uid, gid = self.isolated, self.uid, self.gid
        cpu = int(seconds) + 1

        def setup():
            # CPU time catches busy loops even if the wall clock check is late.
            try:
                resource.setrlimit(resource.RLIMIT_CPU, (cpu, cpu + 1))
            except (ValueError, OSError):
                pass
            if memory_bytes:
                _set(resource.RLIMIT_AS, memory_bytes)
            _set(resource.RLIMIT_FSIZE, file_bytes)
            _set(resource.RLIMIT_CORE, 0)
            _set(resource.RLIMIT_NOFILE, _NOFILE)
            if isolated:
                # Per user, so only safe once the code runs as its own user.
                _set(resource.RLIMIT_NPROC, max_processes)
                os.setgroups([])
                os.setgid(gid)
                os.setuid(uid)
                if _prctl is not None:
                    _prctl(_PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0)

        return setup

    @staticmethod
    def _wait(pid, deadline):
        delay = 0.001
        while True:
            done, status, usage = os.wait4(pid, os.WNOHANG)
            if done:
                return status, usage, False
            if time.monotonic() >= deadline:
                Sandbox._kill_group(pid)
                _, status, usage = os.wait4(pid, 0)
                return status, usage, True
            time.sleep(delay)
            delay = min(delay * 2, 0.005)

    @staticmethod
    def _kill_group(pgid):
        try:
            os.killpg(pgid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass

    def kill_leftovers(self):
        """Code can leave its process group with setsid, so also kill by user."""
        if not (self.isolated and _LINUX):
            return
        for _ in range(50):
            alive = False
            for name in os.listdir("/proc"):
                if not name.isdigit():
                    continue
                try:
                    if os.stat(f"/proc/{name}").st_uid != self.uid:
                        continue
                    with open(f"/proc/{name}/stat", "rb") as f:
                        if f.read().rsplit(b")", 1)[1].split()[0] == b"Z":
                            continue  # already dead; tini reaps it
                    os.kill(int(name), signal.SIGKILL)
                    alive = True
                except (FileNotFoundError, ProcessLookupError, IndexError):
                    pass
            if not alive:
                return
            time.sleep(0.01)
