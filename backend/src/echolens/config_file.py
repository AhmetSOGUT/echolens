"""The config file (`.env`): `NAME=value` lines that both EchoLens and Docker Compose read."""

from pathlib import Path


def _setting_name(line: str) -> str | None:
    """The name a `NAME=value` line sets; None for comments and other lines."""
    name, separator, _ = line.partition("=")
    if not separator or line.lstrip().startswith("#"):
        return None
    return name.strip()


def read_config_file(path: Path) -> dict[str, str]:
    """The file's active settings; none when it doesn't exist."""
    if not path.exists():
        return {}
    values = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if name := _setting_name(line):
            values[name] = line.partition("=")[2].strip()
    return values


def update_config_file(path: Path, values: dict[str, str]) -> None:
    """Set `values` in the file, in place where a setting is already there, and appended at
    the end otherwise. Comments and other settings are kept."""
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    remaining = dict(values)
    for i, line in enumerate(lines):
        if (name := _setting_name(line)) in remaining:
            lines[i] = f"{name}={remaining.pop(name)}"
    if remaining:
        if lines and lines[-1].strip():
            lines.append("")
        lines.append("# Written by `echolens setup`")
        lines.extend(f"{name}={value}" for name, value in remaining.items())
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
