const { getDefaultConfig } = require("expo/metro-config");
const path = require("node:path");
const config = getDefaultConfig(__dirname);
config.watchFolders = [...config.watchFolders, path.resolve(__dirname, "../../packages")];
// Keep Noble's browser mapping on its public Metro export.
config.resolver.resolveRequest = (context, moduleName, platform) => {
  if (moduleName === "@noble/hashes/crypto" || moduleName === "@noble/hashes/crypto.js") {
    return { type: "sourceFile", filePath: path.join(__dirname, "node_modules/@noble/hashes/crypto.js") };
  }
  return context.resolveRequest(context, moduleName, platform);
};
module.exports = config;
