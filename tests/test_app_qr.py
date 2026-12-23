"""Independent Vision verification with synthetic, offline Core Image symbols."""

import hashlib
import subprocess
import sys

import pytest

from kirabridge.app_controls.qr import verify_qr
from kirabridge.app_controls.resolver import Unresolved

_PAYLOAD = "https://kb-profile.invalid/test"
_GENERATE = r"""
import CoreImage
import Foundation

let code = CIFilter(name: "CIQRCodeGenerator", parameters: [
    "inputMessage": Data("https://kb-profile.invalid/test".utf8)
])!.outputImage!.transformed(by: CGAffineTransform(scaleX: 8, y: 8))
let count = COUNT
let width = code.extent.width + 96
let bounds = CGRect(x: 0, y: 0, width: width * CGFloat(count), height: width)
var canvas = CIImage(color: CIColor.white).cropped(to: bounds)
for n in 0..<count {
    let move = CGAffineTransform(translationX: 48 + CGFloat(n) * width, y: 48)
    canvas = code.transformed(by: move).composited(over: canvas)
}
let data = CIContext().pngRepresentation(of: canvas, format: .RGBA8,
    colorSpace: CGColorSpaceCreateDeviceRGB())!
FileHandle.standardOutput.write(data)
"""


@pytest.fixture(scope="module")
def images():
    if sys.platform != "darwin":
        pytest.skip("Synthetic native QR images need macOS")
    return [
        subprocess.check_output(
            ["/usr/bin/swift", "-e", _GENERATE.replace("COUNT", str(n))], timeout=30
        )
        for n in (1, 2)
    ]


@pytest.mark.asyncio
async def test_exact_payload_and_no_content_returned(images):
    assert await verify_qr(images[0], _PAYLOAD) == {
        "sha256": hashlib.sha256(_PAYLOAD.encode()).hexdigest()
    }


@pytest.mark.asyncio
async def test_wrong_payload_and_duplicate_symbols(images):
    with pytest.raises(Unresolved, match="^mismatch$"):
        await verify_qr(images[0], _PAYLOAD + "/")
    with pytest.raises(Unresolved, match="^ambiguous$"):
        await verify_qr(images[1], _PAYLOAD)


@pytest.mark.asyncio
async def test_non_png_and_unbounded_dimensions_rejected():
    for image in (b"not an image", b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR" + b"\xff" * 17):
        with pytest.raises(Unresolved, match="^invalid_png$"):
            await verify_qr(image, _PAYLOAD)
