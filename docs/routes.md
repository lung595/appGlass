# Routes: how each kind of app gets its glass

A route is the way one kind of app is made to paint its own background with alpha. Every route has the same target, from the DMS level ([engine.md](engine.md#the-levels)):

- content at the level (alpha 153 at 0.60);
- bars at `max(content, 0.65)` (alpha 166 at 0.60);
- popups at 1.0;
- text at 255.

Every route also adds the app's app-id to the `opacity 1.0` rule in `~/.config/niri/appglass.kdl`. No route fades an unfocused window: it looks the same as a focused one (the unfocused fade of 0.1.3 and before is gone). Every route is undone by switching its family off, with the family name from the table below: `dms ipc call appGlass app <family> off` while the plugin is installed and enabled (for example `dms ipc call appGlass app gtk3 off`), or `appglass set apps.<family>.enabled false --apply` without it. `appglass remove --only <family>` takes the files out too, but only until the next sync or `appglass apply --all` while the family is still on in settings. The switch in Settings > Apps takes the files out only for a Forced or Mod app; for a Native app it shows Paused and the files stay (see [guide.md](guide.md#per-app-switch)). A Forced or Mod route is on by default, but goes live only once its hidden check passes ([engine.md](engine.md#the-gate-glass-waiting-stale-opaque-off-excluded)). No app waits for a click: an app installed later (the sync's path unit sees its launcher) or placed by Learn open windows (in the plugin it ends with a sync; `appglass learn` alone waits for the next sync or apply) takes its toolkit's route the same way, and only your off for that app keeps it out. A Native route is on at once and stays on: its check is recorded and shown, a failed one never pauses it, and a check that cannot judge (unverifiable) changes nothing ([engine.md](engine.md#what-a-check-judges-and-what-it-never-does)).

The "Measured" lines come from window screenshots taken in a nested niri session (or, where noted, on the real desktop), with the alpha read per pixel. "0.80" means the measurement was taken at a DMS level of 0.80, where the content target is alpha 204. The per-toolkit pages have the full results.

The app lists below name the apps each family lists by hand. The GTK3, GTK4 and Qt routes also take any app of their toolkit that the engine finds ([engine.md](engine.md#routes-by-toolkit)). The full matrix, with the measured result per app, is in [apps.md](apps.md).

| Route | Kind | Family | Apps | Default |
|---|---|---|---|---|
| [Terminal opacity key](#terminals) | Native | `alacritty`, `kitty`, `foot`, `ghostty`, `wezterm`, `konsole` | Alacritty, kitty, foot, Ghostty, WezTerm, Konsole | on |
| [GTK4 CSS](#gtk4--libadwaita) | Native | `gtk4` | Nautilus, GNOME Software, Zenity, the file chooser portal, Flatseal (native package), GNOME Web (chrome only); flatpaks: GNOME Text Editor, Mission Center, Resources; any other GTK4 app that uses libadwaita (a plain GTK4 app, with no libadwaita, gets the fallback) | on |
| [GTK3 theme](#gtk3) | Native | `gtk3` | Solaar, nvidia-settings, GPU Screen Recorder (flatpak), any other GTK3 app | on |
| [Qt style plugin](#qt-widgets-vlc-kate-konsole) | Native | `qtstyle` | VLC, Kate and Konsole (flatpak), any other host Qt 6 Widgets app (not one that also links Qt Quick/QML: that one keeps the fallback) | on |
| [App config](#kate-mpv-gimp-zed) | Native | `kate`, `mpv`, `gimp`, `zed` | Kate (editor theme), mpv, GIMP 3, Zed | on |
| [KDE colour scheme](#kde-connect-kde-colour-scheme) | Native | `kdeconnect` | KDE Connect (the app and the SMS app) | on |
| [Obsidian snippet](#obsidian) | Native | `obsidian` | Obsidian | on |
| [Herdr theme](#herdr) | Native | `herdr` | Herdr | on |
| [Dux keys](#dux-files-and-dux-calendar) | Native | `dux` | Dux Files, Dux Calendar | on |
| [Vencord theme](#discord-vencord) | Mod | `vencord` | Discord with Vencord | on, after its check |
| [Electron inspector hook](#feishin-and-vscodium-electron-inspector-hook) | Forced | `feishin`, `vscodium` | Feishin, VSCodium | on, after its check |
| [Electron loader, generic](#any-electron-app-generic-electron-loader) | Forced | `electron` | Signal, VS Code (flatpak), any other Electron app (AppImage, directory install or flatpak) | on, after its check |
| [WebKit shim](#lian-li-webkitgtk-shim) | Forced | `lianli` | Lian Li Linux | on, after its check |
| [WebKit shim, generic](#any-webkitgtk-app-generic-webkit-shim) | Forced | `webkit` | Kiri, Modrinth App (flatpak), any other GTK3 WebKitGTK 4.x app, host or flatpak | on, after its check |
| [Qt Quick shim](#jellyfin-qt-quick-shim) | Forced | `jellyfin` | Jellyfin Desktop | on, after its check |
| [Colour-key shim](#localsend-and-artcraft-colour-key-shim) | Forced | `localsend`, `artcraft`, `vectorcraft`, `wordcraft` | LocalSend (host package or flatpak), VectorCraft and WordCraft (GPU route only), ArtCraft Launcher (GPU route through a Vulkan layer, else CPU route) | on, after its check |
| [Colour-key shim, generic](#any-flutter-app-generic-colour-key-shim) | Forced | `flutter` | any other Flutter app (host or flatpak), keys learned by its check | on, after its check |
| [Colour-key layer, generic](#any-egui-app-on-wgpu-generic-colour-key-layer) | Forced | `egui` | PhotoCraft, PdfCraft, GridCraft, SoundCraft, any other host egui app on wgpu, keys learned by its check | on, after its check |
| [Opaque](#opaque) | | | Steam, Chrome, games, everything else | |

## Terminals

### Alacritty

- **Writes:** `~/.config/alacritty/appglass.toml` (`[window] opacity` = content, plus palette fixes), imported right after `dank-theme.toml` in your `alacritty.toml`. The main file's own `opacity` line is commented out, because the main file wins over every import.
- **Text:** the palette entries that are too faint on glass (DMS black, magenta, bright black, dim colours) are moved toward white on a dark scheme, toward black on a light one, until text reaches 2.25:1 over any backdrop.
- **Measured:** before, under the DMS rule alone, every pixel of the window, text included, is alpha 153. After, the background is 153 and the text 255. Source: [terminal.md](terminal.md).
- **Reload:** live.
- **Undo:** `appglass remove --only alacritty` restores `alacritty.toml` byte for byte.

### kitty, foot, Ghostty, WezTerm, Konsole

- **Writes:** an owned file at the content level with the DMS palette made readable on glass, included by the main config (edited, backed up): kitty `appglass.conf` (`background_opacity`), foot `appglass.ini` (`alpha`), Ghostty `appglass` (`background-opacity`), WezTerm `appglass.lua` (`window_background_opacity`, the tab bar at the bar level), Konsole an `AppGlass` colour scheme and profile (`Opacity`). The flatpak builds of foot, WezTerm and Konsole get the same in their `~/.var/app/<id>` folder. Konsole's tabs and menus take the Qt style (below).
- **Measured:** foot (flatpak) background 153, text 255; Konsole (flatpak) background 153, text 255, popups 255. kitty, Ghostty and WezTerm are not measured here: the writers are unit-tested only. Source: [apps.md](apps.md).
- **Undo:** `appglass remove --only kitty` (or `foot`, `ghostty`, `wezterm`, `konsole`) takes the include out.

## GTK4 / libadwaita

- **Writes:** `~/.config/gtk-4.0/dank-glass.css` (alpha on the background colour roles, from the DMS colours), and adds `@import url("dank-glass.css");` after the DMS import in `~/.config/gtk-4.0/gtk.css`.
- **Apps:** `gtk.css` is read by every GTK4 app, so the niri rule lists every GTK4 app appglass knows: Nautilus, GNOME Software, Zenity, the GNOME file chooser portal (used by Chrome and Electron apps), Flatseal (native package), GNOME Web, the libadwaita demo. GNOME Web is partial: its chrome is glass, the web page stays opaque.
- **Measured:** Nautilus content 153, sidebar 166, popovers and dialogs 255, text 255. Source: [gtk4.md](gtk4.md). A status page in the window background (Nautilus' empty folder) is clear, so it does not stack a second fill on the content (the hidden check at 0.80 read 204 with it, 237 before).
- **Reload:** GTK4 reads the CSS at start: restart the app (the sync unit's GTK theme flip does not reload it).
- **Undo:** `appglass remove --only gtk4` takes the import out and deletes `gtk.css` when nothing of yours is left in it. Taking the import out by hand, or deleting `gtk.css`, is an opt-out that appglass keeps.
- **A `gtk.css` of your own** (anything more than the DMS import line) is never rewritten: the family is skipped and its apps show Fallback. To opt in, add `@import url("dank-glass.css");` after the dank-colors import line yourself.
- **Flatpaks:** flatpak GTK4 apps do not read the host `gtk-4.0` folder. GNOME Text Editor, Mission Center and Resources get the same files in their own `~/.var/app/<id>/config/gtk-4.0`. A `dank-colors.css` you put there yourself as a link to the host one is kept and used; any other file of yours there skips that flatpak only (warned), not the family. Any other GTK4 flatpak the engine finds gets a launcher override that gives that launch read-only access to the host `gtk-4.0` folder; no `flatpak override` is written. Measured: GNOME Text Editor 153, Mission Center 153, Resources 153, text and popups 255 ([apps.md](apps.md)).

## GTK3

- **Writes:** a per-app theme, `~/.local/share/themes/AppGlass/gtk-3.0/gtk.css` (Adwaita, then `dank-colors.css`, then the glass rules), launcher overrides in `~/.local/share/applications/` that start the app with `GTK_THEME=AppGlass`, and `~/.config/autostart/solaar.desktop` with the same change, because Solaar is started at login from the system autostart file (an autostart file you already had is edited, backed up). There is no global `gtk-3.0/gtk.css`, so other GTK3 apps are not affected.
- **Apps:** Solaar, nvidia-settings, GPU Screen Recorder (flatpak), LibreOffice (its VCL gtk3 plugin: the menubar only, see [gtk3.md](gtk3.md#libreoffice-vcl-gtk3-plugin)), and every other GTK3 app the engine finds (an app that starts other apps and a root GUI excepted; a password manager such as Seahorse gets it too, as password managers get native routes only, never a preload or hook unless you switch one on yourself: see [engine.md](engine.md#classes-what-is-never-touched)).
- **Measured:** Solaar content 153 (0.600), header bar and bars 166 (0.651), menus 255, glyph cores 255. Source: [gtk3.md](gtk3.md).
- **Reload:** the sync unit's GTK theme flip (at a DMS colour or level change) makes a running app re-read the theme. After a typed `appglass apply`, restart the app (Solaar is a tray process: quit it first).
- **Unfocused:** the background stays at the content level, and the text keeps its focused colour (Adwaita's backdrop grey is overridden). On a header bar window the title buttons get no ring when unfocused: `tests/test_gtk3.py` `test_unfocused_widgets_keep_their_text` renders the title buttons and a flat header bar button focused and unfocused with real GTK on broadway and checks their pixels.
- **Flatpaks:** a GTK3 flatpak's launcher override also adds `--filesystem=xdg-data/themes:ro --filesystem=xdg-config/gtk-3.0/dank-colors.css:ro` to its `flatpak run`, for that launch only (no `flatpak override`): flatpak puts the host themes folder in the app's own data dir too, where GTK looks for `GTK_THEME=AppGlass` (flatpak passes the variable in), and the theme imports `dank-colors.css` by its host path. GPU Screen Recorder 7.0.0 in the hidden session at 0.75: background 191, text, buttons and fields opaque.
- **Undo:** `appglass remove --only gtk3`. A launcher override you already had is edited, backed up and restored byte for byte.
- **Limit:** started from a shell, the app does not get `GTK_THEME` and keeps the fallback look.

## Qt Widgets (VLC, Kate, Konsole)

- **Writes:** a Qt 6 style plugin built from source with the host Qt, `~/.local/lib/appglass/qt6/styles/libappglass.so`, and a launcher override `~/.local/share/applications/vlc.desktop` that starts VLC with `QT_STYLE_OVERRIDE=appglass`, the same for every other host Qt 6 Widgets app the engine finds. Nothing is preloaded: Qt loads the style itself, and takes its variables out of the environment of the processes the app starts.
- **Kate and Konsole (flatpak):** their launcher override gives that `flatpak run` read-only access to the style and the DMS colours. The host-built style loads in the KDE runtime only when its Qt minor version matches the host Qt: apply reads the runtime branch from the flatpak's metadata (`org.kde.Platform/x86_64/6.11` is Qt 6.11) and, when it is not the host's Qt minor, writes no launcher override and no Kate glass `katerc` for that app, warns, and `appglass status` gives the reason. Kate keeps the fallback look until they match. Konsole keeps its colour scheme glass (status still reads glass, family konsole) with plain tabs and menus.
- **Measured:** VLC 3.0.24 (under XWayland) on host Qt 6 with the appglass style, in a nested niri session at 0.60: controls 153, menu bar and tool bar 166, text 255; the video area stays 255 (black) and the menus are opaque. Since then the style also takes out a child's own black backdrop (an opaque near-black Window it fills itself with, such as VLC's middle zone behind the cone and the cover art) when it is shown or its palette changes: VLC's middle zone is glass when idle and while audio plays, with the cover art on the glass (seen in the style's debug log, `APPGLASS_DEBUG=2`, not measured in pixels). A native or paint-on-screen child keeps its black: the video surface stays opaque, its letterbox bars included. The same style on a Qt 6 Widgets stand-in (menu bar, tool bar, dock, tabs, status bar): content 153, bars 166, text 255, dialogs 255. Screenshot: VLC in the [issue draft](issue-dms.md#screenshots). [qt.md](qt.md) holds the rows from before the style.
- **Needs:** `g++` and the Qt 6 headers. A Qt update rebuilds the plugin.
- **Undo:** `appglass remove --only qtstyle`.
- **Limit:** Qt 5 apps cannot load a Qt 6 plugin, other flatpak apps on the KDE runtime are not routed, and Kate and Konsole get no style while their runtime's Qt minor version is not the host's (status says so): Kate keeps the fallback look, Konsole its colour scheme glass with the niri dim. Once a video has played, Qt makes VLC's middle zone a native window too (the sibling of the native video surface): whether audio after a video still shows the glass there or black was not checked.

## Kate, mpv, GIMP, Zed

Native routes through each app's own config files, for the native and the flatpak build.

- **Kate:** a KSyntaxHighlighting theme "AppGlass" with a clear editor background, under the Qt style glass. Measured (flatpak): 153, text 255, popups 255; the minimap stays a tint.
- **mpv:** `background-color` with the content alpha in `appglass.conf`; the video, the OSD and the console stay opaque. Measured (flatpak): 153, text 255, popups 255.
- **GIMP 3:** a marked block at the end of the user `gimp.css`. The canvas stays opaque by design. Measured (flatpak): 153, text 255, popups 255.
- **Zed:** `theme_overrides` for the active theme in `settings.json`. Partial: Zed 1.28.1 lays a black floor of alpha 0.40 under the window, so the background measures 194, not 153.
- **Undo:** `appglass remove --only kate` (or `mpv`, `gimp`, `zed`). Source: [apps.md](apps.md).

## KDE Connect (KDE colour scheme)

- **Writes:** `~/.config/kdeconnect.apprc` and `~/.config/kdeconnect.smsrc` (owned; the apps read them and never write them): the `[Colors:*]` groups of a KDE colour scheme from the DMS colours. Kirigami reads the app's own config with kdeglobals under it, so only these two apps change: no kdeglobals, no environment, no launcher.
- **Levels:** the window paints the Window colour and a page lays a 50/50 mix of the Window and View colours over it, so both get alpha `1 - sqrt(1 - content)` and the page lands at the content level; the Header colour lands the header at the bar level. Buttons, tooltips and the selection stay opaque.
- **Measured** (hidden session, 0.75, first screen, no paired device): app 192, SMS app 192, text opaque.
- **Limits:** Kirigami paints menus and dialogs with the same View and Window colours, so they are glass (about the content level), not opaque. Text fields use the View colour: denser than the page, not opaque. A running app keeps its colours until it restarts.
- **Undo:** `appglass remove --only kdeconnect`.

## Obsidian

- **Writes:** `<vault>/.obsidian/snippets/appglass.css` in every vault listed in Obsidian's `obsidian.json`, and turns the snippet on in that vault's `appearance.json` (your other snippets and keys are kept).
- **Measured:** content 153, ribbon, sidebars and tab bar 166, menus and modals 255, text 255; the stock `--text-faint` (under 2:1) is replaced. Source: [electron.md](electron.md).
- **niri rule `opacity 0.999`:** Obsidian's window is created without `transparent: true`, so Chromium sets a whole-window opaque region (`wl_surface.set_opaque_region`, kept) while the snippet paints it with alpha. At `opacity 1.0` niri believes the opaque region and skips what is behind; at 0.999 it blends the window (a census in a nested niri; no black frame was recorded on Obsidian, see Feishin below for the one that was).
- **Reload:** later theme changes reload live. Quit Obsidian before the first `appglass apply`: the first enable needs an Obsidian restart, or the snippet toggled off and on.
- **Check:** the hidden check stages the vault list (`obsidian.json`, only the vaults under your HOME, with their path, time and open flag), so Obsidian opens the vault and its glass, not the vault chooser. A vault outside your HOME is left out of the list.
- **No vault:** with no vault in `obsidian.json` there is nowhere to put the snippet: the family is skipped and Obsidian shows Fallback until you open a vault and apply again.
- **Undo:** `appglass remove --only obsidian`. A snippet you turn off in Obsidian stays off.

## Herdr

- **Writes:** `themes/appglass.json` (DMS colours as `#rrggbbaa`) and a glass copy of the layout Herdr runs in Herdr's config folder, selected in `shared.json` (merged, never replaced). The copy is made from `main`, or from the layout you or a mod picked when it has main's shape (a clone, or `herdr-skillshare` from the skillshare mod).
- **Measured:** content 153, sidebar, tab bar and status bar 166, command palette and menus 255. Source: [gpu.md](gpu.md).
- **Reload:** the theme live. Herdr reads `shared.json` only at start: after appglass selects the glass layout again, restart Herdr or run `herdr-app do layout.switch --name appglass`.
- **Needs:** Herdr started once, so its layouts exist.
- **Undo:** `appglass remove --only herdr` puts back the layout you ran. A layout of another shape (win98) is an opt-out that appglass keeps; to switch the glass off for Herdr whatever the layout, `appglass set apps.herdr.enabled false --apply`.

## Dux Files and Dux Calendar

- **Writes:** four keys merged into each app's `ui-settings.json` (the window transparency keys of the DMS `DCommon` base). No colour file: the apps follow DMS live.
- **Measured:** see [qtquick.md](qtquick.md). Panes are drawn on top of the window, so content cannot be more transparent than the bars: Dux Files uses one level everywhere, Dux Calendar 0.86 panes for its dimmed day numbers. The hidden check takes the calendar's panes as a second level: its floating level stacked on the window, 237 at 0.80 (1 - (1 - 0.80)(1 - 0.65)).
- **Reload:** Dux Files live, Dux Calendar after a restart.
- **Undo:** `appglass remove --only dux` puts the keys back.

## Discord (Vencord)

A Mod route: client mods are against Discord's terms. appglass never installs Vencord and never owns it; you install it with the official installer.

- **Writes:** `~/.config/Vencord/themes/appglass-discord.css` (rendered from the DMS colours and levels), and merges `transparent` and the enabled themes into Vencord's `settings.json`.
- **After a Discord update:** the next sync run (a DMS colour or opacity change, an app install, or the daily timer) re-runs the Vencord installer CLI, so the glass comes back. It runs it only from `~/.local/share/appglass/VencordInstallerCli-linux`, and only when that file is executable; nothing else is looked for. The one-line install command from vencord.dev does not keep the installer, so put it there yourself:

  ```sh
  curl -fL -o ~/.local/share/appglass/VencordInstallerCli-linux \
      https://github.com/Vencord/Installer/releases/latest/download/VencordInstallerCli-linux
  chmod +x ~/.local/share/appglass/VencordInstallerCli-linux
  ```

  `.gitignore` keeps it out of the clone's changes. Without it, run the Vencord installer again yourself after each Discord update. That installer patches Discord's own `app-*/resources` folder. The niri rule is written only while Vencord is in the newest Discord folder; otherwise Discord keeps the fallback look.
- **Measured:** not measured in a nested session for this version.
- **Default:** on, live once its hidden check passes. Switch it off in Settings > Apps, or `appglass set apps.vencord.enabled false --apply` without the plugin.
- **Check:** none can run. The Discord client, its Vencord patch and the login live in `~/.config/discord`, which the hidden check does not copy (left alone, the bootstrap would show its zenity updater and download a plain client). So Discord's check is always unverifiable: it goes live only when you switch it on yourself in Settings > Apps (that on is kept, with one "glass could not be checked" notification).
- **Undo:** `appglass remove --only vencord` puts Vencord's settings back. It does not uninstall Vencord.

## Feishin and VSCodium (Electron inspector hook)

Feishin and VSCodium have no CSS hook of their own. This version uses the Node inspector, which their Electron fuses allow. The wrapper starts the app through its normal flatpak command with the inspector on, injects a small hook into the main process, and the hook clears the window background and adds the glass CSS (for VSCodium a workbench stylesheet, plus a marked block in its `settings.json` for the canvas colours).

- **Writes:** `~/.local/lib/appglass/feishin/` (the hook, the injector, the CSS), the wrapper `~/.local/bin/appglass-feishin`, and a launcher override `org.jeffvli.feishin.desktop` that starts the wrapper. VSCodium: the same under `vscodium/`, `appglass-vscodium` and `com.vscodium.codium.desktop`.
- **The port:** the inspector listens on 127.0.0.1 only, on a random port. The port is not listed over HTTP: the session id is read only by the wrapper, from a private (0700) folder, and deleted after the injection. Right after the injection the injector closes the inspector, and checks that the port refuses connections ([engine.md](engine.md#feishin-and-vscodium-the-inspector-port-is-closed-after-the-injection)).
- **Measured:** Feishin on the real desktop at 0.80, background 204, text 255 (see the [issue draft](issue-dms.md#screenshots)); the port gone about 4 s before the screenshot on Feishin 1.17.0. VSCodium (flatpak): 153, text 255 ([apps.md](apps.md)).
- **The niri rule is `opacity 0.999`, not 1.0:** Chromium creates the window without `transparent: true`, so it marks the whole window opaque (`wl_surface.set_opaque_region`) while its buffer has alpha, and the hook's clear background comes too late to change that. At `opacity 1.0` niri believes the opaque region and does not draw what is behind the window. Recorded with the DMS blur rule and a 1.0 rule: about 0.2 s after the window gets focus back (when a neighbour repaints) the whole window shows over black, until Feishin repaints. With `opacity 0.999` niri blends the window and it stays glass, so `appglass.kdl` has a block at `opacity 0.999` for Feishin and VSCodium (Obsidian and the WebKit shim apps join it, for the same reason) after the glass block. VSCodium uses the same hook and gets the same rule. The black-window issue was not recorded on it.
- **Default:** on, live once its hidden check passes. Switch it off in Settings > Apps.
- **Undo:** `appglass remove --only feishin` (or `vscodium`). The next launch is the plain app.
TODO(engine): a `NODE_OPTIONS=--require` route needs no port and ranks first where the fuse allows it (Feishin's does); port routes get a "port" badge, and one setting in Settings > Advanced turns them all off.

## Any Electron app (generic Electron loader)

- **Who:** found by its toolkit: a host Electron app, an AppImage (detect reads the AppImage's squashfs directory table, as bytes, for `resources/app.asar`; nothing in the image runs) or a directory install whose launcher starts a file of the folder that holds `resources/app.asar` (Signal, Slack, Element, OpenWhispr, ...). Obsidian, Discord, Feishin and VSCodium keep their own families. An Electron flatpak too (Signal, VS Code): its copy is made of the flatpak's own files (its `/app`, the deploy's `files/`) and runs as its `/app` (below). Not a launcher script outside the app's folder (the copy would not be reached): that one keeps the fallback look, and `appglass status` says why.
- **Why a copy:** most Electron apps turn the outside hooks off with their fuses (`NODE_OPTIONS` and `--inspect` off, `OnlyLoadAppFromAsar` on: Signal 8.x), so the only code the app loads is its own `resources/app.asar`. appglass never changes the installed app. The wrapper keeps a user-owned copy in `~/.cache/appglass/electron/<key>/<sig>/` (an AppImage unpacked with its own `--appimage-extract`, a directory install copied with `cp --reflink=auto`, so no extra space on btrfs or XFS), renames the copy's `app.asar` to `_app.asar` and puts a loader asar in its place: `agl-loader.js` installs `agl-hook.js` (the Feishin hook: the window background cleared, the page CSS and script) and starts the app's own main script. The loader asar keeps the app's `name`, `productName` and `version`, so its profile, its Wayland app-id and its single-instance lock stay the app's. An update of the app (or of the loader) makes a new copy at the next launch, and the copies no process runs from are deleted. Asar integrity is not checked on Linux.
- **Writes:** in `~/.local/lib/appglass/electron/`: `agl-copy.py`, `agl-loader.js`, `agl-hook.js`, `electron-glass.js` (the WebKit route's page script), `electron-glass.css.tmpl` and `electron-glass.css` (the levels, rendered at every start), `electron-vscode.css.tmpl` and `electron-vscode.css` (the VS Code stylesheet: the palette filled in by apply, the levels at every start); the wrapper `~/.local/bin/appglass-electron`, and per app `Exec=appglass-electron <key> <its Exec>`: an override of a system launcher, or your own launcher edited in place (an AppImage's, written by a software center), backed up and put back by remove.
- **How:** the same page script as the generic WebKit route: the page colour at the content level, large boxes of another colour at the bar level, popups left opaque, text never touched. An AppImage's copy runs with `APPIMAGE` set to the original file, so its updater replaces the AppImage, not the copy.
- **Flatpaks:** the wrapper reads the deploy with `flatpak info --show-location <id>` and copies its `files/` (with reflinks, as a directory install) to the same store; the copy's `resources/app.asar` is the loader. It then starts the app's own `flatpak run` command with `--app-path=<the copy>` (the copy is the app's `/app`, so its launcher script and its zypak sandbox helper run unchanged, the renderers too), `--filesystem=~/.local/lib/appglass/electron:ro` and `--env=AGL_CSS=...` (and `AGL_JS`), for that run only: appglass writes no `flatpak override`, so there is nothing to restore. A flatpak update is a new deploy: a new copy at the next launch. A copy a flatpak runs is kept as long as its instance runs (its `$XDG_RUNTIME_DIR/.flatpak/<instance>/info` names it as `app-path`; inside, the executable is `/app/...`). Signal's flatpak launcher script asks about the password store in a zenity dialog until Signal has a `config.json`: the hidden check seeds `{}` there (Signal adds its key).
- **Folder apps:** VS Code has no `app.asar`: its app is the folder `resources/app`, and its own scripts name files in it (`bin/code` runs `resources/app/out/cli.js`), so the folder is kept and the loader goes in it: `package.json`'s `main` becomes `agl-loader.cjs` (the app's own main is kept as `aglMain`), with the hook beside it as `agl-hook.cjs` (`.cjs`: the package is an ES module).
- **VS Code builds:** a copy whose folder holds `out/vs/workbench` gets the vscodium family's stylesheet (`electron-vscode.css`, the palette filled in by apply, the levels by the wrapper) instead of the page script, which marked VS Code's panes at the wrong level (background 177 for 153). The vscodium family's `settings.json` block is not written: the minimap and the terminal keep their theme colours.
- **Measured:** Signal 8.x (AppImage) in the hidden session at 0.75, on its first screen (no account): background 191 for 191, 23769 opaque text pixels. Flatpaks, in the hidden session (`appglass-verify-run`, no network, a throwaway HOME) through the wrapper at 0.60: Signal 8.37 on its first screen, background 153 (95% of the window), 21438 opaque text pixels; VS Code 1.149, background 153 (56%), 129079 opaque text pixels, its Copilot chat panel and the minimap opaque.
- **niri rule `opacity 0.999`:** the same as Feishin: Chromium marks the whole window opaque, so the family is in the blend block.
- **Check:** with no network, in the hidden session. The copy is made before the session waits for the window (`verify_prepare`, masked as the app is), in the real `~/.cache` (a copy in the check's throwaway HOME would sit in the runtime dir's RAM). An apply deletes the copies of the apps that are not glass (a check that did not pass, an app switched off). The first check passes, the apply edits your launcher, and that changes the app's fingerprint once, so a second check runs right after. `tests/test_electron.py` runs the family in a sandbox: Signal waits at default settings, `appglass verify` passes, the next apply puts the wrapper in its launcher, and remove gives every byte back.
- **Default:** on, live per app once its hidden check passes. Switch an app off in Settings > Apps.
- **Undo:** `appglass remove --only electron`: the launchers come back and the copies are deleted (one an app still runs from goes at its next glass launch). The next launch is the plain app.

## Lian Li (WebKitGTK shim)

- **Writes:** `appglass-wk.so` built with `gcc` in `~/.local/lib/appglass/lianli/`, the page CSS, the wrapper `~/.local/bin/appglass-lianli` and a launcher override. The shim is preloaded for that one launch: it clears the WebView background, gives the window an alpha visual and adds the CSS.
- **Measured:** on the real desktop at 0.80, background 204, text 255 (see the [issue draft](issue-dms.md#screenshots)); in a nested niri with its daemon hidden (`tests/e2e/lianli.sh`, Lian Li Linux 1.3.0), content 153 and bars 166. 1.3 paints its main area (`div.main`) over the page background: the CSS clears it, and its empty device list (`div.empty-state`) takes the card level.
- **niri rule `opacity 0.999`:** the same as the generic route below: GTK3 sets the window's opaque region whole (`add(20, 20, 1000, 600)` in a nested niri) whatever the shim paints; the shim clears it and the rule is the second guard.
- **Limit:** the NVIDIA WebKit workarounds (`WEBKIT_DISABLE_DMABUF_RENDERER=1`, `WEBKIT_DISABLE_COMPOSITING_MODE=1`) make a transparent WebView nearly invisible (alpha about 0). See [webkit.md](webkit.md).
- **Default:** on, live once its hidden check passes, but the check cannot judge Lian Li: it hides the daemon (as it must), so Lian Li lays its "Check your installation / Waiting for daemon" dialog and a scrim over the page (background about 202 for 153 on 1.3.0, `tests/e2e/lianli.sh`; 224 for 204 at 0.80). So the check is unverifiable up front (`verify_skip`): no hidden session starts, `appglass status` says "could not be checked", Lian Li stays opaque and its switch in Settings > Apps shows off (a plain marker is written only when its wrapper is already on disk, and it is not a verdict). Switching it on yourself in Settings > Apps (`apps.lianli.enabled` in `settings.json`) makes it glass, and an unverifiable check keeps it so.
- **Undo:** `appglass remove --only lianli`.

## Any WebKitGTK app (generic WebKit shim)

- **Who:** found by its toolkit: a host app whose binary links `libwebkit2gtk-4.x` and `libgtk-3` (Kiri, the Tauri / wry apps), or a flatpak of that kind (the Modrinth App). The shim glasses the window only while the WebView is all it draws, looked at again whenever a widget maps or unmaps: with native widgets beside the view (a mail client's folder list, even one shown after the window maps) the window is opaque and the check fails it. A host launcher whose command is a script is refused (the preload would not reach the app). Lian Li keeps its own family. Not WebKitGTK 6 / GTK4 (the shim's window code is GTK3): that one keeps the fallback, and `appglass status` says why.
- **Writes:** `appglass-wk.so` built with `gcc` in `~/.local/lib/appglass/webkit/`, `webkit-glass.css` (the levels, rendered at every start) and `webkit-glass.js`, the wrapper `~/.local/bin/appglass-webkit` and one launcher override per app (`Exec=appglass-webkit <key> <its Exec>`).
- **How:** the same shim as Lian Li; the page script reads the page's own colours: the page colour at the content level, large boxes of another colour (sidebars, headers, status bars, cards) at the bar level, popups (dialogs, menus, listboxes, tooltips, floating boxes) left opaque, text never touched. See [webkit.md](webkit.md#the-generic-route-family-webkit).
- **Flatpaks:** the shim built on the host loads in a flatpak runtime: it resolves GTK and WebKit with `dlsym` and needs only glibc 2.34 (`objdump -T`; the GNOME 51 runtime has a newer one), so no runtime SDK is needed. The wrapper starts the app's own `flatpak run` command with `--filesystem=~/.local/lib/appglass/webkit:ro --env=LD_PRELOAD=<the shim> --env=APPGLASS_CSS=... --env=APPGLASS_JS=...` for that run only (no `flatpak override`, nothing to restore). A flatpak's command is often a script in `/app/bin` (the Modrinth App's sets its app-id with `exec -a`), so the wrapper adds `APPGLASS_WK_RELAY=1`: a process without GTK leaves the shim in the environment for the app it starts, and the first GTK process takes it out as on the host. A runtime with a glibc older than 2.34 does not load the shim: the app runs plain and its check fails.
- **Measured:** Kiri 0.2.1 in a nested niri, measured on its setup screen (no engine in the harness): content 153, bars 166, text 255, its language dialog 255; at 0.80, 204. The Modrinth App flatpak (GNOME 51 runtime), in the hidden session (`appglass-verify-run`, no network, a throwaway HOME) through the wrapper at 0.60: background 153 (56% of the window), 96298 opaque text pixels; offline, its error toasts and its banner stay opaque.
- **niri rule `opacity 0.999`, opaque region cleared:** GTK3 sets the window's opaque region to the whole window from its opaque CSS background (at its realize, each resize and each style change, app-paintable or not), so with the glass painted in it the window said it was opaque. At `opacity 1.0` niri believed it and skipped what is behind: the background flickered as the windows below repainted. Recorded on Kiri in a nested niri, over a window that repaints: at 1.0, 0 of 79 frames changed behind it; at 0.999, 72 of 79. The shim now clears the region of a glass window after GTK each time (`gdk_window_set_opaque_region(window, NULL)`; at 1.0, 71 of 79 frames changed behind it, and resizes and focus changes sent no region again), and `appglass.kdl` blends the family at 0.999 as well. Until the page first paints, the window is not glass yet (it keeps its own opaque background, see [webkit.md](webkit.md)), so it keeps GTK's whole region, which is true then: in a nested niri census Kiri sent the whole region at map and cleared it about 4.5 s later, Lian Li about 4.8 s after map. The 0.999 rule covers that switch too.
- **Compositing forced, damage tracking off:** Kiri sets `WEBKIT_HARDWARE_ACCELERATION_POLICY_NEVER`. Without compositing, WebKitGTK 2.54 repaints a partial frame (a hover) only in its damaged rects, and the rest of the frame is cleared. On an opaque view, the view's background hides that. On the clear view, the whole page but the hovered item went bare (Kiri, NVIDIA, on the live desktop: the nested check never hovers). The shim turns NEVER into ALWAYS (`webkit_settings_set_hardware_acceleration_policy`): every frame is drawn whole. It also turns the features `PropagateDamagingInformation` and `UseDamagingInformationForCompositing` off on the view's settings before its first load (`webkit_settings_set_feature_enabled`, looked up by name: an older WebKit has nothing to turn off). That alone did not fix Kiri: retested live on 2026-11-24, the page still went bare until the policy was forced. `GDK_GL=software-draw`, more features off (`UnifyDamagedRegions`, `UseSkiaForComposition`) and full GTK redraws did not fix it either: the frame is cut in WebKit, not in GTK. A policy set as a property (`g_object_set`) is not caught.
- **Check:** with no network and the `/run` entries its binaries name hidden. Kiri's passes in `tests/e2e/webkit.sh` (it waits at default settings, `appglass verify kiri` passes, the next apply gives it the glass); no other WebKitGTK app was checked.
- **Default:** on, live per app once its hidden check passes. Switching an app on yourself makes it glass at once, until its queued check runs: a failed check makes it opaque again, whatever the switch says. Switch an app off in Settings > Apps.
- **Undo:** `appglass remove --only webkit`. The next launch is the plain app.

## Jellyfin (Qt Quick shim)

- **Writes:** `libjfglass.so` in `~/.local/lib/appglass/jellyfin/`, the CSS, the wrapper and a launcher override. The shim is preloaded into the main process only. It gives the window an alpha channel, clears the web view background and shows the video layer only while a video plays.
- **Measured:** in an isolated session at 0.80, the home page background 204 and text 255; a playing, paused or OSD video stays 255, popups 255.
- **Needs:** nothing to build. The shim comes from the release: the release CI builds it from `shims/qtquick-shim/jfglass.cpp` in the flatpak SDK of Jellyfin's runtime (`org.kde.Sdk//6.11`, the commit pinned in `shims/qtquick-shim/prebuilt.json`), and that file pins its sha256 for that source. appglass downloads it once (cached in `~/.cache/appglass/prebuilt/`) and checks the sha256 before it writes it. When the download fails, or for a runtime with no pin, it is built here with `g++` and host Qt 6.11 or newer, as before; a runtime update rebuilds it then.
- **Backdrops:** the item backdrop art (Jellyfin's Display > Backdrops) is hidden: it covers the whole window opaque.
- **Default:** on, live once its hidden check passes. Switch it off in Settings > Apps.
- **Undo:** `appglass remove --only jellyfin`.

## LocalSend and ArtCraft (colour-key shim)

Flutter and egui apps draw everything themselves into one surface. The shim replaces the app's own background colours (known keys) with the same colour at the glass level, and leaves every other pixel, text included, untouched.

- **Writes:** `appglass-ck.so` built with `gcc`, the wrapper (`appglass-localsend`, `appglass-artcraft`) and a launcher override. LocalSend is the host package (`localsend_app`, as Fedora, Arch and Debian ship it; the wrapper preloads the shim into it) or the flatpak (the lib folder passed read-only for that run only, with no `flatpak override`); both launchers have the id `org.localsend.localsend_app`, and the wrapper takes the host binary when there is one. ArtCraft also gets the Vulkan layer `VK_LAYER_APPGLASS_glass` and its device probe in `~/.local/lib/appglass/artcraft/vk/` (nothing in the system or user Vulkan layer folders).
- **ArtCraft's routes:** the wrapper picks one at every start ([artcraft-gpu.md](artcraft-gpu.md#install-and-routes)):

  | Route | When | What it does |
  |---|---|---|
  | GPU | the layer is installed and the probe finds a Vulkan device that is not the CPU | wgpu stays on Vulkan; the layer asks for a premultiplied swapchain and runs the colour keys on the GPU; no frame cap |
  | CPU | `APPGLASS_ARTCRAFT=cpu`, no layer (it did not build), or only llvmpipe, no device or a probe that fails; Mesa EGL installed | Mesa EGL with wgpu's GL backend on llvmpipe (software rendering), the colour keys, swaps capped at 60 fps |
  | plain | `APPGLASS_ARTCRAFT=off`, the check not passed yet (waiting, stale, paused), a light system theme, no keys, or neither route possible | the launcher as it ships, opaque |

  `appglass status`, `doctor` and the plugin's app row say which route it takes and why.
- **VectorCraft** (family `vectorcraft`, from the makers of ArtCraft, the same egui on wgpu) takes ArtCraft's GPU route with its own keys (its canvas and cards at the content level, its tool, panel and menu bars at the bar level), its own build of the shim and the layer in `~/.local/lib/appglass/vectorcraft/`, and the wrapper `appglass-vectorcraft`. It has no CPU route: with no layer, no Vulkan device that is not the CPU, or `APPGLASS_VECTORCRAFT=off`, it starts plain. It keeps its own dark theme whatever the system scheme says. It is a drawing app: a shape filled with a colour close to a key (a dark blue-grey) turns glass with the panels; the artboard is white by default.
- **WordCraft** (family `wordcraft`, same makers, same egui on wgpu) takes VectorCraft's route with its own dark keys (the canvas around the page at the content level, the ribbon and the title, tab, ruler and status bars at the bar level), its own build in `~/.local/lib/appglass/wordcraft/` and the wrapper `appglass-wordcraft` (`APPGLASS_WORDCRAFT=off` starts it plain). It follows the system scheme: its hand keys are dark, and for a light scheme its hidden check learns the keys from a plain shot (as for any Flutter app); until then it starts plain. The page is never a key.
- **Measured:** LocalSend on the real desktop at 0.80: background 204, text 255. The host package (Fedora, LocalSend 1.19.0) in a nested niri at 0.60 with the family's keys: content 153, sidebar 166, text 255 (its light sidebar is `e8f4f0` since 1.19, `e9efed` before; both are keys). ArtCraft at 0.80 on the CPU route: background 204, text 255. VectorCraft 0.25.1 in the hidden session at 0.75: background 191 for 191 (94 % of the window), text opaque. WordCraft 0.20.2 in the hidden session at 0.75: background 191 for 191, text opaque. ArtCraft 0.19.2 in the headless harness at 0.60, both routes: content 153, bar 166, text 255; scrolling costs about 25 times less CPU on the GPU route at 60 Hz ([artcraft-gpu.md](artcraft-gpu.md#the-installed-family-headless-harness)). See [flutter.md](flutter.md), [gpu.md](gpu.md) and the [issue draft](issue-dms.md#screenshots).
- **Limit:** the colour keys are per app and per light/dark theme. A colour that is not a key stays opaque: a miss fails safe, it never fades text.
- **Keys:** the keys are data, one file per app version and dark or light mode (`~/.cache/appglass/keys/`), read by the wrapper through `appglass keys`, so an update or a theme flip needs no wrapper edit.
- **Default:** on, live once its hidden check passes. Switch it off in Settings > Apps.
- **Undo:** `appglass remove --only localsend,artcraft,vectorcraft,wordcraft`.

## Any egui app on wgpu (generic colour-key layer)

- **Who:** found by its toolkit: an app whose binary carries the eframe or egui crate (detect) and wgpu (`wgpu-hal`), a host install. ArtCraft, VectorCraft and WordCraft keep their own families. Refused, with the reason in `appglass status` (the fallback look): egui on OpenGL (glow: its EGL surface has no alpha), a flatpak (the layer does not reach into the sandbox), a launcher whose command is a script or `env`, a launcher of yours with no system one.
- **Writes:** `appglass-ck.so`, the Vulkan layer and its device probe built with `gcc` in `~/.local/lib/appglass/egui/` (ArtCraft's sources), the wrapper `~/.local/bin/appglass-egui` and one launcher override per app (`Exec=appglass-egui <key> <its Exec>`).
- **Route:** ArtCraft's GPU route ([artcraft-gpu.md](artcraft-gpu.md)): wgpu on Vulkan, the layer `VK_LAYER_APPGLASS_glass` keys the app's colours before each present, `appglass-ck.so` drops winit's opaque region. No CPU route: no layer, no Vulkan device that is not the CPU, or no keys for the scheme in use, the plain app.
- **Keys:** learned by the hidden check, as for [any Flutter app](#any-flutter-app-generic-colour-key-shim): one plain shot, at most 3 flat colours, then the judged shot with them.
- **Measured:** in the hidden session at 0.60 with learned keys, each on its first screen: PhotoCraft 0.24.4, PdfCraft 0.23.2, GridCraft 0.20.0 and SoundCraft 0.21.0 (from their release tarballs), and WordCraft 0.20.2 taken as any egui app: content 153 for 153, text opaque, the check's judge PASS.
- **Limit:** the keys come from the first screen the app shows. A view the app opens later in other colours stays opaque (WordCraft's backstage keys its blue sidebar, not its document view: it keeps its own family). An app that stays light in a dark scheme (GridCraft) keys its white surfaces.
- **Default:** on, live per app once its hidden check passes. Switch an app off in Settings > Apps.
- **Undo:** `appglass remove --only egui`. The next launch is the plain app.

## Any Flutter app (generic colour-key shim)

- **Who:** found by its toolkit: an app whose binary links `libflutter_linux_gtk.so` or ships `data/flutter_assets` (the Flutter Linux embedder), a host install or a flatpak. LocalSend keeps its own family. Refused, with the reason in `appglass status`: a launcher whose command is a script or `env` (the preload would not reach the app), a launcher of yours with no system one. Other toolkits the shim could key (iced, winit, slint, and egui on OpenGL) have no generic route: they keep the fallback look ([COSMIC apps](flutter.md#cosmic-libcosmic-apps) included); egui on wgpu has [its own](#any-egui-app-on-wgpu-generic-colour-key-layer).
- **Writes:** `appglass-ck.so` built with `gcc` in `~/.local/lib/appglass/flutter/`, the wrapper `~/.local/bin/appglass-flutter` and one launcher override per app (`Exec=appglass-flutter <key> <its Exec>`). A flatpak gets the lib folder read-only and the preload for that run only (`flatpak run --filesystem=...:ro --env=LD_PRELOAD=...`), no `flatpak override`.
- **Keys:** no hand-made table fits every app, so the hidden check learns them. With no keys yet for the app version and the DMS scheme, it runs the app plain once, reads the plain shot with `appglass.keylearn` (the large flat colours of the window, at most 3; text, highlights and the window shadow are never keys), stores them in `~/.cache/appglass/keys/<key>/<version>/<mode>.json`, then runs the app with them; that second shot is the one judged. A window with no flat colour to key fails its check. The wrapper reads the scheme the app draws in (the system `color-scheme`, else the DMS mode): with no keys for it, the plain app.
- **Measured:** LocalSend 1.19.0 (host) taken as any Flutter app, in a nested niri at 0.60: the learned keys `f4fbf8`, `e8f4f0` (light) and `0e1513` (dark), the wrapper started it with them: content 153, text 255, the check's judge PASS. No Flutter flatpak was installed to try the flatpak path live (it is the LocalSend flatpak's, tested by `tests/test_flutter.py`).
- **Limit:** a learned sidebar or header is keyed at the content level unless it is a band along a window edge (then the bar level). Popups that share the background colour turn glass with it.
- **Default:** on, live per app once its hidden check passes. Switch an app off in Settings > Apps.
- **Undo:** `appglass remove --only flutter`. The next launch is the plain app.

## Opaque

With the default fallback ("Opaque", Settings > Fallback), these windows get `opacity 1.0`: opaque and sharp.

- **Steam (the client window).** Steam stays opaque because no official way gives its window an alpha channel, and appglass does not inject code into Steam (its children are games). Three routes were measured on the real client:
  - the CEF flags for underlays, with the page background made transparent through the CEF debugger: the page was transparent, the window still alpha 255 everywhere, also with GPU compositing off;
  - Steam's GL composer option: the main window and menus always use Steam's system composer, which prints "transparent background not supported"; the GL composer is only used for toasts. With `-cef-disable-xcomposite-workaround` the window was still alpha 255 everywhere.
  - a popup with the `Composited` flag (the GL composer, `SDL_WINDOW_TRANSPARENT`) and a transparent page through the debug port: still alpha 255, as the SDL window is a depth-24 X11 window and Steam never passes the SDL visual hint to `steamwebhelper` (details in [steam.md](steam.md)).

  Steam games are never touched either way.

  `appglass status` lists Steam with no route, and Settings > Apps gives it no switch: the reason reads "Steam client (CEF): no injection, it stays opaque". Only the niri fallback reaches it.
- **Chrome and Chromium browsers.** Web content has no window alpha: measured alpha 255 everywhere. See [electron.md](electron.md).
- **Games, Wine/Proton, SDL.** Opaque with blur off, on purpose. Nothing runs inside a game process. A host GTK4 game is the exception: every host GTK4 app reads the global `gtk.css`, so it gets the glass background like the other GTK4 apps. `apply --all` puts its app-id in the niri glass block (opacity 1.0, blur on), not the games block (blur off would leave that translucent background over nothing), whatever `fallback.mode` is: under the DMS opacity it would fade twice.
- **Root GUIs** (Timeshift through pkexec): opaque, with the reason "runs as root". No file, launcher or environment variable is written for them; `apply --all` puts their app-id in the niri games block (opacity 1.0, blur off), so they stay opaque whatever `fallback.mode` is.
- **Electron apps the loader does not take** (a launcher script outside the app's folder), Java, Tk, X11 apps of other toolkits (a Qt app under XWayland gets the Qt route: VLC was measured that way), Qt from a flatpak KDE runtime (Kate and Konsole excepted): no route in this version.

Settings > Fallback can make Steam, Chrome, Electron apps without a CSS hook, Java, Tk and X11 apps of other toolkits translucent instead ("Translucent (text too)", at the Fallback opacity, 0.70 by default) or leave them at the DMS opacity ("DMS opacity"). Both fade the text with the background. Games, root GUIs and Qt flatpaks on the KDE runtime stay opaque in every mode.
