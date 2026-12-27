export interface Attachment { name: string; text?: string; image?: string }
export interface Turn { role: "user" | "assistant"; content: string }

export function chatRequest(base: string, model: string, prompt: string, history: Turn[], file?: Attachment) {
  let url: URL;
  try { url = new URL(base.trim()); } catch { throw new Error("请输入有效的 HTTPS 服务地址。"); }
  if (url.protocol !== "https:" || url.username || url.password || url.search || url.hash ||
      !/^https:\/\/[a-zA-Z0-9.-]+(:\d+)?(\/[\w./-]*)?$/.test(base.trim()))
    throw new Error("仅允许无凭据、无查询参数的 HTTPS 地址。");
  if (!model.trim() || !prompt.trim()) throw new Error("请填写模型和问题。");
  const text = file?.text ? prompt + "\n\n以下为用户选择的附件内容：\n" + file.text : prompt;
  const content = file?.image
    ? [{ type: "text", text }, { type: "image_url", image_url: { url: file.image } }]
    : text;
  return {
    endpoint: base.trim().replace(/\/+$/, "") + "/chat/completions",
    body: JSON.stringify({ model: model.trim(), stream: false,
      messages: [...history.slice(-8), { role: "user", content }] }),
  };
}

export function readReply(payload: any): string {
  const content = payload?.choices?.[0]?.message?.content;
  if (typeof content !== "string" || !content.trim()) throw new Error("服务未返回文本回答，请检查模型能力。");
  return content.slice(0, 16000);
}
