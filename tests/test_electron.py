"""The generic Electron route (families/electron.py): any host Electron app
(an AppImage, a directory install) is routed by toolkit, waits for its check,
and runs from a user-owned copy whose app.asar is the appGlass loader
(shims/electron-loader/agl-copy.py); the installed app is never changed. An
AppImage is read as bytes (appglass/squashfs.py), never run, to find it."""

import importlib.util
import json
import os
import shutil
import struct
import subprocess
import tempfile
import unittest

from fixtures.sandbox import Sandbox
from fixtures.apps import elf, _w
from appglass import adapters, core, detect, shims, squashfs
from appglass.families import electron

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location(
    "agl_copy", os.path.join(REPO, "shims", "electron-loader", "agl-copy.py"))
agl = importlib.util.module_from_spec(spec)
spec.loader.exec_module(agl)


def asar(files):
    return agl.asar_pack({n: (d if isinstance(d, bytes) else d.encode()) for n, d in files.items()})


def app_dir(root, version="1.0.0", script=False):
    """A directory install: an ELF, resources/app.asar (+ unpacked), a launcher script."""
    d = os.path.join(root, "opt", "Thing")
    _w(os.path.join(d, "thing"), elf(["libc.so.6"]) + version.encode(), 0o755)
    _w(os.path.join(d, "libffmpeg.so"), b"\x7fELF small", 0o755)
    _w(os.path.join(d, "resources", "app.asar"), asar({
        "package.json": json.dumps({"name": "thing", "productName": "Thing",
                                    "version": version, "main": "main.js"}),
        "main.js": "console.log(1)"}))
    _w(os.path.join(d, "resources", "app.asar.unpacked", "native.node"), b"x")
    if script:
        _w(os.path.join(d, "thing.sh"), "#!/bin/sh\nexec \"$(dirname \"$0\")/thing\" \"$@\"\n",
           0o755)
    return d


def lib_dir(root):
    d = os.path.join(root, "lib")
    for n, (a, s) in electron.FILES.items():
        _w(os.path.join(d, n), shims.source(a, s))
    return d


# --- a squashfs v4 image written by hand (uncompressed metadata blocks) ------

def _meta(data):
    assert len(data) <= 8192
    return struct.pack("<H", len(data) | 0x8000) + data


def squash(tree):
    """An AppImage-shaped file: a 64-byte ELF header whose section headers
    end at 64, then a squashfs holding tree ({name: subtree dict | bytes})."""
    inodes, dirs = bytearray(), bytearray()
    n = [0]

    def add(name_tree):
        # children first (their refs go in the listing), then the dir inode
        ents = []
        for name in sorted(name_tree):
            sub = name_tree[name]
            if isinstance(sub, dict):
                ref = add(sub)
                ents.append((name, ref, 1))
            else:
                n[0] += 1
                ref = len(inodes)
                inodes.extend(struct.pack("<HHHHII", 2, 0o644, 0, 0, 0, n[0])
                              + struct.pack("<IIII", 0, 0xffffffff, 0, len(sub)))
                ents.append((name, ref, 2))
        listing = bytearray(struct.pack("<III", max(len(ents) - 1, 0), 0, 1))
        for name, ref, kind in ents:
            listing += struct.pack("<HhHH", ref, 0, kind, len(name) - 1) + name.encode()
        boff = len(dirs)
        dirs.extend(listing if ents else b"")
        n[0] += 1
        ref = len(inodes)
        inodes.extend(struct.pack("<HHHHII", 1, 0o755, 0, 0, 0, n[0])
                      + struct.pack("<IIHHI", 0, 2, len(listing) + 3 if ents else 3, boff, 0))
        return ref
    root = add(tree)
    it = _meta(bytes(inodes))
    dt = _meta(bytes(dirs))
    sb = struct.pack("<4sIIIIHHHHHHQQQQQQQQ", b"hsqs", n[0], 0, 131072, 0, 1, 17, 0, 1, 4, 0,
                     root, 96 + len(it) + len(dt), 0, 0xffffffffffffffff, 96, 96 + len(it),
                     0xffffffffffffffff, 0xffffffffffffffff)
    head = bytearray(64)
    head[:4] = b"\x7fELF"
    head[4] = 2
    head[8:11] = b"AI\x02"
    struct.pack_into("<Q", head, 0x28, 64)     # section headers at 64, none: image at 64
    struct.pack_into("<HH", head, 0x3A, 64, 0)
    return bytes(head) + sb + it + dt


