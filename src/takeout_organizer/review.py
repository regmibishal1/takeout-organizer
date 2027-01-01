"""Review a library a run made: every file it wrote, and the possible
duplicates it kept both of.

`takeout-organizer review --dest DIR` reads the manifest and serves a page on
this computer only (see review_server). This module is the part without a
browser: what the page shows, and the two things it can do.

Deciding a pair never deletes anything. The copy that is not kept is moved to
`_duplicates-removed/` inside the library, under the path it had, and album
playlists that listed it point at the copy kept. It can be put back exactly
where it was. The folder is the user's to delete when they are sure.

A copy set aside stays recorded, so a later run of an export that still holds
it does not copy it again while the copy kept in its place is in that export.
"""

from __future__ import annotations

import filecmp
import hashlib
import json
import os
import shutil
import sqlite3
import threading
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from . import deduplicator  # noqa: F401  (registers the HEIC reader with Pillow)
from .manifest import Manifest
from .runguard import STATE_DIR

try:
    from PIL import Image, ImageOps
except ImportError:  # pragma: no cover - Pillow is a core dependency
    Image = None
    ImageOps = None

REMOVED_DIR = '_duplicates-removed'
ALBUMS_DIR = 'Albums'
THUMBS_DIR = 'review-thumbs'

THUMB_EDGE = 480
VIEW_EDGE = 1600
JPEG_QUALITY = 82

# Files the tool puts next to a photo it writes; they move with it.
COMPANIONS = ('.xmp', '.json')

# The manifest is one database file, and the library may be on a network
# share. So a review keeps two more records of what it moved: a copy of the
# manifest made before it starts, and a line of text for every file moved.
MOVES_LOG = 'review-moves.log'
BACKUPS_DIR = 'manifest-backups'
BACKUPS_KEPT = 5

KEEP_A, KEEP_B, KEEP_BOTH = 'a', 'b', 'both'


class ReviewError(Exception):
    """Something the page asked for cannot be done; the message says why."""


@dataclass
class Item:
    """One file a run put in the library."""
    id: int
    run_id: str
    input_id: str
    path: str                    # where it is now, relative to dest, with /
    kind: str                    # photo, video, other
    size: int = 0
    sha256: Optional[str] = None
    date: Optional[str] = None
    date_source: Optional[str] = None
    origin: str = ''             # its folder in the export (an album or a year)
    copies: List[str] = field(default_factory=list)   # other folders that held it
    note: str = ''               # why it has no new metadata
    flagged: bool = False        # part of a possible duplicate
    derived: Optional[str] = None
    state: str = 'ok'            # ok, aside (in the holding folder), missing


@dataclass
class Pair:
    id: int
    run_id: str
    input_a: str
    input_b: str
    a: int                       # item IDs
    b: int
    distance: Optional[int] = None
    reason: str = ''
    decision: Optional[str] = None
    moved_from: Optional[str] = None
    moved_to: Optional[str] = None
    playlists: Optional[str] = None


def manifest_path(dest: str) -> str:
    return os.path.join(dest, STATE_DIR, 'manifest.db')


def _folder_of(rel_path: str) -> str:
    parts = rel_path.replace('\\', '/').split('/')
    return parts[-2] if len(parts) > 1 else ''


