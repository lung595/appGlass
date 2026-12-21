# Changelog

All notable changes to appGlass are listed here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).
The project uses [Semantic Versioning](https://semver.org/).

## [0.1.17] - 2026-12-21

### Fixed

- **Signal, Kiri and other injected apps no longer stay opaque after one bad check.** The hidden check runs under the unit's limits (half a CPU, nice 19, idle IO), often at login. There the Signal flatpak maps its window 25 to 30 s in, past the window wait, and Kiri keeps its window opaque until its page's first frame, which came after the shot. The first gave "could not be checked", the second "the window is opaque", and either was kept until the app's next update. The window wait is now 45 s of wall-clock time (it counted polls, each slower than its sleep under the limits), the shot waits for a window with a translucent pixel (up to 12 s), and a check that found no window in time runs again once a day.

## [0.1.16] - 2026-12-21

### Fixed

- **The dashboard, the launcher and the notification centre blur the windows behind them.** 0.1.15 kept xray on the DMS island, and DMS opens these inside the island's layer surface (`dms:dankisland`), so they still showed the blurred wallpaper. Only the bar keeps xray now.

## [0.1.15] - 2026-12-21

### Fixed

- **The dock no longer covers the bottom of the windows.** 0.1.14 gave the DMS dock xray along with the bar. The dock's layer surface spans the whole bottom edge, tall enough for its magnification, and sits on the Top layer over tiled windows without reserving that height, so with xray niri painted the blurred wallpaper over the bottom of every window (a band of about 100 px with the dock at the bottom). The dock is out of the xray layer rule; the bar and the island keep xray.
- **The launcher, pop-outs, notifications and OSD blur what is behind them.** With DMS's Xray blur switch on, they showed the blurred wallpaper instead of the windows they open over. appglass.kdl now makes every layer surface non-xray, then gives xray back to the bar and the island only. Floating windows were already non-xray.

## [0.1.14] - 2026-12-21

### Changed

- **Glass costs far less GPU while things move.** appglass.kdl now turns niri's xray on for every window, off for floating windows, and on for the DMS bar and dock. A tiled window blurs the wallpaper, which niri blurs once and reuses; before, the global DMS window rule (`xray false`) redid the blur of every window each frame something under it moved. Tiled windows look the same (in the scrolling layout only the wallpaper is behind them); floating windows still blur the windows behind them; the launcher, notifications, OSD and pop-outs keep DMS's blur. Measured on an RTX 5080 at 4K (3 tiled and 1 floating glass window, 3 runs of 60 s): scrolling 73.9 W to 49.4 W GPU and niri 25.0 % to 12.9 % CPU; a terminal printing 60 lines a second 41.9 W to 36.5 W. The switch is Settings > Advanced > **Xray auto** (on by default, `"xray": "auto"` in settings.json); off writes none of these rules, and the blur is as DMS sets it.
- **An update applies its rules at once.** The plugin's start sync already ran at every load; it now also stores the version once that sync worked.

### Fixed

- **Obsidian PDF exports stay readable.** The export builds a hidden print window and forces its body to `theme-light`, so the glass snippet's light text and accents landed on white paper and the text seemed to vanish. The generated snippet now ends with an `@media print` block that restores a paper palette (white page, near-black text, accents at 4.5:1 or more on white); the on-screen glass is unchanged.
- **The plugin follows appglass's own runs.** When appglass re-applies on its own (an app installed, a theme change), the pill and the page now refresh from the new state.
- **Errors keep their reason.** A failed `appglass get` or `appglass status --json` now shows appglass's message, and a sync stopped at its 120 s limit says so instead of showing its last line.
- **Uninstall leaves no extra sync behind** for a later Set up again.
- **An app whose check could not run is checked again the next day**, as documented, also on a quiet machine: the no-change cache of the hook runs now keys the day.
- **Fewer disk writes per run.** state.json is written only when it changed; a full run wrote and flushed it about 115 times.
- **`appglass remove` keeps a hand edit.** A generated file you edited is saved as `<file>.appglass-changed` before remove deletes it, as apply already did.

## [0.1.13] - 2026-12-09

### Added

- **Any egui app drawn with wgpu gets glass.** A new generic family (`egui`) routes every host egui app on wgpu by its toolkit, as `flutter` does for Flutter apps: ArtCraft's Vulkan colour-key layer, with colour keys learned by the hidden check. PhotoCraft, PdfCraft, GridCraft and SoundCraft pass their check. egui on OpenGL (glow) and egui flatpaks keep the fallback look. ArtCraft, VectorCraft and WordCraft keep their own families.
- **WordCraft gets glass.** WordCraft is egui on wgpu, like VectorCraft, so it had no route and stayed on the fallback look. A new family (`wordcraft`) gives it VectorCraft's route (ArtCraft's Vulkan colour-key layer) with its own dark keys: the canvas, the ribbon and the bars turn glass, the page stays opaque. No CPU route: without a Vulkan GPU it starts plain. It follows the system scheme: its hand keys are dark, and in a light scheme its hidden check learns light keys first. Its hidden check passes.