class Squashfs(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="agl-sq-")
        self.addCleanup(shutil.rmtree, self.d)

    def img(self, tree):
        return _w(os.path.join(self.d, "X.AppImage"), squash(tree), 0o755)

    def test_finds_a_path_inside(self):
        p = self.img({"AppRun": b"#!/bin/sh", "resources": {"app.asar": b"asar"},
                      "usr": {"lib": {}}})
        self.assertIs(squashfs.has(p, "resources/app.asar"), True)
        self.assertIs(squashfs.has(p, "AppRun"), True)
        self.assertIs(squashfs.has(p, "resources/app"), False)
        self.assertIs(squashfs.has(p, "usr/lib/x"), False)
        self.assertIs(squashfs.has(p, "nothing"), False)

    def test_unreadable_is_none(self):
        self.assertIsNone(squashfs.has(_w(os.path.join(self.d, "e"), elf([]), 0o755), "x"))
        self.assertIsNone(squashfs.has(_w(os.path.join(self.d, "t"), b"text"), "x"))
        self.assertIsNone(squashfs.has(os.path.join(self.d, "gone"), "x"))

    def test_detect_reads_an_electron_appimage(self):
        """An Electron AppImage is strong electron evidence (no longer a
        guess from its name); another AppImage stays "not opened"."""
        sb = Sandbox()
        self.addCleanup(sb.cleanup)
        env = core.Env(sb.env)
        el = self.img({"AppRun": b"x", "resources": {"app.asar": b"a"}})
        pr = detect.Probe(env)
        pr.binary(el)
        self.assertEqual(pr.best(), "electron")
        self.assertIn("file resources/app.asar in the AppImage -> electron", pr.evidence())
        other = _w(os.path.join(self.d, "Tool.AppImage"), squash({"AppRun": b"x"}), 0o755)
        pr = detect.Probe(env)
        pr.binary(other)
        self.assertEqual(pr.best(), "unknown")

    def test_the_real_signal_appimage(self):
        import pwd
        p = os.path.join(pwd.getpwuid(os.getuid()).pw_dir, "AppImages", "Signal.AppImage")
        if not os.path.isfile(p) or squashfs._zstd() is None:
            self.skipTest("no Signal AppImage here")
        self.assertIs(squashfs.has(p, "resources/app.asar"), True)


def rec(**kw):
    r = {"key": "thing", "names": ["thing"], "toolkit": "electron",
         "evidence": ["file resources/app.asar next to the binary -> electron"], "strong": True,
         "fp": "f1", "classes": {}, "flatpak": None, "user_only": False,
         "desktop_id": "thing.desktop", "app_ids": ["^thing$"]}
    r.update(kw)
    return r


