"""Enforce the pinned CPU-only Torch resolution policy."""

from __future__ import annotations

import sys
import tomllib
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import unquote

PYPI = "https://pypi.org/simple"
CPU = "https://download.pytorch.org/whl/cpu"
EXPECTED = {"torch": ("2.10.0", "2.10.0+cpu"), "torchvision": ("0.25.0", "0.25.0+cpu")}


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    lock = tomllib.loads((root / "backend" / "uv.lock").read_text(encoding="utf-8"))
    project = tomllib.loads((root / "backend" / "pyproject.toml").read_text(encoding="utf-8"))
    errors: list[str] = []
    packages: dict[str, list[dict[str, Any]]] = {}
    published: list[datetime] = []

    for package in lock.get("package", []):
        name = package["name"].lower().replace("_", "-").replace(".", "-")
        packages.setdefault(name, []).append(package)
        if name.startswith("nvidia-") or name == "triton":
            errors.append(f"forbidden package: {package['name']}")
        source = package.get("source", {})
        registry = source.get("registry", "").rstrip("/")
        if registry and registry not in {PYPI, CPU}:
            errors.append(f"unapproved registry for {package['name']}: {registry}")
        if registry == CPU and name not in EXPECTED:
            errors.append(f"CPU index used by unapproved package: {package['name']}")
        if source and not registry and source.get("virtual") != ".":
            errors.append(f"unapproved non-registry source for {package['name']}")
        artifacts = [*package.get("wheels", [])]
        if package.get("sdist"):
            artifacts.append(package["sdist"])
        for artifact in artifacts:
            if not str(artifact.get("hash", "")).startswith("sha256:"):
                errors.append(f"missing SHA-256 for {package['name']} artifact")
            when = artifact.get("upload-time")
            if when:
                published.append(datetime.fromisoformat(when.replace("Z", "+00:00")))

    for name, (pypi_version, cpu_version) in EXPECTED.items():
        variants = packages.get(name, [])
        pypi = [p for p in variants if p["version"] == pypi_version]
        cpu = [p for p in variants if p["version"] == cpu_version]
        if len(pypi) != 1 or pypi[0].get("source", {}).get("registry") != PYPI:
            errors.append(f"{name} {pypi_version} PyPI entry is missing")
            continue
        if len(cpu) != 1 or cpu[0].get("source", {}).get("registry") != CPU:
            errors.append(f"{name} {cpu_version} CPU-index entry is missing")
            continue
        for package, arch, limit in ((pypi[0], "aarch64", 200_000_000), (cpu[0], "x86_64", None)):
            wheels = [w for w in package.get("wheels", []) if arch in unquote(w["url"])]
            if not wheels:
                errors.append(f"{name} {package['version']} lacks {arch} wheel")
            for wheel in wheels:
                if not str(wheel.get("hash", "")).startswith("sha256:"):
                    errors.append(f"{name} {arch} wheel lacks SHA-256")
                if limit and (wheel.get("size") is None or wheel["size"] >= limit):
                    errors.append(f"{name} PyPI aarch64 wheel is not under 200 MB")
        if not any("win_amd64" in w["url"] for w in pypi[0].get("wheels", [])):
            errors.append(f"{name} PyPI entry has no Windows x86-64 wheel")

    uv = project.get("tool", {}).get("uv", {})
    index = next((i for i in uv.get("index", []) if i.get("name") == "pytorch-cpu"), {})
    if index.get("url", "").rstrip("/") != CPU or not index.get("explicit"):
        errors.append("pytorch-cpu must remain the approved explicit index")
    for name in EXPECTED:
        sources = uv.get("sources", {}).get(name, [])
        if not any(
            source.get("index") == "pytorch-cpu"
            and source.get("marker") == "sys_platform == 'linux' and platform_machine == 'x86_64'"
            for source in sources
        ):
            errors.append(f"{name} CPU index source must be limited to Linux x86-64")
    requirements = project.get("dependency-groups", {}).get("worker", [])
    for requirement in requirements:
        if requirement.startswith("torch==") and requirement != "torch==2.10.0":
            errors.append("Torch must remain pinned below 2.11 (currently 2.10.0)")
        if requirement.startswith("torchvision==") and requirement != "torchvision==0.25.0":
            errors.append("torchvision must remain matched to Torch 2.10.0")
    if not published or max(published) > datetime.now(UTC) - timedelta(days=14):
        errors.append("lock contains an artifact published less than 14 days ago")

    if errors:
        print("uv.lock policy violations:", file=sys.stderr)
        print("\n".join(f"- {error}" for error in errors), file=sys.stderr)
        return 1
    print("uv.lock policy passed: PyPI + explicit x86-64 CPU index, hashed sub-200 MB PyPI aarch64 wheels, no CUDA packages.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
