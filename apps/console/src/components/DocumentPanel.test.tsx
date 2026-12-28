import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { DocumentPanel } from "./DocumentPanel";

afterEach(() => { vi.unstubAllGlobals(); });

const reply = (data: unknown) => ({ ok: true, text: async () => JSON.stringify(data) });
const draft = { title: "标题", text: "正文", rows: [["x"]] };
const plan = {
  diff: { cells_changed: 2, paragraphs_changed: 1, rows_added: 0, rows_removed: 0, title_changed: false,
    summary: "单元格变更 2 处，段落变更 1 处。" },
  job_id: "docjob_1", macro_free: true, approval_token: "tok",
};

function chooseFile(name: string, body: string) {
  const file = new File([body], name, { type: "text/csv" });
  fireEvent.change(screen.getByLabelText("选择待处理文档"), { target: { files: [file] } });
}

it("previews the diff and only saves a copy after explicit approval", async () => {
  const fetch = vi.fn().mockResolvedValueOnce(reply(plan))
    .mockResolvedValueOnce(reply({ output_path: "/tmp/out.edited.csv" }));
  vi.stubGlobal("fetch", fetch);
  render(<DocumentPanel draft={draft} />);
  fireEvent.click(screen.getByText(/本地文档处理/));
  chooseFile("a.csv", "a,b\n1,2");
  await screen.findByText(/单元格变更 2 处/);
  expect(fetch.mock.calls[0][0]).toBe("/api/v1/documents/plan");
  const planBody = JSON.parse(fetch.mock.calls[0][1].body);
  expect(planBody.filename).toBe("a.csv");
  expect(planBody.edits).toEqual(draft);
  expect(fetch).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByRole("button", { name: "批准另存副本" }));
  await screen.findByText(/已另存副本/);
  expect(JSON.parse(fetch.mock.calls[1][1].body)).toMatchObject({
    job_id: "docjob_1", approved: true, approval: "tok",
  });
});

it("reports a rejection and never offers save when analysis fails", async () => {
  const fetch = vi.fn().mockResolvedValueOnce({
    ok: false, status: 422,
    text: async () => JSON.stringify({ error: { code: "DOC_MACRO_REJECTED", message: "含宏已拒绝。", details: {} } }),
  });
  vi.stubGlobal("fetch", fetch);
  render(<DocumentPanel draft={draft} />);
  fireEvent.click(screen.getByText(/本地文档处理/));
  chooseFile("m.xlsm", "macro");
  await screen.findByText("含宏已拒绝。");
  expect(screen.queryByRole("button", { name: "批准另存副本" })).toBeNull();
  expect(fetch).toHaveBeenCalledTimes(1);
});