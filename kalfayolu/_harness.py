"""Runs one AI-written function on a list of inputs, inside a locked-down process.

This file is not imported by Kalfa Yolu: oracle.py copies it into a temporary folder and runs it as a script,
inside the OS sandbox when there is one. It must only use the standard library.

    python -s -B _harness.py target.py job.json

job.json: {"func": name, "inputs": [repr of an argument tuple, ...], "allowed": [module, ...],
           "call_timeout": seconds per call, "cpu_limit": seconds for the whole process}

The result is written to the original stdout as "@@KALFAYOLU@@" + JSON: one entry per input
(["ok", repr(result), repr(args after the call)], ["err", exception type] or ["timeout"]),
or {"fatal": exception type} when the code can't even be loaded.
"""
import ast
import copy
import importlib
import inspect
import itertools
import json
import os
import re
import signal
import sys

MARKER = "\n@@KALFAYOLU@@"

# Top-level statements that are executed. Calls such as main() and `if __name__ == "__main__":` are skipped.
KEEP = (ast.Import, ast.ImportFrom, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Assign, ast.AnnAssign)

# Audit events that are always refused: files, processes, network and other side effects.
BLOCK = ("os.", "subprocess.", "socket.", "shutil.", "ctypes.", "pty.", "urllib.", "http.", "ftplib.",
         "smtplib.", "poplib.", "imaplib.", "nntplib.", "telnetlib.", "webbrowser.", "sqlite3.", "winreg.",
         "msvcrt.", "fcntl.", "mmap.", "glob.", "pathlib.", "tempfile.", "syslog.", "resource.", "signal.",
         "sys.addaudithook", "sys.setprofile", "sys.settrace", "pickle.", "shelve.", "builtins.input",
         "_posixsubprocess", "_winapi.", "_overlapped.", "_wmi.", "winsound.", "cpython.remote_debugger",
         "sys.remote_exec")

# Some dangerous modules are loaded at startup (on Windows, _winapi), and importlib.import_module() raises no
# audit "import" event at all, so the allowlist alone can't keep them out. A None entry in sys.modules makes
# every kind of import of that name fail. Modules that already hold a reference keep it.
POISON = ("_winapi", "_overlapped", "msvcrt", "winreg", "_wmi", "_posixsubprocess", "_ctypes", "ctypes",
          "_socket", "socket", "_ssl", "ssl", "subprocess", "_multiprocessing", "multiprocessing",
          "_posixshmem", "pty", "fcntl", "mmap")


class Slow(BaseException):
    """Raised by the per-call timer; a BaseException so the target's `except Exception` can't swallow it."""


def main():
    src_path, job_path = sys.argv[1], sys.argv[2]
    with open(job_path, encoding="utf-8") as f:
        job = json.load(f)
    func, inputs, allowed = job["func"], job["inputs"], set(job["allowed"])

    try:
        with open(src_path, "rb") as f:
            tree = ast.parse(f.read())
        tree.body = [n for n in tree.body if isinstance(n, KEEP)]
        code = compile(tree, "target.py", "exec")
    except BaseException as e:  # report it instead of dying silently
        os.write(1, (MARKER + json.dumps({"fatal": type(e).__name__})).encode())
        os._exit(0)

    # Load the allowed modules the code imports (and what they need) before the doors close.
    for n in ast.walk(tree):
        names = ([x.name for x in n.names] if isinstance(n, ast.Import)
                 else [n.module] if isinstance(n, ast.ImportFrom) and n.module else [])
        for name in names:
            if name in allowed or name.split(".")[0] in allowed:
                try:
                    importlib.import_module(name)
                except Exception:
                    pass

    out_fd = os.dup(1)  # results go here; the target's own output is discarded
    null = os.open(os.devnull, os.O_WRONLY)
    os.dup2(null, 1)
    os.dup2(null, 2)
    sys.stdout = sys.stderr = open(os.devnull, "w")
    roots = {os.path.realpath(p) for p in (sys.prefix, sys.base_prefix, sys.exec_prefix,
                                           os.path.dirname(os.__file__))}
    sys.path[:] = [p for p in sys.path if p and any(os.path.realpath(p).startswith(r) for r in roots)]
    os.chdir(os.path.dirname(os.path.abspath(src_path)))
    limit_resources(job["cpu_limit"])

    def under_python(p):
        try:
            p = os.path.realpath(os.fsdecode(p))
        except Exception:
            return False
        return any(p == r or p.startswith(r + os.sep) for r in roots)

    def audit(event, args):
        if event == "import":
            name = args[0] or ""
            if name in allowed or name.split(".")[0] in allowed or name.startswith("encodings."):
                return
            raise PermissionError("import " + name)
        if event == "open":
            path, mode = args[0], args[1]
            if mode in (None, "r", "rb") and isinstance(path, (str, bytes)) and under_python(path):
                return
            raise PermissionError("open")
        if event in ("os.listdir", "os.scandir") and args and args[0] is not None and under_python(args[0]):
            return
        if event.startswith(BLOCK):
            raise PermissionError(event)

    for name in POISON:
        sys.modules[name] = None
    sys.addaudithook(audit)  # from here on, there is no way to remove it

    def emit(obj):
        os.write(out_fd, (MARKER + json.dumps(obj)).encode())

    ns = {"__name__": "kalfayolu_target"}
    try:
        exec(code, ns)
        fn = ns[func]
    except BaseException as e:
        emit({"fatal": type(e).__name__})
        os._exit(0)

    emit(run_all(fn, inputs, job["call_timeout"]))
    os._exit(0)  # skip interpreter shutdown: no atexit handlers of the target


def limit_resources(cpu_seconds):
    try:
        import resource
    except ImportError:  # Windows
        return
    for lim, val in ((resource.RLIMIT_CPU, cpu_seconds), (resource.RLIMIT_FSIZE, 0),
                     (getattr(resource, "RLIMIT_NPROC", None), 0),
                     (getattr(resource, "RLIMIT_AS", None), 2 << 30)):
        if lim is not None:
            try:
                resource.setrlimit(lim, (val, val))
            except (ValueError, OSError):
                pass


def norm(v):
    return re.sub(r" at 0x[0-9a-fA-F]+", "", repr(v))[:2000]


def run_all(fn, inputs, call_timeout):
    timer = hasattr(signal, "setitimer")  # not on Windows: there the process-wide timeout applies

    def alarm(*_):
        raise Slow()

    if timer:
        signal.signal(signal.SIGALRM, alarm)
    out = []
    for raw in inputs:
        work = copy.deepcopy(ast.literal_eval(raw))
        if timer:
            signal.setitimer(signal.ITIMER_REAL, call_timeout)
        try:
            r = fn(*work)
            if inspect.isgenerator(r):
                r = list(itertools.islice(r, 1000))
            out.append(["ok", norm(r), norm(work)])
        except Slow:
            out.append(["timeout"])
        except RecursionError:
            out.append(["err", "RecursionError"])
        except Exception as e:
            out.append(["err", type(e).__name__])
        finally:
            if timer:
                signal.setitimer(signal.ITIMER_REAL, 0)
    return out


if __name__ == "__main__":
    main()
