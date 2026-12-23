"""Decode a single PNG locally. Only the digest crosses back from Vision."""

import asyncio
import hashlib
import struct
from contextlib import suppress

from .resolver import Unresolved

_MAX_BYTES = 8 * 1024 * 1024
_MAX_SIDE = 4096

_DECODE = r"""
import CryptoKit
import Foundation
import ImageIO
import Vision

let data = FileHandle.standardInput.readDataToEndOfFile()
guard let source = CGImageSourceCreateWithData(data as CFData, nil),
      CGImageSourceGetCount(source) == 1,
      CGImageSourceGetStatus(source) == .statusComplete,
      let image = CGImageSourceCreateImageAtIndex(source, 0, nil)
else { exit(2) }

let request = VNDetectBarcodesRequest()
request.symbologies = [.qr]
do {
    try VNImageRequestHandler(cgImage: image, options: [:]).perform([request])
} catch { exit(3) }
guard let codes = request.results, !codes.isEmpty else { exit(4) }
guard codes.count == 1 else { exit(5) }
guard let text = codes[0].payloadStringValue, !text.isEmpty else { exit(6) }
let digest = SHA256.hash(data: Data(text.utf8))
FileHandle.standardOutput.write(Data(digest))
"""


def _validate_png(data: bytes):
    if not isinstance(data, bytes) or len(data) > _MAX_BYTES:
        raise Unresolved("invalid_png")
    if len(data) < 33 or not data.startswith(b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR"):
        raise Unresolved("invalid_png")
    if not all(0 < n <= _MAX_SIDE for n in struct.unpack_from(">II", data, 16)):
        raise Unresolved("invalid_png")
    # Reject animations, truncated chunks and multiple concatenated images before decode.
    pos = 33
    while pos + 12 <= len(data):
        size, kind = struct.unpack_from(">I4s", data, pos)
        pos += size + 12
        if kind in (b"acTL", b"IHDR"):
            break
        if kind == b"IEND":
            if size == 0 and pos == len(data):
                return
            break
    raise Unresolved("invalid_png")


async def verify_qr(png: bytes, expected: str) -> dict:
    """Compare exact UTF-8 bytes with the sole QR payload, without following links."""
    _validate_png(png)
    try:
        wanted = hashlib.sha256(expected.encode("utf-8")).digest()
        proc = await asyncio.create_subprocess_exec(
            "/usr/bin/swift",
            "-e",
            _DECODE,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            async with asyncio.timeout(30):
                digest, _ = await proc.communicate(png)
        finally:
            if proc.returncode is None:
                with suppress(ProcessLookupError):
                    proc.kill()
                await proc.wait()
    except (OSError, UnicodeError) as exc:
        raise Unresolved("decoder_unavailable") from exc
    if proc.returncode:
        reason = {2: "invalid_png", 4: "not_found", 5: "ambiguous", 6: "incomplete"}
        raise Unresolved(reason.get(proc.returncode, "decoder_unavailable"))
    if digest != wanted:
        raise Unresolved("mismatch")
    return {"sha256": digest.hex()}
