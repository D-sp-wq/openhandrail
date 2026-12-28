// Only rewrite complete, recognized requests. The service still checks the
// workflow, authorized apps, target window and each individual approval.
const quote = /^(?:“([^”」]+)”|「([^”」]+)」|"([^"”」]+)")/u;
const write = /^[ ，,]*(?:并且|并|然后|再|接着)? *(?:输入|写下|写入|键入) *[：:]? */u;

function readValue(raw: string) {
  const match = quote.exec(raw);
  if (match) {
    const text = match[1] ?? match[2] ?? match[3];
    if (!text.trim()) return null;
    return { text, rest: raw.slice(match[0].length).trim() };
  }
  // Unquoted dictation owns the entire remainder, including any occurrences
  // of “然后打开…”. Never insert a closing delimiter into a generated value.
  if (!raw.trim() || /[“”「」"]/.test(raw)) return null;
  return { text: raw, rest: "" };
}

export function capsuleIntent(raw: string): { goal: string; guide: boolean } {
  const original = { goal: raw.trim(), guide: false };
  if (/[\r\n\t]/.test(original.goal) || original.goal.length > 2000) return original;
  if (/^高亮坐标[（(]/.test(original.goal)) return { ...original, guide: true };
  if (/^高亮(?:“[^”」]{1,80}”|「[^”」]{1,80}」)$/u.test(original.goal)) {
    return { goal: original.goal, guide: true };
  }
  // Offline ASR may put spaces between Han words. Preserve quoted text and
  // spaces in Latin names such as "Save As".
  let rest = original.goal
    .replace(/“[^”]*”|「[^」]*」|"[^"]*"|(?<=\p{Script=Han}) +(?=\p{Script=Han})/gu,
      part => part.startsWith(" ") ? "" : part)
    .replace(/^(?:请问|请你|请|麻烦你|麻烦)?(?:帮我)?[ ，,]*/u, "");

  if (!/^(?:先)?(?:打开|在当前)/.test(rest)) {
    const name = /^(?:高亮|指出|标出|找到|找一下) *(.+?) *[。？?]?$/u.exec(rest)?.[1]
      ?? /^(.+?) *在(?:哪里|哪儿|哪) *[。？?]?$/u.exec(rest)?.[1];
    const target = name && readValue(name);
    if (!target || target.rest || target.text.length > 80 || /[，,；;]/.test(target.text)) return original;
    return { goal: `高亮“${target.text}”`, guide: true };
  }

  const current = /^在当前(?:的)?记事本(?:里|中)?/.exec(rest);
  if (current) {
    const action = write.exec(rest.slice(current[0].length));
    if (!action) return original;
    const value = readValue(rest.slice(current[0].length + action[0].length));
    if (!value || (value.rest && value.rest !== "。")) return original;
    return { goal: `在当前记事本输入“${value.text}”`, guide: false };
  }

  rest = rest.replace(/^先/, "");
  const steps: string[] = [];
  while (steps.length < 3) {
    const launch = /^打开(记事本|画图|字符映射表)/.exec(rest);
    if (!launch || steps.some(step => step.startsWith(launch[0]))) return original;
    rest = rest.slice(launch[0].length).trim();
    let step = launch[0];
    const action = write.exec(rest);
    if (action) {
      if (launch[1] !== "记事本") return original;
      const value = readValue(rest.slice(action[0].length));
      if (!value) return original;
      step += `并输入“${value.text}”`;
      rest = value.rest;
    }
    steps.push(step);
    if (!rest || rest === "。") return { goal: steps.join("然后"), guide: false };
    const next = /^[，,；;]? *(?:然后|再|接着) */.exec(rest);
    if (!next) return original;
    rest = rest.slice(next[0].length);
  }
  return original;
}
