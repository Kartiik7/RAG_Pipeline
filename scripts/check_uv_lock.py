"""Fail when the Python lock contains an unapproved registry or CUDA package."""

from __future__ import annotations

import sys
import tomllib
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import unquote

ALLOWED_REGISTRIES = {
    "https://pypi.org/simple",
    "https://download.pytorch.org/whl/cpu",
}


def main() -> int:
    lock_path = Path(__file__).resolve().parents[1] / "backend" / "uv.lock"
    with lock_path.open("rb") as stream:
        lock = tomllib.load(stream)
    errors: list[str] = []
    packages = lock.get("package", [])
    by_name: dict[str, list[dict[str, Any]]] = {}
    published: list[datetime] = []
    for package in packages:
        name = package["name"].lower().replace("_", "-").replace(".", "-")
        by_name.setdefault(name, []).append(package)
        if name.startswith("nvidia-") or name == "triton":
            errors.append(f"forbidden package: {package['name']}")
        source = package.get("source", {})
        registry = source.get("registry")
        if registry is not None and registry.rstrip("/") not in ALLOWED_REGISTRIES:
            errors.append(f"unapproved registry for {package['name']}: {registry}")
        if registry == "https://download.pytorch.org/whl/cpu" and name not in {
            "torch",
            "torchvision",
        }:
            errors.append(f"CPU index used by unapproved package: {package['name']}")
        if source and registry is None and source.get("virtual") != ".":
            errors.append(f"non-registry package source for {package['name']}")
        files = [*package.get("wheels", [])]
        if package.get("sdist"):
            files.append(package["sdist"])
        for artifact in files:
            if not str(artifact.get("hash", "")).startswith("sha256:"):
                errors.append(f"missing SHA-256 lock hash for {package['name']}")
            if artifact.get("upload-time"):
                published.append(
                    datetime.fromisoformat(artifact["upload-time"].replace("Z", "+00:00"))
                )
    expected = {"torch": "2.15.0", "torchvision": "0.29.2"}
    for name, release in expected.items():
        variants = by_name.get(name, [])
        cpu = [package for package in variants if package["version"] == f"{release}+cpu"]
        pypi = [package for package in variants if package["version"] == release]
        if len(cpu) != 1 or cpu[0].get("source", {}).get("registry") != (
            "https://download.pytorch.org/whl/cpu"
        ):
            errors.append(f"{name} {release}+cpu is missing from the explicit CPU index")
        elif not any("x86_64" in unquote(wheel["url"]) for wheel in cpu[0].get("wheels", [])):
            errors.append(f"{name} {release}+cpu has no Linux x86-64 wheel")
        if len(pypi) != 1 or pypi[0].get("source", {}).get("registry") != (
            "https://pypi.org/simple"
        ):
            errors.append(f"{name} {release} is missing from PyPI")
        elif not any("aarch64" in wheel["url"] for wheel in pypi[0].get("wheels", [])):
            errors.append(f"{name} {release} has no PyPI Linux Arm64 wheel")
    pyproject_path = Path(__file__).resolve().parents[1] / "backend" / "pyproject.toml"
    with pyproject_path.open("rb") as stream:
        project = tomllib.load(stream)
    index: dict[str, Any] = next(
        (
            item
            for item in project.get("tool", {}).get("uv", {}).get("index", [])
            if item.get("name") == "pytorch-cpu"
        ),
        {},
    )
    if index.get("url") != "https://download.pytorch.org/whl/cpu" or not index.get("explicit"):
        errors.append("pytorch-cpu must remain an explicit index")
    for name in expected:
        sources = project.get("tool", {}).get("uv", {}).get("sources", {}).get(name, [])
        if not any(
            source.get("index") == "pytorch-cpu"
            and source.get("marker") == "sys_platform == 'linux' and platform_machine == 'x86_64'"
            for source in sources
        ):
            errors.append(f"{name} CPU index source lacks its Linux x86-64 marker")
    if not published:
        errors.append("uv.lock contains no package publish timestamps")
    elif max(published) > datetime.now(UTC) - timedelta(days=14):
        errors.append("uv.lock contains a package artifact published less than 14 days ago")
    if errors:
        print("uv.lock policy violations:", file=sys.stderr)
        print("\n".join(f"- {error}" for error in errors), file=sys.stderr)
        return 1
    print(
        "uv.lock uses only PyPI and the explicit CPU index; x86-64 CPU and PyPI aarch64 "
        "wheel artifacts are present. The PyPI aarch64 runtime check is documented separately."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
