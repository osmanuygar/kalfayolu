"""Grading without git or a test suite: the original function is the reference.

The original and the candidate run in separate processes on the same inputs and their results are compared.
Only top-level code that defines things (imports, functions, classes, constants) is executed; calls such as
main() or an `if __name__ == "__main__":` block are skipped.
"""
from __future__ import annotations

import ast
import functools
import hashlib
import itertools
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from . import mutate
from .i18n import t

CALL_TIMEOUT = 2     # seconds per call
RUN_TIMEOUT = 30     # seconds per process
MAX_INPUTS = 40
MIN_OK = 3           # inputs that must return normally for a function to be usable

# Code from an AI (or from a prompt-injected agent) is untrusted. It runs only if it passes a static check
# (an allowlist of pure modules, no reflection), and then inside a process with an audit hook that refuses
# files, network, processes and other side effects, an empty environment and resource limits.
ALLOWED_IMPORTS = {
    "__future__", "abc", "array", "base64", "binascii", "bisect", "calendar", "cmath", "collections",
    "colorsys", "contextlib", "copy", "dataclasses", "datetime", "decimal", "difflib", "enum", "fnmatch",
    "fractions", "functools", "hashlib", "heapq", "hmac", "html", "ipaddress", "itertools", "json",
    "keyword", "math", "numbers", "operator", "posixpath", "pprint", "random", "re", "shlex", "statistics",
    "string", "struct", "textwrap", "typing", "unicodedata", "uuid", "zlib", "os.path",
}
# Pure stdlib helpers that allowed modules load lazily (e.g. strptime loads locale). The target can't
# import these itself (the static check refuses them); side effects stay blocked by the audit hook.
RUNTIME_EXTRA = {
    "locale", "contextvars", "weakref", "warnings", "types", "copyreg", "reprlib", "inspect", "dis", "opcode",
    "token", "tokenize", "linecache", "ast", "collections.abc", "sre_compile", "sre_parse", "sre_constants",
    "encodings", "codecs", "stringprep", "numbers", "string", "keyword", "functools", "operator", "enum",
}
# Private C accelerators of the allowed modules. Only these "_" modules may load at runtime: a blanket "_*"
# rule let code reach _ctypes, _posixsubprocess or _winapi (process creation on Windows).
RUNTIME_PRIVATE = {
    "_strptime", "_locale", "_decimal", "_pydecimal", "_datetime", "_pydatetime", "_json", "_statistics",
    "_uuid", "_random", "_sha1", "_sha2", "_sha3", "_md5", "_blake2", "_hashlib", "_bisect", "_heapq",
    "_struct", "_contextvars", "_string", "_weakrefset", "_collections_abc", "_py_abc", "_markupbase",
    "_colorize", "_opcode", "_opcode_metadata", "_tokenize", "_sre", "_functools", "_operator",
    "_collections", "_abc", "_typing", "_warnings", "_codecs", "_stat",
}
FORBIDDEN_NAMES = {
    "open", "exec", "eval", "compile", "__import__", "input", "breakpoint", "help", "getattr", "setattr",
    "delattr", "globals", "locals", "vars", "__builtins__", "__loader__", "__spec__", "memoryview", "exit", "quit",
    # indirect reflection and eval: attrgetter("__globals__"), get_type_hints() evaluates string annotations
    "attrgetter", "methodcaller", "get_type_hints", "get_annotations", "ForwardRef", "evaluate_forward_ref",
    "_eval_type", "_type_check",
}
FORBIDDEN_ATTRS = {
    "__class__", "__bases__", "__base__", "__mro__", "__subclasses__", "__globals__", "__builtins__", "__code__",
    "__closure__", "__dict__", "__getattribute__", "__import__", "__loader__", "__spec__", "__func__", "__self__",
    "__reduce__", "__reduce_ex__", "__traceback__", "__wrapped__", "f_globals", "f_locals", "f_back",
    "f_builtins", "f_code", "gi_frame", "gi_code", "cr_frame", "ag_frame", "tb_frame", "co_code", "mro",
    "system", "popen", "remove", "unlink", "rmtree", "write_text", "write_bytes", "environ", "getenv",
    # reaching other modules through an allowed one: shlex.sys.modules, random._os, ...
    "sys", "_sys", "os", "_os", "modules", "importlib", "import_module", "builtins", "_builtins",
    "subprocess", "_posixsubprocess", "_winapi", "ctypes", "_ctypes", "posix", "nt", "_io", "_thread",
} | FORBIDDEN_NAMES
DUNDER_IN_TEXT = re.compile(r"__(" + "|".join(sorted(x.strip("_") for x in FORBIDDEN_ATTRS if x.startswith("__")))
                            + r")__")

