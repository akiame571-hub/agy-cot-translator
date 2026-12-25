"""Context-local term hints and model-card prompts for the two teachers."""

from __future__ import annotations

import re

from .protect import PLACEHOLDER_RE

TERMS = {
    "state": "状态",
    "norm": "范数",
    "tunneling": "穿模",
    "collider": "碰撞体",
    "fallback": "回退",
    "listener": "监听器",
    "heuristic": "启发式",
    "solver": "求解器",
    "buffer": "缓冲区",
    "toggle": "切换",
    "metric": "指标",
    "capitalization": "大小写",
    "pinyin": "拼音",
    "placeholder": "占位符",
    "validation": "验证",
    "rendering": "渲染",
    "thread": "线程",
    "latency": "延迟",
    "throughput": "吞吐量",
    "tokenizer": "分词器",
    "inference": "推理",
    "animation": "动画",
    "logic": "逻辑",
    "memory": "内存",
    "default": "默认",
}
_TERM_RE = re.compile(r"\b(" + "|".join(TERMS) + r")s?\b", re.I)


def match_terms(source: str, *, replay: bool = False) -> dict[str, str]:
    if replay:
        return {}
    found = {}
    for match in _TERM_RE.finditer(source):
        found[match[0]] = TERMS[match[1].lower()]
    return found


def messages(source: str, teacher: str, *, replay: bool = False, retry: bool = False) -> list[dict]:
    """Use the Hy-MT3 model card's Chinese Terminology and Delimiters formats."""
    terms = match_terms(source, replay=replay)
    tags = PLACEHOLDER_RE.findall(source)
    if teacher == "hy-mt3":
        lines = []
        if terms:
            lines.append("参考下面的翻译：")
            lines.extend(f"{en} 翻译成 {zh}" for en, zh in terms.items())
        if tags:
            lines.extend(
                [
                    "请将以下文本准确翻译为简体中文。",
                    "你必须在译文中保留等量的分隔符，绝对不可遗漏、转义或翻译该符号，并注意分隔符的位置。",
                    "分隔符：" + "、".join(tags),
                    "只需要输出翻译后的结果，不要额外解释：",
                ]
            )
        else:
            lines.append("将以下文本翻译为简体中文，注意只需要输出翻译后的结果，不要额外解释：")
        if retry:
            lines.insert(0, "请完整翻译原文，逐一核对分隔符，避免重复。")
        return [{"role": "user", "content": "\n".join(lines) + "\n\n" + source}]
    if teacher != "qwen2.5":
        raise ValueError("unknown teacher")
    system = "Translate English into Simplified Chinese. Return only the translation. Preserve each [Tn] tag exactly."
    if terms:
        system += "\nTerminology: " + ", ".join(f"{k} → {v}" for k, v in terms.items())
    if retry:
        system += "\nTranslate all prose once and check each tag before responding."
    return [{"role": "system", "content": system}, {"role": "user", "content": source}]
