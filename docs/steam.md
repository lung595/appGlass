# Steam

The Steam client stays opaque. `appglass status` shows it as `opaque` with the reason
"Steam client (CEF): no injection, it stays opaque".

## Why

- The client UI is CEF (`steamwebhelper`). Like Chrome, its web content paints an opaque page, and Valve's
  CEF flags give no window alpha on Linux.
- Injecting CSS or code into the client (a preload, the CEF remote debugging port) was dropped. Steam is a game
  launcher: its children are games, some with anti-cheat, so nothing is loaded into Steam or anything it starts.
- Steam's own GL composer option was measured: the main window and menus always use Steam's system composer
  ("transparent background not supported"), the window stays alpha 255 everywhere, so there is no route
  (details in [routes.md](routes.md#opaque)).
- A CSS route over the CEF debug port (the way Millennium and SFP inject) was measured too, on a throwaway
  copy of the client (its own `HOME`, no account, port 8080). It found no window alpha either, so no route was
  added: a debug port and an injector that leave the window opaque would only add risk.
  - A popup opened from the client's own JS with the `Composited` creation flag (256, the flag Steam's toasts
    and overlays use) goes to the GL composer: the log reads "CreateOutputWindow: Adding
    SDL_WINDOW_TRANSPARENT".
  - With the page made transparent (a `transparent` root, a `rgba(20,30,40,0.5)` body, CDP
    `Emulation.setDefaultBackgroundColorOverride` to alpha 0), the window shot was alpha 255 on every pixel.
    The fill read `rgb(5,8,10)`: the half-alpha colour blended twice over black.
  - That SDL window is an X11 window of depth 24 under Xwayland: no alpha channel to keep. SDL's
    `SDL_VIDEO_X11_WINDOW_VISUALID` (set to the 32-bit visual) never reaches `steamwebhelper`, as Steam
    starts it with its own environment. The client's main window is not `Composited` anyway (system composer).
  - What is left would be a GL preload inside `steamwebhelper` plus a patched window flag in Steam's JS.
    Steam rebuilds the helper's environment and its JS on updates, and a preload set on `steam` would reach
    games. That stays out, as above.

## What appglass does with Steam

- Detect marks the client `cef` and the class `game-launcher`. A game launcher may get a native route one
  day, but never an injected one (preload, inspector, colour key).
- Steam games (`steam://rungameid`, `steam_app_<id>` windows, anything under `steamapps/common/` or
  `compatdata/`) are the class `game`: excluded, no override written, blur off. Once seen as a game, an app
  stays a game.
- Self-heal follows the client's version through the mtime of `package/steam_client_*.manifest`, so a Steam
  update is noticed, but there is nothing to re-apply.
- `appglass verify` waits while a game runs: it never starts a hidden session during a game.
