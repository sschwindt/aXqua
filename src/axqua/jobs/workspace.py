"""Jobs of one case run one after the other, in the order they were submitted.

A TELEMAC job works in the simulation folder of its case. The build writes the mesh and
the steering files there, a run reads them and writes its results beside them, and a
calibration rewrites the friction table before every one of its runs. Two jobs in that
folder at the same time overwrite each other's files, and nothing prevented it: a steady
run submitted during a calibration started at once, read a friction table that the
calibration was in the middle of changing, and both jobs finished as COMPLETED.

So a job takes a lock in that folder for as long as it runs, and a second job of the same
case **waits** for it. Waiting rather than failing, because it is what the user means:
*Build* and then *Submit* can be clicked one after the other, and the run starts when the
build is done. A waiting job says whom it waits for and can be cancelled.

**The order is the order of submission.** A lock alone does not give that: of two waiting
jobs, whichever looks first when the folder becomes free would take it, and three jobs
submitted in a row are started by three processes that reach the lock in any order - the
run before its build. Each job therefore leaves a ticket in the folder when it is
*submitted*, and only the job with the oldest ticket may take the lock.

TELEMAC jobs take part, and four job kinds of OpenFOAM (:data:`QUEUED_WITH_THE_CASE`).
A run of the free-surface model works in a case folder of its own
(``openfoam.case_dir``), several of which may share one TELEMAC folder and run side by
side on purpose, so it stays out. A build is another matter: it reads the 2D result
that lies in the simulation folder and may start a TELEMAC run of its own there, so a
build that was submitted directly behind the 2D run has to wait for it. It did not, and
failed at once because the result was not there yet. The fine sediment simulation waits
for its build in the same queue, which is what lets *Build* and *Submit* be clicked one
after the other.

The lock is the job lock of :mod:`axqua.jobs.lock` on another file, so the same rules
decide whether its holder is still alive: host, boot, process and process start time. A
holder that crashed therefore does not block the case forever, and a holder on another
computer is never judged. A ticket is dropped when its job has ended, when the folder of
its job is gone, or when its runner never appeared.
"""

from __future__ import annotations

import json
import logging
import os
import time
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Iterator

from axqua.jobs.lock import JobLock, LockedError

log = logging.getLogger("axqua.jobs.workspace")

#: The lock file and the folder of the tickets, in the simulation folder of the case.
LOCK_NAME = ".axqua-job.lock"
QUEUE_NAME = ".axqua-queue"

#: Seconds between two looks at a folder that somebody else holds.
WAIT_POLL = 3.0

#: Seconds after which a ticket whose job has still not started is taken for abandoned:
#: the submission was interrupted between writing the ticket and starting the runner.
TICKET_GRACE = 120.0

__all__ = ["GPU_JOB_KINDS", "OPENFOAM_GPU_JOB_KINDS", "TELEMAC_GPU_JOB_KINDS", "LOCK_NAME", "QUEUE_NAME", "QUEUED_WITH_THE_CASE",
           "DeviceLock", "FolderLock", "applies", "device_folder", "enqueue",
           "held_device", "held_for", "holder_of", "on_the_gpu", "waiting_in"]


class FolderLock(JobLock):
    """The job lock, on a file in a folder that is not a job directory."""

    def __init__(self, folder: str | os.PathLike, label: str, *,
                 name: str = LOCK_NAME) -> None:
        self.path = Path(folder) / name
        self._held = False
        # what JobLock names in the message of a refused lock
        self.job = SimpleNamespace(job_id=label)


#: Job kinds of another solver that wait in the queue of the case all the same: the
#: builds read the 2D result, and the runs of the fine sediment, of a hydrograph and of the
#: water temperature follow their builds.
QUEUED_WITH_THE_CASE = frozenset({"openfoam-build", "openfoam-sediment-build",
                                  "openfoam-sediment", "openfoam-mesh-convergence",
                                  "openfoam-unsteady-build", "openfoam-unsteady",
                                  "openfoam-temperature-build", "openfoam-temperature"})


def applies(spec: Any) -> bool:
    """Whether a job of this kind works in the simulation folder of its case."""
    if getattr(spec, "solver", "") == "telemac":
        return True
    kind = getattr(spec, "kind", None)
    return str(getattr(kind, "value", kind) or "") in QUEUED_WITH_THE_CASE


