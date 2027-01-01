from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.unit
def test_worker_and_registry_import_without_heavy_ingestion_dependencies() -> None:
    backend_root = Path(__file__).resolve().parents[1]
    source_root = backend_root / "src"
    script = """
import importlib.abc
import sys

blocked = ('docling', 'docling_core', 'torch', 'torchvision', 'transformers', 'onnxruntime')

class BlockHeavyImports(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        del path, target
        if any(fullname == name or fullname.startswith(name + '.') for name in blocked):
            raise AssertionError('blocked heavy import attempted: ' + fullname)
        return None

sys.meta_path.insert(0, BlockHeavyImports())
import rag_platform.ingestion.worker
import rag_platform.jobs.registry
import rag_platform.documents.worker
import rag_platform.main
"""
    environment = os.environ.copy()
    environment["PYTHONPATH"] = str(source_root)
    completed = subprocess.run(
        [sys.executable, "-c", script],
        cwd=backend_root,
        env=environment,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )

    assert completed.returncode == 0, completed.stderr
