#!/usr/bin/env python3
"""Standalone FIT -> GPX converter for StravaLyzer.

The analyzer only reads ``data/<activityID>.gpx`` files.  This script turns
recorded ``.fit`` activities into GPX tracks with the same fields the analyzer
uses (latitude, longitude, elevation, time, heart rate and cadence).

It has no third-party dependencies: the FIT binary format is decoded with the
standard library, and the GPX file is written with ``xml.etree.ElementTree``.

Usage
-----
    python fit2gpx.py                     # convert every data/*.fit
    python fit2gpx.py data/12345.fit      # convert one file
    python fit2gpx.py some/dir -o out     # convert a directory into another one
    python fit2gpx.py --overwrite         # replace existing GPX files

By default an existing non-empty ``.gpx`` is left untouched, so the script can
be re-run safely.  Empty/one-byte placeholder files (Strava download failures)
are replaced.
"""

from __future__ import annotations

import argparse
import struct
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
import xml.etree.ElementTree as ET


BASE_DIR = Path(__file__).resolve().parent
DEFAULT_DIR = BASE_DIR / "data"

GPX_NS = "http://www.topografix.com/GPX/1/1"
TRACKPOINT_NS = "http://www.garmin.com/xmlschemas/TrackPointExtension/v1"

# FIT timestamps count seconds from 1989-12-31 00:00:00 UTC.
FIT_EPOCH = datetime(1989, 12, 31, tzinfo=timezone.utc)

# Base type id (low 5 bits of the definition byte) -> struct format, byte size.
# 0x07 (string) and 0x0D (byte array) are handled separately.
BASE_TYPES = {
    0x00: ("B", 1),   # enum
    0x01: ("b", 1),   # sint8
    0x02: ("B", 1),   # uint8
    0x03: ("h", 2),   # sint16
    0x04: ("H", 2),   # uint16
    0x05: ("i", 4),   # sint32
    0x06: ("I", 4),   # uint32
    0x08: ("f", 4),   # float32
    0x09: ("d", 8),   # float64
    0x0A: ("B", 1),   # uint8z
    0x0B: ("H", 2),   # uint16z
    0x0C: ("I", 4),   # uint32z
    0x0E: ("q", 8),   # sint64
    0x0F: ("Q", 8),   # uint64
    0x10: ("Q", 8),   # uint64z
}

# Values that mean "not available" in FIT.
INVALID = {
    0x01: -128,
    0x02: 0xFF,
    0x03: -32768,
    0x04: 0xFFFF,
    0x05: -2147483648,
    0x06: 0xFFFFFFFF,
    0x0A: 0xFF,
    0x0B: 0xFFFF,
    0x0C: 0xFFFFFFFF,
    0x0E: -9223372036854775808,
    0x0F: 0xFFFFFFFFFFFFFFFF,
    0x10: 0xFFFFFFFFFFFFFFFF,
}

RECORD_MESSAGE = 20
SESSION_MESSAGE = 18

# FIT sport enum -> GPX track type (the analyzer does not use this, but it keeps
# the generated files looking like ordinary GPX exports).
SPORT_TYPES = {
    1: "running",
    2: "cycling",
    3: "transition",
    4: "fitness_equipment",
    5: "swimming",
    10: "training",
    11: "walking",
    12: "cross_country_skiing",
    13: "alpine_skiing",
    14: "snowboarding",
    15: "rowing",
    16: "mountaineering",
    17: "hiking",
    19: "paddling",
    21: "e_biking",
    25: "golf",
    30: "inline_skating",
    35: "snowshoeing",
    37: "stand_up_paddleboarding",
    42: "kayaking",
}


class FitError(Exception):
    """Raised when a FIT file cannot be decoded."""


class FieldDef:
    __slots__ = ("number", "size", "base_type")

    def __init__(self, number, size, base_type):
        self.number = number
        self.size = size
        self.base_type = base_type


class MessageDef:
    __slots__ = ("local_type", "global_number", "endian", "fields", "dev_size")

    def __init__(self, local_type, global_number, endian, fields, dev_size):
        self.local_type = local_type
        self.global_number = global_number
        self.endian = endian
        self.fields = fields
        self.dev_size = dev_size


def _base_id(definition_byte):
    """Definition bytes set bit 7 for endian-aware base types; mask it off."""
    return definition_byte & 0x1F


def _decode_value(raw, base_type, endian):
    """Decode the first element of a FIT field."""
    base = _base_id(base_type)
    if base == 0x07:  # string
        return raw.split(b"\x00", 1)[0].decode("utf-8", "replace")
    if base == 0x0D:  # byte array
        return raw
    try:
        fmt, size = BASE_TYPES[base]
    except KeyError:
        return raw
    if len(raw) < size:
        return None
    value = struct.unpack(endian + fmt, raw[:size])[0]
    if value == INVALID.get(base):
        return None
    return value