HARNESS = r"""
import ast, copy, inspect, itertools, json, os, re, signal, sys

src_path, func, inputs_path, allowed_path = sys.argv[1:5]
with open(inputs_path) as f:
    inputs = json.load(f)
with open(allowed_path) as f:
    allowed = set(json.load(f))
KEEP = (ast.Import, ast.ImportFrom, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef,
        ast.Assign, ast.AnnAssign)
try:
    with open(src_path, "rb") as f:
        tree = ast.parse(f.read())
    tree.body = [n for n in tree.body if isinstance(n, KEEP)]
    code = compile(tree, "target.py", "exec")
except BaseException as e:  # report it instead of dying silently
    os.write(1, ("\n@@KALFAYOLU@@" + json.dumps({"fatal": type(e).__name__})).encode())
    os._exit(0)
import importlib
for n in ast.walk(tree):  # load allowed modules (and what they need) before the doors close
    for name in ([x.name for x in n.names] if isinstance(n, ast.Import)
                 else [n.module] if isinstance(n, ast.ImportFrom) and n.module else []):
        if name in allowed or name.split(".")[0] in allowed:
            try:
                importlib.import_module(name)
            except Exception:
                pass

out_fd = os.dup(1)                     # results go here; the target's own output is discarded
null = os.open(os.devnull, os.O_WRONLY)
os.dup2(null, 1)
os.dup2(null, 2)
sys.stdout = sys.stderr = open(os.devnull, "w")
roots = {os.path.realpath(p) for p in (sys.prefix, sys.base_prefix, sys.exec_prefix,
                                       os.path.dirname(os.__file__))}
sys.path[:] = [p for p in sys.path if p and any(os.path.realpath(p).startswith(r) for r in roots)]
os.chdir(os.path.dirname(os.path.abspath(src_path)))

try:
    import resource
    for lim, val in ((resource.RLIMIT_CPU, %(cpu)d), (resource.RLIMIT_FSIZE, 0),
                     (getattr(resource, "RLIMIT_NPROC", None), 0),
                     (getattr(resource, "RLIMIT_AS", None), 2 << 30)):
        if lim is not None:
            try:
                resource.setrlimit(lim, (val, val))
            except (ValueError, OSError):
                pass
except ImportError:
    pass

def under_python(p):
    try:
        p = os.path.realpath(os.fsdecode(p))
    except Exception:
        return False
    return any(p == r or p.startswith(r + os.sep) for r in roots)

BLOCK = ("os.", "subprocess.", "socket.", "shutil.", "ctypes.", "pty.", "urllib.", "http.", "ftplib.",
         "smtplib.", "poplib.", "imaplib.", "nntplib.", "telnetlib.", "webbrowser.", "sqlite3.", "winreg.",
         "msvcrt.", "fcntl.", "mmap.", "glob.", "pathlib.", "tempfile.", "syslog.", "resource.", "signal.",
         "sys.addaudithook", "sys.setprofile", "sys.settrace", "pickle.", "shelve.", "builtins.input",
         "_posixsubprocess", "_winapi.", "_overlapped.", "_wmi.", "winsound.", "cpython.remote_debugger",
         "sys.remote_exec")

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

# Some dangerous modules are loaded at startup (on Windows, _winapi), and importlib.import_module() raises no
# audit "import" event at all, so the allowlist alone can't keep them out. A None entry in sys.modules makes
# every kind of import of that name fail. Modules that already hold a reference keep it.
for name in ("_winapi", "_overlapped", "msvcrt", "winreg", "_wmi", "_posixsubprocess", "_ctypes", "ctypes",
             "_socket", "socket", "_ssl", "ssl", "subprocess", "_multiprocessing", "multiprocessing",
             "_posixshmem", "pty", "fcntl", "mmap"):
    sys.modules[name] = None

sys.addaudithook(audit)

def emit(obj):
    os.write(out_fd, ("\n@@KALFAYOLU@@" + json.dumps(obj)).encode())

ns = {"__name__": "kalfayolu_target"}
try:
    exec(code, ns)
    fn = ns[func]
except BaseException as e:
    emit({"fatal": type(e).__name__})
    os._exit(0)

class Slow(BaseException):
    pass

def alarm(*_):
    raise Slow()

timer = hasattr(signal, "setitimer")
if timer:
    signal.signal(signal.SIGALRM, alarm)

def norm(v):
    return re.sub(r" at 0x[0-9a-fA-F]+", "", repr(v))[:2000]

out = []
for raw in inputs:
    args = ast.literal_eval(raw)
    work = copy.deepcopy(args)
    if timer:
        signal.setitimer(signal.ITIMER_REAL, %(timeout)s)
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
emit(out)
os._exit(0)
""" % {"timeout": CALL_TIMEOUT, "cpu": RUN_TIMEOUT}


