import asyncio

WAKE_BYTE = b"W"
WAKE_TIMEOUT_SECONDS = 0.25


async def wake_worker(address: str | None) -> None:
    """Send a best-effort one-byte wake signal without exposing an error to the API."""
    if address is None:
        return
    try:
        host, port_text = address.rsplit(":", 1)
        port = int(port_text)
        if not host or not 1 <= port <= 65535:
            return
    except (ValueError, TypeError):
        return

    writer: asyncio.StreamWriter | None = None
    try:
        _, connected_writer = await asyncio.wait_for(
            asyncio.open_connection(host, port), timeout=WAKE_TIMEOUT_SECONDS
        )
        writer = connected_writer
        connected_writer.write(WAKE_BYTE)
        await asyncio.wait_for(connected_writer.drain(), timeout=WAKE_TIMEOUT_SECONDS)
    except Exception:
        return
    finally:
        if writer is not None:
            writer.close()
            try:
                await asyncio.wait_for(writer.wait_closed(), timeout=WAKE_TIMEOUT_SECONDS)
            except Exception:
                pass
