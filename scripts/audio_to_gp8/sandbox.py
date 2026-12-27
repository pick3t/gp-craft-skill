"""Optional Linux worker isolation. A failed namespace setup never falls back to the host."""

import ctypes as ct
import errno
import os
import shutil
import socket
import subprocess
import sys
import tempfile
from pathlib import Path


def socket_filter():
    """Network namespaces alone do not isolate WSL host VM sockets."""
    lib = ct.CDLL("libseccomp.so.2")
    ptr = ct.c_void_p
    lib.seccomp_init.restype = ptr
    lib.seccomp_syscall_resolve_name.restype = ct.c_int
    ctx = ptr(lib.seccomp_init(0x7FFF0000))  # SCMP_ACT_ALLOW
    if not ctx:
        raise OSError("seccomp unavailable")
    with tempfile.TemporaryFile() as policy:
        fd = os.dup(policy.fileno())
    try:

        class ArgCmp(ct.Structure):
            _fields_ = [
                ("arg", ct.c_uint),
                ("op", ct.c_int),
                ("a", ct.c_uint64),
                ("b", ct.c_uint64),
            ]

        # Linux AF_VSOCK is 40 even on Python builds without its symbolic name.
        family = ArgCmp(0, 4, getattr(socket, "AF_VSOCK", 40), 0)  # SCMP_CMP_EQ
        for syscall, cmp in [(b"socket", family), (b"io_uring_setup", None)]:
            nr = lib.seccomp_syscall_resolve_name(syscall)
            if nr < 0 or lib.seccomp_rule_add_array(
                ctx,
                0x50000 | errno.EPERM,
                nr,
                int(cmp is not None),
                ct.byref(cmp) if cmp is not None else None,
            ):
                raise OSError("cannot build socket policy")
        if lib.seccomp_export_bpf(ctx, fd):
            raise OSError("cannot export socket policy")
        os.lseek(fd, 0, os.SEEK_SET)
        return fd
    except BaseException:
        os.close(fd)
        raise
    finally:
        lib.seccomp_release(ctx)


def launch(code, job, runtime, command, gpu):
    if sys.platform != "linux" or not shutil.which("bwrap"):
        raise RuntimeError("--sandbox requires Linux with bubblewrap")
    runtime = runtime.resolve(strict=True)
    if (
        not runtime.is_dir()
        or runtime in (Path("/"), Path.home())
        or any(p.is_relative_to(runtime) for p in (code, job, Path.home()))
    ):
        raise ValueError("mount only a dedicated interpreter and model directory")
    args = [
        "bwrap",
        "--unshare-user",
        "--disable-userns",
        "--unshare-net",
        "--unshare-pid",
        "--unshare-uts",
        "--unshare-ipc",
        "--new-session",
        "--hostname",
        "audio",
        "--cap-drop",
        "ALL",
        "--die-with-parent",
        "--clearenv",
        "--proc",
        "/proc",
        "--dev",
        "/dev",
        "--tmpfs",
        "/tmp",
        "--dir",
        "/tmp/anon",
    ]
    for root in ("/usr/bin", "/usr/lib", "/usr/lib64", "/usr/share", "/etc/ld.so.cache"):
        if Path(root).exists():
            args += ["--ro-bind", root, root]
    for folder in ("bin", "lib", "lib64"):
        p = Path("/") / folder
        if p.is_symlink():
            args += ["--symlink", os.readlink(p), str(p)]
        elif p.exists():
            args += ["--ro-bind", str(p), str(p)]
    # Some distributions route the system BLAS and LAPACK sonames through alternatives.
    for lib in Path("/etc/alternatives").glob("liblapack.so*"):
        args += ["--ro-bind", str(lib), str(lib)]
    for lib in Path("/etc/alternatives").glob("libblas.so*"):
        args += ["--ro-bind", str(lib), str(lib)]
    libraries = []
    if gpu:
        for p in [Path("/dev/dxg"), *Path("/dev").glob("nvidia*")]:
            if p.exists():
                args += ["--dev-bind", str(p), str(p)]
        libraries = [
            str(p)
            for p in [
                Path("/usr/lib/wsl/lib"),
                *sorted(runtime.glob("*/lib/python*/site-packages/nvidia/*/lib")),
            ]
            if p.is_dir()
        ]
    args += [
        "--ro-bind",
        str(runtime),
        str(runtime),
        "--ro-bind",
        str(code / "scripts"),
        "/code/scripts",
        "--ro-bind",
        str(job / "input"),
        "/input",
        "--bind",
        str(job / "work"),
        "/work",
        "--bind",
        str(job / "out"),
        "/out",
    ]
    env = dict(
        GP_WORKER_ONLY="1",
        HOME="/tmp/anon",
        LANG="C.UTF-8",
        PATH="/usr/bin:/bin",
        TMPDIR="/tmp",
        NUMBA_CACHE_DIR="/tmp/numba",
        PYTHONNOUSERSITE="1",
        LD_LIBRARY_PATH=":".join(libraries),
    )
    for k, v in env.items():
        args += ["--setenv", k, v]
    fd = socket_filter()
    try:
        args += ["--chdir", "/code", "--remount-ro", "/", "--seccomp", str(fd), "--", *command]
        subprocess.run(args, pass_fds=(fd,), stdin=subprocess.DEVNULL, check=True)
    finally:
        os.close(fd)
