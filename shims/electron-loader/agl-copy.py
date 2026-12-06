"""agl-copy.py: the glass copy of an Electron app, for the electron family's wrapper.

    python3 -I agl-copy.py <store>/<key> <command> <lib dir>

An Electron app whose fuses refuse a hook from outside (no NODE_OPTIONS, no
--inspect) loads one only from its own resources/app.asar. appglass never
touches the installed app: it keeps a user-owned copy of it in <store>/<key>/<sig>/
(sig: the app's files as stat sees them, and the loader's bytes), where
resources/app.asar is renamed _app.asar and a loader asar (agl-loader.js,
agl-hook.js, the app's own name) takes its place. An AppImage is unpacked
with its own runtime (--appimage-extract); a directory install, or a
flatpak's files (<command> is the deploy's files/ dir, the app's /app) are
copied with cp --reflink=auto (no extra space on btrfs or XFS). An update of
the app is a new sig: a new copy, and the copies of that key no process runs
from are deleted.

A folder app (resources/app with no asar: VS Code) keeps its folder, since
its own scripts name files in it: its package.json's main becomes the loader,
put in the folder as .cjs.

Prints the command of the copy to run (an AppImage's AppRun, the same file
of the directory install, or its Electron binary; for a flatpak the copy's
root, run as its /app with flatpak run --app-path), then for an AppImage
"appimage=<its path>" (APPIMAGE for its updater), then "vscode" for a VS
Code build (out/vs/workbench in its folder: the wrapper gives it the VS Code
stylesheet), exit 0; on any problem prints why on stderr and exits 1 (the
wrapper then starts the plain app).
"""

import glob
import hashlib
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile

LOADER = ("agl-loader.js", "agl-hook.js")
EXTRACT_TIMEOUT = 300


class Refused(Exception):
    pass


def is_appimage(path):
    """A type 2 AppImage: an ELF with "AI\\x02" at offset 8."""
    try:
        with open(path, "rb") as f:
            head = f.read(11)
    except OSError:
        return False
    return head[:4] == b"\x7fELF" and head[8:11] == b"AI\x02"


def is_flatpak(path):
    """A flatpak deploy's files/ dir (the app's /app): metadata beside it."""
    return os.path.isdir(path) and os.path.isfile(
        os.path.join(os.path.dirname(os.path.realpath(path)), "metadata"))


def electron_dir(path):
    """The directory holding resources/app.asar of the app that path (a
    binary or a script of a directory install, or a link to one) belongs
    to: path's own directory or the one above it, else None."""
    d = os.path.dirname(os.path.realpath(path))
    for dd in (d, os.path.dirname(d)):
        if os.path.isfile(os.path.join(dd, "resources", "app.asar")):
            return dd
    return None


def find_resources(root):
    """The shallowest resources/ dir holding app.asar (or a folder app,
    app/package.json) under root (depth 4)."""
    best = None
    for dp, dns, fns in os.walk(root):
        depth = os.path.relpath(dp, root).count(os.sep)
        if depth > 4:
            dns[:] = []
            continue
        dns.sort()
        if os.path.basename(dp) == "resources" and (
                "app.asar" in fns or os.path.isfile(os.path.join(dp, "app", "package.json"))):
            if best is None or depth < best[0]:
                best = (depth, dp)
    return best[1] if best else None


def biggest_elf(d):
    """The Electron executable next to resources/: the biggest ELF there."""
    best = None
    for n in sorted(os.listdir(d)):
        p = os.path.join(d, n)
        if not os.path.isfile(p) or os.path.islink(p) or not os.access(p, os.X_OK):
            continue
        try:
            with open(p, "rb") as f:
                if f.read(4) != b"\x7fELF":
                    continue
        except OSError:
            continue
        s = os.path.getsize(p)
        if best is None or s > best[0]:
            best = (s, p)
    return best[1] if best else None


def _stat(p):
    st = os.stat(p)
    return "%s %d %d %d" % (p, st.st_ino, st.st_size, st.st_mtime_ns)


def signature(source, kind, lib):
    """What a copy is made from: the app's files (stat only) and the loader's bytes."""
    h = hashlib.sha256()
    if kind in ("appimage", "flatpak"):
        # a flatpak update is a new deploy dir
        h.update(_stat(os.path.realpath(source)).encode())
    else:
        for rel in ("resources/app.asar", os.path.basename(biggest_elf(source) or "")):
            p = os.path.join(source, rel)
            if os.path.isfile(p):
                h.update(_stat(p).encode())
    for n in LOADER:
        with open(os.path.join(lib, n), "rb") as f:
            h.update(hashlib.sha256(f.read()).digest())
    return h.hexdigest()[:16]


def asar_header(path):
    with open(path, "rb") as f:
        head = f.read(16)
        if len(head) < 16:
            raise Refused("%s is not an asar archive" % path)
        hsize = struct.unpack("<I", head[4:8])[0]
        doc = json.loads(f.read(struct.unpack("<I", head[12:16])[0]))
    return doc, 8 + hsize


