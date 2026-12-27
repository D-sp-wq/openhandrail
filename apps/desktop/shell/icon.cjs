// Rasterize the console's existing brand mark for the native window and tray.
const fs = require("node:fs");
const sharp = require("sharp");
fs.mkdirSync("assets", { recursive: true });
sharp("../../console/public/favicon.svg", { density: 2048 })
  .resize(1024, 1024).png().toFile("assets/icon.png").catch(error => {
    console.error(error.message);
    process.exitCode = 1;
  });
