import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { api } from "../api";
import { systemFixture } from "../test/fixtures";
import { WatchCard } from "./WatchCard";

describe("WatchCard", () => {
  it("is off by default and explains 100ms adaptive sampling, notify-only", () => {
    render(<WatchCard initial={systemFixture.watch} />);
    expect(screen.getByText(/watch 未启动（默认关闭）/)).toBeInTheDocument();
    expect(screen.getByText(/100ms 一帧/)).toBeInTheDocument();
    expect(screen.getByText(/命中只通知、不执行任何动作/)).toBeInTheDocument();
    expect(screen.getByText(/--capture-app/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /启动 watch/ })).toBeDisabled();
  });

  it("starts with declared terms at 100ms/800ms and stops", async () => {
    const user = userEvent.setup();
    const running = {
      ...systemFixture.watch!,
      enabled: true,
      state: "watching" as const,
      source_available: true,
    };
    const start = vi.spyOn(api, "startWatch").mockResolvedValue(running);
    const stop = vi.spyOn(api, "stopWatch").mockResolvedValue({
      ...running, enabled: false, state: "finished" as const,
    });
    render(<WatchCard initial={{ ...systemFixture.watch!, source_available: true }} />);

    await user.type(screen.getByLabelText("成功词"), "构建成功");
    await user.type(screen.getByLabelText("失败词"), "构建失败");
    await user.click(screen.getByRole("button", { name: /启动 watch/ }));
    expect(start).toHaveBeenCalledWith({
      success_terms: ["构建成功"], failure_terms: ["构建失败"],
    });
    expect(await screen.findByText(/watch 运行中/)).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /停止 watch/ }));
    expect(stop).toHaveBeenCalled();
    expect(await screen.findByText(/watch 已停止/)).toBeInTheDocument();
    start.mockRestore();
    stop.mockRestore();
  });
});
