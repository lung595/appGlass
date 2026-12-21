"""niri: the fallback / glass / games blocks and the browserGlass
exclusion (golden KDL, niri validate on the rendered file)."""

import os
import shutil
import subprocess
import tempfile
import types
import unittest

from fixtures.sandbox import Sandbox, fixture
from appglass import core, niri

HAVE_NIRI = shutil.which("niri") is not None


def golden(name):
    with open(fixture("niri", name)) as f:
        return f.read()


FULL = dict(app_ids=[r"^Alacritty$", r"^firefox$", r"^org\.gnome\.Nautilus$"],
            fallback="opaque", fallback_ids=[r"^google-chrome$"],
            games=[r"^Pinball\.exe$"])
VALUE = dict(app_ids=[r"^Alacritty$"], fallback="value", value=0.7,
             fallback_ids=[r"^google-chrome$", r"^Alacritty$", r"^librewolf$"], games=[])


class Render(unittest.TestCase):
    def test_golden_full(self):
        self.assertEqual(niri.render(**FULL), golden("golden-full.kdl"))

    def test_golden_value(self):
        self.assertEqual(niri.render(**VALUE), golden("golden-value.kdl"))

    def test_order_and_blocks(self):
        t = niri.render(**FULL)
        i_fb, i_gl = t.index("exclude app-id"), t.index('match app-id=r#"^Alacritty$"#\n')
        i_gm = t.index("steam_app_")
        self.assertLess(i_fb, i_gl)
        self.assertLess(i_gl, i_gm)
        self.assertEqual(t.count("window-rule {"), 3)
        self.assertNotIn("is-active", t)     # no unfocused rule (0.1.4)
        # opaque mode: the per-app fallback list is not needed
        self.assertNotIn("google-chrome", t)
        self.assertIn("blur false", t)

    def test_browserglass_excluded_everywhere(self):
        t = niri.render(**FULL)
        self.assertNotIn('match app-id=r#"^firefox$"#', t)
        self.assertNotIn("librewolf$", niri.render(**VALUE))
        self.assertIn("exclude app-id=r#\"%s\"#" % niri.BROWSERGLASS_RE, t)
        self.assertTrue(niri.delegated(r"^(firefox|librewolf)$"))
        self.assertTrue(niri.delegated(r"^io\.gitlab\.librewolf-community$"))
        self.assertFalse(niri.delegated(r"^Alacritty$"))

    def test_off_mode(self):
        t = niri.render([r"^Alacritty$"], fallback="off", fallback_ids=[r"^x$"], games=[])
        self.assertNotIn("exclude", t)
        self.assertNotIn("^x$", t)
        self.assertIn("steam_app_", t)
        with self.assertRaises(ValueError):
            niri.render([], fallback="0.70")

    def test_electron_hook_apps_are_blended(self):
        # Chromium says the window is opaque: at 1.0 niri can draw black
        # behind it (docs/routes.md, Feishin); 0.999 makes niri blend it
        t = niri.render([r"^Alacritty$", r"^feishin$"],
                        blend_ids=[r"^feishin$", r"^code$"])
        blk = t[t.index("says it is opaque"):]
        blk = blk[:blk.index("}")]
        self.assertIn('match app-id=r#"^feishin$"#', blk)
        self.assertIn("opacity 0.999", blk)
        # only glass apps, never one that is not applied
        self.assertNotIn("^code$", t)
        self.assertNotIn("^Alacritty$", blk)
        self.assertNotIn("0.999", niri.render([r"^Alacritty$"], blend_ids=[r"^feishin$"]))

    def test_rule_inputs_blend_the_hook_families(self):
        owners = {"feishin": {"app_ids": [r"^feishin$"]},
                  "vscodium": {"app_ids": [r"^com\.vscodium\.codium$", r"^code$"]},
                  "alacritty": {"app_ids": [r"^Alacritty$"]}}
        st = types.SimpleNamespace(owners=owners, families=lambda: sorted(owners))
        sb = Sandbox()
        self.addCleanup(sb.cleanup)
        app = types.SimpleNamespace(settings={}, state=st, env=core.Env(sb.env),
                                    levels=types.SimpleNamespace(content=0.8))
        kw = niri.rule_inputs(app)
        self.assertEqual(kw["blend_ids"], [r"^feishin$", r"^com\.vscodium\.codium$", r"^code$"])

    def test_rule_inputs_blend_every_family_whose_window_says_it_is_opaque(self):
        """GTK3 (the WebKit shim apps: Kiri, Lian Li) and Chromium without
        transparent (Obsidian) set a whole-window opaque region while the
        glass paints with alpha: at 1.0 niri skips what is behind and the
        background flickers. The apps that clear it or never set it
        (Alacritty, Herdr, Dux, Vencord's transparent window) stay at 1.0."""
        owners = {"webkit": {"app_ids": [r"^kiri$"]},
                  "lianli": {"app_ids": [r"^com\.sgtaziz\.lianlilinux$"]},
                  "obsidian": {"app_ids": [r"^md\.obsidian\.Obsidian$", r"^obsidian$"]},
                  "vencord": {"app_ids": [r"^discord$"]},
                  "dux": {"app_ids": [r"^dev\.duxlabs\.files$"]},
                  "herdr": {"app_ids": [r"^herdr-app$"]}}
        st = types.SimpleNamespace(owners=owners, families=lambda: sorted(owners))
        sb = Sandbox()
        self.addCleanup(sb.cleanup)
        app = types.SimpleNamespace(settings={}, state=st, env=core.Env(sb.env),
                                    levels=types.SimpleNamespace(content=0.8))
        kw = niri.rule_inputs(app)
        self.assertEqual(sorted(kw["blend_ids"]),
                         sorted([r"^kiri$", r"^com\.sgtaziz\.lianlilinux$",
                                 r"^md\.obsidian\.Obsidian$", r"^obsidian$"]))
        t = niri.render([r"^kiri$", r"^discord$"], blend_ids=kw["blend_ids"])
        blk = t[t.index("says it is opaque"):]
        blk = blk[:blk.index("}")]
        self.assertIn('match app-id=r#"^kiri$"#', blk)
        self.assertNotIn("discord", blk)
        self.assertNotIn("obsidian", t)    # not applied: no line anywhere

    def test_old_single_block_by_default(self):
        t = niri.render([r"^Alacritty$"])
        self.assertEqual(t.count("window-rule {"), 1)
        self.assertNotIn("xray", t)

    def test_xray_rules(self):
        t = niri.render(**dict(FULL, xray=True))
        x = t[t.index("// xray"):t.index("// fallback")]
        # every window xray, then floating windows non-xray (the later rule wins)
        self.assertLess(x.index("        xray true"), x.index("match is-floating=true"))
        self.assertIn("match is-floating=true\n    background-effect {\n        xray false", x)
        # every layer surface non-xray, then the bar and the island xray
        self.assertLess(x.index("layer-rule {\n    background-effect {\n        xray false"),
                        x.index('match namespace=r#"^dms:(bar|dankisland)$"#'))
        self.assertIn('layer-rule {\n    match namespace=r#"^dms:(bar|dankisland)$"#\n'
                      '    background-effect {\n        xray true', x)
        self.assertEqual(x.count("window-rule {"), 2)
        # the rest of the file is the file without xray
        self.assertEqual(t.replace(x, ""), niri.render(**FULL))

    def test_xray_follows_settings(self):
        st = types.SimpleNamespace(owners={}, families=lambda: [])
        sb = Sandbox()
        self.addCleanup(sb.cleanup)
        for s, want in (({}, True), ({"xray": "auto"}, True), ({"xray": "off"}, False)):
            app = types.SimpleNamespace(settings=s, state=st, env=core.Env(sb.env))
            self.assertIs(niri.rule_inputs(app)["xray"], want, s)

    @unittest.skipUnless(HAVE_NIRI, "niri not installed")
    def test_niri_validates_rendered(self):
        d = tempfile.mkdtemp(prefix="appglass-kdl-")
        try:
            blend = dict(FULL, app_ids=FULL["app_ids"] + [r"^feishin$"], blend_ids=[r"^feishin$"])
            for name, kw in (("full", FULL), ("value", VALUE), ("blend", blend),
                             ("xray", dict(FULL, xray=True))):
                with open(os.path.join(d, "appglass.kdl"), "w") as f:
                    f.write(niri.render(**kw))
                cfg = os.path.join(d, "config.kdl")
                with open(cfg, "w") as f:
                    f.write('include "appglass.kdl"\n')
                r = subprocess.run(["niri", "validate", "-c", cfg],
                                   capture_output=True, text=True)
                self.assertEqual(r.returncode, 0, (name, r.stdout + r.stderr))
        finally:
            shutil.rmtree(d)


