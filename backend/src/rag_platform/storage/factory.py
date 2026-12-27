from rag_platform.core.config import Settings, WorkerSettings
from rag_platform.storage.base import BlobStore
from rag_platform.storage.local import LocalBlobStore


def create_blob_store(settings: Settings | WorkerSettings) -> BlobStore:
    if settings.blob_store == "local":
        return LocalBlobStore(settings.blob_local_root)
    from rag_platform.storage.oci import OciBlobStore

    return OciBlobStore(
        endpoint=settings.oci_s3_endpoint or "",
        region=settings.oci_s3_region or "",
        bucket=settings.oci_s3_bucket or "",
        access_key=(
            settings.oci_s3_access_key.get_secret_value() if settings.oci_s3_access_key else ""
        ),
        secret_key=(
            settings.oci_s3_secret_key.get_secret_value() if settings.oci_s3_secret_key else ""
        ),
    )