class OracleError(Exception):
    pass


def python() -> str:
    return os.environ.get("KALFAYOLU_PYTHON") or sys.executable


# ---------- which functions can be graded this way ----------

def _defined_top(tree):
    return [n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef,
                                                   ast.Assign, ast.AnnAssign, ast.Import, ast.ImportFrom))]


def unusable(raw: bytes, func: str) -> str | None:
    """Reason why a function can't be graded by comparison, or None."""
    try:
        tree = mutate.parse(raw)
    except (SyntaxError, ValueError):
        return "syntax"
    fn = next((n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
               and n.name == func), None)
    if fn is None:
        return "missing"
    if isinstance(fn, ast.AsyncFunctionDef):
        return "async"
    a = fn.args
    if any(k.arg for k, d in zip(a.kwonlyargs, a.kw_defaults) if d is None):
        return "required keyword-only arguments"
    for n in ast.walk(ast.Module(body=_defined_top(tree), type_ignores=[])):
        if isinstance(n, ast.Import):
            bad = next((x.name for x in n.names if x.name not in ALLOWED_IMPORTS
                        and x.name.split(".")[0] not in ALLOWED_IMPORTS - {"os.path"}), None)
            if bad or any(x.name == "os.path" and not x.asname for x in n.names):
                return f"not run: import {bad or 'os'}"
        elif isinstance(n, ast.ImportFrom):
            mod = n.module or ""
            if n.level or (mod not in ALLOWED_IMPORTS and mod.split(".")[0] not in ALLOWED_IMPORTS - {"os.path"}):
                return f"not run: import {mod or '.'}"
            if mod == "os" and any(x.name != "path" for x in n.names):
                return "not run: import os"
            bad = next((x.name for x in n.names if x.name in FORBIDDEN_ATTRS or x.name == "*"), None)
            if bad:
                return f"not run: from {mod} import {bad}"
        elif isinstance(n, ast.Name) and n.id in FORBIDDEN_NAMES:
            return f"not run: {n.id}"
        elif isinstance(n, ast.Attribute) and n.attr in FORBIDDEN_ATTRS:
            return f"not run: .{n.attr}"
        elif isinstance(n, ast.Constant) and isinstance(n.value, str) and (
                re.search(r"\{[^}]*\.__", n.value) or DUNDER_IN_TEXT.search(n.value)):
            return "not run: text names Python internals"
    return None


# ---------- inputs ----------