## [0.1.12] - 2026-12-09

### Fixed

- **WinBoat shows its pages again.** WinBoat draws two blurred gradient balls, larger than the window, behind its pages. Since 0.1.11 a full-window gradient is cleared as the page's backdrop, and it was then also taken for an opaque page laid over the window, so everything beside it was hidden: only the title bar was left on the glass. A gradient backdrop is now cleared and hides nothing.
- **A gradient laid behind the page is cleared too.** WinBoat's setup screen lays a large gradient (z-index -10, 90% x 80% of the window) behind its card, and its hidden check read 247 where it expects 191, so WinBoat stayed opaque. A gradient with a negative z-index over half the window is now a backdrop as well.

## [0.1.11] - 2026-12-09

### Added

- **A password app can take its injected route on its own switch.** Sensitive apps (Proton Pass, Bitwarden, ...) stay opaque by default and on their family's switch. Switching the app itself on in Settings > Apps now lets its injected route run; the switch is shown (off) instead of hidden. The docs name the risk: appGlass code then runs inside the password app.

### Fixed

- **A cold first start no longer fails its hidden check.** The check shot the window 2 s after it mapped. WinBoat, checked right after its install with its copy just made, was shot before its page was marked and failed as holes, which kept it opaque until its next update. The check now shoots once a second until two shots match (6 s at most) and judges the last one.
- **VS Code passes its hidden check again.** VS Code 1.149 opens a sign-in onboarding over the whole workbench on a new profile, so the check measured that dialog. The throwaway profile now has `workbench.welcomePage.experimentalOnboarding` off; your own profile is not touched.
- **Proton Pass's pages are glass.** It paints them with a full-window gradient, and the page script skipped every element with a background image. A full-window gradient (no `url()`) is now the page's backdrop and is cleared; pictures and small gradients stay.
- **An Electron launcher that names a bare command gets glass.** Proton Pass's launcher says `Exec=proton-pass`, a link on PATH. The loader looked for the name in the working directory, found no app and started it plain. A name with no slash is now looked up on PATH first.

## [0.1.10] - 2026-12-06

### Added