class Route(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="agl-el-")
        self.addCleanup(shutil.rmtree, self.d)

    def launcher(self, exec_):
        return _w(os.path.join(self.d, "thing.desktop"),
                  "[Desktop Entry]\nType=Application\nName=Thing\nExec=%s %%U\n" % exec_)

    def test_accepts(self):
        d = app_dir(self.d, script=True)
        self.assertIsNone(electron.accepts(rec(path=self.launcher(d + "/thing"))))
        self.assertIsNone(electron.accepts(rec(path=self.launcher(d + "/thing.sh"))))
        img = _w(os.path.join(self.d, "Sig.AppImage"), squash({"resources": {"app.asar": b""}}),
                 0o755)
        self.assertIsNone(electron.accepts(rec(path=self.launcher('"%s"' % img), user_only=True)))
        # a script elsewhere that starts the app: the copy would not be reached
        sh = _w(os.path.join(self.d, "bin", "thing"), "#!/bin/sh\nexec %s/thing\n" % d, 0o755)
        self.assertIn("not a file of the app's folder",
                      electron.accepts(rec(path=self.launcher(sh))))
        self.assertIn("flatpak", electron.accepts(rec(flatpak={"installation": "system"})))
        self.assertIn("starts nothing", electron.accepts(rec(path=self.launcher("/nonexistent/x"))))

    def test_resolve_by_toolkit(self):
        fams = core.discover()
        r = adapters.resolve(rec(path=self.launcher(app_dir(self.d) + "/thing")), fams)
        self.assertEqual((r["adapter"], r["family"], r["state"], r["generic"]),
                         ("electron-loader", "electron", "waiting", True))
        on = {"apps": {"thing": {"enabled": True}}}
        self.assertEqual(adapters.resolve(rec(path=self.launcher(app_dir(self.d) + "/thing")),
                                          fams, on)["state"], "glass")
        # the per-app families keep their apps
        for key, fam in (("feishin", "feishin"), ("obsidian", "obsidian"),
                         ("discord", "vencord")):
            r = adapters.resolve(rec(key=key, names=[key]), fams)
            self.assertEqual(r["family"], fam, key)
        # a guess from an AppImage's name is not enough
        weak = adapters.resolve(rec(strong=False, path=self.launcher(app_dir(self.d) + "/thing")),
                                fams)
        self.assertEqual(weak["state"], "opaque")
        # a password manager gets native routes only
        pw = adapters.resolve(rec(classes={"sensitive": "x"},
                                  path=self.launcher(app_dir(self.d) + "/thing")), fams)
        self.assertEqual(pw["state"], "opaque")

    def test_launcher_rewrite_and_unwrap(self):
        w = "/h/.local/bin/appglass-electron"
        t = ("[Desktop Entry]\nExec=\"/h/App Images/Signal.AppImage\" %U\n\n"
             "[Desktop Action n]\nExec=sig --new\nExec=\n")
        once = electron.launcher(t, w, "dsd-appimage-signal")
        self.assertIn('Exec=%s dsd-appimage-signal "/h/App Images/Signal.AppImage" %%U\n' % w,
                      once)
        self.assertIn("Exec=%s dsd-appimage-signal sig --new\n" % w, once)
        self.assertEqual(electron.launcher(once, w, "dsd-appimage-signal"), once)
        self.assertEqual(electron.unwrap(once, w), t)
        # detect sees through the wrapper of a launcher of yours
        self.assertEqual(detect.exec_argv(once.splitlines()[1][5:]),
                         ["/h/App Images/Signal.AppImage"])