INT = [0, 1, -1, 2, 3, 5, 7, 10, 100]
FLOAT = [0.0, 1.5, -2.25, 3.0, 10.0]
STR = ["", "a", "abc", "Hello World", "a,b,c", " x ", "ığüşöç", "aab"]
LISTS = [[], [1], [3, 1, 2], [0, -1, 5, 5], [10, 20, 30, 40], [2, 2]]
STR_LISTS = [[], ["a"], ["b", "a", "c"], ["x", "x"]]
DICTS = [{}, {"a": 1}, {"a": 1, "b": 2}, {"x": -3}]


def _constants(fn):
    ints, strs = set(), set()
    for n in ast.walk(fn):
        if isinstance(n, ast.Constant):
            if type(n.value) is int and abs(n.value) < 10**6:
                ints.update({n.value - 1, n.value, n.value + 1})
            elif isinstance(n.value, str) and len(n.value) < 40:
                strs.add(n.value)
    return sorted(ints), sorted(strs)


def _pool(ann, default, ints, strs):
    name = ast.unparse(ann).replace(" ", "") if ann is not None else ""
    base = name.split("[")[0].split(".")[-1].lower()
    inner = name[name.find("[") + 1:-1] if "[" in name else ""
    if "|None" in name or "None|" in name or base == "optional":
        stripped = name.replace("|None", "").replace("None|", "")
        if base == "optional":
            stripped = inner
        sub = _pool(ast.parse(stripped, mode="eval").body if stripped else None, default, ints, strs)
        return sub + [None]
    if base == "int":
        return INT + ints
    if base == "float":
        return FLOAT + [float(i) for i in ints]
    if base == "str":
        return STR + strs
    if base == "bool":
        return [True, False]
    if base in ("list", "sequence", "iterable", "collection"):
        return STR_LISTS if inner.lower() == "str" else LISTS + [[i] for i in ints[:3]]
    if base in ("tuple",):
        return [tuple(x) for x in LISTS]
    if base in ("set", "frozenset"):
        return [set(x) for x in LISTS]
    if base in ("dict", "mapping"):
        return DICTS
    if ann is None and default is not None:
        return _pool(ast.parse(type(default).__name__, mode="eval").body, None, ints, strs) + [default]
    if ann is None:
        return INT + ints + STR[:5] + strs[:5] + LISTS + [None]
    return []  # unknown class: can't build it


def candidates(raw: bytes, func: str, examples=()) -> list[str]:
    """Argument tuples (as repr strings) to try, examples first."""
    fn = next(n for n in mutate.parse(raw).body if isinstance(n, ast.FunctionDef) and n.name == func)
    out = []
    for e in examples or ():
        try:
            v = ast.literal_eval(f"({e},)") if not str(e).strip().startswith("(") else ast.literal_eval(e)
            out.append(repr(tuple(v) if isinstance(v, (tuple, list)) else (v,)))
        except (ValueError, SyntaxError, TypeError, MemoryError, RecursionError):
            continue
        if len(out) >= 20:
            break
    a = fn.args
    params = a.posonlyargs + a.args
    defaults = [None] * (len(params) - len(a.defaults)) + [
        ast.literal_eval(d) if _literal(d) else None for d in a.defaults]
    ints, strs = _constants(fn)
    pools = [_pool(p.annotation, d, ints, strs) for p, d in zip(params, defaults)]
    if any(not p for p in pools):
        return out
    rnd = random.Random(hashlib.sha256(raw + func.encode()).digest())
    combos = set()
    total = 1
    for p in pools:
        total *= len(p)
    if total <= 200:
        combos = {repr(c) for c in itertools.product(*pools)}
    else:
        for _ in range(400):
            combos.add(repr(tuple(rnd.choice(p) for p in pools)))
            if len(combos) >= 200:
                break
    combos = sorted(combos)
    rnd.shuffle(combos)
    return out + [c for c in combos if c not in out]


