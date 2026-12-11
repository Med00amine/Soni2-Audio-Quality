"""Facts about an MP3 read from its frame headers, with no external tool.

Two lengths matter. What a decoder plays: the frames counted, minus the encoder
delay and padding the LAME header declares. And what ZedVal and some players
believe from the first frame alone: for a variable-bitrate file without a length
header that can be a quarter shorter, and its clips then seem to end after the audio.
"""

from __future__ import annotations

_BITRATES = {
    (1, 1): (0, 32, 64, 96, 128, 160, 192, 224, 256, 288, 320, 352, 384, 416, 448),
    (1, 2): (0, 32, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 384),
    (1, 3): (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320),
    (2, 1): (0, 32, 48, 56, 64, 80, 96, 112, 128, 144, 160, 176, 192, 224, 256),
    (2, 2): (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160),
    (2, 3): (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160),
}
_RATES = {3: (44100, 48000, 32000), 2: (22050, 24000, 16000), 0: (11025, 12000, 8000)}
_headers: dict[bytes, tuple | None] = {}


def _read(header: bytes) -> tuple | None:
    """(length, samples, rate, kbps, channels) described by the last three bytes of a frame header."""
    one, two, three = header
    if one & 0xE0 != 0xE0:
        return None
    version_bits, layer_bits = (one >> 3) & 3, (one >> 1) & 3
    bitrate_index, rate_index = two >> 4, (two >> 2) & 3
    if version_bits == 1 or layer_bits == 0 or bitrate_index in (0, 15) or rate_index == 3:
        return None
    layer, version = 4 - layer_bits, 1 if version_bits == 3 else 2
    kbps, rate = _BITRATES[(version, layer)][bitrate_index], _RATES[version_bits][rate_index]
    padding = (two >> 1) & 1
    if layer == 1:
        length, samples = (12 * kbps * 1000 // rate + padding) * 4, 384
    else:
        samples = 1152 if layer == 2 or version == 1 else 576
        length = samples // 8 * kbps * 1000 // rate + padding
    return length, samples, rate, kbps, 1 if three >> 6 == 3 else 2


def frame_at(data: bytes, offset: int) -> tuple | None:
    if offset + 4 > len(data) or data[offset] != 0xFF:
        return None
    header = data[offset + 1:offset + 4]
    if header not in _headers:
        _headers[header] = _read(header)
    return _headers[header]


def _id3(data: bytes) -> int:
    if data[:3] != b"ID3" or len(data) < 10:
        return 0
    return 10 + ((data[6] & 0x7F) << 21 | (data[7] & 0x7F) << 14 | (data[8] & 0x7F) << 7 | data[9] & 0x7F)


def length_header(data: bytes, offset: int, length: int) -> dict | None:
    """What a Xing (variable) or Info (constant) frame says about its stream; None for an audio frame."""
    payload = data[offset:offset + length]
    tag = next((tag for tag in (b"Xing", b"Info") if payload.find(tag, 4, 64) >= 0), None)
    if tag is None:
        return None
    at = payload.find(tag, 4, 64)
    result = {"tag": tag.decode(), "frames": None, "delay": 0, "padding": 0}
    if len(payload) < at + 8:
        return result
    flags, cursor = int.from_bytes(payload[at + 4:at + 8], "big"), at + 8
    if flags & 1 and len(payload) >= cursor + 4:
        result["frames"] = int.from_bytes(payload[cursor:cursor + 4], "big")
        cursor += 4
    cursor += (4 if flags & 2 else 0) + (100 if flags & 4 else 0) + (4 if flags & 8 else 0)
    if len(payload) >= cursor + 24 and payload[cursor:cursor + 4].isalpha():
        value = int.from_bytes(payload[cursor + 21:cursor + 24], "big")
        result["delay"], result["padding"] = value >> 12, value & 0xFFF
    return result


def inspect(data: bytes) -> dict:
    """Frames, lengths, rates, channels and faults of an MP3 stream."""
    start = offset = _id3(data)
    rates, channels, bitrates = set(), set(), set()
    frames = skipped = samples = 0
    seconds, header, seen, errors = 0.0, None, False, []
    estimate: float | None = None
    size = len(data)
    while offset < size - 4:
        frame = frame_at(data, offset)
        if not frame or not (offset + frame[0] >= size or frame_at(data, offset + frame[0])):
            skipped += seen
            offset += 1
            continue
        length, samples, rate, kbps, mode = frame
        if not seen:
            seen = True
            header = length_header(data, offset, length)
            constant = size / (kbps * 125)
            if header is None:
                estimate = constant
            elif header["frames"] is not None:
                counted = header["frames"] * samples / rate
                estimate = counted if header["tag"] == "Xing" else min(constant, counted)
            if header is not None:
                offset += length
                continue
        if offset + length > size:
            errors.append("truncated")
            break
        frames += 1
        seconds += samples / rate
        rates.add(rate)
        channels.add(mode)
        bitrates.add(kbps)
        offset += length
    if not frames:
        errors.append("no_frames")
    if len(rates) > 1 or len(channels) > 1:
        errors.append("mixed_format")
    if skipped > 512:
        errors.append("corrupt")
    if header and rates:
        seconds -= min(seconds, (header["delay"] + header["padding"]) / min(rates))
    return {"codec": "mp3", "seconds": round(seconds, 4), "estimate": estimate, "header": header and header["tag"],
            "rates": sorted(rates), "channels": sorted(channels), "kbps": sorted(bitrates), "errors": errors,
            "id3": start}