def _other_computer(record: Any) -> str:
    """The computer named in a lock *record* when it is not this one, else ``""``."""
    from axqua.jobs import procs

    host = str(getattr(record, "host", "") or "")
    return host if host and host != procs.host_id() else ""


def holder_of(folder: str | os.PathLike) -> str:
    """The job that holds *folder* and is still alive; empty when it is free."""
    lock = FolderLock(folder, "")
    record = lock.owner()
    if record is None or lock.is_stale()[0]:
        return ""
    return record.purpose or "another job"


# ----------------------------------------------------------------------------- the GPU

#: Job kinds that compute on the GPU where ``openfoam.device`` (or their option) says so.
OPENFOAM_GPU_JOB_KINDS = frozenset({"openfoam-run", "openfoam-sediment",
                                    "openfoam-mesh-convergence", "openfoam-unsteady"})

#: Job kinds whose TELEMAC-2D runs in finite volumes compute on the GPU where
#: ``telemac.device`` says so. The calibration and the validation are among them:
#: HydroBayesCal starts its runs with the environment script aXqua hands it
#: (:attr:`axqua.config.TelemacEnv.active_pysource`). Not the 3D kinds and not the build:
#: they have nothing to compute there.
TELEMAC_GPU_JOB_KINDS = frozenset({"steady", "unsteady", "hydrology", "mesh-convergence", "discharge-series",
                                   "calibration", "calibration-multiflow", "validation"})

#: Every job kind that may compute on the GPU.
GPU_JOB_KINDS = OPENFOAM_GPU_JOB_KINDS | TELEMAC_GPU_JOB_KINDS


def device_folder() -> Path:
    """A folder of this computer that every user can write: ``/tmp/axqua-devices``.

    Not the data folder of the user (code review of 2026-12-09): the GPU belongs to the
    computer, so the jobs of every user of it take turns, and a home folder shared
    between computers must not make the jobs of one wait for the GPU of another. On
    Windows ``%ProgramData%\\axqua-devices``.
    """
    if os.name == "nt":
        import tempfile

        return Path(os.environ.get("ProgramData") or tempfile.gettempdir()) / "axqua-devices"
    return Path("/tmp") / "axqua-devices"


def _host() -> str:
    from axqua.jobs import procs

    return "".join(c if c.isalnum() or c in "-_." else "_" for c in procs.host_id()) or "host"