def _literal(node):
    try:
        ast.literal_eval(node)
        return True
    except (ValueError, SyntaxError, TypeError):
        return False


# ---------- running ----------

# ---------- operating-system sandbox ----------
#
# The last and strongest layer: the kernel enforces it, so it holds even if Python's own checks are bypassed.
# macOS: sandbox-exec (Seatbelt). Linux: bubblewrap (namespaces). KALFAYOLU_SANDBOX=auto (default) uses one
# when it is available, required refuses to run code without one, off skips it.

# Where secrets live on macOS. Reading data from here is denied; Python and the work folder are re-allowed.
MAC_PRIVATE = ["/Users", "/private/var", "/private/etc", "/private/tmp", "/Volumes", "/Library/Keychains",
               "/Library/Application Support", "/opt/homebrew/etc", "/usr/local/etc", "/opt/homebrew/var",
               "/usr/local/var", "/root", "/home"]
MAC_PUBLIC = ["/private/var/db/timezone", "/private/var/db/dyld", "/private/etc/localtime"]
# What a Linux sandbox can see, read-only. Nothing else exists inside it (no /home, no /root, no /etc secrets).
LINUX_RO = ["/usr", "/bin", "/sbin", "/lib", "/lib32", "/lib64", "/libx32", "/etc/ld.so.cache",
            "/etc/ld.so.conf", "/etc/ld.so.conf.d", "/etc/localtime", "/etc/alternatives", "/usr/share/zoneinfo"]


def sandbox_mode() -> str:
    mode = os.environ.get("KALFAYOLU_SANDBOX", "auto").lower()
    return mode if mode in ("auto", "required", "off") else "auto"


@functools.lru_cache(maxsize=None)
def _prefixes(py: str) -> tuple[str, ...]:
    """Folders Python needs: its install, the virtualenv and their real paths."""
    found = {str(Path(py).parent.parent), str(Path(os.path.realpath(py)).parent.parent)}
    try:
        p = subprocess.run([py, "-I", "-c", "import sys, json; print(json.dumps([sys.prefix, sys.base_prefix, "
                            "sys.exec_prefix, sys.base_exec_prefix]))"], capture_output=True, text=True,
                           timeout=20, env=_env(), stdin=subprocess.DEVNULL)
        found.update(json.loads(p.stdout))
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass
    out = set()
    for f in found:
        if f and f != "/":
            out.update({f, os.path.realpath(f)})
    return tuple(sorted(x for x in out if x not in ("/", "/usr", "/usr/local", "/opt/homebrew")))


def _sbpl(path: str) -> str:
    # Quoted, with \\ and \" escaped. Non-ASCII stays UTF-8: SBPL doesn't understand \\u escapes, and an
    # escaped "ü" made the profile unusable, which silently turned the sandbox off for such paths.
    return json.dumps(path, ensure_ascii=False)


def _mac_profile(py: str, work: Path) -> str:
    pre = _prefixes(py)
    execs = [f"(literal {_sbpl(py)})", f"(literal {_sbpl(os.path.realpath(py))})"]
    execs += [f"(subpath {_sbpl(x)})" for x in pre]
    home = os.path.realpath(os.path.expanduser("~"))
    private = MAC_PRIVATE + ([home] if home not in ("/", "") else [])
    allow = list(pre) + [os.path.realpath(work)]
    return "\n".join([
        "(version 1)",
        "(allow default)",
        "(deny network*)",
        "(deny process-fork)",
        "(deny process-exec)",
        "(allow process-exec " + " ".join(execs) + ")",
        "(deny file-write*)",
        '(allow file-write-data (literal "/dev/null"))',
        "(deny file-read-data " + " ".join(f"(subpath {_sbpl(x)})" for x in private) + ")",
        "(allow file-read-data " + " ".join(f"(subpath {_sbpl(x)})" for x in allow)
        + " " + " ".join(f"(subpath {_sbpl(x)})" for x in MAC_PUBLIC) + ")",
        "(deny mach-lookup)", "(deny mach-register)", "(deny ipc-posix*)", "(deny appleevent-send)",
        "(deny iokit-open)", "(deny user-preference-write)", "(deny system-privilege)",
    ])


