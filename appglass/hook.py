"""matugen hook: re-render the colours and re-apply on every DMS theme change.

``appglass hook install`` adds a ``[templates.appglass]`` section to the user
matugen config, $XDG_CONFIG_HOME/matugen/config.toml (created when missing,
backed up and appended to when it exists). DMS runs the user's matugen
templates after its own (``dms matugen generate/queue``, with
``--run-user-templates``, the default, "Run user templates" in the DMS theme
settings). matugen then renders templates/colors.json to
$XDG_STATE_HOME/appglass/colors.json and runs the post_hook,
``bin/appglass apply --from-hook --quiet``: it re-applies only the families
recorded in state.json (applied and not removed since), and does nothing
before the first ``appglass apply``. Installing over an older hook section
(any post_hook string) replaces it.

It also installs the sync units: shims/sync/appglass-sync.path and
.service, verbatim (the DMS paths moved to $XDG_CONFIG_HOME and
$XDG_CACHE_HOME when those are set elsewhere), in ~/.config/systemd/user, and ~/.local/bin/appglass-sync,
which execs the repo's bin/appglass-sync. The path unit fires when the DMS
window rules (the opacity) or the DMS colours change; the script runs
``appglass apply --from-hook --list-changed`` and nudges Herdr and GTK only
when one of their files changed; first, while the vencord family is
applied, it puts Vencord back into a Discord host dir an update left without
it. Then ``systemctl --user daemon-reload``
and ``enable --now`` appglass-sync.path and the timer (not in a sandbox,
unless $APPGLASS_SYSTEMCTL names a stand-in). Hand-made units and script are
Conflicts until ``appglass adopt``.

Older hooks also ran units no longer written (LEGACY_UNITS):
appglass-vibrancy.service and ~/.local/bin/appglass-vibrancy (the Alacritty
unfocused fade, before 0.1.4) and appglass-discord.path/.service (a check
on every write Discord made to ~/.config/discord, before 0.1.5). install,
refresh, remove and every run that takes the lock stop them once
(stop_legacy), and a typed command reverts their files like any file the
hook no longer plans.

The engine (docs/engine.md) adds: PathChanged lines on the application dirs
(user, system, flatpak exports) and the rpm database, so a new or updated app
is handled with no command run; no trigger or start limit (a hit limit
would stop the path unit until the next login): one run at a time, and the
script settles and waits for the rpm database to stay quiet; appglass-sync.timer (daily, enabled
with the path units) for apps that update themselves; and
appglass-verify.service (``appglass verify --queue``, idle priority, 25 min
budget (verify.BUDGET), 30 min unit timeout), started --no-block by a hook
run that queued an app to check.

It also keeps the rescue copy of the CLI ($XDG_DATA_HOME/appglass/cli,
appglass/rescue.py) that the DMS plugin's uninstall sweep runs once a DMS
uninstall deleted the repository.

``appglass hook remove`` restores the matugen config byte-identical, drops
the rendered colors.json and the rescue copy, restores (or deletes) the units and the script and
disables the path units again when they were not
enabled before install.
"""

import json
import os
import re
import shlex
import subprocess

from .core import Conflict

BEGIN = "# >>> appglass hook (appglass hook remove takes it out) >>>"
END = "# <<< appglass hook <<<"
HOOK_ARGS = "apply --from-hook --quiet"
_BLOCK = re.compile(r"(?ms)^\n?" + re.escape(BEGIN) + r".*?" + re.escape(END) + r"\n?")


UNITS = ("appglass-sync.path", "appglass-sync.service", "appglass-sync.timer",
         "appglass-verify.service")