class Sync(unittest.TestCase):
    def setUp(self):
        self.sb = Sandbox()
        self.sb.seed_dms()
        self.sb.seed_niri()
        self.sb.seed("alacritty/alacritty.toml", "alacritty/alacritty.toml")
        self.others = ",".join(n for n in core.discover() if n != "alacritty")

    def tearDown(self):
        self.sb.cleanup()

    def apply(self, *argv):
        return self.sb.run("apply", *argv, assume="alacritty", assume_not=self.others)

    def rules(self):
        return self.sb.read(self.sb.cfg("niri", "appglass.kdl"))

    def test_default_is_opaque_fallback(self):
        code, out, err = self.apply()
        self.assertEqual(code, 0, err)
        t = self.rules()
        self.assertIn("exclude app-id", t)
        self.assertIn('match app-id=r#"^Alacritty$"#', t)
        self.assertIn("steam_app_", t)

    def test_settings_switch_mode(self):
        self.apply()
        self.sb.run("set", "fallback.mode", "off")
        code, out, err = self.apply()
        self.assertEqual(code, 0, err)
        t = self.rules()
        self.assertNotIn("exclude app-id", t)
        self.assertNotIn("is-active", t)

    def test_settings_without_apps_writes_rules(self):
        self.sb.run("set", "fallback.mode", "opaque")
        code, out, err = self.sb.run("apply", assume_not="alacritty," + self.others)
        self.assertEqual(code, 0, err)
        t = self.rules()
        self.assertIn("exclude app-id", t)
        self.assertNotIn("Alacritty", t)
        code, out, err = self.sb.run("remove")
        self.assertFalse(os.path.exists(self.sb.cfg("niri", "appglass.kdl")))
        self.assertNotIn("appglass.kdl", self.sb.read(self.sb.cfg("niri", "config.kdl")))

    @unittest.skipUnless(HAVE_NIRI, "niri not installed")
    def test_validates(self):
        self.apply()
        r = subprocess.run(["niri", "validate", "-c", self.sb.cfg("niri", "config.kdl")],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)


