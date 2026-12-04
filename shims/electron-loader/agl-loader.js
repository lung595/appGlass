// agl-loader.js: appGlass loader for an Electron app whose fuses refuse a hook from outside
// (no NODE_OPTIONS, no --inspect: Signal, Slack, Element). It is the main script of the
// app.asar that appglass packs into a user-owned copy of the app (the app's own app.asar is
// renamed _app.asar there, app.asar.unpacked _app.asar.unpacked; the installed app is never
// touched). An asar works under the OnlyLoadAppFromAsar fuse too. It installs agl-hook.js
// (packed next to it), then hands over to the app's own main script. A folder app (resources/app,
// no asar: VS Code, whose own scripts name files in that folder) keeps its folder: this file goes
// in it as agl-loader.cjs, its package.json's main, with the app's own main kept as aglMain.
'use strict';
const path = require('path');
const fs = require('fs');
const { app } = require('electron');

const own = path.extname(__filename) === '.cjs';
const real = own ? __dirname : path.join(process.resourcesPath, '_app.asar');
try { require(own ? './agl-hook.cjs' : './agl-hook.js'); } catch (e) { console.error('appglass: hook not installed:', e); }
const pkg = JSON.parse(fs.readFileSync(path.join(real, 'package.json'), 'utf8'));
// the app finds its own files from its app path (config, assets), as if it were loaded itself
if (!own) app.setAppPath(real);
const main = path.join(real, (own ? pkg.aglMain : pkg.main) || 'index.js');
if (require.main) {
  require.main.filename = main;
  require.main.paths = require('module')._nodeModulePaths(path.dirname(main));
}
if (pkg.type === 'module') import(require('url').pathToFileURL(main).href);
else require(main);
