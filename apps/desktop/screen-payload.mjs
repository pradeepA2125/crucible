// The screen helper in each desktop package, relative to dist/. Shared by package.mjs and its tests.

/** macOS only (screen-native/build.sh builds it); Windows and Linux have no helper. */
export function screenPayload(platform) {
  return platform.startsWith("darwin-") ? ["screen-native/crucible-screen"] : [];
}

/** What a release candidate still lacks: without the helper god mode would say screen control
 *  isn't installed. `has` answers whether a file exists. */
export function missingReleaseScreen(platform, has) {
  return screenPayload(platform).filter(path => !has(path));
}
