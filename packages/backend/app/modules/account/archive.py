"""Writes a ZIP file piece by piece, so that a large one needs no room anywhere."""

import asyncio
import re
import unicodedata
import zipfile
from collections.abc import AsyncIterator, Iterator
from datetime import datetime


class _Outbox:
    """What the ZIP file is written into. Holds it until someone takes it."""

    def __init__(self) -> None:
        self._data = bytearray()

    def write(self, data: bytes, /) -> int:
        self._data += data
        return len(data)

    def flush(self) -> None:
        pass

    def close(self) -> None:
        pass

    def take(self) -> bytes:
        data = bytes(self._data)
        self._data.clear()
        return data


class ZipStream:
    """Each method gives the next bytes of the file."""

    def __init__(self) -> None:
        self._out = _Outbox()
        self._zip = zipfile.ZipFile(self._out, "w", zipfile.ZIP_DEFLATED)

    def add_text(self, name: str, text: str, when: datetime) -> bytes:
        info = zipfile.ZipInfo(name, when.timetuple()[:6])
        info.compress_type = zipfile.ZIP_DEFLATED
        self._zip.writestr(info, text)
        return self._out.take()

    async def add_file(
        self, name: str, pieces: Iterator[bytes], when: datetime
    ) -> AsyncIterator[bytes]:
        """Add a PDF as it is: it's compressed inside. ``pieces`` may block."""
        info = zipfile.ZipInfo(name, when.timetuple()[:6])
        info.external_attr = 0o600 << 16
        with self._zip.open(info, "w") as entry:
            while piece := await asyncio.to_thread(next, pieces, b""):
                entry.write(piece)
                yield self._out.take()
        yield self._out.take()

    def finish(self) -> bytes:
        self._zip.close()
        return self._out.take()


class FileNames:
    """Names that every system accepts, and that differ in more than capitals."""

    _LONGEST = 120

    def __init__(self) -> None:
        self._used: set[str] = set()

    def make(self, wanted: str) -> str:
        name = unicodedata.normalize("NFC", wanted)
        name = " ".join(re.sub(r'[\x00-\x1f\x7f<>:"/\\|?*]+', " ", name).split())
        if len(name) > self._LONGEST:
            name = name[: self._LONGEST].rsplit(" ", 1)[0]
        name = name.strip(" .") or "Untitled"

        unique, count = name, 1
        while unique.casefold() in self._used:
            count += 1
            unique = f"{name} ({count})"
        self._used.add(unique.casefold())
        return unique
