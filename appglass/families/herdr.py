"""Herdr (gpui): an alpha theme, a glass copy of the main layout, selected.

Herdr's home is $HERDR_APP_HOME, else $XDG_CONFIG_HOME/herdr-app. appglass
writes there (docs/gpu.md):

- themes/appglass.json (owned): DMS colours, all #rrggbb (Herdr 0.1.19
  rejects a theme file with alpha: "no themes/appglass.json"). muted, dim and border
  are solid (Herdr derives them as translucent foreground, which fades the
  text on glass). popover/surface/raised are left to Herdr, so popups stay
  opaque. Every text colour (foreground, muted, dim, the 16 ANSI colours) is
  moved toward white/black until it reaches 2.25:1 on the glass over any
  backdrop; ANSI black/magenta/bright black come from outline / tertiary /
  on_surface_variant, as for Alacritty.
- layouts/appglass.json (owned): derived at every apply from Herdr's own
  layouts/main.json (Herdr writes its shipped layouts into its home on every
  start, and never updates clones): root window_blur, theme appglass,
  terminal_opacity 0 and a clear background; root ``colors`` (#rrggbbaa):
  canvas (behind the cards) = surface at the content alpha, chrome (sidebar,
  tab bar) = surface at the bar alpha, background (terminals and cards)
  fully clear so the canvas shows through once; the sidebar column loses its
  background (its mods already paint chrome, a second one stacks); work-body
  paints the canvas. Herdr 0.1.19's layout (a sheet node): the sidebar
  paints chrome, the work column the canvas, work-body, sheet and main
  nothing (main painted "border" solid under the panes). No main.json yet (Herdr never started) or a main.json
  without those nodes: the family is skipped with a warning.
- shared.json: "layout": "appglass" merged in (other keys kept; remove puts
  the old value back, unless Herdr switched to another layout since).
- The glass copy is made from the layout Herdr runs, not always main: when
  shared.json names another layout of main's shape (a clone of yours, or
  one a mod installed with it, such as herdr-skillshare), the glass is
  derived from that one, selected, and that layout becomes what remove puts
  back. Re-applies keep deriving from it (read back from the record). Once
  Herdr has switched to a layout of another shape (win98: no sidebar /
  work-body), re-apply keeps that choice (warned once) and still updates
  the theme and the main-derived layout; remove + apply selects the glass
  again. To switch the glass off for Herdr: apps.herdr.enabled false.
"""

import copy
import json
import os

from ..core import TARGET, Conflict, norm_hex, readable, worst_contrast

NAME = "herdr"
APP_IDS = [r"^herdr-app$"]

LAYOUT = "appglass"
THEME = "appglass"
FLOOR = 2.0                # below this a text colour is a bug: warn
# ANSI index -> matugen role (dank16term's 0/5/8 are unreadable on glass)
ANSI_ROLES = {0: "outline", 5: "tertiary", 8: "on_surface_variant"}
SIDEBAR = "sidebar"
WORK_BODY = "work-body"
# Herdr 0.1.19's layout: work > work-body > sheet > main; main paints
# "border" solid under the panes and the sidebar mods no longer paint chrome
WORK, SHEET, MAIN = "work", "sheet", "main"


def app_home(env):
    h = env.environ.get("HERDR_APP_HOME")
    if h and os.path.isabs(h):
        return os.path.abspath(h)
    return env.config_path("herdr-app")


def installed(env):
    return (env.which("herdr-app") is not None
            or os.path.isfile(env.data_path("herdr-app", "herdr-app")))


def _term16(ctx):
    """The 16 DMS terminal colours: hook (dank16term) first, else dank16."""
    t16, _ = ctx.term16
    return t16 or ctx.dank16


def theme(ctx):
    """The theme as a dict (rendered with json.dumps)."""
    lv = ctx.levels
    bg = ctx.colors("surface")
    fg = ctx.colors("on_surface")

    def text(c):
        return readable(c, bg, lv.content, TARGET)

    t16 = _term16(ctx)
    ansi = []
    for i in range(16):
        role = ANSI_ROLES.get(i)
        if role:
            c = ctx.colors(role)
        elif t16:
            c = t16[i]
        else:
            # no DMS terminal palette at all: ANSI from matugen roles
            c = ctx.colors(("outline", "error", "tertiary", "secondary", "primary",
                            "tertiary", "secondary", "on_surface")[i % 8])
        ansi.append(text(norm_hex(c)))
    return {
        "background": bg,
        "foreground": text(fg),
        "selection": ctx.colors("primary_container"),
        "cursor": ctx.colors("primary"),
        "ansi": ansi,
        "colors": {
            "muted": text(ctx.colors("on_surface_variant")),
            "dim": text(ctx.colors("outline")),
            "border": ctx.colors("outline_variant"),
        },
    }


def glass_colors(ctx):
    """The see-through colours, for the layout's root ``colors``."""
    bg, lv = ctx.colors("surface"), ctx.levels
    return {
        "canvas": bg + ctx.alpha_hex(lv.content),
        "chrome": bg + ctx.alpha_hex(lv.bar),
        "background": bg + "00",
    }


def _nodes(node):
    if isinstance(node, dict):
        yield node
        for v in node.values():
            yield from _nodes(v)
    elif isinstance(node, list):
        for v in node:
            yield from _nodes(v)


