"""In-memory images carrying metadata, for tests of the metadata strip."""

import io
import struct

from PIL import Image, PngImagePlugin

_ORIENTATION = 0x0112
_GPS_IFD = 0x8825
_EXIF_IFD = 0x8769
_TAKEN = 0x9003
_TAKEN_OFFSET = 0x9011


def exif_with_gps(orientation: int = 1) -> Image.Exif:
    """Return EXIF data carrying GPS coordinates and the given orientation.

    Args:
        orientation: The EXIF orientation value.

    Returns:
        The EXIF block.
    """
    exif = Image.Exif()
    exif[_ORIENTATION] = orientation
    exif[0x010F] = "TestCamera"
    gps = exif.get_ifd(_GPS_IFD)
    gps[1] = "N"
    gps[2] = (38.0, 42.0, 0.0)
    gps[3] = "W"
    gps[4] = (9.0, 8.0, 0.0)
    return exif


def jpeg_taken(
    *,
    latitude: tuple[object, object] | None = None,
    longitude: tuple[object, object] | None = None,
    taken: str | None = None,
    offset: str | None = None,
) -> bytes:
    """Return a JPEG whose EXIF says where and when it was taken, each tag only when given.

    Args:
        latitude: The hemisphere and the degrees, minutes and seconds, such as ``("N", (38.0, 42.0, 0.0))``.
        longitude: The same for the longitude.
        taken: The camera's local time, as EXIF writes it: ``2025:03:10 08:30:00``.
        offset: The offset of that time from UTC, such as ``+01:00``.

    Returns:
        The JPEG bytes.
    """
    exif = Image.Exif()
    gps = exif.get_ifd(_GPS_IFD)
    for tag, position in ((1, latitude), (3, longitude)):
        if position is not None:
            gps[tag], gps[tag + 1] = position
    details = exif.get_ifd(_EXIF_IFD)
    if taken is not None:
        details[_TAKEN] = taken
    if offset is not None:
        details[_TAKEN_OFFSET] = offset
    buffer = io.BytesIO()
    Image.new("RGB", (8, 8), (30, 200, 30)).save(buffer, "JPEG", exif=exif)
    return buffer.getvalue()


def jpeg_with_exif(size: tuple[int, int] = (40, 20), *, orientation: int = 1) -> bytes:
    """Return a JPEG carrying GPS EXIF and the given orientation tag.

    Args:
        size: Width and height of the stored pixels.
        orientation: The EXIF orientation value.

    Returns:
        The JPEG bytes.
    """
    exif = exif_with_gps(orientation)
    buffer = io.BytesIO()
    Image.new("RGB", size, (200, 30, 30)).save(buffer, "JPEG", exif=exif)
    return buffer.getvalue()


def multi_picture_jpeg(size: tuple[int, int] = (40, 20)) -> bytes:
    """Return a JPEG that holds a second, smaller picture after a red one, as phones write a depth or gain map.

    Args:
        size: Width and height of the first picture.

    Returns:
        The JPEG bytes, which Pillow opens as ``MPO``.
    """
    buffer = io.BytesIO()
    second = Image.new("RGB", (size[0] // 2, size[1] // 2), (30, 30, 200))
    Image.new("RGB", size, (200, 30, 30)).save(
        buffer, "MPO", save_all=True, append_images=[second], exif=exif_with_gps(1)
    )
    return buffer.getvalue()


def png_with_text(size: tuple[int, int] = (8, 8), *, mode: str = "RGBA") -> bytes:
    """Return a PNG carrying a text chunk and, for ``RGBA``, a transparent pixel.

    Args:
        size: Width and height.
        mode: The Pillow mode to store.

    Returns:
        The PNG bytes.
    """
    info = PngImagePlugin.PngInfo()
    info.add_text("Location", "38.7,-9.1")
    image = Image.new(mode, size, (10, 20, 30, 0) if mode == "RGBA" else (10, 20, 30))
    buffer = io.BytesIO()
    image.save(buffer, "PNG", pnginfo=info)
    return buffer.getvalue()


def has_metadata(data: bytes) -> bool:
    """Return whether an image still carries EXIF, XMP or PNG text.

    Args:
        data: The image bytes.

    Returns:
        True when any metadata is present.
    """
    with Image.open(io.BytesIO(data)) as image:
        return (
            bool(image.getexif())
            or bool(image.info.get("exif"))
            or bool(image.info.get("xmp"))
            or bool(getattr(image, "text", None))
        )


def webp_with_exif(size: tuple[int, int] = (40, 20), *, orientation: int = 1) -> bytes:
    """Return a WebP carrying GPS EXIF and the given orientation tag.

    Args:
        size: Width and height of the stored pixels.
        orientation: The EXIF orientation value.

    Returns:
        The WebP bytes.
    """
    exif = exif_with_gps(orientation)
    buffer = io.BytesIO()
    Image.new("RGB", size, (30, 30, 200)).save(buffer, "WEBP", exif=exif)
    return buffer.getvalue()


def gif(size: tuple[int, int] = (8, 8)) -> bytes:
    """Return a GIF image.

    Args:
        size: Width and height in pixels.

    Returns:
        The GIF bytes.
    """
    buffer = io.BytesIO()
    Image.new("P", size).save(buffer, "GIF")
    return buffer.getvalue()


def heic_like() -> bytes:
    """Return bytes with an ISO base media ``ftyp`` header naming the ``heic`` brand.

    Returns:
        A minimal HEIC-signature payload.
    """
    return b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00mif1heic" + b"\x00" * 64


def cmyk_profile(lab: tuple[int, int, int]) -> bytes:
    """Return a minimal CMYK ICC profile that maps every ink mix to one colour.

    Args:
        lab: The colour, as the 8-bit Lab encoding of the profile's lookup table (L 0-255, a and b offset by 128).

    Returns:
        The profile bytes.
    """
    identity = bytes(range(256))
    matrix = b"".join(struct.pack(">i", 65536 if index in (0, 4, 8) else 0) for index in range(9))
    table = b"mft1" + bytes(4) + bytes((4, 3, 2, 0)) + matrix + identity * 4 + bytes(lab) * 2**4 + identity * 3
    offset = 128 + 4 + 12
    header = struct.pack(
        ">I4sI4s4s4s12s4s4sIIIQIiii",
        offset + len(table),
        b"lcms",
        0x02400000,
        b"prtr",
        b"CMYK",
        b"Lab ",
        struct.pack(">6H", 2026, 1, 1, 0, 0, 0),
        b"acsp",
        bytes(4),
        0,
        0,
        0,
        0,
        0,
        0xF6D6,
        0x10000,
        0xD32D,
    ).ljust(128, b"\0")
    return header + struct.pack(">I4sII", 1, b"A2B0", offset, len(table)) + table
