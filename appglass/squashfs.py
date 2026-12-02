"""Names in an AppImage's squashfs, read as bytes: nothing in the image runs.

detect asks one thing of an AppImage: is there a file at this path in it
(resources/app.asar: an Electron app). Only the superblock, the inode table
and the directory table are read; no file data. Anything it does not know
(a type 1 image, a DwarFS runtime, an lzo or lz4 compressor, a damaged
table) answers None: the AppImage stays "not opened".
"""

import lzma
import struct
import zlib

MAGIC = b"hsqs"
META = 8192
MAX_DIR = 1 << 20          # a directory listing larger than this is not read
DIR_TYPES = (1, 8)


class Bad(Exception):
    pass


def _zstd():
    try:
        from compression import zstd
        return zstd.decompress
    except ImportError:
        pass
    try:
        import zstandard
        return lambda b: zstandard.ZstdDecompressor().decompress(b, max_output_size=META)
    except ImportError:
        return None


def offset(f):
    """Where the squashfs starts: after the ELF runtime (its section headers end it)."""
    f.seek(0)
    head = f.read(64)
    if head[:4] != b"\x7fELF" or head[4] != 2:
        raise Bad("not a 64-bit ELF")
    shoff, = struct.unpack_from("<Q", head, 0x28)
    shentsize, shnum = struct.unpack_from("<HH", head, 0x3A)
    return shoff + shentsize * shnum


class Image:
    def __init__(self, f):
        self.f = f
        self.base = offset(f)
        f.seek(self.base)
        sb = f.read(96)
        if len(sb) < 96 or sb[:4] != MAGIC:
            raise Bad("no squashfs after the runtime")
        comp, = struct.unpack_from("<H", sb, 20)
        major, = struct.unpack_from("<H", sb, 28)
        if major != 4:
            raise Bad("squashfs %d" % major)
        self.root, = struct.unpack_from("<Q", sb, 32)
        self.inodes, self.dirs = struct.unpack_from("<QQ", sb, 64)
        dec = {1: zlib.decompress, 2: lzma.decompress, 4: lzma.decompress, 6: _zstd()}.get(comp)
        if dec is None:
            raise Bad("compressor %d" % comp)
        self.dec = dec
        self.cache = {}

    def _block(self, pos):
        """(data, next block pos) of the metadata block at pos (relative to the image)."""
        if pos not in self.cache:
            self.f.seek(self.base + pos)
            hdr = self.f.read(2)
            if len(hdr) < 2:
                raise Bad("short table")
            n, = struct.unpack("<H", hdr)
            raw = self.f.read(n & 0x7fff)
            data = raw if n & 0x8000 else self.dec(raw)
            if len(data) > META:
                raise Bad("metadata block too large")
            self.cache[pos] = (data, pos + 2 + (n & 0x7fff))
        return self.cache[pos]

    def _read(self, table, block, off, size):
        """size bytes of a metadata stream from (table + block, off)."""
        out, pos = b"", table + block
        while len(out) < size:
            data, nxt = self._block(pos)
            out += data[off:off + size - len(out)]
            off, pos = 0, nxt
        return out

    def _inode(self, ref):
        """(type, (dir block, offset, size) or None) of the inode at ref."""
        block, off = ref >> 16, ref & 0xffff
        kind, = struct.unpack("<H", self._read(self.inodes, block, off, 2))
        if kind == 1:          # basic dir: 16 bytes of header, then its own 16
            start, _, size, boff = struct.unpack_from(
                "<IIHH", self._read(self.inodes, block, off, 32), 16)
        elif kind == 8:        # extended dir: 24 of its own (then its index)
            _, size, start, _, _, boff = struct.unpack_from(
                "<IIIIHH", self._read(self.inodes, block, off, 40), 16)
        else:
            return kind, None
        return kind, (start, boff, size)

    def listdir(self, ref):
        """{name: (inode ref, type)} of the directory at inode ref."""
        kind, loc = self._inode(ref)
        if kind not in DIR_TYPES:
            raise Bad("not a directory")
        start, boff, size = loc
        if size > MAX_DIR:
            raise Bad("directory too large")
        data = self._read(self.dirs, start, boff, max(size - 3, 0))
        out, i = {}, 0
        while i + 12 <= len(data):
            count, iblock, _ = struct.unpack_from("<III", data, i)
            i += 12
            for _ in range(count + 1):
                if i + 8 > len(data):
                    raise Bad("short directory")
                eoff, _, etype, nlen = struct.unpack_from("<HhHH", data, i)
                name = data[i + 8:i + 9 + nlen].decode("utf-8", "replace")
                i += 9 + nlen
                out[name] = ((iblock << 16) | eoff, etype)
        return out

    def exists(self, rel):
        ref = self.root
        for part in rel.strip("/").split("/"):
            ent = self.listdir(ref).get(part)
            if ent is None:
                return False
            ref = ent[0]
        return True


def has(path, rel):
    """True/False: the AppImage at path holds rel; None when it cannot be read."""
    try:
        with open(path, "rb") as f:
            return Image(f).exists(rel)
    except (OSError, Bad, ValueError, struct.error, zlib.error, lzma.LZMAError, KeyError):
        return None
    except Exception:     # a zstd error type differs by module
        return None
