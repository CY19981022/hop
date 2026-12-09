"""Latest direction-changing user instruction. OWNER: module E.

Users change course mid-session ("pause, don't edit any files", "do X instead"). Those turns are
in ``user_messages``, but a reader who starts at ``## Next steps`` would still follow the older
plan. This module finds the **most recent** user turn that changes direction so the pack can lead
with it and mark the plans it overrides.

Heuristics (deterministic, EN + ZH, user turns only, prose only - fenced code and pasted logs are
ignored, and a sentence has to be short, because an instruction is not a paragraph):

* ``pause``    - pause / stop working / don't edit any files / read-only / 暂停 / 先别改 / 不要修改文件
* ``redirect`` - instead / never mind / change of plan / 改做 / 换个思路 / 算了
* ``resume``   - go ahead / resume / you can edit again / 继续实现 / 恢复; it *lifts* an earlier
  pause, so when the newest direction-changing turn is a resume there is nothing to lead with.

A bare "stop the server" or "不要改变接口" is deliberately **not** a direction change: "stop" must be
followed by a work-related word or end the sentence, and "don't change/edit ..." needs a file/code
object ("any files", "the code", "yet"). The first user turn is the task itself, never an override.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from hop.model import UserTurn
from hop.pack.facts import _NOISE_USER, _sentences

MAX_SENTENCE_CHARS = 240
SUPERSEDED = "[superseded by the latest instruction] "

_EDIT_VERBS = (
    r"edit(?:s|ing)?|modify(?:ing)?|chang(?:e|es|ing)|touch(?:ing)?|writ(?:e|ing)|commit(?:ting)?|"
    r"push(?:ing)?|implement(?:ing)?|creat(?:e|ing)|delet(?:e|ing)|refactor(?:ing)?|cod(?:e|ing)"
)
_EDIT_OBJECT = (
    r"(?:any\s+|more\s+|the\s+)?(?:files?|code|anything|yet|more|for\s+now|at\s+all|"
    r"repo(?:sitory)?|implementation)"
)
_WORK_WORDS = (
    r"now|here|there|working|implementing|coding|editing|changing|modifying|making|writing|"
    r"everything|what\s+you|for\s+now|touching|committing|pushing|refactoring|doing|"
    r"(?:the|this)\s+(?:implementation|work|changes|edits|coding|editing|task)|and\b|right\s+there"
)

_PAUSE = re.compile(
    rf"""(?ix)
    \bpause\b(?!\s*\()
    | \bhold\s+off\b
    | \b(?:don'?t|do\s+not)\s+(?:resume|continue|proceed)\b
    | \bstop\b(?=\s*(?:$|[.!?,;:]|(?:{_WORK_WORDS})))
    | \b(?:don'?t|do\s+not|never|no\s+more)\s+(?:{_EDIT_VERBS})\s+{_EDIT_OBJECT}\b
    | \b(?:don'?t|do\s+not|never)\s+(?:{_EDIT_VERBS})\s*(?:$|[.!?,;:])
    | \b(?:stay|keep|be|remain|go)\s+read[- ]only\b | \bread[- ]only\s+(?:please|for\s+now|until)\b
    | \bno\s+(?:more\s+)?(?:file\s+|code\s+)?(?:edits|changes)\b
    | \bwithout\s+(?:editing|changing|modifying|touching)\s+(?:any\s+)?(?:files?|code|anything)\b
    | \bjust\s+(?:read|look|analy[sz]e|discuss|explain|review)\b
    | 暂停(?!服务|容器|进程|播放|定时)
    | (?:停止|停下|先停)(?:一下|吧|了)?(?:(?:实现|修改|开发|编码|工作|改动|编辑|写代码|提交|继续|所有|手头|当前|现在)|(?=[\s，,。.！!？?；;]|$))
    | (?:先别|先不要|先不用|不要再|别再|不要|别)(?:去)?(?:修改|改动|编辑|写入|提交|实现|继续|动手|开发)
    | (?:先别|先不要|不要|别)(?:再)?(?:改|动|写|碰)(?:文件|代码|任何|了|这|[\s。，,！!？?]|$)
    | 不用(?:再)?(?:改|修改)
    | 只(?:读|看|分析|讨论)(?:，)?不(?:改|写)
    | 不要动(?:代码|文件)
    """
)
_REDIRECT = re.compile(
    r"""(?ix)
    (?:^|[.!?;]\s*|,\s*)instead\b
    | \b(?:do|work\s+on|focus\s+on|handle|implement|try|use)\b[^.!?]{0,80}\binstead\s*[.!?]?\s*$
    | \bnever\s*mind\b | \bforget\s+(?:that|it|about\s+(?:that|it|this))\b | \bscrap\s+that\b
    | \bchange\s+of\s+plans?\b | \bnew\s+plan\b
    | \bactually,?\s+(?:let'?s|can\s+you|please|i\s+(?:want|need)|do|switch|focus)\b
    | 改做|改成做|改为(?:做|去)|换成|换个(?:思路|方案|方向|做法)|先(?:做|处理|看看?|讨论|分析|研究|不做)|算了|不做了|别做了
    | 取消(?:这个|该)?(?:任务|修改|实现)|转而|变更方案
    """
)
_RESUME_EDIT = (
    rf"(?:{_EDIT_VERBS})(?:\s+(?:the\s+|these\s+|those\s+)?"
    r"(?:files?|code|changes|implementation|patch|tests?))?"
)
_RESUME_WORK = (
    r"(?:go\s+ahead|carry\s+on|resume|proceed|continue)"
    r"(?:\s+(?:with\s+)?(?:the\s+)?(?:implementation|work|coding|editing|changes)"
    rf"|\s+(?:and\s+)?{_RESUME_EDIT})?"
)
_RESUME_ZH = (
    r"(?:(?:恢复|继续)(?:实现|做|修改|改|执行|开发|干|任务|工作)?(?:吧|下去|了)?"
    r"|可以(?:改|修改|开始|继续|动手)了?|开始(?:实现|修改|吧))"
)
# An affirmative to resume coding must match the entire sentence. A request to continue a review
# or an instruction that takes effect later leaves the current pause in force.
_RESUME = re.compile(
    rf"""(?ix)
    ^(?:(?:ok(?:ay)?|sure|yes)[,，]\s*)?(?:please\s+|(?:can|could|would|will)\s+you\s+)?
    (?:{_RESUME_WORK}|you\s+(?:can|may)\s+(?:now\s+)?(?:{_RESUME_WORK}|{_RESUME_EDIT}))
    (?:\s+(?:now|again|please))*\s*[.!?]?$
    | ^(?:好(?:的)?[,，]\s*)?(?:请|现在|那就)?\s*{_RESUME_ZH}
      (?:[,，]\s*{_RESUME_ZH})*\s*[.!。！]?$
    """
)

_POLITE_REQUEST = re.compile(
    r"(?i)^(?:please\b|(?:can|could|would|will)\s+you\b)|^(?:请|能不能|可以不|麻烦)"
)
_CONFLICT = re.compile(
    r"""(?ix)\b(?:edit|modify|change|implement|fix|write|add|refactor|rewrite|commit|push|create|
        delete|rename|update|patch|resolve|apply|finish|complete|continue|merge|make)\b
        |修改|改动|实现|提交|编写|修复|添加|重构|更新|删除|创建|继续|完成|解决|合并|改"""
)


def classify(text: str) -> str | None:
    """``"pause"`` | ``"redirect"`` | ``"resume"`` | ``None`` for one user message."""
    kinds: set[str] = set()
    for s in _sentences(text):
        if len(s) > MAX_SENTENCE_CHARS or (
            s.endswith(("?", "？")) and not _POLITE_REQUEST.match(s)
        ):
            continue  # too long to be an instruction / a question ("why does it pause?")
        if _PAUSE.search(s):
            kinds.add("pause")
        elif _REDIRECT.search(s):
            kinds.add("redirect")
        elif _RESUME.search(s):
            kinds.add("resume")
    for k in ("pause", "redirect", "resume"):
        if k in kinds:
            return k
    return None


def latest_direction(
    turns: Sequence[UserTurn], *, skip_first: bool = True
) -> tuple[UserTurn, str] | None:
    """Return the newest direction-changing turn, including an explicit resume."""
    for turn in reversed(turns[1:] if skip_first else turns):
        if _NOISE_USER.match(turn.text.strip()):
            continue
        kind = classify(turn.text)
        if kind:
            return turn, kind
    return None


def latest_instruction(turns: Sequence[UserTurn], *, skip_first: bool = True) -> UserTurn | None:
    """Newest pause or redirect, with any newer explicit resume clearing it."""
    direction = latest_direction(turns, skip_first=skip_first)
    if direction is None or direction[1] == "resume":
        return None
    turn, _kind = direction
    return UserTurn(turn=turn.turn, text=turn.text, timestamp=turn.timestamp)


def supersede_steps(steps: list[str], instruction_text: str) -> list[str]:
    """Annotate the older next steps the instruction overrides and move them behind the others.

    ``pause``: steps that edit / implement / commit are overridden; read-only steps stay.
    ``redirect``: every older step is an earlier plan.
    """
    kind = classify(instruction_text)
    if kind not in ("pause", "redirect"):
        return steps
    keep: list[str] = []
    dropped: list[str] = []
    for raw in steps:
        s = strip_superseded(raw)  # inherited labels are normalised, never stacked
        if raw.startswith(SUPERSEDED) or kind == "redirect" or _CONFLICT.search(s):
            dropped.append(SUPERSEDED + s)
        else:
            keep.append(s)
    return keep + dropped


def strip_superseded(step: str) -> str:
    """``step`` without any leading ``SUPERSEDED`` label (a label is never stacked)."""
    while step.startswith(SUPERSEDED):
        step = step[len(SUPERSEDED) :]
    return step


def restore_steps(steps: list[str]) -> list[str]:
    """Undo the demotion: drop the labels and put the formerly demoted steps back in front.

    The parent's JSON does not record where a demoted step stood originally (``supersede_steps``
    moves it behind the kept ones), so the exact original order cannot be recovered. Formerly
    demoted steps were the earlier plan, so they go before the steps that were kept, each group in
    the order it has in the JSON. Without a label the list is returned unchanged.
    """
    demoted = [strip_superseded(s) for s in steps if s.startswith(SUPERSEDED)]
    kept = [s for s in steps if not s.startswith(SUPERSEDED)]
    return demoted + kept