def set_aside_contents(dest: str) -> Dict[Tuple[int, str], Tuple[int, str]]:
    """(size, SHA-256) of every copy set aside in review, with the (size,
    SHA-256) of the copy kept in its place. Read without changing the
    manifest; empty when there is none, or it is from an older version."""
    path = manifest_path(dest)
    if not os.path.exists(path):
        return {}
    try:
        db = sqlite3.connect('file:' + path.replace('\\', '/').replace('?', '%3f')
                             + '?mode=ro', uri=True)
    except sqlite3.Error:
        return {}
    try:
        rows = db.execute(
            "SELECT p.decision, a.size, a.sha256, b.size, b.sha256 FROM pairs p "
            "JOIN files a ON a.run_id = p.run_id AND a.input_id = p.input_a "
            "JOIN files b ON b.run_id = p.run_id AND b.input_id = p.input_b "
            "WHERE p.decision IN ('a', 'b')").fetchall()
    except sqlite3.Error:
        return {}
    finally:
        db.close()
    result = {}
    for decision, size_a, sha_a, size_b, sha_b in rows:
        if None in (size_a, sha_a, size_b, sha_b):
            continue
        kept, gone = ((size_a, sha_a), (size_b, sha_b))
        if decision == KEEP_B:
            kept, gone = gone, kept
        if kept != gone:
            result[gone] = kept
    return result


def _pairs_from_report(path: str) -> List[Tuple[str, str, Optional[int], str]]:
    """The possible duplicates listed in duplicates.md, which is where a run
    made by an older version recorded them: (file, file, distance, reason)."""
    try:
        with open(path, encoding='utf-8') as f:
            lines = f.read().splitlines()
    except OSError:
        return []
    found, inside = [], False
    for line in lines:
        if line.startswith('## '):
            inside = line.startswith('## Possible duplicates')
            continue
        if not inside or not line.startswith('| ') or line.startswith('|---'):
            continue
        cells = [cell.strip() for cell in line.strip().strip('|').split(' | ')]
        if len(cells) != 4 or cells[0] == 'File A':
            continue
        try:
            distance = int(cells[2])
        except ValueError:
            distance = None
        found.append((cells[0], cells[1], distance, cells[3]))
    return found


def _unique(path: str) -> str:
    """path, or path with _1, _2, ... before the extension if it is taken."""
    if not os.path.lexists(path):
        return path
    stem, ext = os.path.splitext(path)
    number = 1
    while os.path.lexists(f"{stem}_{number}{ext}"):
        number += 1
    return f"{stem}_{number}{ext}"


def _move(source: str, target: str) -> None:
    """Move a file to a place nothing is at; never writes over a file."""
    if os.path.lexists(target):
        raise ReviewError(f"{target} already exists")
    os.makedirs(os.path.dirname(target), exist_ok=True)
    try:
        os.rename(source, target)
    except OSError:
        try:
            shutil.move(source, target)  # another drive: copy, then remove
        except OSError:
            # Copied but not removed (the file is open in another program):
            # the original stays, so the copy just made goes.
            if os.path.isfile(source) and os.path.isfile(target):
                try:
                    os.remove(target)
                except OSError:
                    pass
            raise


def moves_log_path(dest: str) -> str:
    return os.path.join(dest, STATE_DIR, 'logs', MOVES_LOG)


def _sha256_of(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''):
            digest.update(block)
    return digest.hexdigest()


def _log_moves(dest: str, action: str, moved: List[Tuple[str, str]]) -> None:
    """Append a line to the text log for each file an action moved, and have
    it on the disk before the manifest is changed. Each line is one JSON
    object: time, action, from, to (both inside the library), size, sha256.
    It is a second record of what went where, readable without this tool."""
    when = datetime.now().isoformat(timespec='seconds')
    lines = []
    for source, target in moved:
        lines.append(json.dumps({
            'time': when, 'action': action,
            'from': os.path.relpath(source, dest).replace(os.sep, '/'),
            'to': os.path.relpath(target, dest).replace(os.sep, '/'),
            'size': os.path.getsize(target), 'sha256': _sha256_of(target)},
            ensure_ascii=False))
    path = moves_log_path(dest)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'a', encoding='utf-8', newline='\n') as log:
        log.write(''.join(line + '\n' for line in lines))
        log.flush()
        os.fsync(log.fileno())