def _read_definition(data, offset, local_type, has_developer):
    """Read a definition message and return (MessageDef, new offset)."""
    if offset + 2 > len(data):
        raise FitError("truncated definition message")
    # reserved byte, architecture byte
    architecture = data[offset + 1]
    endian = ">" if architecture == 1 else "<"
    offset += 2

    if offset + 2 > len(data):
        raise FitError("truncated definition message")
    global_number = struct.unpack(endian + "H", data[offset:offset + 2])[0]
    offset += 2

    if offset >= len(data):
        raise FitError("truncated definition message")
    field_count = data[offset]
    offset += 1

    fields = []
    for _ in range(field_count):
        if offset + 3 > len(data):
            raise FitError("truncated field definition")
        number, size, base_type = data[offset], data[offset + 1], data[offset + 2]
        offset += 3
        fields.append(FieldDef(number, size, base_type))

    dev_size = 0
    if has_developer:
        if offset >= len(data):
            raise FitError("truncated developer field definition")
        dev_count = data[offset]
        offset += 1
        for _ in range(dev_count):
            if offset + 3 > len(data):
                raise FitError("truncated developer field definition")
            _number, size, _dev_index = data[offset], data[offset + 1], data[offset + 2]
            offset += 3
            dev_size += size

    return MessageDef(local_type, global_number, endian, fields, dev_size), offset


def _read_data_message(data, offset, definition, compressed_timestamp):
    """Read one data message. Returns ({field number: value}, new offset)."""
    values = {}
    for field in definition.fields:
        # With a compressed-timestamp header the timestamp is stored in the
        # record header instead of in the message body.
        if compressed_timestamp and field.number == 253:
            continue
        if offset + field.size > len(data):
            raise FitError("truncated data message")
        raw = data[offset:offset + field.size]
        offset += field.size
        values[field.number] = _decode_value(raw, field.base_type, definition.endian)

    # Skip developer fields (we do not need their values).
    if offset + definition.dev_size > len(data):
        raise FitError("truncated developer field data")
    offset += definition.dev_size
    return values, offset


def _valid_position(lat, lon):
    # FIT uses 0x7FFFFFFF for invalid sint32 positions.
    if not isinstance(lat, int) or not isinstance(lon, int):
        return False
    return lat != 0x7FFFFFFF and lon != 0x7FFFFFFF


def _semicircles_to_degrees(value):
    return value * (180.0 / 2**31)


def _fit_timestamp(value):
    if value is None or value >= 0xFFFFFFFF:
        return None
    try:
        return FIT_EPOCH + timedelta(seconds=int(value))
    except (OverflowError, ValueError):
        return None


def _altitude(values):
    """Return altitude in metres, preferring enhanced_altitude (field 78)."""
    for number, scale, offset in ((78, 5.0, 500.0), (2, 5.0, 500.0)):
        raw = values.get(number)
        if raw is not None:
            return raw / scale - offset
    return None


def parse_fit(blob):
    """Decode one FIT file and return a list of track points and session info.

    Returns ``(points, info)`` where each point is a dict with lat/lon (degrees),
    time (datetime), ele (metres or None), hr and cad (or None).
    """
    if len(blob) < 12:
        raise FitError("file is too short to be a FIT file")
    header_size = blob[0]
    if header_size not in (12, 14) or blob[8:12] != b".FIT":
        raise FitError("not a FIT file (bad header or signature)")

    data_size = struct.unpack("<I", blob[4:8])[0]
    data_start = header_size
    data_end = data_start + data_size
    if data_end > len(blob):
        raise FitError("truncated FIT data section")
    data = blob[data_start:data_end]

    definitions = {}
    points = []
    info = {"sport": None, "start_time": None}
    last_timestamp = None
    offset = 0

    while offset < len(data):
        header = data[offset]
        offset += 1

        if header & 0x80:
            # Compressed timestamp header.
            local_type = (header >> 5) & 0x03
            time_offset = header & 0x1F
            definition = definitions.get(local_type)
            if definition is None:
                raise FitError("compressed timestamp before local definition")
            if last_timestamp is None:
                raise FitError("compressed timestamp without a previous timestamp")

            timestamp = (last_timestamp & ~0x1F) + time_offset
            if timestamp < last_timestamp:
                timestamp += 0x20
            last_timestamp = timestamp

            values, offset = _read_data_message(data, offset, definition, True)
            values[253] = timestamp
        else:
            local_type = header & 0x0F
            is_definition = bool(header & 0x40)
            has_developer = bool(header & 0x20)

            if is_definition:
                definition, offset = _read_definition(
                    data, offset, local_type, has_developer)
                definitions[local_type] = definition
                continue

            definition = definitions.get(local_type)
            if definition is None:
                raise FitError("data message before local definition")
            values, offset = _read_data_message(data, offset, definition, False)

            timestamp = values.get(253)
            if timestamp is not None:
                last_timestamp = timestamp

        if definition.global_number == RECORD_MESSAGE:
            lat = values.get(0)
            lon = values.get(1)
            if not _valid_position(lat, lon):
                continue
            when = _fit_timestamp(values.get(253))
            if when is None:
                continue
            hr = values.get(3)
            cad = values.get(4)
            points.append({
                "lat": _semicircles_to_degrees(lat),
                "lon": _semicircles_to_degrees(lon),
                "time": when,
                "ele": _altitude(values),
                "hr": hr if hr else None,
                "cad": cad if cad else None,
            })
        elif definition.global_number == SESSION_MESSAGE:
            sport = values.get(5)
            if sport is not None:
                info["sport"] = sport
            start = _fit_timestamp(values.get(2))
            if start is not None:
                info["start_time"] = start

    return points, info


