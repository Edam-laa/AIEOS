"""Locate and validate the Codex CLI without changing PATH or installing it."""
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
from functools import lru_cache


VERSION = re.compile(r"^codex-cli\s+\d+\.\d+\.\d+\S*\s*$", re.M)


def package(path, name):
    try:
        data = json.loads((path / "package.json").read_text(encoding="utf-8"))
        return data if data.get("name") == name and re.fullmatch(r"\d+\.\d+\.\d+[\w.+-]*", data.get("version", "")) else {}
    except (OSError, ValueError, AttributeError, TypeError):
        return {}


def npm_candidates(prefix, arch):
    scope = prefix / "node_modules" / "@openai"
    launcher = scope / "codex"
    metadata = package(launcher, "@openai/codex")
    if not metadata:
        return
    native_name = f"codex-win32-{arch}"
    triple = {"x64":"x86_64", "arm64":"aarch64"}[arch] + "-pc-windows-msvc"
    for location in (launcher / "node_modules" / "@openai" / native_name, scope / native_name):
        native = package(location, "@openai/" + native_name) or package(location, "@openai/codex")
        version = native.get("version", "").removesuffix(f"-win32-{arch}")
        if version != metadata["version"]:
            continue
        for folder in ("bin", "codex"):
            yield location / "vendor" / triple / folder / "codex.exe", version
        yield location / "bin" / "codex.exe", version
    for folder in ("bin", "codex"):
        yield launcher / "vendor" / triple / folder / "codex.exe", metadata["version"]


@lru_cache(maxsize=16)
def verified(path, mtime, size):
    try:
        result = subprocess.run([path, "--version"], cwd=Path(path).parent, capture_output=True,
                                text=True, encoding="utf-8", errors="replace", timeout=6,
                                creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        match = VERSION.search(result.stdout or "")
        return match[0].split()[1] if result.returncode == 0 and match else None
    except (OSError, subprocess.TimeoutExpired):
        return None


def resolve_codex(finder=None):
    if finder is not None:  # Existing controlled test/CLI injection.
        return finder("codex.exe") or finder("codex")
    windows = os.name == "nt"
    workspace = Path(__file__).resolve().parent
    explicit = os.environ.get("AIEOS_CODEX_EXE")
    candidates = [(Path(explicit), None)] if explicit else []
    if not explicit:
        # Pass an absolute-only search path and reject cwd results on Windows.
        search = os.pathsep.join(p for p in os.get_exec_path() if Path(p).is_absolute())
        if windows:
            arch = {"arm64":"arm64","aarch64":"arm64","amd64":"x64","x86_64":"x64"}.get(platform.machine().lower())
            prefixes = [Path(p).parent for p in (shutil.which("codex.cmd", path=search),) if p]
            if os.environ.get("APPDATA"):
                prefixes.append(Path(os.environ["APPDATA"]) / "npm")
            if arch:
                for prefix in dict.fromkeys(prefixes):
                    candidates.extend(npm_candidates(prefix, arch))
        native = shutil.which("codex.exe" if windows else "codex", path=search)
        if native:
            candidates.append((Path(native), None))
    for candidate, expected in candidates:
        try:
            if not candidate.is_absolute() or candidate.is_symlink():
                continue
            path = candidate.resolve(strict=True)
            if not explicit and (path.is_relative_to(workspace) or path.parent == Path.cwd()):
                continue
            if windows and (path.suffix.lower() != ".exe" or
                            any(part.lower().startswith(".codex-") for part in path.parts)):
                continue
            with path.open("rb") as binary:
                if windows and binary.read(2) != b"MZ":
                    continue
            info = path.stat()
            version = verified(str(path), info.st_mtime_ns, info.st_size)
            if version and (expected is None or expected == version):
                return str(path)
        except (OSError, ValueError):
            continue
    return None