def _linux_args(py: str, work: Path) -> list[str]:
    args = ["--unshare-all", "--die-with-parent", "--new-session", "--cap-drop", "ALL",
            "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp"]
    for path in LINUX_RO + list(_prefixes(py)):
        if os.path.islink(path) and path.count("/") == 1:  # /lib -> usr/lib on merged-/usr systems
            args += ["--symlink", os.readlink(path), path]
        else:
            args += ["--ro-bind-try", path, path]
    w = os.path.realpath(work)
    # Make the whole box read-only, including the scratch /tmp bubblewrap creates for mount points.
    return args + ["--ro-bind", w, w, "--remount-ro", "/tmp", "--remount-ro", "/", "--chdir", w]


def _wrap(argv: list[str], work: Path, kind: str) -> list[str]:
    if kind == "sandbox-exec":
        return ["/usr/bin/sandbox-exec", "-p", _mac_profile(argv[0], work)] + argv
    if kind == "bwrap":
        return [shutil.which("bwrap") or "bwrap"] + _linux_args(argv[0], work) + argv
    return argv


@functools.lru_cache(maxsize=None)
def _probe(kind: str, py: str) -> bool:
    """The sandbox must start Python and must stop it reading a private file."""
    with tempfile.TemporaryDirectory(prefix="kalfayolu-") as tmp, \
            tempfile.TemporaryDirectory(prefix="kalfayolu-secret-") as other:
        work, secret = Path(tmp), Path(other) / "secret.txt"
        secret.write_text("secret", "utf-8")
        (work / "probe.py").write_text(
            "try:\n    open(%r).read()\n    print('leak')\nexcept OSError:\n    print('ok')\n" % str(secret), "utf-8")
        try:
            p = subprocess.run(_wrap([py, "-s", "-B", str(work / "probe.py")], work, kind), capture_output=True,
                               text=True, timeout=30, env=_env(), stdin=subprocess.DEVNULL, cwd=work)
        except (OSError, subprocess.TimeoutExpired):
            return False
        return p.returncode == 0 and p.stdout.strip() == "ok"


def sandbox() -> str | None:
    """The OS sandbox that will be used: "sandbox-exec", "bwrap" or None."""
    if sandbox_mode() == "off":
        return None
    kind = None
    if sys.platform == "darwin" and os.path.exists("/usr/bin/sandbox-exec"):
        kind = "sandbox-exec"
    elif sys.platform.startswith("linux") and shutil.which("bwrap"):
        kind = "bwrap"
    if kind and _probe(kind, python()):
        return kind
    if sandbox_mode() == "auto" and not (sys.platform == "darwin" or sys.platform.startswith("linux")):
        # No OS sandbox and no resource limits here (Windows): the audit hook would be the last line.
        raise OracleError(t("there is no OS sandbox on this system, so AI code is not run. To run it anyway, "
                            "with only Python-level protection: set KALFAYOLU_SANDBOX=off",
                            "bu sistemde işletim sistemi sandbox'ı yok, bu yüzden AI kodu çalıştırılmıyor. Yine de "
                            "yalnızca Python düzeyinde korumayla çalıştırmak için: KALFAYOLU_SANDBOX=off"))
    if sandbox_mode() == "required":
        raise OracleError(t("no working OS sandbox (install bubblewrap on Linux, or set KALFAYOLU_SANDBOX=auto)",
                            "çalışan bir işletim sistemi sandbox'ı yok (Linux'ta bubblewrap kur ya da "
                            "KALFAYOLU_SANDBOX=auto yap)"))
    return None


def _env() -> dict:
    """An empty environment: AI code must not see your tokens or keys."""
    env = {"PYTHONHASHSEED": "0", "PYTHONDONTWRITEBYTECODE": "1", "PYTHONIOENCODING": "utf-8",
           "PATH": os.defpath, "LC_ALL": "C.UTF-8"}
    for k in ("SYSTEMROOT", "WINDIR"):  # Windows can't start Python without these
        if k in os.environ:
            env[k] = os.environ[k]
    return env