class PerAppOff(unittest.TestCase):
    """A Native app switched off on its own keeps its glass files while its
    family is on (docs/guide.md, Per-app switch): in fallback value mode it
    stays in the glass block and out of the fallback block (in both, its
    glass CSS would get the fallback opacity on top: faded twice)."""

    def setUp(self):
        from fixtures.apps import World, elf
        self.sb = Sandbox()
        w = World(self.sb).build()
        self.sb.env.update(w.env())
        w.exe("adwx", elf(["libgtk-4.so.1", "libadwaita-1.so.0", "libc.so.6"]))
        w.app("org.example.Adwx.desktop", "Adwx", "adwx")
        w.exe("gtkx", elf(["libgtk-3.so.0", "libc.so.6"]))
        w.app("org.example.Gtkx.desktop", "Gtkx", "gtkx")
        self.sb.seed_dms()
        self.sb.seed_niri()
        code, out, err = self.sb.run("apply", "--all")
        self.assertEqual(code, 0, err)

    def tearDown(self):
        self.sb.cleanup()

    def sync(self, apps):
        import json
        from appglass import settings
        s = dict(settings.DEFAULTS, apps=apps, fallback={"mode": "value", "value": 0.7})
        p = self.sb.path("plugin-settings.json")
        with open(p, "w") as f:
            json.dump(s, f)
        code, out, err = self.sb.run("sync", "--settings-file", p)
        self.assertEqual(code, 0, err)

    def blocks(self):
        t = self.sb.read(self.sb.cfg("niri", "appglass.kdl"))
        glass = t[t.index("// glass:"):]
        glass = glass[:glass.index("}")]
        fb = t[t.index("// fallback: whole-window"):]
        fb = fb[:fb.index("}")]
        return glass, fb

    OFF = {"solaar": {"enabled": False}, "org.example.Adwx": {"enabled": False},
           "org.example.Gtkx": {"enabled": False}}

    def test_an_app_off_keeps_its_glass_rule_not_the_fallback_one(self):
        self.sync(self.OFF)
        glass, fb = self.blocks()
        for a in (r"^solaar$", r"^org\.example\.Adwx$", r"^org\.example\.Gtkx$"):
            self.assertNotIn(a, fb, a)
        self.assertIn(r"^(solaar|nvidia-settings)$", glass)
        self.assertNotIn(r"^solaar$", glass)        # the family line covers it
        self.assertIn(r"^org\.example\.Adwx$", glass)    # the global gtk.css
        self.assertIn(r"^org\.example\.Gtkx$", glass)    # its launcher stays
        # the hook keeps it so
        code, out, err = self.sb.run("apply", "--from-hook")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.blocks(), (glass, fb))

    def test_its_files_gone_it_is_fallback_only(self):
        self.sync(self.OFF)
        # a typed apply takes the launcher of an app no family lists out
        code, out, err = self.sb.run("apply", "--all")
        self.assertEqual(code, 0, err)
        self.assertFalse(os.path.exists(os.path.join(
            self.sb.data, "applications", "org.example.Gtkx.desktop")))
        glass, fb = self.blocks()
        self.assertIn(r"^org\.example\.Gtkx$", fb)
        self.assertNotIn(r"^org\.example\.Gtkx$", glass)
        self.assertNotIn(r"^solaar$", fb)
        # the family off: its files go, the app is fallback only
        self.sync(dict(self.OFF, gtk3={"enabled": False}))
        self.assertNotIn("gtk3", self.sb.json(os.path.join(
            self.sb.state, "appglass", "state.json"))["owners"])
        glass, fb = self.blocks()
        self.assertIn(r"^solaar$", fb)
        self.assertNotIn("solaar", glass)

    def test_render_drops_an_id_a_glass_regex_covers(self):
        t = niri.render([r"^(solaar|nvidia-settings)$"], fallback="value",
                        fallback_ids=[r"^solaar$", r"^x\.y$"], games=[r"^solaar$"])
        self.assertEqual(t.count("solaar"), 1)
        self.assertIn(r"^x\.y$", t)


if __name__ == "__main__":
    unittest.main()
