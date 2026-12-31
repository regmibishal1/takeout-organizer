"""The parts of a split Takeout.

Takeout cuts an export into parts of the size chosen when it was requested:
takeout-20261001T120000Z-001.zip, -002.zip, and so on. A photo or video larger
than that size does not go into a ZIP. Takeout delivers it as a part of its
own, a plain file named after the photo with the part number added:
20250331_102132-018.mp4 is part 018, and in Google Photos the video is called
20250331_102132.mp4. Its sidecar is in one of the ZIPs.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Dict, List, Optional, Set

from .file_matcher import FileMatcher

# takeout-20261001T120000Z-001.zip, -002.zip, ...
PART_RE = re.compile(r'^(?P<series>.+)-(?P<part>\d{3})\.zip$', re.IGNORECASE)

# 20250331_102132-018.mp4: a file that is a part by itself.
_LONE_RE = re.compile(r'^(?P<stem>.+)-(?P<part>\d{3})(?P<ext>\.[^.]+)$')

_MEDIA_EXTENSIONS = FileMatcher.IMAGE_EXTENSIONS | FileMatcher.VIDEO_EXTENSIONS


@dataclass(frozen=True)
class LonePart:
    """A photo or video that Takeout delivered as a part of its own."""
    path: str     # where the file is
    name: str     # the name it has in Google Photos, without the part number
    part: int
    series: str   # the ZIP series it belongs to ('takeout-20261001T120000Z')


def find_lone_parts(source: str) -> List[LonePart]:
    """The lone parts in source, lowest part number first within each folder.

    A file counts only when it lies beside the ZIPs of a split export, is a
    photo or video by its extension, and its number is one that series has no
    ZIP for: a gap between its parts, or the part right after its last one. A
    file of the user's own that merely ends in three digits is left alone. One
    whose number happens to fit is read as a part, and keeps the name it has
    unless a sidecar names it (FileProcessor.add_lone_parts).
    """
    found: List[LonePart] = []
    for root, _, files in os.walk(source):
        series: Dict[str, Set[int]] = {}
        for name in files:
            match = PART_RE.match(name)
            if match:
                series.setdefault(match['series'], set()).add(int(match['part']))
        if not series:
            continue
        candidates = []
        for name in files:
            match = _LONE_RE.match(name)
            if match and match['ext'].lower() in _MEDIA_EXTENSIONS:
                candidates.append((int(match['part']), name, match['stem'] + match['ext']))
        for part, name, original in sorted(candidates):
            owner = _series_missing(series, part)
            if owner is None:
                continue
            series[owner].add(part)
            found.append(LonePart(os.path.join(root, name), original, part, owner))
    return found


def _series_missing(series: Dict[str, Set[int]], part: int) -> Optional[str]:
    """The series that part completes: the one with a gap there, else the one
    it directly follows. With several, the one with the most parts."""
    fits = [name for name, parts in series.items()
            if part not in parts and 1 <= part <= max(parts) + 1]
    if not fits:
        return None
    return max(fits, key=lambda name: (part < max(series[name]), len(series[name]), name))