def run(raw: bytes, func: str, inputs: list[str]) -> list:
    """Runs func from raw on each input in a fresh, locked-down process. -> one result per input"""
    if not re.fullmatch(r"[A-Za-z_]\w*", func):
        raise OracleError("bad function name")
    with tempfile.TemporaryDirectory(prefix="kalfayolu-") as tmp:
        d = Path(tmp)
        (d / "harness.py").write_text(HARNESS, "utf-8")
        (d / "target.py").write_bytes(raw)
        (d / "inputs.json").write_text(json.dumps(inputs), "utf-8")
        (d / "allowed.json").write_text(json.dumps(sorted(ALLOWED_IMPORTS | RUNTIME_EXTRA | RUNTIME_PRIVATE)), "utf-8")
        try:
            argv = [python(), "-s", "-B", str(d / "harness.py"), str(d / "target.py"), func,
                    str(d / "inputs.json"), str(d / "allowed.json")]
            p = subprocess.run(_wrap(argv, d, sandbox()),
                               cwd=d, env=_env(), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                               stderr=subprocess.DEVNULL, timeout=RUN_TIMEOUT)
        except subprocess.TimeoutExpired:
            raise OracleError("timeout")
        except OSError as e:
            raise OracleError(str(e))
    text = p.stdout[-5_000_000:].decode("utf-8", "replace")
    marker = text.rfind("@@KALFAYOLU@@")
    if marker < 0:
        raise OracleError("no result")
    try:
        res = json.loads(text[marker + len("@@KALFAYOLU@@"):])
    except ValueError:
        raise OracleError("bad result")
    if isinstance(res, dict):
        raise OracleError(str(res.get("fatal")))
    if not isinstance(res, list) or len(res) != len(inputs):
        raise OracleError("bad result")
    return res


def baseline(raw: bytes, func: str, examples=()) -> tuple[list[str], list]:
    """Picks inputs the original handles. -> (inputs, expected results)"""
    tried = candidates(raw, func, examples)
    if not tried:
        raise OracleError("no inputs")
    first, second = run(raw, func, tried), None
    keep = [(i, r) for i, r in zip(tried, first)
            if r[0] == "ok" or (r[0] == "err" and r[1] not in ("TypeError", "AttributeError", "NameError"))]
    if sum(r[0] == "ok" for _, r in keep) < MIN_OK:
        raise OracleError("the function doesn't run on generated inputs")
    ok = [x for x in keep if x[1][0] == "ok"]
    err = [x for x in keep if x[1][0] != "ok"]
    keep = (ok[:MAX_INPUTS - min(len(err), MAX_INPUTS // 4)] + err[:MAX_INPUTS // 4])
    inputs = [i for i, _ in keep]
    second = run(raw, func, inputs)  # drop anything that isn't repeatable
    stable = [(i, r) for (i, r), s in zip(keep, second) if r == s]
    if sum(r[0] == "ok" for _, r in stable) < MIN_OK:
        raise OracleError("results are not repeatable")
    return [i for i, _ in stable], [r for _, r in stable]


def compare(func: str, inputs: list[str], expected: list, got: list, limit=3) -> list[str]:
    """Human-readable differences, at most `limit`."""
    out = []
    for i, e, g in zip(inputs, expected, got):
        if e == g:
            continue
        args = i[1:-1].rstrip(",") if i.startswith("(") else i
        want = _describe(e)
        have = _describe(g)
        out.append(f"{func}({args}) → " + t(f"expected {want}, got {have}", f"beklenen {want}, gelen {have}"))
        if len(out) >= limit:
            break
    return out


def _describe(r):
    if r[0] == "ok":
        return r[1]
    if r[0] == "timeout":
        return t("no answer (timeout)", "cevap yok (zaman aşımı)")
    return r[1]
