"use strict";

// This fixed function runs in an isolated JS world, with no Electron APIs.
// A page never gets the dashboard bridge, and no model code is evaluated.
module.exports = function visit({ origin, revision, action }) {
  if (location.origin !== origin || !document.body) return { error: "stale" };
  let truncated = false;
  function clean(s, max) {
    const text = (s || "").replace(/[\u202a-\u202e\u2066-\u2069]/g, "")
      .replace(/https?:\/\/\S+/gi, url => url.split(/[?#]/)[0].replace(/^(https?:\/\/)[^/]*@/i, "$1"))
      .replace(/\s+/g, " ").trim();
    if (text.length <= max) return text;
    truncated = true;
    return text.slice(0, max).toWellFormed();
  }
  function visible(node) {
    return node && !node.closest("[hidden],[inert],[aria-hidden=true]") &&
      node.checkVisibility({ opacityProperty: true, visibilityProperty: true });
  }
  const controls = document.querySelectorAll("input,textarea,select,[contenteditable],[role=textbox]");
  if (controls.length > 500) return { error: "private" };
  const sensitive = /password|passcode|secret|pin\b|\botp\b|one.time|cc-|credit|card.number|cvv|cvc|account|token|verification|支付|密码|口令|验证码|密钥|信用卡|银行卡|身份证|账号|帐号|登录|手机号/i;
  const attributes = node => ["type", "name", "id", "aria-label", "placeholder", "autocomplete", "title"]
    .map(key => node.getAttribute(key) || "").join(" ");
  for (const node of controls) {
    if (node.matches("input[type=hidden]")) continue;
    if (node.matches("input[type=password],input[type=file]") ||
        visible(node) && (sensitive.test(attributes(node)) ||
          sensitive.test(node.labels?.[0]?.innerText || "") ||
          getComputedStyle(node).webkitTextSecurity !== "none")) return { error: "private" };
  }
  // Traverse text nodes only. innerText on a textarea or collapsed subtree
  // can expose its initial value, even when the control isn't on screen.
  function read(root, max) {
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    let output = "", count = 0, node;
    while ((node = walker.nextNode())) {
      if (output.length > max || ++count > 10000) { truncated = true; break; }
      const parent = node.parentElement;
      if (!parent || !node.data.trim() ||
          parent.closest("script,style,noscript,template,input,textarea,select,[contenteditable],[role=textbox]") ||
          !visible(parent)) continue;
      output += " " + clean(node.data, max);
    }
    return clean(output, max);
  }
  const rows = [];
  let remaining = 32000;
  for (const tr of document.querySelectorAll("table tr")) {
    if (!visible(tr)) continue;
    if (rows.length >= 100 || !remaining) { truncated = true; break; }
    if (tr.cells.length > 24) truncated = true;
    const cells = Array.from(tr.cells).slice(0, 24).map(cell => {
      const value = visible(cell) ? read(cell, Math.min(2000, remaining)) : "";
      remaining -= value.length;
      return value;
    });
    if (cells.some(Boolean)) rows.push(cells);
  }
  const targets = [];
  const elements = [];
  const signatures = [];
  const blocked = /delete|remove|drop|purchase|checkout|pay|order|buy|transfer|send|share|publish|submit|sign.?in|log.?in|confirm|save|register|unsubscribe|upload|download|打印|删除|清空|移除|付款|购买|转账|下单|订购|订阅|结算|发送|转发|分享|发布|提交|确认|保存|注册|授权|上传|下载|注销|退出/i;
  const browse = /^(?:next|previous|prev|back|more|show|view|open|details|search|find|filter|sort|expand|collapse|read|page|continue)\b|^(?:上[一]?页|下[一]?页|更多|查询|搜索|查找|筛选|排序|展开|收起|查看|打开|详情|阅读|显示|切换|返回|第\s*\d+\s*页)|^\d{1,4}$/i;
  for (const node of document.querySelectorAll("a[href],button,input,textarea")) {
    if (elements.length >= 80) { truncated = true; break; }
    if (!visible(node) || node.matches(":disabled,[readonly]") ||
        node.closest("[aria-disabled=true],[contenteditable]")) continue;
    const field = node.matches("input,textarea");
    const name = clean(field ? node.getAttribute("aria-label") || node.placeholder ||
      (node.labels?.[0] && read(node.labels[0], 120)) || node.name :
      read(node, 120) || node.getAttribute("aria-label") || node.title, 120);
    const meta = attributes(node);
    if (!name || blocked.test(name + " " + meta) || sensitive.test(name + " " + meta)) continue;
    let role;
    if (field) {
      if (node.tagName === "INPUT" && !["text", "search"].includes(node.type)) continue;
      if (node.value.length) continue; // Only empty fields. Never export a value.
      role = "textbox";
    } else if (node.tagName === "A") {
      let link, destination;
      try {
        link = new URL(node.href);
        destination = decodeURIComponent(link.pathname + link.search + link.hash);
      } catch { continue; }
      if (!["http:", "https:"].includes(link.protocol) || link.origin !== origin ||
          link.username || link.password || node.hasAttribute("download") ||
          (node.target && node.target !== "_self") || blocked.test(destination) || sensitive.test(destination)) continue;
      role = "link";
    } else {
      if ((node.form && node.type !== "button") || !browse.test(name)) continue;
      role = "button";
    }
    const rect = node.getBoundingClientRect();
    if (rect.width < 2 || rect.height < 2) continue;
    targets.push(node);
    elements.push({ id: "b" + targets.length, name, role });
    signatures.push([node.href, meta, rect.left, rect.top, rect.width, rect.height]);
  }
  const page = { revision, url: origin + location.pathname, title: clean(document.title, 120),
    text: read(document.body, 12000), rows, elements, truncated };
  // Raw links (including queries) stay confined to this isolated document.
  const signature = JSON.stringify([page, location.href, scrollX, scrollY, signatures]);
  if (!action) {
    Object.defineProperty(globalThis, "__handrailSnapshot", {
      value: { targets, signature }, configurable: true,
    });
    return page;
  }
  const previous = globalThis.__handrailSnapshot;
  delete globalThis.__handrailSnapshot;
  if (!previous || signature !== previous.signature) return { error: "stale" };
  if (action.type === "scroll") {
    const before = scrollY;
    scrollBy({ top: (action.direction === "down" ? 1 : -1) * innerHeight * 0.75, behavior: "instant" });
    return before === scrollY ? { error: "edge" } : { ok: true };
  }
  const index = elements.findIndex(item => item.id === action.id);
  const target = targets[index];
  if (!target || target !== previous.targets[index]) return { error: "stale" };
  const rect = target.getBoundingClientRect();
  const hit = document.elementFromPoint(rect.left + rect.width / 2, rect.top + rect.height / 2);
  if (!hit || !target.contains(hit)) return { error: "hidden" };
  if (action.type === "click" && elements[index].role !== "textbox") {
    target.click();
    return { ok: true };
  }
  if (action.type === "fill" && elements[index].role === "textbox" && !target.value &&
      (target.maxLength < 0 || target.maxLength >= action.text.length)) {
    target.value = action.text;
    target.dispatchEvent(new Event("input", { bubbles: true }));
    return target.value === action.text ? { ok: true } : { error: "uncertain" };
  }
  return { error: "stale" };
};