PATH_UNIT = UNITS[0]
TIMER_UNIT = UNITS[2]
VERIFY_UNIT = UNITS[3]
# the Alacritty fade daemon of hooks installed before 0.1.4 (no longer
# written), and its unit's bytes as 0.1.3 wrote them (adopt --rescue knows it)
LEGACY_UNIT = "appglass-vibrancy.service"
LEGACY_UNIT_DATA = b"""[Unit]
Description=appGlass: fade unfocused Alacritty windows (settings inactive)
PartOf=graphical-session.target
After=graphical-session.target
[Service]
ExecStart=%h/.local/bin/appglass-vibrancy
# appglass runs reload when it changed a setting the daemon reads
ExecReload=kill -HUP $MAINPID
Restart=on-failure
# a SIGHUP before the handler is set (at start) kills it: start again
RestartForceExitStatus=SIGHUP
RestartSec=3
[Install]
WantedBy=graphical-session.target
"""
# the units of older hooks, by their bytes as the last release that wrote
# them had them (adopt --rescue knows them); stop_legacy stops those with an
# [Install] section. appglass-discord.*: before 0.1.5, Discord's every write
# to ~/.config/discord started a check (the sync runs it now)
LEGACY_UNITS = {
    LEGACY_UNIT: LEGACY_UNIT_DATA,
    "appglass-discord.path": b"""[Unit]
Description=appGlass: notice a Discord update (a new app-* host dir)
[Path]
PathChanged=%h/.config/discord
Unit=appglass-discord.service
# each Discord write is one quick check: allow bursts so the unit never
# hits the default trigger limit and stops watching
TriggerLimitIntervalSec=2s
TriggerLimitBurst=2000
[Install]
WantedBy=default.target
""",
    "appglass-discord.service": b"""[Unit]
Description=appGlass: put Vencord back into a new Discord host
# Discord writes ~/.config/discord in bursts at start: a start limit hit
# here also fails the path unit (unit-start-limit-hit), so no limit
StartLimitIntervalSec=0
[Service]
Type=oneshot
ExecStart=%h/.local/bin/appglass-sync --discord
# Discord writes ~/.config/discord all the time and the check exits at once:
# keep its start/finish lines out of the journal (the script logs at notice)
LogLevelMax=notice
""",
}
# (state key, unit, the systemctl calls of install); remove disables a unit
# that was not enabled before install
ENABLED = (("was_enabled", PATH_UNIT, (("enable", "--now"),)),
           ("timer_was_enabled", TIMER_UNIT, (("enable", "--now"),)))


def repo_root():
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def template_path():
    return os.path.join(repo_root(), "templates", "colors.json")


def bin_path():
    return os.path.join(repo_root(), "bin", "appglass")


def sync_script():
    return os.path.join(repo_root(), "bin", "appglass-sync")


def unit_path(env, name):
    return env.config_path("systemd", "user", name)


def sync_path(env):
    return env.home_path(".local", "bin", "appglass-sync")


def legacy_paths(env):
    """The old fade daemon's unit and wrapper (hooks before 0.1.4)."""
    return (unit_path(env, LEGACY_UNIT), env.home_path(".local", "bin", "appglass-vibrancy"))


def stop_legacy(app):
    """Stop each old unit with an [Install] section, once, when the hook
    recorded it (the fade daemon puts the Alacritty windows back on
    SIGTERM); its files then go like any file the hook no longer plans (an
    event run only marks them, so the hook owner keeps legacy_stopped, the
    units stopped). Nothing in a dry run or without systemctl, so a run with
    nothing to stop starts no systemctl (a hook run stays cacheable,
    inputs.py). True when it ran systemctl."""
    o = app.state.owners.get("hook")
    if not o or getattr(app, "dry_run", False) or not systemctl(app.env):
        return False
    done = o.get("legacy_stopped")
    done = [LEGACY_UNIT] if done is True else list(done or [])   # 0.1.4: a bool
    ran = False
    for n, data in LEGACY_UNITS.items():
        if (n in done or b"[Install]" not in data
                or unit_path(app.env, n) not in o.get("files", {})):
            continue
        if _ctl(app, "disable", "--now", n) is None:
            break       # _ctl warned: the next run tries again
        done.append(n)
        ran = True
    if ran:
        o["legacy_stopped"] = done
        app.state.save()
    return ran


def sync_shim(env):
    from . import shims
    return ("#!/bin/sh\n"
            "# appglass-sync: written by appglass hook install (appglass hook remove\n"
            "# takes it out); run by appglass-sync.service.\n"
            'exec "%s" "$@"\n' % shims.appglass_cmd(env, sync_script()))


def systemctl(env):
    """systemctl, or None in a sandbox (unless $APPGLASS_SYSTEMCTL is set)."""
    if env.sandbox is not None:
        return env.environ.get("APPGLASS_SYSTEMCTL") or None
    return env.which("systemctl")


def _ctl(app, *args):
    tool = systemctl(app.env)
    if not tool:
        return None
    try:
        return app.env.run([tool, "--user"] + list(args), timeout=60)
    except (OSError, subprocess.TimeoutExpired) as ex:
        app.warn("hook: systemctl %s: %s" % (" ".join(args), ex))
        return None