class Copy(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="agl-cp-")
        self.addCleanup(shutil.rmtree, self.d)
        self.lib = lib_dir(self.d)
        self.store = os.path.join(self.d, "store", "thing")

    def test_a_directory_install(self):
        d = app_dir(self.d, script=True)
        before = Sandbox.tree_hash(None, os.path.join(self.d, "opt"))
        run, image = agl.ensure(self.store, os.path.join(d, "thing.sh"), self.lib)
        self.assertIsNone(image)
        # the same file of the app, in the copy
        self.assertTrue(run.endswith("/thing.sh"), run)
        res = os.path.join(os.path.dirname(run), "resources")
        self.assertEqual(agl.asar_file(os.path.join(res, "_app.asar"), "main.js"), b"console.log(1)")
        self.assertTrue(os.path.isfile(os.path.join(res, "_app.asar.unpacked", "native.node")))
        pkg = json.loads(agl.asar_file(os.path.join(res, "app.asar"), "package.json"))
        self.assertEqual(pkg, {"name": "thing", "productName": "Thing", "version": "1.0.0",
                               "main": "agl-loader.js"})
        self.assertEqual(agl.asar_file(os.path.join(res, "app.asar"), "agl-hook.js"),
                         shims.source("electron-hook", "agl-hook.js"))
        self.assertEqual(shims.asar_version(os.path.join(res, "app.asar")), "1.0.0")
        # the installed app is untouched
        self.assertEqual(Sandbox.tree_hash(None, os.path.join(self.d, "opt")), before)
        # the binary itself, and a second launch reuses the copy
        run2, _ = agl.ensure(self.store, os.path.join(d, "thing"), self.lib)
        self.assertEqual(os.path.dirname(run2), os.path.dirname(run))
        self.assertEqual(len(os.listdir(self.store)), 1)

    def test_an_update_makes_a_new_copy_and_drops_the_old(self):
        d = app_dir(self.d)
        run, _ = agl.ensure(self.store, os.path.join(d, "thing"), self.lib)
        app_dir(self.d, version="2.0.0")
        run2, _ = agl.ensure(self.store, os.path.join(d, "thing"), self.lib)
        self.assertNotEqual(os.path.dirname(run2), os.path.dirname(run))
        self.assertEqual(os.listdir(self.store), [os.path.basename(os.path.dirname(run2))])
        res = os.path.join(os.path.dirname(run2), "resources")
        self.assertEqual(shims.asar_version(os.path.join(res, "app.asar")), "2.0.0")

    def test_a_copy_in_use_is_kept(self):
        d = app_dir(self.d)
        run, _ = agl.ensure(self.store, os.path.join(d, "thing"), self.lib)
        old = os.path.dirname(run)
        real_in_use = agl.in_use
        agl.in_use = lambda p, proc="/proc": os.path.realpath(p) == os.path.realpath(old)
        try:
            app_dir(self.d, version="3.0.0")
            agl.ensure(self.store, os.path.join(d, "thing"), self.lib)
        finally:
            agl.in_use = real_in_use
        self.assertEqual(len(os.listdir(self.store)), 2)

    def test_a_hook_update_makes_a_new_copy(self):
        d = app_dir(self.d)
        run, _ = agl.ensure(self.store, os.path.join(d, "thing"), self.lib)
        with open(os.path.join(self.lib, "agl-hook.js"), "a") as f:
            f.write("\n// new\n")
        run2, _ = agl.ensure(self.store, os.path.join(d, "thing"), self.lib)
        self.assertNotEqual(run, run2)

    def test_refusals(self):
        _w(os.path.join(self.d, "plain", "tool"), elf([]), 0o755)
        with self.assertRaises(agl.Refused):
            agl.ensure(self.store, os.path.join(self.d, "plain", "tool"), self.lib)
        self.assertFalse(os.path.exists(self.store) and os.listdir(self.store))
        r = subprocess.run(["python3", "-I", agl.__file__, self.store,
                            os.path.join(self.d, "plain", "tool"), self.lib],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)
        self.assertIn("no resources/app.asar", r.stderr)

    def test_an_appimage(self):
        """An AppImage is unpacked by its own runtime (--appimage-extract):
        here a stand-in script that writes the tree an Electron AppImage has."""
        img = _w(os.path.join(self.d, "Thing.AppImage"), "", 0o755)
        tree = os.path.join(self.d, "tree")
        app_dir(tree)
        src = os.path.join(tree, "opt", "Thing")
        _w(os.path.join(src, "AppRun"), "#!/bin/sh\nexec \"$(dirname \"$0\")/thing\" \"$@\"\n",
           0o755)
        with open(img, "w") as f:
            f.write('#!/bin/sh\n[ "$1" = --appimage-extract ] && exec cp -a "%s" squashfs-root\n'
                    'exit 3\n' % src)
        real_is = agl.is_appimage
        agl.is_appimage = lambda p: os.path.realpath(p) == os.path.realpath(img)
        try:
            run, image = agl.ensure(self.store, img, self.lib)
        finally:
            agl.is_appimage = real_is
        self.assertEqual(os.path.basename(run), "AppRun")
        self.assertEqual(image, os.path.realpath(img))
        res = os.path.join(os.path.dirname(run), "resources")
        self.assertTrue(os.path.isfile(os.path.join(res, "_app.asar")))
        self.assertEqual(json.loads(agl.asar_file(os.path.join(res, "app.asar"),
                                                  "package.json"))["main"], "agl-loader.js")
        self.assertFalse([n for n in os.listdir(self.store) if n.startswith(".tmp-")])


