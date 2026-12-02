"""KDE Connect (family kdeconnect): a glass KDE colour scheme in the app's
own config file, for the app and the SMS app only."""

import configparser
import os
import unittest

from test_terminals import TermCase
from appglass import core
from appglass.families import kdeconnect


class KdeConnect(TermCase, unittest.TestCase):
    FAMILY = "kdeconnect"
    BINS = ("kdeconnect-app", "kdeconnect-sms")

    def seed(self):
        # only the stubs: the host's own KDE Connect must not count as installed
        self.sb.env["PATH"] = self.w.bin

    def rc(self, name):
        cp = configparser.ConfigParser(interpolation=None)
        cp.optionxform = str
        cp.read_string(self.sb.read(self.sb.cfg(name)))
        return cp

    def test_scheme_in_both_apps(self):
        self.apply()
        self.assertEqual(self.sb.read(self.sb.cfg("kdeconnect.apprc")),
                         self.sb.read(self.sb.cfg("kdeconnect.smsrc")))
        self.assertFalse(os.path.exists(self.sb.cfg("kdeglobals")))
        cp = self.rc("kdeconnect.apprc")
        alpha = lambda s: int(cp["Colors:" + s]["BackgroundNormal"].split(",")[3]) \
            if cp["Colors:" + s]["BackgroundNormal"].count(",") == 3 else 255
        lv = core.Levels(0.6)
        a, h = kdeconnect.alphas(lv)
        self.assertEqual(alpha("Window"), alpha("View"))
        # window under a 50/50 Window/View mix: the page at the content level
        self.assertAlmostEqual(1 - (1 - alpha("Window") / 255) ** 2, lv.content, delta=0.01)
        self.assertAlmostEqual(1 - (1 - a) * (1 - h), lv.bar, delta=1e-9)
        for s in ("Button", "Tooltip", "Complementary", "Selection"):
            self.assertEqual(alpha(s), 255, s)
        fg = cp["Colors:Window"]["ForegroundNormal"]
        self.assertEqual(fg.count(","), 2)
        self.assert_readable(["#%02x%02x%02x" % tuple(int(v) for v in fg.split(","))])

    def test_alphas(self):
        self.assertEqual(kdeconnect.alphas(core.Levels(0.75, 0.75)), (0.5, 0.5))
        self.assertEqual(kdeconnect.alphas(core.Levels(1.0)), (1.0, 0.0))

    def test_one_app_installed(self):
        os.remove(os.path.join(self.w.bin, "kdeconnect-sms"))
        self.apply()
        self.assertTrue(os.path.exists(self.sb.cfg("kdeconnect.apprc")))
        self.assertFalse(os.path.exists(self.sb.cfg("kdeconnect.smsrc")))


if __name__ == "__main__":
    unittest.main()