def asar_file(path, name):
    doc, base = asar_header(path)
    ent = doc["files"][name]
    with open(path, "rb") as f:
        f.seek(base + int(ent["offset"]))
        return f.read(int(ent["size"]))


def asar_pack(files):
    """An asar archive of {name: bytes} (one flat directory)."""
    tree, blobs, off = {"files": {}}, [], 0
    for n in sorted(files):
        tree["files"][n] = {"size": len(files[n]), "offset": str(off)}
        off += len(files[n])
        blobs.append(files[n])
    js = json.dumps(tree, separators=(",", ":")).encode()
    pad = (4 - len(js) % 4) % 4
    pickle = struct.pack("<II", len(js) + 4 + pad, len(js)) + js + b"\0" * pad
    return struct.pack("<II", 4, len(pickle)) + pickle + b"".join(blobs)


def loader_asar(real_asar, lib):
    """The loader asar for the app whose own asar is real_asar: its name,
    productName, desktopName and version (userData, the Wayland app-id and
    the single-instance lock stay the app's), main = agl-loader.js."""
    try:
        pkg = json.loads(asar_file(real_asar, "package.json"))
    except (OSError, KeyError, ValueError, TypeError) as e:
        raise Refused("cannot read package.json in %s (%s)" % (real_asar, e))
    if not isinstance(pkg, dict):
        raise Refused("package.json in %s is not an object" % real_asar)
    out = {k: pkg[k] for k in ("name", "productName", "desktopName", "version") if k in pkg}
    out["main"] = "agl-loader.js"
    files = {"package.json": json.dumps(out, indent=1).encode()}
    for n in LOADER:
        with open(os.path.join(lib, n), "rb") as f:
            files[n] = f.read()
    return asar_pack(files)


def loader_folder(app, lib):
    """A folder app's loader: package.json's main becomes agl-loader.cjs (the
    app's own main kept as aglMain), the loader and the hook beside it as
    .cjs (a "type": "module" package loads a .js as ESM)."""
    p = os.path.join(app, "package.json")
    try:
        with open(p, encoding="utf-8") as f:
            pkg = json.load(f)
    except (OSError, ValueError) as e:
        raise Refused("cannot read %s (%s)" % (p, e))
    if not isinstance(pkg, dict):
        raise Refused("%s is not an object" % p)
    pkg["aglMain"] = pkg.get("main") or "index.js"
    pkg["main"] = "agl-loader.cjs"
    os.unlink(p)        # the copy's own file, written anew
    with open(p, "w", encoding="utf-8") as f:
        json.dump(pkg, f, indent=1)
    for n in LOADER:
        shutil.copyfile(os.path.join(lib, n), os.path.join(app, n[:-3] + ".cjs"))


def unpack(source, kind, tmp):
    """The app's files under tmp: the AppImage's tree, or a copy of the dir."""
    if kind == "appimage":
        env = {k: v for k, v in os.environ.items() if not k.startswith(("APPIMAGE", "APPDIR"))}
        try:
            r = subprocess.run([os.path.realpath(source), "--appimage-extract"], cwd=tmp, env=env,
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.PIPE, timeout=EXTRACT_TIMEOUT)
        except (OSError, subprocess.SubprocessError) as e:
            raise Refused("cannot unpack %s: %s" % (source, e))
        root = os.path.join(tmp, "squashfs-root")
        if r.returncode != 0 or not os.path.isdir(root):
            raise Refused("cannot unpack %s: %s" % (
                source, r.stderr.decode("utf-8", "replace").strip()[-200:] or r.returncode))
        return root
    root = os.path.join(tmp, "root")
    r = subprocess.run(["cp", "-a", "--reflink=auto", "--", source, root],
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                       stderr=subprocess.PIPE)
    if r.returncode != 0:
        raise Refused("cannot copy %s: %s" % (source, r.stderr.decode("utf-8", "replace")
                                              .strip()[-200:]))
    return root


def entry(root, kind, command, source):
    """The file of the copy to run in place of command."""
    if kind == "flatpak":
        return root
    if kind == "appimage":
        p = os.path.join(root, "AppRun")
        if os.path.isfile(p) and os.access(p, os.X_OK):
            return p
        res = find_resources(root)
        p = biggest_elf(os.path.dirname(res)) if res else None
    else:
        real = os.path.realpath(command)
        rel = os.path.relpath(real, source)
        p = os.path.join(root, rel) if not rel.startswith(os.pardir) else None
        if not p or not os.path.isfile(p):
            # a command outside the app dir (a /usr/bin script): its Electron binary
            p = biggest_elf(root)
    if not p:
        raise Refused("no command to run in the copy")
    return p