class Family(unittest.TestCase):
    """apply in a sandbox: an app switched on gets the wrapper in its
    launcher (an override of a system one, the user's own one edited), and
    remove gives every byte back, the copies' store with them."""

    def setUp(self):
        self.sb = Sandbox()
        self.addCleanup(self.sb.cleanup)
        self.sb.seed_dms()
        self.sb.seed_niri()
        self.app = app_dir(self.sb.root)

    def test_a_launcher_of_yours_is_edited_and_restored(self):
        did = "dsd-appimage-thing.desktop"
        p = self.sb.write(os.path.join("applications", did),
                          "[Desktop Entry]\nType=Application\nName=Thing\nExec=%s/thing %%U\n"
                          "X-AppImage-Managed=depot\n" % self.app, base=self.sb.data)
        self.sb.write("appglass/settings.json",
                      json.dumps({"apps": {"dsd-appimage-thing": {"enabled": True}}}))
        h0 = self.sb.tree_hash()
        code, out, err = self.sb.run("apply", "--only", "electron")
        self.assertEqual(code, 0, err)
        w = os.path.join(self.sb.home, ".local", "bin", "appglass-electron")
        with open(p) as f:
            self.assertIn("Exec=%s dsd-appimage-thing %s/thing %%U\n" % (w, self.app), f.read())
        self.assertTrue(os.access(w, os.X_OK))
        st = json.loads(self.sb.run("status", "--json")[1])
        row = next(a for a in st["apps"] if a["key"] == "dsd-appimage-thing")
        self.assertEqual((row["state"], row["family"]), ("glass", "electron"))
        # a second apply writes the same bytes
        h1 = self.sb.tree_hash()
        self.assertEqual(self.sb.run("apply", "--only", "electron")[0], 0)
        self.assertEqual(self.sb.tree_hash(), h1)
        # apply drops the copy of an app that is not glass (a check that did
        # not pass); a copy in the store goes with remove
        store = os.path.join(self.sb.cache, "appglass", "electron")
        os.makedirs(os.path.join(store, "other", "abc", "resources"))
        _w(os.path.join(store, "dsd-appimage-thing", "abc", "resources", "app.asar"), b"x")
        self.assertEqual(self.sb.run("apply", "--only", "electron")[0], 0)
        self.assertEqual(os.listdir(store), ["dsd-appimage-thing"])
        self.assertTrue(os.listdir(os.path.join(store, "dsd-appimage-thing")))
        code, out, err = self.sb.run("remove")
        self.assertEqual(code, 0, err)
        self.assertFalse(os.path.exists(os.path.join(self.sb.cache, "appglass", "electron")))
        self.assertEqual(self.sb.tree_hash(), h0, self.sb.files())

    def test_the_check_runs_an_app_installed_under_home(self):
        """The hidden check rewrites $HOME to its throwaway one in the staged
        launcher, but the program the wrapper starts (~/AppImages/Signal.AppImage)
        is not copied there: it runs from where it is."""
        from appglass import engine, verify
        app = app_dir(self.sb.home)
        self.sb.write(os.path.join("applications", "thing.desktop"),
                      "[Desktop Entry]\nType=Application\nName=Thing\nExec=\"%s/thing\" %%U\n"
                      % app, base=self.sb.data)
        self.assertEqual(self.sb.run("apply", "--only", "electron")[0], 0)
        a = core.App(self.sb.env, quiet=True)
        run = self.sb.path("stage-run")
        os.makedirs(run)
        r = engine.record_for(a, "thing")
        home = verify.stage(a, r, run)
        self.assertEqual(verify.launcher_exec(a, r, home),
                         '%s/.local/bin/appglass-electron thing "%s/thing"' % (home, app))

    def test_waits_for_its_check_unless_switched_on(self):
        self.sb.write(os.path.join("applications", "thing.desktop"),
                      "[Desktop Entry]\nType=Application\nName=Thing\nExec=%s/thing\n" % self.app,
                      base=self.sb.data)
        self.assertEqual(self.sb.run("apply", "--only", "electron")[0], 0)
        st = json.loads(self.sb.run("status", "--json")[1])
        row = next(a for a in st["apps"] if a["key"] == "thing")
        self.assertEqual(row["state"], "waiting")
        with open(os.path.join(self.sb.data, "applications", "thing.desktop")) as f:
            self.assertNotIn("appglass-electron", f.read())


if __name__ == "__main__":
    unittest.main()