def build_gpx(points, info, name):
    """Render decoded FIT points as GPX 1.1 bytes."""
    ET.register_namespace("", GPX_NS)
    ET.register_namespace("gpxtpx", TRACKPOINT_NS)

    def tag(ns, local):
        return "{%s}%s" % (ns, local)

    gpx = ET.Element(tag(GPX_NS, "gpx"), {
        "version": "1.1",
        "creator": "StravaLyzer fit2gpx",
    })

    metadata = ET.SubElement(gpx, tag(GPX_NS, "metadata"))
    start = info.get("start_time") or points[0]["time"]
    ET.SubElement(metadata, tag(GPX_NS, "time")).text = _gpx_time(start)

    track = ET.SubElement(gpx, tag(GPX_NS, "trk"))
    ET.SubElement(track, tag(GPX_NS, "name")).text = name
    sport = info.get("sport")
    if sport in SPORT_TYPES:
        ET.SubElement(track, tag(GPX_NS, "type")).text = SPORT_TYPES[sport]

    segment = ET.SubElement(track, tag(GPX_NS, "trkseg"))
    for point in points:
        trkpt = ET.SubElement(segment, tag(GPX_NS, "trkpt"), {
            "lat": "%.7f" % point["lat"],
            "lon": "%.7f" % point["lon"],
        })
        if point["ele"] is not None:
            ET.SubElement(trkpt, tag(GPX_NS, "ele")).text = "%.1f" % point["ele"]
        ET.SubElement(trkpt, tag(GPX_NS, "time")).text = _gpx_time(point["time"])

        if point["hr"] is not None or point["cad"] is not None:
            extensions = ET.SubElement(trkpt, tag(GPX_NS, "extensions"))
            tpx = ET.SubElement(extensions, tag(TRACKPOINT_NS, "TrackPointExtension"))
            if point["hr"] is not None:
                ET.SubElement(tpx, tag(TRACKPOINT_NS, "hr")).text = str(point["hr"])
            if point["cad"] is not None:
                ET.SubElement(tpx, tag(TRACKPOINT_NS, "cad")).text = str(point["cad"])

    ET.indent(gpx, space=" ")
    return ET.tostring(gpx, encoding="utf-8", xml_declaration=True)


def _gpx_time(when):
    return when.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def convert_file(fit_path, output_path=None, overwrite=False):
    """Convert one .fit file. Returns 'converted', 'skipped' or raises FitError."""
    fit_path = Path(fit_path)
    output_path = Path(output_path) if output_path else fit_path.with_suffix(".gpx")

    if output_path.exists() and not overwrite:
        # Treat Strava's one-byte/whitespace placeholders as missing files.
        if output_path.stat().st_size > 32 and output_path.read_bytes().strip():
            return "skipped"

    blob = fit_path.read_bytes()
    points, info = parse_fit(blob)
    if not points:
        raise FitError("no GPS track points found")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(build_gpx(points, info, fit_path.stem))
    return "converted"


def _collect_fit_files(paths, recursive):
    files = []
    for path in paths:
        path = Path(path)
        if path.is_dir():
            pattern = "**/*.fit" if recursive else "*.fit"
            files.extend(sorted(p for p in path.glob(pattern) if p.is_file()))
        elif path.is_file():
            files.append(path)
        else:
            print("warning: %s does not exist" % path, file=sys.stderr)
    # remove duplicates while keeping order
    return list(dict.fromkeys(files))


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Convert FIT activity files to GPX tracks for StravaLyzer.")
    parser.add_argument(
        "paths", nargs="*", default=[str(DEFAULT_DIR)],
        help="FIT files or directories to scan (default: data/)")
    parser.add_argument(
        "-o", "--output", metavar="DIR",
        help="write GPX files into this directory instead of next to the FIT file")
    parser.add_argument(
        "--overwrite", action="store_true",
        help="replace existing non-empty GPX files")
    parser.add_argument(
        "--recursive", action="store_true",
        help="scan directories recursively")
    args = parser.parse_args(argv)

    files = _collect_fit_files(args.paths, args.recursive)
    if not files:
        print("no .fit files found")
        return 0

    output_dir = Path(args.output) if args.output else None
    converted = skipped = failed = 0
    for fit_path in files:
        out_path = output_dir / (fit_path.stem + ".gpx") if output_dir else None
        try:
            result = convert_file(fit_path, out_path, args.overwrite)
        except (FitError, OSError) as exc:
            failed += 1
            print("failed   %s: %s" % (fit_path, exc), file=sys.stderr)
            continue
        if result == "converted":
            converted += 1
            print("converted %s" % fit_path)
        else:
            skipped += 1
            print("skipped   %s (GPX already exists)" % fit_path)

    print("\n%d converted, %d skipped, %d failed" % (converted, skipped, failed))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
