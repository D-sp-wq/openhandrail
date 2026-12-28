"""Continuous planning protocol and independent Windows UIA effect checks."""

import json
import unittest
from dataclasses import replace
from unittest.mock import patch

from handrail.domain import Observation, VisionFrame
from handrail.providers import ProviderError, build_provider, make_config, parse_plan, validate_plan
from handrail.vision_loop import effect_possible, verify_effect


APPEARS = {"kind": "appears", "role": "text", "name": "已保存"}
DISAPPEARS = {**APPEARS, "kind": "disappears"}
BUTTON = {"type": "click_element", "element_id": "uia-0"}
POINT = {"type": "click_at", "x": 0.4, "y": 0.5, "label": "下一页"}
SAVE = {"id": "uia-0", "role": "button", "name": "保存"}
STATUS = {"id": "uia-1", "role": "text", "name": "已保存"}


def plan(action=BUTTON, **kwargs):
    return {"summary": "保存", "steps": [{"title": "点击", "action": action}], **kwargs}


def observe(*elements, **state):
    return Observation(
        driver_id="windows-input", platform="windows", app="editor.exe",
        summary="编辑器", elements=elements,
        state={"window": {"hwnd": 5, "pid": 7, "runtime_id": "root"}, "truncated": False, **state},
    )


class VisualEffectTests(unittest.TestCase):
    def test_specific_visible_transition_in_both_directions(self):
        before, after = observe(SAVE), observe(SAVE, STATUS)
        self.assertTrue(effect_possible(APPEARS, before))
        self.assertFalse(effect_possible(APPEARS, after))
        self.assertTrue(verify_effect(APPEARS, before, after))
        self.assertTrue(verify_effect(DISAPPEARS, after, before))
        self.assertFalse(verify_effect(APPEARS, after, before))
        self.assertFalse(verify_effect(None, before, after))
        self.assertFalse(verify_effect({"kind": "success"}, before, after))
        hidden = observe(SAVE, dict(STATUS, offscreen=True))
        self.assertTrue(verify_effect(APPEARS, hidden, after))
        self.assertTrue(verify_effect(DISAPPEARS, after, hidden))

    def test_unrelated_or_ambiguous_changes_do_not_prove_the_effect(self):
        before, after = observe(SAVE), observe(SAVE, STATUS)
        for other in (
            observe(dict(SAVE, id="uia-55")),
            observe(SAVE, dict(STATUS, role="button")),
            observe(SAVE, dict(STATUS, name="尚未保存")),
            observe(SAVE, dict(STATUS, offscreen=True)),
            observe(SAVE, STATUS, dict(STATUS, id="uia-2")),
        ):
            with self.subTest(elements=other.elements):
                self.assertFalse(verify_effect(APPEARS, before, other))
                self.assertFalse(verify_effect(DISAPPEARS, other, before))
        self.assertFalse(verify_effect(APPEARS, after, after))
        self.assertFalse(verify_effect(DISAPPEARS, before, before))

    def test_invalid_observations_or_window_changes_never_prove_disappearance(self):
        before = observe(SAVE, STATUS)
        window = before.state["window"]
        for other in (
            observe(), observe(SAVE, truncated=True), observe(dict(SAVE, is_password=True)),
            replace(observe(SAVE), app="other.exe"), observe(SAVE, window={}),
            observe(SAVE, window=dict(window, pid=8)), observe(SAVE, window=dict(window, hwnd=6)),
            observe(SAVE, window=dict(window, runtime_id="new")),
            observe(SAVE, window=dict(window, minimized=True)),
        ):
            with self.subTest(observation=other):
                self.assertFalse(verify_effect(DISAPPEARS, before, other))
                self.assertFalse(verify_effect(APPEARS, other, before))


class ContinuousPlanTests(unittest.TestCase):
    def test_only_continuous_clicks_accept_a_strict_effect(self):
        for action in (BUTTON, POINT):
            raw = plan(action, expected_effect=APPEARS, replan=True)
            result = parse_plan(json.dumps(raw), continuous=True)
            self.assertEqual(result.to_dict(), raw)
            with self.assertRaises(ProviderError):
                validate_plan(raw)
            final = validate_plan(plan(action, replan=False), continuous=True)
            self.assertNotIn("expected_effect", final.to_dict())
            with self.assertRaises(ProviderError) as caught:
                validate_plan(plan(action, replan=True), continuous=True)
            self.assertEqual(caught.exception.code, "VISION_EFFECT_REQUIRED")

    def test_bad_conditions_and_incompatible_actions(self):
        for effect in (
            None, "success", {}, [], dict(APPEARS, kind="anything_changed"),
            dict(APPEARS, role="script"), dict(APPEARS, role=[]), dict(APPEARS, name=" "),
            dict(APPEARS, name="状态\n栏"), dict(APPEARS, name="x" * 121),
            dict(APPEARS, verified=True), {"role": "text", "name": "已保存"},
        ):
            with self.subTest(effect=effect), self.assertRaises(ProviderError):
                validate_plan(plan(expected_effect=effect), continuous=True)
        for raw in (
            plan({"type": "open_app", "app": "editor"}),
            plan({"type": "type_text", "element_id": "uia-2", "text": "a"}),
            {"steps": []}, {"steps": plan()["steps"] * 2},
        ):
            with self.subTest(raw=raw), self.assertRaises(ProviderError):
                validate_plan(dict(raw, expected_effect=APPEARS), continuous=True)

    def test_image_adapters_share_the_contract_only_in_continuous_act_mode(self):
        response = json.dumps(plan(expected_effect=APPEARS, replan=True))
        image = VisionFrame(data_b64="AA==")
        state = dict(capsule_mode="act", vision_apps=["editor", "notepad"], active_alias="editor",
                     progress=[], last_failure="ELEMENT_CHANGED", last_result=None,
                     supported_actions=["click_element", "open_app"], vision_round=2, remaining_frames=6)
        obs = replace(observe(SAVE), state=state, frames=(image,))
        for provider_id in ("openai", "openai-compatible", "anthropic", "gemini"):
            provider = build_provider(make_config(provider_id, model="test-model", api_key="test"))
            with self.subTest(provider=provider_id), patch.object(provider, "_complete", return_value=response) as call:
                result = provider.plan("保存后切换到记事本", obs)
                self.assertEqual(result.expected_effect, APPEARS)
                system, user, _ = call.call_args.args
                self.assertIn("state.vision_apps", system)
                self.assertIn("expected_effect", system)
                self.assertNotIn("never open an app", system)
                self.assertIn("ELEMENT_CHANGED", user)
                self.assertEqual(call.call_args.kwargs["frames"], (image,))
                for other in (replace(obs, state=dict(state, vision_apps=[])), replace(obs, frames=()),
                              replace(obs, state=dict(state, capsule_mode="guide"))):
                    with self.assertRaises(ProviderError):
                        provider.plan("保存", other)
                    self.assertNotIn("expected_effect", call.call_args.args[0])
