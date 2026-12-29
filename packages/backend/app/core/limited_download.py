"""Reading a response from outside without letting it fill the memory or disk."""

from collections.abc import AsyncIterator

import httpx
from fastapi import HTTPException

from app.core.config import settings

_CHUNK_BYTES = 64 * 1024


async def pdf_chunks(response: httpx.Response) -> AsyncIterator[bytes]:
    """The body of a streamed response, up to the size a PDF may have.

    Files in a user's own GitHub repo or Google Drive passed that limit when they
    were added, but their owner can replace them with anything.
    """
    received = 0
    async for chunk in response.aiter_bytes(_CHUNK_BYTES):
        received += len(chunk)
        if received > settings.MAX_PDF_BYTES:
            raise HTTPException(status_code=413, detail="This PDF is too large.")
        yield chunk
