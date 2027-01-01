from importlib.metadata import version


def chunker_version() -> str:
    return f"hybrid-{version('docling-core')}-rules-1"
