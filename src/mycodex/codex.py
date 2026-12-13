"""Read-only inspection of the official Codex installation and its shared state."""

from __future__ import annotations

import json
import os
import re
import sqlite3
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import paths


def version() -> str | None:
    try:
        result = subprocess.run([paths.codex_bin(), "--version"], capture_output=True, text=True,
                                timeout=20, env=paths.tool_env(), stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return None
    match = re.search(r"(\d+\.\d+\.\d+)", result.stdout)
    return match.group(1) if match else None


def version_tuple(raw: str | None = None) -> tuple[int, int, int] | None:
    text = version() if raw is None else raw
    if not text:
        return None
    match = re.search(r"(\d+)\.(\d+)\.(\d+)", text)
    return (int(match.group(1)), int(match.group(2)), int(match.group(3))) if match else None


_INSTALLED_VER_CACHE: dict[tuple[str, int, int], str | None] = {}


def resolved_binary() -> Path | None:
    found = paths.codex_bin()
    candidate = Path(found)
    if os.sep not in found and "/" not in found:
        which_found = paths.which(found)
        if not which_found:
            return None
        candidate = Path(which_found)
    elif not candidate.exists():
        return None
    try:
        return candidate.resolve()
    except OSError:
        return candidate


def installed_version() -> str | None:
    """Best-effort installed Codex CLI version from bundle metadata (or binary `--version` cached by stat)."""
    binary = resolved_binary()
    if not binary:
        return None
    manifest = binary.parent.parent / "codex-package.json"
    try:
        raw = json.loads(manifest.read_text(encoding="utf-8")).get("version")
        if isinstance(raw, str):
            match = re.search(r"(\d+\.\d+\.\d+)", raw)
            if match:
                return match.group(1)
    except (OSError, ValueError, TypeError):
        pass
    match = re.search(r"/releases/(\d+\.\d+\.\d+)-", str(binary))
    if match:
        return match.group(1)
    try:
        st = binary.stat()
    except OSError:
        return None
    key = (str(binary), st.st_mtime_ns, st.st_size)
    if key not in _INSTALLED_VER_CACHE:
        _INSTALLED_VER_CACHE[key] = version()
    return _INSTALLED_VER_CACHE[key]


def package_info() -> dict[str, Any]:
    """Official standalone package metadata (installer layout under ~/.codex/packages)."""
    info: dict[str, Any] = {}
    binary = resolved_binary()
    if binary:
        info["binary"] = str(binary)
        manifest = binary.parent.parent / "codex-package.json"
        if manifest.exists():
            try:
                info["package"] = json.loads(manifest.read_text())
            except json.JSONDecodeError:
                pass
        info["standalone"] = "/packages/standalone/" in str(binary)
    # The shared home first, then profile homes (the update checker writes there), newest first.
    def _mtime(p: Path) -> float:
        try:
            return p.stat().st_mtime
        except OSError:
            return 0.0

    version_files = [paths.SHARED_CODEX_HOME / "version.json",
                     *sorted(paths.PROFILES_ROOT.glob("*/version.json"), key=_mtime, reverse=True)]
    for vf in version_files:
        try:
            info["update_check"] = json.loads(vf.read_text())
            break
        except (OSError, ValueError):   # missing/unreadable file, bad UTF-8, bad JSON
            continue
    return info


# ----------------------------------------------------------------------------- daemon state
@dataclass
class DaemonState:
    home: Path
    pid: int | None
    alive: bool
    remote_control_setting: bool | None
    updater_pid: int | None
    updater_alive: bool


def _pid_alive(pid: int | None, needle: str = "codex") -> bool:
    if not pid:
        return False
    try:
        cmdline = Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ").decode()
    except OSError:
        return False
    return needle in cmdline


def _read_pid(path: Path) -> int | None:
    try:
        text = path.read_text().strip()
    except OSError:
        return None
    if not text:
        return None
    if text.startswith("{"):
        try:
            return int(json.loads(text).get("pid"))
        except (ValueError, TypeError, json.JSONDecodeError):
            return None
    return int(text) if text.isdigit() else None


def daemon_state(home: Path) -> DaemonState:
    base = home / "app-server-daemon"
    pid = _read_pid(base / "daemon.pid")
    updater = _read_pid(base / "daemon-updater.pid")
    setting = None
    try:
        setting = bool(json.loads((base / "settings.json").read_text()).get("remoteControlEnabled"))
    except (FileNotFoundError, json.JSONDecodeError):
        pass
    return DaemonState(
        home=home, pid=pid, alive=_pid_alive(pid, "app-server"),
        remote_control_setting=setting,
        updater_pid=updater, updater_alive=_pid_alive(updater, "pid-update-loop"),
    )


# ----------------------------------------------------------------------------- sqlite (read-only)
def _warn_sqlite(op: str, exc: sqlite3.Error) -> None:
    print(f"mycodex: sqlite error in {op}: {exc}", file=sys.stderr)


def _sqlite_suffix_num(path: Path) -> tuple[int, str]:
    tail = path.stem.rsplit("_", 1)[-1]
    return (int(tail) if tail.isdigit() else -1, path.name)


def _connect(name_prefix: str) -> sqlite3.Connection | None:
    home = paths.SHARED_CODEX_HOME
    candidates = sorted(home.glob(f"{name_prefix}_*.sqlite"), key=_sqlite_suffix_num)
    if not candidates:
        return None
    try:
        conn = sqlite3.connect(f"file:{candidates[-1]}?mode=ro", uri=True, timeout=2)
        conn.row_factory = sqlite3.Row
        return conn
    except sqlite3.Error as exc:
        _warn_sqlite(f"_connect({name_prefix})", exc)
        return None


_THREAD_COLS = (
    "id", "created_at", "updated_at", "source", "thread_source", "model_provider",
    "cwd", "name", "title", "project_id", "archived", "first_user_message", "rollout_path",
)


def _thread_columns(conn: sqlite3.Connection, light: bool = False) -> str:
    cols = {row[1] for row in conn.execute("pragma table_info(threads)")}
    return ", ".join(c for c in _THREAD_COLS if c in cols and not (light and c == "first_user_message"))


def threads(limit: int | None = 200, light: bool = False) -> list[dict[str, Any]]:
    """`light=True` skips the bulky first_user_message column (for frequent background scans)."""
    conn = _connect("state")
    if not conn:
        return []
    try:
        sql = f"select {_thread_columns(conn, light)} from threads order by updated_at desc"
        params: tuple[Any, ...] = ()
        if limit is not None:
            sql += " limit ?"
            params = (limit,)
        rows = conn.execute(sql, params).fetchall()
        return [dict(row) for row in rows]
    except sqlite3.Error as exc:
        _warn_sqlite("threads", exc)
        return []
    finally:
        conn.close()


def find_threads(thread_id: str) -> list[dict[str, Any]]:
    """Query threads matching an exact ID or ID prefix directly in SQLite."""
    conn = _connect("state")
    if not conn:
        return []
    try:
        cols_sql = _thread_columns(conn)
        exact = conn.execute(f"select {cols_sql} from threads where id = ?", (thread_id,)).fetchall()
        if exact:
            return [dict(row) for row in exact]
        prefixed = conn.execute(
            f"select {cols_sql} from threads where substr(id, 1, ?) = ? order by updated_at desc",
            (len(thread_id), thread_id),
        ).fetchall()
        return [dict(row) for row in prefixed]
    except sqlite3.Error as exc:
        _warn_sqlite("find_threads", exc)
        return []
    finally:
        conn.close()


def projects() -> list[dict[str, Any]]:
    conn = _connect("state")
    if not conn:
        return []
    try:
        rows = conn.execute(
            "select p.id, p.name, group_concat(r.path, ';') as roots from projects p "
            "left join project_roots r on r.project_id = p.id group by p.id order by p.position").fetchall()
        return [dict(row) for row in rows]
    except sqlite3.Error as exc:
        _warn_sqlite("projects", exc)
        return []
    finally:
        conn.close()


def enrollments() -> list[dict[str, Any]]:
    conn = _connect("state")
    if not conn:
        return []
    try:
        rows = conn.execute("select account_id, server_id, environment_id, server_name, updated_at "
                            "from remote_control_enrollments").fetchall()
        return [dict(row) for row in rows]
    except sqlite3.Error as exc:
        _warn_sqlite("enrollments", exc)
        return []
    finally:
        conn.close()


def recent_log_errors(since_seconds: int = 3600, pattern: str = "%401%") -> list[dict[str, Any]]:
    conn = _connect("logs")
    if not conn:
        return []
    try:
        import time
        rows = conn.execute(
            "select ts, level, target, substr(feedback_log_body, 1, 200) as body from logs "
            "where ts > ? and level in ('ERROR','WARN') and feedback_log_body like ? "
            "order by id desc limit 20", (int(time.time()) - since_seconds, pattern)).fetchall()
        return [dict(row) for row in rows]
    except sqlite3.Error as exc:
        _warn_sqlite("recent_log_errors", exc)
        return []
    finally:
        conn.close()


def recent_thread_logs(thread_id: str, limit: int = 40) -> list[dict[str, Any]]:
    """Return recent log lines associated with `thread_id` from logs_*.sqlite."""
    conn = _connect("logs")
    if not conn:
        return []
    try:
        rows = conn.execute(
            "select id, ts, ts_nanos, level, target, substr(feedback_log_body, 1, 500) as body from logs "
            "where thread_id = ? order by id desc limit ?", (thread_id, limit)).fetchall()
        return [dict(row) for row in rows]
    except sqlite3.Error as exc:
        _warn_sqlite("recent_thread_logs", exc)
        return []
    finally:
        conn.close()


def run_codex(args: list[str], home: Path | None = None, timeout: float = 60) -> subprocess.CompletedProcess[str]:
    extra = {"NO_COLOR": "1"}
    if home:
        extra.update({"CODEX_HOME": str(home), "CODEX_SQLITE_HOME": str(paths.SHARED_CODEX_HOME)})
    return subprocess.run([paths.codex_bin(), *args], capture_output=True, text=True, timeout=timeout,
                          env=paths.tool_env(extra), stdin=subprocess.DEVNULL)


def env_for_profile(home: Path) -> dict[str, str]:
    return {"CODEX_HOME": str(home), "CODEX_SQLITE_HOME": str(paths.SHARED_CODEX_HOME)}


def umask() -> int:
    current = os.umask(0)
    os.umask(current)
    return current


def _read_sysctl_flag(path: str) -> str | None:
    try:
        return Path(path).read_text().strip()
    except OSError:
        return None


def sandbox_status() -> dict[str, Any]:
    """Check whether Linux bubblewrap (bwrap) sandboxing is ready on PATH without restrictions."""
    bwrap_on_path = paths.which("bwrap")
    binary = resolved_binary()
    active_bwrap = (binary.parent.parent / "codex-resources" / "bwrap") if binary else None
    if active_bwrap and active_bwrap.exists():
        bwrap_bundled = str(active_bwrap)
    else:
        rel_glob = sorted((paths.SHARED_CODEX_HOME / "packages" / "standalone" / "releases").glob("*/codex-resources/bwrap"))
        bwrap_bundled = str(rel_glob[-1]) if rel_glob else None
    clone_val = _read_sysctl_flag("/proc/sys/kernel/unprivileged_userns_clone")
    apparmor_val = _read_sysctl_flag("/proc/sys/kernel/apparmor_restrict_unprivileged_userns")
    userns_restricted = (clone_val == "0") or (apparmor_val == "1")
    recent_errors = recent_log_errors(86400, "%bubblewrap%")
    ready = bool(bwrap_on_path) and not userns_restricted and not recent_errors
    reasons: list[str] = []
    if not bwrap_on_path:
        reasons.append("bwrap is not on PATH" + (f" (bundled binary exists at {bwrap_bundled})" if bwrap_bundled else ""))
    if userns_restricted:
        reasons.append("unprivileged user namespaces are restricted by kernel/AppArmor")
    if recent_errors:
        reasons.append(f"{len(recent_errors)} bubblewrap error(s) in recent Codex logs")
    summary = "bwrap ready on PATH" if ready else "; ".join(reasons)
    return {
        "ready": ready,
        "bwrap_on_path": bwrap_on_path,
        "bwrap_bundled": bwrap_bundled,
        "userns_restricted": userns_restricted,
        "recent_errors": len(recent_errors),
        "summary": summary,
    }


def _codex_config_path(config_path: Path | None = None) -> Path:
    return config_path or (paths.SHARED_CODEX_HOME / "config.toml")


def _resolve_project_key(raw: str) -> str:
    try:
        return str(Path(raw).expanduser().resolve())
    except OSError:
        return str(Path(raw).expanduser())


def _parse_project_header(line: str) -> str | None:
    stripped = line.strip()
    if not stripped.startswith("["):
        return None
    # Strip trailing comment outside quotes cleanly via a lightweight TOML table match
    m_dq = re.match(r'^\[\s*projects\s*\.\s*"((?:[^"\\]|\\.)*)"\s*\](?:\s*#.*)?$', stripped)
    if m_dq:
        try:
            return str(json.loads(f'"{m_dq.group(1)}"'))
        except ValueError:
            return m_dq.group(1)
    m_sq = re.match(r"^\[\s*projects\s*\.\s*'([^']*)'\s*\](?:\s*#.*)?$", stripped)
    if m_sq:
        return m_sq.group(1)
    return None


def trusted_projects(config_path: Path | None = None) -> dict[str, str]:
    """Return `{resolved_path: trust_level}` from `~/.codex/config.toml` `[projects.*]` tables."""
    path = _codex_config_path(config_path)
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return {}
    try:
        import tomllib
        parsed = tomllib.loads(text)
        raw_projects = parsed.get("projects")
        if isinstance(raw_projects, dict):
            return {
                _resolve_project_key(k): str(v.get("trust_level", ""))
                for k, v in raw_projects.items()
                if isinstance(v, dict)
            }
    except Exception:
        pass
    out: dict[str, str] = {}
    current: str | None = None
    for line in text.splitlines():
        s = line.strip()
        key = _parse_project_header(line)
        if key is not None:
            current = _resolve_project_key(key)
            out.setdefault(current, "")
        elif s.startswith("["):
            current = None
        elif current and re.match(r"^trust_level\s*=", s):
            tm = re.match(r'^trust_level\s*=\s*["\']([^"\']*)["\']', s)
            if tm:
                out[current] = tm.group(1)
    return out


def trust_project(directory: Path, config_path: Path | None = None) -> bool:
    """Idempotently mark `directory` as `trust_level = "trusted"` in `~/.codex/config.toml`."""
    import fcntl
    import tempfile

    resolved = _resolve_project_key(str(directory))
    path = _codex_config_path(config_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = path.with_suffix(".toml.lock")
    with open(lock_path, "a+", encoding="utf-8") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        existing_trust = trusted_projects(path)
        if existing_trust.get(resolved) == "trusted":
            return False
        try:
            text = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            text = ""
        header = f"[projects.{json.dumps(resolved)}]"
        lines = text.splitlines()
        for idx, line in enumerate(lines):
            existing_key = _parse_project_header(line)
            if existing_key is not None and _resolve_project_key(existing_key) == resolved:
                end = idx + 1
                replaced = False
                while end < len(lines) and not lines[end].strip().startswith("["):
                    if re.match(r"^trust_level\s*=", lines[end].strip()):
                        lines[end] = 'trust_level = "trusted"'
                        replaced = True
                        break
                    end += 1
                if not replaced:
                    lines.insert(idx + 1, 'trust_level = "trusted"')
                new_text = "\n".join(lines) + "\n"
                break
        else:
            if resolved in existing_trust:
                raise OSError(f"{path} defines {resolved} outside a [projects.\"...\"] header; update trust_level manually")
            sep = "\n\n" if text.strip() else ""
            new_text = text.rstrip() + sep + f'{header}\ntrust_level = "trusted"\n'
        tmp_path: str | None = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                             prefix=".config.", suffix=".tmp", delete=False) as handle:
                tmp_path = handle.name
                handle.write(new_text)
            os.chmod(tmp_path, 0o600)
            os.replace(tmp_path, path)
            tmp_path = None
        finally:
            if tmp_path:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
    return True


def recent_proxy_errors(limit: int = 20, path: Path | None = None, since_seconds: int | None = None) -> list[str]:
    """Scan proxy.log for HTTP error status codes (`401`, `403`, `429`, `5xx`) or request errors."""
    import datetime

    log_path = path or paths.PROXY_LOG
    try:
        lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    cutoff = (datetime.datetime.now(datetime.timezone.utc).timestamp() - since_seconds) if since_seconds is not None else None
    hits: list[str] = []
    for line in lines[-500:]:
        if not any(tok in line for tok in ("status=5", "status=401", "status=403", " error ", "exhausted", "failed")):
            continue
        if cutoff is not None:
            head = line.split(" ", 1)[0]
            ts: float | None = None
            if "T" in head:
                try:
                    dt = datetime.datetime.fromisoformat(head.replace("Z", "+00:00"))
                    if dt.tzinfo is None:
                        dt = dt.replace(tzinfo=datetime.timezone.utc)
                    ts = dt.timestamp()
                except ValueError:
                    ts = None
            if ts is not None and ts < cutoff:
                continue
        hits.append(line)
    return hits[-limit:]


def model_cache_summary(home: Path) -> dict[str, Any]:
    """Read-only summary of `<home>/models_cache.json` without modifying or failing on corrupt files."""
    cache_path = home / "models_cache.json"
    info: dict[str, Any] = {
        "exists": False,
        "valid_envelope": False,
        "client_version": None,
        "fetched_at": None,
        "count": 0,
        "slugs": [],
        "visible_slugs": [],
    }
    try:
        if cache_path.is_symlink() or not cache_path.is_file():
            return info
        info["exists"] = True
        data = json.loads(cache_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return info
    if not isinstance(data, dict):
        return info
    models = data.get("models")
    if not isinstance(models, list):
        return info
    slugs: list[str] = []
    visible: list[str] = []
    for item in models:
        if isinstance(item, dict) and isinstance(item.get("slug"), str):
            slugs.append(item["slug"])
            if item.get("visibility", "list") == "list":
                visible.append(item["slug"])
    info["valid_envelope"] = all(k in data for k in ("fetched_at", "etag", "client_version", "identity"))
    info["client_version"] = data.get("client_version") if isinstance(data.get("client_version"), str) else None
    info["fetched_at"] = data.get("fetched_at") if isinstance(data.get("fetched_at"), str) else None
    info["count"] = len(slugs)
    info["slugs"] = slugs
    info["visible_slugs"] = visible
    return info