def layout(main, colors=None):
    """The glass layout from Herdr's main layout (a parsed dict); colors
    (glass_colors) merged over the root's own."""
    if not isinstance(main, dict) or not isinstance(main.get("children"), list):
        raise ValueError("not a layout tree")
    out = copy.deepcopy(main)
    found = set()
    for n in _nodes(out.get("children")):
        if n.get("id") == SIDEBAR:
            n["background"] = None
            found.add(SIDEBAR)
        elif n.get("id") == WORK_BODY:
            n["background"] = "canvas"
            found.add(WORK_BODY)
    missing = {SIDEBAR, WORK_BODY} - found
    if missing:
        raise ValueError("no %s node" % " / ".join(sorted(missing)))
    out["window_blur"] = True
    out["theme"] = THEME
    out["terminal_opacity"] = 0
    out["background"] = "#00000000"
    if any(n.get("id") == SHEET for n in _nodes(out.get("children"))):
        _sheet(out)
    if colors:
        root = out.get("colors") if isinstance(out.get("colors"), dict) else {}
        out["colors"] = dict(root, **colors)
    return out


def _sheet(out):
    """0.1.19+: chrome on the sidebar, one canvas on the whole work column
    (tabs, body, bottom margin), nothing solid or stacked under the panes."""
    paint = {SIDEBAR: "chrome", WORK: "canvas", WORK_BODY: None, MAIN: None}
    for n in _nodes(out.get("children")):
        nid = n.get("id")
        if nid in paint:
            n["background"] = paint[nid]
        elif nid == SHEET:
            n.pop("corners", None)      # its outside paints chrome over the canvas
    # the Pane gaps choices put chrome back on sheet and main: keep them clear
    for opt in (out.get("options") or {}).values():
        sets = opt.get("set") if isinstance(opt, dict) else None
        for choice in (sets or {}).values():
            for nid in (SHEET, MAIN):
                if isinstance(choice, dict) and isinstance(choice.get(nid), dict):
                    choice[nid]["background"] = None


def _dump(obj):
    return json.dumps(obj, indent=2) + "\n"


def verify_seed(env):
    """The hidden check's first run: Herdr's onboarding marked finished in
    the throwaway shared.json (merged over the staged glass keys), or its
    Welcome dialog covers about 75 % of the window and the shot measures
    the dialog. The hidden session's Herdr home is the XDG default."""
    return {os.path.join(".config", "herdr-app", "shared.json"): {"frame.welcomed": "finished"}}


def _base_ok(name):
    """A layout name Herdr could have picked (a file in layouts/)."""
    return (isinstance(name, str) and name not in ("", LAYOUT)
            and not name.startswith(".") and os.path.basename(name) == name)


def _derive(ctx, home, name):
    """The glass layout from layouts/<name>.json; ValueError when it is
    missing or has no main-like tree (sidebar and work-body nodes)."""
    path = os.path.join(home, "layouts", name + ".json")
    text = ctx.read_text(path)
    if text is None:
        raise ValueError("%s not found" % path)
    try:
        return layout(json.loads(text), glass_colors(ctx))
    except ValueError as ex:
        raise ValueError("%s: cannot derive the glass layout (%s)" % (path, ex))


def apply(ctx):
    home = app_home(ctx.env)
    shared = os.path.join(home, "shared.json")
    rec = ctx._record(shared)
    chosen = _current_layout(ctx, shared)
    recorded = ((rec or {}).get("keys") or {}).get("layout", {}).get("value")
    values, originals, lay = {"layout": LAYOUT}, None, None
    if chosen not in (None, LAYOUT):
        # the layout Herdr runs (yours, or one a mod installed): glass on it
        try:
            if not _base_ok(chosen):
                raise ValueError("not a layout name")
            lay = _derive(ctx, home, chosen)
            if rec is not None and chosen != recorded:
                ctx.warn("Herdr's layout is now %r: the glass layout follows it "
                         "(remove puts %r back)" % (chosen, chosen))
                originals = {"layout": chosen}
        except ValueError:
            if rec is not None:
                # a layout of another shape (win98): an opt-out, kept
                ctx.warn_once("layout", "Herdr's layout is %r, not %r; kept (it has no "
                              "main-like tree to make glass)" % (chosen, LAYOUT))
                values = {}
    elif chosen == LAYOUT and _base_ok(recorded) and recorded != "main":
        try:
            lay = _derive(ctx, home, recorded)
        except ValueError:
            pass        # its layout is gone (mod removed): the glass of main
    if lay is None:
        main_path = os.path.join(home, "layouts", "main.json")
        if ctx.read_text(main_path) is None:
            raise Conflict("%s not found: start Herdr once (it writes its layouts), "
                           "then run appglass apply again" % main_path)
        try:
            lay = _derive(ctx, home, "main")
        except ValueError as ex:
            raise Conflict(str(ex))
    theme_path = os.path.join(home, "themes", THEME + ".json")
    layout_path = os.path.join(home, "layouts", LAYOUT + ".json")
    th = theme(ctx)
    _check_contrast(ctx, th)
    ctx.write_owned(theme_path, _dump(th))
    ctx.write_owned(layout_path, _dump(lay))
    ctx.merge_json(shared, values, originals)
    return [theme_path, layout_path, shared]


def _current_layout(ctx, path):
    text = ctx.read_text(path)
    try:
        obj = json.loads(text) if text and text.strip() else {}
    except ValueError:
        return None          # merge_json reports the bad file
    return obj.get("layout") if isinstance(obj, dict) else None


def _check_contrast(ctx, th):
    """Warn when a text colour cannot reach 2:1 on this glass (very low
    foregroundLayerTransparency): readable() then falls back to white/black."""
    bg, a = th["background"], ctx.levels.content
    texts = [th["foreground"], th["colors"]["muted"], th["colors"]["dim"]] + th["ansi"]
    worst = min(worst_contrast(c, bg, a) for c in texts)
    if worst < FLOOR:
        ctx.warn("content alpha %.2f is too clear for readable text (worst %.2f:1 "
                 "< 2:1); raise foregroundLayerTransparency" % (a, worst))
