import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { providersFixture } from "../test/fixtures";
import { Workbench } from "./Workbench";

afterEach(() => { vi.unstubAllGlobals(); });

const button = (name: string) => screen.getByRole("button", { name });
const model = providersFixture[1];
const view = (revision = 1) => <Workbench active onSettings={vi.fn()} providers={[
  { ...model, config: { ...model.config, configured: true, revision, model: "chat" } },
]} />;
const reply = (data: unknown) => ({ ok: true, text: async () => JSON.stringify(data) });
const report = { kind: "document", title: "进度", text: "已完成", rows: [["事项"], ["交付"]] };

function review() {
  fireEvent.change(screen.getByLabelText("让模型处理"), { target: { value: "整理" } });
  fireEvent.click(button("核对发送内容"));
}

it("reviews before sending and only exports the edited draft on demand", async () => {
  const fetch = vi.fn().mockResolvedValueOnce(reply(report)).mockResolvedValueOnce(reply({ data: "UEs=" }));
  const save = vi.fn().mockResolvedValue(true);
  vi.stubGlobal("fetch", fetch);
  vi.stubGlobal("handrailOffice", { save });
  render(view());
  fireEvent.change(screen.getByLabelText("文档正文"), { target: { value: "原文" } });
  review();
  expect(fetch).not.toHaveBeenCalled();
  fireEvent.click(button("仅本次允许发送"));
  await screen.findByDisplayValue("已完成");
  expect(JSON.parse(fetch.mock.calls[0][1].body)).toEqual({
    provider_id: model.id, revision: 1, goal: "整理", confirm: true, source: { title: "", text: "原文", rows: [] },
  });
  expect(save).not.toHaveBeenCalled();
  fireEvent.change(screen.getByLabelText("第 2 行第 1 列"), { target: { value: "交付完成" } });
  fireEvent.click(button("导出 Excel"));
  await screen.findByText("已另存新文件。");
  expect(JSON.parse(fetch.mock.calls[1][1].body).rows[1]).toEqual(["交付完成"]);
  expect(save).toHaveBeenCalledWith("xlsx", "UEs=");
  fireEvent.click(button("还原上一份"));
  expect(screen.getByLabelText("文档正文")).toHaveValue("原文");
});

it("drops approval and ignores a late model response when settings change", async () => {
  let finish!: (value: unknown) => void;
  const fetch = vi.fn(() => new Promise(resolve => { finish = resolve; }));
  vi.stubGlobal("fetch", fetch);
  const { rerender } = render(view());
  review();
  rerender(view(2));
  expect(screen.queryByText("仅本次允许发送")).toBeNull();
  fireEvent.click(button("核对发送内容"));
  fireEvent.click(button("仅本次允许发送"));
  rerender(view(3));
  await act(async () => finish(reply(report)));
  expect(screen.getByLabelText("文档正文")).toHaveValue("");
  expect(fetch).toHaveBeenCalledOnce();
});

it("requires a separate action and passes the original page revision to the desktop", async () => {
  const page = { title: "网页", text: "列表", rows: [], revision: "rev", url: "https://example.org/",
    elements: [{ name: "详情", role: "button", id: "e1" }] };
  const perform = vi.fn().mockResolvedValue({ ...page, revision: "next", text: "新页面" });
  vi.stubGlobal("handrailBrowser", { open: async () => page, act: perform });
  const fetch = vi.fn().mockResolvedValue(reply({ kind: "click", id: "e1" }));
  vi.stubGlobal("fetch", fetch);
  render(view());
  fireEvent.change(screen.getByLabelText("网页地址"), { target: { value: page.url } });
  fireEvent.click(button("打开独立网页"));
  await screen.findByDisplayValue("列表");
  fireEvent.click(screen.getByRole("checkbox"));
  review();
  fireEvent.click(button("仅本次允许发送"));
  await screen.findByText("前往网页核对");
  expect(perform).not.toHaveBeenCalled();
  expect(fetch.mock.calls[0][1].body).not.toContain(page.url);
  fireEvent.click(button("前往网页核对"));
  await waitFor(() => expect(screen.getByLabelText("文档正文")).toHaveValue("新页面"));
  expect(perform).toHaveBeenCalledWith({ type: "click", id: "e1", revision: "rev" });
  expect(fetch).toHaveBeenCalledOnce();
});