def config_path(env):
    return env.config_path("matugen", "config.toml")


def output_path(env):
    return os.path.join(env.state_dir, "colors.json")


def _toml_str(s):
    # TOML basic strings accept JSON string escapes
    return json.dumps(s)


def section(env):
    hook = "%s %s" % (shlex.quote(bin_path()), HOOK_ARGS)
    return "\n".join([
        BEGIN,
        "[templates.appglass]",
        "input_path = %s" % _toml_str(template_path()),
        "output_path = %s" % _toml_str(output_path(env)),
        "post_hook = %s" % _toml_str(hook),
        END,
        "",
    ])


def add(text, block):
    if BEGIN in text:
        return _BLOCK.sub(lambda m: ("\n" if m.group(0).startswith("\n") else "") + block, text, 1)
    if not text.strip():
        return "[config]\n\n" + block
    if not text.endswith("\n"):
        text += "\n"
    return text + "\n" + block


def strip(text):
    return _BLOCK.sub("", text, 1)


def undo_for(app, path):
    if os.path.abspath(path) == config_path(app.env):
        return strip
    return None


def installed(app):
    """hook install ran (its matugen section is recorded), not only adopt."""
    o = app.state.owners.get("hook")
    return bool(o) and config_path(app.env) in o.get("files", {})


def hand_sync_live(app):
    """A hand-made ~/.local/bin/appglass-sync, not replaced by hook install
    (nor about to be, in an adopt dry run): it still runs the hand pieces."""
    if installed(app) or getattr(app, "hook_planned", False):
        return False
    return os.path.lexists(sync_path(app.env))


def record_enabled(app, sd):
    """Fill in sd[key] (was the unit enabled?) for every unit not known yet;
    nothing without systemctl. Returns sd."""
    if systemctl(app.env):
        for key, unit, _ in ENABLED:
            if key not in sd:
                r = _ctl(app, "is-enabled", "--quiet", unit)
                sd[key] = r is not None and r.returncode == 0
    return sd


def _unit_dir(path):
    # % starts a systemd specifier
    return path.replace("%", "%%").encode()


def unit_render(env, name):
    """The repo's bytes of a sync unit (an old unit's, LEGACY_UNITS), the DMS
    paths moved to $XDG_CONFIG_HOME, $XDG_CACHE_HOME and $XDG_DATA_HOME when
    those are not the defaults (core reads the DMS files there)."""
    if name in LEGACY_UNITS:
        data = LEGACY_UNITS[name]
    else:
        with open(os.path.join(repo_root(), "shims", "sync", name), "rb") as f:
            data = f.read()
    if env.config_home != env.home_path(".config"):
        data = data.replace(b"=%h/.config/", b"=" + _unit_dir(env.config_home) + b"/")
    if env.cache_home != env.home_path(".cache"):
        data = data.replace(b"=%h/.cache/", b"=" + _unit_dir(env.cache_home) + b"/")
    if env.data_home != env.home_path(".local", "share"):
        data = data.replace(b"=%h/.local/share/", b"=" + _unit_dir(env.data_home) + b"/")
    return data


def opted_out(app):
    """The user took the hook section out of the matugen config (the file
    is there, recorded, and holds no BEGIN line)."""
    p = config_path(app.env)
    if not installed(app) or not os.path.isfile(p):
        return False
    with open(p, "rb") as f:
        return BEGIN.encode() not in f.read()


def plan(app, ctx=None, keep_optout=False):
    """What hook install writes, planned in a ctx (doctor compares it with
    the disk). Raises Conflict for a hand-made unit or script. keep_optout
    (doctor): a section the user took out stays out."""
    env = app.env
    ctx = ctx or app.ctx("hook")
    block = section(env)
    if keep_optout and opted_out(app):
        ctx.edit_text(config_path(env), lambda t: t, undo=strip)
    else:
        ctx.edit_text(config_path(env), lambda t: add(t, block), undo=strip)
    for n in UNITS:
        ctx.write_owned(unit_path(env, n), unit_render(env, n), mode=0o644)
    ctx.write_owned(sync_path(env), sync_shim(env), mode=0o755)
    return ctx