- **Any Flutter app gets glass.** A new generic family (`flutter`) takes every Flutter app, host or flatpak, on the colour-key shim. No hand-made keys fit every app, so the hidden check learns them: it runs the app plain once, reads the shot, stores the keys and judges a second run with them. It is on by default and goes live once its check passes.
- **LocalSend from its host package.** The family only looked for the flatpak, so Fedora's `localsend_app` rpm read "not installed". It now takes the host binary too.
- **Electron and WebKitGTK flatpaks get glass.** The generic Electron loader copies the flatpak's own files and runs them with `flatpak run --app-path`, so its launcher and zypak run unchanged. A folder app (VS Code) gets the loader in its own folder and VS Code builds get the VSCodium stylesheet. The generic WebKit shim loads in the flatpak runtime too. Both use options of that one run: no `flatpak override` is written. Signal, VS Code and the Modrinth App pass their hidden check.
- **LibreOffice gets the GTK3 route**, every module (Start Center, Writer, Calc, Impress, Draw, Math, Base). detect finds it by its VCL gtk3 plugin (`libvclplug_gtk3lo.so` beside `soffice`), so its launchers start it with `GTK_THEME=AppGlass`, and one niri rule matches every module's window (a window changes module in place). Only its menubar turns glass: VCL paints the toolbars, sidebar, status bar and the area around the page itself, opaque, as the fallback did. The gtk4 plugin stays opaque everywhere.

### Changed

- **Every route is on by default, with no question.** Switched off, a Forced or Mod route asked before it turned on again; the switch and the route choice now save at once. The routeless and not-implemented adapters are on by default too, so no tier is opt-in anywhere. The Apps page says so.
- **Paused, not Fallback, for an app you switched off.** Fallback now only means the engine left the app off by itself (a check that could not judge it, an app its family does not take).
- **A WebKitGTK flatpak is fingerprinted by its runtime.** It runs the runtime's WebKitGTK, not the host's, so a runtime update rechecks it and a host update does not.
- **Discord's account panel is frosted glass.** The floating panel at the bottom left (avatar, mic, headphones, settings) was a plain see-through plate. It now has a milky tint from the DMS colours (`surface_bright`), a fine grain and a lit top edge over niri's blur, and it blurs the channel list that scrolls beneath it.

### Fixed

- **VLC's middle zone is glass.** VLC fills the area behind the cone and the cover art with its own black, so the middle of the window stayed opaque. A child with its own opaque near-black backdrop in a glass window now loses that fill. The video surface stays opaque.
- **The "not installed" tests no longer see the host's apps.** With mpv installed on the test machine, `test_mpv_gimp` found the real one on PATH and failed. Those tests now run with a PATH that holds only the tools they need. The queue test that waits for an open app gave a budget below the new `APP_MAX` (150 s), so the run never waited; its budget now follows `APP_MAX`.

## [0.1.9] - 2026-12-03

### Fixed

- **Herdr 0.1.19 is glass again.** Herdr 0.1.19 refuses a theme file with alpha colours (`#rrggbbaa`): it dropped the AppGlass theme and layout ("there is no themes/appglass.json") and showed its own opaque look. The theme is now all `#rrggbb`, and the see-through colours (`canvas`, `chrome`, `background`) sit in the glass layout's root `colors`. Its new layout (`work` > `work-body` > `sheet` > `main`) painted `main` in the solid `border` colour under the panes, and its sidebar no longer paints `chrome`: the sidebar now gets `chrome`, the whole work column one `canvas`, and nothing solid is left under the terminals, the Pane gaps choices included. Layouts of the older shape are derived as before.

## [0.1.8] - 2026-12-02

### Added

- **Jellyfin needs no compiler.** Its shim comes prebuilt from the release. The release CI builds it from the same source in the flatpak SDK of Jellyfin's runtime (`org.kde.Sdk//6.11`), and `shims/qtquick-shim/prebuilt.json` pins its sha256; appglass checks it again after the download. When the download fails, or for another runtime, it is built here as before. So Jellyfin no longer needs `g++`, the Qt headers or a host Qt of 6.11.
- **Install build tools.** When a shim cannot be built (no compiler, no Qt headers), Settings > Advanced shows "Install <packages>". It runs the package manager (dnf, apt-get or pacman) through pkexec, which asks for your password, then the apps that waited are checked. `appglass deps` lists what is missing; `appglass deps --install` installs it.
- **Commands.** `deps` is new. The user commands are now `apply`, `remove`, `status`, `levels`, `detect`, `learn`, `get`, `set`, `hook`, `plugin`, `adopt`, `doctor`, `restore`, `verify`, `fail` and `deps`.

