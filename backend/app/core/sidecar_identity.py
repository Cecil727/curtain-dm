"""启动握手使用的本机后端身份。"""

from pathlib import Path
import sys

from app.core.config import get_data_dir, resolve_resources_root


def _build_stamp(artifact: Path, *, packaged: bool) -> str:
    if packaged:
        files = [artifact]
    else:
        files = [path for path in (artifact / "app").rglob("*")
                 if path.suffix in (".py", ".md", ".json") and path.is_file()]
        files.extend(path for name in ("pyproject.toml", "uv.lock") if (path := artifact / name).is_file())

    stamp = 0xcbf29ce484222325
    for path in sorted(files, key=lambda path: path.as_posix()):
        info = path.stat()
        name = "sidecar" if packaged else path.relative_to(artifact).as_posix()
        for byte in f"{name}\t{info.st_size}\t{info.st_mtime_ns}\n".encode("utf-8"):
            stamp = ((stamp ^ byte) * 0x100000001b3) & 0xffffffffffffffff
    return f"{stamp:016x}"


_PACKAGED = bool(getattr(sys, "frozen", False))
_ARTIFACT = Path(sys.executable).resolve() if _PACKAGED else Path(__file__).resolve().parents[2]
_BUILD = _build_stamp(_ARTIFACT, packaged=_PACKAGED)


def sidecar_identity() -> dict[str, str]:
    return {
        "mode": "prod" if _PACKAGED else "dev",
        "artifact": str(_ARTIFACT),
        "build": _BUILD,
        "data_dir": str(get_data_dir().resolve()),
        "resources_dir": str(resolve_resources_root().resolve()),
    }
