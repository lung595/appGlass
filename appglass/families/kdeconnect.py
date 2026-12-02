"""KDE Connect (Kirigami, Qt Quick): a KDE colour scheme with glass backgrounds.

Kirigami's desktop style takes its colours from KColorScheme, which reads the
app's own config file with kdeglobals under it. The app and the SMS app read
~/.config/kdeconnect.apprc and ~/.config/kdeconnect.smsrc and never write them,
so appglass owns both: the [Colors:*] groups of a scheme from the DMS colours,
for these two apps only (no kdeglobals, no environment, no launcher change).

The window paints the Window colour; a page lays a 50/50 mix of the Window and
View colours over it, and cards the View colour again. Window and View share
alpha a = 1 - sqrt(1 - content), so the page lands at the content level
(1 - (1 - a)^2); the header (Header colour over the window) at the bar level.
Buttons, tooltips, the complementary set and the selection stay opaque.

Known limit: Kirigami paints menus and dialogs with the View and Window
colours too, so they are glass (about the content level), not opaque.
Text fields use the View colour: denser than the page, not opaque.

niri: ^org\\.kde\\.kdeconnect\\.(app|sms)$ get opacity 1.0. A running app keeps
the old colours until it restarts.
"""

import math

from . import _term
from ..core import norm_hex, readable

NAME = "kdeconnect"
APP_IDS = [r"^org\.kde\.kdeconnect\.(app|sms)$"]
# binary -> its config file (KConfig: the app's component name + "rc")
APPS = {"kdeconnect-app": "kdeconnect.apprc", "kdeconnect-sms": "kdeconnect.smsrc"}
# breeze's, no DMS role for them
NEUTRAL, POSITIVE = "246,116,0", "39,174,96"


def installed(env):
    return any(env.which(b) for b in APPS)


def _rgb(hexc, alpha=None):
    h = norm_hex(hexc).lstrip("#")
    v = [str(int(h[i:i + 2], 16)) for i in (0, 2, 4)]
    if alpha is not None:
        v.append(str(int(round(alpha * 255))))
    return ",".join(v)


def alphas(lv):
    """(window and view, header) alphas that land the page at the content
    level and the header at the bar level."""
    a = 1.0 - math.sqrt(1.0 - lv.content)
    h = 0.0 if a >= 1.0 else max(0.0, 1.0 - (1.0 - lv.bar) / (1.0 - a))
    return a, h


def render(ctx):
    lv = ctx.levels
    a, h = alphas(lv)
    c = ctx.colors
    fg = readable(c("on_surface"), c("surface"), lv.content)
    # set: (BackgroundNormal, BackgroundAlternate, ForegroundNormal)
    sets = {
        "Window": (_rgb(c("surface"), a), _rgb(c("surface_container"), a), _rgb(fg)),
        "View": (_rgb(c("surface"), a), _rgb(c("surface_container"), a), _rgb(fg)),
        "Header": (_rgb(c("surface_container"), h), _rgb(c("surface_container"), h), _rgb(fg)),
        "Button": (_rgb(c("surface_container_high")), _rgb(c("surface_container")),
                   _rgb(c("on_surface"))),
        "Tooltip": (_rgb(c("surface_container")), _rgb(c("surface_container")),
                    _rgb(c("on_surface"))),
        "Complementary": (_rgb(c("surface_container")), _rgb(c("surface_container")),
                          _rgb(c("on_surface"))),
        "Selection": (_rgb(c("primary")), _rgb(c("primary")), _rgb(c("on_primary"))),
    }
    out = _term.header("#", "KDE Connect glass colours") + [
        "# Levels: content %.2f, header %.2f (window and view %d, header %d)."
        % (lv.content, lv.bar, round(a * 255), round(h * 255)), ""]
    for name, (bn, ba, fn) in sets.items():
        out += ["[Colors:%s]" % name, "BackgroundNormal=" + bn, "BackgroundAlternate=" + ba,
                "ForegroundNormal=" + fn,
                "ForegroundInactive=" + _rgb(c("on_surface_variant")),
                "ForegroundActive=" + _rgb(c("primary")),
                "ForegroundLink=" + _rgb(c("primary")),
                "ForegroundVisited=" + _rgb(c("tertiary")),
                "ForegroundNegative=" + _rgb(c("error")),
                "ForegroundNeutral=" + NEUTRAL, "ForegroundPositive=" + POSITIVE,
                "DecorationFocus=" + _rgb(c("primary")),
                "DecorationHover=" + _rgb(c("primary")), ""]
    return "\n".join(out)


def apply(ctx):
    text = render(ctx)
    return [ctx.write_owned(ctx.config_path(rc), text)
            for b, rc in sorted(APPS.items()) if ctx.env.which(b)]