### Changed

- **A check whose shim cannot be built is unverifiable, not a fail.** It ran the plain app and said "the window is opaque (no glass)". Now its reason names what is missing and the packages to install. It is checked again once they are installed, or a day later. A check that failed under an older appGlass runs once more.

### Fixed

- **Jellyfin is glass again with backdrops on.** Its item backdrop art (Display > Backdrops) covered the whole window opaque, so the home and detail pages showed no glass. The glass CSS now hides that layer. The hidden check missed it: it has no server, so it shows no backdrop.

## [0.1.7] - 2026-12-02

### Added

- **Signal and the other Electron apps get glass.** A new generic route (family `electron`) takes every host Electron app no family lists: an AppImage or a directory install. Most of them turn the outside hooks off with their fuses, so the app runs from a user-owned copy in `~/.cache/appglass/electron`, whose `app.asar` is a loader that installs the Feishin hook and starts the app. The installed app is never changed. The page is marked by its own colours, as in the WebKit route. Each app goes live once its hidden check passes; Signal's passes. Electron flatpaks keep the fallback look.
- **VectorCraft gets glass.** A new family (`vectorcraft`) gives it ArtCraft's GPU route (the Vulkan colour-key layer) with its own keys. It has no CPU route: without a Vulkan GPU it starts plain. Its hidden check passes.
- **KDE Connect gets glass** (the app and the SMS app): a KDE colour scheme from the DMS colours in their own config files, `kdeconnect.apprc` and `kdeconnect.smsrc`. Menus and dialogs are glass too.
- **GTK3 flatpaks get glass** (GPU Screen Recorder). Their launcher override lends the AppGlass theme and `dank-colors.css` to that run, read only, with no `flatpak override`.
- detect now reads an AppImage's file list, as bytes, so an Electron AppImage is found by its `resources/app.asar`, not guessed from its name. Nothing in the image runs.

### Fixed

