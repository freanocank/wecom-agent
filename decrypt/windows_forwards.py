"""Decode the observed Windows type-4 forward without treating metadata as chat text."""

from dataclasses import dataclass, field

try:
    from .protobuf_fields import fields
except ImportError:
    from protobuf_fields import fields

MAX_FORWARD_DEPTH = 8
ChildPath = tuple[int, ...]


@dataclass
class Forward:
    text: list[bytes] = field(default_factory=list)
    images: list[tuple[ChildPath, bytes | None]] = field(default_factory=list)
    issues: list[tuple[ChildPath, str]] = field(default_factory=list)


def parse_forward(raw, prefix=()):
    """Preserve one-based child positions. None means the envelope was not recognized."""
    try:
        children = fields(raw).get(1, ())
    except ValueError:
        return None
    result = Forward()
    recognized = False
    for position, raw_child in enumerate(children, 1):
        path = (*prefix, position)
        try:
            child = fields(raw_child)
        except ValueError:
            result.issues.append((path, "malformed_child"))
            continue
        kinds = child.get(5, ())
        if len(kinds) != 1 or not isinstance(kinds[0], int):
            result.issues.append((path, "unknown_child"))
            continue
        recognized = True
        if kinds[0] == 4:
            if len(path) >= MAX_FORWARD_DEPTH:
                result.issues.append((path, "forward_depth_limit"))
                continue
            nested = child.get(107, ())
            record = parse_forward(nested[0], path) if len(nested) == 1 else None
            if record is None:
                result.issues.append((path, "malformed_forward"))
                continue
            result.text.extend(record.text)
            result.images.extend(record.images)
            result.issues.extend(record.issues)
        elif kinds[0] == 14:
            payloads = child.get(103, ())
            payload = payloads[0] if len(payloads) == 1 and isinstance(payloads[0], bytes) else None
            result.images.append((path, payload))
        else:
            # Only field 101 contains message text. Avatar URLs and image payloads are siblings.
            result.text.extend(value for value in child.get(101, ()) if isinstance(value, bytes))
    return result if recognized else None
