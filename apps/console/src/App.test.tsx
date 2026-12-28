import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import App from "./App";
import { makeEvents, makeStep, makeTask, providersFixture, systemFixture } from "./test/fixtures";

function jsonResponse(data: unknown, status = 200): Promise<Response> {
  return Promise.resolve({
    ok: status >= 200 && status < 300,
    status,
    text: async () => JSON.stringify(data),
  } as Response);
}

describe("App integration", () => {
  it("refreshes the capsule model list when returning from desktop settings", async () => {
    const initial = window.location.href;
    window.history.replaceState(null, "", "/?overlay=1");
    vi.stubGlobal("handrailWindow", {
      onSummon: () => () => {}, resize: vi.fn(), onTalk: () => () => {}, talkEnabled: false,
    });
    vi.stubGlobal("ResizeObserver", class { observe() {} disconnect() {} });
    let configured = false;
    let holdNext = false;
    let release!: () => void;
    vi.stubGlobal("fetch", vi.fn((url: string) => {
      if (url === "/api/v1/system") return jsonResponse({
        ...systemFixture, capsule_vision: true, driver: { ...systemFixture.driver, real_input: true },
      });
      if (url === "/api/v1/providers") {
        const [local, model] = providersFixture;
        const response = jsonResponse({ providers: [local, {
          ...model, config: { ...model.config, configured, revision: Number(configured), model: "vision" },
        }] });
        if (holdNext) {
          holdNext = false;
          return new Promise<Response>(resolve => { release = () => resolve(response); });
        }
        return response;
      }
      return jsonResponse({ tasks: [] });
    }));
    const view = render(<App />);
    try {
      expect(await screen.findByRole("option", { name: /OpenAI/ })).toBeDisabled();
      holdNext = true;
      fireEvent.focus(window);
      configured = true;
      fireEvent.focus(window);
      await waitFor(() => expect(screen.getByRole("option", { name: /OpenAI/ })).toBeEnabled());
      await act(async () => release());
      expect(screen.getByRole("option", { name: /OpenAI/ })).toBeEnabled();
      expect(screen.getByLabelText("模型")).toHaveValue("demo");
    } finally {
      view.unmount();
      window.history.replaceState(null, "", initial);
      vi.unstubAllGlobals();
    }
  });

  it("creates a task, polls with an event cursor, and renders verified completion", async () => {
    const user = userEvent.setup();
    const queued = makeTask({
      goal: "在便签里写下：确认周四发布并保存草稿",
      status: "queued",
      version: 0,
      verification: "unverified",
      current_step: 0,
      total_steps: 0,
      plan: [],
      result_summary: "",
    });
    const completed = makeTask({
      goal: "在便签里写下：确认周四发布并保存草稿",
      status: "completed",
      version: 8,
      current_step: 2,
      total_steps: 2,
      result_summary: "在沙盒便签中写入内容并保存为草稿。",
      plan: [
        makeStep({ index: 0, title: "打开便签", action_summary: "打开 notes" }),
        makeStep({ index: 1, title: "填写便签内容", action_summary: "向 便签内容 输入「确认周四发布」" }),
      ],
    });
    const events = makeEvents(queued.id);
    let created = false;
    let taskGets = 0;
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = init?.method ?? "GET";
      if (url === "/api/v1/system") return jsonResponse(systemFixture);
      if (url === "/api/v1/providers") return jsonResponse({ providers: providersFixture });
      if (url === "/api/v1/tasks?limit=60") {
        return jsonResponse({ tasks: created ? [completed] : [] });
      }
      if (url === "/api/v1/tasks" && method === "POST") {
        created = true;
        return jsonResponse({ task: queued }, 201);
      }
      if (url === `/api/v1/tasks/${queued.id}`) {
        taskGets += 1;
        return jsonResponse({ task: taskGets >= 2 ? completed : queued });
      }
      if (url === `/api/v1/tasks/${queued.id}/events?after=0`) {
        return jsonResponse({ events, next_cursor: 3 });
      }
      if (url === `/api/v1/tasks/${queued.id}/events?after=3`) {
        return jsonResponse({ events: [], next_cursor: 3 });
      }
      throw new Error(`Unexpected request: ${method} ${url}`);
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<App />);
    expect(await screen.findByLabelText("任务目标", {}, { timeout: 2000 })).toBeInTheDocument();

    await user.type(screen.getByLabelText("任务目标"), "在便签里写下：确认周四发布并保存草稿");
    await user.click(screen.getByRole("button", { name: /开始任务/ }));

    expect(
      await screen.findByText("已执行，并通过环境状态验证", {}, { timeout: 3500 }),
    ).toBeInTheDocument();
    expect(screen.getByText("打开 notes")).toBeInTheDocument();
    expect(screen.getByText("向 便签内容 输入「确认周四发布」")).toBeInTheDocument();

    const postCall = fetchMock.mock.calls.find(
      ([url, init]) => String(url) === "/api/v1/tasks" && (init as RequestInit | undefined)?.method === "POST",
    );
    expect(postCall).toBeTruthy();
    expect(JSON.parse(String((postCall?.[1] as RequestInit).body))).toEqual({
      goal: "在便签里写下：确认周四发布并保存草稿",
      mode: "act",
      provider_id: "demo",
    });
    expect(taskGets).toBeGreaterThanOrEqual(2);
    vi.unstubAllGlobals();
  });
});