- An app whose window is named after its binary, not its launcher (Signal's `signal` for its AppImage launcher), no longer shows twice in status and the plugin, once as an opaque app with no launcher. The app-id its check saw now claims the window before the learned windows are merged.
- The hidden check of an app started by a glass wrapper (the WebKit and Electron routes) now runs an app installed under your HOME, such as an AppImage in `~/AppImages`. The check rewrote that path into its throwaway HOME, where the app is not, so it started nothing and the app stayed opaque as unverifiable.
- A DMS config copied from another machine, or restored with `dms backup restore`, now gets the theme hook and the user units. The plugin's settings said it was set up, so its start skipped `appglass hook install`, and the glass no longer followed DMS theme changes. The plugin now asks `appglass status` whether the hook is installed on this machine, and installs it once after the start sync when it is not.

## [0.1.6] - 2026-12-02

### Fixed

- An app that updates itself while it runs (the ArtCraft launcher) no longer stays opaque until the next day. Its check was queued while its window was open, so it was skipped, and nothing ran it again when the window closed. The queued run now checks the other apps first, then waits for the window to close and checks the app. If the window is still open when the run's 25 minutes are up, the app stays queued.

## [0.1.5] - 2026-12-01

### Fixed

- A hidden check no longer runs during a package transaction (dnf, PackageKit, a software center update). An app checked while its libraries were being replaced could fail and stay plain (Kiri during a WebKitGTK update). The check now waits up to 10 minutes for the transaction to end, else it stays queued for the next run.

### Removed

- **The Discord watch is gone.** `appglass-discord.path` started a check on every write Discord made to `~/.config/discord`. The sync now puts Vencord back after a Discord update: at the next DMS colour or opacity change, app install, or the daily timer. The next `appglass hook install`, plugin sync or appglass run stops and disables the old unit. A typed command also takes its unit files out.

### Changed

- The bar pill, the settings rail, the page titles and the confirm sheet take their last fixed sizes from the DMS theme.

## [0.1.4] - 2026-11-28

### Removed

- **The unfocused fade is gone.** An unfocused window now looks the same as a focused one: no app background turns more transparent when its window loses focus. The Fade page of the settings, its settings (`inactive`, `fallback.inactive`), `appglass vibrancy` and `appglass-vibrancy.service` are gone. Old settings that still hold those keys load without error, and the keys are dropped.
- The GTK files still keep Adwaita's own unfocused cues off: unfocused text keeps its focused colour. In GTK3 this now also covers selected and insensitive tree view rows, expanders, tree lines, column header separators, frame borders, plain buttons, separator rows and paned separators (Solaar, nvidia-settings).
- Obsidian no longer dims its tab titles and the note title when its window loses focus: the snippet keeps Obsidian's focused text colours in both states.

### Changed

- The next `appglass hook install`, plugin sync or typed `appglass apply` stops and disables an old `appglass-vibrancy.service`. A typed command also takes its unit and wrapper out.
- A typed `appglass apply` now also refreshes the CLI copy used by the DMS uninstall sweep (`~/.local/share/appglass/cli`), as `appglass sync` does.

## [0.1.3] - 2026-11-27

### Changed

- The Alacritty fade service (`appglass-vibrancy.service`) runs only while the Alacritty glass is applied. `appglass hook install` no longer starts it for everyone.
- The Alacritty fade service no longer wakes twice a second. It sleeps until a window event, or until appglass changes a setting it reads.
- The Discord watch (`appglass-discord.path`) is on only while the Discord glass (Vencord) is applied.
- Taking a glass out or switching it off stops its unit. `appglass hook remove` still puts the units back as they were before install.
- Notifications go through `dms notify`. `notify-send` (libnotify) is no longer used.
- After a plugin update, the next sync writes the new systemd units and restarts the Alacritty fade service. No `appglass hook install` needed.
- The settings page takes its sizes, radii and spacing from the DMS theme.

## [0.1.2] - 2026-11-27

### Added

- **Uninstalling the plugin from DMS now takes every appglass file out.** A registry install is a clone of the
  repository, and DMS deletes it on uninstall, so the CLI that undoes the glass went with it. `appglass hook install`
  now keeps a copy of the CLI in `~/.local/share/appglass/cli` (`appglass sync` refreshes it after an update), and
  when the plugin's folder is gone at unload the plugin runs that copy with `appglass remove --if-gone <plugin.json>`.
  It waits 4 s (`APPGLASS_SWEEP_GRACE`) and does nothing if `plugin.json` is back (an update), else it restores every
  file, takes the hook and the units out, then the copy. Disabling or reloading the plugin still changes nothing.

### Changed

- The README puts the DMS plugin registry first: install from **Settings → Plugins → Browse**, nothing to run in a
  terminal. On its first start the plugin sets up the theme hook and the user units itself.
- The open category in the settings rail has the same look as Browser Glass's.

### Fixed

- A DMS uninstall left the launchers, CSS, niri rules, matugen hook and user units in place, with the units
  pointing at a deleted clone.

## [0.1.1] - 2026-11-27

### Fixed

- `appglass restore` no longer refuses everything when Herdr's folder is set with an absolute `HERDR_APP_HOME` outside the home folder.
- With a moved `XDG_DATA_HOME`, the sync unit now watches the user applications and flatpak folders there, so new apps get their glass without a manual sync.
- A damaged entry in the learned toolkit cache no longer makes `apply`, `detect` and the sync hook crash: the entry is dropped.
- **Herdr lost its glass when a mod switched its layout.** The skillshare mod installs and selects its own
  `herdr-skillshare` layout, and appglass kept that as an opt-out. The glass layout is now made from the layout
  Herdr runs when it has main's shape, and remove puts that layout back. A layout of another shape (win98) is
  still kept as an opt-out.
- **A WebKitGTK page still went bare on hover** (Kiri, WebKitGTK 2.54, NVIDIA). The 0.1.0 fix (damage
  tracking off) was not enough: Kiri asks WebKit to draw without compositing, and that path repaints only the
  hovered rects. The shim now asks for compositing always instead of never.
- **A WebKitGTK window flashed opaque on hover.** A full re-mark of the page read its own colour with the glass
  off for a moment, and the content fade then ran from opaque back to the glass. The fade is off during the read.
- **Two appglass runs could hold the lock at once.** A run that took the state folder out released its lock
  first, so a waiting run could lock the deleted `.lock` while a third run locked the new one. The folder now goes
  out under the lock, and a run that waited takes the live lock again.
- **A theme change with a broken settings.json reset your levels.** The matugen hook ran on the defaults when
  settings.json was invalid or unreadable. It dropped your levels and could bring back an app you switched off. A
  hook run now leaves every file as it is and warns.
- **Every command crashed on a malformed DMS colours file.** A `dms-colors.json` whose `colors` entry was not an
  object made `levels`, `status` and `apply` fail with a traceback. Such a file is now ignored.
- **Copies of your files were readable by other users.** The backups, ring copies and `.appglass-changed` copies
  were written at 0644 even when the original was private. They are now written 0600.
- **appglass restore checks the paths it puts back.** A ring entry that names a file outside the home folder and
  the XDG folders is now refused whole, before any file changes.
- **`appglass status` is faster on a cold cache.** It scanned every desktop file twice. It now scans them once.
- The sync path unit now watches the DMS window rules and colours under `$XDG_CONFIG_HOME` and `$XDG_CACHE_HOME` when you move those, so level and colour changes are followed there too (run `appglass hook install` again).
- A DMS colour change now flips the GTK theme even when the matugen hook already wrote the new GTK3 CSS, so open GTK3 apps pick up the new colours.
- **Jellyfin, LocalSend, Feishin and VSCodium did not start from a beta branch or on a non-x86_64 machine.** The
  wrappers pinned `--branch=stable --arch=x86_64`, the plain fallback too. They now run the installed branch and arch.
- **A `$` in the appglass repo path under HOME broke every wrapper, appglass-sync and appglass-vibrancy.** Only
  the `$HOME` prefix expands now.
- **Feishin's output filled the runtime dir (RAM) for the whole session.** It now goes through a fifo that keeps
  only the inspector url, like VSCodium.
- WebKitGTK apps: an element restyled on every frame (a spinner, a progress bar) is re-marked once per batch instead of once per change, which cuts layout work while it animates.
- **Lian Li could flicker or go black behind its glass.** Its window opens as `lianli-gui`, but the niri rules
  matched only the desktop file's id, so niri treated the window as opaque. The rules now match both ids.
- **`appglass remove` could wipe a Zed or VSCodium settings.json.** If the appglass end comment was deleted by
  hand, remove dropped every line after the begin comment. appglass now leaves such a file untouched and keeps
  the user's version aside when it restores the original.
- The sync unit now reloads Herdr's theme when its config is in a moved `XDG_CONFIG_HOME` or an absolute `HERDR_APP_HOME`. Before, it only checked `~/.config/herdr-app`.
- **A paused app could come back as waiting after engine.json was reset.** The plain/ marker kept the old
  "waiting" reason when the app was later paused, and a reset rebuilt the app from that stale text. Markers
  are now rewritten when the reason changes.
- **A hand-edited engine.json with the wrong shape crashed every command.** It is now reset like a corrupt
  file, and its bytes are kept in engine.json.bad.
- **An injected family switched on with its app key switched off showed glass in status but ran plain.** The
  launch gate now follows the same rule as status: the family's own switch wins.
- **One truncated Electron binary stopped the whole app scan.** A file that ended right after the Electron fuse marker made the scan crash. Its fuses are now reported as unknown, and the scan goes on.
- Fix a crash with a traceback when another appglass run (uninstall, remove) took the state dir out just before a run or a background launch-check opened its lock.
- GIMP: if a `gimp.css` file has an appglass begin line but no end line (for example, the end line was removed by hand), apply and remove now leave the file untouched and report a conflict. Before, they silently dropped every user rule after the begin line.

## [0.1.0] - 2026-11-19

The first release.

### Added

- **Glass level from DMS.** appGlass reads the opacity of the first DMS window rule with no match
  and blur on (Settings → Applications → Window rules), then DMS `foregroundLayerTransparency`, then 0.60.
  Content follows it. Bars stay at `max(content, 0.65)`. Menus, popovers and dialogs stay opaque.
  Text, icons and logos are never faded.
- **One niri rule file.** `~/.config/niri/appglass.kdl` sets `opacity 1.0` for each glass app.
  It also has the fallback, unfocused and games blocks.
  The glass apps whose window marks itself opaque while it paints with alpha (Feishin, VSCodium,
  Obsidian, the WebKitGTK apps) get `opacity 0.999`, so niri keeps drawing what is behind them
  (at 1.0 their background could go black or flicker). The WebKit shim also clears that region itself.
- **Native routes** (the app's own colour files):
  - terminals: Alacritty, kitty, foot, Ghostty, WezTerm, Konsole;
  - GTK4 and libadwaita apps through user CSS, with the GtkSourceView background cleared;
  - GTK3 apps through an appGlass GTK3 theme in their launcher;
  - Qt 6 Widgets apps (VLC, and the flatpak Kate and Konsole) through the appGlass Qt style plugin;
  - app configs for Kate, mpv, GIMP 3 and Zed;
  - Obsidian (CSS snippet), Herdr (theme), Dux Files and Dux Calendar (keys).
- **Forced and Mod routes:**
  - Discord through a Vencord theme;
  - Feishin and VSCodium through an Electron main-process hook;
  - Lian Li Linux through a WebKitGTK shim;
  - any other host GTK3 WebKitGTK 4.x app whose window is the web view (Kiri), found by its toolkit,
    through the same shim with page CSS and a script that reads the page's own colours;
  - Jellyfin Desktop through a Qt Quick shim;
  - LocalSend through a colour-key shim;
  - ArtCraft Launcher through an explicit Vulkan layer that keys opaque frames on the GPU.
- **Hidden check.** Forced and Mod routes go live only after a headless check passes
  for the app's current version (`appglass verify`). An update sends them back to the check.
  The check runs at your level (it copies the DMS glass rule and `foregroundLayerTransparency`)
  and in your colour scheme, and measures the app's own main window, never a helper dialog
  such as zenity, with no network (its own network namespace). A check that cannot judge is
  "unverifiable" and changes nothing: a pass or fail stored for that version is kept. A Native
  route is never paused by a failed check: it is shown in `appglass status`, the glass stays.
  An app with a window open on the desktop is not checked until it is closed.
- **Detection.** `appglass detect` finds the toolkit of each installed app.
  `appglass learn` records the toolkit of each open window.
  GTK3, GTK4 and Qt 6 apps that no family lists are routed by their toolkit.
- **Automatic routing.** Every app is on by default after install.
  New and updated apps are routed within seconds, and routes heal after app updates.
- **Hook.** A matugen template and user units re-apply on every DMS theme or level change.
  A no-change run exits in about 20 ms.
- **Unfocused fade.** Unfocused windows fade a little more (10 % by default, 180 ms, ease out).
  Only the background fades. It is built into the GTK4, GTK3 and Qt Widgets routes, Alacritty,
  Obsidian, Discord (Vencord), Feishin, Jellyfin and the WebKitGTK apps (Kiri; Lian Li has it
  built in but stays opaque unless you switch it on, then it stays glass);
  recorded in a session for GTK3, VLC, Feishin, Jellyfin and Kiri, unit-tested for the others.
  The other routes do not fade yet;
  **Dim apps that cannot fade** (off by default) gives them an instant niri rule that dims
  the whole window, text too.
- **DMS plugin "App Glass".** A settings page (Glass, Apps, Fade, Fallback, Advanced, About),
  a bar pill with the glass count, a global pause, and IPC calls.
  It survives DMS reloads.
- **Safety.** Every write is recorded in state.json with a backup.
  A ring keeps the last 5 applies. `appglass restore`, `appglass adopt --rescue` and
  `appglass doctor --fix` bring things back. No event removes files.
- **Commands.** `apply`, `remove`, `status`, `levels`, `detect`, `learn`, `get`, `set`, `hook`,
  `plugin`, `adopt`, `doctor`, `restore`, `verify` and `fail`.
- **Docs.** A user guide, the engine, the routes, the plugin pages, and an app table
  generated from `docs/apps.json`.

### Fixed

- **A WebKitGTK page went bare on hover** (Kiri, WebKitGTK 2.54, NVIDIA): WebKit's damage tracking
  repainted only the hovered rects of a frame into a buffer that does not keep the last one, and on
  the clear view the rest of the page vanished down to the blur. The shim turns WebKit's two damage
  features (`PropagateDamagingInformation`, `UseDamagingInformationForCompositing`) off on a glass
  view, so every frame is drawn whole.
- **False fails of the hidden check** on a desktop at level 0.80: the check ran at 0.60
  (the DMS level sources were not copied) and judged at 0.80, so every app failed and went plain.
  Also fixed: Nautilus' empty folder stacked a second fill (a status page in the window
  background is now clear), Dux Calendar's panes are judged at their own level (237 at 0.80),
  Obsidian opened its vault chooser (the check now copies the vault list), LocalSend, Nautilus
  and Dux Calendar opened in light mode (the hidden session now has your colour scheme), and
  Discord's check measured the bootstrap's zenity updater (Discord cannot be checked: unverifiable).
- **Lian Li's check is unverifiable, never a fail:** with its daemon hidden (as the check must)
  its "Waiting for daemon" dialog covers the page, so a shot measures the dialog's scrim. No plain
  marker is written; Lian Li stays opaque unless you switch it on, then it stays glass. A marker
  an older check left on Lian Li or Discord goes at the next apply or hook run.
- **The hidden check leaves no private dir behind** when the app left read-only dirs in it
  (Dux unpacks its QML read-only into the runtime dir).

[Unreleased]: https://github.com/lung595/appGlass/commits/master
[0.1.17]: https://github.com/lung595/appGlass/releases/tag/v0.1.17
[0.1.16]: https://github.com/lung595/appGlass/releases/tag/v0.1.16
[0.1.15]: https://github.com/lung595/appGlass/releases/tag/v0.1.15
[0.1.14]: https://github.com/lung595/appGlass/releases/tag/v0.1.14
[0.1.13]: https://github.com/lung595/appGlass/releases/tag/v0.1.13
[0.1.12]: https://github.com/lung595/appGlass/releases/tag/v0.1.12
[0.1.11]: https://github.com/lung595/appGlass/releases/tag/v0.1.11
[0.1.10]: https://github.com/lung595/appGlass/releases/tag/v0.1.10
[0.1.9]: https://github.com/lung595/appGlass/releases/tag/v0.1.9
[0.1.8]: https://github.com/lung595/appGlass/releases/tag/v0.1.8
[0.1.7]: https://github.com/lung595/appGlass/releases/tag/v0.1.7
[0.1.6]: https://github.com/lung595/appGlass/releases/tag/v0.1.6
[0.1.5]: https://github.com/lung595/appGlass/releases/tag/v0.1.5
[0.1.4]: https://github.com/lung595/appGlass/releases/tag/v0.1.4
[0.1.3]: https://github.com/lung595/appGlass/releases/tag/v0.1.3
[0.1.2]: https://github.com/lung595/appGlass/releases/tag/v0.1.2
[0.1.1]: https://github.com/lung595/appGlass/releases/tag/v0.1.1
[0.1.0]: https://github.com/lung595/appGlass/releases/tag/v0.1.0
