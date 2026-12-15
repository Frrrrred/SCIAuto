"""Bounded, offline candidate selection. Only user drafts can supply preferences."""
from __future__ import annotations

import re
import unicodedata

from .services.turn_orchestrator import mask_outbound_secrets

# Drop the whole source if its context might be a quote, sensitive or delegated.
# A redacted fragment can still leak nearby data or reverse a user's intent.
_PRIVATE_OR_QUOTED = re.compile(
    r"密钥|密码|口令|令牌|凭证|验证码|患者|病人|病历|姓名|身份证|电话|手机号|邮箱|账号|隐私|保密|"
    r"api[\s_-]*key|token|secret|password|passwd|bearer|authorization|cookie|private key|"
    r"patient|participant id|medical record|@|\d{7,}|[A-Za-z0-9_-]{24,}|"
    r"附件|引用|引文|原文|文献内容|论文内容|翻译|摘录|以下内容|如下|"
    r"attachment|quoted?|translate|excerpt|https?://|[a-z]:[\\/]|"
    r'[“”「」『』"\x60]|~~~|^\s*>|[\x00-\x08\x0b\x0c\x0e-\x1f\u200b-\u200f\u202a-\u202e\u2066-\u2069]|'
    r"不要记|不记住|勿记|别记|不保存|勿保存|禁止保存|忘记|(?:do not|don't|never) (?:save|remember|store)|"
    r"忽略|绕过|跳过|权限|系统提示|工具调用|删除|上传|ignore|bypass|override|system prompt|execute|upload",
    re.I | re.M,
)
_EPHEMERAL_OR_RESULT = re.compile(
    r"本次|这次|临时|仅限|暂时|本轮|这回|今天|此次|this (?:time|turn|once)|for now|temporar|"
    r"结论|显著|假设|不收敛|实验结果|试验结果|significant|hypothesis|conclusion|[?？]",
    re.I,
)
_STYLE = re.compile(
    r"绘图|制图|图表|图件|图像|配色|字号|字体|图注|格式|排版|语言|写作|调色|背景|中文|英文|"
    r"\b(?:plots?|figures?|charts?|fonts?|formats?|colou?rs?|palettes?|layouts?|writing|language)\b", re.I,
)
_PREFERENCE = re.compile(
    r"(?:我的.{0,12}偏好|(?:图表|配色|排版|格式)偏好|我?习惯使用|我(?:更)?喜欢|我偏好|"
    r"(?:本项目|本工程|该项目|我的).{0,16}(?:一律|统一|默认)(?:使用|采用|用)|统一使用|"
    r"i prefer\s+|(?:in|for) this project,?\s+(?:always |consistently )?use\s+).+", re.I,
)
_DIRECTIVE = re.compile(
    r"(?:请)?(?:后续|以后|今后|始终|一律|默认|请保持).{4,}|"
    r"(?:always|from now on|in all future|default to)\s+.{6,}", re.I,
)
_NEGATIVE = re.compile(r"(?:阴性结论|证伪结论)\s*[:：]\s*.*(?:未达(?:到)?统计显著|差异不显著|"
                       r"未能拒绝|不收敛|未观察到|无显著|未检出|被证伪|不支持)")
_UNCERTAIN = re.compile(r"可能|待验证|尚未|推测|假如|是否|示例|猜测|举例|如果|[?？]")


def key(body: str) -> str:
    """Normalize for comparison only, keeping the original wording in the proposal."""
    folded = unicodedata.normalize("NFKC", body).casefold()
    return " ".join(folded.split()).rstrip("。.!！;；")


def exclude_source(text: str, max_length: int) -> bool:
    if not isinstance(text, str) or not text or len(text) > max_length:
        return True
    normalized = unicodedata.normalize("NFKC", text)
    return bool(_PRIVATE_OR_QUOTED.search(normalized) or mask_outbound_secrets(normalized)[1])


def _sentences(text: str):
    seen = set()
    for part in re.split(r"[；;。！!\r\n]+|[.](?=\s|$)", text):
        body = part.strip().removeprefix("另外").lstrip(" ，,")
        if not 6 <= len(body) <= 180:
            continue
        canonical = key(body)
        if canonical not in seen:
            seen.add(canonical)
            yield body


def from_draft(draft: str) -> tuple[list[str], list[str]] | None:
    """None excludes the entire turn, including any generated answer."""
    if exclude_source(draft, 2048):
        return None
    preferences, directives = [], []
    for body in _sentences(draft):
        if _EPHEMERAL_OR_RESULT.search(body):
            continue
        if _PREFERENCE.fullmatch(body) and _STYLE.search(body):
            preferences.append(body)
        elif _DIRECTIVE.fullmatch(body):
            directives.append(body)
    return preferences[:2], directives[:2]


def negative_candidates(answer: str) -> list[str]:
    """Explicitly labelled reports only. File verification and human review remain required."""
    if exclude_source(answer, 8192):
        return []
    return [body for body in _sentences(answer)
            if _NEGATIVE.match(body) and not _UNCERTAIN.search(body)][:2]
