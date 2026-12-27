import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { api } from "../api";
import { systemFixture } from "../test/fixtures";
import { PrivacyMaskCard } from "./PrivacyMaskCard";

describe("PrivacyMaskCard", () => {
  it("shows suggestions as not yet effective and applies only on confirm", async () => {
    const user = userEvent.setup();
    const applied = {
      ...systemFixture.privacy_mask!,
      source: "console",
      rules: [{ pattern: "*bank*", mode: "deny" as const }],
      rule_count: 1,
      suggestions: systemFixture.privacy_mask!.suggestions.map((item) => ({ ...item, applied: true })),
    };
    const spy = vi.spyOn(api, "updatePrivacyMask").mockResolvedValue(applied);
    render(<PrivacyMaskCard initial={systemFixture.privacy_mask} />);

    expect(screen.getByText(/建议清单（银行\/密码管理器，默认不生效）/)).toBeInTheDocument();
    expect(screen.getByText(/尚未配置规则/)).toBeInTheDocument();
    expect(spy).not.toHaveBeenCalled();

    await user.click(screen.getByRole("button", { name: /确认应用建议清单/ }));
    expect(spy).toHaveBeenCalledWith({ apply_suggestions: true });
    expect(await screen.findByText(/已应用建议清单/)).toBeInTheDocument();
    expect(screen.getByText("*bank*")).toBeInTheDocument();
    spy.mockRestore();
  });

  it("adds a custom rule through the API", async () => {
    const user = userEvent.setup();
    const spy = vi.spyOn(api, "updatePrivacyMask").mockResolvedValue({
      ...systemFixture.privacy_mask!,
      rules: [{ pattern: "mail*.exe", mode: "mask_all" as const }],
      rule_count: 1,
    });
    render(<PrivacyMaskCard initial={systemFixture.privacy_mask} />);
    await user.type(screen.getByLabelText("应用名模式"), "mail*.exe");
    await user.selectOptions(screen.getByLabelText("遮罩模式"), "mask_all");
    await user.click(screen.getByRole("button", { name: /添加规则/ }));
    expect(spy).toHaveBeenCalledWith({
      rules: [{ pattern: "mail*.exe", mode: "mask_all" }],
    });
    spy.mockRestore();
  });
});
