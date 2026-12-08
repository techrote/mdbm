#!/usr/bin/env python3
"""MDBM — a cell-composited Markdown workspace; sole runtime source file.

Python 3.11+. See docs/SECURITY_MODEL.md before changing trust boundaries.
Terminal I/O and physical screen diff: prompt_toolkit. Cells/hits/state: MDBM.
"""
from __future__ import annotations

# =============================================================================
# 1. Bootstrap, imports, constants and immutable value objects
# =============================================================================
import argparse
import asyncio
import base64
import binascii
import bisect
import codecs
import collections
import concurrent.futures
import contextlib
import copy
import dataclasses
import enum
import errno
import functools
import hashlib
import http.client
import heapq
import importlib.metadata
import io
import json
import math
import os
import posixpath
import re
import select
import signal
import socket
import ssl
import stat
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import tomllib
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import uuid
import webbrowser
from array import array
from dataclasses import dataclass, field, replace
from pathlib import Path, PurePosixPath
from types import MappingProxyType
from typing import Any, Callable, Iterable, Iterator, Mapping, Sequence

try:
    import regex
    from wcwidth import wcswidth
    from markdown_it import MarkdownIt
    from markdown_it.rules_block.state_block import StateBlock as MarkdownBlockState
    from markdown_it.rules_inline.state_inline import StateInline as MarkdownInlineState
    from markdown_it.token import Token as MarkdownToken
    from pygments import lex
    from pygments.lexers import get_lexer_by_name, TextLexer
    from pygments.token import Token
    from prompt_toolkit.application import Application
    from prompt_toolkit.data_structures import Point
    from prompt_toolkit.key_binding import KeyBindings
    from prompt_toolkit.keys import Keys
    from prompt_toolkit.layout import Layout, Window
    from prompt_toolkit.layout.controls import UIControl, UIContent
    from prompt_toolkit.mouse_events import MouseButton, MouseEventType, MouseModifier
    from prompt_toolkit.output import ColorDepth
    from prompt_toolkit.styles import Style as PTStyle
except ImportError as exc:
    raise SystemExit(
        'MDBM dependency missing: ' + ascii(str(exc)) + '\n'
        'Install with: python -m pip install -r requirements.txt'
    ) from None

try:
    from mdit_py_plugins.footnote import footnote_plugin
    from mdit_py_plugins.tasklists import tasklists_plugin
    HAVE_MDIT_PLUGINS = True
except ImportError:
    # Offline bootstrap fallback. The declared release dependencies remain required.
    HAVE_MDIT_PLUGINS = False

try:
    from send2trash import send2trash
except ImportError:
    send2trash = None

VERSION = '1.0.0a5'
APP_DIR = Path(__file__).resolve().parent


def find_data_directory(directory: Path) -> Path:
    """Find this installation's data in source, target or wheel layouts.

    A user/prefix installation need not put data beneath ``sys.prefix``.
    Wheel metadata records the installed location; pip's ``--target`` layout
    is checked directly because its relocated RECORD paths may be stale.
    """
    candidates = [directory, directory/'share'/'mdbm']
    try:
        distribution = importlib.metadata.distribution('mdbm-workspace')
        for entry in distribution.files or ():
            if entry.parts[-3:] == ('share', 'mdbm', 'mdbm.conf'):
                candidates.append(Path(distribution.locate_file(entry)).parent)
    except (importlib.metadata.PackageNotFoundError, OSError, ValueError):
        pass
    candidates.append(Path(sys.prefix)/'share'/'mdbm')
    for candidate in candidates:
        if (candidate/'mdbm.conf').is_file() and (candidate/'themes').is_dir():
            return candidate.resolve()
    return candidates[-1]


DATA_DIR = find_data_directory(APP_DIR)
MAX_THEME_BYTES = 1024 * 1024
MAX_THEME_OBJECTS = 4096
MAX_STRING_BYTES = 16384
MAX_ART_CELLS = 262144
MAX_DEPTH = 16
MAX_UNDO_BYTES = 32 * 1024 * 1024
MAX_UNDO_STEPS = 512
MAX_OPEN_DOCUMENTS = 32
MAX_DOCUMENT_MATCHES = 200
MAX_PARSE_CACHE_DOCUMENTS = 4
MAX_LINE_GEOMETRIES = 64
MAX_LINE_CHECKPOINTS = 8192
MAX_DOCUMENT_CHECKPOINTS = 32768
LINE_CHECKPOINT_STRIDE = 256
MAX_PARSE_CACHE_CHARS = 8 * 1024 * 1024
SEARCH_CHUNK_CHARS = 64 * 1024
MAX_PREVIEW_ROWS = 300000
MAX_PARSE_TOKENS = 500000
MAX_PARSE_LINES = 500000
NAME_RE = re.compile(r'^[a-z][a-z0-9_.-]{0,63}$')
COLOUR_RE = re.compile(r'^#[0-9a-fA-F]{6}$')
BIDI = frozenset('\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069')
GRAPHEMES = regex.compile(r'\X')


class MDBMError(Exception):
    """A sanitized user-facing failure, never a terminal escape channel."""


class ThemeError(MDBMError):
    pass


class PathError(MDBMError):
    pass


class ConflictError(MDBMError):
    pass


class Tile(str, enum.Enum):
    FILESYSTEM = 'filesystem'
    CONTENTS = 'contents'
    EDIT = 'edit'
    VIEW = 'view'


@dataclass(frozen=True, slots=True)
class Rect:
    x: int
    y: int
    w: int
    h: int

    @property
    def right(self) -> int:
        return self.x + self.w

    @property
    def bottom(self) -> int:
        return self.y + self.h

    def contains(self, x: int, y: int) -> bool:
        return self.x <= x < self.right and self.y <= y < self.bottom

    def inset(self, n: int = 1) -> Rect:
        return Rect(self.x + n, self.y + n, max(0, self.w - 2*n), max(0, self.h - 2*n))

    def intersect(self, other: Rect) -> Rect:
        x, y = max(self.x, other.x), max(self.y, other.y)
        return Rect(x, y, max(0, min(self.right, other.right)-x),
                    max(0, min(self.bottom, other.bottom)-y))

    def clamp_point(self, x: int, y: int) -> tuple[int, int]:
        return (max(self.x, min(self.right-1, x)), max(self.y, min(self.bottom-1, y)))


@dataclass(frozen=True, slots=True)
class Ink:
    fg: str | None = None
    bg: str | None = None
    bold: bool = False
    italic: bool = False
    underline: bool = False
    dim: bool = False
    strike: bool = False
    mono_reverse: bool = False  # host-only: not accepted by theme style schema

    @functools.lru_cache(maxsize=8192)
    def ptk(self, depth: str = 'truecolour') -> str:
        parts: list[str] = []
        if depth != 'mono':
            if self.fg:
                parts.append('fg:' + quantize(self.fg, depth))
            if self.bg:
                parts.append('bg:' + quantize(self.bg, depth))
        for key in ('bold', 'italic', 'underline', 'dim', 'strike'):
            if getattr(self, key):
                parts.append(key)
        if depth=='mono' and self.mono_reverse: parts.append('reverse')
        return ' '.join(parts)


@dataclass(frozen=True, slots=True)
class Cell:
    glyph: str = ' '
    ink: Ink = Ink()
    plane: int = 0
    continuation: bool = False


@dataclass(frozen=True, slots=True)
class Hit:
    rect: Rect
    command: str
    payload: Any = None
    tile: Tile | None = None
    role: str = 'control'
    z: int = 0
    current: Callable[[],bool] | None = field(default=None,compare=False,repr=False)


@dataclass(frozen=True, slots=True)
class DisplayUnit:
    glyph: str
    start: int
    end: int
    width: int


@dataclass(frozen=True, slots=True)
class LayoutState:
    left_visible: bool = True
    right_visible: bool = True
    edit_visible: bool = True
    view_visible: bool = True
    left_tile: Tile = Tile.FILESYSTEM
    view_first: bool = True
    left_ratio: float = .30
    view_ratio: float = .50
    focus: Tile = Tile.EDIT

    def visible(self) -> tuple[Tile, ...]:
        tiles: list[Tile] = []
        if self.left_visible:
            tiles.append(self.left_tile)
        if self.right_visible:
            order = (Tile.VIEW, Tile.EDIT) if self.view_first else (Tile.EDIT, Tile.VIEW)
            tiles = ([self.left_tile] if self.left_visible else []) + [
                t for t in order if (self.view_visible if t == Tile.VIEW else self.edit_visible)]
        return tuple(tiles)


@dataclass(slots=True)
class TileMemory:
    scroll: int = 0
    scroll_x: int = 0
    row: int = 0
    filter: str = ''
    expanded: set[str] = field(default_factory=lambda: {'.'})


@dataclass(frozen=True, slots=True)
class Geometry:
    viewport: Rect
    workspace: Rect
    tiles: Mapping[Tile, Rect]
    contents: Mapping[Tile, Rect]
    dividers: Mapping[str, Rect]
    slots: Mapping[str, tuple[Rect, ...]]
    compact: bool
    margins: tuple[int, int, int, int]
    band: int


@dataclass(frozen=True, slots=True)
class Span:
    text: str
    role: str = 'text'
    link: str = ''
    bold: bool = False
    italic: bool = False
    strike: bool = False


# =============================================================================
# 2. Safe Unicode conversion, colours and bounded cell composition
# =============================================================================

def unsafe_codepoint(ch: str, allow_layout: bool = False) -> bool:
    n = ord(ch)
    if allow_layout and ch in '\n\t\r':
        return False
    return (n < 32 or 0x7f <= n <= 0x9f or 0xd800 <= n <= 0xdfff or ch in BIDI
            or (unicodedata.category(ch) == 'Cf' and ch not in '\u200c\u200d'))


@functools.lru_cache(maxsize=32768)
def _short_glyph_width(glyph: str) -> int:
    return wcswidth(glyph)


def glyph_width(glyph: str) -> int:
    # A single adversarial grapheme can contain megabytes of combining marks.
    # Entry-count limits alone must not retain those strings in a global LRU.
    return _short_glyph_width(glyph) if len(glyph)<=64 else wcswidth(glyph)


@functools.lru_cache(maxsize=8192)
def _render_glyph(g: str, ascii_only: bool) -> tuple[str,int]:
    if (any(unsafe_codepoint(c) for c in g) or '\u200d' in g or '\u200c' in g
            or any(0x1f1e6 <= ord(c) <= 0x1f1ff for c in g)):
        return ('?' if ascii_only else '�'),1
    if ascii_only and any(ord(c)>126 for c in g): return '?',1
    width=glyph_width(g)
    if width==0:
        shown='?' if ascii_only else '◌'+g
        return shown,max(1,glyph_width(shown))
    if width<0 or width>2: return ('?' if ascii_only else '�'),1
    return g,width


def display_units(text: str, ascii_only: bool = False, tab_size: int = 4,
                  column: int = 0, *, start: int = 0, end: int | None = None,
                  origin: int = 0) -> Iterator[DisplayUnit]:
    """Source offsets survive replacement, tab expansion and grapheme grouping."""
    for match in GRAPHEMES.finditer(text,start,len(text) if end is None else end):
        g = match.group()
        if g == '\t':
            width = tab_size - column % tab_size
            shown = ' ' * width
        else:
            # PTK's replacement policy is unchanged, including ZWJ/flags.
            render=_render_glyph if len(g)<=64 else _render_glyph.__wrapped__
            shown,width=render(g,ascii_only)
        yield DisplayUnit(shown, match.start()-origin, match.end()-origin, width)
        column += width


def display_text(value: Any, ascii_only: bool = False, limit: int = 16384) -> str:
    return ''.join(u.glyph for u in display_units(str(value)[:limit], ascii_only))


def clean_paste(text: str) -> str:
    text = text.replace('\r\n', '\n').replace('\r', '\n')
    return ''.join(c for c in text if not unsafe_codepoint(c, allow_layout=True))


# Deliberately not shlex: a terminal drop is pasted text, not a shell command.
# Reject ambiguous syntax rather than importing shell quoting/expansion semantics.
def parse_terminal_paths(payload: str) -> list[str] | None:
    """Parse conservative bracketed-paste file paths, without filesystem I/O.

    Only a single unquoted path, individually quoted paths, or explicit lines
    of paths are recognized. Unquoted POSIX backslash-space is supported;
    every other unquoted escape is refused. Windows backslashes are literal.
    """
    if not isinstance(payload,str) or not payload or len(payload)>16384:
        return None
    data=payload.replace('\r\n','\n')
    if any(ch!='\n' and unsafe_codepoint(ch) for ch in data):
        return None
    data=data.strip(' \n')
    if not data: return None

    result: list[str]=[]
    for line in data.split('\n'):
        line=line.strip(' ')
        if not line: return None
        parts: list[tuple[str,bool]]=[]
        if line[0] in ('"',"'"):
            index=0
            while index<len(line):
                while index<len(line) and line[index]==' ': index+=1
                if index==len(line): break
                if line[index] not in ('"',"'"): return None
                quote=line[index]; index+=1
                end=line.find(quote,index)
                if end<0 or end==index: return None
                parts.append((line[index:end],True))
                index=end+1
                if index<len(line) and line[index]!=' ': return None
        else:
            if '"' in line or "'" in line: return None
            # Unescaped spaces are ambiguous in POSIX path lists: require
            # quoting or backslash-space, except for Windows drive paths.
            if not re.match(r'^[A-Za-z]:[\\/]',line) and ' ' in line.replace('\\ ',''):
                return None
            # Drive paths must retain backslashes; POSIX backslash-space is
            # the only unquoted escape accepted.
            if re.match(r'^[A-Za-z]:[\\/]',line):
                parts.append((line,False))
            else:
                chars=[]; index=0
                while index<len(line):
                    if line[index]=='\\':
                        if index+1>=len(line) or line[index+1]!=' ':
                            return None
                        chars.append(' '); index+=2
                    else:
                        chars.append(line[index]); index+=1
                parts.append((''.join(chars),False))
        for path,quoted in parts:
            if not path or len(path)>4096: return None
            # A lone word is indistinguishable from a Vim command/text paste.
            # An explicit quote or a path marker is necessary for ingress.
            if not quoted and not any(mark in path for mark in ('/','\\','.')):
                return None
            # No shell operators, substitutions, interpolations or globs.
            if any(ch in '$|&;<>*?{}[]()!%~^#' or ord(ch)==96 for ch in path):
                return None
            # Refuse URI schemes (mailto:, smb:, file:, custom:, etc.).
            # A true absolute Windows drive path is the only colon prefix
            # admitted; SafeFiles still validates the workspace root.
            if '://' in path or (re.match(r'^[A-Za-z][A-Za-z0-9+.-]*:',path)
                    and not re.match(r'^[A-Za-z]:[\\/]',path)):
                return None
            if path.startswith('-'): return None
            result.append(path)
            if len(result)>MAX_OPEN_DOCUMENTS: return None
    return result or None


def width_of(text: str, ascii_only: bool = False, tab_size: int = 4,
             *, limit: int | None = None) -> int:
    # Printable ASCII is already one terminal cell per source character. Keep
    # controls, tabs, combining text and wide glyphs on the grapheme-aware path.
    if text.isascii() and text.isprintable(): return len(text)
    if limit is not None:
        total=0
        for unit in display_units(text,ascii_only,tab_size):
            total+=unit.width
            if total>limit: break
        return total
    return sum(u.width for u in display_units(text, ascii_only, tab_size))


def fit_cells(text: str, max_width: int, ascii_only: bool = False) -> str:
    """Return display-safe text clipped to a cell budget, with a visible ellipsis."""
    max_width=max(0,int(max_width))
    if max_width==0: return ''
    value=display_text(text,ascii_only)
    if width_of(value,ascii_only)<=max_width: return value
    marker='...' if ascii_only and max_width>=3 else '.' if ascii_only else '…'
    marker_width=width_of(marker,ascii_only)
    if marker_width>max_width: return ''
    out=[]; used=0; room=max_width-marker_width
    for unit in display_units(value,ascii_only):
        if used+unit.width>room: break
        out.append(unit.glyph); used+=unit.width
    return ''.join(out)+marker


def cell_to_offset(text: str, column: int, ascii_only: bool = False, tab_size: int = 4) -> int:
    if text.isascii() and text.isprintable():
        return max(0,min(len(text),int(column+.5)))
    x = 0
    for u in display_units(text, ascii_only, tab_size):
        if column < x + u.width:
            return u.start if column - x < u.width / 2 else u.end
        x += u.width
    return len(text)


ANSI16 = ('#000000', '#800000', '#008000', '#808000', '#000080', '#800080', '#008080',
          '#c0c0c0', '#808080', '#ff0000', '#00ff00', '#ffff00', '#0000ff', '#ff00ff',
          '#00ffff', '#ffffff')
ANSI256 = ANSI16 + tuple(f'#{r:02x}{g:02x}{b:02x}' for r in (0,95,135,175,215,255)
                        for g in (0,95,135,175,215,255) for b in (0,95,135,175,215,255)) + tuple(
                            f'#{v:02x}{v:02x}{v:02x}' for v in range(8,239,10))


def rgb(colour: str) -> tuple[int, int, int]:
    return tuple(int(colour[i:i+2], 16) for i in (1,3,5))  # type: ignore[return-value]


@functools.lru_cache(maxsize=4096)
def quantize(colour: str, depth: str) -> str:
    if depth not in ('16', '256'):
        return colour
    value = rgb(colour)
    choices = ANSI16 if depth == '16' else ANSI256
    return min(choices, key=lambda c: sum((a-b)**2 for a,b in zip(value, rgb(c))))


@functools.lru_cache(maxsize=4096)
def relative_luminance(colour: str) -> float:
    """Linear sRGB luminance used for resolved text-contrast checks."""
    channels=[channel/255 for channel in rgb(colour)]
    linear=[channel/12.92 if channel<=.04045 else ((channel+.055)/1.055)**2.4
            for channel in channels]
    return .2126*linear[0]+.7152*linear[1]+.0722*linear[2]


def contrast_ratio(foreground: str, background: str) -> float:
    low,high=sorted((relative_luminance(foreground),relative_luminance(background)))
    return (high+.05)/(low+.05)


def noise32(x: int, y: int, seed: int = 0) -> int:
    v = ((x*0x1f123bb5) ^ (y*0x5f356495) ^ seed) & 0xffffffff
    v ^= v >> 16
    v = v * 0x7feb352d & 0xffffffff
    v ^= v >> 15
    v = v * 0x846ca68b & 0xffffffff
    return (v ^ (v >> 16)) & 0xffffffff


class Canvas:
    """Cell grid with a budgeted decorative plane and unoccludable host planes."""
    def __init__(self, width: int, height: int, ink: Ink = Ink(), budget: int = 200000):
        self.width, self.height = max(1,width), max(1,height)
        self.bounds = Rect(0,0,self.width,self.height)
        self.cells = [Cell(' ',ink)] * (self.width*self.height)
        self.operations = 0
        self.budget = budget
        self.budget_exhausted = False

    def get(self, x: int, y: int) -> Cell:
        if not self.bounds.contains(x,y):
            return Cell()
        return self.cells[y*self.width+x]

    def put(self, x: int, y: int, glyph: str, ink: Ink, plane: int = 0,
            mode: str = 'replace', opacity: float = 1.0, seed: int = 0) -> None:
        if not self.bounds.contains(x,y):
            return
        if plane == 0:
            if self.operations >= self.budget:
                self.budget_exhausted = True
                return
            self.operations += 1
        width = glyph_width(glyph)
        if width not in (1,2) or x+width > self.width:
            return
        i = y*self.width+x
        old = self.cells[i]
        if old.plane > plane or (width == 2 and self.cells[i+1].plane > plane):
            return
        if opacity < 1 and noise32(x,y,seed) / 0xffffffff >= opacity:
            return
        if mode in ('transparent-cell','underlay') and glyph == ' ':
            return
        if mode == 'underlay' and old.glyph != ' ':
            return
        if mode == 'mask':
            if glyph == ' ':
                return
            glyph, width = old.glyph or ' ', 1 if old.continuation else max(1,glyph_width(old.glyph))
            ink = old.ink
        elif mode == 'glyph-only':
            ink = old.ink
        elif mode == 'foreground-only':
            glyph, width = old.glyph or ' ', 1 if old.continuation else max(1,glyph_width(old.glyph))
            ink = replace(old.ink, fg=ink.fg)
        elif mode == 'background-only':
            glyph, width = old.glyph or ' ', 1 if old.continuation else max(1,glyph_width(old.glyph))
            ink = replace(old.ink, bg=ink.bg)
        elif mode == 'dither-blend' and (x + y) % 2:
            return
        # Never leave a dangling half of a previously drawn wide grapheme.
        if old.continuation and x > 0 and self.cells[i-1].plane <= plane:
            self.cells[i-1] = Cell(' ', self.cells[i-1].ink, plane)
        if not old.continuation and glyph_width(old.glyph) == 2 and x+1 < self.width:
            if self.cells[i+1].plane <= plane:
                self.cells[i+1] = Cell(' ',old.ink,plane)
        if width == 2 and not self.cells[i+1].continuation:
            nxt = self.cells[i+1]
            if glyph_width(nxt.glyph) == 2 and x+2 < self.width and self.cells[i+2].plane <= plane:
                self.cells[i+2] = Cell(' ',nxt.ink,plane)
        self.cells[i] = Cell(glyph,ink,plane)
        if width == 2:
            self.cells[i+1] = Cell('',ink,plane,True)

    def fill(self, rect: Rect, ink: Ink, glyph: str = ' ', plane: int = 10) -> None:
        r = rect.intersect(self.bounds)
        for y in range(r.y,r.bottom):
            for x in range(r.x,r.right):
                self.put(x,y,glyph,ink,plane)

    def text(self, x: int, y: int, text: str, ink: Ink, plane: int = 10,
             clip: Rect | None = None, ascii_only: bool = False) -> int:
        clip = self.bounds if clip is None else clip.intersect(self.bounds)
        start = x
        if not clip.y <= y < clip.bottom:
            return x
        for u in display_units(text,ascii_only):
            if x >= clip.right:
                break
            if x >= clip.x and x+u.width <= clip.right:
                if len(u.glyph) > 1 and u.glyph.isspace():
                    for dx in range(u.width):
                        self.put(x+dx,y,' ',ink,plane)
                else:
                    self.put(x,y,u.glyph,ink,plane)
            x += u.width
        return x - start

    def box(self, rect: Rect, ink: Ink, plane: int = 20, ascii_only: bool = False) -> None:
        if rect.w < 2 or rect.h < 2:
            return
        h,v,tl,tr,bl,br = ('-','|','+','+','+','+') if ascii_only else ('─','│','┌','┐','└','┘')
        for x in range(rect.x+1,rect.right-1):
            self.put(x,rect.y,h,ink,plane); self.put(x,rect.bottom-1,h,ink,plane)
        for y in range(rect.y+1,rect.bottom-1):
            self.put(rect.x,y,v,ink,plane); self.put(rect.right-1,y,v,ink,plane)
        for x,y,g in ((rect.x,rect.y,tl),(rect.right-1,rect.y,tr),
                      (rect.x,rect.bottom-1,bl),(rect.right-1,rect.bottom-1,br)):
            self.put(x,y,g,ink,plane)

    def line_fragments(self, y: int, depth: str) -> list[tuple[str,str]]:
        fragments: list[tuple[str,str]] = []
        style, chars = None, []
        for cell in self.cells[y*self.width:(y+1)*self.width]:
            if cell.continuation:
                continue
            value = cell.ink.ptk(depth)
            if value != style and chars:
                fragments.append((style or '', ''.join(chars))); chars = []
            style = value
            chars.append(cell.glyph)
        if chars:
            fragments.append((style or '', ''.join(chars)))
        return fragments

    def plain(self) -> str:
        return '\n'.join(''.join(c.glyph for c in self.cells[y*self.width:(y+1)*self.width]
                                 if not c.continuation) for y in range(self.height))

    def digest(self) -> str:
        h = hashlib.sha256()
        for c in self.cells:
            h.update((c.glyph+'\0'+c.ink.ptk()+'\0'+str(c.plane)+'\n').encode('utf-8'))
        return h.hexdigest()

    def changed(self, old: Canvas | None) -> int:
        if old is None or (old.width,old.height) != (self.width,self.height):
            return len(self.cells)
        return sum(a != b for a,b in zip(self.cells,old.cells))


# =============================================================================
# 3. Closed operational configuration and functional layout reducer
# =============================================================================
DEFAULT_CONFIG: dict[str, Any] = {
    'schema': 'mdbm-config/1.0',
    'application': {'root': '.', 'state_directory': '.mdbm', 'max_file_mib': 16},
    'layout': {'left_visible':True, 'right_visible':True, 'edit_visible':True,
               'view_visible':True, 'left_tile':'filesystem', 'view_first':True,
               'left_ratio':.30, 'view_ratio':.50, 'min_width':12, 'min_height':3},
    'artspace': {'outer':[4,4,4,4], 'maximum':[12,12,12,12], 'border_extra':0,
                 'divider_extra':0, 'spacer_extra':0, 'band_maximum':4},
    'input': {'profile':'standard', 'tab_size':4, 'double_click_ms':400,
              'submenu_delay_ms':250},
    'bindings': {},
    'appearance': {'theme':'neon-circuitry', 'theme_directories':['themes'],
                   'immersive':False, 'seed':-1, 'motion':'normal'},
    'capabilities': {'colour_depth':'auto', 'unicode':True, 'mouse':True,
                     'terminal_focus':True},
    'accessibility': {'high_contrast':False,'reduced_motion':False,'ascii_only':False},
    'scripts': {'allowlist':[], 'max_output_kib':256},
    'session': {'restore':True, 'recovery_seconds':5, 'save_seconds':5,
                'parse_debounce_ms':150, 'fps':12, 'paint_budget':200000},
}
RANGES = {
    ('application','max_file_mib'):(1,64),
    ('layout','left_ratio'):(.1,.9),('layout','view_ratio'):(.1,.9),
    ('layout','min_width'):(8,80),('layout','min_height'):(2,20),
    ('artspace','border_extra'):(0,8),('artspace','divider_extra'):(0,8),
    ('artspace','spacer_extra'):(0,8),('artspace','band_maximum'):(0,12),
    ('input','tab_size'):(1,8),('input','double_click_ms'):(150,700),
    ('input','submenu_delay_ms'):(100,800),('appearance','seed'):(-1,2**32-1),
    ('scripts','max_output_kib'):(16,1024),('session','recovery_seconds'):(1,300),
    ('session','save_seconds'):(1,300),('session','parse_debounce_ms'):(30,2000),
    ('session','fps'):(1,30),('session','paint_budget'):(10000,2000000),
}
CHOICES = {
    ('layout','left_tile'):{'filesystem','contents'},
    ('input','profile'):{'standard','vim'},
    ('appearance','motion'):{'off','reduced','normal','high'},
    ('capabilities','colour_depth'):{'auto','truecolour','256','16','mono'},
}


@dataclass(slots=True)
class Config:
    data: dict[str,Any]
    base: Path
    diagnostics: list[str] = field(default_factory=list)

    def get(self, section: str, key: str) -> Any:
        return self.data[section][key]

    def path(self, section: str, key: str) -> Path:
        p = Path(self.get(section,key)).expanduser()
        return p if p.is_absolute() else self.base/p

    @property
    def ascii(self) -> bool:
        return self.get('accessibility','ascii_only') or not self.get('capabilities','unicode')

    @property
    def motion(self) -> str:
        motion = self.get('appearance','motion')
        return 'reduced' if motion != 'off' and self.get('accessibility','reduced_motion') else motion

    @property
    def depth(self) -> str:
        depth = self.get('capabilities','colour_depth')
        if depth != 'auto':
            return depth
        if 'NO_COLOR' in os.environ:
            return 'mono'
        if os.environ.get('COLORTERM','').lower() in ('truecolor','24bit') or os.environ.get('WT_SESSION'):
            return 'truecolour'
        return '256'


def read_regular_bytes(path: Path, limit: int) -> bytes:
    """Bound resource reads and refuse special files before they can stall startup.

    Normal symlinked config/theme files remain supported. POSIX nonblocking
    open plus the opened descriptor's type check closes a stat-to-FIFO race.
    """
    if not stat.S_ISREG(path.stat().st_mode):
        raise PathError('Only regular files can be read as configuration or themes.')
    flags=os.O_RDONLY | getattr(os,'O_BINARY',0)
    if os.name=='posix': flags|=getattr(os,'O_NONBLOCK',0)
    descriptor=os.open(path,flags)
    with os.fdopen(descriptor,'rb') as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise PathError('Only regular files can be read as configuration or themes.')
        return stream.read(limit)


def load_config(path: Path | None = None, raw: Mapping[str,Any] | None = None) -> Config:
    path = path or APP_DIR/'mdbm.conf'
    data = copy.deepcopy(DEFAULT_CONFIG)
    out = Config(data,path.absolute().parent)
    if raw is None:
        try:
            content = read_regular_bytes(path,MAX_THEME_BYTES+1)
            if len(content) > MAX_THEME_BYTES:
                raise MDBMError('configuration exceeds 1 MiB')
            raw = tomllib.loads(content.decode('utf-8'))
        except FileNotFoundError:
            out.diagnostics.append('Configuration not found; safe defaults are active.')
            return out
        except (OSError,ValueError,RecursionError,MDBMError) as exc:
            out.diagnostics.append('Configuration ignored: '+display_text(exc))
            return out
    if raw.get('schema') != 'mdbm-config/1.0':
        out.diagnostics.append('Unsupported configuration schema; safe defaults are active.')
        return out
    for section, values in raw.items():
        if section == 'schema':
            continue
        if section not in data or not isinstance(values,dict):
            out.diagnostics.append(f'Unknown or invalid configuration section: {display_text(section)}')
            continue
        if section == 'bindings':
            if len(values) > 128:
                out.diagnostics.append('Too many bindings; custom bindings ignored.')
            else:
                for key,value in values.items():
                    if isinstance(value,str) and len(key) <= 64 and NAME_RE.fullmatch(value):
                        data[section][key] = value
                    else:
                        out.diagnostics.append('Invalid binding: '+display_text(key))
            continue
        for key,value in values.items():
            if key not in data[section]:
                out.diagnostics.append(f'Unknown config key: {section}.{display_text(key)}')
                continue
            default = DEFAULT_CONFIG[section][key]
            good = True
            if type(default) is bool:
                good = type(value) is bool
            elif type(default) is int:
                good = type(value) is int
            elif type(default) is float:
                good = type(value) in (int,float) and math.isfinite(value)
            elif isinstance(default,str):
                good = isinstance(value,str) and len(value) <= 4096 and not any(unsafe_codepoint(c) for c in value)
            elif isinstance(default,list):
                good = isinstance(value,list) and len(value) <= 128
                if good and key in ('outer','maximum'):
                    good = len(value)==4 and all(type(v) is int and 0<=v<=40 for v in value)
                elif good:
                    good = all(isinstance(v,str) and len(v)<=4096 and not any(unsafe_codepoint(c) for c in v) for v in value)
            if good and (section,key) in RANGES:
                lo,hi = RANGES[section,key]
                good = lo<=value<=hi
            if good and (section,key) in CHOICES:
                good = value in CHOICES[section,key]
            if good:
                data[section][key] = value
            else:
                out.diagnostics.append(f'Invalid {section}.{key}; using {default!r}.')
    return out


def initial_layout(config: Config) -> LayoutState:
    values = {k:config.data['layout'][k] for k in dataclasses.asdict(LayoutState()) if k != 'focus'}
    values['left_tile'] = Tile(values['left_tile'])
    return LayoutState(**values)


def reduce_layout(state: LayoutState, action: str, value: Any = None) -> LayoutState:
    if action == 'restore':
        state = replace(state,left_visible=True,right_visible=True,edit_visible=True,view_visible=True,
                        focus=Tile.EDIT)
    elif action == 'focus':
        tile = Tile(value)
        if tile in (Tile.FILESYSTEM,Tile.CONTENTS):
            state = replace(state,left_visible=True,left_tile=tile,focus=tile)
        else:
            state = replace(state,right_visible=True,focus=tile,
                            **{('edit_visible' if tile == Tile.EDIT else 'view_visible'):True})
    elif action == 'switch-left':
        tile = Tile.CONTENTS if state.left_tile==Tile.FILESYSTEM else Tile.FILESYSTEM
        state = replace(state,left_tile=tile,focus=tile if state.focus in (Tile.CONTENTS,Tile.FILESYSTEM) else state.focus)
    elif action == 'swap':
        state = replace(state,view_first=not state.view_first)
    elif action in ('left_visible','right_visible','edit_visible','view_visible'):
        state = replace(state,**{action: not getattr(state,action) if value is None else bool(value)})
    elif action == 'hide':
        tile = Tile(value)
        key = 'left_visible' if tile in (Tile.FILESYSTEM,Tile.CONTENTS) else f'{tile.value}_visible'
        state = replace(state,**{key:False})
    elif action in ('left_ratio','view_ratio'):
        state = replace(state,**{action:max(.1,min(.9,float(value)))})
    visible = state.visible()
    if visible and state.focus not in visible:
        state = replace(state,focus=visible[0])
    return state

# =============================================================================
# 4. Strict, data-only theme compiler and deterministic decorative programs
# =============================================================================
STATES = frozenset('focused active previous hover pressed selected disabled dirty caution destructive busy success warning error'.split())
CUES = frozenset('startup focus-change tile-show tile-hide tile-swap file-activate dirty-change save-success save-failure mode-change menu-open menu-close no-context-actions'.split()) | frozenset(f'user-{i}' for i in range(1,9))
SLOTS = frozenset({'outer','divider','divider.vertical','divider.horizontal','spacer','behind-content'} | {f'tile.{t.value}.chrome' for t in Tile})
PATTERN_KINDS = frozenset('tile stripe checker hatch grid scanline dither scatter noise vignette bands dropout slice-displacement fragmentation colour-channel-offset rails ladders stepped-path brackets connectors'.split())
MODES = frozenset('replace underlay glyph-only foreground-only background-only mask transparent-cell dither-blend'.split())
THEME_ROOT_KEYS = frozenset('schema id name description extends seed seed_mode fps palette ramps styles geometry glyphs art motifs patterns masks layers animations rules variants fallbacks'.split())
STYLE_KEYS = frozenset('fg bg bold italic underline dim strike extends'.split())
LAYER_KEYS = frozenset('id slot art pattern motif style mode offset repeat opacity mask visible family transform fit frame_insets'.split())
RULE_PROPERTIES = frozenset('style opacity density offset visible phase mask_threshold palette_phase'.split())
TRACK_PROPERTIES = frozenset('glyph_frame style palette_phase pattern_phase offset density mask_threshold visibility'.split())
# Spatial/shape animation can run at the theme frame cadence. Potentially flash-like
# whole-style/palette/visibility changes remain capped at two transitions per second.
FLASH_TRACK_PROPERTIES = frozenset({'style','palette_phase','visibility'})
BASE_PALETTE = {'paper':'#10151e','ink':'#d8e3ec','muted':'#718299','accent':'#6dcbd1',
                'frame':'#466374','code':'#dbbd8a','heading':'#a4dacf','link':'#82bef7',
                'warning':'#f1c26f','error':'#ff9b99'}
BASE_STYLES = {
    'background':{'fg':'@palette.ink','bg':'@palette.paper'},
    'text':{'fg':'@palette.ink','bg':'@palette.paper'},
    'muted':{'fg':'@palette.muted','bg':'@palette.paper'},
    'border':{'fg':'@palette.frame','bg':'@palette.paper'},
    'title':{'fg':'@palette.accent','bg':'@palette.paper','bold':True},
    'accent':{'fg':'@palette.accent','bg':'@palette.paper'},
    'code':{'fg':'@palette.code','bg':'@palette.paper'},
    'heading':{'fg':'@palette.heading','bg':'@palette.paper','bold':True},
    'link':{'fg':'@palette.link','bg':'@palette.paper','underline':True},
    'quote':{'fg':'@palette.muted','bg':'@palette.paper','italic':True},
    'table':{'fg':'@palette.ink','bg':'@palette.paper'},
    'diagnostic':{'fg':'@palette.warning','bg':'@palette.paper'},
    'tree':{'fg':'@palette.ink','bg':'@palette.paper'},
    'gutter':{'fg':'@palette.muted','bg':'@palette.paper'},
    'status':{'fg':'@palette.ink','bg':'@palette.paper'},
    'keyword':{'fg':'@palette.accent','bold':True},
    'string':{'fg':'@palette.heading'}, 'number':{'fg':'@palette.code'},
    'comment':{'fg':'@palette.muted','italic':True},
    'footnote-ref':{'extends':'link'},
    'footnote-heading':{'extends':'heading'},
    'footnote-marker':{'extends':'accent'},
}
FALLBACKS = {'ascii':{'glyph':'.'},'monochrome':{},'narrow':{},'reduced_motion':{}}
MINIMAL_THEME: dict[str,Any] = {
    'schema':'md-editor-theme/1.1','id':'minimal','name':'Minimal / safe',
    'description':'Embedded safe presentation','palette':BASE_PALETTE,
    'styles':BASE_STYLES,'fallbacks':FALLBACKS,
}


def closed(value: Any, keys: Iterable[str], where: str) -> dict[str,Any]:
    if not isinstance(value,dict):
        raise ThemeError(f'{where} must be a table')
    unknown = set(value)-set(keys)
    if unknown:
        raise ThemeError(f'{where}: unknown fields {", ".join(sorted(unknown))}')
    return value


def finite_number(value: Any, lo: float, hi: float, where: str, integer: bool = False) -> float | int:
    if type(value) not in ((int,) if integer else (int,float)) or not math.isfinite(value) or not lo<=value<=hi:
        raise ThemeError(f'{where} must be {"an integer" if integer else "a number"} in [{lo}, {hi}]')
    return value


def pair(value: Any, lo: int, hi: int, where: str, length: int = 2) -> tuple[int,...]:
    if not isinstance(value,(list,tuple)) or len(value) != length:
        raise ThemeError(f'{where} must contain {length} integers')
    return tuple(int(finite_number(v,lo,hi,where,True)) for v in value)


def flag(value: Any, where: str) -> bool:
    if type(value) is not bool:
        raise ThemeError(f'{where} must be a boolean')
    return value


def ident(value: Any, where: str = 'identifier') -> str:
    if not isinstance(value,str) or not NAME_RE.fullmatch(value):
        raise ThemeError(f'Invalid {where}: {display_text(value)}')
    return value


def reference(value: Any, namespace: str) -> str:
    if not isinstance(value,str):
        raise ThemeError(f'{namespace} reference must be a string')
    prefix = '@'+namespace+'.'
    if value.startswith('@'):
        if not value.startswith(prefix):
            raise ThemeError(f'Expected {prefix}name')
        value = value[len(prefix):]
    return ident(value,namespace+' reference')


def freeze(value: Any) -> Any:
    if isinstance(value,dict):
        return MappingProxyType({k:freeze(v) for k,v in value.items()})
    if isinstance(value,list):
        return tuple(freeze(v) for v in value)
    return value


def merge_tables(base: dict[str,Any], child: dict[str,Any]) -> dict[str,Any]:
    out = copy.deepcopy(base)
    for key,value in child.items():
        if isinstance(value,dict) and isinstance(out.get(key),dict):
            out[key] = merge_tables(out[key],value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def validate_data_tree(data: Any, depth: int = 0, count: list[int] | None = None) -> None:
    count = [0] if count is None else count
    if depth > MAX_DEPTH:
        raise ThemeError('Theme nesting exceeds depth 16')
    if isinstance(data,dict):
        count[0] += len(data)
        if count[0] > MAX_THEME_OBJECTS:
            raise ThemeError('Theme exceeds 4096 named fields/objects')
        for k,v in data.items():
            validate_data_tree(k,depth+1,count); validate_data_tree(v,depth+1,count)
    elif isinstance(data,list):
        if len(data)>MAX_ART_CELLS:
            raise ThemeError('Theme array is too large')
        for v in data:
            validate_data_tree(v,depth+1,count)
    elif isinstance(data,str):
        if len(data.encode('utf-8',errors='surrogatepass'))>MAX_STRING_BYTES:
            raise ThemeError('Theme string exceeds 16 KiB')
        if any(unsafe_codepoint(c) or c in '\u200c\u200d' for c in data):
            raise ThemeError('Theme contains terminal controls, bidi controls or unsafe format characters')
    elif type(data) not in (bool,int,float):
        raise ThemeError('Theme values must be tables, arrays, strings, booleans or finite numbers')
    elif type(data) is float and not math.isfinite(data):
        raise ThemeError('Theme numbers must be finite')


def literal_glyph(value: Any) -> str:
    if not isinstance(value,str) or not GRAPHEMES.fullmatch(value) or glyph_width(value)!=1:
        raise ThemeError('Decorative glyph must be exactly one safe single-width grapheme')
    if any(unsafe_codepoint(c) or c in '\u200c\u200d' for c in value):
        raise ThemeError('Unsafe decorative glyph')
    return value


def legacy_normalize(raw: dict[str,Any]) -> dict[str,Any]:
    allowed = {'schema','id','name','description','palette','styles','geometry','textures',
               'panels','art','animations'}
    closed(raw,allowed,'legacy 1.0')
    out = copy.deepcopy(raw)
    out['schema'] = 'md-editor-theme/1.1'
    if 'textures' in out:
        out['patterns'] = out.pop('textures')
    if 'panels' in out:
        out['layers'] = out.pop('panels')
    out['fallbacks'] = copy.deepcopy(FALLBACKS)
    return out


@dataclass(frozen=True, slots=True)
class Theme:
    id: str
    name: str
    digest: str
    palette: Mapping[str,str]
    style_specs: Mapping[str,Mapping[str,Any]]
    geometry: Mapping[str,Any]
    glyphs: Mapping[str,Any]
    art: Mapping[str,tuple[tuple[str,...],...]]
    art_styles: Mapping[str,str]
    art_cell_styles: Mapping[str,tuple[tuple[str,...],...]]
    patterns: Mapping[str,Any]
    motifs: Mapping[str,Any]
    masks: Mapping[str,Any]
    layers: tuple[Mapping[str,Any],...]
    rules: tuple[Mapping[str,Any],...]
    animations: tuple[Mapping[str,Any],...]
    variants: tuple[Mapping[str,Any],...]
    fallbacks: Mapping[str,Any]
    seed: int = 0
    seed_mode: str = 'fixed'
    fps: int = 12


class ThemeCompiler:
    """Consumes only presentation data and an authorized in-memory catalog."""
    def __init__(self, catalog: Mapping[str,dict[str,Any]] | None = None):
        self.catalog = dict(catalog or {})
        self.catalog.setdefault('minimal',copy.deepcopy(MINIMAL_THEME))

    @staticmethod
    def read(path: Path) -> dict[str,Any]:
        try:
            raw = read_regular_bytes(path,MAX_THEME_BYTES+1)
            if len(raw)>MAX_THEME_BYTES:
                raise ThemeError('Theme exceeds 1 MiB')
            return tomllib.loads(raw.decode('utf-8'))
        except (OSError,PathError,UnicodeError,tomllib.TOMLDecodeError,RecursionError) as exc:
            raise ThemeError('Cannot read theme: '+display_text(exc)) from None

    def _inherit(self, data: dict[str,Any], trail: tuple[str,...] = ()) -> dict[str,Any]:
        validate_data_tree(data)
        if data.get('schema') == 'md-editor-theme/1.0':
            data = legacy_normalize(data)
        closed(data,THEME_ROOT_KEYS,'theme')
        if data.get('schema') != 'md-editor-theme/1.1':
            raise ThemeError('Unsupported theme schema')
        tid = ident(data.get('id'),'theme ID')
        if tid in trail:
            raise ThemeError('Theme inheritance cycle: '+' -> '.join(trail+(tid,)))
        if len(trail)>8:
            raise ThemeError('Theme inheritance exceeds eight ancestors')
        parent = data.get('extends')
        if parent is None:
            return copy.deepcopy(data)
        parent = reference(parent,'themes')
        if parent not in self.catalog:
            raise ThemeError('Unknown parent theme '+parent)
        base = self._inherit(self.catalog[parent],trail+(tid,))
        child = copy.deepcopy(data); child.pop('extends',None)
        return merge_tables(base,child)

    def compile(self, raw: dict[str,Any]) -> Theme:
        try:
            return self._compile(raw)
        except ThemeError:
            raise
        except (TypeError,AttributeError,KeyError,ValueError,RecursionError,OverflowError) as exc:
            raise ThemeError('Invalid theme data shape: '+display_text(exc)) from None

    def _compile(self, raw: dict[str,Any]) -> Theme:
        data = self._inherit(raw)
        validate_data_tree(data)
        name = data.get('name')
        if not isinstance(name,str) or not name.strip() or len(name)>128:
            raise ThemeError('Theme name must be a nonempty string of at most 128 characters')
        palette_raw = dict(BASE_PALETTE)
        for key,value in closed(data.get('palette',{}),data.get('palette',{}).keys() if isinstance(data.get('palette',{}),dict) else [],'palette').items():
            palette_raw[ident(key)] = value
        palette: dict[str,str] = {}

        def colour(value: Any, trail: tuple[str,...] = ()) -> str:
            if isinstance(value,str) and COLOUR_RE.fullmatch(value):
                return value.lower()
            key = reference(value,'palette')
            if key in trail or len(trail)>16:
                raise ThemeError('Palette reference cycle or excessive depth')
            if key not in palette_raw:
                raise ThemeError('Unknown palette entry '+key)
            result = colour(palette_raw[key],trail+(key,))
            palette[key] = result
            return result

        for key in palette_raw:
            colour('@palette.'+key)
        ramps = data.get('ramps',{})
        if not isinstance(ramps,dict):
            raise ThemeError('ramps must be a table')
        for key,item in ramps.items():
            ident(key); closed(item,{'colours','steps'},'ramp '+key)
            values = item.get('colours')
            if not isinstance(values,list) or not 2<=len(values)<=16:
                raise ThemeError('Ramp requires 2–16 colours')
            colours = [rgb(colour(v)) for v in values]
            steps = int(finite_number(item.get('steps',16),2,256,'ramp steps',True))
            for i in range(steps):
                pos = i*(len(colours)-1)/(steps-1)
                a = min(len(colours)-2,int(pos)); phase = pos-a
                c = tuple(round(x+(y-x)*phase) for x,y in zip(colours[a],colours[a+1]))
                palette[f'{key}.{i}'] = '#%02x%02x%02x'%c
                if len(palette)>MAX_THEME_OBJECTS: raise ThemeError('Expanded palette exceeds 4096 named objects')
        styles_raw = copy.deepcopy(BASE_STYLES)
        raw_styles = data.get('styles',{})
        if not isinstance(raw_styles,dict):
            raise ThemeError('styles must be a table')
        styles_raw.update(raw_styles)
        styles: dict[str,dict[str,Any]] = {}

        def resolve_style(key: str, trail: tuple[str,...] = ()) -> dict[str,Any]:
            if key in styles:
                return styles[key]
            if key in trail or len(trail)>16:
                raise ThemeError('Style inheritance cycle or excessive reference depth')
            if key not in styles_raw:
                raise ThemeError('Unknown style '+key)
            item = closed(styles_raw[key],STYLE_KEYS,'style '+key)
            result: dict[str,Any] = {}
            if 'extends' in item:
                result.update(resolve_style(reference(item['extends'],'styles'),trail+(key,)))
            for field_,value in item.items():
                if field_ == 'extends':
                    continue
                if field_ in ('fg','bg'):
                    if isinstance(value,str) and COLOUR_RE.fullmatch(value):
                        result[field_] = value.lower()
                    else:
                        ref = reference(value,'palette')
                        if ref not in palette:
                            raise ThemeError('Unknown palette colour '+ref)
                        result[field_] = '@palette.'+ref
                else:
                    result[field_] = flag(value,'style '+field_)
            styles[key] = result
            return result
        for key in styles_raw:
            ident(key); resolve_style(key)

        def style_ref(value: Any) -> str:
            key = reference(value,'styles')
            if key not in styles:
                raise ThemeError('Unknown style '+key)
            return key

        geometry = closed(data.get('geometry',{}),{'outer','border','divider','spacer'},'geometry')
        geometry = {'outer':pair(geometry.get('outer',[0,0,0,0]),0,32,'geometry.outer',4),
                    **{k:int(finite_number(geometry.get(k,0),0,8,'geometry.'+k,True))
                       for k in ('border','divider','spacer')}}
        glyphs: dict[str,Any] = {}
        for key,item in data.get('glyphs',{}).items():
            ident(key); closed(item,{'symbols','mirror','rotate90'},'glyph family')
            symbols = item.get('symbols',[])
            if not isinstance(symbols,list) or not 1<=len(symbols)<=256:
                raise ThemeError('Glyph family requires 1–256 symbols')
            symbols = [literal_glyph(g) for g in symbols]
            normalized: dict[str,Any] = {'symbols':symbols}
            for transform in ('mirror','rotate90'):
                if transform in item:
                    mapping = item[transform]
                    if not isinstance(mapping,dict) or set(mapping)!=set(symbols):
                        raise ThemeError('Transform maps must explicitly cover the glyph family')
                    normalized[transform] = {literal_glyph(k):literal_glyph(v) for k,v in mapping.items()}
            glyphs[key] = normalized
        art: dict[str,tuple[tuple[str,...],...]] = {}
        art_styles: dict[str,str] = {}
        art_cell_styles: dict[str,tuple[tuple[str,...],...]] = {}
        style_tokens: dict[str,str] = {}
        decoded = 0
        for key,item in data.get('art',{}).items():
            ident(key); closed(item,{'rows','grid','rle','legend','style','style_grid'},'art '+key)
            representations = [k for k in ('rows','grid','rle') if k in item]
            if len(representations)!=1:
                raise ThemeError('Art requires exactly one of rows, grid or rle')
            representation = representations[0]
            rows = item[representation]
            if not isinstance(rows,list) or not 1<=len(rows)<=256:
                raise ThemeError('Art height must be 1–256')
            legend = item.get('legend',{})
            if not isinstance(legend,dict) or len(legend)>256:
                raise ThemeError('Invalid art legend')
            legend = {ident(k):literal_glyph(v) for k,v in legend.items()}
            decoded_rows = []
            for row in rows:
                if not isinstance(row,str):
                    raise ThemeError('Art rows must be strings')
                if representation == 'rows':
                    cells = [literal_glyph(m.group()) for m in GRAPHEMES.finditer(row)]
                elif representation == 'grid':
                    tokens = row.split()
                    if any(t not in legend for t in tokens):
                        raise ThemeError('Unknown art token')
                    cells = [legend[t] for t in tokens]
                else:
                    cells = []
                    for run in row.split():
                        match = re.fullmatch(r'([1-9][0-9]{0,5}):([a-z][a-z0-9_.-]{0,63})',run)
                        if not match or match[2] not in legend:
                            raise ThemeError('Malformed RLE run or unknown token')
                        count = int(match[1])
                        if len(cells)+count>256:
                            raise ThemeError('RLE row exceeds 256 cells')
                        cells.extend([legend[match[2]]]*count)
                if not 1<=len(cells)<=256:
                    raise ThemeError('Art width must be 1–256')
                decoded += len(cells)
                if decoded>MAX_ART_CELLS:
                    raise ThemeError('Decoded art exceeds 262144 cells')
                decoded_rows.append(tuple(cells))
            row_width = max(map(len,decoded_rows))
            decoded += sum(row_width-len(row) for row in decoded_rows)
            if decoded>MAX_ART_CELLS: raise ThemeError('Padded art exceeds 262144 cells')
            art[key] = tuple(row+(' ',)*(row_width-len(row)) for row in decoded_rows)
            art_styles[key] = style_ref(item.get('style','border'))
            if 'style_grid' in item:
                grid = item['style_grid']
                if not isinstance(grid,list) or len(grid)!=len(art[key]):
                    raise ThemeError('Art style_grid must match the decoded art dimensions')
                styled_rows = []
                for row in grid:
                    if not isinstance(row,str) or len(row.split())!=row_width:
                        raise ThemeError('Art style_grid must match the decoded art dimensions')
                    decoded += row_width
                    if decoded>MAX_ART_CELLS:
                        raise ThemeError('Art and style cells exceed 262144 cells')
                    resolved_row=[]
                    for value in row.split():
                        if value not in style_tokens:
                            style_tokens[value]=style_ref(value)
                        resolved_row.append(style_tokens[value])
                    styled_rows.append(tuple(resolved_row))
                art_cell_styles[key] = tuple(styled_rows)
        patterns: dict[str,Any] = {}
        for key,item in data.get('patterns',{}).items():
            ident(key); closed(item,{'kind','glyphs','style','period','density','phase','amplitude'},'pattern '+key)
            kind = item.get('kind','tile')
            if kind not in PATTERN_KINDS:
                raise ThemeError('Unknown pattern kind '+str(kind))
            symbols = item.get('glyphs',['.',' '])
            if not isinstance(symbols,list) or not 1<=len(symbols)<=32:
                raise ThemeError('Pattern needs 1–32 glyphs')
            patterns[key] = {'kind':kind, 'glyphs':tuple(literal_glyph(g) for g in symbols),
                             'style':style_ref(item.get('style','border')),
                             'period':pair(item.get('period',[4,4]),1,256,'pattern period'),
                             'density':finite_number(item.get('density',.5),0,1,'pattern density'),
                             'phase':finite_number(item.get('phase',0),-100000,100000,'pattern phase'),
                             'amplitude':finite_number(item.get('amplitude',3),0,256,'pattern amplitude')}
        def known(value: Any, namespace: str, mapping: Mapping[str,Any]) -> str:
            key = reference(value,namespace)
            if key not in mapping:
                raise ThemeError(f'Unknown {namespace} object {key}')
            return key
        motifs: dict[str,Any] = {}
        for key,item in data.get('motifs',{}).items():
            ident(key); closed(item,{'art','pattern','gap'},'motif '+key)
            if ('art' in item)==('pattern' in item):
                raise ThemeError('Motif requires exactly one art/pattern source')
            source = 'art' if 'art' in item else 'pattern'
            motifs[key] = {source:known(item[source],source if source=='art' else 'patterns',art if source=='art' else patterns),
                           'gap':pair(item.get('gap',[0,0]),0,256,'motif gap')}
        masks: dict[str,Any] = {}
        for key,item in data.get('masks',{}).items():
            ident(key); closed(item,{'pattern','threshold','invert'},'mask '+key)
            masks[key] = {'pattern':known(item.get('pattern'),'patterns',patterns),
                          'threshold':finite_number(item.get('threshold',.5),0,1,'mask threshold'),
                          'invert':flag(item.get('invert',False),'mask invert')}
        raw_layers = data.get('layers',[])
        if not isinstance(raw_layers,list) or len(raw_layers)>64:
            raise ThemeError('Scene must have at most 64 layers')
        layers: list[dict[str,Any]] = []
        layer_ids: set[str] = set()
        for item in raw_layers:
            closed(item,LAYER_KEYS,'layer')
            key = ident(item.get('id'),'layer ID')
            if key in layer_ids:
                raise ThemeError('Duplicate layer ID '+key)
            layer_ids.add(key)
            if item.get('slot') not in SLOTS:
                raise ThemeError('Layer targets an undeclared or functional slot')
            source = [k for k in ('art','pattern','motif') if k in item]
            if len(source)!=1:
                raise ThemeError('Layer needs exactly one art/pattern/motif')
            src = source[0]
            source_id = known(item[src],{'art':'art','pattern':'patterns','motif':'motifs'}[src],
                              {'art':art,'pattern':patterns,'motif':motifs}[src])
            mode = item.get('mode','transparent-cell')
            if mode not in MODES:
                raise ThemeError('Unsafe or unknown composition mode')
            transform = item.get('transform','none')
            if transform not in ('none','mirror','rotate90'):
                raise ThemeError('Unknown glyph transformation')
            family = known(item['family'],'glyphs',glyphs) if 'family' in item else ''
            if transform!='none' and (not family or transform not in glyphs[family]):
                raise ThemeError('Transform requires an explicit matching glyph-family map')
            fit = item.get('fit','none')
            if fit not in ('none','frame'):
                raise ThemeError('Unknown art fitting mode')
            insets = pair(item.get('frame_insets',[0,0,0,0]),0,256,'frame_insets',4)
            if fit=='frame':
                if src!='art' or item['slot'] not in ({'outer','divider.vertical','divider.horizontal'} | {f'tile.{t.value}.chrome' for t in Tile}):
                    raise ThemeError('Frame fitting requires direct art in a frame slot')
                if transform!='none' or item.get('offset',[0,0])!=[0,0]:
                    raise ThemeError('Frame fitting does not support transforms or offsets')
                if insets[0]+insets[2]>=len(art[source_id]) or insets[1]+insets[3]>=len(art[source_id][0]):
                    raise ThemeError('Frame insets must leave a nonempty source center')
            elif 'frame_insets' in item:
                raise ThemeError('frame_insets requires frame fitting')
            layers.append({'id':key,'slot':item['slot'],src:source_id,
                           'style':style_ref(item['style']) if 'style' in item else '',
                           'mode':mode,'offset':pair(item.get('offset',[0,0]),-512,512,'layer offset'),
                           'repeat':flag(item.get('repeat',True),'layer repeat'),
                           'opacity':finite_number(item.get('opacity',1),0,1,'layer opacity'),
                           'mask':known(item['mask'],'masks',masks) if 'mask' in item else '',
                           'visible':flag(item.get('visible',True),'layer visibility'),
                           'family':family,'transform':transform,'fit':fit,'frame_insets':insets})
        def target(value: Any) -> str:
            if not isinstance(value,str) or not value.startswith('layer.') or value[6:] not in layer_ids:
                raise ThemeError('Target must name a declared layer: layer.<id>')
            return value[6:]
        def property_value(prop: str, value: Any) -> Any:
            if prop=='style': return style_ref(value)
            if prop=='offset': return pair(value,-512,512,'animated offset')
            if prop in ('visible','visibility'): return flag(value,'visibility')
            if prop in ('opacity','density','mask_threshold'): return finite_number(value,0,1,prop)
            if prop in ('phase','pattern_phase'): return finite_number(value,-100000,100000,prop)
            if prop in ('palette_phase','glyph_frame'): return int(finite_number(value,0,255,prop,True))
            raise ThemeError('Unknown decorative property')
        rules: list[dict[str,Any]] = []
        raw_rules = data.get('rules',[])
        if not isinstance(raw_rules,list) or len(raw_rules)>256:
            raise ThemeError('At most 256 rules are allowed')
        for item in raw_rules:
            closed(item,{'target','states','cue','set'},'rule')
            states = item.get('states',[])
            if not isinstance(states,list) or any(s not in STATES for s in states):
                raise ThemeError('Invalid rule state')
            cue = item.get('cue','')
            if cue and cue not in CUES:
                raise ThemeError('Unknown host cue')
            props = closed(item.get('set',{}),RULE_PROPERTIES,'rule set')
            if 'offset' in props and next(layer for layer in layers if layer['id']==target(item.get('target')))['fit']=='frame':
                raise ThemeError('Frame fitted layers cannot animate or override offsets')
            rules.append({'target':target(item.get('target')),'states':tuple(states),'cue':cue,
                          'set':{k:property_value(k,v) for k,v in props.items()}})
        animations: list[dict[str,Any]] = []
        animation_ids: set[str] = set()
        raw_animations = data.get('animations',[])
        if not isinstance(raw_animations,list) or len(raw_animations)>32:
            raise ThemeError('At most 32 animation tracks are allowed')
        for item in raw_animations:
            closed(item,{'id','target','property','values','duration','loop','cue'},'animation')
            aid = ident(item.get('id'),'animation ID')
            if aid in animation_ids:
                raise ThemeError('Duplicate animation ID')
            animation_ids.add(aid)
            prop = item.get('property')
            if prop not in TRACK_PROPERTIES:
                raise ThemeError('Unknown animation property')
            if prop=='offset' and next(layer for layer in layers if layer['id']==target(item.get('target')))['fit']=='frame':
                raise ThemeError('Frame fitted layers cannot animate or override offsets')
            values = item.get('values',[])
            if not isinstance(values,list) or not 1<=len(values)<=256:
                raise ThemeError('Animation needs 1–256 frames')
            cue = item.get('cue','ambient')
            if cue!='ambient' and cue not in CUES:
                raise ThemeError('Unknown animation cue')
            loop = flag(item.get('loop',cue=='ambient'),'animation loop')
            if cue!='ambient' and loop:
                raise ThemeError('Event bursts must be finite')
            animations.append({'id':aid,'target':target(item.get('target')),'property':prop,
                               'values':tuple(property_value(prop,v) for v in values),
                               'duration':finite_number(item.get('duration',4),.5,3600,'animation duration'),
                               'loop':loop,'cue':cue})
        def palette_overlay(values: Any) -> dict[str,str]:
            if not isinstance(values,dict):
                raise ThemeError('Palette override must be a table')
            result = {}
            for k,v in values.items():
                if k not in palette or not isinstance(v,str) or not COLOUR_RE.fullmatch(v):
                    raise ThemeError('Palette override must map known entries to hex colours')
                result[k]=v.lower()
            return result
        def layer_list(value: Any) -> tuple[str,...]:
            if not isinstance(value,list) or any(v not in layer_ids for v in value):
                raise ThemeError('Fallback/variant must name declared decorative layers')
            return tuple(value)
        variants: list[dict[str,Any]] = []
        raw_variants = data.get('variants',[])
        if not isinstance(raw_variants,list) or len(raw_variants)>32:
            raise ThemeError('At most 32 responsive variants')
        for item in raw_variants:
            closed(item,{'when','palette','hide_layers','show_layers'},'variant')
            when = closed(item.get('when',{}),{'min_width','max_width','colour_depth','unicode','motion','high_contrast'},'variant conditions')
            for k,v in when.items():
                if k in ('min_width','max_width'): finite_number(v,1,10000,k,True)
                elif k in ('unicode','high_contrast'): flag(v,k)
                elif k=='colour_depth' and v not in ('truecolour','256','16','mono'): raise ThemeError('Invalid colour depth variant')
                elif k=='motion' and v not in ('off','reduced','normal','high'): raise ThemeError('Invalid motion variant')
            variants.append({'when':when,'palette':palette_overlay(item.get('palette',{})),
                             'hide_layers':layer_list(item.get('hide_layers',[])),
                             'show_layers':layer_list(item.get('show_layers',[]))})
        fallbacks = closed(data.get('fallbacks',{}),FALLBACKS.keys(),'fallbacks')
        if set(fallbacks)!=set(FALLBACKS):
            raise ThemeError('Portable themes require ascii, monochrome, narrow and reduced_motion fallbacks')
        normalized_fallbacks: dict[str,Any] = {}
        for key,item in fallbacks.items():
            closed(item,{'glyph','hide_layers','palette'},'fallback '+key)
            g = literal_glyph(item.get('glyph','.'))
            if key=='ascii' and not (' '<=g<='~'):
                raise ThemeError('ASCII fallback glyph must be printable ASCII')
            normalized_fallbacks[key] = {'glyph':g,'hide_layers':layer_list(item.get('hide_layers',[])),
                                         'palette':palette_overlay(item.get('palette',{}))}
        seed = int(finite_number(data.get('seed',7),0,2**32-1,'theme seed',True))
        seed_mode = data.get('seed_mode','fixed')
        if seed_mode not in ('fixed','session','phased'):
            raise ThemeError('Invalid seed mode')
        fps = int(finite_number(data.get('fps',12),1,30,'theme FPS',True))
        digest = hashlib.sha256(json.dumps(data,sort_keys=True).encode()).hexdigest()
        return Theme(data['id'],name,digest,freeze(palette),freeze(styles),freeze(geometry),
                     freeze(glyphs),freeze(art),freeze(art_styles),freeze(art_cell_styles),freeze(patterns),freeze(motifs),
                     freeze(masks),freeze(layers),freeze(rules),freeze(animations),freeze(variants),
                     freeze(normalized_fallbacks),seed,seed_mode,fps)


class ThemeCatalog:
    def __init__(self, directories: Sequence[Path]):
        self.raw: dict[str,dict[str,Any]] = {'minimal':copy.deepcopy(MINIMAL_THEME)}
        self.compiled: dict[str,Theme] = {}
        self.diagnostics: list[str] = []
        for directory in directories:
            try:
                files = sorted(directory.glob('*.theme'))[:256]
            except OSError as exc:
                self.diagnostics.append(display_text(exc)); continue
            for path in files:
                try:
                    raw = ThemeCompiler.read(path)
                    tid = ident(raw.get('id'),'theme ID')
                    if tid in self.raw:
                        raise ThemeError('Duplicate stable theme ID '+tid)
                    self.raw[tid] = raw
                except (ThemeError,OSError) as exc:
                    self.diagnostics.append(display_text(path.name)+': '+display_text(exc))
        compiler = ThemeCompiler(self.raw)
        for tid,raw in self.raw.items():
            try:
                self.compiled[tid] = compiler.compile(raw)
            except (ThemeError,TypeError,AttributeError,KeyError,ValueError,RecursionError) as exc:
                self.diagnostics.append(tid+': '+display_text(exc))
        # Compiling embedded data is deterministic and does not depend on user files.
        self.compiled.setdefault('minimal',ThemeCompiler().compile(copy.deepcopy(MINIMAL_THEME)))

    def get(self, tid: str) -> Theme:
        return self.compiled.get(tid,self.compiled['minimal'])


@dataclass(frozen=True, slots=True)
class VisualContext:
    width: int
    height: int
    depth: str = 'truecolour'
    unicode: bool = True
    high_contrast: bool = False
    motion: str = 'normal'
    time: float = 0.0
    seed: int = -1
    session_seed: int = 17
    focus: str = 'edit'
    active: bool = True
    dirty: bool = False
    cue: str = 'startup'
    cue_time: float = 0.0
    immersive: bool = False


class DecorativeMotionGate:
    """Bound aggregate large-area changes while keeping host content live.

    Per-track sampling alone cannot constrain density, glyph coverage, phased
    seeds, or overlapping cues. Compare the final visible decorative cells to
    a fixed half-second anchor; a cumulative wipe cannot evade the area limit
    by changing only a few cells in each adjacent frame. Theme glyphs occupy
    exactly one cell, so restoring decoration cannot split a host grapheme.
    This cell-domain rule is not a physical display flash certification.
    """
    def __init__(self) -> None:
        self._key: tuple[Any,...] | None = None
        self._anchor: tuple[Cell,...] = ()

    def apply(self, canvas: Canvas, ctx: VisualContext, scene: Any) -> bool:
        if ctx.motion in ('off','reduced'):
            self._key=None; self._anchor=()
            return False
        key=(scene,canvas.width,canvas.height,math.floor(ctx.time*2),ctx.depth,
             ctx.unicode,ctx.high_contrast,ctx.motion,ctx.seed,ctx.session_seed,ctx.immersive)
        if key!=self._key:
            self._key=key; self._anchor=tuple(canvas.cells)
            return False
        limit=max(1,len(canvas.cells)//8); changed=0
        for current,anchor in zip(canvas.cells,self._anchor):
            if current.plane==anchor.plane==0 and current!=anchor:
                changed+=1
                if changed>limit: break
        if changed<=limit: return False
        for index,(current,anchor) in enumerate(zip(canvas.cells,self._anchor)):
            if current.plane==anchor.plane==0:
                canvas.cells[index]=anchor
        return True


def pattern_sample(spec: Mapping[str,Any], x: int, y: int, w: int, h: int, seed: int,
                   phase: float = 0.0, density: float | None = None) -> tuple[str,float]:
    kind = spec['kind']; px,py = spec['period']; symbols = spec['glyphs']
    p = int(phase+spec['phase']); den = spec['density'] if density is None else density
    n = noise32(x,y,seed)/0xffffffff
    index = (x+y+p)%len(symbols)
    visible, value = True, n
    if kind=='tile':
        index=(x%px+(y%py)*px+p)%len(symbols); value=1.0
    elif kind=='stripe': visible=(x+p)%px<max(1,round(px*den)); value=1.0 if visible else 0.0
    elif kind=='checker': visible=((x//px+y//py+p)%2)==0; value=float(visible)
    elif kind=='hatch': visible=(x+y+p)%px==0; value=float(visible)
    elif kind=='grid': visible=x%px==0 or y%py==0; value=float(visible)
    elif kind=='scanline': visible=(y+p)%py==0; value=float(visible)
    elif kind=='dither': visible=((x%4)*4+y%4)/16<den; value=((x%4)*4+y%4)/16
    elif kind in ('scatter','noise'): visible=n<den; index=noise32(x,y,seed+1)%len(symbols)
    elif kind=='vignette':
        value=max(abs(2*x/max(1,w-1)-1),abs(2*y/max(1,h-1)-1)); visible=n<value*den
    elif kind=='bands': visible=(y//py+p)%len(symbols)!=0; index=(y//py+p)%len(symbols); value=float(visible)
    elif kind=='dropout': visible=noise32(x//px,y//py,seed+p)/0xffffffff>den
    elif kind=='slice-displacement':
        shift=int((noise32(0,y//py,seed+p)/0xffffffff-.5)*spec['amplitude']*2)
        visible=(x+shift)%px==0 or y%py==0; index=(x+shift+p)%len(symbols)
    elif kind=='fragmentation':
        visible=noise32(x//px,y//py,seed)/0xffffffff<den and (x+y+p)%3!=0
        index=noise32(x//px,y//py,seed+1)%len(symbols)
    elif kind=='colour-channel-offset': visible=(x+p)%px<2 or y%py==0; index=(x+p)%len(symbols)
    elif kind=='rails': visible=y%py in (0,py-1); index=0
    elif kind=='ladders': visible=x%px in (0,px-1) or y%py==0; index=(x%px not in (0,px-1))%len(symbols)
    elif kind=='stepped-path': visible=y%py==(x//px+p)%py or x%px==0 and y%py<((x//px+p)%py); index=(x//px)%len(symbols)
    elif kind=='brackets': visible=x%px in (0,px-1) and y%py not in (py//2,) or y%py in (0,py-1) and x%px<2
    elif kind=='connectors': visible=y%py==py//2 or x%px==px//2; index=(x%px==px//2)%len(symbols)
    return (symbols[index] if visible else ' ',value)


def frame_axis(position: int, destination: int, source: int,
               before: int, after: int, source_before: int, source_after: int) -> int:
    """Nine-slice sampling: preserve corner identity while edges span a frame."""
    position=max(0,min(max(0,destination-1),position))
    before=min(before,destination)
    after=min(after,max(0,destination-before))
    if position<before and source_before:
        return min(source_before-1,position*source_before//max(1,before))
    if position>=destination-after and after and source_after:
        return source-source_after+min(source_after-1,(position-destination+after)*source_after//after)
    center=max(1,destination-before-after)
    span=source-source_before-source_after
    return max(0,min(source-1,source_before+(position-before)*span//center))


class ThemePainter:
    def __init__(self, theme: Theme):
        self.theme = theme
        self._style_cache: dict[tuple[Any,...],tuple[dict[str,Ink],set[str],set[str],str]] = {}

    def resolve(self, ctx: VisualContext) -> tuple[dict[str,Ink],set[str],set[str],str]:
        key = (ctx.width,ctx.depth,ctx.unicode,ctx.high_contrast,ctx.motion)
        if key in self._style_cache:
            return self._style_cache[key]
        palette = dict(self.theme.palette); hidden: set[str] = set(); shown: set[str] = set()
        for item in self.theme.variants:
            when = item['when']
            match = all((ctx.width>=v if k=='min_width' else ctx.width<=v if k=='max_width'
                         else ctx.depth==v if k=='colour_depth' else ctx.unicode==v if k=='unicode'
                         else ctx.motion==v if k=='motion' else ctx.high_contrast==v)
                        for k,v in when.items())
            if match:
                palette.update(item['palette']); hidden.update(item['hide_layers']); shown.update(item['show_layers'])
                hidden.difference_update(item['show_layers'])
        fallbacks = []
        if not ctx.unicode: fallbacks.append('ascii')
        if ctx.depth=='mono': fallbacks.append('monochrome')
        if ctx.width<60: fallbacks.append('narrow')
        if ctx.motion in ('off','reduced'): fallbacks.append('reduced_motion')
        for name in fallbacks:
            item = self.theme.fallbacks[name]; palette.update(item['palette']); hidden.update(item['hide_layers'])
        if ctx.high_contrast:
            palette.update({'paper':'#000000','ink':'#ffffff','muted':'#c0c0c0','frame':'#ffffff'})
        styles = {}
        for role,spec in self.theme.style_specs.items():
            values = dict(spec)
            for prop in ('fg','bg'):
                if prop in values and values[prop].startswith('@palette.'):
                    values[prop] = palette[values[prop][9:]]
            if ctx.high_contrast:
                values['dim'] = False
                if role in BASE_STYLES:
                    # Literal colours and a light theme's accent palette must
                    # not become dark text on the forced black background.
                    # Check the colour the selected terminal depth will emit.
                    foreground=values.get('fg','#ffffff')
                    values['bg']='#000000'
                    if contrast_ratio(quantize(foreground,ctx.depth),'#000000')<7:
                        foreground='#ffffff'
                    values['fg']=foreground
            styles[role] = Ink(**values)
        result = (styles,hidden,shown,self.theme.fallbacks['ascii']['glyph'])
        if len(self._style_cache)>32:
            self._style_cache.clear()
        self._style_cache[key]=result
        return result

    def layer_properties(self, layer: Mapping[str,Any], ctx: VisualContext) -> dict[str,Any]:
        props = dict(layer)
        tile = layer['slot'].split('.')[1] if layer['slot'].startswith('tile.') else ''
        states = {'active'}
        if tile==ctx.focus: states.add('focused')
        if ctx.dirty: states.add('dirty')
        for rule in self.theme.rules:
            if rule['target']!=layer['id'] or not set(rule['states']).issubset(states): continue
            if rule['cue'] and (rule['cue']!=ctx.cue or ctx.time-ctx.cue_time>1): continue
            props.update(rule['set'])
        if ctx.motion in ('off','reduced') or not ctx.active or tile and tile!=ctx.focus:
            return props
        for track in self.theme.animations:
            if track['target']!=layer['id']: continue
            elapsed = ctx.time
            if track['cue']!='ambient':
                if track['cue']!=ctx.cue: continue
                elapsed=max(0,ctx.time-ctx.cue_time)
            if not track['loop'] and elapsed>=track['duration']: continue
            # Sparse spatial motion can use the bounded theme cadence. Style,
            # palette and visibility tracks also have a local <=2 Hz gate;
            # final composition independently limits aggregate large-area
            # decorative changes across every property, layer and cue.
            sample_hz = 2.0 if track['property'] in FLASH_TRACK_PROPERTIES else float(min(30,self.theme.fps))
            if ctx.motion == 'high' and track['property'] not in FLASH_TRACK_PROPERTIES:
                sample_hz = float(min(30,max(self.theme.fps,18)))
            sampled=math.floor(elapsed*sample_hz)/sample_hz
            phase=(sampled%track['duration'])/track['duration']
            value=track['values'][min(len(track['values'])-1,int(phase*len(track['values'])))]
            prop={'pattern_phase':'phase','visibility':'visible'}.get(track['property'],track['property'])
            props[prop]=value
        return props

    def paint(self, canvas: Canvas, geometry: Geometry, ctx: VisualContext) -> dict[str,Ink]:
        styles,hidden,shown,ascii_glyph = self.resolve(ctx)
        seed = ctx.seed if ctx.seed>=0 else self.theme.seed
        if ctx.seed<0 and self.theme.seed_mode=='session': seed ^= ctx.session_seed
        if ctx.seed<0 and self.theme.seed_mode=='phased' and ctx.motion not in ('off','reduced'):
            seed ^= int(ctx.time*2)
        for layer in self.theme.layers:
            if canvas.operations>=canvas.budget:
                canvas.budget_exhausted=True; break
            props = self.layer_properties(layer,ctx)
            if layer['id'] in hidden or not (props['visible'] or layer['id'] in shown): continue
            slot = layer['slot']
            if slot=='behind-content' and not ctx.immersive: continue
            gap=(0,0)
            source=dict(props)
            if 'motif' in source:
                motif=self.theme.motifs[source['motif']]; source.update(motif); gap=motif['gap']
            if 'art' in source:
                art=self.theme.art[source['art']]
                aw,ah=len(art[0]),len(art)
                source_style=self.theme.art_styles[source['art']]
                cell_styles=self.theme.art_cell_styles.get(source['art'])
            else:
                pattern=self.theme.patterns[source['pattern']]
                aw,ah=pattern['period']; source_style=pattern['style']
            ink=styles.get(props.get('style') or source_style,styles['border'])
            palette_phase=props.get('palette_phase',0)
            if palette_phase:
                ramp=[c for k,c in self.theme.palette.items() if re.search(r'\.\d+$',k)]
                if ramp: ink=replace(ink,fg=ramp[palette_phase%len(ramp)])
            mask=self.theme.masks.get(props.get('mask',''))
            fitted = props['fit']=='frame'
            if fitted:
                if slot=='outer':
                    frame=Rect(0,min(1,canvas.height),canvas.width,max(0,canvas.height-2))
                    bands=geometry.margins
                elif slot.startswith('tile.'):
                    frame=geometry.tiles.get(Tile(slot.split('.')[1]))
                    bands=(geometry.band+1,)*4
                    if frame is None: continue
                else:
                    parts=geometry.slots.get(slot,())
                    if not parts: continue
                    left,top=min(p.x for p in parts),min(p.y for p in parts)
                    frame=Rect(left,top,max(p.right for p in parts)-left,max(p.bottom for p in parts)-top)
                    bands=(0,0,0,0)
                st,sr,sb,sl=props['frame_insets']
            for rect in geometry.slots.get(slot,()):
                r=rect.intersect(canvas.bounds)
                if fitted:
                    xs=[frame_axis(x-frame.x,frame.w,aw,bands[3],bands[1],sl,sr) for x in range(r.x,r.right)]
                    ys=[frame_axis(y-frame.y,frame.h,ah,bands[0],bands[2],st,sb) for y in range(r.y,r.bottom)]
                for y in range(r.y,r.bottom):
                    if canvas.operations>=canvas.budget: break
                    for x in range(r.x,r.right):
                        if canvas.operations>=canvas.budget: break
                        canvas.operations+=1
                        lx,ly=x-rect.x-props['offset'][0],y-rect.y-props['offset'][1]
                        if not fitted and not props['repeat'] and not (0<=lx<aw and 0<=ly<ah): continue
                        if 'art' in source:
                            tx,ty=(xs[x-r.x],ys[y-r.y]) if fitted else (lx%(aw+gap[0]),ly%(ah+gap[1]))
                            if tx>=aw or ty>=ah: continue
                            if props['transform']=='mirror': tx=aw-1-tx
                            if props['transform']=='rotate90':
                                # Rotation is clipped to the source extent, not a functional layout mutation.
                                tx,ty=ty%aw,ah-1-(tx%ah)
                            glyph=art[ty][tx]
                            cell_ink=styles[cell_styles[ty][tx]] if cell_styles and not props.get('style') else ink
                            if cell_styles and palette_phase:
                                cell_ink=replace(cell_ink,fg=ink.fg)
                        else:
                            cell_ink=ink
                            glyph,_=pattern_sample(pattern,lx,ly,rect.w,rect.h,seed,
                                                   props.get('phase',0),props.get('density'))
                            if 'glyph_frame' in props and glyph!=' ':
                                glyph=pattern['glyphs'][props['glyph_frame']%len(pattern['glyphs'])]
                        if mask:
                            _,value=pattern_sample(self.theme.patterns[mask['pattern']],lx,ly,rect.w,rect.h,seed)
                            keep=value>=props.get('mask_threshold',mask['threshold'])
                            if mask['invert']: keep=not keep
                            if not keep: continue
                        if props['transform']!='none':
                            mapping=self.theme.glyphs[props['family']][props['transform']]
                            glyph=mapping.get(glyph,' ')
                        if not ctx.unicode and any(ord(c)>126 for c in glyph): glyph=ascii_glyph
                        canvas.operations-=1
                        canvas.put(x,y,glyph,cell_ink,0,props['mode'],props['opacity'],seed)
        return styles

# =============================================================================
# 5. Geometry solver: operational minima first, decoration second, one-cell hits
# =============================================================================

def solve_geometry(width: int, height: int, state: LayoutState, config: Config,
                   theme: Theme) -> Geometry:
    width,height=max(1,int(width)),max(1,int(height))
    viewport=Rect(0,0,width,height)
    # Ribbon row 0 and status row -1 are host-owned. Row 1 remains part of the
    # decorative outer canvas so fitted themes retain their geometry contract;
    # the protected tab plane later masks that row. Operational tile minima
    # account for the tab row separately and compact before any tile is crushed.
    tab_rows=1 if height>=3 else 0
    available=Rect(0,min(1,height),width,max(0,height-2))
    visible=state.visible()
    if not visible:
        return Geometry(viewport,available,{}, {}, {}, {'outer':(available,)},False,(0,0,0,0),0)
    columns=int(state.left_visible)+int(state.right_visible and (state.edit_visible or state.view_visible))
    rows=2 if state.right_visible and state.edit_visible and state.view_visible else 1
    minw,minh=config.get('layout','min_width'),config.get('layout','min_height')
    maxima=config.get('artspace','maximum')
    tm=[min(theme.geometry['outer'][i],maxima[i]) for i in range(4)]
    um=[min(config.get('artspace','outer')[i],max(0,maxima[i]-tm[i])) for i in range(4)]
    bmax=config.get('artspace','band_maximum')
    tb,td,ts=[min(theme.geometry[k],bmax) for k in ('border','divider','spacer')]
    ub,ud,us=[min(config.get('artspace',k+'_extra'),max(0,bmax-t))
              for k,t in zip(('border','divider','spacer'),(tb,td,ts))]

    def requirements() -> tuple[int,int]:
        b,d,s=tb+ub,td+ud,ts+us
        margins=[t+u for t,u in zip(tm,um)]
        needed_w=columns*(minw+2*(1+b))+(1+2*d if columns==2 else 0)+margins[1]+margins[3]+2*s
        needed_h=rows*(minh+2*(1+b))+(1+2*d if rows==2 else 0)+margins[0]+margins[2]+2*s+tab_rows
        return needed_w,needed_h

    # The loops are bounded by validated decoration maxima (<400 iterations).
    for which in ('user','theme'):
        for _ in range(400):
            nw,nh=requirements()
            need_w,need_h=nw>available.w,nh>available.h
            if not need_w and not need_h: break
            margins=um if which=='user' else tm
            candidates=([1,3] if need_w else [])+([0,2] if need_h else [])
            nonzero=[i for i in candidates if margins[i]>0]
            if nonzero:
                margins[max(nonzero,key=lambda i:margins[i])]-=1
            elif which=='user' and any((us,ub,ud)):
                if us: us-=1
                elif ub: ub-=1
                else: ud-=1
            elif which=='theme' and any((ts,tb,td)):
                if ts: ts-=1
                elif tb: tb-=1
                else: td-=1
            else: break
    nw,nh=requirements()
    compact=nw>available.w or nh>available.h
    if compact:
        tm=um=[0,0,0,0]; tb=td=ts=ub=ud=us=0
    margins=tuple(t+u for t,u in zip(tm,um))
    top,right,bottom,left=margins
    outer_workspace=Rect(left,available.y+top,max(0,width-left-right),max(0,available.h-top-bottom))
    spacer=ts+us
    workspace=outer_workspace.inset(spacer)
    if tab_rows and workspace.h:
        workspace=Rect(workspace.x,workspace.y+1,workspace.w,max(0,workspace.h-1))
    border=tb+ub; divider_band=td+ud
    tiles: dict[Tile,Rect]={}; dividers: dict[str,Rect]={}
    if compact:
        tile=state.focus if state.focus in visible else visible[0]
        tiles[tile]=workspace
    else:
        hasleft=state.left_visible
        hasright=state.right_visible and (state.edit_visible or state.view_visible)
        left_rect=workspace; right_rect=workspace
        if hasleft and hasright:
            gap=1+2*divider_band
            content_width=max(0,workspace.w-gap)
            minimum=minw+2*(1+border)
            lw=max(minimum,min(content_width-minimum,round(content_width*state.left_ratio)))
            left_rect=Rect(workspace.x,workspace.y,lw,workspace.h)
            dx=left_rect.right+divider_band
            dividers['left_ratio']=Rect(dx,workspace.y,1,workspace.h)
            right_rect=Rect(left_rect.right+gap,workspace.y,content_width-lw,workspace.h)
        if hasleft: tiles[state.left_tile]=left_rect
        if hasright:
            if state.edit_visible and state.view_visible:
                gap=1+2*divider_band
                free=right_rect.h-gap; minimum=minh+2*(1+border)
                vh=max(minimum,min(free-minimum,round(free*state.view_ratio)))
                first,second=(Tile.VIEW,Tile.EDIT) if state.view_first else (Tile.EDIT,Tile.VIEW)
                first_h=vh if state.view_first else free-vh
                tiles[first]=Rect(right_rect.x,right_rect.y,right_rect.w,first_h)
                dy=right_rect.y+first_h+divider_band
                dividers['view_ratio']=Rect(right_rect.x,dy,right_rect.w,1)
                tiles[second]=Rect(right_rect.x,right_rect.y+first_h+gap,right_rect.w,free-first_h)
            else:
                tiles[Tile.EDIT if state.edit_visible else Tile.VIEW]=right_rect
    contents={tile:r.inset(1+border) for tile,r in tiles.items()}
    slots: dict[str,tuple[Rect,...]]={
        'outer':(
            Rect(0,available.y,width,top),Rect(0,available.bottom-bottom,width,bottom),
            Rect(0,available.y+top,left,max(0,available.h-top-bottom)),
            Rect(width-right,available.y+top,right,max(0,available.h-top-bottom))),
        'behind-content':tuple(contents.values()),
        'spacer':(Rect(outer_workspace.x,outer_workspace.y,outer_workspace.w,spacer),
                  Rect(outer_workspace.x,outer_workspace.bottom-spacer,outer_workspace.w,spacer),
                  Rect(outer_workspace.x,outer_workspace.y,spacer,outer_workspace.h),
                  Rect(outer_workspace.right-spacer,outer_workspace.y,spacer,outer_workspace.h)),
    }
    decor_dividers=[]
    vertical_dividers=[]
    horizontal_dividers=[]
    for axis,r in dividers.items():
        if axis=='left_ratio':
            vertical_dividers.extend((Rect(r.x-divider_band,r.y,divider_band,r.h),Rect(r.right,r.y,divider_band,r.h)))
        else:
            horizontal_dividers.extend((Rect(r.x,r.y-divider_band,r.w,divider_band),Rect(r.x,r.bottom,r.w,divider_band)))
    decor_dividers=vertical_dividers+horizontal_dividers
    slots['divider']=tuple(decor_dividers)
    slots['divider.vertical']=tuple(vertical_dividers)
    slots['divider.horizontal']=tuple(horizontal_dividers)
    for tile,r in tiles.items():
        b=1+border
        slots[f'tile.{tile.value}.chrome']=(Rect(r.x,r.y,r.w,b),Rect(r.x,r.bottom-b,r.w,b),
                                           Rect(r.x,r.y+b,b,max(0,r.h-2*b)),
                                           Rect(r.right-b,r.y+b,b,max(0,r.h-2*b)))
    return Geometry(viewport,workspace,MappingProxyType(tiles),MappingProxyType(contents),
                    MappingProxyType(dividers),MappingProxyType(slots),compact,margins,border)


# =============================================================================
# 6. Authoritative Unicode-aware document and bounded delta undo
# =============================================================================
@dataclass(frozen=True, slots=True)
class EditDelta:
    start: int
    deleted: str
    inserted: str
    before_cursor: int
    before_anchor: int | None
    after_cursor: int
    after_anchor: int | None

    @property
    def size(self) -> int:
        return (len(self.deleted)+len(self.inserted))*4+128


@dataclass(frozen=True, slots=True)
class Fingerprint:
    sha256: str
    size: int
    mtime_ns: int
    inode: int
    device: int


@dataclass(frozen=True, slots=True)
class LoadedFile:
    text: str
    path: Path
    fingerprint: Fingerprint
    newline: str = '\n'
    bom: bool = False
    mixed_newlines: bool = False


@dataclass(slots=True)
class LineGeometry:
    """Sparse, bounded source/cell checkpoints; never a second source copy."""
    offsets: array = field(default_factory=lambda:array('I',[0]))
    columns: array = field(default_factory=lambda:array('I',[0]))
    stride: int = LINE_CHECKPOINT_STRIDE
    scanned_offset: int = 0
    scanned_column: int = 0
    scanned_units: int = 0
    source_ascii: bool | None = None
    simple_ascii: bool | None = None

    def advance(self, unit: DisplayUnit) -> None:
        self.scanned_offset=unit.end; self.scanned_column+=unit.width
        self.scanned_units+=1
        if self.scanned_units%self.stride==0:
            self.offsets.append(self.scanned_offset); self.columns.append(self.scanned_column)
            if len(self.offsets)>MAX_LINE_CHECKPOINTS:
                self.offsets=self.offsets[::2]; self.columns=self.columns[::2]
                self.stride*=2

    def truncate(self, offset: int) -> None:
        # An insertion can join the preceding grapheme (combining marks,
        # regional indicators, Indic conjuncts). Retain only a checkpoint
        # strictly before the edit, then resegment the affected suffix.
        index=max(0,bisect.bisect_left(self.offsets,offset)-1)
        del self.offsets[index+1:]; del self.columns[index+1:]
        self.scanned_offset=self.offsets[index]; self.scanned_column=self.columns[index]
        self.scanned_units=index*self.stride
        self.source_ascii=self.simple_ascii=None


class DocumentModel:
    def __init__(self, text: str = '', path: Path | None = None,
                 *, cancelled: Callable[[],bool] | None = None):
        if cancelled is not None and cancelled(): raise CancelledWork()
        self.text=text; self.path=path; self.cursor=0; self.anchor: int | None=None
        self.generation=0; self.last_edit=time.monotonic(); self.goal_column: int | None=None
        self.newline='\n'; self.bom=False; self.fingerprint: Fingerprint | None=None
        self._line_geometries: collections.OrderedDict[tuple[int,bool,int],LineGeometry]=collections.OrderedDict()
        self._geometry_source=self.text
        self._line_starts=array('I',[0])
        if cancelled is None: self._reindex()
        else: self._reindex(cancelled)
        self._baseline=self._hash(); self._hash_generation=0; self._current_hash=self._baseline
        self.undo_stack: collections.deque[EditDelta]=collections.deque()
        self.redo_stack: collections.deque[EditDelta]=collections.deque()
        self.undo_bytes=0; self.max_chars=16*1024*1024; self.max_bytes=16*1024*1024
        self.readonly=False
        self.diagnostics: list[str]=[]

    def _hash(self) -> str:
        encoded=self.text.encode('utf-8'); self._utf8_bytes=len(encoded)
        return hashlib.sha256(encoded).hexdigest()

    @property
    def encoded_size(self) -> int:
        """Actual UTF-8 Save size, including preserved newline convention/BOM."""
        return self._utf8_bytes+(self.line_count-1)*(len(self.newline.encode('utf-8'))-1)+(3 if self.bom else 0)

    @property
    def digest(self) -> str:
        if self._hash_generation!=self.generation:
            self._current_hash=self._hash(); self._hash_generation=self.generation
        return self._current_hash

    @property
    def dirty(self) -> bool:
        return self.digest!=self._baseline

    def mark_saved(self, fingerprint: Fingerprint | None = None) -> None:
        self._baseline=self.digest
        if fingerprint is not None: self.fingerprint=fingerprint

    @classmethod
    def loaded(cls, loaded: LoadedFile, *, cancelled: Callable[[],bool] | None = None) -> DocumentModel:
        doc=(cls(loaded.text,loaded.path) if cancelled is None else
             cls(loaded.text,loaded.path,cancelled=cancelled))
        doc.fingerprint=loaded.fingerprint
        doc.newline=loaded.newline; doc.bom=loaded.bom
        if loaded.mixed_newlines:
            doc.diagnostics.append('Mixed line endings: saving normalizes them to the dominant convention.')
        unsafe=0
        for start in range(0,len(loaded.text),65536):
            if cancelled is not None and cancelled(): raise CancelledWork()
            unsafe+=sum(1 for ch in loaded.text[start:start+65536] if unsafe_codepoint(ch,True))
        if unsafe:
            doc.diagnostics.append(f'{unsafe} unsafe source control characters are visibly replaced, not deleted.')
        return doc

    def _reindex(self, cancelled: Callable[[],bool] | None = None) -> None:
        self._line_geometries.clear(); self._geometry_source=self.text
        self._line_starts=array('I',[0])
        if cancelled is None:
            self._line_starts.extend(m.end() for m in re.finditer('\n',self.text))
            return
        for start in range(0,len(self.text),65536):
            if cancelled(): raise CancelledWork()
            self._line_starts.extend(start+match.end()
                                    for match in re.finditer('\n',self.text[start:start+65536]))

    @property
    def line_count(self) -> int:
        return len(self._line_starts)

    def row_of(self, position: int | None = None) -> int:
        return bisect.bisect_right(self._line_starts,self.cursor if position is None else position)-1

    def line_start(self, row: int) -> int:
        return self._line_starts[max(0,min(self.line_count-1,row))]

    def line(self, row: int) -> str:
        if row<0 or row>=self.line_count: return ''
        return self.text[self._line_starts[row]:self.line_end(row)]

    def line_end(self, row: int) -> int:
        return self._line_starts[row+1]-1 if row+1<self.line_count else len(self.text)

    def _geometry(self, row: int, ascii_only: bool, tab_size: int) -> LineGeometry:
        # Text normally changes only through _replace. A direct replacement
        # by a caller must not reuse geometry belonging to another string.
        if self._geometry_source is not self.text:
            self._line_geometries.clear(); self._geometry_source=self.text
        key=(row,ascii_only,tab_size)
        item=self._line_geometries.get(key)
        if item is None:
            item=LineGeometry(); self._line_geometries[key]=item
        self._line_geometries.move_to_end(key)
        if item.source_ascii is None:
            line=self.line(row)
            item.source_ascii=line.isascii()
            item.simple_ascii=item.source_ascii and line.isprintable()
        self._trim_geometries()
        return item

    def _trim_geometries(self) -> None:
        points=sum(len(value.offsets) for value in self._line_geometries.values())
        while (len(self._line_geometries)>MAX_LINE_GEOMETRIES
                or points>MAX_DOCUMENT_CHECKPOINTS and len(self._line_geometries)>1):
            _,old=self._line_geometries.popitem(last=False); points-=len(old.offsets)

    def _index_geometry(self, row: int, ascii_only: bool, tab_size: int,
                        *, offset: int | None = None, column: int | None = None) -> LineGeometry:
        item=self._geometry(row,ascii_only,tab_size)
        if item.simple_ascii: return item
        if (offset is not None and offset<=item.scanned_offset
                or column is not None and column<=item.scanned_column): return item
        start=self.line_start(row)
        for unit in display_units(self.text,ascii_only,tab_size,item.scanned_column,
                                  start=start+item.scanned_offset,end=self.line_end(row),origin=start):
            item.advance(unit)
            if (offset is not None and item.scanned_offset>=offset
                    or column is not None and item.scanned_column>=column): break
        # Bound all lines and display modes together, in addition to each
        # individual map. Retain the just-used entry even during eviction.
        self._trim_geometries()
        return item

    def column_of(self, row: int, offset: int, ascii_only: bool = False, tab_size: int = 4) -> int:
        start=self.line_start(row); offset=max(0,min(self.line_end(row)-start,offset))
        item=self._index_geometry(row,ascii_only,tab_size,offset=offset)
        if item.simple_ascii: return offset
        index=bisect.bisect_right(item.offsets,offset)-1
        column=item.columns[index]
        # End at the requested source position so callers with a partial
        # grapheme (for example a literal search result) retain prefix-width
        # semantics. Ordinary carets are snapped to whole graphemes.
        return column+sum(unit.width for unit in display_units(self.text,ascii_only,tab_size,column,
                          start=start+item.offsets[index],end=start+offset,origin=start))

    def cell_offset(self, row: int, column: int, ascii_only: bool = False, tab_size: int = 4) -> int:
        start=self.line_start(row); end=self.line_end(row)
        item=self._index_geometry(row,ascii_only,tab_size,column=column)
        if item.simple_ascii: return max(0,min(end-start,int(column+.5)))
        index=max(0,bisect.bisect_right(item.columns,column)-1); x=item.columns[index]
        for unit in display_units(self.text,ascii_only,tab_size,x,
                                  start=start+item.offsets[index],end=end,origin=start):
            if column<x+unit.width:
                return unit.start if column-x<unit.width/2 else unit.end
            x+=unit.width
        return end-start

    def line_view(self, row: int, column: int, width: int, ascii_only: bool = False,
                  tab_size: int = 4) -> tuple[int,Iterator[DisplayUnit]]:
        """Begin near the visible column, retaining original source offsets."""
        start=self.line_start(row); end=self.line_end(row)
        item=self._index_geometry(row,ascii_only,tab_size,column=column)
        if item.simple_ascii:
            visible=min(end-start,max(0,column))
            units=(DisplayUnit(ch,visible+i,visible+i+1,1)
                   for i,ch in enumerate(self.text[start+visible:min(end,start+visible+width)]))
            return visible,units
        index=max(0,bisect.bisect_right(item.columns,column)-1); x=item.columns[index]
        return x,display_units(self.text,ascii_only,tab_size,x,
                               start=start+item.offsets[index],end=end,origin=start)

    def _source_checkpoint(self, row: int, offset: int, *, strict: bool = False) -> int:
        best=0
        for (cached_row,_,_),item in self._line_geometries.items():
            if cached_row!=row: continue
            index=(bisect.bisect_left if strict else bisect.bisect_right)(item.offsets,offset)-1
            if index>=0: best=max(best,item.offsets[index])
        return best

    @property
    def selection(self) -> tuple[int,int] | None:
        if self.anchor is None or self.anchor==self.cursor: return None
        return (min(self.anchor,self.cursor),max(self.anchor,self.cursor))

    def selected_text(self) -> str:
        selection=self.selection
        return self.text[selection[0]:selection[1]] if selection else ''

    def _check_edit_budget(self, length: int, source_bytes: int, newlines: int) -> None:
        # Legacy recovery or a reduced budget can expose an oversized buffer.
        # Permit edits that shrink it so the user can bring it back under cap.
        if length>self.max_chars and length>len(self.text):
            raise MDBMError('Document edit exceeds the configured size budget.')
        encoded_bytes=source_bytes+newlines*(len(self.newline.encode('utf-8'))-1)+(3 if self.bom else 0)
        if encoded_bytes>self.max_bytes and encoded_bytes>self.encoded_size:
            raise MDBMError('Document edit exceeds the encoded UTF-8 size budget.')

    def _replace(self, start: int, end: int, inserted: str) -> None:
        if self.readonly: raise MDBMError('GitHub document is read-only. Open a local file to edit.')
        deleted=self.text[start:end]
        source_bytes=self._utf8_bytes-len(deleted.encode('utf-8'))+len(inserted.encode('utf-8'))
        newlines=self.line_count-1-deleted.count('\n')+inserted.count('\n')
        self._check_edit_budget(len(self.text)-(end-start)+len(inserted),source_bytes,newlines)
        if self._geometry_source is not self.text: self._line_geometries.clear()
        first,last=self.row_of(start),self.row_of(end)
        row_shift=inserted.count('\n')-(last-first)
        geometries: collections.OrderedDict[tuple[int,bool,int],LineGeometry]=collections.OrderedDict()
        for (row,ascii_only,tab_size),item in self._line_geometries.items():
            if row==first: item.truncate(start-self.line_start(first))
            elif first<row<=last: continue
            geometries[(row+row_shift if row>last else row,ascii_only,tab_size)]=item
        self._line_geometries=geometries
        self.text=self.text[:start]+inserted+self.text[end:]; self._utf8_bytes=source_bytes
        self._geometry_source=self.text
        # An O(lines) compact integer index, not a list of copied source lines.
        lo=bisect.bisect_right(self._line_starts,start)
        hi=bisect.bisect_right(self._line_starts,end)
        shift=len(inserted)-(end-start)
        starts=self._line_starts[:lo]
        starts.extend(start+m.end() for m in re.finditer('\n',inserted))
        starts.extend(v+shift for v in self._line_starts[hi:])
        self._line_starts=starts
        self.generation+=1; self.last_edit=time.monotonic(); self.goal_column=None

    def _minimal_change(self, start: int, end: int, inserted: str) -> tuple[int,int,str]:
        """Retain only changed source, comparing long common edges in chunks."""
        limit=min(end-start,len(inserted)); prefix=0
        while prefix<limit:
            stop=min(limit,prefix+65536)
            old=self.text[start+prefix:start+stop]; new=inserted[prefix:stop]
            if old!=new:
                prefix+=next(i for i,(a,b) in enumerate(zip(old,new)) if a!=b)
                break
            prefix=stop
        limit=min(end-start-prefix,len(inserted)-prefix); suffix=0
        while suffix<limit:
            count=min(65536,limit-suffix)
            old=self.text[end-suffix-count:end-suffix]
            new=inserted[len(inserted)-suffix-count:len(inserted)-suffix]
            if old!=new:
                suffix+=next(i for i,(a,b) in enumerate(zip(reversed(old),reversed(new))) if a!=b)
                break
            suffix+=count
        return start+prefix,end-suffix,inserted[prefix:len(inserted)-suffix]

    def replace_range(self, start: int, end: int, inserted: str,
                      cursor: int | None = None, anchor: int | None = None) -> None:
        start,end=max(0,min(len(self.text),start)),max(0,min(len(self.text),end))
        if end<start: start,end=end,start
        length=len(self.text)-(end-start)+len(inserted)
        if length>self.max_chars and length>len(self.text):
            raise MDBMError('Document edit exceeds the configured size budget.')
        after=max(0,min(length,start+len(inserted) if cursor is None else cursor))
        anchor=None if anchor is None else max(0,min(length,anchor))
        start,end,inserted=self._minimal_change(start,end,inserted)
        delta=EditDelta(start,self.text[start:end],inserted,self.cursor,self.anchor,after,anchor)
        if delta.deleted==delta.inserted:
            self.cursor=max(0,min(len(self.text),after)); self.anchor=anchor; return
        self._replace(start,end,inserted)
        self.cursor=max(0,min(len(self.text),after)); self.anchor=anchor
        self.undo_stack.append(delta); self.undo_bytes+=delta.size; self.redo_stack.clear()
        while self.undo_stack and (self.undo_bytes>MAX_UNDO_BYTES or len(self.undo_stack)>MAX_UNDO_STEPS):
            self.undo_bytes-=self.undo_stack.popleft().size

    def _plan_replace_all(self, needle: str, value: str) -> tuple[int,int,int,str]:
        """Return match count and the bounded minimal source replacement."""
        if self.readonly: raise MDBMError('GitHub document is read-only.')
        if not needle: raise MDBMError('Find text must not be empty.')
        count=self.text.count(needle)
        if not count: return 0,0,0,''
        # A small search term and a large replacement can otherwise allocate
        # gigabytes before replace_range gets to enforce the document cap.
        length=len(self.text)+count*(len(value)-len(needle))
        source_bytes=self._utf8_bytes+count*(len(value.encode('utf-8'))-len(needle.encode('utf-8')))
        newlines=self.line_count-1+count*(value.count('\n')-needle.count('\n'))
        self._check_edit_budget(length,source_bytes,newlines)
        start,end,inserted=self._minimal_change(0,len(self.text),self.text.replace(needle,value))
        return count,start,end,inserted

    def replace_all(self, needle: str, value: str) -> int:
        """Replace nonoverlapping literal matches as one bounded undo step."""
        count,start,end,inserted=self._plan_replace_all(needle,value)
        if count: self.replace_range(start,end,inserted,cursor=0)
        return count

    def insert(self, text: str, sanitize: bool = True) -> None:
        text=clean_paste(text) if sanitize else text
        start,end=self.selection or (self.cursor,self.cursor)
        self.replace_range(start,end,text)

    def undo(self) -> bool:
        if self.readonly: raise MDBMError('GitHub document is read-only.')
        if not self.undo_stack: return False
        d=self.undo_stack[-1]
        self._replace(d.start,d.start+len(d.inserted),d.deleted)
        self.undo_stack.pop(); self.undo_bytes-=d.size
        self.cursor=d.before_cursor; self.anchor=d.before_anchor; self.redo_stack.append(d)
        return True

    def redo(self) -> bool:
        if self.readonly: raise MDBMError('GitHub document is read-only.')
        if not self.redo_stack: return False
        d=self.redo_stack[-1]
        self._replace(d.start,d.start+len(d.deleted),d.inserted)
        self.redo_stack.pop()
        self.cursor=d.after_cursor; self.anchor=d.after_anchor; self.undo_stack.append(d); self.undo_bytes+=d.size
        return True

    def boundary(self, direction: int) -> int:
        row=self.row_of(); start=self.line_start(row); end=self.line_end(row); column=self.cursor-start
        # ASCII source lines have one code point per grapheme (newlines are
        # excluded by line()). Do not enumerate a million hidden graphemes to
        # move the caret by one character. Tabs/controls remain single source
        # graphemes even though their display width may differ.
        if self._geometry(row,False,4).source_ascii:
            return max(0,self.cursor-1) if direction<0 else min(len(self.text),self.cursor+1)
        if direction<0:
            if column==0: return max(0,self.cursor-1)
            previous=start
            checkpoint=self._source_checkpoint(row,column,strict=True)
            for m in GRAPHEMES.finditer(self.text,start+checkpoint,end):
                if m.end()>=self.cursor: return m.start()
                previous=m.end()
            return previous
        if self.cursor>=end: return min(len(self.text),self.cursor+1)
        checkpoint=self._source_checkpoint(row,column)
        for m in GRAPHEMES.finditer(self.text,start+checkpoint,end):
            if m.end()>self.cursor: return m.end()
        return min(len(self.text),self.cursor+1)

    def _snap_position(self, position: int, *, forward: bool = False) -> int:
        position=max(0,min(len(self.text),int(position)))
        if self.text.isascii(): return position
        row=self.row_of(position); start=self.line_start(row); offset=position-start
        if offset and position<self.line_end(row) and not self._geometry(row,False,4).source_ascii:
            checkpoint=self._source_checkpoint(row,offset)
            for match in GRAPHEMES.finditer(self.text,start+checkpoint,self.line_end(row)):
                if match.start()<position<match.end():
                    return match.end() if forward else match.start()
                if match.start()>=position: break
        return position

    def move_to(self, position: int, selecting: bool = False) -> None:
        position=self._snap_position(position)
        if selecting:
            if self.anchor is None: self.anchor=self.cursor
        else: self.anchor=None
        self.cursor=position; self.goal_column=None

    def move(self, direction: str, selecting: bool = False, ascii_only: bool = False,
             tab_size: int = 4, page: int = 10) -> None:
        row=self.row_of(); start=self.line_start(row)
        if not selecting and self.selection and direction in ('left','right'):
            self.cursor=self.selection[0 if direction=='left' else 1]; self.anchor=None
            self.goal_column=None; return
        target=self.cursor
        goal=None
        if direction in ('left','right'):
            target=self.boundary(-1 if direction=='left' else 1); self.goal_column=None
        elif direction in ('up','down','pageup','pagedown'):
            goal=self.goal_column if self.goal_column is not None else self.column_of(row,self.cursor-start,ascii_only,tab_size)
            delta={'up':-1,'down':1,'pageup':-page,'pagedown':page}[direction]
            rr=max(0,min(self.line_count-1,row+delta))
            target=self.line_start(rr)+self.cell_offset(rr,goal,ascii_only,tab_size)
        elif direction=='home': target=start; self.goal_column=None
        elif direction=='end': target=self.line_end(row); self.goal_column=None
        elif direction=='top': target=0
        elif direction=='bottom': target=len(self.text)
        elif direction=='word-right':
            match=regex.search(r'\w+\b|[^\w\s]+',self.text,pos=self.cursor)
            target=match.end() if match else len(self.text)
        elif direction=='word-left':
            match=regex.search(r'\w+|[^\w\s]+',self.text,flags=regex.REVERSE,endpos=self.cursor)
            target=match.start() if match else 0
        self.move_to(target,selecting)
        # Regex word classes can divide one grapheme (ZWJ and Prepend
        # characters are examples). Flooring a forward target would return
        # to the original caret and trap repeated Ctrl+Right/Vim word moves.
        if direction=='word-right' and self.cursor<target: self.cursor=self.boundary(1)
        self.goal_column=goal

    def delete(self, backward: bool = False) -> None:
        if self.selection:
            self.insert(''); return
        other=self.boundary(-1 if backward else 1)
        self.replace_range(min(other,self.cursor),max(other,self.cursor),'')

    def select_word(self, position: int) -> None:
        self.goal_column=None
        row=self.row_of(position); start=self.line_start(row); end=self.line_end(row)
        if end>start and start<=position<=end:
            point=min(position,end-1)
            # Reverse from the pointed character to this token's beginning,
            # then extend forward. Double-click/word-drag must not enumerate
            # every preceding word on a horizontally scrolled source line.
            pattern=r'\w+|[^\w\s]+|\s+'
            left=regex.match(pattern,self.text,pos=start,endpos=point+1,flags=regex.REVERSE)
            if left:
                right=regex.match(pattern,self.text,pos=left.start(),endpos=end)
                if right:
                    self.anchor=self._snap_position(left.start())
                    self.cursor=self._snap_position(right.end(),forward=True); return
        self.anchor=position; self.cursor=position

    def select_line(self, position: int) -> None:
        self.goal_column=None
        row=self.row_of(position)
        self.anchor=self.line_start(row)
        self.cursor=self.line_start(row+1) if row+1<self.line_count else len(self.text)

    def find(self, needle: str, reverse: bool = False, start: int | None = None) -> bool:
        if not needle: return False
        pos=self.cursor if start is None else start
        if reverse:
            found=self.text.rfind(needle,0,max(0,pos))
            if found<0: found=self.text.rfind(needle)
        else:
            found=self.text.find(needle,pos)
            if found<0: found=self.text.find(needle)
        if found<0: return False
        self.anchor=found; self.cursor=found+len(needle); self.goal_column=None; return True


# =============================================================================
# 7. Rooted filesystem operations, conflict-safe publication, private state
# =============================================================================
class SafeFiles:
    def __init__(self, root: Path, max_bytes: int = 16*1024*1024):
        self._input_root=Path(os.path.abspath(root.expanduser()))
        self.root=self._input_root.resolve(strict=True)
        if not self.root.is_dir(): raise PathError('Workspace root must be a directory.')
        self.max_bytes=max_bytes
        self.protected_paths: tuple[Path,...]=()

    def _map_root_alias(self, path: Path) -> Path:
        # Windows cwd/launch arguments can retain an 8.3 root spelling while
        # Path.resolve expands it. The explicitly selected root is an accepted
        # alias; map its suffix onto the canonical root before checking every
        # descendant for links/junctions. Unrelated aliases remain untrusted.
        try: relative=path.relative_to(self._input_root)
        except ValueError: return path
        return self.root/relative

    def resolve(self, path: str | Path, allow_root: bool = False, allow_state: bool = False) -> Path:
        p=Path(path)
        if not p.is_absolute(): p=self.root/p
        p=self._map_root_alias(Path(os.path.abspath(p)))
        try: relative=p.relative_to(self.root)
        except ValueError: raise PathError('Path escapes the workspace root.') from None
        if not relative.parts and not allow_root: raise PathError('The workspace root is not a file target.')
        protected=(self._map_root_alias(Path(os.path.abspath(root))) for root in self.protected_paths)
        if not allow_state and (any(part.casefold()=='.mdbm' for part in relative.parts) or any(p==root or p.is_relative_to(root) for root in protected)):
            raise PathError('MDBM recovery/state paths are protected.')
        if any(unsafe_codepoint(ch) for ch in str(relative)):
            raise PathError('Control characters in paths are not accepted.')
        if os.name=='nt' and any(':' in part or part.rstrip(' .')!=part or part.split('.')[0].upper() in {'CON','PRN','AUX','NUL',*(f'COM{i}' for i in range(1,10)),*(f'LPT{i}' for i in range(1,10))} for part in relative.parts):
            raise PathError('Windows device names, streams and ambiguous trailing characters are not permitted.')
        current=self.root
        for part in relative.parts:
            current=current/part
            if current.is_symlink() or getattr(current,'is_junction',lambda:False)():
                raise PathError('Symbolic links and junctions are not accepted for workspace operations.')
        resolved=p.resolve(strict=False)
        if not resolved.is_relative_to(self.root):
            raise PathError('Resolved path escapes the workspace root.')
        return resolved

    def raw_read(self, path: Path, *, cancelled: Callable[[],bool] | None = None) -> tuple[bytes,Fingerprint]:
        if cancelled is not None and cancelled(): raise CancelledWork()
        path=self.resolve(path)
        flags=os.O_RDONLY | getattr(os,'O_BINARY',0) | getattr(os,'O_NOFOLLOW',0)
        # FIFO open can block indefinitely before the regular-file fstat check.
        # A stalled read also stalls its bounded disk worker and shutdown. On
        # POSIX, open nonblocking first; regular-file reads are unaffected.
        if os.name=='posix': flags|=getattr(os,'O_NONBLOCK',0)
        try:
            fd=os.open(path,flags)
            with os.fdopen(fd,'rb') as f:
                st=os.fstat(f.fileno())
                if not stat.S_ISREG(st.st_mode): raise PathError('Only regular files can be opened.')
                if st.st_size>self.max_bytes: raise PathError('File exceeds the configured size limit.')
                if cancelled is None: raw=f.read(self.max_bytes+1)
                else:
                    chunks=[]; size=0
                    while size<=self.max_bytes:
                        if cancelled(): raise CancelledWork()
                        chunk=f.read(min(65536,self.max_bytes+1-size))
                        if not chunk: break
                        chunks.append(chunk); size+=len(chunk)
                    raw=b''.join(chunks); chunks.clear()
                after=os.fstat(f.fileno())
            if len(raw)>self.max_bytes: raise PathError('File exceeds the configured size limit.')
            if (st.st_mtime_ns,st.st_size)!=(after.st_mtime_ns,after.st_size):
                raise ConflictError('File changed while it was being read; try again.')
            self.resolve(path)
            return raw,Fingerprint(hashlib.sha256(raw).hexdigest(),len(raw),after.st_mtime_ns,after.st_ino,after.st_dev)
        except OSError as exc:
            raise PathError(display_text(exc)) from None

    def fingerprint(self, path: Path) -> Fingerprint | None:
        p=self.resolve(path)
        if not p.exists(): return None
        return self.raw_read(p)[1]

    def load(self, path: str | Path, *, cancelled: Callable[[],bool] | None = None) -> LoadedFile:
        p=self.resolve(path)
        raw,fp=self.raw_read(p) if cancelled is None else self.raw_read(p,cancelled=cancelled)
        if cancelled is not None and cancelled(): raise CancelledWork()
        try:
            bom=raw.startswith(codecs.BOM_UTF8)
            text=raw.decode('utf-8-sig' if bom else 'utf-8')
        except UnicodeDecodeError:
            raise PathError('This is not a valid UTF-8 text file; no changes were made.') from None
        crlf=text.count('\r\n'); cr=text.count('\r')-crlf; lf=text.count('\n')-crlf
        dominant=max((crlf,'\r\n'),(lf,'\n'),(cr,'\r'),key=lambda v:v[0])[1] if any((crlf,lf,cr)) else '\n'
        normalized=text.replace('\r\n','\n').replace('\r','\n')
        return LoadedFile(normalized,p,fp,dominant,bom,sum(v>0 for v in (crlf,lf,cr))>1)

    def save(self, path: str | Path, text: str, expected: Fingerprint | None,
             newline: str = '\n', bom: bool = False) -> Fingerprint:
        p=self.resolve(path)
        if not p.parent.is_dir(): raise PathError('Destination directory does not exist.')
        raw=(codecs.BOM_UTF8 if bom else b'')+text.replace('\n',newline).encode('utf-8')
        if len(raw)>self.max_bytes: raise PathError('Encoded file exceeds the size budget.')
        current=self.fingerprint(p)
        if current!=expected:
            raise ConflictError('The destination changed on disk. Review it before overwriting.')
        fd=-1; tmp: Path | None=None
        try:
            mode=stat.S_IMODE(p.stat().st_mode) if current else 0o600
            fd,name=tempfile.mkstemp(prefix='.mdbm-save-',dir=p.parent); tmp=Path(name)
            with os.fdopen(fd,'wb') as f:
                fd=-1; f.write(raw); f.flush()
                # Synchronize permission metadata along with the staged bytes.
                # A chmod after fsync can leave the published mode non-durable.
                if hasattr(os,'fchmod'): os.fchmod(f.fileno(),mode)
                os.fsync(f.fileno())
            self.resolve(p)
            if self.fingerprint(p)!=expected:
                raise ConflictError('The destination changed during save; original preserved.')
            if expected is None:
                # Hard-link publication is atomic and refuses an existing destination.
                try: os.link(tmp,p)
                except FileExistsError: raise ConflictError('Destination appeared during save; original preserved.') from None
                except OSError as exc:
                    raise PathError('No-clobber atomic creation is unavailable here: '+display_text(exc)) from None
                tmp.unlink(); tmp=None
            else:
                os.replace(tmp,p); tmp=None
            self._sync_dir(p.parent)
            result=self.fingerprint(p)
            if result is None: raise PathError('Saved file unexpectedly disappeared.')
            return result
        except OSError as exc:
            raise PathError('Save failed: '+display_text(exc)) from None
        finally:
            if fd>=0: os.close(fd)
            if tmp is not None:
                with contextlib.suppress(OSError): tmp.unlink()

    @staticmethod
    def _sync_dir(path: Path) -> None:
        if os.name!='posix': return
        with contextlib.suppress(OSError):
            fd=os.open(path,os.O_RDONLY|getattr(os,'O_DIRECTORY',0))
            try: os.fsync(fd)
            finally: os.close(fd)

    def mkdir(self, path: str | Path) -> Path:
        p=self.resolve(path)
        try: p.mkdir(mode=0o700)
        except OSError as exc: raise PathError(display_text(exc)) from None
        return p

    @staticmethod
    def _rename_directory_noreplace(src: Path, dst: Path) -> None:
        """Publish a directory rename without replacing a racing destination.

        A prior exists() check alone cannot guard POSIX rename(), which can
        replace an empty directory created by another process in between.
        Fail closed if the host lacks an atomic no-replace rename primitive.
        """
        if os.name=='nt':
            # Windows os.rename rejects an existing destination by contract.
            try: os.rename(src,dst)
            except FileExistsError: raise ConflictError('Destination already exists.') from None
            except OSError as exc: raise PathError('Directory move failed: '+display_text(exc)) from None
            return
        if os.name!='posix' or not (sys.platform.startswith('linux') or sys.platform=='darwin'):
            raise PathError('Atomic no-clobber directory move is unavailable on this platform.')
        import ctypes
        libc=ctypes.CDLL(None,use_errno=True)
        if sys.platform.startswith('linux'):
            rename=getattr(libc,'renameat2',None)
            if rename is None:
                raise PathError('Atomic no-clobber directory move is unavailable on this system.')
            rename.argtypes=[ctypes.c_int,ctypes.c_char_p,ctypes.c_int,ctypes.c_char_p,ctypes.c_uint]
            rename.restype=ctypes.c_int
            # Linux AT_FDCWD=-100 and RENAME_NOREPLACE=1.
            status=rename(-100,os.fsencode(src),-100,os.fsencode(dst),1)
        else:
            rename=getattr(libc,'renamex_np',None)
            if rename is None:
                raise PathError('Atomic no-clobber directory move is unavailable on this system.')
            rename.argtypes=[ctypes.c_char_p,ctypes.c_char_p,ctypes.c_uint]
            rename.restype=ctypes.c_int
            # Darwin RENAME_EXCL=0x4, a no-replace directory rename.
            status=rename(os.fsencode(src),os.fsencode(dst),4)
        if status:
            code=ctypes.get_errno()
            if code in (errno.EEXIST,errno.ENOTEMPTY):
                raise ConflictError('Destination already exists.') from None
            raise PathError('Directory move failed: '+os.strerror(code)) from None

    def move(self, source: str | Path, destination: str | Path) -> Path:
        src,dst=self.resolve(source),self.resolve(destination)
        if src==dst: return src
        if dst.exists() or dst.is_symlink(): raise ConflictError('Destination already exists; move does not overwrite.')
        if not dst.parent.is_dir(): raise PathError('Destination directory does not exist.')
        if src.is_dir():
            if dst.is_relative_to(src): raise PathError('Cannot move a directory into itself.')
            self._rename_directory_noreplace(src,dst)
            # A successful rename changes directory entries in both parents.
            # Sync the destination first, then the removed source entry;
            # avoid redundant sync when the move stays within one directory.
            self._sync_dir(dst.parent)
            if src.parent!=dst.parent: self._sync_dir(src.parent)
        else:
            raw,fp=self.raw_read(src)
            # Exact bytes preserved; no newline normalization during a move.
            # A file Move must also retain POSIX permission bits. Otherwise
            # staging via mkstemp silently turns read-only/executable files
            # into 0600 files. Refuse a replaced source inode before staging.
            source_mode=None; source_times=None
            if os.name=='posix':
                try: source_stat=src.stat(follow_symlinks=False)
                except OSError as exc:
                    raise PathError('Source metadata unavailable during move: '+display_text(exc)) from None
                if (not stat.S_ISREG(source_stat.st_mode) or
                    (source_stat.st_dev,source_stat.st_ino)!=(fp.device,fp.inode)):
                    raise ConflictError('Source changed during move; original preserved.')
                source_mode=stat.S_IMODE(source_stat.st_mode)
                # File Move is a copy across filesystems. Retain the source's
                # observed times instead of publishing a newly dated file.
                source_times=(source_stat.st_atime_ns,source_stat.st_mtime_ns)
            self._copy_exact_exclusive(dst,raw,source_mode,source_times,source=src,expected=fp)
            if self.fingerprint(src)!=fp:
                raise ConflictError('Source changed during move; both files retained.')
            self.resolve(src)
            try: src.unlink()
            except OSError as exc: raise PathError('Destination copied, but source could not be removed: '+display_text(exc)) from None
            self._sync_dir(src.parent)
        return dst

    def _copy_exact_exclusive(self, dst: Path, raw: bytes, mode: int | None = None,
                              times: tuple[int,int] | None = None, *, source: Path | None = None,
                              expected: Fingerprint | None = None) -> None:
        # Stage full bytes before publishing. Writing directly to an O_EXCL
        # destination could expose a partial file if write/fsync failed.
        # The sibling hard link is atomic and refuses a competing destination.
        fd=-1; tmp: Path | None=None
        try:
            fd,name=tempfile.mkstemp(prefix='.mdbm-save-',dir=dst.parent); tmp=Path(name)
            with os.fdopen(fd,'wb') as f:
                fd=-1; f.write(raw); f.flush()
                # Set mode before publication; fsync includes both content
                # and permission metadata. chmod failure leaves no dest.
                if mode is not None: os.fchmod(f.fileno(),mode)
                # Apply timestamps to the staged inode before syncing it.
                # A failure leaves the original and final destination intact.
                if times is not None: os.utime(f.fileno(),ns=times)
                os.fsync(f.fileno())
            self.resolve(dst)
            # A source removed or modified while we staged the destination
            # must not leave an unsolicited stale copy. Recheck the complete
            # fingerprint before publishing; the post-link check in move()
            # still protects the source from changes in the final race window.
            if source is not None and self.fingerprint(source)!=expected:
                raise ConflictError('Source changed while staging move; destination not published.')
            try: os.link(tmp,dst)
            except FileExistsError: raise ConflictError('Destination already exists.') from None
            except OSError as exc:
                raise PathError('No-clobber atomic move publication is unavailable here: '+display_text(exc)) from None
            tmp.unlink(); tmp=None
            self._sync_dir(dst.parent)
        except OSError as exc:
            raise PathError('Move copy failed: '+display_text(exc)) from None
        finally:
            if fd>=0: os.close(fd)
            if tmp is not None:
                with contextlib.suppress(OSError): tmp.unlink()

    def trash(self, path: str | Path) -> None:
        p=self.resolve(path)
        if send2trash is None: raise PathError('Send2Trash is unavailable. Nothing was deleted.')
        try: send2trash(str(p))
        except Exception as exc: raise PathError('Trash failed; no permanent-delete fallback: '+display_text(exc)) from None

    def entries(self, path: Path, cancelled: Callable[[],bool] | None = None) -> list[tuple[Path,bool,bool]]:
        p=self.resolve(path,allow_root=True)
        try:
            with os.scandir(p) as it:
                result=[]
                for index,item in enumerate(it):
                    if index%64==0 and cancelled and cancelled(): raise CancelledWork()
                    if item.name in ('.mdbm','.git','__pycache__','.pytest_cache','.venv') or item.name.startswith('.mdbm-save-'):
                        continue
                    symlink=item.is_symlink() or getattr(Path(item.path),'is_junction',lambda:False)()
                    result.append((Path(item.path),item.is_dir(follow_symlinks=False),symlink))
                    if len(result)>=20000: break
            if cancelled and cancelled(): raise CancelledWork()
            return sorted(result,key=lambda v:(not v[1],v[0].name.casefold()))
        except OSError as exc: raise PathError(display_text(exc)) from None


def fingerprint_from_json(value: Any) -> Fingerprint | None:
    if value is None: return None
    if not isinstance(value,dict) or set(value)!={'sha256','size','mtime_ns','inode','device'}: raise MDBMError('Invalid recovery fingerprint')
    if not isinstance(value['sha256'],str) or not re.fullmatch('[0-9a-f]{64}',value['sha256']): raise MDBMError('Invalid recovery digest')
    if any(type(value[k]) is not int or value[k]<0 for k in ('size','mtime_ns','inode','device')): raise MDBMError('Invalid recovery metadata')
    return Fingerprint(**value)


def _windows_process_alive(pid: int) -> bool:
    """Non-signalling liveness probe; inaccessible/unknown owners remain live."""
    try:
        import ctypes
        from ctypes import wintypes
        kernel32=ctypes.WinDLL('kernel32',use_last_error=True)
        kernel32.OpenProcess.argtypes=[wintypes.DWORD,wintypes.BOOL,wintypes.DWORD]
        kernel32.OpenProcess.restype=wintypes.HANDLE
        kernel32.WaitForSingleObject.argtypes=[wintypes.HANDLE,wintypes.DWORD]
        kernel32.WaitForSingleObject.restype=wintypes.DWORD
        kernel32.CloseHandle.argtypes=[wintypes.HANDLE]
        kernel32.CloseHandle.restype=wintypes.BOOL
        handle=kernel32.OpenProcess(0x00100000,False,pid)  # SYNCHRONIZE only.
        if not handle:
            return ctypes.get_last_error()!=87  # ERROR_INVALID_PARAMETER: no such PID.
        try:
            # A process handle is signalled only after exit. Zero timeout never
            # blocks; timeout, failure and unknown results preserve the lock.
            return kernel32.WaitForSingleObject(handle,0)!=0  # WAIT_OBJECT_0.
        finally:
            kernel32.CloseHandle(handle)
    except (ImportError,AttributeError,OSError):
        return True


def _process_alive(pid: Any) -> bool:
    if type(pid) is not int or not 1<=pid<=2**31-1: return True
    if pid==os.getpid(): return True
    if os.name=='nt':
        # os.kill(pid,0) sends CTRL_C_EVENT on Windows; it is not a safe probe.
        return _windows_process_alive(pid)
    if os.name!='posix': return True
    try: os.kill(pid,0)
    except ProcessLookupError: return False
    except (PermissionError,OSError): pass
    return True


SESSION_BYTES = 1024 * 1024
PERSISTED_NAVIGATION_BYTES = 16 * 1024
PERSISTED_FILTER_BYTES = 1024
RECOVERY_MANIFEST_BYTES = 16 * 1024 * 1024
RECOVERY_PAGE_SIZE = 24
RECOVERY_METADATA_CACHE_BYTES = 4 * 1024 * 1024
RECOVERY_METADATA_CACHE_ENTRIES = 128
_RECOVERY_NAME = re.compile(r'recovery(?:-[0-9a-f]{32})?\.json\Z')
_STATE_LEASE_NAME = re.compile(r'lease-[0-9a-f]{32}\.json\Z')
_RECOVERY_BLOB = re.compile(r'content-([0-9a-f]{64})\.bin\Z')
_JSON_STRING_SPECIAL = re.compile(r'["\\]')
_JSON_WHITESPACE = re.compile(r'[ \t\r\n]+')


class StateFileLock:
    """Kernel lock on a persistent inode; the guard file is never unlinked."""
    def __init__(self, path: Path, blocking: bool = False,
                 *, cancelled: Callable[[],bool] | None = None):
        self.fd: int | None=None
        if cancelled is not None and cancelled(): raise CancelledWork()
        if path.is_symlink() or getattr(path,'is_junction',lambda:False)():
            raise MDBMError('State guards must not be links.')
        # Guard filenames may be tampered with externally. On POSIX a FIFO
        # or device must not block *before* fstat can reject its type; this
        # does not change flock's independent LOCK_NB/blocking semantics.
        flags=os.O_RDWR|os.O_CREAT|getattr(os,'O_NOFOLLOW',0)
        if os.name=='posix': flags|=getattr(os,'O_NONBLOCK',0)
        fd=os.open(path,flags,0o600)
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode): raise MDBMError('Invalid state guard.')
            if os.fstat(fd).st_size==0: os.write(fd,b'0')
            os.lseek(fd,0,os.SEEK_SET)
            if os.name=='posix':
                import fcntl
                if cancelled is None:
                    fcntl.flock(fd,fcntl.LOCK_EX|(0 if blocking else fcntl.LOCK_NB))
                else:
                    while True:
                        if cancelled(): raise CancelledWork()
                        try:
                            fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB); break
                        except OSError as exc:
                            if not blocking or exc.errno not in (errno.EACCES,errno.EAGAIN): raise
                            time.sleep(.025)
            elif os.name=='nt':
                import msvcrt
                while True:
                    if cancelled is not None and cancelled(): raise CancelledWork()
                    try:
                        msvcrt.locking(fd,msvcrt.LK_NBLCK,1); break
                    except OSError as exc:
                        if not blocking or exc.errno not in (errno.EACCES,errno.EAGAIN,errno.EDEADLK): raise
                        time.sleep(.025)
            else: raise MDBMError('This platform has no supported private-state locking primitive.')
            self.fd=fd
        except BaseException:
            os.close(fd); raise

    def close(self) -> None:
        if self.fd is None: return
        fd,self.fd=self.fd,None
        try:
            if os.name=='posix':
                import fcntl
                fcntl.flock(fd,fcntl.LOCK_UN)
            elif os.name=='nt':
                import msvcrt
                os.lseek(fd,0,os.SEEK_SET); msvcrt.locking(fd,msvcrt.LK_UNLCK,1)
        finally: os.close(fd)

    def __enter__(self) -> StateFileLock: return self
    def __exit__(self, *args: Any) -> None: self.close()


class RecoveryJSONReader:
    """Read an old JSON envelope one field/document at a time, skipping text.

    A 32-document ASCII-escaped legacy bundle can be far larger than eight
    documents. Framing values before json.loads avoids a second aggregate raw
    copy, and inventory never materializes document text.
    """
    def __init__(self, stream: Any, max_bytes: int, metadata_only: bool, file_bytes: int = 0,
                 cancelled: Callable[[],bool] | None = None, *, hash_contents: bool = False):
        self.stream=stream; self.buffer=''; self.position=0
        self.max_bytes=max_bytes; self.metadata_only=metadata_only
        self.metadata_bytes=0; self.file_bytes=file_bytes; self.cancelled=cancelled
        self.content_hash=hashlib.sha256() if hash_contents else None
        self.content_bytes=0

    def peek(self) -> str:
        if self.position==len(self.buffer):
            if self.cancelled is not None and self.cancelled(): raise CancelledWork()
            self.buffer=self.stream.read(65536); self.position=0
            if self.content_hash is not None:
                raw=self.buffer.encode('utf-8')
                self.content_hash.update(raw); self.content_bytes+=len(raw)
        return self.buffer[self.position:self.position+1]

    def _charge_metadata(self, size: int) -> None:
        self.metadata_bytes+=size
        if self.metadata_bytes>RECOVERY_MANIFEST_BYTES:
            raise MDBMError('Recovery metadata exceeds its aggregate size limit.')

    def whitespace(self) -> None:
        while self.peek():
            # Only JSON's four whitespace characters are syntax. Charge them
            # too: a mostly-whitespace legacy envelope must not evade the
            # metadata cap and monopolize the disk worker for gigabytes.
            match=_JSON_WHITESPACE.match(self.buffer,self.position)
            if match is None: return
            self._charge_metadata(match.end()-self.position)
            self.position=match.end()

    def expect(self, value: str) -> None:
        self.whitespace()
        if self.peek()!=value: raise MDBMError('Invalid recovery JSON framing.')
        self.position+=1; self._charge_metadata(1)

    def value(self, limit: int, capture: bool = True, metadata: bool = True) -> Any:
        self.whitespace(); first=self.peek()
        if not first: raise MDBMError('Truncated recovery JSON.')
        parts=[]; length=0; depth=0; quoted=False; escaped=False; started=False
        while True:
            if not self.peek(): raise MDBMError('Truncated recovery JSON value.')
            start=self.position
            while self.position<len(self.buffer):
                if quoted and not escaped:
                    special=_JSON_STRING_SPECIAL.search(self.buffer,self.position)
                    if special is None:
                        self.position=len(self.buffer); break
                    self.position=special.start()
                ch=self.buffer[self.position]
                if started and not quoted and depth==0 and (ch.isspace() or ch in ',]}'):
                    break
                self.position+=1; started=True
                if quoted:
                    if escaped: escaped=False
                    elif ch=='\\': escaped=True
                    elif ch=='"': quoted=False
                elif ch=='"': quoted=True
                elif ch in '[{': depth+=1
                elif ch in ']}': depth-=1
                if not quoted and depth==0 and (first=='"' or first in '[{'):
                    break
            chunk=self.buffer[start:self.position]; length+=len(chunk)
            if length>limit: raise MDBMError('Recovery field exceeds its size limit.')
            if metadata: self._charge_metadata(len(chunk.encode('utf-8')))
            if capture: parts.append(chunk)
            finished=(not quoted and depth==0 and ((first=='"' or first in '[{') or
                       self.position<len(self.buffer)))
            if finished: break
        if not capture: return None
        try: return json.loads(''.join(parts))
        except (ValueError,RecursionError) as exc: raise MDBMError('Invalid recovery JSON: '+display_text(exc)) from None

    def object(self, document: bool = False) -> dict[str,Any]:
        self.expect('{'); result={}; self.whitespace()
        if self.peek()=='}': self.position+=1; self._charge_metadata(1); return result
        while True:
            if len(result)>=64: raise MDBMError('Recovery object has too many fields.')
            key=self.value(256)
            if not isinstance(key,str) or key in result: raise MDBMError('Invalid or duplicate recovery key.')
            self.expect(':')
            if key=='documents' and not document:
                self.expect('['); documents=[]; self.whitespace()
                if self.peek()!=']':
                    while True:
                        if len(documents)>=MAX_OPEN_DOCUMENTS: raise MDBMError('Recovery exceeds the document limit.')
                        documents.append(self.object(True)); self.whitespace()
                        if self.peek()==']': break
                        self.expect(',')
                self.expect(']'); result[key]=documents
            elif key=='text':
                value=self.value(self.max_bytes*6+2,not self.metadata_only,False)
                if not self.metadata_only: result[key]=value
                else: result[key]=None
            else: result[key]=self.value(RECOVERY_MANIFEST_BYTES)
            if key=='schema' and result[key]=='mdbm-recovery/3.0' and self.file_bytes>RECOVERY_MANIFEST_BYTES:
                raise MDBMError('Recovery manifest exceeds its size limit.')
            self.whitespace()
            if self.peek()=='}': self.position+=1; self._charge_metadata(1); return result
            self.expect(',')

    def read(self) -> dict[str,Any]:
        result=self.object(); self.whitespace()
        if self.peek(): raise MDBMError('Trailing recovery JSON content.')
        return result


@dataclass(frozen=True, slots=True)
class RecoveryMetadataCacheEntry:
    revision: tuple[int,int,int,int,int]
    digest: str
    encoded: bytes


class StateStore:
    """Atomic private state, kernel-backed ownership and bounded recovery blobs."""
    def __init__(self, directory: Path):
        self.directory=directory.absolute(); self.token=uuid.uuid4().hex
        self.enabled=True; self.owns_lock=False; self.diagnostics: list[str]=[]
        self.max_recovery_bytes=16*1024*1024; self.storage_limit: int | None=None
        self._owner_guard: StateFileLock | None=None
        self._metadata_cache: collections.OrderedDict[tuple[str,int,int,int],RecoveryMetadataCacheEntry]=collections.OrderedDict()
        self._metadata_cache_bytes=0
        try:
            if any(p.is_symlink() or getattr(p,'is_junction',lambda:False)() for p in (self.directory,*self.directory.parents)):
                raise MDBMError('State directory must not be a symlink or junction.')
            self.directory.mkdir(mode=0o700,parents=True,exist_ok=True)
            self.directory=self.directory.resolve()
            try: self._owner_guard=StateFileLock(self.directory/'owner.guard')
            except OSError: pass  # A live kernel owner is authoritative.
            if self._owner_guard is not None:
                lock=self._path('lock.json')
                existing=self.read('lock.json',4096) if lock.exists() else None
                modern=(isinstance(existing,dict) and existing.get('protocol')=='kernel-guard/1.0'
                        and isinstance(existing.get('token'),str) and re.fullmatch('[0-9a-f]{32}',existing['token']))
                if lock.exists() and not modern and (not isinstance(existing,dict) or _process_alive(existing.get('pid'))):
                    self._owner_guard.close(); self._owner_guard=None
                else:
                    # Both the stale-owner check and replacement occur while
                    # holding the same persistent guard inode. Another reaper
                    # cannot unlink a newly acquired owner's lock.json.
                    lock.unlink(missing_ok=True)
                    fd,tempname=tempfile.mkstemp(prefix='.owner-',dir=self.directory)
                    try:
                        with os.fdopen(fd,'w',encoding='utf-8') as f:
                            json.dump({'pid':os.getpid(),'token':self.token,'protocol':'kernel-guard/1.0'},f)
                            f.flush(); os.fsync(f.fileno())
                        # Atomically publish a complete record without replacing
                        # an unversioned process that raced the kernel guard.
                        os.link(tempname,lock,follow_symlinks=False)
                        self.owns_lock=True; SafeFiles._sync_dir(self.directory)
                    except FileExistsError:
                        self._owner_guard.close(); self._owner_guard=None
                    finally:
                        with contextlib.suppress(OSError): Path(tempname).unlink()
            if not self.owns_lock:
                self.diagnostics.append('Another instance owns session state; this instance uses an isolated recovery file.')
            self._write_json('lease-'+self.token+'.json',{'pid':os.getpid(),'token':self.token,'primary':self.owns_lock})
        except (OSError,MDBMError) as exc:
            if self.owns_lock:
                with contextlib.suppress(OSError,MDBMError): self._path('lock.json').unlink()
            if self._owner_guard: self._owner_guard.close(); self._owner_guard=None
            self.enabled=False; self.owns_lock=False
            self.diagnostics.append('Persistence unavailable: '+display_text(exc))

    @property
    def recovery_name(self) -> str:
        return 'recovery.json' if self.owns_lock else f'recovery-{self.token}.json'

    @property
    def recovery_storage_limit(self) -> int:
        return self.storage_limit if self.storage_limit is not None else max(64*1024*1024,
            4*(MAX_OPEN_DOCUMENTS*self.max_recovery_bytes+RECOVERY_MANIFEST_BYTES))

    def preserve_previous_recovery(self) -> None:
        if not self.enabled or not self.owns_lock: return
        with StateFileLock(self.directory/'recovery.guard',True):
            source=self._path(self.recovery_name)
            if not source.exists(): return
            destination=self._path(f'recovery-{uuid.uuid4().hex}.json')
            try:
                source.rename(destination); SafeFiles._sync_dir(self.directory)
            except OSError as exc: raise MDBMError('Cannot preserve previous recovery: '+display_text(exc)) from None

    def _path(self, name: str) -> Path:
        if not re.fullmatch(r'[a-z0-9-]+\.json',name) and not _RECOVERY_BLOB.fullmatch(name):
            raise MDBMError('Invalid internal state name')
        p=self.directory/name
        if p.is_symlink() or getattr(p,'is_junction',lambda:False)(): raise MDBMError('State files must not be links')
        return p

    def read(self, name: str, max_bytes: int = SESSION_BYTES) -> Any:
        if not self.enabled: return None
        try:
            p=self._path(name)
            # Lease/owner JSON can be inspected while recovery.guard is held.
            # Non-regular replacement paths (especially POSIX FIFOs) must
            # never block that shared transaction; validate the descriptor.
            with self._open_recovery_regular(p) as f: raw=f.read(max_bytes+1)
            if len(raw)>max_bytes: raise MDBMError('State file exceeds its size limit')
            return json.loads(raw)
        except FileNotFoundError: return None
        except (OSError,ValueError,MDBMError,RecursionError) as exc:
            self.diagnostics.append('Ignoring '+name+': '+display_text(exc)); return None

    def _write_bytes(self, name: str, encoded: bytes) -> None:
        p=self._path(name); tmp=None
        try:
            fd,tmpname=tempfile.mkstemp(prefix='.state-',dir=self.directory); tmp=Path(tmpname)
            with os.fdopen(fd,'wb') as f: f.write(encoded); f.flush(); os.fsync(f.fileno())
            self._path(name); os.replace(tmp,p); tmp=None; SafeFiles._sync_dir(self.directory)
        except OSError as exc: raise MDBMError('Cannot persist state: '+display_text(exc)) from None
        finally:
            if tmp is not None:
                with contextlib.suppress(OSError): tmp.unlink()

    def _write_json(self, name: str, value: Any) -> None:
        encoded=json.dumps(value,ensure_ascii=True,separators=(',',':')).encode('utf-8')
        if name=='session.json' and len(encoded)>SESSION_BYTES:
            raise MDBMError('Session metadata exceeds its size limit; previous session retained.')
        self._write_bytes(name,encoded)

    def write(self, name: str, value: Any) -> None:
        if not self.enabled: return
        # Kernel ownership and lease records belong to the StateStore
        # lifecycle, never to generic application-state publication.
        # Allowing their replacement can make a live owner appear stale.
        if name=='lock.json' or _STATE_LEASE_NAME.fullmatch(name):
            raise MDBMError('Ownership metadata is internal; state write rejected.')
        # Content-addressed blobs are not JSON state. Only guarded recovery
        # publication may create or repair them; otherwise a public write
        # can silently corrupt every snapshot sharing the same digest.
        if _RECOVERY_BLOB.fullmatch(name):
            raise MDBMError('Recovery content requires guarded publication; blob retained.')
        # A secondary must not replace the primary's last session, even
        # though its own unsaved work is written to an isolated recovery slot.
        if name=='session.json' and not self.owns_lock:
            raise MDBMError('Another instance owns session state; previous session retained.')
        if _RECOVERY_NAME.fullmatch(name):
            # Recovery files must never fall through to unguarded JSON
            # publication, even for invalid or future-version payloads.
            # Otherwise a secondary could overwrite a live primary snapshot
            # simply by supplying an unrecognized schema.
            if not isinstance(value,dict) or value.get('schema') not in (
                    'mdbm-recovery/1.0','mdbm-recovery/2.0','mdbm-recovery/3.0'):
                raise MDBMError('Unsupported recovery format; snapshot retained.')
            self.write_recovery(name,value)
            return
        self._write_json(name,value)

    def _snapshot_paths(self) -> Iterator[Path]:
        for path in self.directory.iterdir():
            if _RECOVERY_NAME.fullmatch(path.name): yield path

    def _blob_path(self, digest: Any) -> Path:
        if not isinstance(digest,str) or not re.fullmatch('[0-9a-f]{64}',digest):
            raise MDBMError('Invalid recovery content reference.')
        return self._path('content-'+digest+'.bin')

    @staticmethod
    def _open_recovery_regular(path: Path, text: bool = False) -> Any:
        """Reject FIFOs/devices and avoid following replacement symlinks.

        A non-regular archive or content blob must never block while the
        shared recovery.guard is held. O_NONBLOCK prevents FIFO open waits;
        fstat validates the opened descriptor instead of a racy path stat.
        """
        flags=os.O_RDONLY|getattr(os,'O_BINARY',0)|getattr(os,'O_NOFOLLOW',0)
        if os.name=='posix': flags|=getattr(os,'O_NONBLOCK',0)
        fd=os.open(path,flags)
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise MDBMError('Recovery material is not a regular file.')
            # Preserve CRLF syntax bytes for metadata budgets and fingerprints.
            # JSON already defines its own whitespace/escaped-string rules.
            return os.fdopen(fd,'r',encoding='utf-8',newline='') if text else os.fdopen(fd,'rb')
        except BaseException:
            os.close(fd)
            raise

    def _recovery_revision(self, name: str) -> tuple[int,int,int,int,int]:
        """Bounded regular-file identity for a confirmed unreadable archive.

        This is a cooperative cross-process version check, not a content digest:
        recovery.guard serializes MDBM publishers, and descriptor metadata
        prevents a stale UI confirmation from deleting a replaced bad archive.
        """
        if not _RECOVERY_NAME.fullmatch(name):
            raise MDBMError('Invalid recovery snapshot name.')
        with self._open_recovery_regular(self._path(name)) as stream:
            info=os.fstat(stream.fileno())
        return self._stat_revision(info)

    @staticmethod
    def _stat_revision(info: os.stat_result) -> tuple[int,int,int,int,int]:
        return (info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns,info.st_ctime_ns)

    def _forget_recovery_metadata(self, key: tuple[str,int,int,int]) -> None:
        entry=self._metadata_cache.pop(key,None)
        if entry is not None: self._metadata_cache_bytes-=len(entry.encoded)

    def _remember_recovery_metadata(self, key: tuple[str,int,int,int],
                                    revision: tuple[int,int,int,int,int], digest: str,
                                    record: Mapping[str,Any], metadata_bytes: int) -> None:
        # Conservatively allow six ASCII output bytes per raw metadata byte.
        # Skip unusually large metadata before serialization can allocate an
        # oversized temporary cache value. Source text was never captured.
        if metadata_bytes>RECOVERY_METADATA_CACHE_BYTES//6 or RECOVERY_METADATA_CACHE_ENTRIES<1: return
        try:
            encoded=json.dumps(record,ensure_ascii=True,separators=(',',':'),allow_nan=False).encode('utf-8')
            if len(encoded)>RECOVERY_METADATA_CACHE_BYTES: return
            json.loads(encoded)  # Ensure a detached whole-envelope copy also parses within recursion limits.
        except (TypeError,ValueError,OverflowError,RecursionError): return
        self._forget_recovery_metadata(key)
        while self._metadata_cache and (len(self._metadata_cache)>=RECOVERY_METADATA_CACHE_ENTRIES or
                self._metadata_cache_bytes+len(encoded)>RECOVERY_METADATA_CACHE_BYTES):
            self._forget_recovery_metadata(next(iter(self._metadata_cache)))
        self._metadata_cache[key]=RecoveryMetadataCacheEntry(revision,digest,encoded)
        self._metadata_cache_bytes+=len(encoded)

    @staticmethod
    def _recovery_stream_digest(stream: Any, file_bytes: int,
                                cancelled: Callable[[],bool] | None) -> str:
        digest=hashlib.sha256(); size=0
        while True:
            if cancelled is not None and cancelled(): raise CancelledWork()
            text=stream.read(65536)
            if not text: break
            raw=text.encode('utf-8'); size+=len(raw)
            if size>file_bytes:
                raise MDBMError('Recovery archive changed while reading; refresh inventory.')
            digest.update(raw)
        if size!=file_bytes:
            raise MDBMError('Recovery archive changed while reading; refresh inventory.')
        return digest.hexdigest()

    def _read_recovery(self, name: str, max_bytes: int, metadata_only: bool = False,
                       cancelled: Callable[[],bool] | None = None) -> dict[str,Any]:
        if not _RECOVERY_NAME.fullmatch(name): raise MDBMError('Invalid recovery snapshot name.')
        path=self._path(name)
        maximum=MAX_OPEN_DOCUMENTS*(6*max_bytes+RECOVERY_MANIFEST_BYTES)+RECOVERY_MANIFEST_BYTES
        key=(name,max_bytes,RECOVERY_MANIFEST_BYTES,MAX_OPEN_DOCUMENTS)
        with self._open_recovery_regular(path,text=True) as stream:
            info=os.fstat(stream.fileno()); file_bytes=info.st_size
            if file_bytes>maximum: raise MDBMError('Recovery exceeds its aggregate size limit.')
            revision=self._stat_revision(info)
            cached=self._metadata_cache.get(key) if metadata_only else None
            if cached is not None:
                if cached.revision==revision:
                    # File timestamps alone cannot establish byte identity,
                    # particularly after same-size edits or on Windows. Hash
                    # every candidate hit before reusing metadata for Restore,
                    # Discard, ownership checks or blob reachability.
                    try:
                        digest=self._recovery_stream_digest(stream,file_bytes,cancelled)
                        current_revision=self._stat_revision(os.fstat(stream.fileno()))
                    except (OSError,UnicodeError,MDBMError,ValueError):
                        self._forget_recovery_metadata(key)
                        raise
                    if current_revision!=revision:
                        self._forget_recovery_metadata(key)
                        raise MDBMError('Recovery archive changed while reading; refresh inventory.')
                    if digest==cached.digest:
                        self._metadata_cache.move_to_end(key)
                        return json.loads(cached.encoded)
                    stream.seek(0)
                self._forget_recovery_metadata(key)
            reader=RecoveryJSONReader(stream,max_bytes,metadata_only,file_bytes,cancelled,hash_contents=metadata_only)
            record=reader.read()
            completed_revision=self._stat_revision(os.fstat(stream.fileno()))
        schema=record.get('schema')
        if schema not in ('mdbm-recovery/1.0','mdbm-recovery/2.0','mdbm-recovery/3.0'):
            raise MDBMError('Unsupported recovery format.')
        if schema=='mdbm-recovery/3.0':
            if file_bytes>RECOVERY_MANIFEST_BYTES: raise MDBMError('Recovery manifest exceeds its size limit.')
            docs=record.get('documents')
            if not isinstance(docs,list) or not docs or len(docs)>MAX_OPEN_DOCUMENTS:
                raise MDBMError('Invalid recovery document set.')
            if record.get('source_schema') not in ('mdbm-recovery/1.0','mdbm-recovery/2.0') or (
                    record.get('source_schema')=='mdbm-recovery/1.0' and len(docs)!=1):
                raise MDBMError('Invalid recovery source format.')
            for item in docs:
                if not isinstance(item,dict): raise MDBMError('Invalid recovery document metadata.')
                self._blob_path(item.get('content'))
                if type(item.get('bytes')) is not int or not 0<=item['bytes']<=max_bytes:
                    raise MDBMError('Recovery source exceeds its size limit.')
                if item.get('digest')!=item.get('content'): raise MDBMError('Recovery content digest is inconsistent.')
            if not metadata_only:
                hydrated=[]
                for item in docs:
                    if cancelled is not None and cancelled(): raise CancelledWork()
                    blob=self._blob_path(item['content'])
                    chunks=[]; size=0; digest=hashlib.sha256()
                    with self._open_recovery_regular(blob) as stream:
                        while size<=item['bytes']:
                            if cancelled is not None and cancelled(): raise CancelledWork()
                            chunk=stream.read(min(65536,item['bytes']+1-size))
                            if not chunk: break
                            chunks.append(chunk); size+=len(chunk); digest.update(chunk)
                    if size!=item['bytes'] or digest.hexdigest()!=item['digest']:
                        raise MDBMError('Recovery text failed its integrity check.')
                    raw=b''.join(chunks); chunks.clear()
                    hydrated.append(dict(item,text=raw.decode('utf-8')))
                if record.get('source_schema')=='mdbm-recovery/1.0':
                    record={**hydrated[0],'schema':'mdbm-recovery/1.0','root':record.get('root'),
                            'timestamp':record.get('timestamp',0)}
                else: record=dict(record,schema='mdbm-recovery/2.0',documents=hydrated)
        elif not metadata_only:
            docs=[record] if schema=='mdbm-recovery/1.0' else record.get('documents')
            if not isinstance(docs,list) or not docs or len(docs)>MAX_OPEN_DOCUMENTS:
                raise MDBMError('Invalid recovery document set.')
            for item in docs:
                if not isinstance(item,dict) or not isinstance(item.get('text'),str):
                    raise MDBMError('Invalid recovery document source.')
                raw=item['text'].encode('utf-8')
                if len(raw)>max_bytes: raise MDBMError('Recovery source exceeds its size limit.')
                if hashlib.sha256(raw).hexdigest()!=item.get('digest'):
                    raise MDBMError('Recovery text failed its integrity check.')
        if (metadata_only and reader.content_hash is not None and reader.content_bytes==file_bytes
                and completed_revision==revision):
            self._remember_recovery_metadata(key,revision,reader.content_hash.hexdigest(),record,reader.metadata_bytes)
        return record

    def _require_recovery_enabled(self) -> None:
        # A failed StateStore must not create a recovery guard, read through
        # an unsafe state directory, or mutate another owner's archives.
        # Generic write() already fails closed by returning early, but direct
        # recovery entry points also need an explicit boundary.
        if not self.enabled:
            raise MDBMError('Persistence unavailable; recovery access rejected.')

    def read_recovery(self, name: str, max_bytes: int, *,
                      expected_metadata: Mapping[str,Any] | None = None,
                      cancelled: Callable[[],bool] | None = None) -> dict[str,Any]:
        self._require_recovery_enabled()
        # A Restore intent refers to the revision inspected in the confirmation
        # dialog, not whatever another instance published before this worker
        # reached the disk. Keep the comparison and hydration in one guard.
        with StateFileLock(self.directory/'recovery.guard',True,cancelled=cancelled):
            if (expected_metadata is not None and
                    self._read_recovery(name,max_bytes,True,cancelled)!=expected_metadata):
                raise MDBMError('Recovery archive changed since inspection; refresh inventory.')
            return self._read_recovery(name,max_bytes,cancelled=cancelled)

    def recovery_metadata(self, name: str, max_bytes: int, *,
                          cancelled: Callable[[],bool] | None = None) -> dict[str,Any]:
        self._require_recovery_enabled()
        with StateFileLock(self.directory/'recovery.guard',True,cancelled=cancelled):
            return self._read_recovery(name,max_bytes,True,cancelled)

    def inspect_recovery_revision(self, name: str, max_bytes: int, *,
                                  cancelled: Callable[[],bool] | None = None
                                  ) -> tuple[dict[str,Any] | None,str,tuple[int,int,int,int,int] | None]:
        """Inspect readable or damaged archives with one guarded identity."""
        self._require_recovery_enabled()
        with StateFileLock(self.directory/'recovery.guard',True,cancelled=cancelled):
            try: revision=self._recovery_revision(name)
            except (MDBMError,OSError,UnicodeError,ValueError) as exc:
                # Do not offer a destructive action for a missing, special,
                # inaccessible, or otherwise unidentifiable directory entry.
                return None,display_text(exc),None
            try: return self._read_recovery(name,max_bytes,True,cancelled),'',revision
            except (MDBMError,OSError,UnicodeError,ValueError) as exc:
                return None,display_text(exc),revision

    def snapshot_live(self, record: Mapping[str,Any]) -> bool:
        owner=record.get('owner')
        if not isinstance(owner,dict): return False
        token=owner.get('token')
        if not isinstance(token,str) or not re.fullmatch('[0-9a-f]{32}',token): return True
        lease_name='lease-'+token+'.json'
        lease=self.read(lease_name,4096)
        if not isinstance(lease,dict):
            # Only a genuinely absent lease is evidence of a free slot.
            # Do not use _path() here: its link check raises for a suspect
            # lease, and Path.exists() follows dangling symlinks. lstat()
            # sees the directory entry itself, never its target. An I/O
            # error is likewise not proof that the lease disappeared.
            try:
                (self.directory/lease_name).lstat()
            except FileNotFoundError:
                return False
            except OSError:
                return True
            return True
        if lease.get('token')!=token or type(lease.get('primary')) is not bool:
            return True  # Inconsistent ownership metadata is unverified.
        # A lease claiming to be primary is not proof its process stopped
        # when lock.json names a different owner. Corruption or a mislabelled
        # live follower lease must not release the follower's recovery slot.
        # A genuinely terminated PID remains reclaimable.
        return _process_alive(lease.get('pid'))

    def can_modify_recovery(self, name: str, record: Mapping[str,Any]) -> bool:
        if not self.owns_lock: return False
        # A parseable archive may still have missing/inconsistent owner fields.
        # Its tokenized filename also reserves a live follower's slot, as for
        # publication and explicit deletion of unreadable archives. Do not let
        # damaged metadata bypass that independent evidence of ownership.
        match=re.fullmatch(r'recovery-([0-9a-f]{32})\.json',name)
        if match and match.group(1)!=self.token and self.snapshot_live(
                {'owner':{'token':match.group(1)}}):
            return False
        owner=record.get('owner',{})
        return not self.snapshot_live(record) or (isinstance(owner,dict) and owner.get('token')==self.token)

    def recovery_inventory(self, offset: int = 0, limit: int = RECOVERY_PAGE_SIZE,
                           *, before: tuple[int,str] | None = None,
                           strict_storage: bool = False,
                           cancelled: Callable[[],bool] | None = None) -> dict[str,Any]:
        """Page using a stable keyset; retain aggregate storage accounting.

        The interactive inventory is best-effort, but a quota decision cannot
        skip entries whose sizes are inaccessible. The cursor excludes newer
        entries only from the page, never from total counts or storage usage.
        """
        offset=max(0,offset); limit=max(1,min(100,limit)); newest=[]; total_bytes=0; total=0
        if not self.enabled: return {'entries':[],'total':0,'bytes':0,'offset':offset,'limit':limit}
        for path in self._snapshot_paths():
            if cancelled is not None and cancelled(): raise CancelledWork()
            try:
                st=path.lstat()
                if not stat.S_ISREG(st.st_mode):
                    if strict_storage:
                        raise MDBMError('Recovery storage usage cannot be verified: unsafe archive; previous snapshot retained.')
                    item={'name':path.name,'mtime_ns':st.st_mtime_ns,'size':0,'error':'Unsafe state file'}
                else:
                    item={'name':path.name,'mtime_ns':st.st_mtime_ns,'size':st.st_size}
                    total_bytes+=st.st_size
                total+=1
                entry=(item['mtime_ns'],item['name'],item)
                if before is not None and entry[:2]>=before: continue
                if len(newest)<offset+limit: heapq.heappush(newest,entry)
                elif entry[:2]>newest[0][:2]: heapq.heapreplace(newest,entry)
            except OSError as exc:
                if strict_storage:
                    raise MDBMError('Recovery storage usage cannot be verified: '+display_text(exc)) from None
                continue
        for path in self.directory.iterdir():
            if cancelled is not None and cancelled(): raise CancelledWork()
            if _RECOVERY_BLOB.fullmatch(path.name):
                try: total_bytes+=path.lstat().st_size
                except OSError as exc:
                    if strict_storage:
                        raise MDBMError('Recovery storage usage cannot be verified: '+display_text(exc)) from None
        entries=[entry[2] for entry in sorted(newest,reverse=True)[offset:offset+limit]]
        return {'entries':entries,'total':total,'bytes':total_bytes,
                'offset':offset,'limit':limit,'storage_limit':self.recovery_storage_limit}

    def _referenced_blobs(self) -> set[str] | None:
        referenced=set()
        for path in self._snapshot_paths():
            try:
                record=self._read_recovery(path.name,64*1024*1024,True)
                if record.get('schema')=='mdbm-recovery/3.0':
                    referenced.update(item['content'] for item in record['documents'])
            except (OSError,UnicodeError,MDBMError,ValueError):
                # An unreadable manifest may still reference useful data.
                return None
        return referenced

    def _collect_orphan_blobs(self) -> int:
        referenced=self._referenced_blobs()
        if referenced is None: return 0
        removed=0
        for path in self.directory.iterdir():
            match=_RECOVERY_BLOB.fullmatch(path.name)
            if not match or match.group(1) in referenced: continue
            # A directory, FIFO or symlink merely resembling a blob must not
            # interrupt the recovery transaction or be removed by GC. Only
            # regular, unreferenced content is ours to collect.
            try:
                st=path.lstat()
            except FileNotFoundError:
                continue
            # An unstatable entry cannot be safely accounted against the
            # storage quota; keep the existing fail-closed error in that case.
            if not stat.S_ISREG(st.st_mode): continue
            try:
                path.unlink(); removed+=st.st_size
            except FileNotFoundError:
                # A non-cooperating process may have removed it already.
                continue
            except OSError:
                # Windows sharing violations and permission errors can make
                # an *unreferenced* file temporarily undeletable. Its bytes
                # remain charged by recovery_inventory; do not block an
                # otherwise durable snapshot unless the quota is exceeded.
                notice='Recovery orphan cleanup deferred; retained content still counts toward the storage limit.'
                if notice not in self.diagnostics: self.diagnostics.append(notice)
        return removed

    def collect_recovery_garbage(self) -> int:
        if not self.enabled: return 0
        with StateFileLock(self.directory/'recovery.guard',True):
            removed=self._collect_orphan_blobs(); SafeFiles._sync_dir(self.directory); return removed

    def _prepare_recovery(self, value: Mapping[str,Any]) -> tuple[list[dict[str,Any]],dict[str,str],bytes]:
        """Validate and encode a candidate without touching durable snapshots."""
        if not isinstance(value,Mapping) or value.get('schema') not in (
                'mdbm-recovery/1.0','mdbm-recovery/2.0','mdbm-recovery/3.0'):
            raise MDBMError('Unsupported recovery format; previous snapshot retained.')
        schema=value.get('schema'); sources=([value] if schema=='mdbm-recovery/1.0' else value.get('documents'))
        if not isinstance(sources,list) or not sources or len(sources)>MAX_OPEN_DOCUMENTS:
            raise MDBMError('Recovery document set exceeds its limit.')
        docs=[]; texts={}; declared_sizes={}
        seen_ids:set[str]=set()
        seen_paths:set[str]=set()
        root=value.get('root')
        # An absent/invalid workspace cannot be restored, and must not
        # replace an already recoverable archive via the direct state API.
        if (not isinstance(root,str) or not root.strip() or '\x00' in root or
                not os.path.isabs(root) or os.path.normpath(root)!=root):
            # Restore matches the canonical absolute SafeFiles.root exactly.
            # Relative/unnormalized roots can never be selected there, yet
            # would otherwise replace an already recoverable snapshot.
            raise MDBMError('Invalid recovery workspace root; previous snapshot retained.')
        root_base=root
        fields={'document_id','path','text','digest','baseline','fingerprint','cursor','anchor',
                'newline','bom','memories','contents_collapsed','content','bytes'}
        for item in sources:
            if not isinstance(item,dict): raise MDBMError('Invalid recovery document.')
            if schema=='mdbm-recovery/1.0':
                item={k:v for k,v in item.items() if k not in ('schema','root','timestamp')}
            if set(item)-fields: raise MDBMError('Unsupported recovery document metadata.')
            # Validate the minimum metadata needed to hydrate a document
            # *before* replacing its saved recovery manifest. Both legacy and
            # v3 partial publications must meet the same Restore contract.
            baseline=item.get('baseline')
            if not isinstance(baseline,str) or not re.fullmatch('[0-9a-f]{64}',baseline):
                raise MDBMError('Invalid recovery document baseline; previous snapshot retained.')
            # Restore constructs a Fingerprint from this record before touching
            # a live buffer. Validate it here so an unhydratable fingerprint
            # cannot replace the last readable, unsaved snapshot.
            fingerprint_from_json(item.get('fingerprint'))
            path=item.get('path')
            if path is not None and not isinstance(path,str):
                raise MDBMError('Invalid recovery document path; previous snapshot retained.')
            # Restore refuses duplicated live buffer identities/paths. Enforce
            # that same invariant before any durable manifest can replace
            # the previous recoverable snapshot (also for v3 partial writes).
            ident=item.get('document_id')
            if isinstance(ident,str):
                if ident in seen_ids:
                    raise MDBMError('Duplicate recovery document identity; previous snapshot retained.')
                seen_ids.add(ident)
            path=item.get('path')
            if isinstance(path,str) and path:
                # Match the lexical SafeFiles.resolve() boundary without
                # opening paths: a changed/missing source must not prevent
                # preserving dirty text in recovery. Restore will separately
                # verify symlinks, junctions and actual filesystem state.
                if any(unsafe_codepoint(ch) for ch in path):
                    raise MDBMError('Invalid recovery document path; previous snapshot retained.')
                if os.name=='nt':
                    # Win32 path normalization can silently drop trailing dots
                    # and spaces before resolved.parts is checked. Inspect the
                    # original components first, retaining "." and ".." as
                    # legitimate path navigation (bounded below by the root).
                    tail=os.path.splitdrive(path)[1]
                    if any(part.rstrip(' .')!=part
                           for part in re.split(r'[\\/]+',tail)
                           if part not in ('','.','..')):
                        raise MDBMError('Invalid recovery document path; previous snapshot retained.')
                resolved=Path(os.path.abspath(os.path.join(root_base,path)))
                try: parts=resolved.relative_to(Path(root_base)).parts
                except ValueError:
                    raise MDBMError('Invalid recovery document path; previous snapshot retained.') from None
                if not parts or any(part.casefold()=='.mdbm' for part in parts):
                    raise MDBMError('Invalid recovery document path; previous snapshot retained.')
                if os.name=='nt' and any(
                        ':' in part or part.rstrip(' .')!=part or
                        part.split('.')[0].upper() in
                        {'CON','PRN','AUX','NUL',*(f'COM{i}' for i in range(1,10)),
                         *(f'LPT{i}' for i in range(1,10))} for part in parts):
                    raise MDBMError('Invalid recovery document path; previous snapshot retained.')
                key=os.path.normcase(str(resolved))
                if key in seen_paths:
                    raise MDBMError('Duplicate recovery document path; previous snapshot retained.')
                seen_paths.add(key)
            if schema=='mdbm-recovery/3.0':
                digest=item.get('content'); self._blob_path(digest)
                size=item.get('bytes')
                if type(size) is not int or not 0<=size<=self.max_recovery_bytes:
                    raise MDBMError('Recovery source exceeds its size limit.')
                if item.get('digest')!=digest: raise MDBMError('Recovery content digest is inconsistent.')
                # Each digest names one immutable byte stream, irrespective of
                # how many documents share it. A conflicting size in a second
                # document must not overwrite a readable snapshot with a
                # manifest that no reader could subsequently hydrate.
                prior_size=declared_sizes.setdefault(digest,size)
                if prior_size!=size:
                    raise MDBMError('Inconsistent recovery content sizes; previous snapshot retained.')
                docs.append(dict(item)); continue
            text=item.get('text')
            if not isinstance(text,str): raise MDBMError('Invalid recovery source.')
            raw=text.encode('utf-8'); size=len(raw); digest=hashlib.sha256(raw).hexdigest()
            if size>self.max_recovery_bytes: raise MDBMError('Recovery source exceeds its size limit; previous snapshot retained.')
            if digest!=item.get('digest'): raise MDBMError('Recovery text failed its integrity check.')
            docs.append({**{k:v for k,v in item.items() if k!='text'},'content':digest,'bytes':size})
            texts[digest]=text
        source_schema=value.get('source_schema','mdbm-recovery/2.0' if schema=='mdbm-recovery/3.0' else schema)
        if source_schema not in ('mdbm-recovery/1.0','mdbm-recovery/2.0') or (
                source_schema=='mdbm-recovery/1.0' and len(docs)!=1):
            raise MDBMError('Invalid recovery source format.')
        manifest={'schema':'mdbm-recovery/3.0','source_schema':source_schema,
                  'root':value.get('root'),'active_document':value.get('active_document'),
                  'documents':docs,'timestamp':value['timestamp'] if 'timestamp' in value else time.time(),
                  'owner':{'pid':os.getpid(),'token':self.token}}
        try:
            # Python's JSON encoder otherwise publishes NaN/Infinity, which
            # are not JSON values and cannot be consumed by strict readers.
            # Reject invalid metadata before any blob/manifest modification.
            encoded=json.dumps(manifest,ensure_ascii=True,separators=(',',':'),
                               allow_nan=False).encode('utf-8')
        except (TypeError,ValueError,OverflowError,RecursionError) as exc:
            raise MDBMError('Invalid recovery JSON metadata; previous snapshot retained: '+
                            display_text(exc)) from None
        if len(encoded)>RECOVERY_MANIFEST_BYTES:
            raise MDBMError('Recovery metadata exceeds its size limit; previous snapshot retained.')
        return docs,texts,encoded

    def _assert_recovery_writable_locked(self, name: str) -> None:
        """Prevent a secondary or another live owner replacing a recovery slot."""
        if not self.owns_lock and name!=self.recovery_name:
            raise MDBMError('Snapshot retained: another instance owns it.')
        # The token in a follower's archive filename reserves its slot as
        # soon as its live lease is published, even before its first snapshot.
        # Otherwise the primary could preempt that empty path, and the
        # follower's next save would then fail the foreign-owner check.
        match=re.fullmatch(r'recovery-([0-9a-f]{32})\.json',name)
        if match and match.group(1)!=self.token and self.snapshot_live(
                {'owner':{'token':match.group(1)}}):
            raise MDBMError('Snapshot retained: another instance has reserved this recovery slot.')
        path=self._path(name)
        if not path.exists(): return
        try: previous=self._read_recovery(name,self.max_recovery_bytes,True)
        except (OSError,UnicodeError,MDBMError,ValueError):
            raise MDBMError('Existing recovery archive is unreadable; snapshot retained.') from None
        if self.snapshot_live(previous):
            owner=previous.get('owner')
            if not isinstance(owner,dict) or owner.get('token')!=self.token:
                raise MDBMError('Snapshot retained: another instance owns it.')

    def _publish_recovery_locked(self, name: str, docs: list[dict[str,Any]],
                                 texts: dict[str,str], encoded: bytes) -> None:
        """Publish only under recovery.guard, including the quota and GC checks."""
        self._assert_recovery_writable_locked(name)
        self._collect_orphan_blobs()
        usage=self.recovery_inventory(strict_storage=True)['bytes']
        old_size=self._path(name).stat().st_size if self._path(name).exists() else 0
        missing={}; replaced_bytes=0
        for digest,size in {item['content']:item['bytes'] for item in docs}.items():
            blob=self._blob_path(digest)
            if blob.exists():
                with self._open_recovery_regular(blob) as stream:
                    previous_size=os.fstat(stream.fileno()).st_size
                    previous=stream.read(size+1)
                if len(previous)==size and hashlib.sha256(previous).hexdigest()==digest: continue
                replaced_bytes+=previous_size
            missing[digest]=size
        if any(digest not in texts for digest in missing): raise MDBMError('Recovery content is missing.')
        if usage-old_size-replaced_bytes+len(encoded)+sum(missing.values())>self.recovery_storage_limit:
            raise MDBMError('Recovery storage limit reached; previous snapshot retained. Open File → Recovery inventory to discard unneeded archives.')
        for digest in missing: self._write_bytes(self._blob_path(digest).name,texts[digest].encode('utf-8'))
        self._write_bytes(name,encoded)
        self._collect_orphan_blobs()

    def write_recovery(self, name: str, value: Mapping[str,Any]) -> None:
        self._require_recovery_enabled()
        if not _RECOVERY_NAME.fullmatch(name): raise MDBMError('Invalid recovery snapshot name.')
        docs,texts,encoded=self._prepare_recovery(value)
        with StateFileLock(self.directory/'recovery.guard',True):
            self._publish_recovery_locked(name,docs,texts,encoded)

    def recovery(self, doc: DocumentModel, root: Path) -> None:
        if not doc.dirty: return
        self.write(self.recovery_name,{'schema':'mdbm-recovery/1.0','root':str(root),
            'path':str(doc.path) if doc.path else None,'text':doc.text,'digest':doc.digest,
            'baseline':doc._baseline,'fingerprint':dataclasses.asdict(doc.fingerprint) if doc.fingerprint else None,
            'cursor':doc.cursor,'anchor':doc.anchor,'newline':doc.newline,'bom':doc.bom,'timestamp':time.time()})

    def discard_recovery(self, name: str, remaining: Mapping[str,Any] | None = None,
                         allow_invalid: bool = False, *,
                         expected_metadata: Mapping[str,Any] | None = None,
                         expected_unreadable: tuple[int,int,int,int,int] | None = None) -> None:
        self._require_recovery_enabled()
        if not _RECOVERY_NAME.fullmatch(name): raise MDBMError('Invalid recovery snapshot name.')
        # Deleting a damaged archive is destructive even if another writer
        # replaces it with a *different damaged archive*. Never allow callers
        # to bypass the versioned confirmation required by the inventory UI.
        if allow_invalid and expected_unreadable is None:
            raise MDBMError('Unreadable archive discard requires an inspected file revision.')
        # A readable archive is also a selected revision. A direct API caller
        # must not bypass the UI's stale-confirmation protection by omitting
        # inspected metadata, even when it requests only a partial rewrite.
        if not allow_invalid and expected_metadata is None:
            raise MDBMError('Readable archive discard requires inspected metadata.')
        with StateFileLock(self.directory/'recovery.guard',True):
            if expected_unreadable is not None:
                if not allow_invalid:
                    raise MDBMError('An unreadable selection requires explicit discard authorization.')
                # This must run under the *same* transaction guard as unlink.
                # A second corrupt publication is still a changed selection.
                if self._recovery_revision(name)!=expected_unreadable:
                    raise MDBMError('Recovery archive changed since inspection; refresh inventory.')
            try: record=self._read_recovery(name,self.max_recovery_bytes,True)
            except (MDBMError,OSError,UnicodeError,ValueError):
                if not allow_invalid or not self.owns_lock or name==self.recovery_name: raise
                token=name.removeprefix('recovery-').removesuffix('.json')
                if re.fullmatch('[0-9a-f]{32}',token) and self.snapshot_live(
                        {'owner':{'token':token}}):
                    # Apply the same conservative lease check even when the
                    # damaged archive itself has no readable owner metadata.
                    raise MDBMError('Snapshot retained: its instance is active.')
                record={}
            else:
                # A selection is authority for the version the user inspected,
                # not for a successor published while the confirmation was open.
                # This check is inside recovery.guard, before partial rewrite or
                # deletion. An unreadable-discard intent cannot delete an archive
                # that has since become readable either.
                if allow_invalid or (expected_metadata is not None and record != expected_metadata):
                    raise MDBMError('Recovery archive changed since inspection; refresh inventory.')
            if not self.can_modify_recovery(name,record): raise MDBMError('Snapshot retained: another instance owns it.')
            if remaining is None:
                self._path(name).unlink(missing_ok=True); self._collect_orphan_blobs(); SafeFiles._sync_dir(self.directory)
            else:
                # The same guard must cover ownership validation and the
                # partial replacement; another process cannot claim this slot
                # or change the archive between those two operations.
                docs,texts,encoded=self._prepare_recovery(remaining)
                self._publish_recovery_locked(name,docs,texts,encoded)

    def clear_recovery(self) -> None:
        if not self.enabled: return
        with StateFileLock(self.directory/'recovery.guard',True):
            self._path(self.recovery_name).unlink(missing_ok=True)
            self._collect_orphan_blobs(); SafeFiles._sync_dir(self.directory)

    def recovery_candidates(self, max_bytes: int) -> Iterator[tuple[str,dict[str,Any]]]:
        """Compatibility iterator; use keyset paging like startup discovery.

        A concurrent discard must not shift older archives behind a mutable
        positional offset and silently omit a recoverable buffer.
        """
        if not self.enabled: return
        before: tuple[int,str] | None = None
        while True:
            page=self.recovery_inventory(before=before)
            for item in page['entries']:
                try: yield item['name'],self.read_recovery(item['name'],max_bytes)
                except (OSError,UnicodeError,MDBMError,ValueError) as exc:
                    self.diagnostics.append('Ignoring '+item['name']+': '+display_text(exc))
            if not page['entries']: return
            last=page['entries'][-1]
            before=(last['mtime_ns'],last['name'])

    def close(self) -> None:
        if self.enabled:
            with contextlib.suppress(OSError,MDBMError): self._path('lease-'+self.token+'.json').unlink(missing_ok=True)
        if self.enabled and self.owns_lock:
            existing=self.read('lock.json',4096)
            if isinstance(existing,dict) and existing.get('token')==self.token:
                with contextlib.suppress(OSError,MDBMError): self._path('lock.json').unlink()
        self.owns_lock=False; self.enabled=False
        self._metadata_cache.clear(); self._metadata_cache_bytes=0
        if self._owner_guard: self._owner_guard.close(); self._owner_guard=None

    def __del__(self) -> None:
        # Constructor failures or abandoned headless workspaces must not retain
        # a kernel owner descriptor for the rest of this process's lifetime.
        try: self.close()
        except Exception: pass

# =============================================================================
# 8. Markdown tokens, semantic spans, heading index and bidirectional source map
# =============================================================================
@dataclass(frozen=True, slots=True)
class Heading:
    title: str
    level: int
    source_line: int
    slug: str


@dataclass(frozen=True, slots=True)
class PreviewBlock:
    kind: str
    start: int
    end: int
    spans: tuple[Span,...]
    anchor: str = ''
    cells: tuple[tuple[Span,...],...] = ()
    table_id: int = -1
    aliases: tuple[str,...] = ()


@dataclass(frozen=True, slots=True)
class ParsedMarkdown:
    generation: int
    blocks: tuple[PreviewBlock,...]
    headings: tuple[Heading,...]
    diagnostics: tuple[str,...] = ()


class CancelledWork(Exception):
    """A superseded background calculation has no result to publish."""


@dataclass(frozen=True, slots=True)
class PreviewRow:
    spans: tuple[Span,...]
    start: int
    end: int
    block: int
    anchor: str = ''


@dataclass(frozen=True, slots=True)
class PreviewLayout:
    generation: int
    width: int
    rows: tuple[PreviewRow,...]
    source_lines: tuple[int,...]
    source_rows: tuple[int,...]
    anchors: Mapping[str,int]
    ascii_only: bool = False

    def source_to_row(self, line: int) -> int:
        i=max(0,bisect.bisect_right(self.source_lines,line)-1)
        return self.source_rows[i] if self.source_rows else 0



@dataclass(slots=True)
class OpenDocumentState:
    """Document-owned state kept independently while other documents are active."""
    id: str
    doc: DocumentModel
    github: GitHubLocation | None = None
    memories: dict[Tile,TileMemory] = field(default_factory=lambda:{
        Tile.EDIT:TileMemory(), Tile.VIEW:TileMemory(), Tile.CONTENTS:TileMemory()})
    contents_collapsed: set[str] = field(default_factory=set)
    parsed: ParsedMarkdown | None = None
    preview: PreviewLayout | None = None
    requested_parse: tuple[int,int] | None = None
    selected_link: int = -1
    view_links: list[str] = field(default_factory=list)
    placeholder: bool = False  # Only automatic, untouched empty/welcome buffers.
    editor_viewport: tuple[int,int,bool,int] | None = None
    reveal_caret: bool = False


BARE_URL = re.compile(r'https?://[^\s<>]+')
FOOTNOTE_TEXT = re.compile(r'\[\^([^\]\n]+)\]')


def heading_slug(text: str) -> str:
    text=unicodedata.normalize('NFKC',text).casefold()
    return regex.sub(r'[^\p{L}\p{N}_\-]+','-',text).strip('-') or 'heading'


def append_span(spans: list[Span], span: Span) -> None:
    if not span.text: return
    if spans and len(spans[-1].text)+len(span.text)<=4096 and replace(spans[-1],text='')==replace(span,text=''):
        spans[-1]=replace(spans[-1],text=spans[-1].text+span.text)
    else: spans.append(span)


def bare_url_text(value: str) -> str:
    """Keep balanced URL parentheses while excluding trailing prose marks."""
    end=len(value); excess=max(0,value.count(')')-value.count('('))
    while end:
        final=value[end-1]
        if final in '.,;:!?': end-=1
        elif final==')' and excess: end-=1; excess-=1
        else: break
    return value[:end]


class _MarkdownBudgetExceeded(Exception):
    def __init__(self, resource: str = 'token'):
        super().__init__(f'Preview {resource} budget reached; source remains editable.')


class _MarkdownTokenBudget:
    def __init__(self, maximum: int, cancelled: Callable[[],bool] | None):
        self.maximum=max(0,maximum); self.used=0; self.cancelled=cancelled

    def check_cancelled(self) -> None:
        if self.cancelled and self.cancelled(): raise CancelledWork()

    def take(self, count: int = 1) -> None:
        if self.used+count>self.maximum: raise _MarkdownBudgetExceeded()
        self.used+=count
        if self.used%1024==0: self.check_cancelled()


class _BudgetedMarkdownBlock(MarkdownBlockState):
    def __init__(self, *args: Any, budget: _MarkdownTokenBudget):
        self.budget=budget; super().__init__(*args)

    def push(self, ttype: str, tag: str, nesting: int) -> Any:
        self.budget.take()
        return super().push(ttype,tag,nesting)


class _BudgetedMarkdownInline(MarkdownInlineState):
    def __init__(self, *args: Any, budget: _MarkdownTokenBudget):
        self.budget=budget; super().__init__(*args)

    def pushPending(self) -> Any:
        self.budget.take()
        return super().pushPending()

    def push(self, ttype: str, tag: str, nesting: int) -> Any:
        if self.pending: self.pushPending()
        self.budget.take()
        return super().push(ttype,tag,nesting)


class MarkdownEngine:
    @staticmethod
    def tasklists(state: Any) -> None:
        """Normalize task markers with one bounded-depth parent traversal."""
        parents={}; tokens=state.tokens
        cancelled=state.env.get('mdbm_cancelled')
        for index,token in enumerate(tokens):
            if index%256==0 and cancelled and cancelled(): raise CancelledWork()
            if token.nesting==1: parents[token.level]=token
            elif token.nesting==-1: parents.pop(token.level,None)
            if (index<2 or token.type!='inline' or tokens[index-1].type!='paragraph_open'
                    or tokens[index-2].type!='list_item_open' or not token.children
                    or not re.match(r'^\[[ xX]\][ \t\n\v\f\r]',token.content)):
                continue
            budget=state.env.get('mdbm_token_budget')
            if budget is not None: budget.take()
            checkbox=MarkdownToken('html_inline','',0)
            checkbox.content='<input type="checkbox"'+(' checked="checked"' if token.content[1] in 'xX' else '')+'>'
            token.children.insert(0,checkbox)
            token.children[1].content=token.children[1].content[3:]
            token.content=token.content[3:]
            item=tokens[index-2]; item.attrSet('class','task-list-item enabled')
            parent=parents.get(item.level-1)
            if parent is not None: parent.attrSet('class','contains-task-list')

    @staticmethod
    def parser() -> MarkdownIt:
        md=MarkdownIt('commonmark',{'html':False,'maxNesting':32}).enable(['table','strikethrough'])
        if HAVE_MDIT_PLUGINS:
            md.use(footnote_plugin).use(tasklists_plugin,enabled=True)
            md.core.ruler.at('github-tasklists',MarkdownEngine.tasklists)
        return md

    @staticmethod
    def bounded_tokens(md: MarkdownIt, text: str,
                       cancelled: Callable[[],bool] | None) -> list[Any]:
        """Charge tokens before allocation, including nested inline parses.

        Each parser instance keeps its configured public rule pipelines. Only
        its state factories change; global parser classes are never patched.
        A long delimiter run is charged for its intermediate tokens even when
        later postprocessing would combine them into one text token.
        """
        budget=_MarkdownTokenBudget(MAX_PARSE_TOKENS,cancelled)
        # Refuse newline-heavy input before the normalizer allocates its
        # replacement stream. CRLF is one logical newline, as in CommonMark.
        if text and text.count('\n')+text.count('\r')-text.count('\r\n')+1>MAX_PARSE_LINES:
            raise _MarkdownBudgetExceeded('source line')
        indexed_lines=0
        def blocks(source: str, parser: MarkdownIt, env: Any, tokens: list[Any]) -> Any:
            nonlocal indexed_lines
            if not source: return None
            budget.check_cancelled()
            # The parser builds five per-line index lists before emitting its
            # first token. A small newline-only file can otherwise bypass the
            # token limit while allocating millions of integer/list entries.
            indexed_lines+=source.count('\n')+1
            if indexed_lines>MAX_PARSE_LINES: raise _MarkdownBudgetExceeded('source line')
            state=_BudgetedMarkdownBlock(source,parser,env,tokens,budget=budget)
            parser.block.tokenize(state,state.line,state.lineMax)
            return state.tokens
        def inlines(source: str, parser: MarkdownIt, env: Any, tokens: list[Any]) -> Any:
            state=_BudgetedMarkdownInline(source,parser,env,tokens,budget=budget)
            parser.inline.tokenize(state)
            for rule in parser.inline.ruler2.getRules(''): rule(state)
            return state.tokens
        md.block.parse=blocks
        md.inline.parse=inlines
        def reserve_notes(state: Any) -> None:
            notes=state.env.get('footnotes',{}).get('list',{})
            if not notes: return
            extra=2  # The generated footnote section's opening and closing tokens.
            for index,note in enumerate(notes.values()):
                if index%256==0: budget.check_cancelled()
                extra+=2+max(1,note.get('count',0))+(3 if 'tokens' in note else 0)
                if budget.used+extra>budget.maximum: raise _MarkdownBudgetExceeded()
            budget.take(extra)
        if 'footnote_tail' in md.core.ruler.get_all_rules():
            md.core.ruler.before('footnote_tail','mdbm-footnote-budget',reserve_notes)
        tokens=md.parse(text,{'mdbm_cancelled':cancelled,'mdbm_token_budget':budget})
        # Check the final tree as well as emitted tokens, including postprocessors
        # that construct their own tokens instead of using a parser state push.
        pending=[iter(tokens)]; remaining=MAX_PARSE_TOKENS
        while pending:
            token=next(pending[-1],None)
            if token is None: pending.pop(); continue
            remaining-=1
            if remaining<0: raise _MarkdownBudgetExceeded()
            if remaining%1024==0: budget.check_cancelled()
            if token.children: pending.append(iter(token.children))
        return tokens

    @staticmethod
    def inline(children: Sequence[Any], default_role: str = 'text', fallback_notes: bool = False,
               note_targets: Mapping[str,str] | None = None) -> tuple[Span,...]:
        spans: list[Span]=[]; bold=italic=strike=0; links: list[str]=[]
        for token in children:
            typ=token.type
            if typ=='strong_open': bold+=1; continue
            if typ=='strong_close': bold=max(0,bold-1); continue
            if typ=='em_open': italic+=1; continue
            if typ=='em_close': italic=max(0,italic-1); continue
            if typ=='s_open': strike+=1; continue
            if typ=='s_close': strike=max(0,strike-1); continue
            if typ=='link_open': links.append(token.attrGet('href') or ''); continue
            if typ=='link_close':
                if links: links.pop()
                continue
            role='link' if links else default_role; link=links[-1] if links else ''
            value=token.content
            if typ=='code_inline': role='code'
            elif typ=='softbreak': value=' '
            elif typ=='hardbreak': value='\n'
            elif typ=='image':
                value='[image: '+(token.content or 'no description')+']'
                role='link' if links else 'muted'
            elif typ=='footnote_ref':
                ident_=int((token.meta or {}).get('id',0)); value=f'[{ident_+1}]'; role='footnote-ref'; link=f'#fn-{ident_+1}'
            elif typ=='footnote_anchor': continue
            elif typ=='html_inline' and value.startswith('<input'):
                value='[x] ' if 'checked' in value else '[ ] '
            elif typ not in ('text','code_inline','softbreak','hardbreak','image','html_inline'):
                if not value: continue
            base=Span(value,role,link,bool(bold),bool(italic),bool(strike))
            if typ=='text' and not links:
                matches=[]
                for m in BARE_URL.finditer(value):
                    url=bare_url_text(m.group())
                    if url: matches.append((m.start(),m.start()+len(url),url,url,False))
                if fallback_notes:
                    matches.extend((m.start(),m.end(),'['+m[1]+']',
                                    '#'+(note_targets[m[1]] if note_targets is not None else 'fn-'+heading_slug(m[1])),True)
                                   for m in FOOTNOTE_TEXT.finditer(value)
                                   if note_targets is None or m[1] in note_targets)
                pos=0
                for start,end,label,href,is_note in sorted(matches):
                    if start<pos: continue
                    append_span(spans,replace(base,text=value[pos:start]))
                    append_span(spans,replace(base,text=label,role='footnote-ref' if is_note else 'link',link=href)); pos=end
                append_span(spans,replace(base,text=value[pos:]))
            else: append_span(spans,base)
        return tuple(spans)

    def parse(self, text: str, generation: int = 0,
              cancelled: Callable[[],bool] | None = None) -> ParsedMarkdown:
        md=self.parser()
        if cancelled:
            if cancelled(): raise CancelledWork()
            checks=0
            def checkpoint(*_args: Any) -> bool:
                nonlocal checks
                checks+=1
                if checks%64==1 and cancelled(): raise CancelledWork()
                return False  # Observe parsing; never consume or classify input.
            # Public parser rule hooks keep obsolete work cancellable during
            # block/inline parsing, rather than only after md.parse returns.
            # The alternate chains also cover paragraph/table continuation
            # lines. Individual parser rules and initial indexing remain
            # opaque; this is cooperative cancellation, not a hard deadline.
            md.block.ruler.before('table','mdbm-checkpoint',checkpoint,
                {'alt':['paragraph','reference','blockquote','list']})
            md.inline.ruler.before('text','mdbm-checkpoint',checkpoint)
        try: tokens=self.bounded_tokens(md,text,cancelled)
        except _MarkdownBudgetExceeded as exc:
            if cancelled and cancelled(): raise CancelledWork()
            message=str(exc)
            return ParsedMarkdown(generation,(PreviewBlock('diagnostic',0,1,(Span(message,'diagnostic'),)),),(),(message,))
        if cancelled and cancelled(): raise CancelledWork()
        diagnostics=[]
        source_line_count=text.count('\n')+1
        # The release parser already supplies exact source ranges for notes.
        # A raw definition scan can mistake fenced code or Unicode separators
        # for real Markdown lines; it is only needed by the bootstrap fallback.
        source_lines=text.split('\n') if not HAVE_MDIT_PLUGINS else []
        notes: dict[str,tuple[int,int,str]]={}
        note_re=re.compile(r'^ {0,3}\[\^([^\]]+)\]:\s*(.*)$')
        for i,line in enumerate(source_lines):
            if i%256==0 and cancelled and cancelled(): raise CancelledWork()
            m=note_re.match(line)
            if m:
                content=[m[2]]; end=i+1
                while end<len(source_lines) and (source_lines[end].startswith('    ') or source_lines[end].startswith('\t')):
                    content.append(source_lines[end].lstrip()); end+=1
                notes[m[1]]=(i,end,' '.join(content))
        note_lines={line for a,b,_ in notes.values() for line in range(a,b)}
        fallback_targets={label:f'fn-{index+1}' for index,label in enumerate(notes)}
        blocks: list[PreviewBlock]=[]; headings: list[Heading]=[]; slug_counts: dict[str,int]={}
        used_slugs: set[str]=set()
        current_range=(0,1); heading_level=0; quote_depth=0
        lists: list[list[Any]]=[]; prefix=''; table_id=-1; in_table=False; table_header=False
        table_cells: list[tuple[Span,...]]=[]; table_row_start=0; table_row_end=1
        footnote_anchor=''
        skip_definition=False
        for token_index,token in enumerate(tokens):
            if token_index%256==0 and cancelled and cancelled(): raise CancelledWork()
            first_new_block=len(blocks)
            typ=token.type
            if token.map:
                current_range=(token.map[0],max(token.map[0]+1,token.map[1]))
            start,end=current_range
            if typ=='heading_open': heading_level=int(token.tag[1:])
            elif typ=='heading_close': heading_level=0
            elif typ=='blockquote_open': quote_depth+=1
            elif typ=='blockquote_close': quote_depth=max(0,quote_depth-1)
            elif typ in ('bullet_list_open','ordered_list_open'):
                lists.append([typ=='ordered_list_open',int(token.attrGet('start') or 1)])
            elif typ in ('bullet_list_close','ordered_list_close'):
                if lists: lists.pop()
                prefix=''
            elif typ=='list_item_open':
                if lists:
                    ordered,number=lists[-1]
                    prefix='  '*(len(lists)-1)+(f'{number}. ' if ordered else '• ')
                    lists[-1][1]+=1
            elif typ=='list_item_close': prefix=''
            elif typ=='table_open': table_id+=1; in_table=True
            elif typ=='table_close': in_table=False
            elif typ=='thead_open': table_header=True
            elif typ=='thead_close': table_header=False
            elif typ=='tr_open': table_cells=[]; table_row_start=start; table_row_end=end
            elif typ=='tr_close':
                blocks.append(PreviewBlock('table-header' if table_header else 'table',table_row_start,table_row_end,
                                           (),cells=tuple(table_cells),table_id=table_id))
            elif typ=='footnote_block_open':
                blocks.append(PreviewBlock('footnote-heading',max(0,source_line_count-1),source_line_count,
                                           (Span('Footnotes','footnote-heading',bold=True),),'footnotes'))
            elif typ=='footnote_open':
                meta=token.meta or {}; nid=int(meta.get('id',0))
                footnote_anchor=f'fn-{nid+1}'
                prefix=f'[{nid+1}] '
            elif typ=='footnote_close': footnote_anchor=''; prefix=''
            elif typ=='inline':
                if not HAVE_MDIT_PLUGINS and start in note_lines:
                    continue
                role='heading' if heading_level else 'quote' if quote_depth else 'text'
                spans=self.inline(token.children or [],role,not HAVE_MDIT_PLUGINS,fallback_targets)
                if in_table:
                    table_cells.append(spans); continue
                if not HAVE_MDIT_PLUGINS and prefix:
                    # CommonMark keeps the task marker as literal text in bootstrap mode.
                    pass
                title=''.join(s.text for s in spans).strip() if heading_level else ''
                leading=('│ '*quote_depth)+prefix
                if leading: spans=(Span(leading,'quote' if quote_depth else 'footnote-marker' if footnote_anchor else 'accent'),)+spans
                anchor=''
                kind='heading' if heading_level else 'quote' if quote_depth else 'list' if lists else 'paragraph'
                if heading_level:
                    slug=heading_slug(title)
                    count=slug_counts.get(slug,0)
                    anchor=slug if count==0 else f'{slug}-{count}'
                    # Generated suffixes also occupy a name. A literal "A-1"
                    # must not steal the anchor already assigned to the second
                    # "A" heading (and the reverse ordering must be safe too).
                    while anchor in used_slugs:
                        count+=1; anchor=f'{slug}-{count}'
                    slug_counts[slug]=count+1; used_slugs.add(anchor)
                    headings.append(Heading(title,heading_level,start,anchor))
                blocks.append(PreviewBlock(kind,start,end,spans,anchor))
                prefix=''
            elif typ in ('fence','code_block'):
                language=(token.info.split() or ['text'])[0]
                try: lexer=get_lexer_by_name(language,stripnl=False,ensurenl=False)
                except Exception: lexer=TextLexer(stripnl=False,ensurenl=False)
                if len(token.content)>262144:
                    lexer=TextLexer(stripnl=False,ensurenl=False)
                if typ=='fence':
                    blocks.append(PreviewBlock('code-label',start,start+1,(Span('┌ '+language,'muted'),)))
                lines: list[list[Span]]=[[]]
                for lex_index,(tt,value) in enumerate(lex(token.content,lexer)):
                    if lex_index%256==0 and cancelled and cancelled(): raise CancelledWork()
                    role='comment' if tt in Token.Comment else 'keyword' if tt in Token.Keyword else 'string' if tt in Token.Literal.String else 'number' if tt in Token.Literal.Number else 'code'
                    for j,part in enumerate(value.split('\n')):
                        if j%256==0 and cancelled and cancelled(): raise CancelledWork()
                        if j: lines.append([])
                        if part: append_span(lines[-1],Span(part,role))
                if lines and not lines[-1]: lines.pop()
                for i,spans in enumerate(lines):
                    if i%256==0 and cancelled and cancelled(): raise CancelledWork()
                    line_no=min(end-1,start+(1 if typ=='fence' else 0)+i)
                    blocks.append(PreviewBlock('code',line_no,line_no+1,tuple(spans) or (Span(' ','code'),)))
                if typ=='fence': blocks.append(PreviewBlock('code-label',max(start,end-1),end,(Span('└','muted'),)))
            elif typ=='hr': blocks.append(PreviewBlock('rule',start,end,(Span('─'*24,'border'),)))
            elif typ=='html_block': blocks.append(PreviewBlock('paragraph',start,end,(Span(token.content),)))
            if footnote_anchor and len(blocks)>first_new_block:
                first=blocks[first_new_block]
                blocks[first_new_block]=replace(first,aliases=first.aliases+(footnote_anchor,))
                footnote_anchor=''; prefix=''
        if not HAVE_MDIT_PLUGINS and notes:
            blocks.append(PreviewBlock('footnote-heading',min(v[0] for v in notes.values()),source_line_count,
                                       (Span('Footnotes','footnote-heading',bold=True),),'footnotes'))
            for label,(start,end,body) in notes.items():
                parsed=md.parseInline(body)
                spans=self.inline(parsed[0].children or [],fallback_notes=True,note_targets=fallback_targets) if parsed else (Span(body),)
                blocks.append(PreviewBlock('footnote',start,end,(Span('['+label+'] ','footnote-marker'),)+spans,
                                           aliases=(fallback_targets[label],)))
        # Authored headings retain their natural IDs. Generated note targets
        # occupy distinct names, and only semantic note references are remapped;
        # an authored link to #fn-1 still refers to the authored fn-1 heading.
        generated={}; occupied=set(used_slugs)
        for index,block in enumerate(blocks):
            if index%256==0 and cancelled and cancelled(): raise CancelledWork()
            targets=((block.anchor,) if block.kind=='footnote-heading' else ())+block.aliases
            for target in targets:
                if target in generated: continue
                candidate=target; suffix=1
                while candidate in occupied:
                    candidate=f'{target}-{suffix}'; suffix+=1
                generated[target]=candidate; occupied.add(candidate)
        if generated:
            def remap(spans: Sequence[Span]) -> tuple[Span,...]:
                result=[]
                for index,span in enumerate(spans):
                    if index%256==0 and cancelled and cancelled(): raise CancelledWork()
                    result.append(replace(span,link='#'+generated[span.link[1:]])
                                  if span.role=='footnote-ref' and span.link[1:] in generated else span)
                return tuple(result)
            adjusted=[]
            for index,block in enumerate(blocks):
                if index%64==0 and cancelled and cancelled(): raise CancelledWork()
                adjusted.append(replace(block,spans=remap(block.spans),
                    cells=tuple(remap(cell) for cell in block.cells),
                    anchor=generated[block.anchor] if block.kind=='footnote-heading' else block.anchor,
                    aliases=tuple(generated[target] for target in block.aliases)))
            blocks=adjusted
        if not blocks: blocks.append(PreviewBlock('empty',0,1,(Span('Nothing to preview yet. Start writing in Edit.','muted'),)))
        return ParsedMarkdown(generation,tuple(blocks),tuple(headings),tuple(diagnostics))


def wrap_spans(spans: Sequence[Span], width: int, ascii_only: bool = False,
               preserve: bool = False, max_rows: int = MAX_PREVIEW_ROWS,
               cancelled: Callable[[],bool] | None = None) -> list[tuple[Span,...]]:
    width=max(1,width); max_rows=max(0,max_rows)
    if not max_rows: return []
    rows: list[tuple[Span,...]]=[]; row: list[Span]=[]; used=0
    def flush() -> bool:
        nonlocal row,used
        rows.append(tuple(row)); row=[]; used=0
        return len(rows)>=max_rows
    for span in spans:
        pieces=re.split(r'(\n|[ \t]+)',span.text) if not preserve else [span.text]
        for piece in pieces:
            if cancelled and cancelled(): raise CancelledWork()
            if not piece: continue
            if piece=='\n':
                if flush(): return rows
                continue
            space=piece.isspace() and '\n' not in piece
            # Wrapping needs only to distinguish "fits" from "longer than a
            # row". Do not scan an entire unbroken Unicode paragraph merely to
            # decide that its first row is too wide; code preserves its cells
            # directly and needs no preliminary width pass at all.
            pw=width_of(piece,ascii_only,limit=width) if not preserve else 0
            if not preserve and not space and pw<=width and used and used+pw>width:
                if flush(): return rows
            if not preserve and space:
                if used and used<width:
                    n=min(pw,width-used); append_span(row,replace(span,text=' '*n)); used+=n
                continue
            if piece.isascii() and piece.isprintable():
                offset=0
                while offset<len(piece):
                    if cancelled and cancelled(): raise CancelledWork()
                    if used==width:
                        if flush(): return rows
                    take=min(width-used,len(piece)-offset)
                    append_span(row,replace(span,text=piece[offset:offset+take]))
                    used+=take; offset+=take
                continue
            chunk=[]
            for unit_index,unit in enumerate(display_units(piece,ascii_only)):
                if unit_index%1024==0 and cancelled and cancelled(): raise CancelledWork()
                if unit.glyph=='�' and piece[unit.start:unit.end]=='\n':
                    if chunk: append_span(row,replace(span,text=''.join(chunk))); chunk=[]
                    if flush(): return rows
                    continue
                if used+unit.width>width:
                    if chunk: append_span(row,replace(span,text=''.join(chunk))); chunk=[]
                    if flush(): return rows
                if unit.width>width:
                    chunk.append('?'); used+=1
                else:
                    chunk.append(unit.glyph); used+=unit.width
            if chunk: append_span(row,replace(span,text=''.join(chunk)))
    if (row or not rows) and len(rows)<max_rows: rows.append(tuple(row))
    return rows


def make_preview_layout(parsed: ParsedMarkdown, width: int, ascii_only: bool = False,
                        cancelled: Callable[[],bool] | None = None) -> PreviewLayout:
    width=max(1,width)
    row_limit=max(0,MAX_PREVIEW_ROWS)
    # One sentinel row distinguishes a document that exactly fits the budget
    # from a truncated document. Only the latter may replace its final row with
    # a warning. The sentinel is never published to the controller.
    construction_limit=row_limit+1
    table_widths: dict[int,list[int]]={}
    for block in parsed.blocks:
        if cancelled and cancelled(): raise CancelledWork()
        if block.cells:
            values=table_widths.setdefault(block.table_id,[1]*len(block.cells))
            for i,cell in enumerate(block.cells[:len(values)]):
                values[i]=max(values[i],min(40,width_of(''.join(s.text for s in cell),ascii_only,limit=40)))
    for key,values in table_widths.items():
        budget=max(len(values),width-3*len(values)-1)
        while sum(values)>budget and max(values)>1:
            i=max(range(len(values)),key=lambda j:values[j]); values[i]-=1
    rows: list[PreviewRow]=[]; source: dict[int,int]={}; anchors={}
    previous_kind=''
    for bi,block in enumerate(parsed.blocks):
        if cancelled and cancelled(): raise CancelledWork()
        if len(rows)>=construction_limit:
            break
        if rows and block.kind in ('heading','footnote-heading','paragraph','quote','footnote') and previous_kind not in ('list','code-label'):
            rows.append(PreviewRow((),block.start,block.end,bi))
        source.setdefault(block.start,len(rows))
        if block.anchor: anchors[block.anchor]=len(rows)
        for alias in block.aliases: anchors[alias]=len(rows)
        if block.cells and width>=4*len(block.cells)+1:
            widths=table_widths[block.table_id]
            cell_rows=[wrap_spans(cell,widths[i],ascii_only,max_rows=max(0,construction_limit-len(rows)),cancelled=cancelled) for i,cell in enumerate(block.cells)]
            for ri in range(max(map(len,cell_rows))):
                spans=[Span('| ' if ascii_only else '│ ','border')]
                for ci,lines in enumerate(cell_rows):
                    items=lines[ri] if ri<len(lines) else ()
                    spans.extend(replace(s,bold=True) if block.kind=='table-header' else s for s in items)
                    occupied=sum(width_of(s.text,ascii_only) for s in items)
                    spans.append(Span(' '*(widths[ci]-occupied)+((' |' if ascii_only else ' │') if ci==len(cell_rows)-1 else (' | ' if ascii_only else ' │ ')),'border'))
                rows.append(PreviewRow(tuple(spans),block.start,block.end,bi,block.anchor if ri==0 else ''))
            if block.kind=='table-header' and len(rows)<construction_limit:
                rows.append(PreviewRow((Span(('-' if ascii_only else '─')*min(width,sum(widths)+3*len(widths)+1),'border'),),block.start,block.end,bi))
        else:
            spans=block.spans
            if block.cells:
                joined=[]
                for ci,cell in enumerate(block.cells):
                    if ci: joined.append(Span(' | ','border'))
                    joined.extend(cell)
                spans=tuple(joined)
            if block.kind=='rule': spans=(Span(('-' if ascii_only else '─')*width,'border'),)
            if block.kind=='code': spans=(Span('  ','code'),)+spans
            for ri,items in enumerate(wrap_spans(spans,width,ascii_only,block.kind=='code',max(0,construction_limit-len(rows)),cancelled)):
                rows.append(PreviewRow(items,block.start,block.end,bi,block.anchor if ri==0 else ''))
        previous_kind=block.kind
    truncated=len(rows)>row_limit
    if truncated:
        rows=rows[:row_limit]
        if rows:
            final=rows[-1]
            warning=wrap_spans((Span('Preview limit; source retained.','diagnostic'),),width,ascii_only,max_rows=1)[0]
            rows[-1]=replace(final,spans=warning,anchor='')
    # A block may start after a budget-filling separator, and the last content
    # row may have become the warning. Never advertise an absent destination.
    anchor_limit=len(rows)-(1 if truncated and rows else 0)
    anchors={anchor:row for anchor,row in anchors.items() if row<anchor_limit}
    source={line:row for line,row in source.items() if row<len(rows)}
    sorted_sources=sorted(source)
    return PreviewLayout(parsed.generation,width,tuple(rows),tuple(sorted_sources),
                          tuple(source[s] for s in sorted_sources),MappingProxyType(anchors),ascii_only)


def parse_and_layout(text: str, generation: int, width: int, ascii_only: bool) -> tuple[ParsedMarkdown,PreviewLayout]:
    parsed=MarkdownEngine().parse(text,generation)
    return parsed,make_preview_layout(parsed,width,ascii_only)


# =============================================================================
# 9. Safe link classification and explicitly allowlisted script execution
# =============================================================================
# =============================================================================
# 8b. Bounded read-only public GitHub Markdown and directory transport
# =============================================================================
class GitHubError(ValueError):
    """Safe, user-facing GitHub navigation or transport error."""


OWNER = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?\Z")
REPO = re.compile(r"[A-Za-z0-9_.-]{1,100}\Z")
MARKDOWN = (".md", ".markdown", ".mdown")
CACHE_TTL = 10 * 60
MAX_URL = 4096
GITHUB_CACHE_ENTRIES = 128
GITHUB_CACHE_MEMORY_BYTES = 32 * 1024 * 1024
GITHUB_CACHE_DISK_BYTES = 64 * 1024 * 1024
_GITHUB_CACHE_NAME = re.compile(r'gh-[0-9a-f]{64}\.json\Z')


def _safe_segment(value: str) -> str:
    if not value or value in (".", "..") or "\\" in value or "/" in value:
        raise GitHubError("GitHub path contains an invalid segment.")
    if any(unsafe_codepoint(c) for c in value):
        raise GitHubError("GitHub path contains unsafe characters.")
    return value


def _path(value: str, *, encoded: bool = False) -> str:
    if len(value) > MAX_URL:
        raise GitHubError("GitHub path is too long.")
    pieces = value.strip("/").split("/") if value.strip("/") else []
    result = []
    for piece in pieces:
        try:
            decoded = urllib.parse.unquote(piece, errors="strict") if encoded else piece
        except UnicodeDecodeError:
            raise GitHubError("GitHub path has invalid encoding.") from None
        result.append(_safe_segment(decoded))
    return "/".join(result)


def _fragment(value: str) -> str:
    try:
        fragment = urllib.parse.unquote(value, errors="strict")
    except UnicodeDecodeError:
        raise GitHubError("Invalid GitHub heading fragment.") from None
    if len(fragment) > 256 or any(unsafe_codepoint(ch) for ch in fragment):
        raise GitHubError("Unsafe GitHub heading fragment.")
    return fragment


@dataclass(frozen=True, slots=True)
class GitHubLocation:
    owner: str
    repo: str
    ref: str = ""
    path: str = ""
    directory: bool = True
    fragment: str = ""

    def __post_init__(self) -> None:
        if (not isinstance(self.owner,str) or not OWNER.fullmatch(self.owner) or
                not isinstance(self.repo,str) or not REPO.fullmatch(self.repo) or self.repo in ('.','..')):
            raise GitHubError('Invalid GitHub owner or repository.')
        if (not isinstance(self.ref,str) or not isinstance(self.path,str) or
                _path(self.ref)!=self.ref or _path(self.path)!=self.path or type(self.directory) is not bool):
            raise GitHubError('Invalid GitHub reference or repository path.')
        if not self.directory and (not self.path or not is_markdown(self.path)):
            raise GitHubError('Only GitHub Markdown files can be opened in MDBM.')
        if (not isinstance(self.fragment,str) or len(self.fragment)>256 or
                any(unsafe_codepoint(ch) for ch in self.fragment)):
            raise GitHubError('Unsafe GitHub heading fragment.')

    @property
    def url(self) -> str:
        base = f"https://github.com/{self.owner}/{self.repo}"
        if self.ref:
            kind = "tree" if self.directory else "blob"
            base += f"/{kind}/{urllib.parse.quote(self.ref, safe='')}"
            if self.path:
                base += "/" + urllib.parse.quote(self.path, safe="/")
        return base + ("#" + urllib.parse.quote(self.fragment, safe="-._~") if self.fragment else "")

    @property
    def key(self) -> tuple[str, str, str, str, bool]:
        return (self.owner.casefold(), self.repo.casefold(), self.ref, self.path, self.directory)


@dataclass(frozen=True, slots=True)
class GitHubEntry:
    path: str
    directory: bool

    @property
    def name(self) -> str:
        return self.path.rsplit("/", 1)[-1]


def is_markdown(path: str) -> bool:
    return path.casefold().endswith(MARKDOWN)


def parse_github_url(value: str, current: GitHubLocation | None = None) -> GitHubLocation | None:
    """Recognize repository/blob/tree/raw URLs and explicitly encoded slash refs."""
    if not isinstance(value, str) or len(value) > MAX_URL:
        raise GitHubError("GitHub URL exceeds the supported length.")
    if any(unsafe_codepoint(ch) for ch in value):
        raise GitHubError("GitHub URL contains unsafe characters.")
    try:
        parsed = urllib.parse.urlsplit(value)
        host = (parsed.hostname or "").lower()
        port = parsed.port
    except ValueError:
        raise GitHubError('Invalid GitHub URL.') from None
    if host not in ("github.com", "raw.githubusercontent.com"):
        return None
    if parsed.scheme != "https" or parsed.username or parsed.password or port not in (None, 443):
        raise GitHubError("Only credential-free HTTPS GitHub URLs are supported.")
    if parsed.query and parsed.query != "plain=1":
        raise GitHubError("Unsupported GitHub URL query; use the canonical file URL.")
    pieces=parsed.path.strip('/').split('/')
    if len(pieces)<2:
        raise GitHubError("Expected a GitHub owner and repository.")
    owner,repo=(_path(piece,encoded=True) for piece in pieces[:2])
    fragment = _fragment(parsed.fragment)
    if host == "raw.githubusercontent.com":
        if len(pieces) < 4:
            raise GitHubError("Raw GitHub URLs must identify a Markdown file.")
        kind,reference,pathparts='blob',pieces[2],pieces[3:]
    elif len(pieces) == 2:
        return GitHubLocation(owner, repo, "", "", True, fragment)
    elif len(pieces) >= 4 and pieces[2] in ("blob", "tree", "raw"):
        kind,reference,pathparts=pieces[2],pieces[3],pieces[4:]
    else:
        return None
    try: ref=urllib.parse.unquote(reference,errors='strict')
    except UnicodeDecodeError: raise GitHubError('Invalid GitHub reference encoding.') from None
    # Encoded '/' is permitted only in the reference component. File path
    # segments still reject encoded separators and repository traversal.
    if not ref or _path(ref)!=ref: raise GitHubError('Invalid GitHub reference.')
    path='/'.join(_path(piece,encoded=True) for piece in pathparts)
    # An encoded slash makes the reference boundary explicit. Current-branch
    # context may only disambiguate an unencoded reference/path boundary.
    if '/' not in ref and current is not None and (owner.casefold(),repo.casefold())==current.key[:2]:
        tail=ref+('/'+path if path else '')
        if tail==current.ref or tail.startswith(current.ref+'/'):
            ref,path=current.ref,tail[len(current.ref):].lstrip('/')
    return GitHubLocation(owner,repo,ref,path,kind=='tree',fragment)


def resolve_github_link(current: GitHubLocation, href: str) -> GitHubLocation | None:
    """Follow links relative to the repository, never to the host filesystem."""
    if not href or len(href) > MAX_URL:
        raise GitHubError("Empty or excessively long Markdown link.")
    parsed = urllib.parse.urlsplit(href)
    if parsed.netloc and not parsed.scheme:
        raise GitHubError("Protocol-relative URLs are not supported.")
    if parsed.scheme:
        return parse_github_url(href, current)
    if parsed.query and parsed.query != "plain=1":
        raise GitHubError("Remote Markdown file links do not support query strings.")
    fragment = _fragment(parsed.fragment)
    if not parsed.path:
        return replace(current, fragment=fragment)
    # GitHub's root-relative links are repository-relative; explicit GitHub
    # /owner/repo/blob/... paths retain their GitHub web semantics.
    if parsed.path.startswith("/"):
        candidate = parsed.path.strip("/").split("/")
        if len(candidate) >= 2 and candidate[0] == current.owner and candidate[1] == current.repo:
            absolute = parse_github_url("https://github.com" + href, current)
            if absolute is not None:
                return absolute
    relative = _path(parsed.path, encoded=True) if parsed.path.startswith("/") else None
    if parsed.path.startswith("/"):
        normalized = relative or ""
    else:
        raw = parsed.path.split("/")
        decoded = []
        for component in raw:
            if component in ("", ".", ".."):
                decoded.append(component)
            else:
                decoded.append(_path(component, encoded=True))
        base = current.path if current.directory else posixpath.dirname(current.path)
        normalized = posixpath.normpath(posixpath.join(base, "/".join(decoded)))
        if normalized == ".":
            normalized = ""
    if normalized == ".." or normalized.startswith("../") or normalized.startswith("/"):
        raise GitHubError("Markdown link escapes the GitHub repository root.")
    normalized = _path(normalized)
    directory = not normalized or parsed.path.endswith("/") or posixpath.basename(normalized) in (".", "..") or not posixpath.splitext(normalized)[1]
    if not directory and not is_markdown(normalized):
        raise GitHubError("Only Markdown documents and repository directories open inside MDBM.")
    return replace(current, path=normalized, directory=directory, fragment=fragment)


def github_cache_key(kind: str, loc: GitHubLocation, path: str = '') -> str:
    # A ref may contain '/' and '@'; separator concatenation aliases different
    # revisions and paths. Structured keys preserve each exact component.
    return json.dumps([kind,loc.owner.casefold(),loc.repo.casefold(),loc.ref,path],
                      ensure_ascii=True,separators=(',',':'))


class GitHubCache:
    """Integrity-checked cache with aggregate memory and disk budgets.

    Cache entries are disposable public data. Only the primary state owner
    evicts names from the cache namespace; document/recovery files are never
    candidates. Encoded byte limits bound payloads, not Python object overhead.
    """

    def __init__(self, store: Any = None, max_bytes: int = 16 * 1024 * 1024):
        self.store = store
        self.max_bytes = max_bytes
        self.record_limit = max(4 * 1024 * 1024, max_bytes * 3 + 1024 * 1024)
        self.memory: collections.OrderedDict[str, dict[str, Any]] = collections.OrderedDict()
        self.memory_sizes: dict[str, int] = {}
        self.memory_bytes = 0
        self.lock = threading.RLock()
        self.disk_lock = threading.RLock()
        self.closed = False

    def close(self) -> None:
        with self.lock:
            self.closed = True
        # Drain any accepted disk publication before the state owner is
        # released. Memory-only UI readers never wait on this disk lock.
        with self.disk_lock:
            self.store = None

    @staticmethod
    def _name(key: str) -> str:
        return "gh-" + hashlib.sha256(key.encode("utf-8")).hexdigest() + ".json"

    def _remember(self, key: str, record: dict[str,Any], size: int) -> None:
        if key in self.memory:
            del self.memory[key]
            self.memory_bytes-=self.memory_sizes.pop(key)
        if size>GITHUB_CACHE_MEMORY_BYTES: return
        while self.memory and (len(self.memory)>=GITHUB_CACHE_ENTRIES or
                               self.memory_bytes+size>GITHUB_CACHE_MEMORY_BYTES):
            old,_=self.memory.popitem(last=False)
            self.memory_bytes-=self.memory_sizes.pop(old)
        if GITHUB_CACHE_ENTRIES<=0: return
        self.memory[key]=record; self.memory_sizes[key]=size; self.memory_bytes+=size

    def peek(self, key: str) -> dict[str, Any] | None:
        """Read memory only; safe for rendering and event handlers."""
        with self.lock:
            if self.closed: return None
            record=self.memory.get(key)
            if record is not None:
                self.memory.move_to_end(key)
            return record

    def get(self, key: str) -> dict[str, Any] | None:
        record=self.peek(key)
        if record is not None: return record
        with self.disk_lock:
            with self.lock:
                if self.closed: return None
                record=self.memory.get(key)
                if record is not None:
                    self.memory.move_to_end(key); return record
            if self.store is not None:
                record = self.store.read(self._name(key), self.record_limit)
        if not isinstance(record, dict) or record.get("schema") != "mdbm-github-cache/2" or record.get("key") != key:
            return None
        timestamp = record.get("timestamp")
        body = record.get("body")
        if type(timestamp) not in (int, float) or not 0 < timestamp < time.time() + 3600:
            return None
        try:
            encoded = json.dumps(body, ensure_ascii=True, sort_keys=True).encode("utf-8")
            size = len(json.dumps(record, ensure_ascii=True, separators=(',',':')).encode('utf-8'))
        except (TypeError, ValueError, RecursionError, UnicodeError):
            return None
        if size>self.record_limit or hashlib.sha256(encoded).hexdigest() != record.get("digest"):
            return None
        with self.lock:
            if self.closed: return None
            # A network completion may have published a fresher memory value
            # while the disk record was read/validated. Do not replace it.
            newer=self.memory.get(key)
            if newer is not None:
                self.memory.move_to_end(key); return newer
            self._remember(key,record,size)
            return record

    def _persist(self, key: str, record: dict[str,Any], size: int) -> None:
        store=self.store
        if store is None or not store.enabled or not store.owns_lock or size>GITHUB_CACHE_DISK_BYTES:
            return
        name=self._name(key)
        directory=getattr(store,'directory',None)
        if directory is None:  # Injectable in-memory stores used by transports.
            store.write(name,record); return
        with StateFileLock(directory/'github-cache.guard',True):
            candidates=[]
            with os.scandir(directory) as entries:
                for entry in entries:
                    if not _GITHUB_CACHE_NAME.fullmatch(entry.name): continue
                    try: info=entry.stat(follow_symlinks=False)
                    except FileNotFoundError: continue
                    if not stat.S_ISREG(info.st_mode): continue
                    candidates.append((info.st_mtime_ns,entry.name,info.st_size))
            # Reserve both the new record and its count before atomic publish.
            # A replaced cache record is accounted once, including smaller updates.
            retained=[item for item in candidates if item[1]!=name]
            total=sum(item[2] for item in retained)+size
            count=len(retained)+1
            for _,old,length in sorted(retained):
                if total<=GITHUB_CACHE_DISK_BYTES and count<=GITHUB_CACHE_ENTRIES: break
                path=store._path(old)
                # StateStore refuses links; unlink never traverses their targets.
                path.unlink(missing_ok=True); total-=length; count-=1
            if total>GITHUB_CACHE_DISK_BYTES or count>GITHUB_CACHE_ENTRIES: return
            store.write(name,record)

    def put(self, key: str, body: Any) -> None:
        try:
            encoded = json.dumps(body, ensure_ascii=True, sort_keys=True).encode("utf-8")
            record = {"schema": "mdbm-github-cache/2", "key": key, "timestamp": time.time(),
                      "digest": hashlib.sha256(encoded).hexdigest(), "body": body}
            size=len(json.dumps(record,ensure_ascii=True,separators=(',',':')).encode('utf-8'))
        except (TypeError, ValueError, RecursionError, UnicodeError): return
        if size>self.record_limit: return
        with self.disk_lock:
            with self.lock:
                if self.closed: return
                self._remember(key,record,size)
            # Cache failure must not turn a successful remote read into an error.
            try: self._persist(key,record,size)
            except (OSError,ValueError,MDBMError): pass


class _GitHubRequestGuard:
    """Interrupt connected socket I/O without closing a worker's buffered reader."""

    def __init__(self, timeout: float):
        self.deadline=time.monotonic()+timeout
        self.lock=threading.Lock(); self.socket: socket.socket | None=None
        self.reason=''; self.finished=False
        self.timer=threading.Timer(timeout,self.cancel,args=('GitHub response timed out.',))
        self.timer.daemon=True

    def start(self) -> None:
        self.timer.start()

    @staticmethod
    def _shutdown(stream: socket.socket | None) -> None:
        if stream is not None:
            # Call the base operation: SSLSocket.shutdown also mutates the SSL
            # object that the worker may currently be reading. urllib can close
            # its socket wrapper while HTTPResponse still owns a makefile ref.
            with contextlib.suppress(OSError): socket.socket.shutdown(stream,socket.SHUT_RDWR)

    def cancel(self, reason: str) -> None:
        with self.lock:
            if self.finished: return
            if not self.reason: self.reason=reason
            stream=self.socket
        self.timer.cancel(); self._shutdown(stream)

    def check(self) -> None:
        with self.lock: reason=self.reason
        if reason: raise GitHubError(reason)
        if time.monotonic()>=self.deadline:
            self.cancel('GitHub response timed out.')
            raise GitHubError('GitHub response timed out.')

    def attach(self, stream: socket.socket) -> None:
        with self.lock:
            self.socket=stream; reason=self.reason
        if reason:
            self._shutdown(stream); raise GitHubError(reason)
        self.check()

    def wait(self, stream: socket.socket, *, writing: bool = False) -> None:
        # In particular on Windows, shutdown in another thread need not wake
        # a timed recv/select entered just after the shutdown. Every wait owns
        # a short slice and checks cancellation independently of that wakeup.
        while True:
            self.check()
            interval=max(0.,min(.1,self.deadline-time.monotonic()))
            readable,writable,failed=select.select([] if writing else [stream],
                [stream] if writing else [],[stream],interval)
            self.check()
            if readable or writable or failed: return

    def io(self, stream: socket.socket, operation: Callable[[],Any], *, writing: bool = False) -> Any:
        while True:
            self.check()
            try: return operation()
            except ssl.SSLWantReadError: wait_write=False
            except ssl.SSLWantWriteError: wait_write=True
            except BlockingIOError: wait_write=writing
            except InterruptedError: continue
            self.wait(stream,writing=wait_write)

    def connect(self, address, timeout=None, source_address=None):
        # getaddrinfo is controlled by the host resolver and cannot safely be
        # interrupted here. Reject its result before opening a socket if the
        # deadline/close signal arrived while resolving.
        self.check(); host,port=address; failure=None
        for family,kind,proto,_,target in socket.getaddrinfo(host,port,0,socket.SOCK_STREAM):
            self.check(); stream=socket.socket(family,kind,proto)
            try:
                self.attach(stream)
                stream.setblocking(False)
                if source_address: stream.bind(source_address)
                try: stream.connect(target)
                except (BlockingIOError,InterruptedError):
                    self.wait(stream,writing=True)
                    failure_code=stream.getsockopt(socket.SOL_SOCKET,socket.SO_ERROR)
                    if failure_code: raise OSError(failure_code,os.strerror(failure_code))
                self.check()
                return stream
            except OSError as exc:
                failure=exc; stream.close(); self.check()
            except BaseException:
                stream.close(); raise
        if failure is not None: raise failure
        raise OSError('GitHub DNS lookup returned no addresses.')

    def finish(self) -> None:
        self.timer.cancel()
        with self.lock: self.finished=True; self.socket=None


class _GitHubSocketReader(io.RawIOBase):
    """A socket file whose internal reads poll without poisoning a buffer on timeout."""

    def __init__(self, stream: socket.socket, guard: _GitHubRequestGuard):
        super().__init__()
        self.stream=stream; self.guard=guard
        # This native file owns a socket reference, matching makefile lifetime
        # even after urllib closes the connection's socket wrapper. Its read
        # methods are never called: socket timeout errors cannot poison it.
        self.owner=stream.makefile('rb',buffering=0)

    def readable(self) -> bool: return True
    def fileno(self) -> int: return self.owner.fileno()

    def readinto(self, buffer) -> int:
        if self.closed: raise ValueError('read of closed GitHub response')
        return self.guard.io(self.stream,lambda:self.stream.recv_into(buffer))

    def close(self) -> None:
        if not self.closed:
            try: self.owner.close()
            finally: super().close()


class _GitHubSocket:
    """Retain stdlib HTTP framing while guarding every nonblocking socket wait."""

    def __init__(self, stream: socket.socket, guard: _GitHubRequestGuard):
        self.stream=stream; self.guard=guard

    def __getattr__(self, name: str) -> Any: return getattr(self.stream,name)

    def makefile(self, mode: str = 'rb', buffering: int = -1):
        if mode!='rb': raise ValueError('GitHub responses require a binary reader')
        reader=_GitHubSocketReader(self.stream,self.guard)
        return reader if buffering==0 else io.BufferedReader(reader,
            buffering if buffering>0 else io.DEFAULT_BUFFER_SIZE)

    def sendall(self, data, flags: int = 0) -> None:
        remaining=memoryview(data)
        while remaining:
            count=self.guard.io(self.stream,lambda:self.stream.send(remaining,flags),writing=True)
            if count==0: raise OSError('GitHub connection closed during request')
            remaining=remaining[count:]

    def close(self) -> None: self.stream.close()


class _GitHubHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, host, *, guard: _GitHubRequestGuard, **kwargs):
        super().__init__(host,**kwargs)
        self.guard=guard
        self._create_connection=lambda *args,**kw:_GitHubSocket(guard.connect(*args,**kw),guard)

    def connect(self) -> None:
        # Retain stdlib proxy CONNECT and default verified TLS context, but
        # register the SSL socket before its potentially blocking handshake.
        http.client.HTTPConnection.connect(self)
        self.guard.check()
        stream=self._context.wrap_socket(self.sock.stream,
            server_hostname=self._tunnel_host or self.host,do_handshake_on_connect=False)
        self.sock=_GitHubSocket(stream,self.guard)
        self.guard.attach(stream)
        self.guard.io(stream,stream.do_handshake); self.guard.check()


class GitHubClient:
    """Explicit public GitHub REST reads; injectable HTTP for deterministic tests."""

    def __init__(self, store: Any = None, max_bytes: int = 16 * 1024 * 1024,
                 timeout: float = 8):
        self.cache = GitHubCache(store, max_bytes)
        self.max_bytes = max_bytes
        self.timeout = timeout
        self._request_lock=threading.Lock()
        self._requests: set[_GitHubRequestGuard]=set()
        self._closed=False

    def close(self) -> None:
        with self._request_lock:
            self._closed=True; requests=tuple(self._requests)
        for request in requests: request.cancel('GitHub client is closed.')
        self.cache.close()

    def _request_json(self, url: str, limit: int) -> Any:
        try:
            parts = urllib.parse.urlsplit(url)
            permitted=(parts.scheme=='https' and parts.hostname=='api.github.com' and
                       parts.port in (None,443) and not parts.username and not parts.password and
                       not parts.fragment and parts.path.startswith('/repos/') and
                       not any(unsafe_codepoint(ch) or ch.isspace() for ch in url))
        except ValueError: permitted=False
        if not permitted or self._closed or self.cache.closed:
            raise GitHubError("GitHub API request was rejected.")
        req = urllib.request.Request(url, headers={
            "Accept": "application/vnd.github+json", "User-Agent": "mdbm-readonly/1.0",
            "X-GitHub-Api-Version": "2022-11-28"})
        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, req, fp, code, msg, headers, newurl):
                if fp is not None:
                    with contextlib.suppress(OSError): fp.close()
                raise GitHubError("GitHub API redirects are not followed.")
        with self._request_lock:
            if self._closed or self.cache.closed: raise GitHubError('GitHub client is closed.')
            guard=_GitHubRequestGuard(self.timeout); self._requests.add(guard)
        class DeadlineHTTPS(urllib.request.HTTPSHandler):
            def https_open(self, request):
                return self.do_open(functools.partial(_GitHubHTTPSConnection,guard=guard),
                                    request,context=self._context)
        try:
            guard.start(); guard.check()
            with urllib.request.build_opener(NoRedirect(),DeadlineHTTPS()).open(req, timeout=self.timeout) as response:
                guard.check()
                lengths=(response.headers.get_all('Content-Length', [])
                         if hasattr(response.headers,'get_all') else
                         [response.headers['Content-Length']] if 'Content-Length' in response.headers else [])
                encodings=(response.headers.get_all('Transfer-Encoding', [])
                           if hasattr(response.headers,'get_all') else
                           [response.headers['Transfer-Encoding']] if 'Transfer-Encoding' in response.headers else [])
                if (any(not re.fullmatch(r'[0-9]{1,20}',value.strip()) for value in lengths) or
                        len({int(value) for value in lengths})>1 or
                        (encodings and (lengths or len(encodings)!=1 or encodings[0].strip().lower()!='chunked'))):
                    raise GitHubError('Invalid GitHub HTTP response framing.')
                expected_length=int(lengths[0]) if lengths else None
                if expected_length is not None and expected_length > limit:
                    raise GitHubError("GitHub response exceeds the size budget.")
                raw=bytearray()
                while True:
                    if self.cache.closed: raise GitHubError('GitHub client is closed.')
                    guard.check()
                    # read1 performs at most one buffered socket read, allowing
                    # progress/closure checks even when bytes trickle in slowly.
                    chunk=response.read1(min(65536,limit+1-len(raw)))
                    if not chunk: break
                    raw.extend(chunk)
                    if len(raw)>limit: raise GitHubError("GitHub response exceeds the size budget.")
                # HTTPResponse.read1() quietly returns EOF on a short fixed-length
                # body, even when the bytes happen to form valid standalone JSON.
                if expected_length is not None and len(raw)!=expected_length:
                    guard.check()
                    raise GitHubError('GitHub HTTP response was incomplete.')
                payload=json.loads(raw.decode('utf-8'))
                pending=[(payload,0)]; remaining=100000
                while pending:
                    node,depth=pending.pop()
                    if not isinstance(node,(dict,list)): continue
                    if depth>64: raise GitHubError('GitHub JSON exceeds the nesting budget.')
                    remaining-=len(node)
                    if remaining<0: raise GitHubError('GitHub JSON exceeds the structure budget.')
                    values=node.values() if isinstance(node,dict) else node
                    pending.extend((child,depth+1) for child in values if isinstance(child,(dict,list)))
                guard.check()
                return payload
        except urllib.error.HTTPError as exc:
            with contextlib.suppress(OSError): exc.close()
            guard.check()
            if exc.code in (401, 403, 429):
                raise GitHubError("GitHub API unavailable or rate-limited (public read-only mode).") from None
            if exc.code == 404:
                raise GitHubError("GitHub repository, directory, ref or document not found.") from None
            raise GitHubError(f"GitHub API returned HTTP {exc.code}.") from None
        except (OSError, http.client.HTTPException, UnicodeError, ValueError, RecursionError) as exc:
            guard.check()
            if isinstance(exc, GitHubError): raise
            raise GitHubError("Cannot read GitHub API; check the network or use a cached document.") from None
        finally:
            guard.finish()
            with self._request_lock: self._requests.discard(guard)

    @staticmethod
    def _api(loc: GitHubLocation, suffix: str = "") -> str:
        return f"https://api.github.com/repos/{loc.owner}/{loc.repo}{suffix}"

    def _get(self, key: str, refresh: bool, loader,
             validate: Callable[[Any],Any] | None = None) -> tuple[Any, str]:
        if self._closed or self.cache.closed: raise GitHubError("GitHub client is closed.")
        record = self.cache.get(key)
        if record is not None and validate is not None:
            try: validate(record['body'])
            except (GitHubError,UnicodeError,TypeError,ValueError): record=None
        if record is not None and not refresh and time.time() - record["timestamp"] < CACHE_TTL:
            if self._closed or self.cache.closed: raise GitHubError('GitHub client is closed.')
            return record["body"], "cache"
        try:
            body = loader()
            if validate is not None: validate(body)
        except GitHubError:
            if self._closed or self.cache.closed: raise GitHubError('GitHub client is closed.') from None
            if record is not None:
                return record["body"], "stale cache"
            raise
        if self._closed or self.cache.closed: raise GitHubError('GitHub client is closed.')
        self.cache.put(key, body)
        return body, "network"

    @staticmethod
    def _default_branch(body: Any) -> str:
        value=body.get('default_branch') if isinstance(body,dict) else None
        if not isinstance(value,str) or not value or _path(value)!=value:
            raise GitHubError("GitHub did not provide a valid default branch.")
        return value

    def _validate_document(self, body: Any) -> None:
        try: valid=isinstance(body,str) and len(body.encode('utf-8'))<=self.max_bytes
        except UnicodeError: valid=False
        if not valid: raise GitHubError('Invalid cached GitHub document.')

    @staticmethod
    def _directory_entries(payload: Any, path: str) -> tuple[GitHubEntry,...]:
        if isinstance(payload,dict):
            if (set(payload)!={'entries','api_limit_reached'} or
                    type(payload['api_limit_reached']) is not bool):
                raise GitHubError('Invalid cached GitHub directory metadata.')
            payload=payload['entries']
        if not isinstance(payload,list) or len(payload)>1000:
            raise GitHubError('Invalid cached GitHub directory listing.')
        rows=[]; seen=set()
        for item in payload:
            if not isinstance(item,dict) or not isinstance(item.get('path'),str) or type(item.get('directory')) is not bool:
                raise GitHubError('Invalid cached GitHub directory entry.')
            normalized=_path(item['path'])
            if (not normalized or normalized!=item['path'] or posixpath.dirname(normalized)!=path or
                    (not item['directory'] and not is_markdown(normalized)) or normalized in seen):
                raise GitHubError('Invalid cached GitHub directory entry.')
            seen.add(normalized); rows.append(GitHubEntry(normalized,item['directory']))
        return tuple(rows)

    def resolve(self, loc: GitHubLocation) -> GitHubLocation:
        if loc.ref: return loc
        key=github_cache_key('default',replace(loc,ref=''))
        body,_=self._get(key,False,lambda:self._request_json(self._api(loc),1024*1024),self._default_branch)
        return replace(loc,ref=self._default_branch(body))

    def document(self, loc: GitHubLocation, refresh: bool = False) -> tuple[str, str]:
        loc = self.resolve(loc)
        if loc.directory or not is_markdown(loc.path):
            raise GitHubError("A GitHub Markdown file is required.")
        key = github_cache_key("document",loc,loc.path)
        def download() -> str:
            path = urllib.parse.quote(loc.path, safe="/")
            query = urllib.parse.urlencode({"ref": loc.ref})
            result = self._request_json(self._api(loc, "/contents/" + path) + "?" + query,
                                        min(3 * self.max_bytes + 1048576, 32 * 1024 * 1024))
            if not isinstance(result, dict) or result.get("type") != "file" or result.get("encoding") != "base64":
                raise GitHubError("GitHub did not return readable Markdown file contents.")
            if type(result.get("size")) is int and result["size"] > self.max_bytes:
                raise GitHubError("GitHub Markdown file exceeds the configured size limit.")
            content = result.get("content")
            if not isinstance(content, str):
                raise GitHubError("GitHub file has no readable content.")
            try:
                raw = base64.b64decode(content.replace("\n", ""), validate=True)
                if len(raw) > self.max_bytes:
                    raise GitHubError("GitHub Markdown file exceeds the configured size limit.")
                return raw.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
            except (binascii.Error, UnicodeError, ValueError) as exc:
                if isinstance(exc,GitHubError): raise
                raise GitHubError("GitHub Markdown file is not valid UTF-8/base64.") from None
        return self._get(key,refresh,download,self._validate_document)

    def cached_document(self, loc: GitHubLocation) -> str | None:
        if loc.directory or not loc.ref:
            return None
        key = github_cache_key("document",loc,loc.path)
        cached = self.cache.get(key)
        body = cached.get("body") if cached else None
        try: self._validate_document(body)
        except GitHubError: return None
        return body

    def directory(self, loc: GitHubLocation, path: str = "", refresh: bool = False) -> tuple[tuple[GitHubEntry, ...], str]:
        loc = self.resolve(loc)
        path = _path(path)
        key = github_cache_key("directory",loc,path)
        def download():
            endpoint = "/contents" + ("/" + urllib.parse.quote(path, safe="/") if path else "")
            payload = self._request_json(self._api(loc, endpoint) + "?" + urllib.parse.urlencode({"ref": loc.ref}), 4 * 1024 * 1024)
            if not isinstance(payload, list):
                raise GitHubError("GitHub path is not a directory.")
            if len(payload)>1000: raise GitHubError('GitHub directory exceeds the entry budget.')
            output = []; seen=set()
            for item in payload:
                if not isinstance(item, dict) or item.get("type") not in ("dir", "file"):
                    continue
                name = item.get("path")
                if not isinstance(name, str):
                    continue
                try:
                    normalized = _path(name)
                except GitHubError:
                    continue
                if not normalized or normalized!=name or posixpath.dirname(normalized)!=path or normalized in seen:
                    continue
                directory = item["type"] == "dir"
                if directory or is_markdown(normalized):
                    seen.add(normalized); output.append({"path": normalized, "directory": directory})
            output.sort(key=lambda item: (not item["directory"], item["path"].casefold()))
            return {'entries':output,'api_limit_reached':len(payload)==1000}
        payload,source=self._get(key,refresh,download,lambda body:self._directory_entries(body,path))
        if self._directory_limit(payload): source+=' · listing may be incomplete (1,000 API entries)'
        return self._directory_entries(payload,path),source

    @staticmethod
    def _directory_limit(payload: Any) -> bool:
        # Legacy cached lists have no unfiltered count; 1,000 retained entries
        # nevertheless proves that the API boundary was reached.
        return payload['api_limit_reached'] if isinstance(payload,dict) else len(payload)==1000

    def cached_directory_info(self, loc: GitHubLocation, path: str = '', *,
                              memory_only: bool = False) -> tuple[tuple[GitHubEntry,...],bool] | None:
        if not loc.ref: return None
        path=_path(path); key=github_cache_key('directory',loc,path)
        cached=self.cache.peek(key) if memory_only else self.cache.get(key)
        body=cached.get('body') if cached else None
        try:
            entries=self._directory_entries(body,path)
            return entries,self._directory_limit(body)
        except GitHubError: return None

    def cached_directory(self, loc: GitHubLocation, path: str = '', *,
                         memory_only: bool = False) -> tuple[GitHubEntry,...] | None:
        listing=self.cached_directory_info(loc,path,memory_only=memory_only)
        return listing[0] if listing is not None else None

    def directory_limit_reached(self, loc: GitHubLocation, path: str = '') -> bool:
        listing=self.cached_directory_info(loc,path,memory_only=True)
        return listing[1] if listing is not None else False


def directory_markdown(loc: GitHubLocation, entries: tuple[GitHubEntry, ...],
                       max_bytes: int = 16*1024*1024, *, api_limit_reached: bool = False) -> str:
    """Synthetic index with byte limits applied before escaping each link."""
    if len(entries)>1000: raise GitHubError('GitHub directory exceeds the entry budget.')
    title = f"{loc.owner}/{loc.repo} / {loc.path + '/' if loc.path else ''}"
    lines = ["# " + title + "\n\n", f"GitHub branch `{loc.ref}` · read-only directory\n\n"]
    api_limit_reached=api_limit_reached or len(entries)==1000
    if api_limit_reached:
        lines.append('(GitHub returned its 1,000-entry directory limit; more entries may exist.)\n\n')
    if loc.path:
        lines.append("- [Parent directory](../)\n")
    if not entries:
        lines.append('(No Markdown documents or subdirectories'+
                     (' among the returned entries' if api_limit_reached else '')+'.)\n')
    used=sum(len(line.encode('utf-8')) for line in lines)
    if used>max_bytes: raise GitHubError('GitHub directory header exceeds the document size budget.')
    # Percent-encoded hrefs can triple UTF-8 bytes, and Markdown label escaping
    # expands brackets again. Account for those sizes using bounded source
    # names before constructing any of the escaped/encoded result strings.
    safe=frozenset(b'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~')
    sizes=[]
    for entry in entries:
        name=entry.name; raw=name.encode('utf-8')
        escapes=name.count('\\')+name.count('[')+name.count(']')
        encoded=len(raw)+2*sum(byte not in safe for byte in raw)
        sizes.append(7+len(raw)+escapes+encoded+(2 if entry.directory else 0))
    marker='\n(Directory listing truncated to the document size limit; use the Filesystem tree to browse remaining entries.)\n'
    truncated=used+sum(sizes)>max_bytes
    limit=max_bytes-len(marker.encode('utf-8')) if truncated else max_bytes
    if used>limit: raise GitHubError('GitHub directory header exceeds the document size budget.')
    for entry,size in zip(entries,sizes):
        if used+size>limit: break
        name = entry.name.replace("\\", "\\\\").replace("[", "\\[").replace("]", "\\]")
        target = urllib.parse.quote(entry.name, safe="-._~") + ("/" if entry.directory else "")
        lines.append(f"- [{name + ('/' if entry.directory else '')}]({target})\n"); used+=size
    if truncated: lines.append(marker)
    return ''.join(lines)


@dataclass(frozen=True, slots=True)
class LinkTarget:
    kind: str
    value: str
    fragment: str = ''


def classify_link(url: str, files: SafeFiles, current: Path | None) -> LinkTarget:
    if not url or len(url)>4096 or any(unsafe_codepoint(c) or c.isspace() for c in url):
        raise PathError('Unsafe or empty link.')
    parsed=urllib.parse.urlsplit(url)
    if parsed.username or parsed.password: raise PathError('Links containing credentials are not opened.')
    scheme=parsed.scheme.lower()
    if scheme in ('http','https'):
        if not parsed.netloc or not parsed.hostname: raise PathError('External link is missing a host.')
        return LinkTarget('external',url)
    if scheme=='mailto':
        if not parsed.path or '\r' in urllib.parse.unquote(url) or '\n' in urllib.parse.unquote(url):
            raise PathError('Unsafe mailto link.')
        return LinkTarget('external',url)
    if scheme or parsed.netloc: raise PathError('This link scheme is not permitted.')
    decoded=urllib.parse.unquote(parsed.path)
    if any(unsafe_codepoint(c) for c in decoded): raise PathError('Encoded controls in links are not permitted.')
    fragment=urllib.parse.unquote(parsed.fragment)
    if any(unsafe_codepoint(c) for c in fragment): raise PathError('Unsafe link fragment.')
    if not decoded: return LinkTarget('heading',fragment)
    if parsed.query: raise PathError('Queries are not supported on local file links.')
    base=current.parent if current else files.root
    target=files.resolve(base/decoded)
    return LinkTarget('local',str(target),fragment)


def allowed_scripts(config: Config, directory: Path = APP_DIR) -> tuple[list[Path],list[str]]:
    paths=[]; diagnostics=[]
    for name in config.get('scripts','allowlist'):
        if (Path(name).name!=name or '/' in name or '\\' in name or not name.lower().endswith('.py')
            or name.casefold()=='mdbm.py' or ':' in name):
            diagnostics.append('Rejected script allowlist entry: '+display_text(name)); continue
        path=directory/name
        if path.is_symlink() or not path.is_file() or path.resolve()==Path(__file__).resolve():
            diagnostics.append('Script is missing, symlinked, or is MDBM itself: '+display_text(name)); continue
        paths.append(path)
    return paths,diagnostics


def parse_script_args(value: str) -> list[str]:
    try: args=json.loads(value)
    except (ValueError,RecursionError): raise MDBMError('Arguments must be a JSON array, for example ["--count", "4"].') from None
    if not isinstance(args,list) or len(args)>128 or not all(isinstance(v,str) and len(v)<=4096 and '\0' not in v for v in args):
        raise MDBMError('Use at most 128 string arguments, each no longer than 4096 characters.')
    return args


# Windows launch uses a one-byte gate: the script cannot spawn descendants until
# its process has joined the parent's kill-on-close job. EOF means do not run.
_WINDOWS_SCRIPT_BOOTSTRAP = """import os, runpy, sys
if sys.stdin.buffer.read(1) != b'\\x01':
    raise SystemExit(125)
sys.stdin.close()
sys.stdin = open(os.devnull)
sys.argv = sys.argv[1:]
if sys.path and sys.path[0] == '':
    del sys.path[0]
sys.path.insert(0, os.path.dirname(os.path.abspath(sys.argv[0])))
runpy.run_path(sys.argv[0], run_name='__main__')
"""


class _WindowsScriptJob:
    """Own a Windows process tree without console control events or a shell."""
    def __init__(self):
        import ctypes
        from ctypes import wintypes
        class BasicLimits(ctypes.Structure):
            _fields_=[('process_time',ctypes.c_longlong),('job_time',ctypes.c_longlong),
                      ('flags',wintypes.DWORD),('minimum',ctypes.c_size_t),
                      ('maximum',ctypes.c_size_t),('active',wintypes.DWORD),
                      ('affinity',ctypes.c_size_t),('priority',wintypes.DWORD),
                      ('scheduling',wintypes.DWORD)]
        class ExtendedLimits(ctypes.Structure):
            _fields_=[('basic',BasicLimits),('io',ctypes.c_ulonglong*6),
                      ('process_memory',ctypes.c_size_t),('job_memory',ctypes.c_size_t),
                      ('peak_process',ctypes.c_size_t),('peak_job',ctypes.c_size_t)]
        self.api=ctypes.WinDLL('kernel32',use_last_error=True)
        signatures={
            'CreateJobObjectW':([ctypes.c_void_p,wintypes.LPCWSTR],wintypes.HANDLE),
            'SetInformationJobObject':([wintypes.HANDLE,ctypes.c_int,ctypes.c_void_p,wintypes.DWORD],wintypes.BOOL),
            'OpenProcess':([wintypes.DWORD,wintypes.BOOL,wintypes.DWORD],wintypes.HANDLE),
            'AssignProcessToJobObject':([wintypes.HANDLE,wintypes.HANDLE],wintypes.BOOL),
            'CloseHandle':([wintypes.HANDLE],wintypes.BOOL),
        }
        for name,(args,result) in signatures.items():
            function=getattr(self.api,name); function.argtypes=args; function.restype=result
        self.handle=self.api.CreateJobObjectW(None,None)
        if not self.handle: raise ctypes.WinError(ctypes.get_last_error())
        limits=ExtendedLimits(); limits.basic.flags=0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not self.api.SetInformationJobObject(self.handle,9,ctypes.byref(limits),ctypes.sizeof(limits)):
            error=ctypes.WinError(ctypes.get_last_error()); self.close(); raise error

    def assign(self, pid: int) -> None:
        import ctypes
        process=self.api.OpenProcess(0x0101,False,pid)  # PROCESS_SET_QUOTA | PROCESS_TERMINATE
        if not process: raise ctypes.WinError(ctypes.get_last_error())
        try:
            if not self.api.AssignProcessToJobObject(self.handle,process):
                raise ctypes.WinError(ctypes.get_last_error())
        finally: self.api.CloseHandle(process)

    def close(self) -> None:
        if self.handle:
            handle=self.handle; self.handle=None; self.api.CloseHandle(handle)


class ScriptRunner:
    """One bounded-output invocation, owning its process group/job until drained."""
    def __init__(self, max_bytes: int = 256*1024):
        self.max_bytes=max(0,max_bytes); self.output=''; self.truncated=False; self._output_bytes=0
        self.process: asyncio.subprocess.Process | None=None
        self.returncode: int | None=None; self.cancelled=False; self.running=False
        self.on_change: Callable[[],None]=lambda:None
        self._reader: asyncio.Task | None=None; self._stop_task: asyncio.Task | None=None
        self._run_task: asyncio.Task | None=None; self._finished=asyncio.Event()
        self._job: _WindowsScriptJob | None=None

    def _append(self, text: str) -> None:
        safe=''.join(c if c in '\n\t' or not unsafe_codepoint(c) else '�' for c in text)
        encoded=safe.encode('utf-8'); remaining=self.max_bytes-self._output_bytes
        kept=encoded[:remaining].decode('utf-8','ignore')
        self.output+=kept; self._output_bytes+=len(kept.encode('utf-8'))
        if len(encoded)>remaining: self.truncated=True
        self.on_change()

    async def _read_output(self) -> None:
        assert self.process is not None and self.process.stdout is not None
        decoder=io.IncrementalNewlineDecoder(codecs.getincrementaldecoder('utf-8')('replace'),translate=True)
        while chunk:=await self.process.stdout.read(4096): self._append(decoder.decode(chunk))
        self._append(decoder.decode(b'',final=True))

    async def _settled(self) -> None:
        # Process.wait() may also wait for inherited stdout handles. Watch the
        # exit status separately while the independent reader keeps draining.
        while self.process is not None and (self.process.returncode is None or
                                             (self._reader is not None and not self._reader.done())):
            await asyncio.sleep(.01)

    def _signal_group(self, force: bool = False) -> None:
        if self.process is None: return
        if os.name=='posix':
            # The group can outlive its leader. Do not skip it merely because
            # the directly launched process already has a return code.
            with contextlib.suppress(ProcessLookupError):
                os.killpg(self.process.pid,signal.SIGKILL if force else signal.SIGTERM)
        else:
            if self._job: self._job.close()
            if self.process.returncode is None:
                with contextlib.suppress(ProcessLookupError): self.process.kill()

    async def _stop(self) -> None:
        self._signal_group()
        try: await asyncio.wait_for(self._settled(),1.0)
        except asyncio.TimeoutError:
            self._signal_group(force=True)
            try: await asyncio.wait_for(self._settled(),1.0)
            except asyncio.TimeoutError:
                # A deliberately detached POSIX descendant can hold a duplicate
                # output handle. It is outside our group; never hang shutdown.
                if self._reader and not self._reader.done(): self._reader.cancel()
                if self.process and self.process.stdout:
                    transport=getattr(self.process.stdout,'_transport',None)
                    if transport is not None: transport.close()
                self._append('\nOutput pipe closed after process cleanup timed out.\n')
        if self._reader:
            with contextlib.suppress(asyncio.CancelledError): await self._reader
        if self.process is not None:
            self.returncode=self.process.returncode

    async def _cleanup(self) -> None:
        if self.process is not None:
            if self._stop_task is None: self._stop_task=asyncio.create_task(self._stop())
            await asyncio.shield(self._stop_task)

    async def run(self, path: Path, args: list[str], authorized: Sequence[Path]) -> None:
        if self.running or self._run_task is not None: raise MDBMError('This script invocation has already started.')
        if path not in authorized or path.is_symlink() or path.name.casefold()=='mdbm.py':
            raise MDBMError('Script is not currently allowlisted.')
        self._run_task=asyncio.current_task()
        if self.cancelled:
            self.returncode=-1; self._finished.set(); self.on_change(); return
        self.running=True
        kwargs: dict[str,Any]={'stdout':asyncio.subprocess.PIPE,'stderr':asyncio.subprocess.STDOUT,
                              'stdin':asyncio.subprocess.DEVNULL,'cwd':str(path.parent),
                              'env':{**os.environ,'PYTHONIOENCODING':'utf-8'}}
        # Launcher isolation must also hold for the child interpreter. -E
        # ignores PYTHONHOME/PYTHONPATH while retaining approved sibling imports;
        # -X utf8 supplies output encoding independently of Python environment.
        command=[sys.executable,'-E','-X','utf8',str(path),*args]
        spawn: asyncio.Task | None=None
        try:
            if os.name=='posix': kwargs['start_new_session']=True
            elif os.name=='nt':
                self._job=_WindowsScriptJob()
                kwargs['creationflags']=getattr(subprocess,'CREATE_NEW_PROCESS_GROUP',0)
                kwargs['stdin']=asyncio.subprocess.PIPE
                command=[sys.executable,'-E','-X','utf8','-c',_WINDOWS_SCRIPT_BOOTSTRAP,str(path),*args]
            # Shield creation so task cancellation cannot lose the process handle.
            spawn=asyncio.create_task(asyncio.create_subprocess_exec(*command,**kwargs))
            self.process=await asyncio.shield(spawn)
            self._reader=asyncio.create_task(self._read_output())
            if self._job:
                self._job.assign(self.process.pid)
                assert self.process.stdin is not None
                if not self.cancelled:
                    self.process.stdin.write(b'\x01'); await self.process.stdin.drain()
                self.process.stdin.close()
            if self.cancelled: await self._cleanup()
            while self.process.returncode is None: await asyncio.sleep(.01)
            # A completed script cannot leave grandchildren owning our output
            # pipe. Normal completion and cancellation share tree cleanup.
            await self._cleanup()
        except asyncio.CancelledError:
            self.cancelled=True
            if self.process is None and spawn is not None:
                self.process=await spawn
                self._reader=asyncio.create_task(self._read_output())
            await self._cleanup()
            raise
        except OSError as exc:
            await self._cleanup()
            self._append('\nLaunch failed: '+display_text(exc)); self.returncode=-1
        finally:
            if self._job: self._job.close()
            self.running=False; self._finished.set(); self.on_change()

    async def cancel(self) -> None:
        self.cancelled=True
        if self.process is not None: await self._cleanup()
        if self.running and asyncio.current_task() is not self._run_task:
            await self._finished.wait()


# =============================================================================
# 10. Command registry, overlays and controller-owned asynchronous preview worker
# =============================================================================
@dataclass(frozen=True, slots=True)
class Command:
    id: str
    label: str
    callback: Callable[[Any],None]
    keys: tuple[str,...] = ()
    category: str = 'Navigate'
    keyboard_path: str = ''
    visible: bool = True


class CommandRegistry:
    def __init__(self):
        self.commands: dict[str,Command]={}

    def add(self, id_: str, label: str, callback: Callable[[Any],None], keys: Sequence[str] = (),
            category: str = 'Navigate', keyboard: str = '', visible: bool = True) -> None:
        if id_ in self.commands: raise ValueError('Duplicate command '+id_)
        self.commands[id_]=Command(id_,label,callback,tuple(keys),category,
                                  keyboard or (' / '.join(keys) if keys else 'Ctrl+P → '+label),visible)

    def invoke(self, id_: str, payload: Any = None) -> None:
        if id_ not in self.commands: raise MDBMError('Unknown command: '+id_)
        self.commands[id_].callback(payload)

    def parity_errors(self, hits: Iterable[Hit]) -> list[str]:
        return [h.command for h in hits if h.command not in self.commands or not self.commands[h.command].keyboard_path]


@dataclass(frozen=True, slots=True)
class MenuItem:
    label: str
    command: str = ''
    payload: Any = None
    children: tuple[MenuItem,...] = ()
    enabled: bool = True
    destructive: bool = False


@dataclass(slots=True)
class Overlay:
    kind: str
    title: str
    items: list[MenuItem] = field(default_factory=list)
    index: int = 0
    hover: int = -1
    scroll: int = 0
    anchor: tuple[int,int] = (2,2)
    rect: Rect = Rect(0,0,1,1)
    editor: DocumentModel | None = None
    message: str = ''
    accept: Callable[[str],None] | None = None
    cancel: Callable[[],None] | None = None
    actions: list[tuple[str,Callable[[],None] | None]] = field(default_factory=list)
    runner: ScriptRunner | None = None
    tag: str = field(default_factory=lambda:uuid.uuid4().hex)
    field_scroll: int = 0
    input_y: int = 0
    list_y: int = 0
    refresh: Callable[[Overlay],None] | None = None
    field_rect: Rect | None = None
    list_height: int = 0
    painted: bool = False
    parent: tuple[str,int] | None = None


@dataclass(slots=True)
class Capture:
    kind: str
    button: str
    tile: Tile | None = None
    axis: str = ''
    original_layout: LayoutState | None = None
    bounds: Rect = Rect(0,0,1,1)
    original_cursor: int = 0
    original_anchor: int | None = None
    anchor: int = 0
    granularity: str = 'character'
    selection_end: int = 0
    pointer: tuple[int,int] = (0,0)


class SerialIOWorker:
    """Bounded, ordered disk work; only the controller invokes completions.

    A replaced pending state snapshot moves to the tail, so it cannot publish
    ahead of an older explicit save/clear transaction. Running work is never
    cancelled: a completed atomic write must be acknowledged before shutdown.
    """
    def __init__(self, capacity: int = MAX_OPEN_DOCUMENTS*2+8):
        import threading
        self.condition=threading.Condition()
        self.capacity=capacity
        self.pending: collections.OrderedDict[str,tuple[Callable[[],Any],Callable[[Any,Exception | None],None]]]=collections.OrderedDict()
        self.results: collections.deque[tuple[str,Callable[[Any,Exception | None],None],Any,Exception | None]]=collections.deque()
        self.running: str | None=None; self.closed=False
        self.thread=threading.Thread(target=self._run,name='MDBM-disk',daemon=True)
        self.thread.start()

    def request(self, key: str, work: Callable[[],Any],
                complete: Callable[[Any,Exception | None],None], *, replace_pending: bool = False) -> bool:
        with self.condition:
            if self.closed: return False
            if key in self.pending:
                if not replace_pending: return False
                del self.pending[key]
            elif len(self.pending)+len(self.results)+int(self.running is not None)>=self.capacity:
                return False
            self.pending[key]=(work,complete); self.condition.notify()
            return True

    def _run(self) -> None:
        while True:
            with self.condition:
                self.condition.wait_for(lambda:self.pending or self.closed)
                if not self.pending: return
                key,(work,complete)=self.pending.popitem(last=False); self.running=key
            value=None; error=None
            try: value=work()
            except Exception as exc: error=exc
            with self.condition:
                self.results.append((key,complete,value,error)); self.running=None
                self.condition.notify_all()

    def poll(self) -> tuple[str,Callable[[Any,Exception | None],None],Any,Exception | None] | None:
        with self.condition:
            return self.results.popleft() if self.results else None

    def busy(self, key: str | None = None) -> bool:
        with self.condition:
            if key is None: return bool(self.running or self.pending or self.results)
            return key==self.running or key in self.pending or any(item[0]==key for item in self.results)

    def close(self) -> None:
        """Drain accepted work before releasing any state-store ownership."""
        with self.condition:
            self.closed=True; self.condition.notify_all()
        self.thread.join()


class GitHubIOWorker(SerialIOWorker):
    """One bounded network lane, independent of disk saves and state writes.

    Network reads have no document side effects. Shutdown drops queued reads
    and completions; the client interrupts connected work before this closes.
    Host DNS resolution may outlive the short join, but this daemon lane cannot
    hold up interpreter exit or publish after its client cache is closed.
    """
    def __init__(self, capacity: int = 8):
        super().__init__(capacity)
        self.thread.name='MDBM-GitHub'

    def close(self) -> None:
        with self.condition:
            self.closed=True; self.pending.clear(); self.results.clear()
            self.condition.notify_all()
        self.thread.join(timeout=.1)


@dataclass(frozen=True, slots=True)
class SaveConflict:
    message: str
    observed: Fingerprint | None


class PreviewWorker:
    """One running job, one replaceable request and one latest completion.

    Parsing is independent of viewport policy. A bounded worker-local LRU and
    the controller's immutable parsed snapshot let resize/ASCII changes reflow
    without invoking the Markdown parser. Superseded layout work is cancelled.
    The Markdown library is a full-document parser. Observer rules allow
    cooperative cancellation between blocks/inline tokens; opaque individual
    rules and initial indexing still run to completion. Parsing is not incremental.
    """
    def __init__(self):
        import threading
        self.condition=threading.Condition()
        self.pending: tuple[Any,...] | None=None
        self.result: tuple[Any,...] | None=None
        self.stopped=False; self.busy=False; self.serial=0
        self.latest_source: tuple[str,int,int] | None=None
        self.parse_cache: collections.OrderedDict[str,tuple[str,int,ParsedMarkdown]]=collections.OrderedDict()
        self.cache_chars=0; self.parse_count=0; self.layout_count=0
        self.last_parse_seconds=0.; self.last_layout_seconds=0.
        self.thread=threading.Thread(target=self._run,name='MDBM-preview',daemon=True); self.thread.start()

    def request(self, *args: Any, parsed: ParsedMarkdown | None = None) -> None:
        if len(args)==4:
            text,generation,width,ascii_only=args
            document_id=''; legacy=True
        elif len(args)==5:
            document_id,text,generation,width,ascii_only=args
            legacy=False
        else:
            raise TypeError('PreviewWorker.request expects 4 or 5 arguments')
        document_id=str(document_id); text=str(text); generation=int(generation)
        with self.condition:
            if self.stopped: return
            self.serial+=1
            self.latest_source=(document_id,generation,id(text))
            self.pending=(document_id,text,generation,int(width),bool(ascii_only),legacy,parsed,self.serial)
            self.condition.notify()

    def _remember(self, document_id: str, text: str, parsed: ParsedMarkdown) -> None:
        prior=self.parse_cache.pop(document_id,None)
        if prior: self.cache_chars-=len(prior[0])
        if len(text)>MAX_PARSE_CACHE_CHARS: return
        self.parse_cache[document_id]=(text,parsed.generation,parsed)
        self.cache_chars+=len(text)
        while len(self.parse_cache)>MAX_PARSE_CACHE_DOCUMENTS or self.cache_chars>MAX_PARSE_CACHE_CHARS:
            _,entry=self.parse_cache.popitem(last=False); self.cache_chars-=len(entry[0])

    def _run(self) -> None:
        while True:
            with self.condition:
                self.condition.wait_for(lambda:self.pending is not None or self.stopped)
                if self.stopped: return
                job=self.pending; self.pending=None; self.busy=True
            assert job is not None
            document_id,text,generation,width,ascii_only,legacy,parsed,serial=job
            source=(document_id,generation,id(text))
            yield_at=time.monotonic()+.002
            def checkpoint(parsing: bool = False) -> bool:
                nonlocal yield_at
                if self.stopped or (source!=self.latest_source if parsing else serial!=self.serial): return True
                # A pure-Python layout loop can repeatedly win the GIL while
                # terminal composition calls grapheme routines that release it.
                # Short cooperative slices keep fast ASCII reflow from starving
                # input/frame work, even though it finishes much sooner overall.
                if time.monotonic()>=yield_at:
                    # Parsing has explicit observer checkpoints in addition
                    # to Python's normal scheduling. Yield less aggressively
                    # than the glyph-heavy layout loop so these cancellation
                    # points do not add a one-third sleep tax to tokenization.
                    time.sleep(.001); yield_at=time.monotonic()+(.008 if parsing else .002)
                return self.stopped or (source!=self.latest_source if parsing else serial!=self.serial)
            cancelled=lambda:checkpoint()
            parse_cancelled=lambda:checkpoint(True)
            try:
                if parsed is None or parsed.generation!=generation:
                    cached=self.parse_cache.get(document_id)
                    if cached and cached[0] is text and cached[1]==generation:
                        parsed=cached[2]
                    else:
                        started=time.monotonic(); self.parse_count+=1
                        parsed=MarkdownEngine().parse(text,generation,parse_cancelled)
                        self.last_parse_seconds=time.monotonic()-started
                self._remember(document_id,text,parsed)
                if cancelled(): raise CancelledWork()
                started=time.monotonic(); self.layout_count+=1
                preview=make_preview_layout(parsed,width,ascii_only,cancelled)
                self.last_layout_seconds=time.monotonic()-started
                result: Any=(parsed,preview)
            except CancelledWork:
                with self.condition: self.busy=False
                continue
            except Exception as exc: result=display_text(exc)
            with self.condition:
                if not cancelled():
                    self.result=(generation,width,result) if legacy else (document_id,generation,width,result)
                self.busy=False
                self.condition.notify_all()

    def poll(self) -> tuple[Any,...] | None:
        with self.condition:
            result=self.result; self.result=None; return result

    def close(self) -> None:
        with self.condition:
            self.stopped=True; self.pending=None; self.result=None; self.condition.notify()
        if self.thread is not __import__('threading').current_thread(): self.thread.join(timeout=.1)


@dataclass(frozen=True, slots=True)
class DocumentSearchSnapshot:
    document_id: str
    document: DocumentModel  # Identity only; the worker never reads mutable fields.
    generation: int
    text: str
    line_starts: Sequence[int]
    label: str


def search_document_snapshots(snapshots: Sequence[DocumentSearchSnapshot], needle: str,
                              ascii_only: bool,
                              cancelled: Callable[[],bool] | None = None) -> tuple[list[MenuItem],bool]:
    """Search immutable text in cancellable chunks, including boundary matches."""
    items=[]; truncated=False
    if not needle: return items,truncated
    for snapshot in snapshots:
        text=snapshot.text; position=0
        while position<=len(text)-len(needle):
            if cancelled and cancelled(): raise CancelledWork()
            boundary=min(len(text),position+SEARCH_CHUNK_CHARS+len(needle)-1)
            start=text.find(needle,position,boundary)
            if start<0:
                position+=SEARCH_CHUNK_CHARS; continue
            if len(items)>=MAX_DOCUMENT_MATCHES:
                truncated=True; break
            end=start+len(needle)
            row=bisect.bisect_right(snapshot.line_starts,start)-1
            line_start=snapshot.line_starts[row]
            line_end=snapshot.line_starts[row+1]-1 if row+1<len(snapshot.line_starts) else len(text)
            left=max(line_start,start-24); right=min(line_end,start+96)
            excerpt=('…' if left>line_start else '')+text[left:right]+('…' if right<line_end else '')
            label=f'{snapshot.label}:{row+1}:{start-line_start+1}  '+display_text(excerpt,ascii_only)
            payload=(snapshot.document_id,snapshot.document,snapshot.generation,start,end,needle)
            items.append(MenuItem(label,'document.search_result',payload))
            position=end
        if truncated: break
    return items,truncated


def scan_filesystem_tree(files: SafeFiles, expanded: frozenset[str],
                         cancelled: Callable[[],bool] | None = None) -> tuple[list[tuple[Path,int,bool,bool]],list[str]]:
    """Read a rooted, bounded tree without touching mutable controller state."""
    rows: list[tuple[Path,int,bool,bool]]=[]; diagnostics: list[str]=[]
    def visit(path: Path, depth: int) -> None:
        if cancelled and cancelled(): raise CancelledWork()
        if depth>32 or len(rows)>=20000: return
        try: entries=files.entries(path,cancelled)
        except PathError as exc: diagnostics.append(str(exc)); return
        for index,(child,directory,symlink) in enumerate(entries):
            # A recursive child may have exhausted the shared budget before
            # this parent's next sibling is reached.
            if len(rows)>=20000: return
            if index%64==0 and cancelled and cancelled(): raise CancelledWork()
            rows.append((child,depth,directory,symlink))
            if len(rows)>=20000: return
            if directory and not symlink and child.relative_to(files.root).as_posix() in expanded:
                visit(child,depth+1)
    visit(files.root,0)
    return rows,diagnostics


class FilesystemTreeWorker:
    """One replaceable read request/result, independent of durable disk writes."""
    def __init__(self):
        self.condition=threading.Condition()
        self.pending: tuple[Any,...] | None=None; self.result: tuple[Any,...] | None=None
        self.current=''; self.stopped=False
        self.thread=threading.Thread(target=self._run,name='MDBM-filesystem',daemon=True)
        self.thread.start()

    def request(self, request_id: str, files: SafeFiles, expanded: frozenset[str]) -> None:
        with self.condition:
            if self.stopped: return
            self.current=request_id; self.result=None
            self.pending=(request_id,files,expanded); self.condition.notify()

    def cancel(self, request_id: str) -> None:
        with self.condition:
            if self.current==request_id:
                self.current=''; self.pending=None; self.result=None

    def _run(self) -> None:
        while True:
            with self.condition:
                self.condition.wait_for(lambda:self.pending is not None or self.stopped)
                if self.stopped: return
                job=self.pending; self.pending=None
            assert job is not None
            request_id,files,expanded=job
            cancelled=lambda:self.stopped or self.current!=request_id
            try: result: Any=scan_filesystem_tree(files,expanded,cancelled)
            except CancelledWork: continue
            except Exception as exc: result=display_text(exc)
            with self.condition:
                if not cancelled(): self.result=(request_id,result)
                self.condition.notify_all()

    def poll(self) -> tuple[Any,...] | None:
        with self.condition:
            result=self.result; self.result=None; return result

    def close(self) -> None:
        with self.condition:
            self.stopped=True; self.current=''; self.pending=None; self.result=None; self.condition.notify()
        if self.thread is not threading.current_thread(): self.thread.join(timeout=.1)


class DocumentSearchWorker:
    """A cancellable search with bounded pending and completion slots."""
    def __init__(self):
        import threading
        self.condition=threading.Condition()
        self.pending: tuple[Any,...] | None=None; self.result: tuple[Any,...] | None=None
        self.current=''; self.stopped=False
        self.thread=threading.Thread(target=self._run,name='MDBM-search',daemon=True); self.thread.start()

    def request(self, request_id: str, snapshots: Sequence[DocumentSearchSnapshot],
                needle: str, ascii_only: bool) -> None:
        with self.condition:
            if self.stopped: return
            self.current=request_id; self.result=None
            self.pending=(request_id,snapshots,needle,ascii_only); self.condition.notify()

    def cancel(self, request_id: str) -> None:
        with self.condition:
            if self.current!=request_id: return
            self.current=''; self.pending=None; self.result=None

    def _run(self) -> None:
        while True:
            with self.condition:
                self.condition.wait_for(lambda:self.pending is not None or self.stopped)
                if self.stopped: return
                job=self.pending; self.pending=None
            assert job is not None
            request_id,snapshots,needle,ascii_only=job
            cancelled=lambda:self.stopped or self.current!=request_id
            try: result: Any=search_document_snapshots(snapshots,needle,ascii_only,cancelled)
            except CancelledWork: continue
            except Exception as exc: result=display_text(exc)
            with self.condition:
                if not cancelled(): self.result=(request_id,result)
                self.condition.notify_all()

    def poll(self) -> tuple[Any,...] | None:
        with self.condition:
            result=self.result; self.result=None; return result

    def close(self) -> None:
        with self.condition:
            self.stopped=True; self.current=''; self.pending=None; self.result=None; self.condition.notify()
        if self.thread is not __import__('threading').current_thread(): self.thread.join(timeout=.1)


WELCOME_TEXT = '''# MDBM — make room for words

A Markdown workspace with a terminal-native canvas, four persistent tiles,
and a protected interaction layer.

## Start here

Press **Ctrl+O** to open a UTF-8 Markdown file, or **Ctrl+N** for a new page.
Press **Ctrl+S** to save. **Ctrl+P** opens every command; **F10** opens the ribbon.

- Click in **Edit** to place the caret and start typing.
- Drag either divider with the left or right mouse button.
- Use the **[T]** border button to switch Filesystem and Contents.
- Use **[S]** to swap View and Edit; **[x]** hides a tile.
- **Ctrl+T** always restores the workspace.

## A small preview

| Layer | Owner | Promise |
| :--- | :--- | :--- |
| Content | You | Plain UTF-8 Markdown |
| Decoration | Theme | Data, never code |
| Interaction | MDBM | Always reachable |

> A little architecture around your writing — not in its way.

- [x] CommonMark, tables and task lists
- [x] Unicode-aware editing and source navigation
- [ ] Your next idea

```python
message = "Hello from the protected plane"
print(message)
```

Try **Theme → Choose theme**. Highlight previews a theme; Enter commits it;
Escape restores the previous one. The three reference themes are restrained
monochrome, neon circuitry and a dense glitch mosaic.

[Back to the beginning](#mdbm-make-room-for-words)
'''

HELP_TEXT = '''MDBM keyboard guide

Ctrl+N  New buffer             Ctrl+O  Open file
Ctrl+S  Save                   F4       Save as
F9      Arm next path drop    Ctrl+Q   Guarded quit
Ctrl+P  Command palette        Ctrl+T   Restore all tiles
Ctrl+B  Switch document
F10     Activate ribbon
Tab / Shift+Tab               Next / previous visible tile
Alt+1 / Alt+2 / Alt+3 / Alt+4  Filesystem / Contents / Edit / View
Alt+F / E / T / N / H / S / ? Ribbon menus (also use F10)
Alt+[ / Alt+]                 Narrow / widen left column
Alt+- / Alt+=                 Shrink / grow View

Terminal drops arrive as paste, without a reliable target panel. Recognized
paths pasted from Filesystem/Contents/View keep that keyboard focus, allowing
repeated drops. Edit insertion pastes literally by default. F9 explicitly
arms opening the NEXT bracketed-paste path(s), even while Edit is focused;
Escape cancels, and invalid payloads never edit the document when armed.
Terminal support varies: no portable native OS drag/drop event is available.

Edit: arrows, Home/End, Ctrl+Home/End, Shift navigation,
Ctrl+Left/Right, Backspace/Delete, Enter and bracketed paste.
Ctrl+A select all; Ctrl+C/X/V application clipboard; Ctrl+Z/Y undo/redo.
Ctrl+F find; F3 next; F7 previous; F6 / Ctrl+R replace;
Ctrl+G go to line and optional column. Insert a literal Tab with the command palette (Edit → Insert a tab character).
Ctrl+I is indistinguishable from Tab in standard terminals.

Documents: use Ctrl+P → Next document / Previous document / Close document.
Ctrl+B opens a filterable document list; * marks unsaved changes.
Navigate → Search open documents searches literal, case-sensitive text in
all open buffers, including unsaved edits. Enter reveals a match in Edit;
results show source line:column and stop after 200 matches.
File → Save all changed documents saves in tab order. Save As and disk
conflicts keep their usual guards. Cancelling or failing a save stops the
batch; earlier successful saves remain saved. Completion restores the
original active document. These commands are also in Ctrl+P.
Ctrl+Tab and Ctrl+Shift+Tab are intentionally not bound: standard terminal
input does not portably distinguish Ctrl+Tab from Tab across supported hosts.

Filesystem: Up/Down row; Left collapse/parent; Right expand;
Enter open/toggle; F2 rename/move; Delete trash (confirmation); F5 refresh.
GitHub: Ctrl+O accepts public HTTPS Markdown/repository URLs; links navigate
inside GitHub, Filesystem browses repository Markdown and folders, F5 refreshes.
GitHub documents remain READ ONLY; local editing is unaffected.
Contents: Up/Down row, Left/Right hierarchy, Enter reveal source.
View: Up/Down or Page keys scroll; Enter follows the selected preview link;
N / P cycle links; the command palette also exposes link navigation.

Menus: arrows select, Right opens submenu, Left/Escape goes back,
Enter activates. Outside clicks close only the top transient layer.
Theme chooser: arrows preview, Enter commits, Escape rolls back.
Tile → Workspace presets: preview Writing, Reading or Review; save up to eight
named layouts. Alt+M maximizes/restores a tile without losing its local state.
Theme → Appearance and accessibility: preview settings, Apply to keep them,
Escape to restore. Configuration files stay unchanged.
Dialogs: Enter accepts, Escape cancels; destructive choices default to Cancel.

Vim profile: Escape Normal; i/a/o Insert; v Visual; h/j/k/l, w/b, 0/$;
x delete; y copy; p paste; u undo; Ctrl+R redo; : command palette.
This is a focused Vim subset, not a complete Vim implementation.

The application clipboard is private to MDBM. Use terminal paste for OS
clipboard input. No automatic OSC52 clipboard export is performed.
'''


class Workspace:
    def __init__(self, config: Config | None = None, path: Path | None = None,
                 theme_id: str | None = None, safe_theme: bool = False,
                 restore: bool = True, persist: bool = True,
                 defer_recovery: bool = False, defer_documents: bool = False):
        self.config=config or load_config()
        self.diagnostics=list(self.config.diagnostics)
        self.store=StateStore(self.config.path('application','state_directory')) if persist else None
        if self.store: self.store.preserve_previous_recovery()
        read_session=bool(self.store and restore and self.config.get('session','restore'))
        session_present=False
        if read_session and self.store is not None and self.store.enabled:
            try: (self.store.directory/'session.json').lstat(); session_present=True
            except FileNotFoundError: pass
            except OSError: session_present=True  # An inaccessible record is not a fresh session.
        saved=self.store.read('session.json') if read_session and self.store is not None else None
        if self.store: self.diagnostics.extend(self.store.diagnostics)
        unreadable_session=False
        if not isinstance(saved,dict) or saved.get('schema') not in ('mdbm-session/1.0','mdbm-session/2.0'):
            unreadable_session=session_present and path is None
            saved={}
        root=self.config.path('application','root')
        # Keep explicit-source failure separate from an interactive fallback.
        # A headless export must not silently publish the welcome page instead.
        # Retain text only, so no exception traceback keeps this workspace alive.
        self.initial_source_error: str | None=None
        if path is not None:
            path=path.expanduser().absolute(); root=path if path.is_dir() else path.parent
        elif isinstance(saved.get('root'),str) and len(saved['root'])<=4096:
            candidate=Path(saved['root'])
            if candidate.is_dir() and not candidate.is_symlink(): root=candidate
        try: self.files=SafeFiles(root,self.config.get('application','max_file_mib')*1024*1024)
        except (OSError,PathError) as exc:
            if path is not None: self.initial_source_error=display_text(exc)
            self.diagnostics.append('Root fallback: '+display_text(exc)); self.files=SafeFiles(Path.cwd())
        self.files.protected_paths=(self.config.path('application','state_directory').absolute(),)
        if self.store: self.store.max_recovery_bytes=self.files.max_bytes
        self.github=GitHubClient(self.store,self.files.max_bytes)
        directories=[]
        for value in self.config.get('appearance','theme_directories'):
            p=Path(value).expanduser(); p=p if p.is_absolute() else self.config.base/p
            if p not in directories: directories.append(p)
        if DATA_DIR/'themes' not in directories: directories.append(DATA_DIR/'themes')
        self.catalog=ThemeCatalog(directories); self.diagnostics.extend(self.catalog.diagnostics)
        chosen='minimal' if safe_theme else theme_id or saved.get('theme',self.config.get('appearance','theme'))
        if not isinstance(chosen,str) or chosen not in self.catalog.compiled:
            self.diagnostics.append('Selected theme was unavailable; embedded Minimal is active.'); chosen='minimal'
        self.theme=self.catalog.get(chosen); self.painter=ThemePainter(self.theme)
        self._committed_theme_id=self.theme.id
        self._appearance_preview: dict[str,Any] | None=None
        self._restore_appearance(saved.get('appearance_preferences'))
        self._appearance_ascii_policy=self.config.ascii
        self.layout=initial_layout(self.config)
        self._workspace_preview: tuple[LayoutState,LayoutState | None] | None=None
        self._maximized_layout: LayoutState | None=None
        self.custom_workspaces: dict[str,LayoutState]={}
        self.memories={tile:TileMemory() for tile in Tile}
        self.contents_collapsed: set[str]=set()
        self._contents_navigation_serial=0
        self._restore_layout(saved)

        self.parsed=ParsedMarkdown(-1,(PreviewBlock('empty',0,1,(Span('Preparing Markdown preview…','muted'),)),),())
        self.preview=make_preview_layout(self.parsed,40,self.config.ascii)
        self.requested_parse: tuple[int,int] | None=None; self.preview_width=40
        self._selected_link=-1; self._view_links: list[str]=[]
        self.documents: list[OpenDocumentState]=[]; self.active_document_id=''
        restored_id: str | None=None
        active=path if path is not None and not path.is_dir() else None
        startup_documents: dict[str,Any] | None=None
        if defer_documents:
            if active is not None:
                ident=uuid.uuid4().hex
                startup_documents={'schema':'mdbm-session/2.0','documents':[{'id':ident,'path':str(active)}],
                                   'active_document':ident}
            elif path is None and saved.get('schema')=='mdbm-session/2.0':
                startup_documents=saved
            elif path is None and isinstance(saved.get('active_file'),str):
                ident=uuid.uuid4().hex
                startup_documents={'schema':'mdbm-session/2.0','documents':[{
                    'id':ident,'path':saved['active_file'],'cursor':saved.get('cursor'),
                    'anchor':saved.get('anchor')}],'active_document':ident}
                active=Path(saved['active_file'])
        if startup_documents is not None:
            pass  # The first frame uses a placeholder while the disk worker prepares documents.
        elif active is not None:
            try:
                active=self.files.resolve(active)
                doc=DocumentModel.loaded(self.files.load(active)) if active.exists() else DocumentModel('',active)
                state=self._make_document_state(doc); self.documents.append(state); restored_id=state.id
            except (OSError,PathError,ConflictError) as exc:
                if self.initial_source_error is None: self.initial_source_error=display_text(exc)
                self.diagnostics.append('File not opened: '+display_text(exc))
        elif path is None and saved.get('schema')=='mdbm-session/2.0':
            restored_id=self._restore_session_documents(saved)
        elif path is None and isinstance(saved.get('active_file'),str):
            try:
                active=self.files.resolve(saved['active_file'])
                doc=DocumentModel.loaded(self.files.load(active)) if active.exists() else DocumentModel('',active)
                position=saved.get('cursor',0); anchor=saved.get('anchor')
                if type(position) is int: doc.cursor=max(0,min(len(doc.text),position))
                if type(anchor) is int: doc.anchor=max(0,min(len(doc.text),anchor))
                state=self._make_document_state(doc); self.documents.append(state); restored_id=state.id
            except (OSError,PathError,ConflictError) as exc:
                self.diagnostics.append('File not opened: '+display_text(exc))
        if not self.documents:
            state=self._make_document_state(DocumentModel(WELCOME_TEXT)); state.placeholder=True
            self.documents.append(state); restored_id=state.id
        target=self._state_by_id(restored_id) if restored_id else self.documents[0]
        self._bind_document_state(target or self.documents[0],emit=False)

        if not HAVE_MDIT_PLUGINS:
            self.diagnostics.append('mdit-py-plugins is not installed: bootstrap task/footnote rendering is active. Install requirements for the release parser.')
        try:
            if tuple(map(int,importlib.metadata.version('prompt-toolkit').split('.')[:3]))<(3,0,53):
                self.diagnostics.append('prompt-toolkit is older than the declared 3.0.53 release requirement; local bootstrap mode.')
        except (ValueError,importlib.metadata.PackageNotFoundError): pass
        self.registry=CommandRegistry(); self.overlays: list[Overlay]=[]
        self.capture: Capture | None=None; self.geometry: Geometry | None=None; self.hits: list[Hit]=[]
        self.app: Application | None=None; self.worker: PreviewWorker | None=None
        self.io_worker: SerialIOWorker | None=None
        self.github_worker: GitHubIOWorker | None=None
        self.tree_worker: FilesystemTreeWorker | None=None
        self._tree_request: tuple[str,SafeFiles,frozenset[str]] | None=None
        self._pending_github: set[tuple[Any,...]]=set()
        self._pending_saves: dict[str,Path]={}; self._pending_opens: set[str]=set()
        self._open_serial=0
        self._closing=False; self._shutting_down=False
        self._shutdown_error: MDBMError | None=None
        self._shutdown_io_failures: list[str]=[]
        self._session_queued_signature: str | None=None
        self._recovery_queued_signature: str | None=None
        self._session_serial=0; self._recovery_serial=0
        self.search_worker: DocumentSearchWorker | None=None
        self._document_search: tuple[Any,...] | None=None
        self._pending_fragment: tuple[Any,...] | None=None
        self.notice='Ready · Ctrl+P for commands'; self.notice_error=False
        self.clipboard=''; self.search_term=''; self.search_replacement=''; self.vim_mode='normal' if self.config.get('input','profile')=='vim' else 'insert'
        self.path_paste_armed=False  # Single-use explicit override for Edit insertion.
        self.last_click: tuple[float,int,int,str,int]=(0,-1,-1,'',0)
        self.hover_due: tuple[str,int,float,Callable[[],bool] | None] | None=None
        self.hover_close_due: tuple[str,float,tuple[str,...],Callable[[],bool] | None] | None=None
        self.ribbon_active=False; self.ribbon_index=0; self.ribbon_regions: list[tuple[str,Rect]]=[]
        self.tree_cache: list[tuple[Path | PurePosixPath,int,bool,bool]] | None=None
        self.resize_commits=0; self.action_log: collections.deque[str]=collections.deque(maxlen=256)
        self.exit_requested=False; self.clean_exit=False
        self.terminal_focused=True; self.clock=0.; self.last_tick=time.monotonic()
        self.cue='startup'; self.cue_time=0.; self.session_seed=int.from_bytes(os.urandom(4),'little')
        self.last_canvas: Canvas | None=None; self.last_damage=0; self.frame_ms: collections.deque[float]=collections.deque(maxlen=512)
        self._decorative_motion=DecorativeMotionGate()
        self.screen_cursor=Point(x=0,y=0); self.show_cursor=False
        self._dirty_known=self.doc.dirty; self._last_recovery_time=0.; self._last_session_time=0.
        self._session_signature=''; self._recovery_signature=''
        self._startup_recovery_pending=False
        self._startup_recovery_active: Path | None=None
        self._startup_recovery_cancel: Any=None
        self._startup_recovery_fence: tuple[Any,...] | None=None
        self._recovery_reads: dict[str,tuple[Overlay,StateStore | None,SafeFiles,Any]]={}
        self._startup_documents_plan=startup_documents
        self._startup_documents_filter_active=active is not None
        self._startup_documents_cancel: Any=None
        self._startup_documents_fence: tuple[Any,...] | None=None
        self._startup_session_unreadable=unreadable_session
        self._startup_session_context=(self._session_document_context()
                                       if startup_documents is not None or unreadable_session else None)
        self._startup_session_record=saved if startup_documents is not None and saved else None
        self._startup_session_preferences: dict[str,Any] | None=None
        self.script_runner: ScriptRunner | None=None; self.script_task: asyncio.Task | None=None
        self._register_commands()
        if startup_documents is not None:
            self._startup_session_preferences=self._session_preferences(self.session_data())
            self._startup_documents_fence=self._startup_recovery_context()
            self.notice='Preparing saved documents… · You can start new work while they load.'
        elif unreadable_session:
            self.notice='Saved session unavailable · open or create a document to start a new session.'
            self.diagnostics.append('Previous session retained: it could not be read or its format is unsupported. '
                                    'New document or workspace work can replace it.')
        if restore and self.store and self.config.get('session','restore'):
            if defer_recovery or startup_documents is not None:
                # Interactive startup paints the workspace before potentially
                # scanning many retained archives. Headless callers keep the
                # deterministic synchronous constructor contract.
                self._startup_recovery_pending=True; self._startup_recovery_active=active
            else: self._offer_recovery(active)

    def _restore_layout(self, saved: Mapping[str,Any]) -> None:
        values=saved.get('layout')
        if isinstance(values,dict):
            candidate=dataclasses.asdict(self.layout)
            for key,default in candidate.items():
                value=values.get(key,default)
                if key in ('left_tile','focus'):
                    try: value=Tile(value)
                    except (ValueError,TypeError): continue
                    if key=='left_tile' and value not in (Tile.FILESYSTEM,Tile.CONTENTS): continue
                elif type(default) is bool:
                    if type(value) is not bool: continue
                elif type(default) is float:
                    if type(value) not in (int,float) or not math.isfinite(value) or not .1<=value<=.9: continue
                candidate[key]=value
            self.layout=reduce_layout(LayoutState(**candidate),'noop')
        workspaces=saved.get('workspace_presets',{})
        if isinstance(workspaces,dict) and len(workspaces)<=8:
            for name,record in workspaces.items():
                if not self._valid_workspace_name(name): continue
                try: self.custom_workspaces[name]=self._validated_workspace(record)
                except MDBMError: continue
        memories=saved.get('memories',{})
        if isinstance(memories,dict):
            for tile in Tile:
                record=memories.get(tile.value,{})
                if not isinstance(record,dict): continue
                memory=self.memories[tile]
                for key in ('scroll','scroll_x','row'):
                    value=record.get(key,0)
                    if type(value) is int and 0<=value<=10000000: setattr(memory,key,value)
                if isinstance(record.get('filter'),str) and len(record['filter'])<=1024: memory.filter=record['filter']
                expanded=record.get('expanded',[])
                if isinstance(expanded,list) and len(expanded)<=4096:
                    memory.expanded={v for v in expanded if isinstance(v,str) and len(v)<=4096 and not Path(v).is_absolute() and '..' not in Path(v).parts}
                    memory.expanded.add('.')
        collapsed=saved.get('contents_collapsed',[])
        if isinstance(collapsed,list) and len(collapsed)<=4096:
            self.contents_collapsed={v for v in collapsed if isinstance(v,str) and len(v)<=256}

    @staticmethod
    def _path_key(path: Path) -> str:
        return os.path.normcase(os.path.abspath(str(path)))

    def _state_by_id(self, document_id: str | None) -> OpenDocumentState | None:
        if not document_id: return None
        return next((state for state in self.documents if state.id==document_id),None)

    def _state_by_path(self, path: Path) -> OpenDocumentState | None:
        key=self._path_key(path)
        return next((state for state in self.documents
                     if state.doc.path is not None and self._path_key(state.doc.path)==key),None)

    def _active_state(self) -> OpenDocumentState:
        state=self._state_by_id(self.active_document_id)
        if state is None: raise MDBMError('No active document.')
        return state

    def _make_document_state(self, doc: DocumentModel, document_id: str | None = None,
                             record: Mapping[str,Any] | None = None) -> OpenDocumentState:
        doc.max_chars=self.files.max_bytes; doc.max_bytes=self.files.max_bytes
        ident=document_id if isinstance(document_id,str) and re.fullmatch(r'[0-9a-f]{32}',document_id) else uuid.uuid4().hex
        state=OpenDocumentState(ident,doc)
        if record is not None:
            self._restore_document_state_record(state,record)
            state.placeholder=record.get('placeholder') is True and doc.path is None and not doc.text
        return state

    def _restore_document_state_record(self, state: OpenDocumentState, record: Mapping[str,Any]) -> None:
        memories=record.get('memories',{})
        if isinstance(memories,dict):
            for tile in (Tile.EDIT,Tile.VIEW,Tile.CONTENTS):
                item=memories.get(tile.value,{})
                if not isinstance(item,dict): continue
                memory=state.memories[tile]
                for key in ('scroll','scroll_x','row'):
                    value=item.get(key,0)
                    if type(value) is int and 0<=value<=10000000: setattr(memory,key,value)
                if isinstance(item.get('filter'),str) and len(item['filter'])<=1024:
                    memory.filter=item['filter']
        collapsed=record.get('contents_collapsed',[])
        if isinstance(collapsed,list) and len(collapsed)<=4096:
            state.contents_collapsed={v for v in collapsed if isinstance(v,str) and len(v)<=256}

    @staticmethod
    def _prepare_session_documents(saved: Mapping[str,Any], files: SafeFiles, github: GitHubClient,
                                   cancelled: Callable[[],bool] | None = None
                                   ) -> tuple[list[tuple[str,DocumentModel,Mapping[str,Any],GitHubLocation | None]],str | None,list[str]]:
        """Prepare saved buffers using captured sources, without touching live UI state."""
        records=saved.get('documents',[])
        plans=[]; diagnostics=[]
        if not isinstance(records,list) or len(records)>MAX_OPEN_DOCUMENTS:
            return plans,None,['Saved session document list is invalid; previous session retained.']
        used_ids:set[str]=set(); used_paths:set[str]=set()
        for record in records:
            if cancelled is not None and cancelled(): raise CancelledWork()
            if not isinstance(record,dict): continue
            g_H: GitHubLocation | None = None
            ident=record.get('id')
            if not isinstance(ident,str) or not re.fullmatch(r'[0-9a-f]{32}',ident) or ident in used_ids:
                ident=uuid.uuid4().hex
            path=record.get('path')
            try:
                if path is None and ('github_location' in record and record['github_location'] is not None
                                     or isinstance(record.get('github'),str)):
                    location=record.get('github_location')
                    if location is not None:
                        if not isinstance(location,dict) or set(location)!={'owner','repo','ref','path','directory'}:
                            raise GitHubError('Invalid saved GitHub location.')
                        g_H=GitHubLocation(**location)
                    else: g_H=parse_github_url(record['github'])
                    if g_H is None or not g_H.ref: continue
                    if g_H.directory:
                        listing=github.cached_directory_info(g_H,g_H.path)
                        source=directory_markdown(g_H,listing[0],files.max_bytes,
                            api_limit_reached=listing[1]) if listing is not None else None
                    else: source=github.cached_document(g_H)
                    doc=DocumentModel(source if source is not None else
                                      '# GitHub document not cached\n\nPress F5 to fetch this read-only document.\n',
                                      cancelled=cancelled)
                    doc.readonly=True
                elif path is None:
                    doc=DocumentModel(cancelled=cancelled)
                elif isinstance(path,str) and len(path)<=4096:
                    target=files.resolve(path)
                    key=Workspace._path_key(target)
                    if key in used_paths: continue
                    used_paths.add(key)
                    if target.exists():
                        loaded=files.load(target) if cancelled is None else files.load(target,cancelled=cancelled)
                        doc=DocumentModel.loaded(loaded,cancelled=cancelled)
                    else: doc=DocumentModel('',target,cancelled=cancelled)
                else: continue
            except (OSError,PathError,ConflictError,GitHubError) as exc:
                diagnostics.append('Session document not opened: '+display_text(exc)); continue
            for key in ('cursor','anchor'):
                value=record.get(key)
                if type(value) is int: setattr(doc,key,max(0,min(len(doc.text),value)))
            plans.append((ident,doc,record,g_H)); used_ids.add(ident)
        active=saved.get('active_document')
        active=active if isinstance(active,str) and active in used_ids else (plans[0][0] if plans else None)
        return plans,active,diagnostics

    def _install_session_documents(self, prepared: tuple[Any,...]) -> str | None:
        plans,active,diagnostics=prepared
        self.diagnostics.extend(diagnostics)
        for ident,doc,record,github in plans:
            state=self._make_document_state(doc,ident,record); state.github=github
            self.documents.append(state)
        return active

    def _restore_session_documents(self, saved: Mapping[str,Any]) -> str | None:
        return self._install_session_documents(self._prepare_session_documents(saved,self.files,self.github))

    def _session_document_context(self) -> tuple[Any,...]:
        return (self.store,self.files,self.active_document_id,
                tuple((state.id,state.doc,state.doc.generation,state.doc.path,state.github)
                      for state in self.documents))

    def _session_publication_allowed(self) -> bool:
        # An unedited startup placeholder is not a replacement for the saved
        # tab set if loading was cancelled, failed or interrupted by Quit.
        if self._startup_session_context is None: return True
        if self._startup_session_context==self._session_document_context(): return False
        self._startup_session_context=None; self._startup_session_unreadable=False
        return True

    @staticmethod
    def _session_preferences(record: Mapping[str,Any]) -> dict[str,Any]:
        return {key:record[key] for key in ('theme','appearance_preferences','layout','workspace_presets')}

    def _session_write_data(self) -> dict[str,Any] | None:
        record=self.session_data()
        if self._session_publication_allowed(): return record
        # Preferences cannot be merged safely into unreadable/future bytes.
        # Keep them live until actual new document work creates a session.
        if self._startup_session_unreadable: return None
        preferences=self._session_preferences(record)
        if preferences==self._startup_session_preferences: return None
        # Committed UI preferences still persist when their dialog cancels a
        # startup read. Retain the earlier tab/root metadata instead of writing
        # the untouched temporary page as the user's new document session.
        retained=dict(self._startup_session_record or record)
        retained.update(preferences)
        return retained

    def _cancel_obsolete_startup_documents(self) -> None:
        if self._startup_documents_cancel is not None and (
                self._closing or self._shutting_down or
                self._startup_documents_fence!=self._startup_recovery_context()):
            self._startup_documents_cancel.set()

    def _start_startup_documents(self) -> None:
        plan=self._startup_documents_plan
        if plan is None or self._startup_documents_cancel is not None: return
        if (self._closing or self._shutting_down or
                self._startup_documents_fence!=self._startup_recovery_context()):
            self._startup_documents_plan=None; self._startup_documents_fence=None
            self._startup_recovery_pending=False
            return
        import threading
        cancelled=threading.Event(); self._startup_documents_cancel=cancelled
        fence=self._startup_documents_fence; files=self.files; github=self.github
        def work() -> tuple[Any,...]:
            if cancelled.is_set(): raise CancelledWork()
            return self._prepare_session_documents(plan,files,github,cancelled.is_set)
        def done(prepared: tuple[Any,...] | None, error: Exception | None) -> None:
            current=(not cancelled.is_set() and not self._closing and not self._shutting_down
                     and fence==self._startup_recovery_context())
            self._startup_documents_plan=None; self._startup_documents_cancel=None
            self._startup_documents_fence=None
            if not current:
                self._startup_recovery_pending=False
                return
            if error:
                self.diagnostics.append('Startup documents unavailable: '+display_text(error))
                self.status('Saved documents could not be loaded; the previous session is retained.',True)
            else:
                assert prepared is not None
                if prepared[0]:
                    self.documents=[]
                    ident=self._install_session_documents(prepared)
                    target=self._state_by_id(ident) or self.documents[0]
                    self._bind_document_state(target)
                    self._startup_session_context=None
                    if self._startup_documents_filter_active: self._startup_recovery_active=target.doc.path
                    self.status(f'Opened {len(self.documents)} saved document(s).')
                else:
                    self.diagnostics.extend(prepared[2])
                    self.status('Saved documents are unavailable; the previous session is retained.',True)
            self._start_startup_recovery()
        if not self.submit_io('startup-documents',work,done):
            cancelled.set(); self._startup_documents_plan=None; self._startup_documents_cancel=None
            self._startup_documents_fence=None; self._startup_recovery_pending=False
            self.diagnostics.append('Startup documents could not be queued; previous session retained.')

    @staticmethod
    def _persisted_strings(values: Iterable[str], max_chars: int) -> list[str]:
        # These are disposable navigation keys, never document source. Keep
        # each document's own deterministic subset within the encoded budget,
        # and omit values the session/recovery reader could not restore.
        # Each JSON string needs at least its character count, two quotes and
        # one comma (with a net extra byte for array framing). This lower bound
        # lets long accumulated sets retain only a small sorted candidate
        # prefix instead of selecting/sorting 4096 keys that cannot all fit.
        candidates: list[str]=[]; minimum_bytes=1; excluded: str | None=None
        for value in values:
            if not isinstance(value,str) or len(value)>max_chars: continue
            if excluded is not None and value>=excluded: continue
            bisect.insort(candidates,value); minimum_bytes+=len(value)+3
            while candidates and (minimum_bytes>PERSISTED_NAVIGATION_BYTES or len(candidates)>4096):
                removed=candidates.pop(); minimum_bytes-=len(removed)+3
                # The first excluded key permanently blocks later keys, even
                # when a later key is shorter and would fit the unused bytes.
                excluded=removed
        kept=[]; remaining=PERSISTED_NAVIGATION_BYTES-2  # JSON array brackets.
        for value in candidates:
            size=len(json.dumps(value,ensure_ascii=True))+int(bool(kept))
            if size>remaining: break
            kept.append(value); remaining-=size
        return kept

    @classmethod
    def _navigation_record(cls, memories: Mapping[Tile,TileMemory], collapsed: Iterable[str],
                           *, expanded: bool = False) -> dict[str,Any]:
        records={}
        for tile,memory in memories.items():
            value=memory.filter[:1024]
            if len(json.dumps(value,ensure_ascii=True))>PERSISTED_FILTER_BYTES:
                low,high=0,len(value)
                while low<high:
                    middle=(low+high+1)//2
                    if len(json.dumps(value[:middle],ensure_ascii=True))<=PERSISTED_FILTER_BYTES: low=middle
                    else: high=middle-1
                value=value[:low]
            record={'scroll':memory.scroll,'scroll_x':memory.scroll_x,'row':memory.row,'filter':value}
            if expanded: record['expanded']=cls._persisted_strings(memory.expanded,4096)
            records[tile.value]=record
        return {'memories':records,'contents_collapsed':cls._persisted_strings(collapsed,256)}

    def _document_session_record(self, state: OpenDocumentState) -> dict[str,Any]:
        return {'id':state.id,'path':str(state.doc.path) if state.doc.path else None,
                'placeholder':state.placeholder and state.doc.generation==0 and state.doc.path is None,
                'github':state.github.url if state.github else None,
                'github_location':{key:getattr(state.github,key) for key in
                                   ('owner','repo','ref','path','directory')} if state.github else None,
                'cursor':state.doc.cursor,'anchor':state.doc.anchor,
                **self._navigation_record(state.memories,state.contents_collapsed)}

    def session_data(self) -> dict[str,Any]:
        self._sync_active_state()
        active=self._active_state()
        return {'schema':'mdbm-session/2.0','root':str(self.files.root),
                'active_document':active.id,
                'documents':[self._document_session_record(state) for state in self.documents[:MAX_OPEN_DOCUMENTS]],
                # Legacy breadcrumbs are retained for diagnostics and downgrade inspection.
                'active_file':str(active.doc.path) if active.doc.path else None,
                'cursor':active.doc.cursor,'anchor':active.doc.anchor,
                'theme':self._committed_theme_id,
                'appearance_preferences':copy.deepcopy(self._appearance_preview or self._appearance_preferences()),
                'layout':self._layout_record(self._persistent_layout()),
                'workspace_presets':{name:self._layout_record(layout) for name,layout in self.custom_workspaces.items()},
                **self._navigation_record(self.memories,self.contents_collapsed,expanded=True)}

    def persist_session(self) -> None:
        if self._closing and not self._shutting_down: return
        if not self.store or not self.store.owns_lock: return
        record=self._session_write_data()
        if record is None: return
        signature=json.dumps(record,sort_keys=True)
        if signature==self._session_queued_signature: return
        store=self.store; self._session_serial+=1; serial=self._session_serial
        def done(value: Any, error: Exception | None) -> None:
            if error:
                if serial==self._session_serial: self._session_queued_signature=None
                raise error
            self._session_signature=signature
        self._session_queued_signature=signature
        if not self.submit_io('session',lambda:store.write('session.json',record),done,replace_pending=True):
            self._session_queued_signature=None

    def _recovery_document_record(self, state: OpenDocumentState) -> dict[str,Any]:
        doc=state.doc
        return {'document_id':state.id,'path':str(doc.path) if doc.path else None,
                'text':doc.text,'digest':doc.digest,'baseline':doc._baseline,
                'fingerprint':dataclasses.asdict(doc.fingerprint) if doc.fingerprint else None,
                'cursor':doc.cursor,'anchor':doc.anchor,'newline':doc.newline,'bom':doc.bom,
                **self._navigation_record(state.memories,state.contents_collapsed)}

    def recovery_data(self) -> dict[str,Any] | None:
        self._sync_active_state()
        dirty=[state for state in self.documents if state.doc.dirty]
        if not dirty: return None
        return {'schema':'mdbm-recovery/2.0','root':str(self.files.root),
                'active_document':self.active_document_id,
                'documents':[self._recovery_document_record(state) for state in dirty],
                'timestamp':time.time()}

    def persist_recovery(self, after: Callable[[],None] | None = None) -> None:
        if self._closing and not self._shutting_down: return
        if not self.store:
            if after: after()
            return
        record=self.recovery_data()
        # Text is immutable and already has a generation-cached digest. Do not
        # serialize every source buffer on the event loop to detect changes.
        metadata={k:v for k,v in record.items() if k not in ('timestamp','documents')} if record else None
        if metadata is not None:
            metadata['documents']=[{k:v for k,v in item.items() if k!='text'} for item in record['documents']]
        signature=json.dumps(metadata,sort_keys=True) if metadata is not None else ''
        if after is None and signature==self._recovery_queued_signature: return
        store=self.store; self._recovery_serial+=1; serial=self._recovery_serial
        def work() -> None:
            if record is None: store.clear_recovery()
            else: store.write(store.recovery_name,record)
        def done(value: Any, error: Exception | None) -> None:
            if error:
                if serial==self._recovery_serial: self._recovery_queued_signature=None
                raise error
            self._recovery_signature=signature
            if after and not self._shutting_down and not self._closing: after()
        self._recovery_queued_signature=signature
        key='recovery' if after is None else 'recovery-transaction-'+str(serial)
        if not self.submit_io(key,work,done,replace_pending=after is None):
            self._recovery_queued_signature=None

    def _finish_persistence(self) -> None:
        """Attempt each final write and release ownership after the disk drain."""
        self._shutdown_error=None
        store=self.store
        # Accepted source Saves may fail after the terminal has already gone.
        # A successful recovery flush retains their text, but cannot turn an
        # unfulfilled Save into a successful shutdown or hide its destination.
        failures=list(self._shutdown_io_failures)
        if store is not None:
            try:
                if not self.clean_exit:
                    try:
                        if not store.enabled and any(state.doc.dirty for state in self.documents):
                            raise MDBMError('persistence is unavailable; latest unsaved text was not retained')
                        self.persist_recovery()
                    except Exception as exc: failures.append('recovery: '+display_text(exc))
                # One failed component must not prevent the other useful state
                # from being retained. A completed explicit Discard stays final.
                try: self.persist_session()
                except Exception as exc: failures.append('session: '+display_text(exc))
            finally:
                try: store.close()
                except Exception as exc: failures.append('ownership release: '+display_text(exc))
        if failures:
            self._shutdown_error=MDBMError('Shutdown persistence failed: '+'; '.join(failures))
            self.diagnostics.append(str(self._shutdown_error))

    def _recovery_io(self, work: Callable[[],Any], done: Callable[[Any],None],
                     owner: Overlay | None = None, *, cancelled: Any = None) -> None:
        """Serialize inventory work with persistence when the UI worker exists."""
        def complete(value: Any, error: BaseException | None) -> None:
            if cancelled is not None and owner is not None:
                self._cancel_obsolete_recovery_reads()
                self._recovery_reads.pop(owner.tag,None)
                if cancelled.is_set():
                    if owner in self.overlays:
                        self.overlays.remove(owner); self.invalidate()
                    return
            if getattr(self,'_closing',False) or getattr(self,'_shutting_down',False):
                if error is not None: self.diagnostics.append('Recovery operation failed: '+display_text(error))
                return
            if owner is not None and (not self.overlays or self.overlays[-1] is not owner):
                # A cancelled read or a newer dialog owns the user's attention.
                # Never reopen a prompt or replace a buffer from that old intent.
                if owner in self.overlays:
                    self.overlays.remove(owner); self.invalidate()
                return
            if error is not None:
                if owner is not None: self.close_overlay(False)
                self.info('Recovery operation failed',display_text(error)); return
            try: done(value)
            except (MDBMError,OSError,UnicodeError,ValueError) as exc:
                if owner is not None and self.overlays and self.overlays[-1] is owner:
                    self.close_overlay(False)
                self.info('Recovery rejected',display_text(exc))
        if hasattr(self,'submit_io'):
            accepted=self.submit_io('recovery-action-'+uuid.uuid4().hex,work,complete)
            if accepted is False:
                if cancelled is not None and owner is not None:
                    cancelled.set(); self._recovery_reads.pop(owner.tag,None)
                if owner is not None and self.overlays and self.overlays[-1] is owner:
                    self.close_overlay(False)
        else:
            try: value=work()
            except (MDBMError,OSError,UnicodeError,ValueError) as exc: complete(None,exc)
            else: complete(value,None)

    def _recovery_read(self, read: Callable[[Callable[[],bool]],Any],
                       done: Callable[[Any],None], owner: Overlay) -> None:
        """Cancel obsolete reads without interrupting accepted archive writes."""
        import threading
        cancelled=threading.Event(); previous_cancel=owner.cancel
        self._recovery_reads[owner.tag]=(owner,self.store,self.files,cancelled)
        def cancel() -> None:
            cancelled.set()
            if previous_cancel is not None: previous_cancel()
        owner.cancel=cancel
        def work() -> Any:
            if cancelled.is_set(): raise CancelledWork()
            return read(cancelled.is_set)
        self._recovery_io(work,done,owner,cancelled=cancelled)

    def _cancel_obsolete_recovery_reads(self) -> None:
        for owner,store,files,cancelled in tuple(self._recovery_reads.values()):
            if (self._closing or self._shutting_down or self.store is not store or self.files is not files
                    or not self.overlays or self.overlays[-1] is not owner):
                cancelled.set()

    @staticmethod
    def _recovery_records(record: Mapping[str,Any]) -> list[dict[str,Any]]:
        if record.get('schema')=='mdbm-recovery/1.0': return [dict(record)]
        docs=record.get('documents')
        return docs if isinstance(docs,list) else []

    @staticmethod
    def _recovery_matches_root(value: Any, root: Path) -> bool:
        # Canonical roots retain their exact spelling on case-sensitive hosts.
        # Windows case/separator aliases name the same native root and must
        # not turn an otherwise valid archive into an unrestorable workspace.
        # Do not resolve archived paths or perform startup filesystem reads.
        return (isinstance(value,str) and os.path.isabs(value)
                and os.path.normcase(value)==os.path.normcase(str(root)))

    @staticmethod
    def _recovery_matches_path(item: Mapping[str,Any], root: Path, active: Path | None) -> bool:
        if active is None: return True
        path=item.get('path')
        if not isinstance(path,str) or not path: return False
        # Legacy and public storage callers may retain relative spellings.
        # Match the same lexical/native-case identity as document targeting,
        # without filesystem reads or changing versioned archive metadata.
        return Workspace._path_key(root/path)==Workspace._path_key(root/active)

    @staticmethod
    def _find_recovery(store: StateStore, root: Path, maximum: int, active: Path | None,
                       cancelled: Callable[[],bool] | None = None
                       ) -> tuple[tuple[str,dict[str,Any],bool] | None,list[str]]:
        """Find a startup candidate using captured filesystem policy only."""
        before: tuple[int,str] | None = None
        diagnostics: list[str]=[]; omitted=0
        while True:
            if cancelled is not None and cancelled(): raise CancelledWork()
            page=store.recovery_inventory(before=before,cancelled=cancelled)
            for item in page['entries']:
                if cancelled is not None and cancelled(): raise CancelledWork()
                try: record=store.recovery_metadata(item['name'],maximum,cancelled=cancelled)
                except (MDBMError,OSError,UnicodeError,ValueError) as exc:
                    if len(diagnostics)<32: diagnostics.append('Recovery inventory: '+display_text(exc))
                    else: omitted+=1
                    continue
                if not Workspace._recovery_matches_root(record.get('root'),root): continue
                docs=Workspace._recovery_records(record)
                if not docs or not any(Workspace._recovery_matches_path(doc,root,active) for doc in docs): continue
                mutable=store.can_modify_recovery(item['name'],record) and item['name']!=store.recovery_name
                if omitted: diagnostics.append(f'Recovery inventory: {omitted} additional unreadable archives retained.')
                return (item['name'],record,mutable),diagnostics
            if not page['entries']:
                if omitted: diagnostics.append(f'Recovery inventory: {omitted} additional unreadable archives retained.')
                return None,diagnostics
            # Move beneath the last observed (mtime, name) pair instead of
            # advancing a live offset: concurrent cleanup of a newer archive
            # must not hide the next saved candidate.
            last=page['entries'][-1]
            before=(last['mtime_ns'],last['name'])

    def _offer_recovery(self, active: Path | None) -> None:
        assert self.store is not None
        match,diagnostics=self._find_recovery(self.store,self.files.root,self.files.max_bytes,active)
        self.diagnostics.extend(diagnostics)
        if match:
            name,record,mutable=match
            self._present_recovery(name,record,active,mutable=mutable)

    def _startup_recovery_context(self) -> tuple[Any,...]:
        # No hashing, parsing or filesystem reads on the controller. Object
        # identity and edit generations fence replacement/edits; modal tags,
        # navigation and commands fence newer user intent while scanning.
        return (self.store,self.files,self.active_document_id,self._open_serial,self.layout,
                tuple((state.id,state.doc,state.doc.generation,state.doc.cursor,state.doc.anchor)
                      for state in self.documents),
                tuple(overlay.tag for overlay in self.overlays),tuple(self.action_log))

    def _cancel_obsolete_startup_recovery(self) -> None:
        if self._startup_recovery_cancel is None: return
        if (self._closing or self._shutting_down or
                self._startup_recovery_fence!=self._startup_recovery_context()):
            self._startup_recovery_cancel.set()

    def _start_startup_recovery(self) -> None:
        if self._startup_documents_plan is not None or self._startup_documents_cancel is not None: return
        if not self._startup_recovery_pending or self.store is None: return
        self._startup_recovery_pending=False
        if self._closing or self._shutting_down: return
        import threading
        cancelled=threading.Event()
        self._startup_recovery_cancel=cancelled
        fence=self._startup_recovery_context(); self._startup_recovery_fence=fence
        store=self.store; root=self.files.root; maximum=self.files.max_bytes
        active=self._startup_recovery_active
        def work() -> tuple[tuple[str,dict[str,Any],bool] | None,list[str]]:
            return self._find_recovery(store,root,maximum,active,cancelled.is_set)
        def done(result: Any, error: Exception | None) -> None:
            current=(not cancelled.is_set() and not self._closing and not self._shutting_down
                     and fence==self._startup_recovery_context())
            self._startup_recovery_cancel=None; self._startup_recovery_fence=None
            if not current: return
            if error:
                self.diagnostics.append('Startup recovery discovery failed: '+display_text(error))
                self.status('Recovery discovery unavailable · File → Recovery inventory can retry.',True)
                return
            match,diagnostics=result; self.diagnostics.extend(diagnostics)
            if match:
                name,record,mutable=match
                self._present_recovery(name,record,active,mutable=mutable)
        if not self.submit_io('startup-recovery',work,done):
            cancelled.set(); self._startup_recovery_cancel=None; self._startup_recovery_fence=None
            self.diagnostics.append('Startup recovery discovery deferred; use File → Recovery inventory.')

    def _present_recovery(self, name: str, record: Mapping[str,Any], active: Path | None = None,
                          inventory: bool = False, *, mutable: bool | None = None) -> None:
        assert self.store is not None
        docs=self._recovery_records(record)
        count=sum(self._recovery_matches_path(item,self.files.root,active) for item in docs)
        remaining_count=len(docs)-count
        same_root=self._recovery_matches_root(record.get('root'),self.files.root)
        if mutable is None:
            mutable=name!=self.store.recovery_name and self.store.can_modify_recovery(name,record)
        message=f'Recover unsaved text for {count} document(s)? Source files will not be overwritten.'
        if remaining_count: message+=f' {remaining_count} other document(s) remain saved for later.'
        if inventory:
            message+='\nWorkspace: '+display_text(record.get('root','unknown'))
            message+='\n'+', '.join(display_text(item.get('path') or 'Untitled') for item in docs[:4])
            if len(docs)>4: message+=f' and {len(docs)-4} more'
        if not mutable: message+='\nThis snapshot is retained while its instance is active or another instance owns session state.'
        actions=[]
        if same_root: actions.append(('Restore',lambda:self._restore_recovery_snapshot(name,record,active)))
        if mutable:
            actions.append(('Discard selected' if remaining_count else 'Discard snapshot',
                            lambda:self._discard_recovery_snapshot(name,record,active,inventory)))
        if not same_root: message+='\nChange workspace root to restore these documents.'
        actions.append(('Back' if inventory else 'Later',lambda:self.show_recovery_inventory() if inventory else None))
        self.confirm('Recovery snapshot' if inventory else 'Unsaved recovery found',message,actions,default=len(actions)-1)

    def _restore_recovery_snapshot(self, name: str, metadata: Mapping[str,Any], active: Path | None) -> None:
        assert self.store is not None
        if getattr(self,'_pending_saves',None):
            self.status('Wait for file saves to finish before restoring recovery.',True); return
        store=self.store; files=self.files
        loading=Overlay('picker','Loading recovery snapshot',message='Esc cancels restoration; the saved snapshot is retained.',
                        items=[MenuItem('Reading and checking saved text…',enabled=False)])
        self.push_overlay(loading)
        def prepare(cancelled: Callable[[],bool]) -> tuple[dict[str,Any],tuple[DocumentModel,...],bool]:
            record=store.read_recovery(name,files.max_bytes,expected_metadata=metadata,cancelled=cancelled)
            if not self._recovery_matches_root(record.get('root'),files.root):
                raise MDBMError('Recovery belongs to a different workspace.')
            records=self._recovery_records(record)
            if not records or len(records)>MAX_OPEN_DOCUMENTS: raise MDBMError('Recovery document set is invalid.')
            models=[]
            for item in records:
                if cancelled(): raise CancelledWork()
                models.append(self._document_from_recovery(item,files))
            if cancelled(): raise CancelledWork()
            mutable=name!=store.recovery_name and store.can_modify_recovery(name,metadata)
            return record,tuple(models),mutable
        def restored(prepared: tuple[dict[str,Any],tuple[DocumentModel,...],bool]) -> None:
            if getattr(self,'_closing',False) or getattr(self,'_shutting_down',False): return
            self.close_overlay(False)
            if self.store is not store or self.files is not files:
                self.status('Recovery cancelled: workspace changed.'); return
            if getattr(self,'_pending_saves',None):
                self.status('Recovery paused: a file save is in progress. The snapshot is retained.',True); return
            record,models,mutable=prepared
            if record.get('schema')=='mdbm-recovery/1.0': self.restore_recovery(record,_prepared=models[0])
            else: self.restore_recovery_bundle(record,active,_prepared=models)
            remaining=[item for item in self._recovery_records(record)
                       if not self._recovery_matches_path(item,files.root,active)]
            def consumed() -> None:
                if getattr(self,'_closing',False) or getattr(self,'_shutting_down',False): return
                if mutable and self.store is store and self.files is files:
                    self._recovery_io(lambda:store.discard_recovery(name,expected_metadata=metadata),lambda value:None)
            def publish(value: Any = None) -> None:
                if getattr(self,'_closing',False) or getattr(self,'_shutting_down',False): return
                # Archive consumption must follow the successful durable write,
                # including when persistence is asynchronous.
                self.persist_recovery(after=consumed)
            if remaining and mutable:
                remainder=dict(record,documents=remaining)
                self._recovery_io(lambda:store.write('recovery-'+uuid.uuid4().hex+'.json',remainder),publish)
            else: publish()
        self.status('Loading recovery snapshot…')
        self._recovery_read(prepare,restored,loading)

    def _discard_recovery_snapshot(self, name: str, metadata: Mapping[str,Any], active: Path | None,
                                   inventory: bool = False) -> None:
        assert self.store is not None
        store=self.store; maximum=self.files.max_bytes; root=self.files.root
        remaining=[item for item in self._recovery_records(metadata)
                   if not self._recovery_matches_path(item,root,active)]
        # Metadata-only legacy records omit text, so selective migration must
        # hydrate the old format before rewriting its preserved siblings.
        def discard() -> None:
            remainder=None
            if remaining:
                if metadata.get('schema')=='mdbm-recovery/3.0': remainder=dict(metadata,documents=remaining)
                else:
                    full=store.read_recovery(name,maximum)
                    remainder=dict(full,documents=[item for item in self._recovery_records(full)
                                   if not self._recovery_matches_path(item,root,active)])
            store.discard_recovery(name,remainder,expected_metadata=metadata)
        notice='Recovery selection discarded; source files were not changed.'
        if inventory: self._recovery_inventory_write(discard,lambda value:notice)
        else: self._recovery_io(discard,lambda value:self.status(notice))

    def _recovery_completion_context(self) -> tuple[Any,...]:
        # A command is added to action_log after its callback returns, so that
        # log cannot fence a continuation captured *inside* the same command.
        # Use the actual document, navigation and modal context instead.
        return (self.store,self.files,self.active_document_id,self._open_serial,self.layout,
                tuple((state.id,state.doc,state.doc.generation,state.doc.cursor,state.doc.anchor)
                      for state in self.documents),
                tuple((tile,memory.scroll,memory.scroll_x,memory.row,memory.filter,
                       frozenset(memory.expanded)) for tile,memory in self.memories.items()),
                tuple((overlay.tag,overlay.index,overlay.scroll,overlay.editor,
                       overlay.editor.generation if overlay.editor else None)
                      for overlay in self.overlays))

    def _recovery_inventory_write(self, work: Callable[[],Any],
                                  notice: Callable[[Any],str]) -> None:
        context=self._recovery_completion_context()
        def done(value: Any) -> None:
            self.status(notice(value))
            if context==self._recovery_completion_context(): self.show_recovery_inventory()
        # Explicit writes are never cancelled by a later modal action. Only
        # their automatic return to the inventory belongs to the old context.
        self._recovery_io(work,done)

    def show_recovery_inventory(self, offset: int = 0,
                                cursors: tuple[tuple[int,str], ...] = ()) -> None:
        if not self.store:
            self.info('Recovery inventory','Persistence is disabled for this workspace.'); return
        while self.overlays: self.close_overlay()
        overlay=Overlay('picker','Recovery inventory',message='Loading saved snapshots…',
                        items=[MenuItem('Reading recovery metadata…',enabled=False)])
        self.push_overlay(overlay); store=self.store; maximum=self.files.max_bytes
        offset=max(0,int(offset))
        # Each menu page carries the last key of preceding pages. Direct
        # numeric offsets remain supported for compatibility, not concurrency.
        keyset=(offset==0 or (offset%RECOVERY_PAGE_SIZE==0 and
                            len(cursors)==offset//RECOVERY_PAGE_SIZE))
        before=cursors[-1] if cursors and keyset else None
        def read_page(cancelled: Callable[[],bool]) -> dict[str,Any]:
            if keyset:
                # A shrinking aggregate count cannot suppress older pages:
                # fetch one extra item as a continuation sentinel.
                page=store.recovery_inventory(0,RECOVERY_PAGE_SIZE+1,before=before,cancelled=cancelled)
                page['has_more']=len(page['entries'])>RECOVERY_PAGE_SIZE
                page['entries']=page['entries'][:RECOVERY_PAGE_SIZE]
                page['offset']=offset; page['limit']=RECOVERY_PAGE_SIZE
            else:
                page=store.recovery_inventory(offset,cancelled=cancelled)
                page['has_more']=page['offset']+page['limit']<page['total']
            for item in page['entries']:
                if cancelled(): raise CancelledWork()
                try: record=store.recovery_metadata(item['name'],maximum,cancelled=cancelled)
                except (MDBMError,OSError,UnicodeError,ValueError) as exc:
                    item['error']=display_text(exc)
                    continue
                item['record']=record
                # Lease reads and PID checks belong to the disk worker, not
                # the overlay's event-loop completion handler.
                try: item['live']=store.snapshot_live(record)
                except (MDBMError,OSError,UnicodeError,ValueError) as exc:
                    # Never label an unverified owner as safely retired.
                    item['live']=None
                    item['error']=display_text(exc)
            return page
        def display(page: dict[str,Any]) -> None:
            if overlay not in self.overlays: return
            items=[]
            for item in page['entries']:
                date=time.strftime('%Y-%m-%d %H:%M',time.localtime(item['mtime_ns']/1e9))
                record=item.get('record')
                if record is None: label=date+'  Unreadable snapshot · '+item['name']
                else:
                    docs=self._recovery_records(record)
                    if record.get('schema')=='mdbm-recovery/3.0':
                        source=sum(doc.get('bytes',0) for doc in docs if type(doc.get('bytes')) is int)
                        size_label=('<0.1' if 0<source<51.2 else f'{source/1024:.1f}')+' KiB text'
                    else:
                        # Legacy inventory skips text; encoded archive size is
                        # known, while decoded source size is intentionally not.
                        size_label=f'{item["size"]/1024:.1f} KiB JSON'
                    state=('unknown' if item['live'] is None else
                           'active' if item['live'] else 'saved')
                    label=f'{date}  {len(docs)} doc(s) · {size_label} · {state} · '+display_text(record.get('root','unknown'))
                items.append(MenuItem(label,'recovery.inspect',item['name']))
            if not items: items.append(MenuItem('No recovery snapshots',enabled=False))
            if page['offset']>0:
                previous=max(0,page['offset']-page['limit'])
                payload=(previous,cursors[:-1]) if keyset else previous
                items.append(MenuItem('Previous page','recovery.inventory',payload))
            if page['has_more'] and page['entries']:
                following=page['offset']+page['limit']
                last_entry=page['entries'][-1]
                anchor=(last_entry['mtime_ns'],last_entry['name'])
                payload=(following,(*cursors,anchor)) if keyset else following
                items.append(MenuItem('Next page','recovery.inventory',payload))
            items.append(MenuItem('Reclaim unreferenced recovery content','recovery.cleanup'))
            overlay.items=items
            first=page['offset']+1 if page['entries'] else 0
            last=page['offset']+len(page['entries'])
            if last>page['total']:
                # Concurrent deletion can invalidate ordinal labels, not the
                # anchored forward traversal itself.
                overlay.title=(f'Recovery inventory · page {page["offset"]//page["limit"]+1}'
                               f' · {len(page["entries"])} shown · {page["total"]} stored')
            else:
                overlay.title=f'Recovery inventory · {first}–{last} of {page["total"]}'
            overlay.message=f'{page["bytes"]/1048576:.1f} / {page.get("storage_limit",store.recovery_storage_limit)/1048576:.0f} MiB · Newest first · Enter inspects · Esc closes'
            self.invalidate()
        self._recovery_read(read_page,display,overlay)

    def inspect_recovery(self, name: str) -> None:
        if not self.store: return
        store=self.store; maximum=self.files.max_bytes
        loading=Overlay('picker','Inspecting recovery snapshot',message='Esc cancels inspection.',
                        items=[MenuItem('Reading saved document details…',enabled=False)])
        self.push_overlay(loading)
        def load(cancelled: Callable[[],bool]) -> tuple[dict[str,Any] | None,str,tuple[int,int,int,int,int] | None,bool]:
            record,error,revision=store.inspect_recovery_revision(name,maximum,cancelled=cancelled)
            if cancelled(): raise CancelledWork()
            mutable=record is not None and name!=store.recovery_name and store.can_modify_recovery(name,record)
            return record,error,revision,mutable
        def display(result: tuple[dict[str,Any] | None,str,tuple[int,int,int,int,int] | None,bool]) -> None:
            self.close_overlay(False)
            record,error,revision,mutable=result
            if record is not None: self._present_recovery(name,record,inventory=True,mutable=mutable)
            else:
                actions=[('Back',self.show_recovery_inventory)]
                if store.owns_lock and name!=store.recovery_name and revision is not None:
                    actions.insert(0,('Discard unreadable snapshot',lambda:self._recovery_inventory_write(
                        lambda:store.discard_recovery(name,allow_invalid=True,
                            expected_unreadable=revision),
                        lambda value:'Unreadable recovery snapshot discarded; source files were not changed.')))
                self.confirm('Unreadable recovery snapshot',display_text(name)+'\n'+error+
                             '\nDiscard permanently removes this recovery archive; source files are unchanged.',actions,default=len(actions)-1)
        self._recovery_read(load,display,loading)

    def cleanup_recovery(self) -> None:
        if not self.store: return
        store=self.store
        self._recovery_inventory_write(store.collect_recovery_garbage,
            lambda count:f'Reclaimed {count/1024:.0f} KiB of unreferenced recovery content.')

    def _document_from_recovery(self, record: Mapping[str,Any], files: SafeFiles | None = None) -> DocumentModel:
        files=files or self.files
        text=record.get('text')
        if not isinstance(text,str): raise MDBMError('Recovery source is invalid or over budget.')
        raw=text.encode('utf-8')
        if len(raw)>files.max_bytes:
            raise MDBMError('Recovery source is invalid or over budget.')
        if hashlib.sha256(raw).hexdigest()!=record.get('digest'):
            raise MDBMError('Recovery text failed its integrity check.')
        baseline=record.get('baseline')
        if not isinstance(baseline,str) or not re.fullmatch('[0-9a-f]{64}',baseline):
            raise MDBMError('Recovery baseline is invalid.')
        path=record.get('path')
        if path is not None and not isinstance(path,str): raise MDBMError('Recovery path is invalid.')
        doc=DocumentModel(text,files.resolve(path) if path else None)
        doc.max_chars=files.max_bytes; doc.max_bytes=files.max_bytes
        doc._baseline=baseline; doc.fingerprint=fingerprint_from_json(record.get('fingerprint'))
        doc.newline=record.get('newline','\n') if record.get('newline') in ('\n','\r\n','\r') else '\n'
        doc.bom=record.get('bom') is True
        for key in ('cursor','anchor'):
            value=record.get(key)
            if type(value) is int: setattr(doc,key,max(0,min(len(text),value)))
        return doc

    def restore_recovery(self, record: Mapping[str,Any], *, _prepared: DocumentModel | None = None) -> None:
        if (record.get('schema')!='mdbm-recovery/1.0' or
                not self._recovery_matches_root(record.get('root'),self.files.root)):
            raise MDBMError('Recovery belongs to a different workspace.')
        # Legacy inventory can be opened during a live session. Use the same
        # path/dirty/capacity preflight as a bundle instead of replacing whichever
        # buffer happens to be active.
        bundle={'schema':'mdbm-recovery/2.0','root':record.get('root'),
                'documents':[dict(record)],'active_document':record.get('document_id')}
        self.restore_recovery_bundle(bundle,_prepared=(_prepared,) if _prepared is not None else None)

    def restore_recovery_bundle(self, record: Mapping[str,Any], only_path: Path | None = None,
                                *, _prepared: Sequence[DocumentModel] | None = None) -> None:
        if (record.get('schema')!='mdbm-recovery/2.0' or
                not self._recovery_matches_root(record.get('root'),self.files.root)):
            raise MDBMError('Recovery belongs to a different workspace.')
        records=record.get('documents')
        if not isinstance(records,list) or not records or len(records)>MAX_OPEN_DOCUMENTS:
            raise MDBMError('Recovery document set is invalid.')
        if _prepared is not None and (len(_prepared)!=len(records) or
                not all(isinstance(doc,DocumentModel) for doc in _prepared)):
            raise MDBMError('Recovery preparation is invalid.')
        # Validate the complete candidate and its capacity before changing any
        # live document. A corrupt later record must not half-restore a bundle.
        plans: list[tuple[OpenDocumentState,DocumentModel,Mapping[str,Any],bool]]=[]
        seen_paths:set[str]=set(); seen_ids:set[str]=set()
        for index,item in enumerate(records):
            if not isinstance(item,dict): raise MDBMError('Recovery document record is invalid.')
            doc=self._document_from_recovery(item) if _prepared is None else _prepared[index]
            ident=item.get('document_id')
            if isinstance(ident,str):
                if ident in seen_ids: raise MDBMError('Recovery contains a duplicate document identity.')
                seen_ids.add(ident)
            if doc.path is not None:
                key=self._path_key(doc.path)
                if key in seen_paths: raise MDBMError('Recovery contains a duplicate document path.')
                seen_paths.add(key)
            if only_path is not None and (doc.path is None or self._path_key(doc.path)!=self._path_key(only_path)):
                continue
            by_path=self._state_by_path(doc.path) if doc.path is not None else None
            by_id=self._state_by_id(ident) if isinstance(ident,str) else None
            target=by_path
            if (target is None and by_id is not None and by_id.github is None
                    and not by_id.doc.readonly):
                # A GitHub tab also has no native path, but is not an untitled
                # local buffer. Stale/colliding recovery IDs must not convert
                # it into writable text still carrying a remote refresh target.
                same_path=(by_id.doc.path is None and doc.path is None) or (
                    by_id.doc.path is not None and doc.path is not None and
                    self._path_key(by_id.doc.path)==self._path_key(doc.path))
                if same_path: target=by_id
            is_new=target is None
            if target is None:
                # Recovery record IDs select existing buffers and the preferred
                # active record; a newly introduced live buffer needs a fresh
                # ID so a closed buffer's in-flight preview cannot be revived.
                target=self._make_document_state(doc,record=item)
            elif target.doc.dirty and target.doc.digest!=doc.digest:
                raise MDBMError('Recovery would replace current unsaved changes; save or close that document first.')
            plans.append((target,doc,item,is_new))
        if not plans: raise MDBMError('Recovery contains no document applicable to this launch.')
        excess=len(self.documents)+sum(is_new for _,_,_,is_new in plans)-MAX_OPEN_DOCUMENTS
        planned={target.id for target,_,_,_ in plans}
        placeholders=[state for state in self.documents if state.placeholder and state.id not in planned
                      and state.doc.path is None and state.doc.generation==0
                      and state.doc.text in ('',WELCOME_TEXT) and not state.doc.dirty][:max(0,excess)]
        if excess>len(placeholders):
            raise MDBMError('Recovery exceeds the open-document limit.')
        self._sync_active_state()
        if placeholders:
            discarded={state.id for state in placeholders}
            self.documents=[state for state in self.documents if state.id not in discarded]
        for target,doc,item,is_new in plans:
            # Replacing the model must invalidate outstanding work even when
            # the stable live document ID and layout width are unchanged.
            if not is_new:
                doc.generation=target.doc.generation+1
                doc._hash_generation=doc.generation  # Prepared content did not change.
            target.placeholder=False; target.github=None
            target.doc=doc; target.parsed=None; target.preview=None; target.requested_parse=None
            target.selected_link=-1; target.view_links=[]
            self._restore_document_state_record(target,item)
            if is_new: self.documents.append(target)
        preferred=record.get('active_document')
        target=next((state for state,_,item,_ in plans if item.get('document_id')==preferred),plans[-1][0])
        # activate_document deliberately does nothing for the current ID, and
        # switching through it would sync the obsolete active object back into
        # the restored state. Bind the newly restored object directly instead.
        self._bind_document_state(target)
        self.status('Recovery restored in memory; Save still checks each document disk fingerprint.')

    def submit_io(self, key: str, work: Callable[[],Any],
                  complete: Callable[[Any,Exception | None],None], *, replace_pending: bool = False) -> bool:
        """Run disk work off the interactive loop, with a deterministic headless path."""
        if self.io_worker is None:
            value=None; error=None
            try: value=work()
            except Exception as exc: error=exc
            complete(value,error)
            return True
        accepted=self.io_worker.request(key,work,complete,replace_pending=replace_pending)
        if not accepted: self.status('Background work is full; please retry when it finishes.',True)
        return accepted

    def _poll_io(self, worker: SerialIOWorker | None = None) -> None:
        worker=worker or self.io_worker
        if worker is None: return
        # A single tick cannot become an unbounded completion loop, even when
        # a completion submits the next save in a Save All sequence.
        for _ in range(8):
            result=worker.poll()
            if result is None: break
            key,complete,value,error=result
            recorded=len(self._shutdown_io_failures)
            try: complete(value,error)
            except Exception as exc:
                expected=isinstance(exc,(MDBMError,OSError,ValueError))
                if not expected:
                    if not self._shutting_down: raise
                    # A surprising completion error must not abort the drain,
                    # skip newer successful Save acknowledgements, or replace
                    # the original terminal exception before final recovery.
                    if len(self._shutdown_io_failures)==recorded:
                        self._shutdown_io_failures.append('disk completion '+key+': '+display_text(exc))
                self.diagnostics.append('Background operation failed: '+display_text(exc))
                self.status('Background operation failed: '+display_text(exc),True)
            self.invalidate()

    def _save_in_progress(self, path: Path | None = None) -> bool:
        if path is None: return bool(self._pending_saves)
        targets=list(self._pending_saves.values())
        for ident in self._pending_saves:
            state=self._state_by_id(ident)
            if state is not None and state.doc.path is not None: targets.append(state.doc.path)
        return any(target==path or target.is_relative_to(path) or path.is_relative_to(target)
                   for target in targets)

    def _open_in_progress(self, path: Path) -> bool:
        """A queued read reserves both its file and enclosing directory moves."""
        normalized=Path(self._path_key(path))
        return any(target==normalized or target.is_relative_to(normalized)
                   or normalized.is_relative_to(target)
                   for target in (Path(key) for key in self._pending_opens))

    def invalidate(self) -> None:
        if self.app is not None: self.app.invalidate()

    def status(self, message: str, error: bool = False) -> None:
        self.notice=display_text(message); self.notice_error=error; self.invalidate()

    def emit(self, cue: str) -> None:
        if cue in CUES: self.cue=cue; self.cue_time=self.clock

    def dispatch(self, command: str, payload: Any = None) -> None:
        if self._closing: return
        self._vim_pending=''
        before=self.doc.generation; old_doc=self.doc
        try:
            self.registry.invoke(command,payload)
            if command not in ('input.drag','overlay.hover'): self.action_log.append(command)
        except (MDBMError,OSError,ValueError) as exc:
            self.status(str(exc),True)
            if command.startswith('file.save'): self.emit('save-failure')
        # Binding another document already restores its independent viewport
        # and completed preview. Only an edit to this model invalidates them.
        if old_doc is self.doc and self.doc.generation!=before:
            self.requested_parse=None
            if self.doc.dirty!=self._dirty_known: self.emit('dirty-change'); self._dirty_known=self.doc.dirty
            self.ensure_caret_visible()
        self.invalidate()

    def set_layout(self, action: str, value: Any = None) -> None:
        if self.capture: self.cancel_capture()
        if self._workspace_preview is not None:
            if self.overlays and self.overlays[-1].kind=='workspace': self.close_overlay()
            else: self.cancel_workspace_preview()
        if self._maximized_layout is not None and not (action=='focus' and Tile(value)==self.layout.focus):
            self.layout=self._maximized_layout; self._maximized_layout=None
        previous=self.layout
        self.layout=reduce_layout(self.layout,action,value)
        if self.layout.focus==Tile.EDIT:
            if previous.focus!=Tile.EDIT or Tile.EDIT not in previous.visible():
                self._active_state().reveal_caret=True
        else: self._active_state().reveal_caret=False
        if self.layout.focus!=previous.focus:
            self._vim_pending=''; self.emit('focus-change')
        elif action=='swap': self.emit('tile-swap')
        elif action=='hide': self.emit('tile-hide')
        else: self.emit('tile-show')
        self.invalidate()

    def focus_next(self, direction: int = 1) -> None:
        visible=self.layout.visible()
        if not visible: self.set_layout('restore'); return
        index=visible.index(self.layout.focus) if self.layout.focus in visible else 0
        self.set_layout('focus',visible[(index+direction)%len(visible)])

    @staticmethod
    def _layout_record(layout: LayoutState) -> dict[str,Any]:
        return {k:(v.value if isinstance(v,Tile) else v) for k,v in dataclasses.asdict(layout).items()}

    def _persistent_layout(self) -> LayoutState:
        layout,maximized=self._workspace_preview or (self.layout,self._maximized_layout)
        return maximized or layout

    @staticmethod
    def _valid_workspace_name(name: Any) -> bool:
        return (isinstance(name,str) and 0<len(name)<=48 and name==name.strip()
                and not any(unsafe_codepoint(c) for c in name))

    @staticmethod
    def _validated_workspace(record: Any) -> LayoutState:
        if not isinstance(record,dict) or set(record)!=set(LayoutState.__dataclass_fields__):
            raise MDBMError('Invalid workspace layout.')
        candidate={}
        for key,default in dataclasses.asdict(LayoutState()).items():
            value=record[key]
            if key in ('left_tile','focus'):
                try: value=Tile(value)
                except (ValueError,TypeError): raise MDBMError('Invalid workspace tile.') from None
                if key=='left_tile' and value not in (Tile.FILESYSTEM,Tile.CONTENTS):
                    raise MDBMError('Invalid workspace navigator.')
            elif type(default) is bool:
                if type(value) is not bool: raise MDBMError('Invalid workspace visibility.')
            elif type(default) is float:
                if type(value) not in (int,float) or not math.isfinite(value) or not .1<=value<=.9:
                    raise MDBMError('Invalid workspace split.')
            candidate[key]=value
        return reduce_layout(LayoutState(**candidate),'noop')

    def workspace_presets(self) -> list[tuple[str,str,LayoutState]]:
        base=initial_layout(self.config)
        presets=[('default','Default · configured tile layout',base),
                 ('writing','Writing · focused source editor',replace(base,left_visible=False,
                    right_visible=True,edit_visible=True,view_visible=False,focus=Tile.EDIT)),
                 ('reading','Reading · contents and rendered page',replace(base,left_visible=True,
                    left_tile=Tile.CONTENTS,right_visible=True,edit_visible=False,view_visible=True,
                    left_ratio=.24,focus=Tile.VIEW)),
                 ('review','Review · contents, preview and source',replace(base,left_visible=True,
                    left_tile=Tile.CONTENTS,right_visible=True,edit_visible=True,view_visible=True,
                    view_first=True,left_ratio=.24,view_ratio=.55,focus=Tile.EDIT))]
        presets.extend(('saved:'+name,'Saved · '+name,layout) for name,layout in self.custom_workspaces.items())
        return presets

    def choose_workspace(self) -> None:
        if self._workspace_preview is not None: return
        self._workspace_preview=(self.layout,self._maximized_layout)
        presets=self.workspace_presets()
        items=[MenuItem(label,'workspace.apply',key) for key,label,_ in presets]
        index=next((i for i,(_,_,layout) in enumerate(presets) if layout==self._persistent_layout()),0)
        self.push_overlay(Overlay('workspace','Workspace presets',items=items,index=index,
            message='Arrows preview · Enter applies · Esc restores · no document changes',
            cancel=self.cancel_workspace_preview))

    def preview_workspace(self, overlay: Overlay) -> None:
        if not overlay.items: return
        key=overlay.items[overlay.index].payload
        match=next((layout for ident,_,layout in self.workspace_presets() if ident==key),None)
        if match is None: raise MDBMError('Workspace preset is no longer available.')
        self.layout=match; self._maximized_layout=None
        self.emit('tile-show'); self.invalidate()

    def cancel_workspace_preview(self) -> None:
        if self._workspace_preview is not None:
            self.layout,self._maximized_layout=self._workspace_preview
            self._workspace_preview=None; self.invalidate()

    def apply_workspace(self, key: str) -> None:
        match=next(((label,layout) for ident,label,layout in self.workspace_presets() if ident==key),None)
        if match is None: raise MDBMError('Workspace preset is no longer available.')
        label,self.layout=match; self._maximized_layout=None; self._workspace_preview=None
        if self.overlays and self.overlays[-1].kind=='workspace': self.close_overlay(False)
        self.persist_session(); self.emit('tile-show'); self.status('Workspace applied: '+label.split(' · ')[0])

    def save_workspace(self, name: str) -> None:
        name=name.strip()
        if not self._valid_workspace_name(name):
            raise MDBMError('Use a workspace name of 1–48 visible characters.')
        if name not in self.custom_workspaces and len(self.custom_workspaces)>=8:
            raise MDBMError('Eight custom workspaces are saved. Remove one or reuse its name.')
        snapshot=self._persistent_layout()
        def save() -> None:
            self.custom_workspaces[name]=snapshot; self.persist_session()
            self.status('Workspace saved: '+name)
        if name in self.custom_workspaces:
            self.confirm('Replace saved workspace?',name,[('Replace',save),('Cancel',None)],default=1)
        else: save()

    def choose_workspace_to_remove(self) -> None:
        items=[MenuItem(name,'workspace.remove_item',name) for name in self.custom_workspaces]
        self.push_overlay(Overlay('picker','Remove saved workspace',
            items=items or [MenuItem('No custom workspaces saved',enabled=False)],
            message='Choose a saved layout; confirmation follows. Documents are unaffected.'))

    def remove_workspace(self, name: str) -> None:
        if name not in self.custom_workspaces: raise MDBMError('Workspace preset is no longer available.')
        def remove() -> None:
            self.custom_workspaces.pop(name,None); self.persist_session()
            self.status('Saved workspace removed: '+name)
        self.confirm('Remove saved workspace?',name,[('Remove',remove),('Cancel',None)],default=1)

    def toggle_maximize(self, tile: Tile | None = None) -> None:
        if self._maximized_layout is not None:
            self.layout=self._maximized_layout; self._maximized_layout=None
            self.status('Workspace restored'); return
        target=tile or self.layout.focus
        self._maximized_layout=self.layout
        self.layout=replace(self.layout,left_visible=target in (Tile.FILESYSTEM,Tile.CONTENTS),
            left_tile=target if target in (Tile.FILESYSTEM,Tile.CONTENTS) else self.layout.left_tile,
            right_visible=target in (Tile.EDIT,Tile.VIEW),edit_visible=target==Tile.EDIT,
            view_visible=target==Tile.VIEW,focus=target)
        self.emit('tile-show'); self.status(target.value.title()+' maximized · Alt+M or Tile menu restores')

    def _sync_active_state(self) -> None:
        state=self._state_by_id(self.active_document_id)
        if state is None: return
        state.doc=self.doc
        state.memories={t:self.memories[t] for t in (Tile.EDIT,Tile.VIEW,Tile.CONTENTS)}
        state.contents_collapsed=self.contents_collapsed
        state.parsed=self.parsed; state.preview=self.preview
        state.requested_parse=self.requested_parse
        state.selected_link=self._selected_link; state.view_links=list(self._view_links)

    def _bind_document_state(self, state: OpenDocumentState, emit: bool = True) -> None:
        # Complete rollback while the old model/memories still own the gesture.
        # A delayed release must never apply its source anchor to another tab.
        if getattr(self,'capture',None): self.cancel_capture()
        self._open_serial=getattr(self,'_open_serial',0)+1
        self._vim_pending=''
        if hasattr(self,'_pending_fragment'): self._pending_fragment=None
        self.active_document_id=state.id; self.doc=state.doc; self.doc.max_chars=self.files.max_bytes; self.doc.max_bytes=self.files.max_bytes
        for tile in (Tile.EDIT,Tile.VIEW,Tile.CONTENTS): self.memories[tile]=state.memories[tile]
        self.contents_collapsed=state.contents_collapsed
        if state.parsed is None or state.preview is None:
            self.parsed=ParsedMarkdown(-1,(PreviewBlock('empty',0,1,(Span('Preparing Markdown preview…','muted'),)),),())
            self.preview=make_preview_layout(self.parsed,self.preview_width,self.config.ascii)
        else:
            self.parsed=state.parsed; self.preview=state.preview
        # A different document may have replaced this document's pending job
        # or its unpolled result in the worker's bounded slots. Only a completed
        # cache can survive activation as proof that no request is needed.
        self.requested_parse=((self.doc.generation,self.preview_width)
            if (self.preview.generation==self.doc.generation and self.preview.width==self.preview_width
                and self.preview.ascii_only==self.config.ascii)
            else None)
        state.requested_parse=self.requested_parse
        self._selected_link=state.selected_link; self._view_links=list(state.view_links)
        if hasattr(self,'tree_cache'): self._invalidate_tree()
        if hasattr(self,'_dirty_known'): self._dirty_known=self.doc.dirty
        if emit:
            self.emit('file-activate'); self.invalidate()

    def activate_document(self, document_id: str) -> OpenDocumentState:
        target=self._state_by_id(document_id)
        if target is None: raise MDBMError('Document is no longer open.')
        self._open_serial+=1
        if target.id==self.active_document_id: return target
        self._sync_active_state()
        self._bind_document_state(target)
        return target

    def cycle_document(self, direction: int) -> None:
        if len(self.documents)<2: return
        index=next((i for i,state in enumerate(self.documents)
                    if state.id==self.active_document_id),0)
        target=self.documents[(index+(1 if direction>=0 else -1))%len(self.documents)]
        self.activate_document(target.id)
        label=dict(self.document_tab_labels()).get(target.id,'document')
        self.status('Active document · '+display_text(label,self.config.ascii))

    def choose_document(self) -> None:
        """Filter the authoritative open-document set without changing buffers."""
        while self.overlays: self.close_overlay()
        if self.capture: self.cancel_capture()
        query=DocumentModel(); query.max_chars=256
        overlay=Overlay('picker','Switch document',editor=query,
                        message='Filter by name or path · * unsaved · Enter opens · Esc cancels',
                        refresh=self.document_picker_items)
        self.document_picker_items(overlay)
        overlay.index=next((i for i,item in enumerate(overlay.items)
                            if item.payload==self.active_document_id),0)
        self.push_overlay(overlay)

    def document_picker_items(self, overlay: Overlay) -> None:
        tokens=(overlay.editor.text.casefold() if overlay.editor else '').split()
        labels=dict(self.document_tab_labels()); items=[]
        for state in self.documents:
            label=labels[state.id]
            path=str(state.doc.path.relative_to(self.files.root)) if state.doc.path else label
            if all(token in (label+' '+path).casefold() for token in tokens):
                marker='* ' if state.doc.dirty else '  '
                items.append(MenuItem(marker+path,'document.activate',state.id))
        overlay.items=items or [MenuItem('No open documents match',enabled=False)]
        overlay.index=max(0,min(len(overlay.items)-1,overlay.index)); overlay.scroll=0

    def search_documents(self, needle: str) -> None:
        """Capture buffer references; interactive scanning runs off the UI thread."""
        if not needle:
            self.status('Enter text to search across open documents.'); return
        self.document_search_term=needle
        self._sync_active_state()
        labels=dict(self.document_tab_labels())
        # DocumentModel publishes a new line-index array on every edit. Holding
        # the existing array plus the immutable string is an O(documents) snapshot,
        # not an O(total source length) copy on the event loop.
        snapshots=tuple(DocumentSearchSnapshot(state.id,state.doc,state.doc.generation,
            state.doc.text,state.doc._line_starts,labels[state.id]) for state in self.documents)
        if self._document_search:
            prior=self._document_search[1]
            self._cancel_document_search(self._document_search[0])
            self.overlays=[item for item in self.overlays if item is not prior]
        overlay=Overlay('picker','Search open documents · searching',
            items=[MenuItem('Searching open buffers…',enabled=False)],
            message='Case-sensitive literal text · Esc cancels')
        if self.search_worker:
            request_id=uuid.uuid4().hex
            overlay.cancel=lambda:self._cancel_document_search(request_id)
            self._document_search=(request_id,overlay,self.files,snapshots)
            self.push_overlay(overlay)
            self.search_worker.request(request_id,snapshots,needle,self.config.ascii)
        else:
            # Explicit headless use remains deterministic for rendering and tests.
            self._publish_document_search(overlay,*search_document_snapshots(snapshots,needle,self.config.ascii))
            self.push_overlay(overlay)

    def _cancel_document_search(self, request_id: str) -> None:
        if self.search_worker: self.search_worker.cancel(request_id)
        if self._document_search and self._document_search[0]==request_id:
            self._document_search=None

    def _publish_document_search(self, overlay: Overlay, items: list[MenuItem], truncated: bool) -> None:
        count=len(items)
        overlay.items=items or [MenuItem('No matches in open documents',enabled=False)]
        overlay.title=f'Search open documents · {count}{"+" if truncated else ""} matches'
        overlay.message=('First '+str(MAX_DOCUMENT_MATCHES)+' matches · ' if truncated else '')+'Case-sensitive literal text · Enter reveals · Esc cancels'
        overlay.index=0; overlay.scroll=0; self.invalidate()

    def _poll_document_search(self) -> None:
        if not self.search_worker: return
        result=self.search_worker.poll()
        if not result: return
        request_id,payload=result
        pending=self._document_search
        if not pending or pending[0]!=request_id: return
        self._document_search=None
        _,overlay,files,snapshots=pending
        if files is not self.files or not any(item is overlay for item in self.overlays): return
        current={state.id:state.doc for state in self.documents}
        if any(current.get(snapshot.document_id) is not snapshot.document or
               snapshot.document.generation!=snapshot.generation for snapshot in snapshots):
            overlay.title='Search open documents · buffers changed'
            overlay.items=[MenuItem('Buffers changed; search again for current results',enabled=False)]
            self.invalidate(); return
        if isinstance(payload,str):
            overlay.title='Search open documents · failed'
            overlay.items=[MenuItem('Search failed: '+payload,enabled=False)]
            self.status('Search failed: '+payload,True); return
        self._publish_document_search(overlay,*payload)

    def reveal_document_match(self, payload: Any) -> None:
        document_id,doc,generation,start,end,needle=payload
        state=self._state_by_id(document_id)
        if (state is None or state.doc is not doc or doc.generation!=generation
                or doc.text[start:end]!=needle):
            self.status('Search results changed · search open documents again.',True); return
        self.activate_document(document_id)
        self.doc.anchor=start; self.doc.cursor=end
        self.search_term=needle
        self.set_layout('focus',Tile.EDIT); self.ensure_caret_visible()
        self.status('Found in '+dict(self.document_tab_labels())[document_id])

    def document_tab_labels(self) -> list[tuple[str,str]]:
        """Derive readable labels from authoritative document paths and order."""
        labels: dict[str,str]={}
        untitled=0
        groups: dict[str,list[OpenDocumentState]]=collections.defaultdict(list)
        for state in self.documents:
            if state.github is not None:
                labels[state.id]='GH:'+state.github.repo+'/'+(state.github.path or '/')
            elif state.doc.path is None:
                untitled+=1
                labels[state.id]='Untitled' if untitled==1 else f'Untitled {untitled}'
            else:
                groups[state.doc.path.name.casefold()].append(state)
        for group in groups.values():
            if len(group)==1:
                labels[group[0].id]=group[0].doc.path.name  # type: ignore[union-attr]
                continue
            parts_by_id: dict[str,tuple[str,...]]={}
            for state in group:
                assert state.doc.path is not None
                try: parts=state.doc.path.relative_to(self.files.root).parts
                except ValueError: parts=state.doc.path.parts
                parts_by_id[state.id]=parts
            for state in group:
                parts=parts_by_id[state.id]; chosen='/'.join(parts)
                for depth in range(1,max(1,len(parts))):
                    take=min(len(parts),depth+1)
                    candidate='/'.join(parts[-take:])
                    if all(
                        other.id==state.id or
                        '/'.join(parts_by_id[other.id][-min(len(parts_by_id[other.id]),take):]).casefold()!=candidate.casefold()
                        for other in group
                    ):
                        chosen=candidate; break
                labels[state.id]=chosen
        return [(state.id,labels[state.id]) for state in self.documents]

    def _tab_nominal_width(self, label: str) -> int:
        # Two edge cells, optional dirty marker and close affordance are budgeted
        # separately by paint_tabs. Cap long paths so neighbours remain useful.
        return min(30,max(5,width_of(display_text(label,self.config.ascii),self.config.ascii)+5))

    def tab_window(self, width: int) -> tuple[int,int]:
        """Return a deterministic contiguous tab range containing the active tab."""
        count=len(self.documents)
        if count==0 or width<=0: return (0,0)
        labels=dict(self.document_tab_labels())
        widths=[self._tab_nominal_width(labels[state.id]) for state in self.documents]
        if sum(widths)<=width: return (0,count)
        active=next((i for i,state in enumerate(self.documents)
                     if state.id==self.active_document_id),0)
        usable=max(1,width-4)  # fixed left/right overflow indicator reserve
        start=active; end=active+1; used=min(widths[active],usable)
        while True:
            changed=False
            if end<count and used+widths[end]<=usable:
                used+=widths[end]; end+=1; changed=True
            if start>0 and used+widths[start-1]<=usable:
                start-=1; used+=widths[start]; changed=True
            if not changed: break
        return (start,end)

    def set_document(self, doc: DocumentModel, clear_recovery: bool = True) -> None:
        state=self._active_state()
        doc.generation=self.doc.generation+1; doc.max_chars=self.files.max_bytes; doc.max_bytes=self.files.max_bytes
        state.doc=doc; state.github=None
        state.memories={Tile.EDIT:TileMemory(),Tile.VIEW:TileMemory(),Tile.CONTENTS:TileMemory()}
        state.editor_viewport=None; state.reveal_caret=False
        state.contents_collapsed=set(); state.parsed=None; state.preview=None
        state.requested_parse=None; state.selected_link=-1; state.view_links=[]
        self._bind_document_state(state)
        if self.store and clear_recovery: self.persist_recovery()

    def _append_document(self, doc: DocumentModel, record: Mapping[str,Any] | None = None,
                         document_id: str | None = None, *, activate: bool = True) -> OpenDocumentState:
        if len(self.documents)>=MAX_OPEN_DOCUMENTS:
            raise MDBMError(f'At most {MAX_OPEN_DOCUMENTS} documents may be open at once.')
        self._sync_active_state()
        state=self._make_document_state(doc,document_id,record); self.documents.append(state)
        if activate: self._bind_document_state(state)
        return state

    def _require_new_document_slot(self) -> None:
        # Pending opens own their future slots. Refreshing an already open
        # remote tab replaces its model and does not consume another slot.
        remote_keys={state.github.key for state in self.documents if state.github is not None}
        remote_pending=sum(key[0]=='document' and key[1:] not in remote_keys
                           for key in self._pending_github)
        if len(self.documents)+len(self._pending_opens)+remote_pending>=MAX_OPEN_DOCUMENTS:
            raise MDBMError(f'At most {MAX_OPEN_DOCUMENTS} documents may be open at once.')


    def open_target(self, value: str | Path) -> None:
        """Open local paths or explicitly recognized public GitHub Markdown URLs."""
        address=str(value).strip()
        if not address: raise PathError('Enter a local Markdown path or GitHub URL.')
        loc=parse_github_url(address)
        if loc is not None:
            self.open_github_location(loc)
        elif '://' in address or address.startswith('//'):
            raise PathError('Only public HTTPS GitHub Markdown URLs open inside MDBM.')
        else:
            self.open_path(address)

    def _github_context(self) -> tuple[Any,...]:
        return (self.doc,self.doc.generation,self.doc.cursor,self.doc.anchor,self.layout.focus,
                tuple(overlay.tag for overlay in self.overlays))

    def _submit_github(self, key: tuple[Any,...], work: Callable[[],Any],
                       complete: Callable[[Any,Exception | None],None]) -> bool:
        """Keep slow public network reads separate from durable file writes."""
        if self._closing or self._shutting_down: return False
        if self.github_worker is None:
            value=None; error=None
            try: value=work()
            except Exception as exc: error=exc
            complete(value,error)
            return True
        accepted=self.github_worker.request(repr(key),work,complete)
        if not accepted: self.status('GitHub work is full; retry when a request finishes.',True)
        return accepted

    def open_github_location(self, loc: GitHubLocation, *, refresh: bool = False,
                             focus_view: bool = True) -> None:
        """Fetch bounded remote work and publish without taking over newer input."""
        if self._closing or self._shutting_down: return
        existing=next((st for st in self.documents if st.github is not None
                       and st.github.key==loc.key),None)
        if existing is not None and not refresh:
            self.activate_document(existing.id)
            if focus_view: self.set_layout('focus',Tile.VIEW)
            if loc.fragment: self.request_fragment(loc.fragment)
            self.status('GitHub read-only · already open · '+loc.repo+'/'+(loc.path or '/'))
            return
        key=('document',)+loc.key
        if key in self._pending_github:
            self.status('This GitHub document is already opening.'); return
        if existing is None: self._require_new_document_slot()
        self._open_serial+=1; serial=self._open_serial
        context=self._github_context(); files=self.files
        target=(existing.id,existing.doc) if existing is not None else None
        self._pending_github.add(key)

        def fetch() -> tuple[GitHubLocation,DocumentModel,str]:
            resolved=self.github.resolve(loc)
            if resolved.directory:
                entries,source=self.github.directory(resolved,resolved.path,refresh)
                text=directory_markdown(resolved,entries,files.max_bytes,
                    api_limit_reached=self.github.directory_limit_reached(resolved,resolved.path))
            else:
                text,source=self.github.document(resolved,refresh)
            if resolved.path or not resolved.directory:
                # Root lookup is useful for the tree but cannot fail the file.
                try: self.github.directory(resolved,'',refresh)
                except GitHubError: pass
            doc=DocumentModel(text); doc.readonly=True
            return resolved,doc,source

        def complete(result: tuple[GitHubLocation,DocumentModel,str] | None,
                     error: Exception | None) -> None:
            self._pending_github.discard(key)
            if self.files is not files or self._closing or self._shutting_down: return
            if target is not None:
                current=self._state_by_id(target[0])
                # A refresh never resurrects a tab closed while the network ran,
                # nor replaces a newer model that happens to have the same ID.
                if current is None or current.doc is not target[1]: return
            if error: raise GitHubError('GitHub open failed: '+display_text(error))
            assert result is not None
            resolved,doc,source=result
            activate=(serial==self._open_serial and context==self._github_context())
            current=next((st for st in self.documents if st.github is not None
                          and st.github.key==resolved.key),None)
            if current is not None:
                if refresh:
                    old=current.doc
                    doc.generation=old.generation+1; doc._hash_generation=doc.generation
                    doc.cursor=min(old.cursor,len(doc.text))
                    doc.anchor=min(old.anchor,len(doc.text)) if old.anchor is not None else None
                    current.doc=doc; current.parsed=None; current.preview=None
                    current.requested_parse=None; current.view_links=[]; current.selected_link=-1
                current.github=replace(resolved,fragment='')
                if current.id==self.active_document_id:
                    if refresh: self._bind_document_state(current)
                elif activate: self.activate_document(current.id)
            else:
                if len(self.documents)>=MAX_OPEN_DOCUMENTS:
                    self.status('GitHub document cached; close a tab and reopen it.',True); return
                current=self._append_document(doc,activate=activate)
                current.github=replace(resolved,fragment='')
            self._invalidate_tree()
            if activate:
                if focus_view: self.set_layout('focus',Tile.VIEW)
                if resolved.fragment: self.request_fragment(resolved.fragment)
            label=resolved.owner+'/'+resolved.repo+'@'+resolved.ref+'/'+(resolved.path or '/')
            self.status(('GitHub READ ONLY · ' if activate else 'GitHub loaded in background · ')+label+' · '+source)
            self.invalidate()

        self.status('Opening read-only GitHub Markdown…')
        if not self._submit_github(key,fetch,complete): self._pending_github.discard(key)

    def _tree_key(self, path: Path | PurePosixPath, github: GitHubLocation | None = None) -> str:
        loc=github if github is not None else self._active_state().github
        if loc is None: return path.relative_to(self.files.root).as_posix()
        relative=path.relative_to(PurePosixPath('/')).as_posix()
        return 'github:'+github_cache_key('tree',loc,'' if relative=='.' else relative)

    def _load_github_directory(self, loc: GitHubLocation, relative: str,
                               *, expand: bool = False, refresh: bool = False) -> None:
        key=('directory',loc.owner.casefold(),loc.repo.casefold(),loc.ref,relative)
        if key in self._pending_github: return
        tree_key=self._tree_key(PurePosixPath('/')/relative,loc); files=self.files
        self._pending_github.add(key)
        def read() -> str:
            _,source=self.github.directory(loc,relative,refresh)
            return source
        def complete(value: Any, error: Exception | None) -> None:
            self._pending_github.discard(key)
            if self.files is not files or self._closing or self._shutting_down: return
            active=self._active_state().github
            if active is None or active.key[:3]!=loc.key[:3]: return
            if error: raise GitHubError('GitHub directory failed: '+display_text(error))
            if expand: self.memories[Tile.FILESYSTEM].expanded.add(tree_key)
            self._invalidate_tree()
            self.invalidate()
            self.status('GitHub directory '+(relative or '/')+
                        (' refreshed' if refresh else ' opened')+' · '+str(value))
        self.status('Loading GitHub directory…')
        if not self._submit_github(key,read,complete): self._pending_github.discard(key)

    def open_path(self, path: str | Path, fragment: str = '',
                  *, allow_directory: bool = True, focus_edit: bool = True) -> None:
        target=self.files.resolve(path)
        if target.is_dir():
            if not allow_directory:
                raise PathError('Only existing regular files may be dropped.')
            self._open_serial+=1
            self.change_root(target); return
        existing=self._state_by_path(target)
        if existing is not None:
            self.activate_document(existing.id)
            if focus_edit: self.set_layout('focus',Tile.EDIT)
            if fragment: self.request_fragment(fragment)
            self.status('Already open · '+str(target.relative_to(self.files.root)))
            return
        key=self._path_key(target)
        if key in self._pending_opens:
            self.status('This document is already opening.'); return
        if self._save_in_progress(target): raise MDBMError('That destination is still being saved.')
        self._require_new_document_slot()
        self._open_serial+=1; serial=self._open_serial
        files=self.files; self._pending_opens.add(key)
        context=(self.doc,self.doc.generation,self.doc.cursor,self.doc.anchor,self.layout.focus,
                 tuple(overlay.tag for overlay in self.overlays))
        def work() -> DocumentModel:
            return DocumentModel.loaded(files.load(target))
        def done(doc: DocumentModel | None, error: Exception | None) -> None:
            self._pending_opens.discard(key)
            if self.files is not files or self._closing or self._shutting_down: return
            if error: raise PathError('Open failed for '+display_text(target)+': '+display_text(error))
            assert doc is not None
            activate=(serial==self._open_serial and context==
                      (self.doc,self.doc.generation,self.doc.cursor,self.doc.anchor,self.layout.focus,
                       tuple(overlay.tag for overlay in self.overlays)))
            current=self._state_by_path(target)
            if current is not None:
                if activate: self.activate_document(current.id)
            else: self._append_document(doc,activate=activate)
            if focus_edit and activate: self.set_layout('focus',Tile.EDIT)
            if fragment and activate: self.request_fragment(fragment)
            self.status(('Opened ' if activate else 'Opened in background · ')+str(target.relative_to(files.root)))
        if self.io_worker: self.status('Opening '+str(target.relative_to(files.root))+' …')
        if not self.submit_io('open:'+key,work,done):
            self._pending_opens.discard(key)
            raise MDBMError('Background work is full; please retry opening the file.')

    def guard_document_dirty(self, state: OpenDocumentState, action: Callable[[],None]) -> None:
        if state.id in self._pending_saves:
            self.status('A save is still in progress for this document; please retry when it finishes.'); return
        # A background conflict can activate another tab above this prompt.
        # Reuse the identity/revision guard so Save always owns the named
        # document and an old Discard choice cannot cover newer source text.
        self.guard_documents([state.id],action)

    def guard_dirty(self, action: Callable[[],None]) -> None:
        self.guard_document_dirty(self._active_state(),action)

    def _guard_document_set(self, select: Callable[[],Sequence[OpenDocumentState]],
                            action: Callable[[],None], *, quitting: bool = False) -> None:
        """Revalidate a guarded document scope after every asynchronous save.

        Discard authorizes exactly the model/revision shown in that prompt.
        A later edit needs another choice; a successful save never authorizes
        discarding another document that became dirty while the worker ran.
        """
        files=self.files
        discarded: dict[str,tuple[DocumentModel,int]]={}
        def advance() -> None:
            if self.files is not files or self._closing or self._shutting_down: return
            states=list(select())
            if any(state.id in self._pending_saves for state in states):
                self.status('A save is still in progress; retry this action when it finishes.',True)
                return
            pending=[state for state in states if state.doc.dirty and
                     discarded.get(state.id)!=(state.doc,state.doc.generation)]
            if not pending:
                action(); return
            state=pending[0]; doc=state.doc; generation=doc.generation
            self.activate_document(state.id)
            label=doc.path.name if doc.path else 'untitled document'
            def save() -> None:
                current=self._state_by_id(state.id)
                if current is not state or current.doc is not doc or doc.generation!=generation:
                    advance(); return
                self.activate_document(state.id)
                self.save(after=advance)
            def discard() -> None:
                current=self._state_by_id(state.id)
                if current is state and current.doc is doc and doc.generation==generation:
                    discarded[state.id]=(doc,generation)
                advance()
            self.confirm('Unsaved changes','Save changes to '+display_text(label)+
                         (' before quitting?' if quitting else ' before continuing?'),
                         [('Save',save),('Discard',discard),('Cancel',None)],default=2)
        advance()

    def guard_documents(self, document_ids: Sequence[str], action: Callable[[],None]) -> None:
        # Scoped actions such as Trash must not ask about unrelated buffers.
        selected=set(document_ids)
        self._guard_document_set(lambda:[state for state in self.documents if state.id in selected],action)

    def guard_workspace_documents(self, action: Callable[[],None], *, quitting: bool = False) -> None:
        # Quit/root changes remove the entire workspace, including documents
        # created or first edited while a prior guarded save was in flight.
        self._guard_document_set(lambda:list(self.documents),action,quitting=quitting)

    def new_document(self) -> None:
        self._require_new_document_slot()
        self._append_document(DocumentModel()); self.set_layout('focus',Tile.EDIT)
        self.status('New unsaved document')

    def copy_github_to_local(self) -> None:
        source=self._active_state()
        if source.github is None: raise MDBMError('Open a GitHub document before creating a local copy.')
        self._require_new_document_slot()
        if source.doc._utf8_bytes>self.files.max_bytes:
            raise MDBMError('GitHub source exceeds the configured local file size budget.')
        doc=DocumentModel(source.doc.text)
        doc.cursor=source.doc.cursor; doc.anchor=source.doc.anchor
        # No disk version exists, including for an empty remote document.
        # Keep a valid digest-shaped baseline so recovery preserves that fact.
        doc._baseline='0'*64
        self._append_document(doc)
        self.set_layout('focus',Tile.EDIT)
        if self.store: self.persist_recovery()
        self.status('Editable local copy · choose Save As to select its destination.')

    def _drop_document_states(self, document_ids: Sequence[str]) -> None:
        ids=set(document_ids)
        if not ids: return
        self._sync_active_state()
        active_id=self.active_document_id
        prior_index=next((i for i,state in enumerate(self.documents) if state.id==active_id),0)
        self.documents=[state for state in self.documents if state.id not in ids]
        if not self.documents:
            state=self._make_document_state(DocumentModel()); state.placeholder=True
            self.documents.append(state)
        retained=self._state_by_id(active_id) if active_id not in ids else None
        target=retained or self.documents[min(prior_index,len(self.documents)-1)]
        self._bind_document_state(target)
        if self.store: self.persist_recovery()

    def close_document(self, document_id: str | None = None) -> None:
        state=self._state_by_id(document_id or self.active_document_id)
        if state is None: return
        def close() -> None:
            label=state.doc.path.name if state.doc.path else 'Untitled'
            self._drop_document_states([state.id]); self.status('Closed '+display_text(label))
        self.guard_document_dirty(state,close)

    def change_root(self, path: Path) -> None:
        if self._save_in_progress():
            self.status('Finish pending saves before changing the workspace root.'); return
        new_files=SafeFiles(path,self.files.max_bytes)
        new_files.protected_paths=(self.config.path('application','state_directory').absolute(),)
        def perform() -> None:
            self.files=new_files; self._invalidate_tree()
            self.memories[Tile.FILESYSTEM]=TileMemory(); self.documents=[]
            state=self._make_document_state(DocumentModel()); state.placeholder=True; self.documents.append(state)
            self._bind_document_state(state)
            self.set_layout('focus',Tile.FILESYSTEM); self.status('Workspace root changed.')
            if self.store: self.persist_recovery()
        self.guard_workspace_documents(perform)

    def save(self, as_new: bool = False, after: Callable[[],None] | None = None) -> None:
        state=self._active_state(); document_id=state.id; doc=state.doc
        if state.github is not None or doc.readonly:
            raise MDBMError('GitHub documents are read-only. Create a local copy explicitly to edit.')
        if as_new or doc.path is None:
            files=self.files
            initial=str(doc.path.relative_to(self.files.root)) if doc.path else 'untitled.md'
            def accept(value: str) -> None:
                if (self._closing or self._shutting_down or self.files is not files
                        or self._state_by_id(document_id) is not state or state.doc is not doc):
                    raise MDBMError('The document changed; start Save As again.')
                target=files.resolve(value)
                self.perform_save(target,doc.fingerprint if target==doc.path else None,after,document_id)
            self.request_text('Save As',initial,accept,'Path relative to the workspace. Existing files require confirmation.')
        else:
            self.perform_save(doc.path,doc.fingerprint,after,document_id)

    def save_all(self) -> None:
        """Save in tab order through the normal Save As and conflict guards.

        A cancelled dialog or failed save stops the chain. Earlier successful
        saves remain published; no rollback or implicit overwrite is attempted.
        """
        self._sync_active_state()
        pending=[state.id for state in self.documents if state.doc.dirty]
        if not pending:
            self.status('All documents are already saved.'); return
        original=self.active_document_id; total=len(pending)
        def advance(index: int) -> None:
            while index<len(pending):
                state=self._state_by_id(pending[index])
                if state is not None and state.doc.dirty: break
                index+=1
            if index==len(pending):
                if self._state_by_id(original) is not None: self.activate_document(original)
                self.status(f'Saved all {total} changed documents.'); return
            self.activate_document(pending[index])
            self.save(after=lambda:advance(index+1))
        advance(0)

    def perform_save(self, path: Path, expected: Fingerprint | None,
                     after: Callable[[],None] | None = None, document_id: str | None = None) -> None:
        state=self._state_by_id(document_id or self.active_document_id)
        if state is None: raise MDBMError('Document is no longer open.')
        if state.id in self._pending_saves:
            self.status('A save is already in progress for this document.'); return
        files=self.files; path=files.resolve(path)
        doc=state.doc; other=self._state_by_path(path)
        if doc.readonly or state.github is not None:
            raise MDBMError('GitHub documents cannot be saved or overwritten.')
        if other is not None and other.id!=state.id:
            raise MDBMError('That destination is already open in another document.')
        if self._save_in_progress(path) or self._path_key(path) in self._pending_opens:
            raise MDBMError('That destination has a pending file operation.')
        # Capture only immutable source/metadata. The worker never reads or
        # mutates a live DocumentModel, including when the user keeps typing.
        text=doc.text; newline=doc.newline; bom=doc.bom
        self._pending_saves[state.id]=path
        def work() -> tuple[Fingerprint,str] | SaveConflict:
            try: fingerprint=files.save(path,text,expected,newline,bom)
            except ConflictError as exc:
                return SaveConflict(str(exc),files.fingerprint(path))
            return fingerprint,hashlib.sha256(text.encode('utf-8')).hexdigest()
        def done(result: tuple[Fingerprint,str] | SaveConflict | None, error: Exception | None) -> None:
            self._pending_saves.pop(state.id,None)
            current=self._state_by_id(state.id)
            if current is None or current.doc is not doc or self.files is not files:
                self.diagnostics.append('Completed save belongs to a document that is no longer open: '+display_text(path))
                return
            if error:
                if self._shutting_down:
                    self._shutdown_io_failures.append('save '+display_text(path)+': '+display_text(error))
                self.emit('save-failure'); raise error
            if isinstance(result,SaveConflict):
                self.emit('save-failure')
                if self._shutting_down:
                    self._shutdown_io_failures.append('save '+display_text(path)+': '+display_text(result.message))
                    return
                self.activate_document(state.id)
                self.confirm('File conflict',result.message+'\nDestination: '+display_text(path),
                    [('Overwrite',lambda:self.perform_save(path,result.observed,after,state.id)),
                     ('Save As',lambda:(self.activate_document(state.id),self.save(as_new=True,after=after))),
                     ('Cancel',None)],default=2)
                return
            assert result is not None
            fingerprint,digest=result
            doc.path=path; doc._baseline=digest; doc.fingerprint=fingerprint
            self._invalidate_tree()
            if self._shutting_down or self._closing: return
            self.emit('save-success')
            if doc.dirty:
                self.status('Saved '+str(path.relative_to(files.root))+'; newer edits remain unsaved.')
            else: self.status('Saved '+str(path.relative_to(files.root)))
            if self.store: self.persist_recovery()
            # A guarded close/root change/quit must never discard edits made
            # after its save was submitted. Save All also stops at this point.
            if after and not doc.dirty: after()
        if self.io_worker: self.status('Saving '+str(path.relative_to(files.root))+' …')
        if not self.submit_io('save:'+state.id,work,done): self._pending_saves.pop(state.id,None)

    def request_quit(self) -> None:
        if self._save_in_progress():
            self.status('A save is still in progress; please quit again when it finishes.'); return
        while self.overlays: self.close_overlay()
        if self._script_active():
            self.confirm('Script still running','Cancel the running script before exiting?',
                         [('Cancel script',lambda:self.cancel_script_then_quit()),('Stay',None)],default=1)
            return
        self.guard_workspace_documents(self._exit,quitting=True)

    def _exit(self) -> None:
        if self._closing: return
        if self._save_in_progress():
            self.status('A save is still in progress; please quit again when it finishes.'); return
        self._closing=True
        store=self.store
        session=self._session_write_data() if store and store.owns_lock else None
        def work() -> None:
            if store:
                if session is not None: store.write('session.json',session)
                store.clear_recovery()
        def done(value: Any, error: Exception | None) -> None:
            if error:
                self._closing=False; raise error
            self.clean_exit=True; self.exit_requested=True
            if self.app is not None and self.app.is_running: self.app.exit()
        self.status('Finishing state writes …')
        if not self.submit_io('shutdown',work,done): self._closing=False

    def cancel_script_then_quit(self) -> None:
        runner=self.script_runner; task=self.script_task
        if runner is None:
            self.request_quit(); return
        # A queued run has not set running yet. Publish cancellation now,
        # before either coroutine gets another event-loop turn.
        runner.cancelled=True
        async def finish() -> None:
            await runner.cancel()
            if task is not None:
                try: await asyncio.shield(task)
                except asyncio.CancelledError:
                    if not task.done(): raise
            # A later invocation belongs to newer user intent, not this quit.
            if self.script_runner is runner and self.script_task is task:
                self.request_quit()
        self.create_task(finish())

    def create_task(self, coro: Any) -> asyncio.Task | None:
        if self.app is not None and self.app.is_running:
            return self.app.create_background_task(coro)
        try: return asyncio.get_running_loop().create_task(coro)
        except RuntimeError:
            coro.close(); self.status('This command requires the interactive event loop.',True); return None

    def _invalidate_tree(self) -> None:
        self.tree_cache=None
        if self._tree_request and self.tree_worker:
            self.tree_worker.cancel(self._tree_request[0])
        self._tree_request=None

    def _poll_tree(self) -> None:
        if not self.tree_worker: return
        result=self.tree_worker.poll()
        if result is None: return
        request_id,payload=result; pending=self._tree_request
        if pending is None or pending[0]!=request_id: return
        self._tree_request=None
        _,files,expanded=pending
        if (files is not self.files or expanded!=frozenset(self.memories[Tile.FILESYSTEM].expanded)
                or self._active_state().github is not None or self._closing or self._shutting_down):
            self.invalidate(); return
        if isinstance(payload,str):
            self.tree_cache=[];self.status('Filesystem scan failed: '+payload,True);return
        self.tree_cache,diagnostics=payload
        if diagnostics:
            self.diagnostics.extend(diagnostics);self.status('Filesystem: '+diagnostics[0],True)
        self.invalidate()

    def tree_rows(self) -> list[tuple[Path | PurePosixPath,int,bool,bool]]:
        if self.tree_cache is not None: return self.tree_cache
        rows=[]; expanded=self.memories[Tile.FILESYSTEM].expanded
        loc=self._active_state().github
        if loc is not None:
            limits=set()
            def remote_visit(directory: str, depth: int) -> None:
                if depth>32:
                    limits.add('depth limit (32) reached; deeper listings were not inspected'); return
                if len(rows)>=20000:
                    limits.add('20,000-row limit reached; more entries may exist'); return
                listing=self.github.cached_directory_info(loc,directory,memory_only=True)
                if listing is None:
                    if self.github_worker:
                        self._load_github_directory(loc,directory)
                    return
                entries,api_limit_reached=listing
                if api_limit_reached:
                    limits.add('1,000-entry GitHub directory limit reached; more entries may exist')
                for entry in entries:
                    # A recursive child can fill the shared row budget. Check
                    # again before the next sibling, including at every parent.
                    if len(rows)>=20000:
                        limits.add('20,000-row limit reached; more entries may exist'); return
                    path=PurePosixPath('/')/entry.path
                    rows.append((path,depth,entry.directory,False))
                    if entry.directory and self._tree_key(path,loc) in expanded:
                        remote_visit(entry.path,depth+1)
            remote_visit('',0)
            self.tree_cache=rows
            if limits:
                message='GitHub tree: '+' · '.join(sorted(limits,reverse=True))
                if message not in self.diagnostics: self.diagnostics.append(message)
                self.status(message,True)
            return rows
        if self.tree_worker:
            if self._closing or self._shutting_down: return []
            frozen=frozenset(expanded);pending=self._tree_request
            if pending is None or pending[1] is not self.files or pending[2]!=frozen:
                if pending: self.tree_worker.cancel(pending[0])
                request_id=uuid.uuid4().hex
                self._tree_request=(request_id,self.files,frozen)
                self.tree_worker.request(request_id,self.files,frozen)
            return []
        # Explicit snapshots and headless callers retain deterministic reads.
        self.tree_cache,diagnostics=scan_filesystem_tree(self.files,frozenset(expanded))
        self.diagnostics.extend(diagnostics)
        return self.tree_cache

    def selected_path(self) -> Path | PurePosixPath | None:
        rows=self.tree_rows(); memory=self.memories[Tile.FILESYSTEM]
        if not rows: return None
        memory.row=max(0,min(len(rows)-1,memory.row)); return rows[memory.row][0]

    def tree_activate(self, row: int | None = None, toggle_only: bool = False) -> None:
        rows=self.tree_rows()
        if not rows: return
        memory=self.memories[Tile.FILESYSTEM]
        if row is not None: memory.row=max(0,min(len(rows)-1,row))
        p,depth,isdir,symlink=rows[max(0,min(len(rows)-1,memory.row))]
        if symlink: self.status('Symlink/junction targets are not opened.',True); return
        loc=self._active_state().github
        if isdir:
            key=self._tree_key(p)
            if loc is not None and key not in memory.expanded:
                relative=p.relative_to(PurePosixPath('/')).as_posix()
                if self.github.cached_directory(loc,relative,memory_only=True) is None:
                    self._load_github_directory(loc,relative,expand=True); return
            if key in memory.expanded: memory.expanded.remove(key)
            else: memory.expanded.add(key)
            self._invalidate_tree()
        elif not toggle_only:
            if loc is not None:
                relative=p.relative_to(PurePosixPath('/')).as_posix()
                self.open_github_location(replace(loc,path=relative,directory=False,fragment=''))
            else: self.open_path(p)

    def contents_rows(self) -> list[Heading]:
        if self.parsed.generation!=self.doc.generation: return []
        needle=self.memories[Tile.CONTENTS].filter.casefold(); rows=[]; hidden_level=7
        for h in self.parsed.headings:
            if needle:
                if needle in h.title.casefold(): rows.append(h)
                continue
            if h.level<=hidden_level: hidden_level=7
            if hidden_level<7: continue
            rows.append(h)
            if h.slug in self.contents_collapsed: hidden_level=h.level
        return rows

    def go_source(self, line: int, preserve_selection: bool = False, focus: bool = True) -> None:
        line=max(0,min(self.doc.line_count-1,line))
        if not preserve_selection or not self.doc.selection:
            self.doc.move_to(self.doc.line_start(line))
        self.memories[Tile.EDIT].scroll=max(0,line-2)
        self.memories[Tile.VIEW].scroll=self.preview.source_to_row(line)
        if focus: self.set_layout('focus',Tile.EDIT)
        if preserve_selection and self.doc.selection:
            # Revealing a preview block deliberately preserves a selection
            # elsewhere; returning focus must not undo that requested scroll.
            self._active_state().reveal_caret=False
        else: self.ensure_caret_visible()
        self.invalidate()

    def request_fragment(self, slug: str) -> None:
        """Resolve a fragment after a valid preview, without parsing in input handlers."""
        current=(self.preview.generation==self.doc.generation and
                 self.preview.width==self.preview_width and self.preview.ascii_only==self.config.ascii)
        if current:
            self._pending_fragment=None; self.jump_anchor(slug); return
        if not self.worker:
            self.parse_sync(); self.jump_anchor(slug); return
        self._pending_fragment=(self.active_document_id,self.doc,self.doc.generation,
                                self.files,self.doc.cursor,self.doc.anchor,self.layout.focus,
                                tuple(overlay.tag for overlay in self.overlays),slug)
        self.status('Preparing heading navigation…')
        self._request_preview()

    def _fragment_is_current(self) -> bool:
        if not self._pending_fragment: return False
        ident,doc,generation,files,cursor,anchor,focus,overlays,_=self._pending_fragment
        return (ident==self.active_document_id and doc is self.doc and generation==self.doc.generation
                and files is self.files and cursor==self.doc.cursor and anchor==self.doc.anchor
                and focus==self.layout.focus and overlays==tuple(overlay.tag for overlay in self.overlays))

    def _complete_pending_fragment(self) -> None:
        pending=self._pending_fragment
        current=self._fragment_is_current(); self._pending_fragment=None
        if pending and current: self.jump_anchor(pending[-1])

    def jump_anchor(self, slug: str) -> None:
        slug=slug.lstrip('#')
        if slug in self.preview.anchors:
            row=self.preview.anchors[slug]; self.memories[Tile.VIEW].scroll=row
            self.go_source(self.preview.rows[row].start,focus=False)
            self.set_layout('focus',Tile.VIEW)
        else: self.status('Heading target not found: '+slug,True)

    def activate_link(self, url: str) -> None:
        if self.preview.generation!=self.doc.generation:
            self.status('Preview is updating; link activation is temporarily held.'); return
        state=self._active_state()
        remote=resolve_github_link(state.github,url) if state.github is not None else parse_github_url(url)
        if remote is not None:
            if state.github is not None and remote.key==state.github.key:
                if remote.fragment: self.jump_anchor(remote.fragment)
                return
            self.open_github_location(remote); return
        target=classify_link(url,self.files,self.doc.path)
        if target.kind=='heading': self.request_fragment(target.value)
        elif target.kind=='local': self.open_path(target.value,target.fragment)
        else:
            self.confirm('Open external link?',target.value+'\nThe system browser will handle this address.',
                         [('Open',lambda:webbrowser.open(target.value,new=2)),('Cancel',None)],default=1)

    def ensure_caret_visible(self, *, viewport: Rect | None = None, sync_preview: bool = True) -> None:
        memory=self.memories[Tile.EDIT]
        rect=viewport if viewport is not None else self.geometry.contents.get(Tile.EDIT) if self.geometry else None
        height=rect.h if rect else 10; width=rect.w if rect else 40
        row=self.doc.row_of()
        if row<memory.scroll: memory.scroll=row
        elif row>=memory.scroll+max(1,height): memory.scroll=max(0,row-max(1,height)+1)
        offset=self.doc.cursor-self.doc.line_start(row)
        col=self.doc.column_of(row,offset,self.config.ascii,self.config.get('input','tab_size'))
        gutter=min(len(str(self.doc.line_count))+2,max(0,width//3))
        free=max(1,width-gutter)
        if col<memory.scroll_x: memory.scroll_x=col
        elif col>=memory.scroll_x+free: memory.scroll_x=max(0,col-free+1)
        memory.scroll=max(0,min(memory.scroll,self.doc.line_count-1))
        if sync_preview and self.preview.generation==self.doc.generation:
            self.memories[Tile.VIEW].scroll=self.preview.source_to_row(row)

    def accept_preview(self, generation: int, width: int, result: Any,
                       document_id: str | None = None) -> bool:
        state=self._state_by_id(document_id or self.active_document_id)
        if state is None or generation!=state.doc.generation: return False
        active=state.id==self.active_document_id
        if active:
            if width!=self.preview_width: return False
        elif state.requested_parse!=(generation,width):
            return False
        if isinstance(result,str):
            if active:
                self._pending_fragment=None; self.status('Preview failed: '+result,True)
            else: state.requested_parse=None
            return False
        parsed,preview=result
        if (parsed.generation!=generation or preview.generation!=generation or preview.width!=width
            or preview.ascii_only!=self.config.ascii):
            return False
        if active:
            self.parsed,self.preview=parsed,preview
            self.requested_parse=(generation,width)
            self._view_links=[]; self._selected_link=-1
            self.memories[Tile.VIEW].scroll=min(self.memories[Tile.VIEW].scroll,max(0,len(preview.rows)-1))
            self._complete_pending_fragment()
            self.invalidate()
        else:
            # Keep a completed inactive document useful without publishing its
            # source map, links or headings into the current document.
            state.parsed,state.preview=parsed,preview
            state.view_links=[]; state.selected_link=-1
            memory=state.memories[Tile.VIEW]
            memory.scroll=min(memory.scroll,max(0,len(preview.rows)-1))
        return True

    def parse_sync(self, width: int | None = None) -> None:
        self.preview_width=max(1,width or self.preview_width)
        parsed=(self.parsed if self.parsed.generation==self.doc.generation else
                MarkdownEngine().parse(self.doc.text,self.doc.generation))
        self.accept_preview(self.doc.generation,self.preview_width,
                            (parsed,make_preview_layout(parsed,self.preview_width,self.config.ascii)))

    def _request_preview(self) -> None:
        if not self.worker: return
        desired=(self.doc.generation,self.preview_width)
        parsed=self.parsed if self.parsed.generation==self.doc.generation else None
        self.worker.request(self.active_document_id,self.doc.text,*desired,self.config.ascii,parsed=parsed)
        self.requested_parse=desired

    # -------------------------------------------------------------------------
    # Command definitions and shared keyboard/menu/pointer actions
    # -------------------------------------------------------------------------
    def _register_commands(self) -> None:
        r=self.registry
        r.add('file.new','New document',lambda p:self.new_document(),['c-n'],'File')
        r.add('file.open','Open file or GitHub URL…',lambda p:self.request_workspace_text('Open file / GitHub URL','',self.open_target,'Local path or HTTPS GitHub Markdown URL.'),['c-o'],'File')
        r.add('file.open_github','Open GitHub Markdown URL…',lambda p:self.request_workspace_text('GitHub Markdown URL','',self.open_target,'Public repository, directory or .md file URL.'),[],'File')
        r.add('file.arm_drop','Arm next file-path paste',lambda p:self.arm_path_paste(),['f9'],'File')
        r.add('file.save','Save',lambda p:self.save(),['c-s'],'File')
        r.add('file.save_all','Save all changed documents',lambda p:self.save_all(),[],'File')
        r.add('file.save_as','Save As…',lambda p:self.save(True),['f4'],'File')
        r.add('file.local_copy','Create editable local copy',lambda p:self.copy_github_to_local(),[],'File')
        # Compatibility alias retained for existing configs; MDBM-002 exposes
        # document.* as the stable navigation command namespace.
        r.add('file.close','Close document',lambda p:self.close_document(),[],'File','Ctrl+P → Close document',False)
        r.add('document.close','Close document',lambda p:self.close_document(str(p) if p else None),[],'File')
        r.add('document.next','Next document',lambda p:self.cycle_document(1),[],'Navigate')
        r.add('document.previous','Previous document',lambda p:self.cycle_document(-1),[],'Navigate')
        r.add('document.switch','Switch document…',lambda p:self.choose_document(),['c-b'],'Navigate')
        r.add('document.search','Search open documents…',lambda p:self.request_text(
            'Search open documents',getattr(self,'document_search_term',''),self.search_documents,
            'Case-sensitive literal text in all open buffers, including unsaved edits. Up to 200 results.'),[],'Navigate')
        r.add('document.search_result','Reveal search result',lambda p:self.reveal_document_match(p),[],
              'Navigate','Search open documents → Enter',False)
        r.add('document.activate','Activate document',lambda p:self.activate_document(str(p)),[],'Navigate','Tab strip click',False)
        r.add('file.root','Change workspace root…',lambda p:self.request_text('Workspace root',str(self.files.root),lambda v:self.change_root(Path(v).expanduser())),[],'File')
        r.add('file.mkdir','New directory…',lambda p:self.request_workspace_text('New directory','new-folder',lambda v:(self._require_local_tree(),self.files.mkdir(v),self.refresh_tree())),[],'File')
        r.add('file.rename','Rename / move selected item…',lambda p:self.rename_selected(),['f2'],'File')
        r.add('file.trash','Trash selected item…',lambda p:self.trash_selected(),[],'File')
        r.add('recovery.inventory','Recovery inventory…',lambda p:self.show_recovery_inventory(
            *(p if isinstance(p,tuple) and len(p)==2 else (int(p or 0),))),[],'File')
        r.add('recovery.inspect','Inspect recovery snapshot',lambda p:self.inspect_recovery(str(p)),[],'File','Recovery inventory → Enter',False)
        r.add('recovery.cleanup','Reclaim unreferenced recovery content',lambda p:self.cleanup_recovery(),[],'File')
        r.add('file.quit','Quit',lambda p:self.request_quit(),['c-q'],'File')
        r.add('edit.undo','Undo',lambda p:self.doc.undo(),['c-z'],'Edit')
        r.add('edit.redo','Redo',lambda p:self.doc.redo(),['c-y'],'Edit')
        r.add('edit.copy','Copy selection',lambda p:self.copy_selection(),['c-c'],'Edit')
        r.add('edit.cut','Cut selection',lambda p:self.copy_selection(True),['c-x'],'Edit')
        r.add('edit.paste','Paste application clipboard',lambda p:self.doc.insert(self.clipboard),['c-v'],'Edit')
        r.add('edit.select_all','Select all',lambda p:self.select_all(),['c-a'],'Edit')
        r.add('edit.find','Find…',lambda p:self.request_document_text('Find',self.search_term,self.begin_find),['c-f'],'Edit')
        r.add('edit.find_next','Find next',lambda p:self.find_next(),['f3'],'Edit')
        r.add('edit.find_previous','Find previous',lambda p:self.find_next(True),['f7'],'Edit')
        r.add('edit.replace','Replace…',lambda p:self.replace_dialog(),['f6','c-r'],'Edit')
        r.add('edit.goto','Go to line / column…',lambda p:self.request_document_text('Go to line[:column]',str(self.doc.row_of()+1),self.goto_text),['c-g'],'Navigate')
        r.add('edit.insert_tab','Insert a tab character',lambda p:self.doc.insert('\t'),[],'Edit')
        r.add('edit.profile','Toggle Standard / Vim profile',lambda p:self.toggle_profile(),[],'Edit')
        r.add('tile.next','Next tile',lambda p:self.focus_next(1),['tab'],'Tile')
        r.add('tile.previous','Previous tile',lambda p:self.focus_next(-1),['s-tab'],'Tile')
        r.add('tile.restore','Restore all tiles',lambda p:self.set_layout('restore'),['c-t'],'Tile')
        r.add('tile.switch_left','Switch Filesystem / Contents',lambda p:self.set_layout('switch-left'),['escape l'],'Tile')
        r.add('tile.swap','Swap View and Edit',lambda p:self.set_layout('swap'),['escape w'],'Tile')
        r.add('tile.hide','Hide focused tile',lambda p:self.set_layout('hide',Tile(p) if p else self.layout.focus),[],'Tile')
        r.add('tile.maximize','Maximize / restore focused tile',lambda p:self.toggle_maximize(Tile(p) if p else None),['escape m'],'Tile')
        r.add('workspace.choose','Choose workspace preset…',lambda p:self.choose_workspace(),[],'Tile')
        r.add('workspace.save','Save current workspace as…',lambda p:self.request_text(
            'Save workspace preset','',self.save_workspace,'Name this tile layout. Up to eight custom workspaces; document contents are not included.'),[],'Tile')
        r.add('workspace.remove','Remove saved workspace…',lambda p:self.choose_workspace_to_remove(),[],'Tile')
        r.add('workspace.apply','Apply workspace preset',lambda p:self.apply_workspace(str(p)),[],
              'Tile','Workspace presets → Enter',False)
        r.add('workspace.remove_item','Remove selected workspace',lambda p:self.remove_workspace(str(p)),[],
              'Tile','Remove saved workspace → Enter',False)
        r.add('tile.toggle_left','Show / hide left column',lambda p:self.set_layout('left_visible'),[],'Tile')
        r.add('tile.toggle_right','Show / hide right column',lambda p:self.set_layout('right_visible'),[],'Tile')
        r.add('tile.toggle_edit','Show / hide Edit',lambda p:self.set_layout('edit_visible'),[],'Tile')
        r.add('tile.toggle_view','Show / hide View',lambda p:self.set_layout('view_visible'),[],'Tile')
        for index,tile in enumerate(Tile,1):
            r.add('tile.'+tile.value,'Focus '+tile.value.title(),lambda p,t=tile:self.set_layout('focus',t),[f'escape {index}'],'Tile')
        r.add('layout.narrow_left','Narrow left column',lambda p:self.adjust_split('left_ratio',-.03),['escape ['],'Tile')
        r.add('layout.widen_left','Widen left column',lambda p:self.adjust_split('left_ratio',.03),['escape ]'],'Tile')
        r.add('layout.shrink_view','Shrink View',lambda p:self.adjust_split('view_ratio',-.03),['escape -'],'Tile')
        r.add('layout.grow_view','Grow View',lambda p:self.adjust_split('view_ratio',.03),['escape ='],'Tile')
        r.add('navigate.refresh','Refresh filesystem / GitHub document',lambda p:self.refresh_tree(),['f5'],'Navigate')
        r.add('github.refresh','Refresh current GitHub document',lambda p:self.refresh_github(),[],'Navigate')
        r.add('github.browse_root','Browse current GitHub repository',lambda p:self.browse_github_root(),[],'Navigate')
        r.add('navigate.contents_filter','Filter Contents…',lambda p:self.request_text('Filter Contents',self.memories[Tile.CONTENTS].filter,self.filter_contents),[],'Navigate')
        r.add('navigate.next_link','Select next preview link',lambda p:self.select_link(1),[],'Navigate')
        r.add('navigate.previous_link','Select previous preview link',lambda p:self.select_link(-1),[],'Navigate')
        r.add('navigate.follow_link','Follow selected preview link',lambda p:self.follow_selected_link(),[],'Navigate')
        r.add('theme.choose','Choose theme…',lambda p:self.choose_theme(),[],'Theme')
        r.add('theme.appearance','Appearance and accessibility…',lambda p:self.choose_appearance(),[],'Theme')
        r.add('theme.appearance_apply','Apply appearance preview',lambda p:self.apply_appearance(),[],
              'Theme','Appearance → Apply appearance',False)
        r.add('theme.minimal','Embedded safe theme',lambda p:self.set_theme('minimal'),[],'Theme')
        r.add('theme.motion','Cycle motion intensity',lambda p:self.cycle_motion(),[],'Theme')
        r.add('theme.immersive','Toggle behind-content art',lambda p:self.toggle_appearance('immersive'),[],'Theme')
        r.add('theme.high_contrast','Toggle high contrast',lambda p:self.toggle_accessibility('high_contrast'),[],'Theme')
        r.add('theme.reduced_motion','Toggle reduced motion',lambda p:self.toggle_accessibility('reduced_motion'),[],'Theme')
        r.add('theme.ascii','Toggle ASCII-only display',lambda p:self.toggle_accessibility('ascii_only'),[],'Theme')
        r.add('theme.colour_depth','Cycle colour depth',lambda p:self.cycle_colour_depth(),[],'Theme')
        r.add('theme.spacing','Cycle outer spacing',lambda p:self.cycle_spacing(),[],'Theme')
        r.add('script.choose','Choose allowlisted script…',lambda p:self.open_menu('Scripts'),[],'Scripts')
        r.add('script.cancel','Cancel running script',lambda p:self.cancel_script(),[],'Scripts')
        r.add('help.shortcuts','Keyboard and mouse guide',lambda p:self.info('MDBM guide',HELP_TEXT),['f1'],'Help')
        r.add('help.diagnostics','Diagnostics',lambda p:self.info('Diagnostics',self.diagnostics_text()),[],'Help')
        r.add('help.about','About MDBM',lambda p:self.info('About MDBM',f'MDBM {VERSION}\nSingle runtime source: mdbm.py\nThemes are data, never code.\nSee docs/IMPLEMENTATION_REPORT.md for tested scope.'),[],'Help')
        r.add('command.palette','Command palette',lambda p:self.open_palette(),['c-p'],'Help')
        r.add('menu.ribbon','Activate ribbon',lambda p:self.activate_ribbon(),['f10'],'Help')
        for name,key in (('File','f'),('Edit','e'),('Tile','t'),('Navigate','n'),('Theme','h'),('Scripts','s'),('Help','?')):
            r.add('menu.'+name.lower(),'Open '+name+' menu',lambda p,n=name:self.open_menu(n),['escape '+key],'Help',visible=False)
        directions={'left':'left','right':'right','up':'up','down':'down','home':'home','end':'end',
                    'pageup':'pageup','pagedown':'pagedown','top':'c-home','bottom':'c-end',
                    'word-left':'c-left','word-right':'c-right'}
        for direction,key in directions.items():
            r.add('navigate.'+direction.replace('-','_'),'Move '+direction,
                  lambda p,d=direction:self.navigate(d),[key],'Navigate',visible=False)
        for direction in ('left','right','up','down','home','end'):
            r.add('edit.select_'+direction,'Extend selection '+direction,
                  lambda p,d=direction:self.move_doc(d,True),['s-'+direction],'Edit',visible=False)
        r.add('edit.backspace','Backspace',lambda p:self.doc.delete(True),['backspace'],'Edit',visible=False)
        r.add('edit.delete','Delete',lambda p:self.delete_action(),['delete'],'Edit',visible=False)
        r.add('input.enter','Activate / newline',lambda p:self.enter_action(),['enter'],'Navigate',visible=False)
        r.add('input.escape','Dismiss / cancel one layer',lambda p:self.escape(),['escape'],'Help',visible=False)
        # Explicit input commands carry coordinate payloads. Keyboard equivalents
        # are actual navigation/menus, not fictitious unparameterized palette entries.
        r.add('edit.point','Place caret',lambda p:self.edit_point(p),[],keyboard='Arrows / Ctrl+G',visible=False)
        r.add('tree.point','Select filesystem row',lambda p:self.tree_point(p),[],keyboard='Filesystem Up/Down',visible=False)
        r.add('tree.toggle','Expand filesystem row',lambda p:self.tree_activate(p['row'],True),[],keyboard='Filesystem Left/Right',visible=False)
        r.add('contents.point','Reveal heading source',lambda p:self.contents_point(p),[],keyboard='Contents Up/Down, Enter',visible=False)
        r.add('contents.toggle','Expand heading',lambda p:self.contents_toggle(p['row']),[],keyboard='Contents Left/Right',visible=False)
        r.add('view.point','Reveal preview source',lambda p:self.view_point(p),[],keyboard='Ctrl+G / Contents Enter',visible=False)
        r.add('view.link','Activate preview link',lambda p:self.activate_link(p['url']),[],keyboard='Navigate → Follow selected preview link',visible=False)
        r.add('tile.border','Focus / tile context menu',lambda p:self.border_point(p),[],keyboard='Alt+1..4 / Tile menu',visible=False)
        r.add('tile.context','Tile context menu',lambda p:self.tile_context(Tile(p) if p else self.layout.focus),[],keyboard='Tile menu / Ctrl+P → Tile context menu')
        r.add('layout.capture','Begin split resize',lambda p:self.begin_resize(p),[],keyboard='Alt+[ / Alt+] / Alt+- / Alt+=',visible=False)
        r.add('input.drag','Captured pointer motion',lambda p:self.drag(p),[],keyboard='Shift+Arrows / split-size commands',visible=False)
        r.add('input.release','Commit captured pointer',lambda p:self.release(p),[],keyboard='Split-size commands commit immediately',visible=False)
        r.add('tile.scroll','Scroll tile',lambda p:self.scroll_tile(Tile(p['tile']),p['delta']),[],keyboard='PageUp/PageDown / Up/Down',visible=False)
        r.add('overlay.row','Activate overlay row',lambda p:self.overlay_row(p),[],keyboard='Overlay Up/Down, Enter',visible=False)
        r.add('overlay.accept','Accept dialog',lambda p:self.overlay_accept(p.get('tag') if isinstance(p,dict) else None),[],keyboard='Enter',visible=False)
        r.add('overlay.cancel','Cancel dialog',lambda p:self.overlay_cancel(p.get('tag') if isinstance(p,dict) else None),[],keyboard='Escape',visible=False)
        r.add('overlay.action','Choose confirmation action',lambda p:self.overlay_action(p),[],keyboard='Left/Right, Enter',visible=False)
        r.add('overlay.field','Place dialog caret',lambda p:self.overlay_field(p),[],keyboard='Dialog Left/Right/Home/End',visible=False)
        r.add('script.run','Run allowlisted script',lambda p:self.script_arguments(Path(p)),[],keyboard='Scripts menu',visible=False)
        for i in range(1,9):
            r.add(f'cue.user-{i}',f'Visual cue {i}',lambda p,n=i:self.emit(f'user-{n}'),[],'Theme')

    def adjust_split(self, axis: str, amount: float) -> None:
        self.set_layout(axis,getattr(self.layout,axis)+amount); self.resize_commits+=1

    def copy_selection(self, cut: bool = False) -> None:
        if cut and self.doc.readonly: raise MDBMError('GitHub documents are read-only.')
        text=self.doc.selected_text()
        if not text: self.status('No editor selection to copy.'); return
        self.clipboard=text
        if cut: self.doc.insert('')
        self.status(f'{"Cut" if cut else "Copied"} {len(text)} characters to the application clipboard.')

    def select_all(self) -> None:
        self.doc.anchor=0; self.doc.cursor=len(self.doc.text); self.ensure_caret_visible()

    def begin_find(self, value: str) -> None:
        self.search_term=value
        if not self.doc.find(value): self.status('Text not found.',True)
        else: self.set_layout('focus',Tile.EDIT); self.ensure_caret_visible()

    def find_next(self, reverse: bool = False) -> None:
        if not self.search_term: self.dispatch('edit.find'); return
        start=self.doc.selection[0] if reverse and self.doc.selection else self.doc.cursor
        if not self.doc.find(self.search_term,reverse,start): self.status('Text not found.',True)
        else: self.set_layout('focus',Tile.EDIT); self.ensure_caret_visible()

    def replace_dialog(self) -> None:
        if self.doc.readonly: raise MDBMError('GitHub documents are read-only.')
        state=self._active_state(); doc=state.doc; generation=doc.generation
        def require_source() -> None:
            # A background Save conflict may activate a different tab above
            # this dialog. Cancelling that conflict must not redirect Replace.
            if (self._closing or self._shutting_down or self._state_by_id(state.id) is not state
                    or state.doc is not doc or self.doc is not doc or doc.generation!=generation):
                raise MDBMError('The document changed; start Replace again.')
        def have_needle(needle: str) -> None:
            require_source()
            if not needle: self.status('Find text must not be empty.',True); return
            self.search_term=needle
            def have_replacement(value: str) -> None:
                require_source()
                self.search_replacement=value
                plan=None; failure=''
                try:
                    plan=doc._plan_replace_all(needle,value)
                    count,start,end,inserted=plan
                    size=(end-start+len(inserted))*4+128 if end>start or inserted else 0
                    if size>MAX_UNDO_BYTES:
                        detail='Replace all cannot be undone and clears existing undo history.'
                        label='Replace all (no Undo)'
                    else:
                        detail='Replacement can be undone.' if size else 'Replace all makes no text change.'
                        label='Replace all'
                except MDBMError as exc:
                    count=doc.text.count(needle); failure=str(exc)
                    detail='Replace all is unavailable: '+failure; label='Replace all (unavailable)'
                def one() -> None:
                    require_source()
                    if not doc.selection or doc.selected_text()!=needle:
                        if not doc.find(needle): self.status('Text not found.'); return
                    doc.insert(value); self.requested_parse=None; self.ensure_caret_visible()
                def all_() -> None:
                    require_source()
                    if plan is None: raise MDBMError(failure)
                    if count: doc.replace_range(plan[1],plan[2],plan[3],cursor=0)
                    self.requested_parse=None; self.ensure_caret_visible(); self.status(f'Replaced {count} occurrences.')
                self.confirm('Replace',f'{count} literal occurrence(s). '+detail,
                             [('Replace next',one),(label,all_),('Cancel',None)],default=2)
            self.request_text('Replace with',self.search_replacement,have_replacement)
        self.request_text('Find text to replace',self.search_term,have_needle)

    def goto_text(self, value: str) -> None:
        match=re.fullmatch(r'\s*([1-9][0-9]*)(?:\s*:\s*([1-9][0-9]*))?\s*',value)
        if not match: raise MDBMError('Use line or line:column, counting from 1.')
        row=max(0,min(self.doc.line_count-1,int(match[1])-1)); column=int(match[2] or 1)-1
        self.doc.move_to(self.doc.line_start(row)+self.doc.cell_offset(row,column,self.config.ascii,self.config.get('input','tab_size')))
        self.set_layout('focus',Tile.EDIT); self.ensure_caret_visible()

    def move_doc(self, direction: str, selecting: bool = False) -> None:
        self.set_layout('focus',Tile.EDIT)
        rect=self.geometry.contents.get(Tile.EDIT) if self.geometry else None
        self.doc.move(direction,selecting,self.config.ascii,self.config.get('input','tab_size'),max(1,rect.h-1) if rect else 10)
        self.ensure_caret_visible()

    def navigate(self, direction: str) -> None:
        tile=self.layout.focus
        if tile==Tile.EDIT: self.move_doc(direction,self.config.get('input','profile')=='vim' and self.vim_mode=='visual'); return
        if tile==Tile.VIEW:
            amount={'up':-1,'down':1,'pageup':-10,'pagedown':10,'home':-10**8,'top':-10**8,'end':10**8,'bottom':10**8}.get(direction)
            if amount is not None: self.scroll_tile(tile,amount)
            elif direction in ('left','right'): self.select_link(-1 if direction=='left' else 1)
            return
        rows=self.tree_rows() if tile==Tile.FILESYSTEM else self.contents_rows()
        memory=self.memories[tile]
        if not rows: return
        memory.row=max(0,min(len(rows)-1,memory.row))
        if direction in ('up','down','pageup','pagedown','home','end','top','bottom'):
            amount={'up':-1,'down':1,'pageup':-10,'pagedown':10,'home':-10**8,'top':-10**8,'end':10**8,'bottom':10**8}[direction]
            memory.row=max(0,min(len(rows)-1,memory.row+amount)); self.ensure_row_visible(tile,len(rows)); return
        if tile==Tile.FILESYSTEM:
            p,depth,isdir,symlink=rows[memory.row]; key=self._tree_key(p)
            if direction=='right' and isdir and key not in memory.expanded: self.tree_activate(toggle_only=True)
            elif direction=='left':
                if key in memory.expanded: memory.expanded.remove(key); self._invalidate_tree()
                else:
                    for i in range(memory.row-1,-1,-1):
                        if rows[i][1]<depth: memory.row=i; break
        elif tile==Tile.CONTENTS:
            h=rows[memory.row]
            if direction=='right' and h.slug in self.contents_collapsed:
                self.contents_collapsed.remove(h.slug); self._contents_navigation_serial+=1
            elif direction=='left':
                if h.slug not in self.contents_collapsed and any(x.level>h.level for x in rows[memory.row+1:memory.row+2]):
                    self.contents_collapsed.add(h.slug); self._contents_navigation_serial+=1
                else:
                    for i in range(memory.row-1,-1,-1):
                        if rows[i].level<h.level: memory.row=i; break
        if direction in ('left','right'): self.ensure_row_visible(tile,len(rows))

    def ensure_row_visible(self, tile: Tile, count: int) -> None:
        memory=self.memories[tile]; rect=self.geometry.contents.get(tile) if self.geometry else None
        height=max(1,rect.h if rect else 8)
        if memory.row<memory.scroll: memory.scroll=memory.row
        elif memory.row>=memory.scroll+height: memory.scroll=memory.row-height+1
        memory.scroll=max(0,min(memory.scroll,max(0,count-height)))

    def enter_action(self) -> None:
        if self.layout.focus==Tile.EDIT: self.doc.insert('\n')
        elif self.layout.focus==Tile.FILESYSTEM: self.tree_activate()
        elif self.layout.focus==Tile.CONTENTS:
            rows=self.contents_rows()
            if rows: self.go_source(rows[min(len(rows)-1,self.memories[Tile.CONTENTS].row)].source_line)
        else: self.follow_selected_link()

    def delete_action(self) -> None:
        if self.layout.focus==Tile.FILESYSTEM: self.trash_selected()
        elif self.layout.focus==Tile.EDIT: self.doc.delete()

    def refresh_tree(self) -> None:
        state=self._active_state()
        if state.github is None:
            self._invalidate_tree(); self.invalidate(); return
        self.refresh_github()
        if self.layout.focus==Tile.FILESYSTEM:
            rows=self.tree_rows()
            if rows:
                selected=rows[min(len(rows)-1,self.memories[Tile.FILESYSTEM].row)]
                if selected[2]:
                    self._load_github_directory(state.github,
                        selected[0].relative_to(PurePosixPath('/')).as_posix(),refresh=True)

    def refresh_github(self) -> None:
        state=self._active_state()
        if state.github is None:
            self.status('Current document is local; use F5 to refresh its filesystem.',True); return
        self.open_github_location(state.github,refresh=True,focus_view=False)

    def browse_github_root(self) -> None:
        loc=self._active_state().github
        if loc is None: raise MDBMError('Open a GitHub Markdown document first.')
        self.open_github_location(replace(loc,path='',directory=True,fragment=''))

    def _require_local_tree(self) -> None:
        if self._active_state().github is not None:
            raise MDBMError('GitHub repository tree is read-only; local filesystem changes are blocked.')

    def filter_contents(self, value: str) -> None:
        memory=self.memories[Tile.CONTENTS]; memory.filter=value; memory.row=memory.scroll=0
        self.set_layout('focus',Tile.CONTENTS)

    def rename_selected(self) -> None:
        self._require_local_tree()
        src=self.selected_path()
        if src is None: self.status('No filesystem item selected.'); return
        files=self.files
        initial=str(src.relative_to(files.root))
        def perform(value: str) -> None:
            if self.files is not files: raise MDBMError('The workspace changed; start this move again.')
            self._require_local_tree()
            destination=files.resolve(value)
            if (self._save_in_progress(src) or self._save_in_progress(destination)
                    or self._open_in_progress(src) or self._open_in_progress(destination)):
                raise MDBMError('Finish pending file operations before moving this item.')
            affected=[state for state in self.documents if state.doc.path is not None and
                      (state.doc.path==src or state.doc.path.is_relative_to(src))]
            affected_ids={state.id for state in affected}
            for state in self.documents:
                if state.id in affected_ids or state.doc.path is None: continue
                path=state.doc.path
                if path==destination or path.is_relative_to(destination) or destination.is_relative_to(path):
                    raise MDBMError('That destination belongs to another open document.')
            before={state.id:files.fingerprint(state.doc.path) for state in affected}
            baselines={state.id:state.doc.fingerprint for state in affected}
            dst=self.files.move(src,value)
            for state in affected:
                assert state.doc.path is not None
                relative=state.doc.path.relative_to(src)
                state.doc.path=dst/relative if relative.parts else dst
                if before[state.id]==baselines[state.id]:
                    state.doc.fingerprint=self.files.fingerprint(state.doc.path)
            self.refresh_tree(); self.status('Moved to '+str(dst.relative_to(self.files.root)))
        self.request_text('Rename / move',initial,perform,'Destination relative to workspace; existing targets are not overwritten.')

    def trash_selected(self) -> None:
        self._require_local_tree()
        path=self.selected_path()
        if path is None: self.status('No filesystem item selected.'); return
        files=self.files
        def affected() -> list[OpenDocumentState]:
            return [state for state in self.documents if state.doc.path is not None and
                    (state.doc.path==path or state.doc.path.is_relative_to(path))]
        def actual() -> None:
            if self.files is not files: raise MDBMError('The workspace changed; start this trash operation again.')
            self._require_local_tree()
            if self._save_in_progress(path) or self._open_in_progress(path):
                raise MDBMError('Finish pending file operations before moving this item to trash.')
            files.trash(path)
            self._drop_document_states([state.id for state in affected()])
            self.refresh_tree(); self.status('Moved to system trash.')
        def confirmed() -> None:
            self._guard_document_set(affected,actual)
        self.confirm('Move to trash?',display_text(path)+'\nNo permanent-delete fallback is used.',
                     [('Trash',confirmed),('Cancel',None)],default=1)

    def select_link(self, direction: int) -> None:
        links=[]; seen=set()
        for row in self.preview.rows:
            for span in row.spans:
                if span.link and span.link not in seen: links.append(span.link); seen.add(span.link)
        self._view_links=links
        if not links: self.status('No links in the current preview.'); return
        self._selected_link=(self._selected_link+direction)%len(links)
        selected=links[self._selected_link]
        for index,row in enumerate(self.preview.rows):
            if any(s.link==selected for s in row.spans): self.memories[Tile.VIEW].scroll=index; break
        self.set_layout('focus',Tile.VIEW); self.status('Selected link: '+selected)

    def follow_selected_link(self) -> None:
        if self.preview.generation!=self.doc.generation: self.status('Wait for the current preview before following a link.'); return
        if not self._view_links:
            self._selected_link=-1; self.select_link(1)
        if self._view_links: self.activate_link(self._view_links[self._selected_link%len(self._view_links)])

    def scroll_tile(self, tile: Tile, delta: int) -> None:
        memory=self.memories[tile]
        rect=self.geometry.contents.get(tile) if self.geometry else None
        height=max(1,rect.h if rect else 1)
        count=self.doc.line_count if tile==Tile.EDIT else len(self.preview.rows) if tile==Tile.VIEW else len(self.tree_rows()) if tile==Tile.FILESYSTEM else len(self.contents_rows())
        memory.scroll=max(0,min(max(0,count-height),memory.scroll+int(delta)))
        self.invalidate()

    def toggle_profile(self) -> None:
        profile='vim' if self.config.get('input','profile')=='standard' else 'standard'
        self._vim_pending=''
        self.config.data['input']['profile']=profile; self.vim_mode='normal' if profile=='vim' else 'insert'
        self.emit('mode-change'); self.status('Keyboard profile: '+profile)

    def set_theme(self, tid: str, commit: bool = True) -> None:
        if tid not in self.catalog.compiled: raise ThemeError('Theme is unavailable or invalid.')
        self.theme=self.catalog.compiled[tid]; self.painter=ThemePainter(self.theme)
        if commit: self._committed_theme_id=tid
        self.invalidate()

    def _appearance_preferences(self) -> dict[str,Any]:
        return {'motion':self.config.get('appearance','motion'),
                'immersive':self.config.get('appearance','immersive'),
                'colour_depth':self.config.get('capabilities','colour_depth'),
                'outer':list(self.config.get('artspace','outer')),
                **{key:self.config.get('accessibility',key)
                   for key in ('high_contrast','reduced_motion','ascii_only')}}

    def _restore_appearance(self, record: Any) -> None:
        # Session preferences are dynamic overrides; mdbm.conf remains read-only.
        if not isinstance(record,dict): return
        fields={'motion':('appearance',str),'immersive':('appearance',bool),
                'colour_depth':('capabilities',str),'high_contrast':('accessibility',bool),
                'reduced_motion':('accessibility',bool),'ascii_only':('accessibility',bool)}
        for key,(section,kind) in fields.items():
            value=record.get(key)
            if type(value) is not kind: continue
            if (section,key) in CHOICES and value not in CHOICES[section,key]: continue
            self.config.data[section][key]=value
        outer=record.get('outer')
        if isinstance(outer,list) and len(outer)==4 and all(type(v) is int and 0<=v<=40 for v in outer):
            self.config.data['artspace']['outer']=list(outer)

    def choose_appearance(self) -> None:
        if self._appearance_preview is not None: return
        self._appearance_preview=self._appearance_preferences()
        overlay=Overlay('settings','Appearance · live preview',
            message='Enter/click changes a setting · Apply keeps changes · Esc restores',
            cancel=self.cancel_appearance_preview)
        self.appearance_items(overlay); self.push_overlay(overlay)

    def appearance_items(self, overlay: Overlay) -> None:
        values=self._appearance_preferences()
        yes=lambda value:'On' if value else 'Off'
        spacing={0:'Compact',2:'Balanced',4:'Spacious'}.get(values['outer'][0],'Custom')
        if len(set(values['outer']))!=1: spacing='Custom'
        if spacing!='Custom': spacing+=' · '+str(values['outer'][0])+' cells'
        overlay.items=[
            MenuItem('High contrast: '+yes(values['high_contrast']),'theme.high_contrast'),
            MenuItem('Reduced motion: '+yes(values['reduced_motion']),'theme.reduced_motion'),
            MenuItem('Motion intensity: '+values['motion']+' · effective '+self.config.motion,'theme.motion'),
            MenuItem('ASCII display: '+yes(values['ascii_only']),'theme.ascii'),
            MenuItem('Colour depth: '+values['colour_depth']+' · effective '+self.config.depth,'theme.colour_depth'),
            MenuItem('Outer spacing: '+spacing,'theme.spacing'),
            MenuItem('Behind-content art: '+yes(values['immersive']),'theme.immersive'),
            MenuItem('Apply appearance','theme.appearance_apply'),
            MenuItem('Cancel preview','overlay.cancel')]

    def appearance_changed(self) -> None:
        for overlay in self.overlays:
            if overlay.kind=='settings': self.appearance_items(overlay)
        # Colour, contrast and motion change paint, not Markdown wrapping.
        # Track transitions, not just the completed layout: toggling ASCII on
        # and then cancelling while its reflow is pending must supersede that
        # request even if the old Unicode layout is still being displayed.
        if self._appearance_ascii_policy!=self.config.ascii:
            self._appearance_ascii_policy=self.config.ascii
            self.requested_parse=None
        self.invalidate()

    def cancel_appearance_preview(self) -> None:
        if self._appearance_preview is not None:
            self._restore_appearance(self._appearance_preview); self._appearance_preview=None
            self.appearance_changed()

    def apply_appearance(self) -> None:
        if self._appearance_preview is None: return
        self._appearance_preview=None
        if self.overlays and self.overlays[-1].kind=='settings': self.close_overlay(False)
        self.persist_session(); self.status('Appearance applied')

    def cycle_colour_depth(self) -> None:
        choices=('auto','truecolour','256','16','mono')
        current=self.config.get('capabilities','colour_depth')
        self.config.data['capabilities']['colour_depth']=choices[(choices.index(current)+1)%len(choices)]
        self.appearance_changed(); self.status('Colour depth: '+self.config.depth)

    def cycle_spacing(self) -> None:
        choices=([0,0,0,0],[2,2,2,2],[4,4,4,4])
        current=self.config.get('artspace','outer')
        index=choices.index(current) if current in choices else -1
        self.config.data['artspace']['outer']=list(choices[(index+1)%len(choices)])
        self.appearance_changed()

    def cycle_motion(self) -> None:
        choices=('off','reduced','normal','high'); current=self.config.get('appearance','motion')
        self.config.data['appearance']['motion']=choices[(choices.index(current)+1)%4]
        self.appearance_changed()
        self.status('Motion: '+self.config.motion)

    def toggle_appearance(self, key: str) -> None:
        self.config.data['appearance'][key]=not self.config.get('appearance',key); self.appearance_changed()

    def toggle_accessibility(self, key: str) -> None:
        self.config.data['accessibility'][key]=not self.config.get('accessibility',key)
        self.appearance_changed()

    def diagnostics_text(self) -> str:
        versions=[]
        for package in ('prompt-toolkit','markdown-it-py','mdit-py-plugins','Pygments','wcwidth','Send2Trash','regex'):
            try: versions.append(package+' '+importlib.metadata.version(package))
            except importlib.metadata.PackageNotFoundError: versions.append(package+' MISSING')
        timing=f'Last cell composition: {self.frame_ms[-1]:.2f} ms' if self.frame_ms else 'No frames measured yet.'
        return (f'MDBM {VERSION} / Python {sys.version.split()[0]}\n'+'\n'.join(versions)+
                f'\n\nTheme: {self.theme.id}\nRoot: {self.files.root}\nDepth: {self.config.depth}\n'+timing+
                f'\nLast logical damage: {self.last_damage} cells\n\n'+'\n'.join(self.diagnostics+self.doc.diagnostics or ['No diagnostics.']))

    # -------------------------------------------------------------------------
    # Modal surfaces, ribbon, delayed nested menus and theme transactions
    # -------------------------------------------------------------------------
    def push_overlay(self, overlay: Overlay) -> None:
        if self.capture: self.cancel_capture()
        self.hover_due=None; self.hover_close_due=None
        self._vim_pending=''
        if self.path_paste_armed:
            self.path_paste_armed=False
            self.status('File-path capture cancelled · dialog opened')
        overlay.painted=False
        self.overlays.append(overlay); self.emit('menu-open'); self.invalidate()

    def close_overlay(self, cancel: bool = True) -> None:
        if not self.overlays: return
        overlay=self.overlays.pop()
        if cancel and overlay.cancel: overlay.cancel()
        self.hover_due=None; self.hover_close_due=None
        if not self.overlays: self.ribbon_active=False
        self.emit('menu-close'); self.invalidate()

    def close_menus(self) -> None:
        while self.overlays and self.overlays[-1].kind=='menu': self.close_overlay(False)
        self.ribbon_active=False

    def info(self, title: str, text: str) -> None:
        self.push_overlay(Overlay('info',title,message=text))

    def request_text(self, title: str, initial: str, accept: Callable[[str],None], message: str = '') -> None:
        doc=DocumentModel(initial); doc.cursor=len(initial); doc.anchor=0; doc.max_chars=16384
        self.push_overlay(Overlay('input',title,editor=doc,message=message,accept=accept))

    def request_document_text(self, title: str, initial: str, accept: Callable[[str],None],
                              message: str = '') -> None:
        state=self._active_state(); doc=state.doc; generation=doc.generation
        def checked(value: str) -> None:
            if (self._closing or self._shutting_down or self._state_by_id(state.id) is not state
                    or state.doc is not doc or self.doc is not doc or doc.generation!=generation):
                raise MDBMError('The document changed; reopen this dialog.')
            accept(value)
        self.request_text(title,initial,checked,message)

    def request_workspace_text(self, title: str, initial: str, accept: Callable[[str],None],
                               message: str = '') -> None:
        files=self.files
        def checked(value: str) -> None:
            if self._closing or self._shutting_down or self.files is not files:
                raise MDBMError('The workspace changed; reopen this dialog.')
            accept(value)
        self.request_text(title,initial,checked,message)

    def confirm(self, title: str, message: str, actions: list[tuple[str,Callable[[],None] | None]], default: int = -1) -> None:
        self.push_overlay(Overlay('confirm',title,message=message,actions=actions,index=default if default>=0 else len(actions)-1))

    def menu_items(self, name: str) -> list[MenuItem]:
        def item(cid: str,label: str = '') -> MenuItem:
            command=self.registry.commands[cid]
            suffix='  '+command.keys[0] if command.keys else ''
            return MenuItem(label or command.label+suffix,cid)
        if name=='File':
            return [replace(item(cid),enabled=self._active_state().github is not None)
                    if cid=='file.local_copy' else item(cid)
                    for cid in ('file.new','file.open','file.open_github','file.local_copy','file.arm_drop','file.save','file.save_all','file.save_as','document.close','file.mkdir','file.rename','file.trash','file.root','recovery.inventory','file.quit')]
        if name=='Edit':
            return [item(cid) for cid in ('edit.undo','edit.redo','edit.copy','edit.cut','edit.paste','edit.select_all','edit.find','edit.replace','edit.insert_tab','edit.profile')]
        if name=='Tile':
            return [MenuItem('Focus tile',children=tuple(item('tile.'+t.value) for t in Tile)),
                    item('workspace.choose'),item('workspace.save'),item('workspace.remove'),
                    item('tile.maximize'),item('tile.switch_left'),item('tile.swap'),item('tile.hide'),
                    MenuItem('Visibility',children=tuple(item(cid) for cid in ('tile.toggle_left','tile.toggle_right','tile.toggle_edit','tile.toggle_view'))),
                    MenuItem('Resize',children=tuple(item(cid) for cid in ('layout.narrow_left','layout.widen_left','layout.shrink_view','layout.grow_view'))),item('tile.restore')]
        if name=='Navigate':
            return [item(cid) for cid in ('document.switch','document.search','document.previous','document.next','edit.goto','edit.find_next','edit.find_previous','navigate.contents_filter','navigate.refresh','github.refresh','github.browse_root','navigate.previous_link','navigate.next_link','navigate.follow_link')]
        if name=='Theme':
            return [item(cid) for cid in ('theme.choose','theme.appearance','theme.minimal','theme.motion',
                'theme.immersive','theme.high_contrast','theme.reduced_motion','theme.ascii','theme.colour_depth','theme.spacing')]
        if name=='Scripts':
            paths,diagnostics=allowed_scripts(self.config)
            for d in diagnostics:
                if d not in self.diagnostics: self.diagnostics.append(d)
            items=[MenuItem(p.name,'script.run',str(p)) for p in paths]
            if not items: items=[MenuItem('No allowlisted sibling scripts',enabled=False)]
            if self._script_active(): items.append(item('script.cancel'))
            return items
        return [item(cid) for cid in ('help.shortcuts','help.diagnostics','help.about','command.palette')]

    def open_menu(self, name: str, anchor: tuple[int,int] | None = None) -> None:
        self.close_menus()
        names=['File','Edit','Tile','Navigate','Theme','Scripts','Help']
        if name in names: self.ribbon_index=names.index(name)
        self.ribbon_active=True
        if anchor is None:
            anchor=next(((r.x,r.bottom) for n,r in self.ribbon_regions if n==name),(1,1))
        self.push_overlay(Overlay('menu',name,items=self.menu_items(name),anchor=anchor))

    def activate_ribbon(self) -> None:
        if self.overlays and self.overlays[-1].kind=='menu': self.close_menus(); return
        self.ribbon_active=True; self.open_menu(['File','Edit','Tile','Navigate','Theme','Scripts','Help'][self.ribbon_index])

    def open_submenu(self, overlay: Overlay, index: int) -> None:
        if not 0<=index<len(overlay.items) or not overlay.items[index].children: return
        parent_index=self.overlays.index(overlay)
        while len(self.overlays)>parent_index+1: self.close_overlay(False)
        child=Overlay('menu',overlay.items[index].label,items=list(overlay.items[index].children),
                      anchor=(overlay.rect.right-1,overlay.list_y+index-overlay.scroll),
                      parent=(overlay.tag,index))
        self.push_overlay(child)

    def tile_context(self, tile: Tile, anchor: tuple[int,int] | None = None) -> None:
        self.close_menus()
        entries=[MenuItem('Focus '+tile.value.title(),'tile.'+tile.value),
                 MenuItem('Restore workspace' if self._maximized_layout else 'Maximize '+tile.value.title(),'tile.maximize',tile.value),
                 MenuItem('Hide '+tile.value.title(),'tile.hide',tile.value),
                 MenuItem('Restore all tiles','tile.restore')]
        if tile in (Tile.FILESYSTEM,Tile.CONTENTS): entries.insert(1,MenuItem('Switch Filesystem / Contents','tile.switch_left'))
        else: entries.insert(1,MenuItem('Swap View and Edit','tile.swap'))
        if tile==Tile.EDIT:
            entries=[MenuItem('Cut','edit.cut'),MenuItem('Copy','edit.copy'),MenuItem('Paste','edit.paste'),MenuItem('Select all','edit.select_all')]+entries
        elif tile==Tile.FILESYSTEM:
            entries=[MenuItem('Open selected','input.enter'),MenuItem('Rename / move…','file.rename'),MenuItem('Trash…','file.trash')]+entries
        elif tile==Tile.CONTENTS: entries.insert(0,MenuItem('Filter headings…','navigate.contents_filter'))
        self.push_overlay(Overlay('menu',tile.value.title(),items=entries,anchor=anchor or (3,3)))

    def open_palette(self) -> None:
        # A global command must not leave a stale destructive intent underneath it.
        while self.overlays: self.close_overlay()
        if self.capture: self.cancel_capture()
        self.push_overlay(Overlay('palette','Command palette',editor=DocumentModel()))
        self.palette_items(self.overlays[-1])

    def palette_items(self, overlay: Overlay) -> None:
        needle=overlay.editor.text.casefold() if overlay.editor else ''
        tokens=needle.split()
        commands=[c for c in self.registry.commands.values() if c.visible and all(word in (c.category+' '+c.label+' '+c.id).casefold() for word in tokens)]
        overlay.items=[MenuItem(f'{c.category} / {c.label}','command.palette.item',c.id) for c in commands]
        overlay.index=max(0,min(len(overlay.items)-1,overlay.index)); overlay.scroll=0

    def choose_theme(self) -> None:
        prior=self.theme.id
        themes=sorted(self.catalog.compiled.values(),key=lambda t:t.name.casefold())
        items=[MenuItem(t.name,'theme.choose.item',t.id) for t in themes]
        index=next((i for i,t in enumerate(themes) if t.id==prior),0)
        self.push_overlay(Overlay('theme','Choose theme · arrows preview · Enter applies',items=items,index=index,
                                  cancel=lambda:self.set_theme(prior,False)))

    def preview_theme(self, overlay: Overlay) -> None:
        if overlay.items: self.set_theme(overlay.items[overlay.index].payload,False)

    def overlay_row(self, payload: Mapping[str,Any]) -> None:
        tag=payload.get('tag'); overlay=next((o for o in self.overlays if o.tag==tag),None)
        if overlay is None or not self.overlay_pointer_current(overlay): return
        index=payload['row']
        if not 0<=index<len(overlay.items): return
        if overlay.kind in ('theme','workspace') and overlay.index!=index:
            overlay.index=index
            if overlay.kind=='theme': self.preview_theme(overlay)
            else: self.preview_workspace(overlay)
            return
        overlay.index=index
        self.activate_overlay_item(overlay)

    def activate_overlay_item(self, overlay: Overlay) -> None:
        if not overlay.items or not 0<=overlay.index<len(overlay.items): return
        item=overlay.items[overlay.index]
        if not item.enabled: self.emit('no-context-actions'); return
        if item.children: self.open_submenu(overlay,overlay.index); return
        if overlay.kind=='theme':
            self.set_theme(item.payload); self.close_overlay(False); self.persist_session(); self.status('Theme applied: '+self.theme.name); return
        if overlay.kind=='palette':
            self.close_overlay(False); self.dispatch(item.payload); return
        if overlay.kind=='picker':
            self.close_overlay(False); self.dispatch(item.command,item.payload); return
        if overlay.kind in ('workspace','settings'):
            self.dispatch(item.command,item.payload); return
        self.close_menus(); self.dispatch(item.command,item.payload)

    def overlay_pointer_current(self, overlay: Overlay, stack_index: int | None = None) -> bool:
        index=next((i for i,item in enumerate(self.overlays) if item is overlay),None)
        if index is None or not overlay.painted or (stack_index is not None and index!=stack_index): return False
        return index==len(self.overlays)-1 or all(item.kind=='menu' and item.painted for item in self.overlays[index:])

    def overlay_cancel(self, tag: str | None = None) -> None:
        if tag is None: self.escape(); return
        overlay=next((item for item in self.overlays if item.tag==tag),None)
        if overlay is None or not self.overlay_pointer_current(overlay): return
        if overlay.kind=='menu':
            while self.overlays and self.overlays[-1] is not overlay: self.close_overlay()
        if self.overlays and self.overlays[-1] is overlay: self.escape()

    def overlay_accept(self, tag: str | None = None) -> None:
        if not self.overlays: return
        overlay=self.overlays[-1]
        if tag is not None and tag!=overlay.tag: return
        if overlay.kind in ('menu','palette','theme','picker','workspace','settings'): self.activate_overlay_item(overlay)
        elif overlay.kind=='confirm': self.overlay_action({'row':overlay.index})
        elif overlay.kind=='input':
            value=overlay.editor.text if overlay.editor else ''
            callback=overlay.accept; self.close_overlay(False)
            if callback: callback(value)
        elif overlay.kind=='script' and self._script_active(overlay.runner): self.cancel_script()
        else: self.close_overlay()

    def overlay_action(self, payload: Mapping[str,Any]) -> None:
        if not self.overlays: return
        overlay=self.overlays[-1]; index=int(payload['row'])
        if payload.get('tag',overlay.tag)!=overlay.tag: return
        if overlay.kind!='confirm' or not 0<=index<len(overlay.actions): return
        callback=overlay.actions[index][1]; self.close_overlay(False)
        if callback: callback()

    def overlay_field(self, payload: Mapping[str,Any]) -> None:
        if not self.overlays: return
        overlay=self.overlays[-1]
        if payload.get('tag',overlay.tag)!=overlay.tag: return
        if overlay.editor:
            origin=overlay.field_rect.x if overlay.field_rect is not None else overlay.rect.x+1
            column=max(0,payload['x']-origin+overlay.field_scroll)
            overlay.editor.move_to(cell_to_offset(overlay.editor.text,column,self.config.ascii))

    def _move_overlay_selection(self, overlay: Overlay, delta: int, *,
                                wrap: bool = True, scroll: bool = False) -> None:
        count=len(overlay.actions) if overlay.kind=='confirm' else len(overlay.items)
        if not count: return
        previous=overlay.index
        overlay.index=((overlay.index+delta)%count if wrap else
                       max(0,min(count-1,overlay.index+delta)))
        height=max(1,overlay.list_height)
        if scroll: overlay.scroll=max(0,min(max(0,count-height),overlay.scroll+delta))
        if overlay.index<overlay.scroll: overlay.scroll=overlay.index
        elif overlay.index>=overlay.scroll+height: overlay.scroll=overlay.index-height+1
        if overlay.index!=previous:
            if overlay.kind=='theme': self.preview_theme(overlay)
            elif overlay.kind=='workspace': self.preview_workspace(overlay)

    def escape(self) -> None:
        self._vim_pending=''
        if self.path_paste_armed:
            self.path_paste_armed=False
            self.status('File-path capture cancelled')
            return
        if self.capture:
            self.cancel_capture(); return
        if self.overlays:
            overlay=self.overlays[-1]
            if overlay.kind=='script' and self._script_active(overlay.runner):
                self.cancel_script(); return
            self.close_overlay(); return
        if self.ribbon_active: self.ribbon_active=False; return
        if self.config.get('input','profile')=='vim':
            self.vim_mode='normal'; self.doc.anchor=None; self.emit('mode-change')
        elif self.doc.anchor is not None: self.doc.anchor=None

    def script_arguments(self, path: Path) -> None:
        authorized,_=allowed_scripts(self.config)
        if path not in authorized: raise MDBMError('Script is no longer allowlisted.')
        def arguments(value: str) -> None:
            args=parse_script_args(value)
            self.confirm('Run trusted script?',path.name+'\nArguments: '+json.dumps(args,ensure_ascii=True)+
                         '\nThis is trusted Python code, not a sandbox.',
                         [('Run',lambda:self.start_script(path,args)),('Cancel',None)],default=1)
        self.request_text('Script arguments (JSON array)','[]',arguments,'Example: ["--count", "4", "text with spaces"]')

    def _script_active(self, runner: ScriptRunner | None = None) -> bool:
        if runner is not None and runner is not self.script_runner:
            return runner.running
        return bool(self.script_runner and (self.script_runner.running or
                    (self.script_task is not None and not self.script_task.done())))

    def start_script(self, path: Path, args: list[str]) -> None:
        if self._closing or self._shutting_down: raise MDBMError('The workspace is closing.')
        if self._script_active(): raise MDBMError('A script is already running or queued.')
        authorized,_=allowed_scripts(self.config)
        if path not in authorized: raise MDBMError('Script is no longer allowlisted.')
        runner=ScriptRunner(self.config.get('scripts','max_output_kib')*1024)
        runner.on_change=self.invalidate
        self.script_runner=runner
        self.script_task=self.create_task(runner.run(path,args,authorized))
        if self.script_task is None:
            self.script_runner=None; return
        self.push_overlay(Overlay('script','Script: '+path.name,runner=runner))

    def cancel_script(self) -> None:
        runner=self.script_runner
        if runner is not None and self._script_active():
            runner.cancelled=True
            self.create_task(runner.cancel()); self.status('Script cancellation requested.')
        else: self.status('No running script.')

    # -------------------------------------------------------------------------
    # Normalized pointer input, full-cell targets and explicit capture
    # -------------------------------------------------------------------------
    def hit_test(self, x: int, y: int) -> Hit | None:
        return self.pointer_target(x,y)[0]

    def pointer_target(self, x: int, y: int) -> tuple[Hit | None,bool]:
        if self.overlays and not self.overlays[-1].painted: return None,True
        minimum=next((200+index*10 for index in range(len(self.overlays)-1,-1,-1)
                      if self.overlays[index].rect.contains(x,y)),0)
        for hit in reversed(self.hits):
            if hit.rect.contains(x,y):
                # Consume a stale painted target rather than falling through
                # to another control or changing the newer context's focus.
                if hit.z<minimum or (hit.current is not None and not hit.current()): return None,True
                return hit,False
        return None,False

    def editor_position(self, x: int, y: int, *, view: tuple[Rect,int,int] | None = None) -> int:
        if view is None:
            if self.geometry is None or Tile.EDIT not in self.geometry.contents: return self.doc.cursor
            memory=self.memories[Tile.EDIT]
            view=(self.geometry.contents[Tile.EDIT],memory.scroll,memory.scroll_x)
        rect,scroll,scroll_x=view
        gutter=min(len(str(self.doc.line_count))+2,max(0,rect.w//3))
        yy=max(rect.y,min(rect.bottom-1,y))
        row=max(0,min(self.doc.line_count-1,scroll+yy-rect.y))
        column=max(0,x-rect.x-gutter+scroll_x)
        return self.doc.line_start(row)+self.doc.cell_offset(row,column,self.config.ascii,self.config.get('input','tab_size'))

    def edit_point(self, payload: Mapping[str,Any]) -> None:
        view=payload.get('view')
        position=self.editor_position(payload['x'],payload['y'],view=view)
        if view is not None:
            # Start capture in that same painted coordinate system. Otherwise
            # a release could remap the press through a queued wheel scroll.
            memory=self.memories[Tile.EDIT]; memory.scroll=view[1]; memory.scroll_x=view[2]
        old_cursor,old_anchor=self.doc.cursor,self.doc.anchor
        if payload['button']=='right':
            selection=self.doc.selection
            if not selection or not selection[0]<=position<selection[1]: self.doc.move_to(position)
            self.tile_context(Tile.EDIT,(payload['x'],payload['y'])); return
        clicks=payload.get('clicks',1)
        if clicks>=3: self.doc.select_line(position); granularity='line'
        elif clicks==2: self.doc.select_word(position); granularity='word'
        else: self.doc.move_to(position,bool(payload.get('shift'))); granularity='character'
        selection=self.doc.selection
        anchor=selection[0] if selection else (self.doc.anchor if self.doc.anchor is not None else self.doc.cursor)
        self.capture=Capture('editor','left',Tile.EDIT,original_cursor=old_cursor,original_anchor=old_anchor,
                             anchor=anchor,granularity=granularity,pointer=(payload['x'],payload['y']))
        if selection: self.capture.selection_end=selection[1]
        self.ensure_caret_visible()

    def tree_point(self, payload: Mapping[str,Any]) -> None:
        memory=self.memories[Tile.FILESYSTEM]; memory.row=payload['row']
        if payload['button']=='right': self.tile_context(Tile.FILESYSTEM,(payload['x'],payload['y']))
        elif payload.get('clicks',1)>=2: self.tree_activate()

    def contents_toggle(self, row: int) -> None:
        rows=self.contents_rows()
        if not 0<=row<len(rows): return
        slug=rows[row].slug
        if slug in self.contents_collapsed: self.contents_collapsed.remove(slug)
        else: self.contents_collapsed.add(slug)
        self._contents_navigation_serial+=1

    def contents_point(self, payload: Mapping[str,Any]) -> None:
        rows=self.contents_rows(); row=payload['row']
        if not 0<=row<len(rows): return
        self.memories[Tile.CONTENTS].row=row
        if payload['button']=='right': self.tile_context(Tile.CONTENTS,(payload['x'],payload['y']))
        else: self.go_source(rows[row].source_line)

    def view_point(self, payload: Mapping[str,Any]) -> None:
        if payload['button']=='right': self.tile_context(Tile.VIEW,(payload['x'],payload['y'])); return
        if self.preview.generation!=self.doc.generation: self.status('Preview is updating; source navigation is temporarily held.'); return
        row=payload['row']
        if 0<=row<len(self.preview.rows):
            preserving=bool(self.doc.selection)
            self.go_source(self.preview.rows[row].start,preserve_selection=True)
            if preserving: self.status('Source block revealed; the existing editor selection is preserved.')

    def border_point(self, payload: Mapping[str,Any]) -> None:
        tile=Tile(payload['tile']); self.set_layout('focus',tile)
        if payload['button']=='right' or payload.get('clicks',1)>=2:
            self.tile_context(tile,(payload['x'],payload['y']))

    def begin_resize(self, payload: Mapping[str,Any]) -> None:
        if not self.geometry: return
        axis=payload['axis']
        if axis not in self.geometry.dividers: return
        self.capture=Capture('divider',payload['button'],axis=axis,original_layout=self.layout,
                             bounds=self.geometry.workspace,pointer=(payload['x'],payload['y']))
        self.status('Resizing · release to commit · Escape rolls back')

    def drag(self, payload: Mapping[str,Any]) -> None:
        capture=self.capture
        if not capture or not self.geometry: return
        x,y=payload['x'],payload['y']; capture.pointer=(x,y)
        if capture.kind=='divider':
            if capture.axis=='left_ratio':
                left=self.geometry.tiles.get(self.layout.left_tile)
                right=next((r for t,r in self.geometry.tiles.items() if t in (Tile.EDIT,Tile.VIEW)),None)
                if not left or not right: self.cancel_capture(); return
                free=left.w+right.w; band=max(0,(right.x-left.right-1)//2)
                ratio=(x-self.geometry.workspace.x-band)/max(1,free)
                minimum=(self.config.get('layout','min_width')+2*(1+self.geometry.band))/max(1,free)
            else:
                view=self.geometry.tiles.get(Tile.VIEW); edit=self.geometry.tiles.get(Tile.EDIT)
                if not view or not edit: self.cancel_capture(); return
                first,second=(view,edit) if view.y<edit.y else (edit,view)
                free=view.h+edit.h; band=max(0,(second.y-first.bottom-1)//2)
                top_ratio=(y-first.y-band)/max(1,free)
                ratio=top_ratio if self.layout.view_first else 1-top_ratio
                minimum=(self.config.get('layout','min_height')+2*(1+self.geometry.band))/max(1,free)
            minimum=min(.49,max(.1,minimum))
            self.layout=reduce_layout(self.layout,capture.axis,max(minimum,min(1-minimum,ratio)))
        else:
            position=self.editor_position(x,y)
            if capture.granularity=='character': self.doc.anchor=capture.anchor; self.doc.cursor=position
            else:
                self.doc.select_line(position) if capture.granularity=='line' else self.doc.select_word(position)
                selection=self.doc.selection or (position,position)
                if position>=capture.anchor: self.doc.anchor=capture.anchor; self.doc.cursor=selection[1]
                else: self.doc.anchor=capture.selection_end; self.doc.cursor=selection[0]
        self.invalidate()

    def release(self, payload: Mapping[str,Any]) -> None:
        if not self.capture: return
        capture=self.capture; self.drag(payload)
        if capture.kind=='divider': self.resize_commits+=1; self.status('Split size committed.')
        elif self.doc.anchor==self.doc.cursor: self.doc.anchor=None
        self.capture=None

    def cancel_capture(self) -> None:
        if self.capture:
            if self.capture.kind=='divider' and self.capture.original_layout:
                self.layout=self.capture.original_layout; self.status('Resize cancelled.')
            elif self.capture.kind=='editor':
                self.doc.cursor=self.capture.original_cursor; self.doc.anchor=self.capture.original_anchor
                self.ensure_caret_visible(sync_preview=False)
            self.capture=None; self.invalidate()

    def finish_input_capture(self) -> None:
        """New input uses the visible selection; explicit cancellation rolls it back."""
        if self.capture is None: return
        if self.capture.kind=='editor':
            if self.doc.anchor==self.doc.cursor: self.doc.anchor=None
            self.capture=None
        else: self.cancel_capture()

    def mouse(self, event_type: str, x: int, y: int, button: str = 'left', shift: bool = False) -> None:
        if self._closing: return
        # Coordinates still describe the earlier screen until the new modal
        # has been composed. They must not dismiss it or choose its defaults.
        if self.overlays and not self.overlays[-1].painted: return
        if event_type=='move' and self.hover_close_due:
            parent=next((i for i,item in enumerate(self.overlays) if item.tag==self.hover_close_due[0]),None)
            if parent is not None and any(item.kind=='menu' and item.rect.contains(x,y)
                                          for item in self.overlays[parent+1:]):
                self.hover_close_due=None
        if event_type=='move' and self.capture:
            self.dispatch('input.drag',{'x':x,'y':y}); return
        if event_type=='up':
            if self.capture: self.dispatch('input.release',{'x':x,'y':y})
            return
        # The active modal owns wheel input, including its opaque empty body.
        if event_type in ('scroll_up','scroll_down') and self.overlays:
            self.hover_due=None; self.hover_close_due=None
            self._vim_pending=''; delta=-3 if event_type=='scroll_up' else 3
            overlay=self.overlays[-1]
            if overlay.kind in ('menu','theme','palette','picker','workspace','settings','confirm'):
                self._move_overlay_selection(overlay,delta,wrap=False,scroll=True)
            else: overlay.scroll=max(0,overlay.scroll+delta)
            self.invalidate(); return
        hit,blocked=self.pointer_target(x,y)
        if blocked:
            if event_type=='move': self.hover_due=None
            return
        if event_type=='down': self.hover_due=None; self.hover_close_due=None
        if event_type=='down' and self.capture: self.finish_input_capture()
        if event_type in ('down','scroll_up','scroll_down'): self._vim_pending=''
        if event_type in ('scroll_up','scroll_down'):
            delta=-3 if event_type=='scroll_up' else 3
            if hit and hit.tile: self.dispatch('tile.scroll',{'tile':hit.tile.value,'delta':delta})
            return
        if event_type=='move':
            if self.overlays and self.overlays[-1].kind=='menu':
                tag=hit.payload.get('tag') if hit and hit.command=='overlay.row' else None
                overlay=next((o for o in reversed(self.overlays) if o.tag==tag),None)
                if overlay:
                    index=hit.payload['row']
                    if 0<=index<len(overlay.items):
                        overlay.hover=index
                        if overlay.items[index].children:
                            candidate=(overlay.tag,index)
                            if (self.hover_due is None or self.hover_due[:2]!=candidate
                                    or (self.hover_due[3] is not None and not self.hover_due[3]())):
                                self.hover_due=(overlay.tag,index,time.monotonic()+self.config.get('input','submenu_delay_ms')/1000,hit.current)
                            self.hover_close_due=None
                        else:
                            self.hover_due=None
                            parent=self.overlays.index(overlay)
                            if parent<len(self.overlays)-1:
                                children=tuple(item.tag for item in self.overlays[parent+1:])
                                if (not self.hover_close_due or self.hover_close_due[0]!=overlay.tag
                                        or self.hover_close_due[2]!=children
                                        or (self.hover_close_due[3] is not None and not self.hover_close_due[3]())):
                                    self.hover_close_due=(overlay.tag,time.monotonic()+.40,children,hit.current)
                        self.invalidate()
                else: self.hover_due=None
            return
        if event_type!='down': return
        if self.overlays:
            top=self.overlays[-1]
            menus=top.kind=='menu'
            in_overlay=any(o.rect.contains(x,y) for o in self.overlays) if menus else top.rect.contains(x,y)
            ribbon_click=menus and hit and hit.command.startswith('menu.') and y==0
            if not in_overlay and not ribbon_click:
                self.close_overlay(); return  # Explicitly consume; never click through.
            if hit is None or (hit.role not in ('overlay','ribbon')):
                return
        if hit is None: return
        now=time.monotonic(); prev_t,px,py,prevbutton,count=self.last_click
        count=(count%3)+1 if now-prev_t<=self.config.get('input','double_click_ms')/1000 and abs(x-px)<=1 and y==py and button==prevbutton else 1
        self.last_click=(now,x,y,button,count)
        if hit.tile is not None and hit.role not in ('divider','overlay'):
            self.set_layout('focus',hit.tile)
        if hit.role in ('editor','row','preview','link','border','divider') or hit.command in ('overlay.row','overlay.field'):
            payload=dict(hit.payload) if isinstance(hit.payload,dict) else {}
            payload.update({'x':x,'y':y,'button':button,'clicks':count,'shift':shift})
            if hit.tile: payload['tile']=hit.tile.value
        else: payload=hit.payload
        self.dispatch(hit.command,payload)

    # -------------------------------------------------------------------------
    # Keyboard ownership: modals first, then operational commands, then text
    # -------------------------------------------------------------------------
    def build_bindings(self) -> KeyBindings:
        from prompt_toolkit.key_binding.key_bindings import _parse_key
        bindings=KeyBindings(); occupied: dict[tuple[Any,...],str]={}
        def add(sequence: str, command: str, custom: bool = False) -> None:
            try:
                keys=tuple(sequence.split()); normalized=tuple(_parse_key(k) for k in keys)
                if not keys: raise ValueError('Empty key sequence')
                if normalized in occupied:
                    if custom: self.diagnostics.append(f'Binding {sequence} conflicts with {occupied[normalized]}; ignored.')
                    return
                occupied[normalized]=command
                @bindings.add(*keys)
                def bound(event: Any, key: str=sequence, cid: str=command) -> None:
                    self.handle_key(key,cid)
            except ValueError as exc:
                self.diagnostics.append('Unreachable binding '+display_text(sequence)+': '+display_text(exc))
        for command in self.registry.commands.values():
            for key in command.keys: add(key,command.id)
        reserved={'c-p','c-t','c-q','escape','f10','f23','f24'}
        for sequence,cid in self.config.data['bindings'].items():
            if cid not in self.registry.commands:
                self.diagnostics.append('Binding names an unknown command: '+cid)
            elif sequence in reserved:
                self.diagnostics.append('Emergency binding is host-owned: '+sequence)
            else: add(sequence,cid,True)
        @bindings.add(Keys.Any)
        def any_key(event: Any) -> None:
            self.handle_text(event.data)
        @bindings.add(Keys.BracketedPaste)
        def paste(event: Any) -> None:
            self.handle_text(event.data,paste=True)
        # The backend maps only host-recognized focus reports to these keys.
        @bindings.add('f23')
        def focus_in(event: Any) -> None: self.terminal_focus(True)
        @bindings.add('f24')
        def focus_out(event: Any) -> None: self.terminal_focus(False)
        return bindings

    def terminal_focus(self, focused: bool) -> None:
        self.terminal_focused=focused
        if not focused:
            self.cancel_capture(); self.hover_due=None; self.hover_close_due=None
            self.last_click=(0,-1,-1,'',0); self._vim_pending=''
        self.invalidate()

    def handle_key(self, key: str, command: str) -> None:
        if self._closing: return
        self.hover_due=None; self.hover_close_due=None
        self._vim_pending=''
        if self.path_paste_armed and command!='file.arm_drop':
            if command=='input.escape':
                self.escape(); return
            self.path_paste_armed=False
            self.status('File-path capture cancelled')
        if self.capture and command!='input.escape': self.finish_input_capture()
        if command in ('file.quit','tile.restore','command.palette'):
            self.dispatch(command); return
        if self.overlays:
            try: self.overlay_key(key,command)
            except (MDBMError,OSError,ValueError) as exc: self.status(str(exc),True)
            self.invalidate(); return
        if self.config.get('input','profile')=='vim' and self.layout.focus==Tile.EDIT:
            if key=='c-r': self.dispatch('edit.redo'); return
            if command=='input.enter' and self.vim_mode!='insert':
                self.move_doc('down',self.vim_mode=='visual'); self.move_doc('home',self.vim_mode=='visual'); return
        self.dispatch(command)

    def overlay_key(self, key: str, command: str) -> None:
        overlay=self.overlays[-1]
        if command=='input.escape': self.escape(); return
        if command=='input.enter': self.overlay_accept(); return
        if overlay.kind in ('menu','theme','palette','picker','workspace','settings'):
            if key in ('up','down','pageup','pagedown') and overlay.items:
                delta={'up':-1,'down':1,'pageup':-8,'pagedown':8}[key]
                self._move_overlay_selection(overlay,delta)
                return
            if overlay.kind=='menu':
                if key=='right':
                    if overlay.items and overlay.items[overlay.index].children: self.open_submenu(overlay,overlay.index)
                    elif len(self.overlays)==1:
                        names=['File','Edit','Tile','Navigate','Theme','Scripts','Help']; self.open_menu(names[(self.ribbon_index+1)%len(names)])
                elif key=='left':
                    if len(self.overlays)>1: self.close_overlay()
                    else:
                        names=['File','Edit','Tile','Navigate','Theme','Scripts','Help']; self.open_menu(names[(self.ribbon_index-1)%len(names)])
                elif command.startswith('menu.'): self.dispatch(command)
                return
        if overlay.kind=='confirm':
            if key in ('left','right','up','down','tab','s-tab'):
                self._move_overlay_selection(overlay,-1 if key in ('left','up','s-tab') else 1)
            return
        if overlay.kind in ('info','script'):
            if overlay.kind=='script' and key=='c-c': self.cancel_script(); return
            amount={'up':-1,'down':1,'pageup':-10,'pagedown':10,'home':-10**8,'end':10**8}.get(key)
            if amount is not None: overlay.scroll=max(0,overlay.scroll+amount)
            return
        if overlay.editor:
            doc=overlay.editor
            if key in ('left','right','home','end'): doc.move(key)
            elif key in ('s-left','s-right','s-home','s-end'): doc.move(key[2:],True)
            elif command=='edit.backspace': doc.delete(True)
            elif command=='edit.delete': doc.delete()
            elif key=='c-a': doc.anchor=0; doc.cursor=len(doc.text)
            elif key=='c-c': self.clipboard=doc.selected_text()
            elif key=='c-x': self.clipboard=doc.selected_text(); doc.insert('')
            elif key=='c-v': doc.insert(self.clipboard.replace('\n',' '))
            elif key=='c-z': doc.undo()
            elif key=='c-y': doc.redo()
            if overlay.kind=='palette': overlay.index=0; self.palette_items(overlay)
            elif overlay.refresh: overlay.index=0; overlay.refresh(overlay)

    def arm_path_paste(self) -> None:
        """Opt in once; ordinary Edit paste never opens files implicitly."""
        if self.overlays:
            self.status('Close the dialog before arming a file drop',True)
            return
        self.path_paste_armed=True
        self.status('File-drop capture armed · drop/paste paths · Esc cancels')

    def paste_path_ingress_enabled(self) -> bool:
        """Only non-text-entry workspace contexts may interpret terminal paste."""
        if self.overlays: return False
        if self.layout.focus!=Tile.EDIT: return True
        return self.config.get('input','profile')=='vim' and self.vim_mode!='insert'

    def open_pasted_paths(self, payload: str) -> bool:
        """Route recognized path/URL paste through guarded open, never a shell."""
        candidate=payload.strip()
        if '\n' not in candidate and any(host in candidate for host in ('github.com/','raw.githubusercontent.com/')):
            try:
                loc=parse_github_url(candidate)
                if loc is not None:
                    self.open_github_location(loc); return True
            except GitHubError as exc:
                self.status('GitHub URL rejected: '+display_text(exc),True); return True
        paths=parse_terminal_paths(payload)
        if paths is None: return False
        opened=0; existing=0; rejected: list[tuple[str,str]]=[]
        for path in paths:
            try:
                if os.name!='nt' and (re.match(r'^[A-Za-z]:[\\/]',path) or path.startswith('\\\\')):
                    raise PathError('Windows paths cannot be opened on this platform.')
                target=self.files.resolve(path)
                if not target.exists():
                    raise PathError('Dropped file does not exist.')
                if not target.is_file():
                    raise PathError('Only existing regular files may be dropped.')
                duplicate=self._state_by_path(target) is not None
                # Keep the original keyboard context: otherwise the first
                # drop focuses Edit and the next identical drop inserts text.
                self.open_path(target,allow_directory=False,focus_edit=False)
                if duplicate: existing+=1
                else: opened+=1
            except (MDBMError,OSError,ValueError) as exc:
                label=display_text(Path(path).name or path,limit=120)
                reason=display_text(str(exc),limit=200)
                rejected.append((label,reason))
                self.diagnostics.append('Drop rejected: '+label+' · '+reason)
        verb='Opening' if self.io_worker is not None and self._pending_opens else 'Opened'
        segments=[f'{verb} {opened} file{"s" if opened!=1 else ""}']
        if existing: segments.append(f'{existing} already open')
        if rejected:
            segments.append(f'{len(rejected)} rejected')
            summary='; '.join(f'{name}: {reason}' for name,reason in rejected[:2])
            if len(rejected)>2: summary+='; see diagnostics for remaining paths'
            segments.append(summary)
        self.status(' · '.join(segments),bool(rejected))
        return True

    def handle_text(self, text: str, paste: bool = False) -> None:
        if self._closing: return
        if not text: return
        self.hover_due=None; self.hover_close_due=None
        if self.capture: self.finish_input_capture()
        # A Vim prefix belongs to consecutive text keys in one editor context.
        # Paste, rejected readonly input and unrelated keys all end the prefix.
        if (text!='g' or paste or self.overlays or self.layout.focus!=Tile.EDIT
                or self.config.get('input','profile')!='vim' or self.vim_mode=='insert'):
            self._vim_pending=''
        if self.overlays:
            overlay=self.overlays[-1]
            if overlay.editor:
                try: overlay.editor.insert(clean_paste(text).replace('\r',' ').replace('\n',' ')[:16384])
                except MDBMError as exc:
                    self.status(str(exc),True); return
                if overlay.kind=='palette': overlay.index=0; self.palette_items(overlay)
                elif overlay.refresh: overlay.index=0; overlay.refresh(overlay)
            elif not paste and overlay.kind=='menu':
                matches=[i for i,item in enumerate(overlay.items) if item.enabled and item.label.casefold().startswith(text.casefold())]
                if matches:
                    overlay.index=next((i for i in matches if i>overlay.index),matches[0]); self.activate_overlay_item(overlay)
            elif not paste and overlay.kind=='confirm':
                choices=[i for i,(label,_) in enumerate(overlay.actions) if label.casefold().startswith(text.casefold())]
                if len(choices)==1: self.overlay_action({'row':choices[0]})
            self.invalidate(); return
        if paste and self.path_paste_armed:
            self.path_paste_armed=False
            if not self.open_pasted_paths(text):
                self.status('No recognized local file path or GitHub URL · document unchanged',True)
            return
        if self.path_paste_armed:
            # Typing disarms without discarding normal editor/Vim input.
            self.path_paste_armed=False
            self.status('File-path capture cancelled')
        if paste and self.paste_path_ingress_enabled() and self.open_pasted_paths(text):
            return
        if self.layout.focus!=Tile.EDIT:
            if not paste and self.layout.focus==Tile.VIEW and text in ('n','p'):
                self.dispatch('navigate.next_link' if text=='n' else 'navigate.previous_link')
            elif not paste and self.layout.focus==Tile.FILESYSTEM:
                rows=self.tree_rows(); memory=self.memories[Tile.FILESYSTEM]
                for offset in range(1,len(rows)+1):
                    i=(memory.row+offset)%len(rows)
                    if rows[i][0].name.casefold().startswith(text.casefold()): memory.row=i; self.ensure_row_visible(Tile.FILESYSTEM,len(rows)); break
            self.invalidate(); return
        if self.doc.readonly:
            if (self.config.get('input','profile')=='vim' and self.vim_mode!='insert'
                    and not paste and len(text)==1 and text in 'hjklwb0$Gvyg:'):
                self.vim_text(text)
            else:
                self.status('GitHub READ ONLY · editing disabled',True)
            self.invalidate(); return
        before=self.doc.generation
        try:
            if self.config.get('input','profile')=='vim' and self.vim_mode!='insert' and not paste:
                self.vim_text(text)
            else: self.doc.insert(text)
        except MDBMError as exc:
            self.status(str(exc),True); return
        if self.doc.generation!=before:
            self.requested_parse=None
            if self._dirty_known!=self.doc.dirty: self.emit('dirty-change'); self._dirty_known=self.doc.dirty
        self.ensure_caret_visible(); self.invalidate()

    def vim_text(self, key: str) -> None:
        selecting=self.vim_mode=='visual'
        moves={'h':'left','j':'down','k':'up','l':'right','w':'word-right','b':'word-left','0':'home','$':'end','G':'bottom'}
        if key in moves: self.move_doc(moves[key],selecting)
        elif key=='i': self.vim_mode='insert'; self.doc.anchor=None
        elif key=='a': self.doc.move('right'); self.vim_mode='insert'
        elif key=='o': self.doc.move('end'); self.doc.insert('\n'); self.vim_mode='insert'
        elif key=='v':
            if selecting: self.vim_mode='normal'; self.doc.anchor=None
            else:
                self.vim_mode='visual'; self.doc.anchor=self.doc.cursor; self.doc.cursor=self.doc.boundary(1)
        elif key=='x': self.doc.delete(); self.vim_mode='normal'
        elif key=='u': self.doc.undo()
        elif key=='p': self.doc.insert(self.clipboard); self.vim_mode='normal'
        elif key=='y':
            if not self.doc.selection: self.doc.select_line(self.doc.cursor)
            self.copy_selection(); self.doc.anchor=None; self.vim_mode='normal'
        elif key==':': self.open_palette()
        elif key=='g':
            if self._vim_pending=='g': self.move_doc('top',selecting); self._vim_pending=''
            else: self._vim_pending='g'; self.status('g · press g again for document start')
        self.emit('mode-change')

    # =========================================================================
    # 11. Host composition: content, protected controls, and final hit geometry
    # =========================================================================
    def visual_context(self, width: int, height: int) -> VisualContext:
        return VisualContext(width,height,self.config.depth,not self.config.ascii,
            self.config.get('accessibility','high_contrast'),self.config.motion,
            self.clock,self.config.get('appearance','seed'),self.session_seed,
            self.layout.focus.value,self.terminal_focused,self.doc.dirty,
            self.cue,self.cue_time,self.config.get('appearance','immersive'))

    def add_hit(self, rect: Rect, command: str, payload: Any = None,
                tile: Tile | None = None, role: str = 'control', z: int = 0,
                *, current: Callable[[],bool] | None = None) -> None:
        if self.geometry:
            rect=rect.intersect(self.geometry.viewport)
        if rect.w>0 and rect.h>0:
            self.hits.append(Hit(rect,command,payload,tile,'overlay' if z>=200 else role,z,current))

    def frame(self, width: int, height: int) -> Canvas:
        started=time.perf_counter()
        width,height=max(1,min(1000,width)),max(1,min(500,height))
        self.geometry=solve_geometry(width,height,self.layout,self.config,self.theme)
        self.hits=[]; self.screen_cursor=Point(x=0,y=0); self.show_cursor=False
        ctx=self.visual_context(width,height)
        styles,_,_,_=self.painter.resolve(ctx)
        canvas=Canvas(width,height,styles['background'],self.config.get('session','paint_budget'))
        try:
            self.painter.paint(canvas,self.geometry,ctx)
        except (ThemeError,ValueError,KeyError,TypeError,IndexError,ArithmeticError) as exc:
            self.diagnostics.append('Theme isolated after paint failure: '+display_text(exc))
            self.set_theme('minimal'); styles,_,_,_=self.painter.resolve(ctx)
            canvas=Canvas(width,height,styles['background'],self.config.get('session','paint_budget'))
        if canvas.budget_exhausted:
            self.notice='Theme paint budget reached; controls and content remain available.'
        for tile,rect in self.geometry.tiles.items():
            self.paint_tile(canvas,tile,rect,styles)
        for axis,rect in self.geometry.dividers.items():
            ink=HOST_FOCUS if self.capture and self.capture.kind=='divider' and self.capture.axis==axis else HOST_CHROME
            canvas.fill(rect,ink,'|' if axis=='left_ratio' else '-',100)
            self.add_hit(rect,'layout.capture',{'axis':axis},role='divider')
        if not self.geometry.tiles:
            work=self.geometry.workspace
            message='[ Restore tiles: Ctrl+T ]'
            x=max(work.x,work.x+(work.w-len(message))//2); y=max(2,work.y+work.h//2)
            canvas.text(x,y,message,HOST_FOCUS,100,canvas.bounds,self.config.ascii)
            self.add_hit(Rect(x,y,min(len(message),max(0,width-x)),1),'tile.restore')
        self.paint_tabs(canvas)
        self.paint_ribbon(canvas)
        self.paint_status(canvas)
        for index,overlay in enumerate(self.overlays):
            self.paint_overlay(canvas,overlay,index)
        if self.overlays and self.overlays[-1].editor is None:
            self.show_cursor=False
        self._decorative_motion.apply(canvas,ctx,(self.painter,self.geometry))
        self.last_damage=canvas.changed(self.last_canvas); self.last_canvas=canvas
        self.frame_ms.append((time.perf_counter()-started)*1000)
        return canvas

    def paint_tabs(self, canvas: Canvas) -> None:
        if canvas.height<3: return
        y=1; width=canvas.width
        row=Rect(0,y,width,1)
        canvas.fill(row,HOST_CHROME,plane=100)
        labelled=self.document_tab_labels()
        if not labelled or width<=0: return
        start,end=self.tab_window(width)
        hidden_left=start>0; hidden_right=end<len(labelled)
        x=0
        if hidden_left and width>=2:
            canvas.text(0,y,'< ',HOST_CHROME,100,row,self.config.ascii); x=2
        right_reserve=2 if hidden_right and width>=2 else 0
        right_limit=max(x,width-right_reserve)
        labels=dict(labelled)
        for index in range(start,end):
            state=self.documents[index]
            remaining=right_limit-x
            if remaining<=0: break
            target=min(self._tab_nominal_width(labels[state.id]),remaining)
            active=state.id==self.active_document_id
            dirty=state.doc.dirty
            # Close is explicit whenever the allocated tab is wide enough.
            close_allowed=target>=(6 if dirty else 5)
            fixed=2+(1 if dirty else 0)+(2 if close_allowed else 0)
            if target<=fixed:
                close_allowed=False; fixed=2+(1 if dirty else 0)
            label_room=max(1,target-fixed)
            label=fit_cells(labels[state.id],label_room,self.config.ascii)
            prefix='[' if active else ' '
            suffix=']' if active else ' '
            marker='*' if dirty else ''
            close=' x' if close_allowed else ''
            text=prefix+label+marker+close+suffix
            actual=min(remaining,width_of(text,self.config.ascii))
            if actual<=0: break
            ink=HOST_SELECTED if active else HOST_CHROME
            tab_rect=Rect(x,y,actual,1)
            canvas.fill(tab_rect,ink,plane=100)
            canvas.text(x,y,text,ink,100,tab_rect,self.config.ascii)
            self.add_hit(tab_rect,'document.activate',state.id,role='tab')
            marker_x=x+width_of(prefix+label,self.config.ascii)
            if dirty and marker_x<tab_rect.right:
                canvas.text(marker_x,y,'*',HOST_ERROR,100,tab_rect,self.config.ascii)
            if close_allowed:
                close_x=x+width_of(prefix+label+marker+' ',self.config.ascii)
                if close_x<tab_rect.right:
                    canvas.text(close_x,y,'x',HOST_FOCUS,100,tab_rect,self.config.ascii)
                    # Added after activation so reverse hit-testing gives close
                    # precedence over the encompassing tab target.
                    self.add_hit(Rect(close_x,y,1,1),'document.close',state.id,role='tab')
            x+=actual
        if hidden_right and width>=2:
            canvas.text(width-2,y,' >',HOST_CHROME,100,row,self.config.ascii)

    def paint_ribbon(self, canvas: Canvas) -> None:
        width=canvas.width
        canvas.fill(Rect(0,0,width,1),HOST_CHROME,plane=100)
        canvas.text(0,0,' MDBM ',HOST_FOCUS,100)
        self.add_hit(Rect(0,0,min(6,width),1),'command.palette')
        self.ribbon_regions=[]; x=6
        for index,name in enumerate(('File','Edit','Tile','Navigate','Theme','Scripts','Help')):
            label=' '+name+' '
            if x+len(label)>width-5: break
            region=Rect(x,0,len(label),1); self.ribbon_regions.append((name,region))
            ink=HOST_SELECTED if self.ribbon_active and self.ribbon_index==index else HOST_CHROME
            canvas.text(x,0,label,ink,100)
            self.add_hit(region,'menu.'+name.lower(),role='ribbon')
            x+=len(label)
        if width>=5:
            canvas.text(width-5,0,'[+T] ',HOST_FOCUS,100)
            self.add_hit(Rect(width-5,0,5,1),'tile.restore')

    def paint_status(self, canvas: Canvas) -> None:
        if canvas.height<2: return
        y=canvas.height-1
        canvas.fill(Rect(0,y,canvas.width,1),HOST_CHROME,plane=100)
        row=self.doc.row_of()
        column=self.doc.column_of(row,self.doc.cursor-self.doc.line_start(row),self.config.ascii,self.config.get('input','tab_size'))
        position=f'{row+1}:{column+1}'
        mode='READ ONLY' if self.doc.readonly else self.vim_mode.upper() if self.config.get('input','profile')=='vim' else 'EDIT'
        gh=self._active_state().github
        name=gh.repo+'/'+(gh.path or '/') if gh is not None else self.doc.path.name if self.doc.path else '[untitled]'
        right=f' {"*" if self.doc.dirty else "="} {name} {position} {mode} '
        left=' '+self.notice
        if canvas.width<50: right=f' {"*" if self.doc.dirty else "="} {position} '
        right=display_text(right,self.config.ascii)
        rw=min(canvas.width//2,width_of(right))
        canvas.text(0,y,left,HOST_ERROR if self.notice_error else HOST_CHROME,100,
                    Rect(0,y,max(0,canvas.width-rw),1),self.config.ascii)
        canvas.text(canvas.width-rw,y,right,HOST_FOCUS,100,
                    Rect(canvas.width-rw,y,rw,1),self.config.ascii)
        self.add_hit(Rect(0,y,max(1,canvas.width-rw),1),'help.diagnostics')
        self.add_hit(Rect(canvas.width-rw,y,rw,1),'edit.goto')

    def paint_tile(self, canvas: Canvas, tile: Tile, rect: Rect, styles: Mapping[str,Ink]) -> None:
        assert self.geometry is not None
        content=self.geometry.contents[tile]
        focus=tile==self.layout.focus
        border=HOST_FOCUS if focus else styles['border']
        canvas.box(rect,border,100 if focus else 20,self.config.ascii)
        for edge in (Rect(rect.x,rect.y,rect.w,1),Rect(rect.x,rect.bottom-1,rect.w,1),
                     Rect(rect.x,rect.y,1,rect.h),Rect(rect.right-1,rect.y,1,rect.h)):
            self.add_hit(edge,'tile.border',{'tile':tile.value},tile,'border')
        # Every cell of decoration surrounding a tile still focuses it. Structural
        # divider hits are appended later and retain their exact one-cell geometry.
        for band in self.geometry.slots.get('tile.'+tile.value+'.chrome',()):
            self.add_hit(band,'tile.border',{'tile':tile.value},tile,'border')
        if content.w and content.h:
            if not self.config.get('appearance','immersive'):
                canvas.fill(content,styles['text'],plane=10)
            else:
                # Clear inherited glyphs under real text, not entire background art.
                pass
            if tile==Tile.EDIT: self.paint_edit(canvas,content,styles)
            elif tile==Tile.FILESYSTEM: self.paint_tree(canvas,content,styles)
            elif tile==Tile.CONTENTS: self.paint_contents(canvas,content,styles)
            else: self.paint_view(canvas,content,styles)
        if rect.w>=4:
            buttons=[('[M]','tile.context',tile.value)]
            if rect.w>=14:
                buttons.insert(0,('[T]','tile.switch_left',None) if tile in (Tile.FILESYSTEM,Tile.CONTENTS) else ('[S]','tile.swap',None))
                buttons.append(('[x]','tile.hide',tile.value))
            total=sum(len(b[0]) for b in buttons)
            x=max(rect.x+1,rect.right-1-total)
            title=' '+tile.value.title()+(' [RO]' if tile==Tile.EDIT and self.doc.readonly else ' *' if tile==Tile.EDIT and self.doc.dirty else '')+' '
            canvas.text(rect.x+1,rect.y,title,HOST_FOCUS if focus else HOST_CHROME,100,
                        Rect(rect.x+1,rect.y,max(0,x-rect.x-1),1),self.config.ascii)
            for label,command,payload in buttons:
                canvas.text(x,rect.y,label,HOST_CHROME,100,rect,self.config.ascii)
                self.add_hit(Rect(x,rect.y,len(label),1),command,payload,tile)
                x+=len(label)

    def paint_edit(self, canvas: Canvas, rect: Rect, styles: Mapping[str,Ink]) -> None:
        memory=self.memories[Tile.EDIT]
        memory.scroll=max(0,min(memory.scroll,max(0,self.doc.line_count-1)))
        state=self._active_state(); tabs=self.config.get('input','tab_size')
        viewport=(rect.w,rect.h,self.config.ascii,tabs)
        previous=state.editor_viewport
        cursor_row=self.doc.row_of(); cursor_offset=self.doc.cursor-self.doc.line_start(cursor_row)
        cursor_column=self.doc.column_of(cursor_row,cursor_offset,self.config.ascii,tabs)
        if self.layout.focus==Tile.EDIT:
            was_visible=False
            if previous is not None and previous!=viewport:
                width,height,ascii_only,old_tabs=previous
                old_column=(cursor_column if (ascii_only,old_tabs)==(self.config.ascii,tabs) else
                            self.doc.column_of(cursor_row,cursor_offset,ascii_only,old_tabs))
                old_gutter=min(len(str(self.doc.line_count))+2,max(0,width//3))
                was_visible=(memory.scroll<=cursor_row<memory.scroll+height and
                             memory.scroll_x<=old_column<memory.scroll_x+max(1,width-old_gutter))
            if state.reveal_caret or was_visible:
                # A resize keeps a visible caret visible; a deliberate wheel
                # scroll away remains where the user left it. Reflow/focus
                # alone must not move the independent preview reading row.
                self.ensure_caret_visible(viewport=rect,sync_preview=False)
            state.reveal_caret=False
        state.editor_viewport=viewport
        gutter=min(len(str(self.doc.line_count))+2,max(0,rect.w//3))
        textrect=Rect(rect.x+gutter,rect.y,max(0,rect.w-gutter),rect.h)
        document_id=self.active_document_id; doc=self.doc; generation=doc.generation
        geometry=self.geometry; ascii_only=self.config.ascii
        def current() -> bool:
            return (self.active_document_id==document_id and self.doc is doc and doc.generation==generation
                    and self.geometry is geometry and self.memories[Tile.EDIT] is memory
                    and self.config.ascii==ascii_only and self.config.get('input','tab_size')==tabs)
        # A wheel burst can update scroll before repaint. A new press still
        # refers to the source cells actually painted; an active drag follows
        # live scroll through editor_position's default view instead.
        self.add_hit(rect,'edit.point',{'view':(rect,memory.scroll,memory.scroll_x)},
                     tile=Tile.EDIT,role='editor',current=current)
        selection=self.doc.selection
        for y in range(rect.y,rect.bottom):
            row=memory.scroll+y-rect.y
            if row>=self.doc.line_count: break
            label=str(row+1).rjust(max(0,gutter-1))+' '
            canvas.text(rect.x,y,label,styles['gutter'],10,Rect(rect.x,y,gutter,1),True)
            start=self.doc.line_start(row)
            column,units=self.doc.line_view(row,memory.scroll_x,textrect.w,self.config.ascii,tabs)
            for unit in units:
                x=textrect.x+column-memory.scroll_x
                absolute=start+unit.start
                selected=bool(selection and absolute<selection[1] and start+unit.end>selection[0])
                ink=HOST_SELECTED if selected else styles['text']
                plane=100 if selected else 10
                if x>=textrect.right: break
                if x>=textrect.x and x+unit.width<=textrect.right:
                    if unit.glyph.isspace():
                        for delta in range(unit.width): canvas.put(x+delta,y,' ',ink,plane)
                    else: canvas.put(x,y,unit.glyph,ink,plane)
                column+=unit.width
            # A selected newline has a visible cell without selecting the next line.
            end=self.doc.line_end(row)
            if selection and selection[0]<=end<selection[1] and end<len(self.doc.text):
                x=textrect.x+column-memory.scroll_x
                if textrect.contains(x,y): canvas.put(x,y,' ',HOST_SELECTED,100)
        cy=rect.y+cursor_row-memory.scroll
        cx=textrect.x+cursor_column-memory.scroll_x
        if textrect.contains(cx,cy) and self.layout.focus==Tile.EDIT and not self.overlays:
            self.screen_cursor=Point(x=cx,y=cy); self.show_cursor=True
            # Host caret contrast is independent of theme colours. The terminal's
            # physical cursor is also positioned here, including mono terminals.
            index=cy*canvas.width+cx; cell=canvas.cells[index]
            if not cell.continuation: canvas.put(cx,cy,cell.glyph or ' ',HOST_CARET,110)

    def paint_tree(self, canvas: Canvas, rect: Rect, styles: Mapping[str,Ink]) -> None:
        rows=self.tree_rows(); memory=self.memories[Tile.FILESYSTEM]
        if not rows and self._tree_request is not None:
            canvas.text(rect.x,rect.y,'Loading filesystem…',styles['muted'],10,rect,self.config.ascii)
            return
        memory.row=max(0,min(memory.row,max(0,len(rows)-1)))
        memory.scroll=max(0,min(memory.scroll,max(0,len(rows)-1)))
        if not rows:
            label='(GitHub tree: F5 to load)' if self._active_state().github else '(empty workspace)'
            canvas.text(rect.x,rect.y,label,styles['muted'],10,rect,self.config.ascii); return
        files=self.files; github=self._active_state().github; geometry=self.geometry
        def current() -> bool:
            return (self.files is files and self.tree_cache is rows and self.geometry is geometry
                    and self.memories[Tile.FILESYSTEM] is memory and self._active_state().github==github)
        for offset in range(rect.h):
            i=memory.scroll+offset
            if i>=len(rows): break
            path,depth,isdir,unsafe=rows[i]; y=rect.y+offset
            selected=i==memory.row
            ink=HOST_SELECTED if selected else styles['tree']
            if selected: canvas.fill(Rect(rect.x,y,rect.w,1),ink,plane=100)
            expanded=self._tree_key(path) in memory.expanded
            marker=('v' if expanded else '>') if isdir else '! ' if unsafe else ' '
            label='  '*min(depth,20)+marker+' '+path.name+('/' if isdir else '')
            canvas.text(rect.x,y,label,ink,100 if selected else 10,rect,self.config.ascii)
            self.add_hit(Rect(rect.x,y,rect.w,1),'tree.point',{'row':i},Tile.FILESYSTEM,'row',current=current)
            if isdir:
                self.add_hit(Rect(rect.x+min(depth,20)*2,y,1,1).intersect(rect),
                             'tree.toggle',{'row':i},Tile.FILESYSTEM,'row',current=current)

    def paint_contents(self, canvas: Canvas, rect: Rect, styles: Mapping[str,Ink]) -> None:
        rows=self.contents_rows(); memory=self.memories[Tile.CONTENTS]
        memory.row=max(0,min(memory.row,max(0,len(rows)-1)))
        memory.scroll=max(0,min(memory.scroll,max(0,len(rows)-1)))
        if not rows:
            text='(no matching headings)' if memory.filter else '(no headings yet)'
            canvas.text(rect.x,rect.y,text,styles['muted'],10,rect,self.config.ascii); return
        document_id=self.active_document_id; doc=self.doc; generation=doc.generation
        parsed=self.parsed; collapsed=self.contents_collapsed; serial=self._contents_navigation_serial
        filter_text=memory.filter; geometry=self.geometry
        def current() -> bool:
            return (self.active_document_id==document_id and self.doc is doc and doc.generation==generation
                    and self.parsed is parsed and self.contents_collapsed is collapsed
                    and self._contents_navigation_serial==serial and self.geometry is geometry
                    and self.memories[Tile.CONTENTS] is memory and memory.filter==filter_text)
        for offset in range(rect.h):
            i=memory.scroll+offset
            if i>=len(rows): break
            heading=rows[i]; y=rect.y+offset; selected=i==memory.row
            ink=HOST_SELECTED if selected else styles['heading']
            if selected: canvas.fill(Rect(rect.x,y,rect.w,1),ink,plane=100)
            indent=min(heading.level-1,5)*2
            marker='>' if heading.slug in self.contents_collapsed else '-'
            canvas.text(rect.x,y,' '*indent+marker+' '+heading.title,ink,100 if selected else 10,rect,self.config.ascii)
            self.add_hit(Rect(rect.x,y,rect.w,1),'contents.point',{'row':i},Tile.CONTENTS,'row',current=current)
            self.add_hit(Rect(rect.x+indent,y,1,1).intersect(rect),'contents.toggle',{'row':i},Tile.CONTENTS,'row',current=current)

    def paint_view(self, canvas: Canvas, rect: Rect, styles: Mapping[str,Ink]) -> None:
        self.preview_width=max(1,rect.w)
        memory=self.memories[Tile.VIEW]
        memory.scroll=max(0,min(memory.scroll,max(0,len(self.preview.rows)-1)))
        document_id=self.active_document_id; doc=self.doc; generation=doc.generation
        preview=self.preview; files=self.files; path=doc.path
        github=self._active_state().github; ascii_only=self.config.ascii
        def current() -> bool:
            return (self.active_document_id==document_id and self.doc is doc and doc.generation==generation
                    and self.preview is preview and preview.generation==generation and self.files is files
                    and doc.path==path and self._active_state().github==github and self.config.ascii==ascii_only)
        selected_url=self._view_links[self._selected_link] if self._view_links and self._selected_link<len(self._view_links) else ''
        for offset in range(rect.h):
            i=memory.scroll+offset
            if i>=len(self.preview.rows): break
            row=self.preview.rows[i]; y=rect.y+offset; x=rect.x
            self.add_hit(Rect(rect.x,y,rect.w,1),'view.point',{'row':i},Tile.VIEW,'preview',current=current)
            for span in row.spans:
                ink=styles.get(span.role,styles['text'])
                if span.bold or span.italic or span.strike:
                    ink=replace(ink,bold=ink.bold or span.bold,italic=ink.italic or span.italic,strike=ink.strike or span.strike)
                plane=10
                if span.link:
                    ink=replace(ink,underline=True)
                    if span.link==selected_url: ink=HOST_SELECTED; plane=100
                drawn=canvas.text(x,y,span.text,ink,plane,rect,self.config.ascii)
                if span.link and self.preview.generation==self.doc.generation:
                    self.add_hit(Rect(x,y,drawn,1).intersect(rect),'view.link',{'url':span.link},Tile.VIEW,'link',current=current)
                x+=drawn
                if x>=rect.right: break

    def paint_overlay(self, canvas: Canvas, overlay: Overlay, stack_index: int) -> None:
        plane=200+stack_index*10
        current=lambda:self.overlay_pointer_current(overlay,stack_index)
        width,height=canvas.width,canvas.height
        if overlay.kind=='menu' and overlay.parent is not None and stack_index:
            parent_tag,parent_row=overlay.parent
            parent=self.overlays[stack_index-1]
            if parent.tag==parent_tag:
                # Parent width, clamped origin and visible list window may all
                # change on resize. Follow its current painted row each frame.
                overlay.anchor=(parent.rect.right-1,parent.list_y+parent_row-parent.scroll)
        # A modal owns input already, so on short terminals its body can use
        # the ribbon/status rows instead of hiding all operational controls.
        compact=height<8
        available_h=height if compact else height-2
        if overlay.kind=='menu':
            w=min(width,max(8,min(58,max((width_of(i.label)+4 for i in overlay.items),default=16))))
            h=min(available_h,len(overlay.items)+2)
        elif overlay.kind in ('theme','palette','picker','workspace','settings'):
            w=min(width,76); h=min(available_h,max(6,min(22,len(overlay.items)+5)))
        elif overlay.kind=='confirm':
            w=min(width,76)
            lines=textwrap.wrap(display_text(overlay.message),max(1,w-4))
            h=min(available_h,max(6,len(lines)+len(overlay.actions)+4))
        elif overlay.kind=='input': w=min(width,88); h=min(available_h,9 if overlay.message else 7)
        else: w=min(width,100); h=min(available_h,30)
        if overlay.kind=='menu' and overlay.anchor:
            x,y=overlay.anchor
            if x+w>width:
                parent=self.overlays[stack_index-1] if stack_index else None
                x=parent.rect.x-w+1 if parent else width-w
            top=0 if compact else 1
            x=max(0,min(width-w,x)); y=max(top,min(height-h-(0 if compact else 1),y))
        else:
            x=max(0,(width-w)//2); y=max(0 if compact else 1,(height-h)//2)
        overlay.rect=Rect(x,y,w,h)
        canvas.fill(overlay.rect,HOST_DIALOG,plane=plane)
        canvas.box(overlay.rect,HOST_FOCUS,plane, self.config.ascii)
        inner=overlay.rect.inset(1)
        if h<=4:
            # Keep the title/close row, then use the bottom border for content.
            # At one row the title still supplies a visible close target.
            inset=1 if w>2 else 0
            inner=Rect(x+inset,y+1,w-2*inset,max(0,h-1))
        overlay.field_rect=None
        overlay.list_height=0
        if w>=5:
            title=' '+overlay.title+' '
            canvas.text(x+1,y,title,HOST_FOCUS,plane,Rect(x+1,y,max(0,w-5),1),self.config.ascii)
            canvas.text(x+w-4,y,'[x]',HOST_CHROME,plane)
            self.add_hit(Rect(x+w-4,y,3,1),'overlay.cancel',{'tag':overlay.tag},z=plane,current=current)
        overlay.list_y=inner.y
        if overlay.kind=='menu':
            self.paint_overlay_items(canvas,overlay,inner,plane,current=current)
        elif overlay.kind in ('palette','theme','picker','workspace','settings'):
            if overlay.editor:
                overlay.input_y=inner.y
                self.paint_field(canvas,overlay,Rect(inner.x,inner.y,inner.w,1),plane,current=current)
                overlay.list_y=inner.y+(2 if inner.h>3 else 1)
                if overlay.message and inner.h>3:
                    canvas.text(inner.x,inner.y+1,overlay.message,HOST_DIALOG,plane,Rect(inner.x,inner.y+1,inner.w,1),self.config.ascii)
            else:
                if inner.h>=4:
                    canvas.text(inner.x,inner.y,overlay.message or 'Preview: arrows · commit: Enter · cancel: Esc',HOST_DIALOG,plane,inner,self.config.ascii)
                overlay.list_y=inner.y+(2 if inner.h>=4 else 0)
            self.paint_overlay_items(canvas,overlay,Rect(inner.x,overlay.list_y,inner.w,max(0,inner.bottom-overlay.list_y)),plane,current=current)
        elif overlay.kind=='input':
            lines=textwrap.wrap(display_text(overlay.message,self.config.ascii),max(1,inner.w))
            for offset,line in enumerate(lines[:max(0,inner.h-3)]):
                canvas.text(inner.x,inner.y+offset,line,HOST_DIALOG,plane,inner,self.config.ascii)
            overlay.input_y=min(inner.bottom-2,inner.y+min(len(lines),max(0,inner.h-3))+1)
            overlay.input_y=max(inner.y,overlay.input_y)
            self.paint_field(canvas,overlay,Rect(inner.x,overlay.input_y,inner.w,1),plane,current=current)
            if inner.h>=3:
                self.paint_button(canvas,'[ Accept: Enter ]',Rect(inner.x,inner.bottom-1,min(19,inner.w),1),'overlay.accept',plane,payload={'tag':overlay.tag},current=current)
                if inner.w>20: self.paint_button(canvas,'[ Cancel: Esc ]',Rect(inner.x+20,inner.bottom-1,min(16,inner.w-20),1),'overlay.cancel',plane,payload={'tag':overlay.tag},current=current)
        elif overlay.kind=='confirm':
            lines=textwrap.wrap(display_text(overlay.message,self.config.ascii),max(1,inner.w))
            capacity=min(len(overlay.actions),inner.h)
            overlay.list_height=capacity
            overlay.scroll=max(0,min(overlay.scroll,max(0,len(overlay.actions)-capacity)))
            if overlay.index<overlay.scroll: overlay.scroll=overlay.index
            elif capacity and overlay.index>=overlay.scroll+capacity: overlay.scroll=overlay.index-capacity+1
            count=min(len(lines),max(0,inner.h-capacity-1))
            for offset,line in enumerate(lines[:count]): canvas.text(inner.x,inner.y+offset,line,HOST_DIALOG,plane,inner,self.config.ascii)
            base=inner.bottom-capacity
            actions=overlay.actions
            for offset in range(capacity):
                i=overlay.scroll+offset; label=overlay.actions[i][0]; iy=base+offset
                ink=HOST_SELECTED if i==overlay.index else HOST_DIALOG
                r=Rect(inner.x,iy,inner.w,1); canvas.fill(r,ink,plane=plane)
                prefix=('> ' if i==overlay.index else '  ') if inner.w>=3 else ''
                canvas.text(inner.x,iy,prefix+label,ink,plane,r,self.config.ascii)
                def action_current(index=i,action=actions[i]) -> bool:
                    return (current() and overlay.actions is actions and index<len(actions)
                            and actions[index] is action)
                self.add_hit(r,'overlay.action',{'row':i,'tag':overlay.tag},role='overlay.row',z=plane,current=action_current)
        else:
            message=overlay.runner.output if overlay.runner else overlay.message
            if overlay.runner:
                runner=overlay.runner
                result='Running' if self._script_active(runner) else ('Cancelled' if runner.cancelled else 'Exit code: '+str(runner.returncode))
                message+='\n\n['+result+(' · output truncated' if runner.truncated else '')+']'
            lines=[]
            for raw in str(message).split('\n'):
                lines.extend(textwrap.wrap(display_text(raw,self.config.ascii),max(1,inner.w),replace_whitespace=False,drop_whitespace=False) or [''])
                if len(lines)>20000: break
            rh=max(0,inner.h-1)
            overlay.scroll=max(0,min(overlay.scroll,max(0,len(lines)-rh)))
            for offset,line in enumerate(lines[overlay.scroll:overlay.scroll+rh]):
                canvas.text(inner.x,inner.y+offset,line,HOST_DIALOG,plane,inner,self.config.ascii)
            label='[ Cancel process: Ctrl+C ]' if self._script_active(overlay.runner) else '[ Close: Escape ]'
            command='script.cancel' if self._script_active(overlay.runner) else 'overlay.cancel'
            if inner.h: self.paint_button(canvas,label,Rect(inner.x,inner.bottom-1,min(len(label),inner.w),1),command,plane,payload={'tag':overlay.tag},current=current)
        overlay.painted=True

    def paint_button(self, canvas: Canvas, text: str, rect: Rect, command: str, plane: int,
                     *, payload: Any = None, current: Callable[[],bool] | None = None) -> None:
        canvas.fill(rect,HOST_FOCUS,plane=plane); canvas.text(rect.x,rect.y,text,HOST_FOCUS,plane,rect,self.config.ascii)
        self.add_hit(rect,command,payload,z=plane,current=current)

    def paint_overlay_items(self, canvas: Canvas, overlay: Overlay, rect: Rect, plane: int,
                            *, current: Callable[[],bool] | None = None) -> None:
        owner_current=current or (lambda:self.overlay_pointer_current(overlay))
        overlay.list_y=rect.y
        overlay.list_height=rect.h
        overlay.scroll=max(0,min(overlay.scroll,max(0,len(overlay.items)-max(1,rect.h))))
        if overlay.index<overlay.scroll: overlay.scroll=overlay.index
        if overlay.index>=overlay.scroll+rect.h and rect.h: overlay.scroll=overlay.index-rect.h+1
        items=overlay.items
        painted_rect=overlay.rect; scroll=overlay.scroll
        for offset in range(rect.h):
            i=overlay.scroll+offset
            if i>=len(overlay.items): break
            item=overlay.items[i]; y=rect.y+offset
            ink=HOST_SELECTED if i==overlay.index else HOST_DIALOG
            if not item.enabled: ink=replace(ink,dim=True)
            if item.destructive: ink=replace(ink,fg='#ff9c9c')
            canvas.fill(Rect(rect.x,y,rect.w,1),ink,plane=plane)
            prefix=('> ' if i==overlay.index else '  ') if rect.w>=3 else ''
            label=prefix+item.label
            canvas.text(rect.x,y,label,ink,plane,Rect(rect.x,y,max(0,rect.w-int(bool(item.children))),1),self.config.ascii)
            if item.children and rect.w: canvas.text(rect.right-1,y,'>',ink,plane)
            if i==overlay.hover and i!=overlay.index and rect.w:
                canvas.put(rect.x,y,':',replace(HOST_DIALOG,underline=True),plane)
            if item.enabled:
                def row_current(index=i,item=item) -> bool:
                    return (owner_current() and overlay.items is items and index<len(items)
                            and items[index] is item and overlay.rect==painted_rect
                            and overlay.scroll==scroll and overlay.list_y==rect.y and overlay.list_height==rect.h)
                self.add_hit(Rect(rect.x,y,rect.w,1),'overlay.row',{'row':i,'tag':overlay.tag},role='overlay.row',z=plane,current=row_current)

    def paint_field(self, canvas: Canvas, overlay: Overlay, rect: Rect, plane: int,
                    *, current: Callable[[],bool] | None = None) -> None:
        rect=rect.intersect(canvas.bounds)
        overlay.field_rect=None
        if not overlay.editor or rect.w<1 or rect.h<1: return
        overlay.field_rect=rect
        doc=overlay.editor; cursor=width_of(doc.text[:doc.cursor],self.config.ascii)
        # Growing a field (or shortening its text) should reveal any prefix
        # that now fits, while still reserving the end-of-text caret cell.
        overlay.field_scroll=max(0,min(overlay.field_scroll,
                                      max(0,width_of(doc.text,self.config.ascii)-rect.w+1)))
        if cursor<overlay.field_scroll: overlay.field_scroll=cursor
        elif cursor>=overlay.field_scroll+rect.w: overlay.field_scroll=cursor-rect.w+1
        canvas.fill(rect,HOST_FIELD,plane=plane); column=0
        for unit in display_units(doc.text,self.config.ascii):
            x=rect.x+column-overlay.field_scroll
            selected=bool(doc.selection and unit.start<doc.selection[1] and unit.end>doc.selection[0])
            ink=HOST_SELECTED if selected else HOST_FIELD
            if x>=rect.x and x+unit.width<=rect.right: canvas.put(x,rect.y,unit.glyph,ink,plane)
            column+=unit.width
        owner_current=current or (lambda:self.overlay_pointer_current(overlay))
        generation=doc.generation; scroll=overlay.field_scroll; ascii_only=self.config.ascii
        def field_current() -> bool:
            return (owner_current() and overlay.editor is doc and doc.generation==generation
                    and overlay.field_scroll==scroll and overlay.field_rect==rect and self.config.ascii==ascii_only)
        self.add_hit(rect,'overlay.field',{'tag':overlay.tag},role='overlay.field',z=plane,current=field_current)
        if overlay is self.overlays[-1]:
            cx=max(rect.x,min(rect.right-1,rect.x+cursor-overlay.field_scroll))
            self.screen_cursor=Point(x=cx,y=rect.y); self.show_cursor=True
            cell=canvas.cells[rect.y*canvas.width+cx]
            if not cell.continuation: canvas.put(cx,rect.y,cell.glyph or ' ',HOST_CARET,plane+1)

    # =========================================================================
    # 12. Bounded asynchronous work and portable prompt_toolkit terminal adapter
    # =========================================================================
    def tick_once(self, now: float | None = None) -> None:
        self._cancel_obsolete_startup_documents()
        self._cancel_obsolete_startup_recovery()
        self._cancel_obsolete_recovery_reads()
        self._poll_io()
        if self.github_worker: self._poll_io(self.github_worker)
        self._poll_tree()
        now=time.monotonic() if now is None else now
        elapsed=max(0,min(.25,now-self.last_tick)); self.last_tick=now
        if self.terminal_focused: self.clock+=elapsed
        self._poll_document_search()
        if self._pending_fragment and not self._fragment_is_current():
            self._pending_fragment=None
        if self.worker:
            result=self.worker.poll()
            if result:
                if len(result)==4:
                    document_id,generation,width,payload=result
                    if self.accept_preview(generation,width,payload,document_id):
                        self.invalidate()
                else:
                    generation,width,payload=result
                    if self.accept_preview(generation,width,payload): self.invalidate()
            desired=(self.doc.generation,self.preview_width)
            if desired!=self.requested_parse and now-self.doc.last_edit>=self.config.get('session','parse_debounce_ms')/1000:
                self._request_preview()
        if self.capture and self.capture.kind=='editor' and self.geometry and Tile.EDIT in self.geometry.contents:
            rect=self.geometry.contents[Tile.EDIT]; x,y=self.capture.pointer
            delta=-1 if y<rect.y else 1 if y>=rect.bottom else 0
            if delta:
                memory=self.memories[Tile.EDIT]
                memory.scroll=max(0,min(max(0,self.doc.line_count-1),memory.scroll+delta))
                self.drag({'x':x,'y':y}); self.invalidate()
        if self.hover_due and now>=self.hover_due[2]:
            tag,index,_,current=self.hover_due; self.hover_due=None
            overlay=next((o for o in self.overlays if o.tag==tag),None)
            if (overlay and self.overlay_pointer_current(overlay) and (current is None or current())
                    and overlay.hover==index and index<len(overlay.items) and overlay.items[index].children):
                self.open_submenu(overlay,index); self.invalidate()
        if self.hover_close_due and now>=self.hover_close_due[1]:
            tag,_,children,current=self.hover_close_due; self.hover_close_due=None
            for index,overlay in enumerate(self.overlays):
                if overlay.tag==tag:
                    remaining=self.overlays[index+1:]
                    if (self.overlay_pointer_current(overlay) and (current is None or current())
                            and tuple(item.tag for item in remaining)==children
                            and all(item.kind=='menu' for item in remaining)):
                        while len(self.overlays)>index+1: self.close_overlay(False)
                    break
        if self.store and not self._closing:
            try:
                if now-self._last_recovery_time>=self.config.get('session','recovery_seconds'):
                    self.persist_recovery(); self._last_recovery_time=now
                if now-self._last_session_time>=self.config.get('session','save_seconds'):
                    self.persist_session(); self._last_session_time=now
            except (MDBMError,OSError) as exc:
                self._last_recovery_time=now; self._last_session_time=now
                self.status('State write failed: '+display_text(exc),True)
        if self.terminal_focused and self.config.motion not in ('off','reduced') and self.theme.animations:
            self.invalidate()

    async def ticker(self) -> None:
        while not self.exit_requested:
            self.tick_once()
            await asyncio.sleep(1/max(1,min(30,self.theme.fps,self.config.get('session','fps'))))

    def run(self, input_: Any = None, output: Any = None,
            initial_github: GitHubLocation | None = None) -> None:
        control=WorkspaceControl(self)
        window=Window(content=control,wrap_lines=False,always_hide_cursor=False,
                      dont_extend_width=False,dont_extend_height=False)
        def depth() -> ColorDepth:
            return {'truecolour':ColorDepth.DEPTH_24_BIT,'256':ColorDepth.DEPTH_8_BIT,
                    '16':ColorDepth.DEPTH_4_BIT,'mono':ColorDepth.DEPTH_1_BIT}[self.config.depth]
        self.app=Application(layout=Layout(window),key_bindings=self.build_bindings(),
            full_screen=True,mouse_support=self.config.get('capabilities','mouse'),
            color_depth=depth,style=PTStyle([]),min_redraw_interval=1/60,
            max_render_postpone_time=.03,input=input_,output=output)
        self.worker=PreviewWorker(); self.search_worker=DocumentSearchWorker()
        self.io_worker=SerialIOWorker()
        self.github_worker=GitHubIOWorker()
        self.tree_worker=FilesystemTreeWorker()
        def ready() -> None:
            self.last_tick=time.monotonic()
            self._start_startup_documents(); self._start_startup_recovery(); self.create_task(self.ticker())
            if initial_github is not None: self.open_github_location(initial_github)
        try:
            with terminal_focus_protocol(self.app,self.config.get('capabilities','terminal_focus')):
                self.app.run(pre_run=ready,set_exception_handler=False)
        finally:
            self._shutting_down=True
            if self.tree_worker:
                self.tree_worker.close(); self.tree_worker=None; self._tree_request=None
            self._cancel_obsolete_startup_documents()
            self._cancel_obsolete_startup_recovery()
            self.github.close()
            if self.github_worker:
                self.github_worker.close(); self.github_worker=None
            self._pending_github.clear()
            self._cancel_obsolete_recovery_reads()
            if self.worker: self.worker.close()
            if self.search_worker: self.search_worker.close()
            if self.io_worker:
                io_worker=self.io_worker
                io_worker.close(); self.io_worker=None
                while io_worker.busy(): self._poll_io(io_worker)
            self._finish_persistence()
            self.app=None
        # An original terminal exception (including KeyboardInterrupt) passes
        # through the finally block unchanged. A normal return must report a
        # failed final write instead of claiming successful shutdown.
        if self._shutdown_error is not None: raise self._shutdown_error


# Colours and styles for protected controls are host literals, never theme data.
HOST_CHROME=Ink('#dce3ec','#172132')
HOST_FOCUS=Ink('#ffffff','#245c77',bold=True)
HOST_SELECTED=Ink('#ffffff','#315998',bold=True,mono_reverse=True)
HOST_CARET=Ink('#101824','#ffffff',bold=True,mono_reverse=True)
HOST_ERROR=Ink('#ffffff','#7a2430',bold=True)
HOST_DIALOG=Ink('#f0f3f6','#182436')
HOST_FIELD=Ink('#ffffff','#0d1420')


class WorkspaceControl(UIControl):
    """PTY/Win32 backend translates events; it never owns application geometry."""
    def __init__(self, workspace: Workspace): self.workspace=workspace
    def is_focusable(self) -> bool: return True

    def create_content(self, width: int, height: int) -> UIContent:
        canvas=self.workspace.frame(width,height)
        lines=[canvas.line_fragments(y,self.workspace.config.depth) for y in range(canvas.height)]
        return UIContent(get_line=lambda y:lines[y] if 0<=y<len(lines) else [],
            line_count=canvas.height,cursor_position=self.workspace.screen_cursor,
            show_cursor=self.workspace.show_cursor)

    def mouse_handler(self, event: Any) -> None:
        types={MouseEventType.MOUSE_DOWN:'down',MouseEventType.MOUSE_UP:'up',
               MouseEventType.MOUSE_MOVE:'move',MouseEventType.SCROLL_UP:'scroll_up',
               MouseEventType.SCROLL_DOWN:'scroll_down'}
        buttons={MouseButton.LEFT:'left',MouseButton.RIGHT:'right',MouseButton.MIDDLE:'middle'}
        type_=types.get(event.event_type)
        if type_:
            self.workspace.mouse(type_,event.position.x,event.position.y,buttons.get(event.button,'left'),
                                 MouseModifier.SHIFT in event.modifiers)


@contextlib.contextmanager
def terminal_focus_protocol(app: Application, enabled: bool = True) -> Iterator[None]:
    """Host-owned VT focus reporting. Restore the input table even after crashes.

    prompt_toolkit exposes no portable focus-in/out binding; these two otherwise
    unused function keys are reserved internally. Win32 non-VT output simply
    skips the protocol. No theme or document bytes enter this channel.
    """
    if not enabled or not hasattr(app.output,'write_raw'):
        yield; return
    from prompt_toolkit.input.ansi_escape_sequences import ANSI_SEQUENCES
    sentinel=object(); previous={k:ANSI_SEQUENCES.get(k,sentinel) for k in ('\x1b[I','\x1b[O')}
    ANSI_SEQUENCES['\x1b[I']=Keys.F23; ANSI_SEQUENCES['\x1b[O']=Keys.F24
    try:
        app.output.write_raw('\x1b[?1004h'); app.output.flush()
        yield
    finally:
        with contextlib.suppress(Exception): app.output.write_raw('\x1b[?1004l'); app.output.flush()
        for key,value in previous.items():
            if value is sentinel: ANSI_SEQUENCES.pop(key,None)
            else: ANSI_SEQUENCES[key]=value


# =============================================================================
# 13. CLI: validation/diagnostics are noninteractive and never write recovery state
# =============================================================================
def main(argv: Sequence[str] | None = None) -> int:
    parser=argparse.ArgumentParser(description='MDBM: a cell-native Markdown terminal workspace')
    parser.add_argument('path',nargs='?',help='Local Markdown file/directory or public HTTPS GitHub URL')
    parser.add_argument('--config',type=Path,default=APP_DIR/'mdbm.conf' if (APP_DIR/'mdbm.conf').is_file() else Path.cwd()/'mdbm.conf')
    parser.add_argument('--theme',metavar='ID',help='Stable theme ID')
    parser.add_argument('--safe-theme',action='store_true',help='Use the embedded minimal theme')
    parser.add_argument('--validate-theme',type=Path,metavar='PATH',help='Validate a theme without launching')
    parser.add_argument('--no-restore',action='store_true',help='Do not restore session or recovery snapshots')
    parser.add_argument('--diagnostics',action='store_true',help='Print capabilities, versions and validation diagnostics')
    parser.add_argument('--snapshot',metavar='WIDTHxHEIGHT',help='Deterministic UTF-8 plain-text render; does not write session state')
    parser.add_argument('--version',action='version',version='MDBM '+VERSION)
    args=parser.parse_args(argv)
    workspace: Workspace | None=None
    reported_shutdown_error=False
    try:
        snapshot_size=None
        if args.snapshot:
            match=re.fullmatch(r'(\d{1,4})x(\d{1,3})',args.snapshot)
            if not match: raise MDBMError('--snapshot expects WIDTHxHEIGHT')
            width,height=map(int,match.groups())
            if not 8<=width<=400 or not 4<=height<=120: raise MDBMError('Snapshot bounds: 8..400 columns, 4..120 rows')
            snapshot_size=(width,height)
        config=load_config(args.config)
        if args.validate_theme:
            directories=[config.base/Path(p) for p in config.get('appearance','theme_directories')]
            directories.extend([DATA_DIR/'themes',args.validate_theme.absolute().parent])
            catalog=ThemeCatalog(directories)
            raw=ThemeCompiler.read(args.validate_theme)
            theme=ThemeCompiler({**catalog.raw,raw.get('id','candidate'):raw}).compile(raw)
            print(f'VALID {theme.id} · md-editor-theme/1.1 · {len(theme.layers)} layers · SHA256 {theme.digest}')
            return 0
        headless=bool(args.diagnostics or args.snapshot)
        target=args.path
        remote=None
        if target and '://' in target:
            remote=parse_github_url(target)
            if remote is None: raise PathError('Only public HTTPS GitHub Markdown URLs open inside MDBM.')
        local=Path(target) if target and remote is None else None
        workspace=Workspace(config,local,args.theme,args.safe_theme,not args.no_restore,
                            persist=not headless,defer_recovery=not headless,defer_documents=not headless)
        if remote is not None and headless: workspace.open_github_location(remote)
        if args.diagnostics:
            print(workspace.diagnostics_text()); return 0
        if args.snapshot:
            if workspace.initial_source_error: raise PathError(workspace.initial_source_error)
            assert snapshot_size is not None
            width,height=snapshot_size
            workspace.clock=0; workspace.session_seed=17
            workspace.frame(width,height); workspace.parse_sync(workspace.preview_width)
            snapshot=workspace.frame(width,height).plain()+'\n'
            # A redirected Windows stream can use a legacy code page even
            # though the canvas contains Unicode. Snapshots are UTF-8 exports;
            # do not discard cells or fail merely because stdout is piped.
            # Interactive terminal I/O remains owned by prompt_toolkit.
            binary=getattr(sys.stdout,'buffer',None)
            if binary is not None:
                sys.stdout.flush(); binary.write(snapshot.encode('utf-8')); binary.flush()
            else:
                sys.stdout.write(snapshot)  # Embedded callers / StringIO.
            return 0
        if not sys.stdin.isatty() or not sys.stdout.isatty():
            if workspace.store: workspace.store.close()
            raise MDBMError('Interactive mode requires a terminal. Use --snapshot or --diagnostics for headless output.')
        workspace.run(initial_github=remote); return 0
    except KeyboardInterrupt:
        message=('MDBM interrupted. Final persistence could not be completed.'
                 if workspace is not None and getattr(workspace,'_shutdown_error',None) is not None else
                 'MDBM interrupted. Unsaved content was retained in recovery where writable.')
        print(message,file=sys.stderr)
        return 130
    except (MDBMError,OSError,ValueError,TypeError,KeyError,AttributeError,RecursionError) as exc:
        print('MDBM: '+display_text(str(exc),not sys.stderr.isatty()),file=sys.stderr)
        reported_shutdown_error=workspace is not None and exc is getattr(workspace,'_shutdown_error',None)
        return 2
    finally:
        if workspace is not None:
            error=getattr(workspace,'_shutdown_error',None)
            if error is not None and not reported_shutdown_error:
                print('MDBM: '+display_text(str(error),not sys.stderr.isatty()),file=sys.stderr)
            workspace.github.close()
            if workspace.store: workspace.store.close()


if __name__=='__main__':
    raise SystemExit(main())