class DeviceLock:
    """The lock of one device of this computer, held by the operating system.

    A file in :func:`device_folder` named for the device and the computer, locked with
    ``flock`` (``msvcrt.locking`` on Windows). The system releases the lock when the
    process that holds it ends, however it ends, so no lock outlives its job and none
    needs to be judged stale; the file stays and is never deleted (another user could
    not delete it in a folder with the sticky bit). It is opened without following a
    link and made writable for everyone, so that the job that holds it can name itself
    for the jobs that wait. Every user of the computer can therefore also make the GPU
    wait; they share the card anyway.
    """

    def __init__(self, device: str = "gpu", *, folder: str | os.PathLike | None = None) -> None:
        self.folder = Path(folder) if folder is not None else device_folder()
        self.path = self.folder / f"{device}-{_host()}.lock"
        self._fd: int | None = None
        self._writable = False

    def _open(self) -> int:
        self.folder.mkdir(parents=True, exist_ok=True)
        if os.name != "nt":
            try:
                os.chmod(self.folder, 0o1777)       # every user, none removes another's file
            except OSError:
                pass                                # created by another user: theirs to set
        flags = getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
        try:
            fd = os.open(self.path, os.O_RDWR | os.O_CREAT | flags, 0o666)
            self._writable = True
        except PermissionError:
            fd = os.open(self.path, os.O_RDONLY | flags)     # a lock needs no writing
            self._writable = False
        if os.name != "nt" and self._writable:
            try:
                os.fchmod(fd, 0o666)
            except OSError:
                pass                                # not ours: its owner made it so
        return fd

    def acquire(self, purpose: str) -> bool:
        """Take the lock without waiting; ``False`` while another process holds it."""
        if self._fd is not None:
            return True
        fd = self._open()
        try:
            if os.name == "nt":
                import msvcrt

                os.lseek(fd, 1 << 20, os.SEEK_SET)   # a byte past the name of the holder
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(fd)
            return False
        self._fd = fd
        if self._writable:
            import getpass

            try:
                user = getpass.getuser()
            except Exception:  # noqa: BLE001 - a user without a name still computes
                user = ""
            text = f"{purpose}\t{user}\n".encode()
            os.lseek(fd, 0, os.SEEK_SET)
            os.write(fd, text)
            os.ftruncate(fd, len(text))
        return True

    def holder(self) -> str:
        """Who holds the lock, as the holder wrote it: ``"<job>"`` or ``"<job> of <user>"``."""
        try:
            with open(self.path, encoding="utf-8", errors="replace") as stream:
                line = stream.readline().rstrip("\n")
        except OSError:
            return ""
        job, _, user = line.partition("\t")
        import getpass

        try:
            me = getpass.getuser()
        except Exception:  # noqa: BLE001
            me = ""
        return f"{job} of {user}" if user and user != me else job

    def release(self) -> None:
        if self._fd is None:
            return
        fd, self._fd = self._fd, None
        if self._writable:
            # the name goes with the lock: a user who can only read the file takes it
            # without writing a name, and the jobs waiting then would be told of this
            # finished one for as long as that user computes (review of 2026-12-12);
            # an empty file is "another job"
            try:
                os.ftruncate(fd, 0)
            except OSError:
                pass
        try:
            if os.name == "nt":
                import msvcrt

                os.lseek(fd, 1 << 20, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(fd, fcntl.LOCK_UN)
        except OSError:
            pass
        finally:
            os.close(fd)


def on_the_gpu(spec: Any, cfg: Any) -> bool:
    """Whether the job *spec* computes on the GPU, with the case *cfg* as the job sees it."""
    kind = getattr(spec, "kind", None)
    kind = str(getattr(kind, "value", kind) or "")
    if kind in OPENFOAM_GPU_JOB_KINDS:
        block = getattr(cfg, "openfoam", None)
    elif kind in TELEMAC_GPU_JOB_KINDS:
        block = getattr(cfg, "telemac", None)
    else:
        return False
    device = getattr(getattr(spec, "options", None), "device", None)
    return (device or getattr(block, "device", None) or "cpu") == "gpu"


@contextmanager
def held_device(spec: Any, cfg: Any, *, cancel: Any = None, sink: Any = None,
                poll: float | None = None,
                folder: str | os.PathLike | None = None) -> Iterator[DeviceLock | None]:
    """Hold the GPU of this computer for one job, waiting while another job has it.

    OpenFOAM's GPU branch runs one process on one GPU, and a second run on the same card
    shares its memory and its time with the first: on the 6 GB of a laptop GPU the two
    together end in an allocation failure, which reads like a fault of the case. So the
    jobs of every case and every user of this computer that compute on the GPU take
    turns (:class:`DeviceLock`). Jobs on the processor cores are not held (``None``).
    """
    if not on_the_gpu(spec, cfg):
        yield None
        return
    poll = WAIT_POLL if poll is None else poll
    lock = DeviceLock("gpu", folder=folder)
    announced = ""
    while not lock.acquire(spec.job_id):
        who = lock.holder() or "another job"
        if cancel is not None:
            cancel.check()
        if who != announced:
            log.info("waiting for %s, which computes on the GPU", who)
            if sink is not None:
                sink.step(f"waiting for {who} (GPU)")
            announced = who
        time.sleep(poll)
    if announced:
        log.info("%s has left the GPU; starting", announced)
        if sink is not None:
            sink.step("", done=True)
    try:
        yield lock
    finally:
        lock.release()


# ----------------------------------------------------------------------------- tickets


def _ticket_of(folder: Path, job_id: str) -> Path | None:
    queue = folder / QUEUE_NAME
    if not queue.is_dir():
        return None
    return next(iter(sorted(queue.glob(f"*-{job_id}.json"))), None)


def enqueue(folder: str | os.PathLike, spec: Any,
            job_dir: str | os.PathLike | None = None) -> Path | None:
    """Leave the ticket of a job in *folder*. Called when the job is submitted.

    The name of the ticket starts with the time it was written, so that sorting the
    names gives the order of submission. A job that already has a ticket keeps it.
    """
    if not applies(spec):
        return None
    folder = Path(folder)
    existing = _ticket_of(folder, spec.job_id)
    if existing is not None:
        return existing
    queue = folder / QUEUE_NAME
    queue.mkdir(parents=True, exist_ok=True)
    ticket = queue / f"{time.time_ns():020d}-{spec.job_id}.json"
    ticket.write_text(json.dumps({"job_id": spec.job_id,
                                  "job_dir": str(job_dir) if job_dir else "",
                                  "written": time.time()}), encoding="utf-8")
    return ticket


def _abandoned(ticket: Path) -> bool:
    """Whether the job of *ticket* will never take its turn."""
    try:
        data = json.loads(ticket.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return True                                   # unreadable: nobody can own it
    job_dir = data.get("job_dir") or ""
    if not job_dir:
        return False                                  # a job run in this process
    if not Path(job_dir).is_dir():
        return True
    from axqua.jobs import reaper

    # The reaper and not a plain read: a job whose runner died while it waited still
    # says STARTING, and nobody may be looking at it who would correct that.
    try:
        status = reaper.reconcile(job_dir)
    except Exception:                                 # noqa: BLE001 - judged below
        status = None
    if status is not None and status.state.is_terminal:
        return True
    started = bool(status is not None and status.launcher)
    age = time.time() - float(data.get("written") or 0.0)
    return not started and age > TICKET_GRACE


def waiting_in(folder: str | os.PathLike, *, drop: bool = True) -> list[str]:
    """The jobs that hold a ticket in *folder*, oldest first. Drops abandoned tickets, unless *drop* is false (a caller that only looks, such as Clean Up)."""
    queue = Path(folder) / QUEUE_NAME
    if not queue.is_dir():
        return []
    alive = []
    for ticket in sorted(queue.glob("*.json")):
        if not _abandoned(ticket):
            alive.append(ticket.stem.split("-", 1)[1])
        elif drop:
            ticket.unlink(missing_ok=True)
    return alive


def _leave(folder: Path, job_id: str) -> None:
    ticket = _ticket_of(folder, job_id)
    if ticket is not None:
        ticket.unlink(missing_ok=True)
    try:
        (folder / QUEUE_NAME).rmdir()                 # only when it is empty
    except OSError:
        pass


# -------------------------------------------------------------------------------- hold


@contextmanager
def held_for(folder: str | os.PathLike, spec: Any, *, cancel: Any = None,
             sink: Any = None, poll: float | None = None,
             job_dir: str | os.PathLike | None = None
             ) -> Iterator[FolderLock | None]:
    """Hold the simulation folder for one job, waiting for its turn.

    *cancel* is the job's cancel token: a job that is cancelled while it waits leaves
    through it and never takes the lock. *sink* receives the reason for the wait as the
    phase of the job, which is what ``axqua status`` and the job table show.
    """
    if not applies(spec):
        yield None
        return
    folder = Path(folder)
    poll = WAIT_POLL if poll is None else poll
    lock = FolderLock(folder, spec.job_id)
    enqueue(folder, spec, job_dir)                    # a job that was not submitted
    announced = ""
    try:
        while True:
            ahead = waiting_in(folder)
            ahead = ahead[:ahead.index(spec.job_id)] if spec.job_id in ahead else []
            who = ahead[0] if ahead else ""
            elsewhere = ""
            if not who:
                try:
                    lock.acquire(purpose=spec.job_id, break_stale=True)
                    break
                except LockedError:
                    record = lock.owner()
                    who = (record.purpose if record else "") or "another job"
                    elsewhere = _other_computer(record)
            if cancel is not None:
                cancel.check()
            if who != announced:
                if elsewhere:
                    # A lock of another computer is never judged, so a case folder
                    # copied from a computer where a job was running waits forever
                    # (2026-12-10): say where the lock comes from and what frees it.
                    log.warning("waiting for %s, which holds %s on the computer %s. A "
                                "case folder copied from there contains its lock: if %s "
                                "no longer runs there, delete %s", who, folder,
                                elsewhere, who, lock.path)
                else:
                    log.info("waiting for %s, which is working in %s", who, folder)
                if sink is not None:
                    sink.step(f"waiting for {who}"
                              + (f" on the computer {elsewhere}" if elsewhere else ""))
                announced = who
            time.sleep(poll)
    except BaseException:
        _leave(folder, spec.job_id)
        raise
    _leave(folder, spec.job_id)
    if announced:
        log.info("%s is done; starting", announced)
        if sink is not None:
            sink.step("", done=True)
    try:
        yield lock
    finally:
        lock.release()