def in_use(d, proc="/proc", rt=None):
    """A process runs from d (its executable is in it), or a flatpak instance
    that runs d as its /app (its info names it as app-path; inside, the
    executable is /app/...)."""
    d = os.path.realpath(d) + os.sep
    for pid in os.listdir(proc):
        if not pid.isdigit():
            continue
        try:
            if os.readlink(os.path.join(proc, pid, "exe")).startswith(d):
                return True
        except OSError:
            continue
    rt = os.environ.get("XDG_RUNTIME_DIR") if rt is None else rt
    for info in glob.glob(os.path.join(rt or "/nonexistent", ".flatpak", "*", "info")):
        try:
            with open(info, encoding="utf-8", errors="replace") as f:
                paths = [l.split("=", 1)[1].strip() for l in f if l.startswith("app-path=")]
            with open(os.path.join(os.path.dirname(info), "pid")) as f:
                alive = os.path.exists(os.path.join(proc, f.read().strip() or "x"))
        except OSError:
            continue
        if alive and any((p + os.sep).startswith(d) for p in paths):
            return True
    return False


def prune(keydir, keep):
    """Delete the copies of keydir no process runs from, but keep (and
    leftovers of a build that was killed)."""
    for n in sorted(os.listdir(keydir)):
        p = os.path.join(keydir, n)
        if n == keep or os.path.islink(p) or not os.path.isdir(p):
            continue
        if n.startswith(".tmp-"):
            try:
                pid = int(n.split("-")[1])
                os.kill(pid, 0)
                continue          # a build that still runs
            except (ValueError, IndexError, ProcessLookupError):
                pass
            except PermissionError:
                continue
        elif in_use(p):
            continue
        shutil.rmtree(p, ignore_errors=True)


def ensure(keydir, command, lib):
    """The copy of the app command starts (built when missing): the path to run."""
    if os.sep not in command:
        # a bare name from the launcher (Exec=proton-pass): the file on PATH it starts
        command = shutil.which(command) or command
    if is_appimage(command):
        kind, source = "appimage", os.path.realpath(command)
    elif is_flatpak(command):
        kind, source = "flatpak", os.path.realpath(command)
    else:
        kind, source = "dir", electron_dir(command)
        if source is None:
            raise Refused("%s: no resources/app.asar next to it" % command)
    sig = signature(source, kind, lib)
    dest = os.path.join(keydir, sig)
    done = os.path.join(dest, ".agl-copy.json")
    if not os.path.isfile(done):
        os.makedirs(keydir, mode=0o700, exist_ok=True)
        tmp = tempfile.mkdtemp(prefix=".tmp-%d-" % os.getpid(), dir=keydir)
        try:
            root = unpack(source, kind, tmp)
            res = find_resources(root)
            if res is None:
                raise Refused("%s holds no resources/app.asar: not an Electron app" % source)
            if os.path.isfile(os.path.join(res, "app.asar")):
                os.rename(os.path.join(res, "app.asar"), os.path.join(res, "_app.asar"))
                if os.path.isdir(os.path.join(res, "app.asar.unpacked")):
                    os.rename(os.path.join(res, "app.asar.unpacked"),
                              os.path.join(res, "_app.asar.unpacked"))
                with open(os.path.join(res, "app.asar"), "wb") as f:
                    f.write(loader_asar(os.path.join(res, "_app.asar"), lib))
            else:
                loader_folder(os.path.join(res, "app"), lib)
            run = entry(root, kind, command, source)
            with open(os.path.join(root, ".agl-copy.json"), "w") as f:
                json.dump({"source": source, "kind": kind, "run": os.path.relpath(run, root),
                           "vscode": os.path.isdir(os.path.join(res, "app", "out", "vs",
                                                                "workbench"))}, f)
            try:
                os.rename(root, dest)
            except OSError:
                if not os.path.isfile(done):      # another launch built it meanwhile
                    raise
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    with open(done) as f:
        run = os.path.normpath(os.path.join(dest, json.load(f)["run"]))
    prune(keydir, sig)
    return run, (source if kind == "appimage" else None)


def is_vscode(keydir, run):
    """The copy run belongs to is a VS Code build (recorded when it was made)."""
    dest = os.path.join(keydir, os.path.relpath(run, keydir).split(os.sep)[0])
    try:
        with open(os.path.join(dest, ".agl-copy.json")) as f:
            return json.load(f).get("vscode") is True
    except (OSError, ValueError):
        return False


def main(argv):
    if len(argv) != 4:
        print("usage: agl-copy.py <store>/<key> <command> <lib dir>", file=sys.stderr)
        return 2
    try:
        run, image = ensure(argv[1], argv[2], argv[3])
        print(run)
        if image:
            print("appimage=%s" % image)
        if is_vscode(argv[1], run):
            print("vscode")
    except (Refused, OSError, ValueError) as e:
        print("appglass-electron: %s" % e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