def install(app, dry_run=False, keep_optout=False):
    from .core import refuse_orphans
    env = app.env
    refuse_orphans(app)
    for p in (template_path(), bin_path()):
        if not os.path.exists(p):
            app.error("hook: %s is missing" % p)
            return
    try:
        ctx = plan(app, keep_optout=keep_optout)
    except Conflict as ex:
        app.error("hook: %s (appglass adopt takes the hand-made sync files over)" % ex)
        return
    had = "hook" in app.state.owners
    tool = systemctl(env)
    if dry_run:
        changed = app.commit(ctx, dry_run=True)
        for p in changed:
            app.info("hook: would %s %s" % ("write" if os.path.lexists(p) else "create",
                                           env.tilde(p)))
        if not changed:
            app.info("hook: already installed in %s" % config_path(env))
        app.info("hook: would run systemctl --user daemon-reload, %s"
                 % ", ".join(" ".join(c + (u,)) for _, u, calls in ENABLED for c in calls)
                 if tool else "hook: systemctl skipped (sandbox)")
        return changed
    sd = record_enabled(app, dict((app.state.owners.get("hook") or {}).get("systemd") or {}))
    stop_legacy(app)
    changed = app.commit(ctx)
    o = app.state.owners.get("hook")
    if o is not None and tool and o.get("systemd") != sd:
        o["systemd"] = sd
        app.state.save()
    if tool:
        _ctl(app, "daemon-reload")
        ok, failed = [], []
        for _, unit, calls in ENABLED:
            good = True
            for c in calls:
                args = c + (unit,)
                r = _ctl(app, *args)
                if r is None:
                    good = False        # _ctl warned
                elif r.returncode != 0:
                    good = False
                    app.warn("hook: systemctl %s failed: %s"
                             % (" ".join(args), (r.stderr or r.stdout).strip()))
            (ok if good else failed).append(unit)
        if ok:
            app.info("hook: %s enabled" % ", ".join(ok))
        if failed:
            app.info("hook: units written, not enabled: %s (systemctl failed; "
                     "appglass hook install again once the user session runs)" % ", ".join(failed))
    else:
        app.info("hook: systemctl skipped (sandbox): %s not enabled"
                 % ", ".join(u for _, u, _ in ENABLED))
    if changed:
        app.info("hook: %s in %s" % ("updated" if had else "installed", config_path(env)))
    else:
        app.info("hook: already installed in %s" % config_path(env))
    app.info("hook: matugen renders %s, then runs %s %s"
             % (output_path(env), bin_path(), HOOK_ARGS))
    from . import rescue
    rescue.refresh(app)
    return changed


def refresh(app):
    """An update of the repo (a DMS plugin update runs no hook install): the
    hook's files follow the repo render, a section the user took out stays
    out, then daemon-reload. Writes only what differs; nothing before hook
    install."""
    if getattr(app, "dry_run", False) or not installed(app):
        return
    try:
        ctx = plan(app, keep_optout=True)
    except Conflict:
        return      # doctor names the hand-made file
    legacy = stop_legacy(app)
    changed = app.commit(ctx)
    units = set(unit_path(app.env, n) for n in UNITS)
    if (legacy or units.intersection(changed)) and systemctl(app.env):
        _ctl(app, "daemon-reload")


def start_verify(app):
    """The hook run queued checks: start appglass-verify.service (never
    enabled; it runs once, idle, and ends). Nothing without systemctl."""
    if not installed(app) or not systemctl(app.env):
        return False
    r = _ctl(app, "start", "--no-block", VERIFY_UNIT)
    return r is not None and r.returncode == 0


def remove(app):
    from .core import refuse_orphans
    app.no_event("remove the hook")
    env = app.env
    refuse_orphans(app)
    out = output_path(env)
    o = app.state.owners.get("hook") or {}
    sd = o.get("systemd") or {}
    recs = {n: o.get("files", {}).get(unit_path(env, n)) for n in UNITS}
    for key, unit, _ in ENABLED:
        # disabled when its file goes (appglass created it) or it was off
        # before install
        rec = recs[unit]
        if (rec is not None and rec.get("kind") == "created") or sd.get(key) is False:
            _ctl(app, "disable", "--now", unit)
    stop_legacy(app)
    removed = app.remove_owner("hook")
    if removed and any(recs.values()):
        _ctl(app, "daemon-reload")      # unit files deleted or restored
    if os.path.exists(out):
        env.guard(out)
        os.remove(out)
    from . import rescue
    # last: the sweep runs remove from this copy (modules already imported)
    rescue.drop(env)
    app.info("hook: removed" if removed else "hook: not installed")
