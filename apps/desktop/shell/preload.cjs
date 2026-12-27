"use strict";

const { contextBridge, ipcRenderer } = require("electron");

// Expose fixed UI operations only. No raw ipcRenderer, file or task access.
contextBridge.exposeInMainWorld("handrailWindow", {
  hide: () => ipcRenderer.send("capsule:hide"),
  yieldFocus: () => ipcRenderer.send("capsule:yield"),
  console: () => ipcRenderer.send("capsule:console"),
  resize: height => ipcRenderer.send("capsule:resize", height),
  notifyApproval: () => ipcRenderer.send("capsule:approval"),
  talkEnabled: process.argv.includes("--handrail-talk-enabled"),
  onTalk: callback => {
    const listener = (_event, down) => callback(down);
    ipcRenderer.on("capsule:talk", listener);
    return () => ipcRenderer.removeListener("capsule:talk", listener);
  },
  onSummon: callback => {
    const listener = () => callback();
    ipcRenderer.on("capsule:focus", listener);
    return () => ipcRenderer.removeListener("capsule:focus", listener);
  },
});