def _remove_quietly(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass


def backup_manifest(dest: str, kept: int = BACKUPS_KEPT) -> Optional[str]:
    """Save a copy of the manifest before a review changes it, and keep the
    newest few. Returns the copy's path, or None when the newest copy already
    holds the same record. A manifest that cannot be read whole stops the
    review; the copies saved before are then the record to go back to."""
    source = manifest_path(dest)
    folder = os.path.join(dest, STATE_DIR, BACKUPS_DIR)
    os.makedirs(folder, exist_ok=True)
    older = sorted(os.path.join(folder, name) for name in os.listdir(folder)
                   if name.startswith('manifest-') and name.endswith('.db'))
    target = _unique(os.path.join(
        folder, datetime.now().strftime('manifest-%Y%m%d-%H%M%S.db')))
    problem = None
    try:
        reader = sqlite3.connect(source)
        try:
            copy = sqlite3.connect(target)
            try:
                reader.backup(copy)
                found = copy.execute('PRAGMA quick_check').fetchone()
                if not found or found[0] != 'ok':
                    problem = "it does not pass SQLite's check"
            finally:
                copy.close()
        finally:
            reader.close()
    except sqlite3.Error as exc:
        problem = str(exc)
    if problem:
        _remove_quietly(target)
        last = f" The newest copy saved before a review is {older[-1]}." if older else ''
        raise ReviewError(f"The record of this library ({source}) could not be read: "
                          f"{problem}.{last}")
    if older and filecmp.cmp(older[-1], target, shallow=False):
        _remove_quietly(target)
        return None
    for path in (older + [target])[:-kept]:
        _remove_quietly(path)
    return target


class Library:
    """The files and pairs of a destination, and the actions on them. One
    instance is shared by the page's requests; actions take a lock."""

    def __init__(self, dest: str):
        self.dest = os.path.abspath(dest)
        path = manifest_path(self.dest)
        if not os.path.exists(path):
            raise ReviewError(f"No library made by this tool in {dest} (no "
                              f"{STATE_DIR}/manifest.db).")
        self._lock = threading.RLock()
        self.items: List[Item] = []
        self.pairs: List[Pair] = []
        self.runs: List[Dict[str, Any]] = []
        self.imported = 0            # pairs read from duplicates.md
        self._by_input: Dict[Tuple[str, str], Item] = {}
        self._load()

    # ---- reading -----------------------------------------------------

    def _absolute(self, relative: str) -> str:
        return os.path.join(self.dest, *relative.split('/'))

    def _place(self, relative: str) -> str:
        """_absolute for a path that a file is about to be moved from or to:
        refused unless it is plainly inside the library, whatever the manifest
        says."""
        parts = relative.split('/')
        if (os.path.isabs(relative) or '\\' in relative or ':' in relative
                or any(part in ('', '.', '..') for part in parts)):
            raise ReviewError(f"{relative} is not a place in the library.")
        return os.path.join(self.dest, *parts)

    def _load(self) -> None:
        manifest = Manifest(manifest_path(self.dest), journal='DELETE')
        try:
            self.runs = [run for run in manifest.runs()
                         if not run['dry_run'] and run['status'] != 'undone']
            self._import_pairs(manifest)
            db = manifest.db
            rows = db.execute(
                "SELECT f.run_id, f.input_id, f.rel_path, f.kind, f.size, f.sha256, "
                "f.date_chosen, f.date_source, f.target_path, f.error, f.derived_path "
                "FROM files f JOIN runs r ON r.run_id = f.run_id "
                "WHERE r.dry_run = 0 AND f.status = 'done' "
                "AND f.outcome IN ('written', 'other') AND f.target_path IS NOT NULL "
                "ORDER BY r.started").fetchall()
            latest: Dict[str, tuple] = {}
            for row in rows:
                latest[row[1]] = row       # the latest run wins, as in the library
            copies: Dict[str, List[str]] = {}
            for rel_path, kept in db.execute(
                    "SELECT f.rel_path, f.kept_input_id FROM files f JOIN runs r "
                    "ON r.run_id = f.run_id WHERE r.dry_run = 0 AND f.outcome = 'duplicate' "
                    "AND f.kept_input_id IS NOT NULL"):
                folder = _folder_of(rel_path)
                if folder and folder not in copies.setdefault(kept, []):
                    copies[kept].append(folder)
            pair_rows = manifest.pairs()
        finally:
            manifest.close()

        self.items, self._by_input = [], {}
        seen_paths = set()
        for row in sorted(latest.values(), key=lambda r: r[8]):
            (run_id, input_id, rel_path, kind, size, sha, date, source, target, error,
             derived) = row
            if target in seen_paths:
                continue
            seen_paths.add(target)
            item = Item(id=len(self.items), run_id=run_id, input_id=input_id, path=target,
                        kind=kind or 'other', size=size or 0, sha256=sha, date=date,
                        date_source=source, origin=_folder_of(rel_path),
                        copies=sorted(copies.get(input_id, [])), note=error or '',
                        derived=derived)
            if not os.path.isfile(self._absolute(target)):
                item.state = 'missing'
            elif target.startswith(REMOVED_DIR + '/'):
                item.state = 'aside'
            self.items.append(item)
            self._by_input[(run_id, input_id)] = item

        # An input a later run found already there keeps the row of the run
        # that wrote it; pairs of any run find it by input ID.
        by_input_any = {item.input_id: item for item in self.items}
        self.pairs = []
        seen = set()
        for row in pair_rows:
            a = self._by_input.get((row['run_id'], row['input_a'])) \
                or by_input_any.get(row['input_a'])
            b = self._by_input.get((row['run_id'], row['input_b'])) \
                or by_input_any.get(row['input_b'])
            if a is None or b is None or a is b:
                continue
            key = (min(a.id, b.id), max(a.id, b.id))
            if key in seen:
                continue
            seen.add(key)
            a.flagged = b.flagged = True
            self.pairs.append(Pair(
                id=len(self.pairs), run_id=row['run_id'], input_a=row['input_a'],
                input_b=row['input_b'], a=a.id, b=b.id, distance=row['distance'],
                reason=row['reason'] or '', decision=row['decision'],
                moved_from=row['moved_from'], moved_to=row['moved_to'],
                playlists=row['playlists']))

    def _import_pairs(self, manifest: Manifest) -> None:
        """A run made before pairs were recorded listed them in duplicates.md
        only (the latest run's). Read them once, into the manifest."""
        if not self.runs:
            return
        run_id = self.runs[-1]['run_id']
        if manifest.pairs(run_id):
            return
        listed = _pairs_from_report(os.path.join(self.dest, STATE_DIR, 'duplicates.md'))
        if not listed:
            return
        # The list names a file from the folder the ZIPs were merged in (Trip/
        # IMG.jpg); the manifest from the top of the ZIP (Takeout/Google
        # Photos/Trip/IMG.jpg). So a listed name is the end of a row's path.
        by_end: Dict[str, set] = {}
        for row in manifest.files(run_id):
            if row['dedup_role'] != 'flag':
                continue
            parts = row['rel_path'].replace('\\', '/').split('/')
            for start in range(len(parts)):
                end = '/'.join(parts[start:])
                by_end.setdefault(end, set()).add(row['input_id'])
                # --fix-extensions renames the working copy, not the row.
                by_end.setdefault(os.path.splitext(end)[0] + '.*', set()).add(row['input_id'])

        def find(name: str) -> Optional[str]:
            path = name.replace('\\', '/').strip('/')
            for key in (path, os.path.splitext(path)[0] + '.*'):
                same = by_end.get(key, ())
                if len(same) == 1:
                    return next(iter(same))
            return None

        pairs = []
        for name_a, name_b, distance, reason in listed:
            input_a, input_b = find(name_a), find(name_b)
            if input_a and input_b and input_a != input_b:
                pairs.append((input_a, input_b, distance, reason))
        self.imported = manifest.record_pairs(run_id, pairs)

    def state(self) -> Dict[str, Any]:
        """Everything the page shows, as JSON-ready data."""
        with self._lock:
            return {
                'library': self.dest,
                'holding': REMOVED_DIR,
                'runs': [{'started': run['started'], 'source': run['source'],
                          'status': run['status']} for run in self.runs],
                'items': [{'i': item.id, 'p': item.path, 'k': item.kind, 's': item.size,
                           'd': item.date, 'ds': item.date_source, 'o': item.origin,
                           'c': item.copies, 'n': item.note, 'f': item.flagged,
                           'st': item.state} for item in self.items],
                'pairs': [self._pair_state(pair) for pair in self.pairs],
            }

    def _pair_state(self, pair: Pair) -> Dict[str, Any]:
        return {'i': pair.id, 'a': pair.a, 'b': pair.b, 'distance': pair.distance,
                'reason': pair.reason, 'decision': pair.decision,
                'status': self._pair_status(pair)}

    def _pair_status(self, pair: Pair) -> str:
        """open, decided, or settled: one of its files is gone or was set
        aside by another pair, so there is nothing left to choose."""
        if pair.decision:
            return 'decided'
        a, b = self.items[pair.a], self.items[pair.b]
        return 'open' if a.state == 'ok' and b.state == 'ok' else 'settled'

    def file_path(self, item_id: int) -> str:
        """The absolute path of an item's file, inside the library."""
        item = self._item(item_id)
        path = os.path.realpath(self._absolute(item.path))
        root = os.path.realpath(self.dest)
        if os.path.commonpath([root, path]) != root or not os.path.isfile(path):
            raise ReviewError("That file is not in the library.")
        return path

    def _item(self, item_id: int) -> Item:
        if not 0 <= item_id < len(self.items):
            raise ReviewError("No such file.")
        return self.items[item_id]

    def _pair(self, pair_id: int) -> Pair:
        if not 0 <= pair_id < len(self.pairs):
            raise ReviewError("No such pair.")
        return self.pairs[pair_id]

    def info(self, item_id: int) -> Dict[str, Any]:
        """Width and height of a photo as it is shown (0 when not readable)."""
        width = height = 0
        if Image is not None and self._item(item_id).kind == 'photo':
            try:
                with Image.open(self.file_path(item_id)) as image:
                    width, height = image.size
                    if image.getexif().get(0x0112) in (5, 6, 7, 8):
                        width, height = height, width
            except Exception:
                width = height = 0
        return {'i': item_id, 'width': width, 'height': height}

    def picture(self, item_id: int, edge: int = THUMB_EDGE) -> Optional[str]:
        """A JPEG of a photo, at most `edge` pixels on its long side and
        upright, kept in the state folder. None for a video, or a photo that
        cannot be read."""
        if Image is None or self._item(item_id).kind != 'photo':
            return None
        try:
            source = self.file_path(item_id)
            stat = os.stat(source)
        except (ReviewError, OSError):
            return None
        key = hashlib.sha1(f"{self._item(item_id).path}|{stat.st_size}|{stat.st_mtime_ns}"
                           .encode('utf-8')).hexdigest()
        target = os.path.join(self.dest, STATE_DIR, THUMBS_DIR, str(edge), key[:2],
                              key + '.jpg')
        if os.path.isfile(target):
            return target
        try:
            with Image.open(source) as image:
                image = ImageOps.exif_transpose(image)
                image.thumbnail((edge, edge))
                os.makedirs(os.path.dirname(target), exist_ok=True)
                partial = f"{target}.{threading.get_ident()}.part"
                image.convert('RGB').save(partial, 'JPEG', quality=JPEG_QUALITY)
            os.replace(partial, target)
        except Exception:
            return None
        return target

    # ---- deciding ----------------------------------------------------

    def decide(self, pair_id: int, keep: str) -> Dict[str, Any]:
        """Keep one copy of a pair (the other is set aside) or both."""
        if keep not in (KEEP_A, KEEP_B, KEEP_BOTH):
            raise ReviewError("Choose the first copy, the second, or both.")
        with self._lock:
            pair = self._pair(pair_id)
            if pair.decision:
                raise ReviewError("This pair is already decided. Take the decision back "
                                  "first.")
            fields: Dict[str, Any] = {
                'decision': keep, 'decided': datetime.now().isoformat(timespec='seconds'),
                'moved_from': None, 'moved_to': None, 'playlists': None}
            if keep == KEEP_BOTH:
                self._save(pair, fields)
                return self._changed(pair)
            kept = self.items[pair.a if keep == KEEP_A else pair.b]
            gone = self.items[pair.b if keep == KEEP_A else pair.a]
            if kept.state != 'ok' or gone.state != 'ok':
                raise ReviewError("One of these files is no longer in its place, so there "
                                  "is nothing to choose.")
            self._set_aside(pair, fields, gone, kept)
            return self._changed(pair)

    def restore(self, pair_id: int) -> Dict[str, Any]:
        """Take a decision back; a copy set aside returns to where it was."""
        with self._lock:
            pair = self._pair(pair_id)
            if not pair.decision:
                raise ReviewError("This pair has no decision to take back.")
            cleared = {'decision': None, 'decided': None, 'moved_from': None,
                       'moved_to': None, 'playlists': None}
            if pair.decision == KEEP_BOTH or not pair.moved_to:
                self._save(pair, cleared)
                return self._changed(pair)
            gone = self.items[pair.b if pair.decision == KEEP_A else pair.a]
            kept = self.items[pair.a if pair.decision == KEEP_A else pair.b]
            self._put_back(pair, cleared, gone, kept)
            return self._changed(pair)

    def _changed(self, pair: Pair) -> Dict[str, Any]:
        """What the page needs after an action: every pair's status (another
        pair can be settled by it) and the two files."""
        return {'pairs': [self._pair_state(p) for p in self.pairs],
                'items': [{'i': item.id, 'p': item.path, 'st': item.state}
                          for item in (self.items[pair.a], self.items[pair.b])]}

    def _save(self, pair: Pair, fields: Dict[str, Any], item: Optional[Item] = None,
              path: Optional[str] = None, derived: Optional[str] = None) -> None:
        """Record a decision and, with it, where a moved file is now: the
        manifest follows the file, so verify and undo still find it."""
        manifest = Manifest(manifest_path(self.dest), journal='DELETE')
        try:
            if item is not None:
                manifest.update_file(item.run_id, item.input_id, target_path=path,
                                     derived_path=derived)
            manifest.decide_pair(pair.run_id, pair.input_a, pair.input_b, **fields)
        except Exception:
            manifest.db.rollback()   # both changes or neither
            raise
        finally:
            manifest.close()
        if item is not None:
            item.path, item.derived = path, derived
        for name, value in fields.items():
            if name != 'decided':
                setattr(pair, name, value)

    def _set_aside(self, pair: Pair, fields: Dict[str, Any], gone: Item, kept: Item) -> None:
        was, source = gone.path, self._place(gone.path)
        if not os.path.isfile(source):
            gone.state = 'missing'
            raise ReviewError(f"{was} is no longer there.")
        target = _unique(os.path.join(self.dest, REMOVED_DIR, *was.split('/')))
        moved_to = os.path.relpath(target, self.dest).replace(os.sep, '/')
        derived_to = None
        moves, swapped, logged = _Moves(), None, False
        try:
            moves.move(source, target)
            for suffix in COMPANIONS:
                if os.path.isfile(source + suffix) and not os.path.lexists(target + suffix):
                    moves.move(source + suffix, target + suffix)
            if gone.derived and os.path.isfile(self._place(gone.derived)):
                derived_target = _unique(os.path.join(self.dest, REMOVED_DIR,
                                                      *gone.derived.split('/')))
                moves.move(self._place(gone.derived), derived_target)
                derived_to = os.path.relpath(derived_target, self.dest).replace(os.sep, '/')
            swapped = _swap_in_albums(self.dest, was, kept.path)
            _log_moves(self.dest, 'set-aside', moves.done)
            logged = True
            fields.update(moved_from=was, moved_to=moved_to, playlists=json.dumps(
                {'albums': swapped, 'derived_from': gone.derived, 'derived_to': derived_to}))
            self._save(pair, fields, gone, moved_to, derived_to or gone.derived)
        except Exception as exc:
            # Nothing half done: the album entries and the files go back.
            if swapped is not None:
                _swap_back_in_albums(self.dest, was, kept.path, swapped)
            self._take_back(moves, logged)
            if isinstance(exc, ReviewError):
                raise
            raise ReviewError(f"{was} could not be set aside: {exc}") from exc
        gone.state = 'aside'
        _remove_empty_folders(self.dest, os.path.dirname(source))

    def _take_back(self, moves: '_Moves', logged: bool) -> None:
        """Undo the file moves of an action that failed. If the text log
        already has them, it gets a line for each file that is back."""
        back = moves.undo()
        if logged and back:
            try:
                _log_moves(self.dest, 'taken-back', back)
            except OSError:
                pass

    def _put_back(self, pair: Pair, cleared: Dict[str, Any], gone: Item, kept: Item) -> None:
        aside, was = pair.moved_to, pair.moved_from
        source, target = self._place(aside), self._place(was)
        if aside.split('/')[0] != REMOVED_DIR:
            raise ReviewError(f"{aside} is not in {REMOVED_DIR}.")
        if not os.path.isfile(source):
            raise ReviewError(f"{aside} is no longer in {REMOVED_DIR}, so it cannot be put "
                              "back.")
        if os.path.lexists(target):
            raise ReviewError(f"{was} is taken by another file, so the copy set aside "
                              "cannot be put back.")
        extra = json.loads(pair.playlists) if pair.playlists else {}
        derived, derived_aside = extra.get('derived_from'), extra.get('derived_to')
        moves, swapped, logged = _Moves(), False, False
        try:
            moves.move(source, target)
            for suffix in COMPANIONS:
                if os.path.isfile(source + suffix) and not os.path.lexists(target + suffix):
                    moves.move(source + suffix, target + suffix)
            if derived and derived_aside and os.path.isfile(self._place(derived_aside)) \
                    and not os.path.lexists(self._place(derived)):
                moves.move(self._place(derived_aside), self._place(derived))
            _swap_back_in_albums(self.dest, was, kept.path, extra.get('albums') or {})
            swapped = True
            _log_moves(self.dest, 'put-back', moves.done)
            logged = True
            self._save(pair, cleared, gone, was, derived)
        except Exception as exc:
            if swapped:
                _swap_in_albums(self.dest, was, kept.path)
            self._take_back(moves, logged)
            if isinstance(exc, ReviewError):
                raise
            raise ReviewError(f"{aside} could not be put back: {exc}") from exc
        gone.state = 'ok'
        _remove_empty_folders(self.dest, os.path.dirname(source))


class _Moves:
    """The file moves of one action, to take back if a later step fails."""

    def __init__(self) -> None:
        self.done: List[Tuple[str, str]] = []

    def move(self, source: str, target: str) -> None:
        _move(source, target)
        self.done.append((source, target))

    def undo(self) -> List[Tuple[str, str]]:
        """Move everything back; returns the moves back that worked."""
        back = []
        for source, target in reversed(self.done):
            try:
                _move(target, source)
                back.append((target, source))
            except (OSError, ReviewError):
                pass
        return back


# ---- album playlists -------------------------------------------------

def _album_files(dest: str) -> List[str]:
    albums = os.path.join(dest, ALBUMS_DIR)
    if not os.path.isdir(albums):
        return []
    return sorted(os.path.join(albums, name) for name in os.listdir(albums)
                  if name.endswith('.m3u8'))


def _read_lines(path: str) -> List[str]:
    with open(path, encoding='utf-8') as f:
        return [line.rstrip('\n') for line in f][1:]


def _write_lines(path: str, lines: List[str]) -> None:
    _write_whole(path, '\n'.join(['#EXTM3U'] + sorted(lines)) + '\n')


def _write_whole(path: str, text: str, newline: Optional[str] = '\n') -> None:
    """Put a text file in place whole: written beside it, then renamed. The
    line ends are the ones a run writes: \\n in a playlist, this system's own
    (newline=None) in albums.json."""
    partial = path + '.part'
    with open(partial, 'w', encoding='utf-8', newline=newline) as f:
        f.write(text)
    os.replace(partial, path)


def _swap_in_albums(dest: str, gone: str, kept: str) -> Dict[str, Any]:
    """Albums that listed the copy set aside list the copy kept. Returns what
    was changed: per playlist and per album, whether the kept copy was
    already listed there."""
    changed: Dict[str, Any] = {'playlists': {}, 'index': {}}
    gone_line, kept_line = '../' + gone, '../' + kept
    for path in _album_files(dest):
        lines = _read_lines(path)
        if gone_line not in lines:
            continue
        had_kept = kept_line in lines
        lines = [line for line in lines if line != gone_line]
        if not had_kept:
            lines.append(kept_line)
        _write_lines(path, lines)
        changed['playlists'][os.path.basename(path)] = had_kept
    index_path = os.path.join(dest, ALBUMS_DIR, 'albums.json')
    if os.path.isfile(index_path):
        with open(index_path, encoding='utf-8') as f:
            index = json.load(f)
        touched = False
        for album, paths in index.items():
            if gone not in paths:
                continue
            had_kept = kept in paths
            paths = [p for p in paths if p != gone]
            if not had_kept:
                paths.append(kept)
            index[album] = sorted(paths)
            changed['index'][album] = had_kept
            touched = True
        if touched:
            _write_whole(index_path, json.dumps(index, indent=2, ensure_ascii=False),
                         newline=None)
    return changed


def _swap_back_in_albums(dest: str, gone: str, kept: str, changed: Dict[str, Any]) -> None:
    """Undo _swap_in_albums from what it returned."""
    gone_line, kept_line = '../' + gone, '../' + kept
    for name, had_kept in (changed.get('playlists') or {}).items():
        path = os.path.join(dest, ALBUMS_DIR, os.path.basename(name))
        if not os.path.isfile(path):
            continue
        lines = _read_lines(path)
        if not had_kept:
            lines = [line for line in lines if line != kept_line]
        if gone_line not in lines:
            lines.append(gone_line)
        _write_lines(path, lines)
    index_path = os.path.join(dest, ALBUMS_DIR, 'albums.json')
    albums = changed.get('index') or {}
    if albums and os.path.isfile(index_path):
        with open(index_path, encoding='utf-8') as f:
            index = json.load(f)
        for album, had_kept in albums.items():
            paths = index.get(album)
            if paths is None:
                continue
            if not had_kept:
                paths = [p for p in paths if p != kept]
            if gone not in paths:
                paths.append(gone)
            index[album] = sorted(paths)
        _write_whole(index_path, json.dumps(index, indent=2, ensure_ascii=False),
                     newline=None)


def _remove_empty_folders(dest: str, folder: str) -> None:
    """Remove folder if it is empty, then its parents, up to (not including)
    dest. Only empty folders can be removed this way."""
    root = os.path.normcase(os.path.abspath(dest))
    current = os.path.abspath(folder)
    while os.path.normcase(current) != root and os.path.normcase(current).startswith(root):
        try:
            os.rmdir(current)
        except OSError:
            break
        current = os.path.dirname(current)
