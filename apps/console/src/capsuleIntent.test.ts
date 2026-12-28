import { expect, it } from "vitest";
import { capsuleIntent } from "./capsuleIntent";

it.each([
  ["请帮我先打开画图，再打开记事本，写下“会议记录”", "打开画图然后打开记事本并输入“会议记录”"],
  ["请 帮 我 先 打开 画图 再 打开 记事本 并 输入 会议 记录", "打开画图然后打开记事本并输入“会议记录”"],
  ["帮我在当前记事本写下会议记录", "在当前记事本输入“会议记录”"],
  ["请在当前的记事本里写入：Project Alpha", "在当前记事本输入“Project Alpha”"],
  ["打开记事本，然后输入「Hello world」；接着打开画图再打开字符映射表。", "打开记事本并输入“Hello world”然后打开画图然后打开字符映射表"],
  ['麻烦你打开记事本，写下 "一  二  three"。', "打开记事本并输入“一  二  three”"],
  ["帮我打开字符映射表。", "打开字符映射表"],
])("converts %s into a constrained workflow", (raw, goal) => {
  expect(capsuleIntent(raw)).toEqual({ goal, guide: false });
  expect(capsuleIntent(goal)).toEqual({ goal, guide: false });
});

it.each([
  ["编辑区在哪里？", "高亮“编辑区”"],
  ["高亮坐标(0.5,0.5)", "高亮坐标(0.5,0.5)"],
  ["请问，编辑 区 在 哪儿", "高亮“编辑区”"],
  ["请指出“确定”", "高亮“确定”"],
  ["高亮“编辑区”", "高亮“编辑区”"],
  ["高亮「文件，打开」", "高亮「文件，打开」"],
  ["请帮我标出 Save As", "高亮“Save As”"],
  ["“编辑区”在哪？", "高亮“编辑区”"],
])("turns %s into a read-only location request", (raw, goal) => {
  expect(capsuleIntent(raw)).toEqual({ goal, guide: true });
});

it.each([
  ["请打开记事本写下今天开会，然后打开画图", "打开记事本并输入“今天开会，然后打开画图”"],
  ["打开记事本输入“然后打开画图”", "打开记事本并输入“然后打开画图”"],
  ["在当前记事本写下编辑区在哪里？", "在当前记事本输入“编辑区在哪里？”"],
])("keeps text in %s inside one literal value", (raw, goal) => {
  expect(capsuleIntent(raw)).toEqual({ goal, guide: false });
});

it.each([
  "打开记事本并向“编辑区”输入“草稿”", "打开notepad并输入“text”", "打开画图",
  "请打开浏览器", "请打开记事本然后删除文件", "请先打开画图再打开画图",
  "不要打开记事本", "帮我打开画图写下你好", "在记事本写下文本", "在当前记事本输入",
  "帮我在当前记事本写下“原文”然后打开画图", "请打开记事本写下“未闭合",
  "请打开记事本写下恶意”然后打开画图", '请打开记事本输入"文字」然后打开画图"',
  "请打开记事本写下第一行\n第二行", "请打开记事本写下“内容”然后执行任意代码",
  "请指出“确定”并点击", "请指出“”", "请指出" + "a".repeat(81), "请打开记事本输入" + "a".repeat(2000),
])("passes through existing commands or unsupported input unchanged: %s", raw => {
  expect(capsuleIntent(raw)).toEqual({ goal: raw, guide: false });
});
