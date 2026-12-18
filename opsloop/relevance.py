"""Lightweight AI relevance check used before collecting or analyzing mixed feeds."""
import re


AI = re.compile(
    r"(?<![a-z])(?:AI|AGI|LLMs?|ChatGPT|GPT(?:[ .‑-]?\d|\b)|OpenAI|Claude|Gemini|DeepSeek|Qwen|Copilot|Grok|xAI|"
    r"Midjourney|Perplexity|Sora|AlphaFold|Hugging\s?Face)(?![a-z0-9])|"
    r"artificial intelligence|language models?|machine learning|deep learning|AI[ -]?agents?|"
    r"人工智能|生成式|大模型|语言模型|多模态|智算|智能体|机器学习|深度学习|具身智能|文生[图视频]|"
    r"通义千问|文心一言|元宝|豆包|智谱|鸿蒙小艺|苹果智能|Apple\s*(?:Intelligence|智能)", re.I)


def is_ai(entry, profile):
    return bool(profile.get("dedicated_ai") or AI.search(entry["title"] + " " + entry["summary"]))
