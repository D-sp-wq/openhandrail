"use strict";

const { contextBridge, ipcRenderer } = require("electron");

// Only the trusted dashboard has workspace access. The remote browser
// window runs in its own session without any preload.
if (process.argv.includes("--handrail-dashboard")) {
  async function request(channel, ...args) {
    const reply = await ipcRenderer.invoke(channel, ...args);
    if (reply.error) throw new Error(reply.error);
    return reply.result;
  }
  contextBridge.exposeInMainWorld("handrailBrowser", {
    open: url => request("workspace:open", url),
    inspect: () => request("workspace:inspect"),
    act: action => request("workspace:act", action),
  });
  contextBridge.exposeInMainWorld("handrailOffice", {
    save: (kind, data) => request("workspace:save", kind, data),
  });
  if (process.platform === "win32") contextBridge.exposeInMainWorld("handrailLiveOffice", {
    inspect: app => request("office:inspect", app),
    apply: (revision, input) => request("office:apply", revision, input),
  });
} else contextBridge.exposeInMainWorld("handrailWindow", {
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
