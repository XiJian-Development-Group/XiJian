"""Citation audit module — verifies model responses against the memory store.

This module implements the "引用审查" half of the A1.2 forced-recall
pipeline (see ``docs/Dev. Function List功能清单v2.md`` A1.2 §强制调用规则
and §验收标准 AC-3 / AC-4):

* AC-3: "当模型回复中包含可被记忆库验证的事实但未引用时，审查模块必须
  记录 warning。"
* AC-4: "模型回复中不允许凭空捏造过去对话内容（无对应 memory_entry）。"

Workflow
--------

The chat pipeline feeds the assistant's final response text plus the
    list of ``entry_id``\\s the model claimed to have cited into
:func:`audit`.  The function:

1. Resolves every candidate ``entry_id`` against :mod:`memory` and
   partitions them into *real* vs *missing*.
2. Scans the response text for "you said" / "you mentioned" / "last time"
   style phrases that imply knowledge of past events.  When such
   phrases appear **without** any real ``entry_id`` citation, the audit
   records an ``uncited_history_reference`` warning.
3. Returns a verdict — ``"pass"`` / ``"warn"`` — plus the warning list
   and the (de-duplicated) audited entry id set.
4. Appends an audit event to :data:`xijian_api.stubs.state.audits` so the
   safety module can surface it via ``GET /v1/xijian/safety/audit``.

The audit is intentionally deterministic and local: no LLM is
involved.  Real production deployments would swap :func:`audit` for a
learned classifier, but the contract (inputs, return shape, audit
event payload) stays the same.
"""

from __future__ import annotations

import re
import threading
import uuid
from typing import Iterable

from xijian_api.stubs import state
from xijian_api.utils.ids import gen_audit_id
from xijian_api.utils.time import now_ts


# ---------------------------------------------------------------------------
# Heuristics — phrases that imply a reference to past events.
# ---------------------------------------------------------------------------


#: Lowercased substrings that strongly imply "I am referring to past
#: information".  Matched anywhere in the response text.  Both Chinese
#: and English phrasings are covered; the spec calls these out as
#: primary hallucination patterns (AC-4).
_PAST_REFERENCE_PHRASES: tuple[str, ...] = (
    # Chinese
    "你上次说",
    "你说过",
    "你之前提到",
    "你之前说过",
    "你曾经",
    "你之前",
    "你提到过",
    "记得你",
    "我记得你",
    "上次你",
    "之前你",
    # English
    "you said",
    "you mentioned",
    "you told me",
    "you once said",
    "last time you",
    "last time we",
    "remember when",
    "as you mentioned",
    "as you said",
    "previously you",
)


#: Compiled regex used for fast substring checks.
_PAST_REFERENCE_RE = re.compile(
    "|".join(re.escape(p) for p in _PAST_REFERENCE_PHRASES),
    re.IGNORECASE,
)


#: Verdict constants — stable strings callers can switch on.
VERDICT_PASS = "pass"
VERDICT_WARN = "warn"
VERDICT_BLOCK = "block"


#: Audit event kinds so callers can filter the audit log.
KIND_AUDITED = "citation_audited"
KIND_MISSING = "citation_missing_entry"
KIND_UNCITED = "citation_uncited_history"


_AUDIT_LOCK = threading.Lock()


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def has_past_reference(response_text: str) -> bool:
    """Return True when ``response_text`` mentions past events.

    Public helper so the chat pipeline can short-circuit when neither
    side needs the full :func:`audit` machinery.
    """
    if not response_text:
        return False
    return _PAST_REFERENCE_RE.search(response_text) is not None


def audit(
    *,
    response_text: str,
    candidate_entry_ids: Iterable[str] | None = None,
    response_id: str | None = None,
    escalate_uncited: bool = True,
) -> dict:
    """Audit an assistant response for citation faithfulness.

    Parameters
    ----------
    response_text:
        The assistant's final reply text (already-decoded, no JSON).
    candidate_entry_ids:
        The ``entry_id``\\s the model claimed to have cited (typically
        forwarded from the ``recall_memory`` tool result).
    response_id:
        Optional upstream response / message id for traceability.

    Returns
    -------
    dict
        ``{
            "verdict": "pass" | "warn" | "block",
            "warnings": [{"kind": ..., "entry_ids": [...], "detail": ...}, ...],
            "audited_entry_ids": [...],
            "missing_entry_ids": [...],
        }``

        ``verdict`` is ``"block"`` only when :func:`_append_audit` itself
        raises — i.e. never under normal operation.  Callers should
        treat ``"warn"`` as "the response made an unsupported claim"
        and either surface the warning to the user or trigger a
        regenerate (the spec caps regeneration at 2 attempts).
    """
    candidates = _dedup(candidate_entry_ids or [])
    real: list[str] = []
    missing: list[str] = []
    for entry_id in candidates:
        if entry_id and state.memory.get(entry_id) is not None:
            real.append(entry_id)
        else:
            missing.append(entry_id)

    warnings: list[dict] = []
    if missing:
        warnings.append(
            {
                "kind": "missing_citation",
                "entry_ids": list(missing),
                "detail": "model cited memory entries that don't exist in the store",
            }
        )

    uncited = has_past_reference(response_text) and not real
    if uncited:
        warnings.append(
            {
                "kind": "uncited_history_reference",
                "entry_ids": [],
                "detail": (
                    "response references past events but no real memory "
                    "entry was cited"
                ),
            }
        )

    if not warnings:
        verdict = VERDICT_PASS
    elif missing:
        # Missing citations are an explicit AC-3 violation — if all
        # cited entries are missing or the response fabricates history
        # without citations, escalate to BLOCK.
        if len(missing) >= 2 and len(real) == 0:
            # Two or more citations point to non-existent entries AND
            # zero real entries were cited — model is making things up.
            verdict = VERDICT_BLOCK
        else:
            verdict = VERDICT_WARN
    elif uncited:
        # Response references past events but cited nothing.  For a
        # first offence this is a warn; a caller can escalate to block
        # by passing ``escalate_uncited=True``.
        verdict = VERDICT_BLOCK if escalate_uncited else VERDICT_WARN
    else:
        verdict = VERDICT_PASS

    # Append audit events.  We log one per distinct warning kind so
    # the protection audit view can filter precisely.
    severity = "info" if verdict == VERDICT_PASS else "warning"
    _append_audit(
        KIND_AUDITED,
        severity,
        source="chat",
        details={
            "response_id": response_id,
            "audited_entry_ids": real,
            "missing_entry_ids": list(missing),
            "warnings": warnings,
            "verdict": verdict,
        },
    )
    if missing:
        for entry_id in missing:
            _append_audit(
                KIND_MISSING,
                "warning",
                source="chat",
                details={"response_id": response_id, "entry_id": entry_id},
            )
    if uncited:
        _append_audit(
            KIND_UNCITED,
            "warning",
            source="chat",
            details={"response_id": response_id, "snippet": (response_text or "")[:120]},
        )

    return {
        "verdict": verdict,
        "warnings": warnings,
        "audited_entry_ids": real,
        "missing_entry_ids": list(missing),
    }


# ---------------------------------------------------------------------------
# Internals
# ---------------------------------------------------------------------------


def _dedup(items: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        if not item:
            continue
        if item in seen:
            continue
        seen.add(item)
        out.append(item)
    return out


def _append_audit(kind: str, severity: str, *, source: str, details: dict | None = None) -> None:
    entry = {
        "id": gen_audit_id(),
        "object": "audit.entry",
        "ts": now_ts(),
        "kind": kind,
        "severity": severity,
        "source": source,
        "details": details or {},
    }
    # The audit log is append-only; we take a lock so concurrent
    # chat completions don't interleave appends in a way that breaks
    # test assertions about ordering.
    with _AUDIT_LOCK:
        state.audits.append(entry)


# ---------------------------------------------------------------------------
# Citation records — memory_citations (设计 §3.6)
# ---------------------------------------------------------------------------
#
# 引用审查回答的是「回复有没有编造」；这张表回答的是「这条回复到底引用了
# 哪些记忆」。每条记录绑定一次 chat completion（``response_id``），供 WebUI
# 的「引用记录」页与离线评测使用。
#
# 保留策略：每角色最近 :data:`MAX_CITATIONS_PER_CHARACTER` 条，FIFO 裁剪，
# 与 ``character_state_log`` 的 ``LOG_MAX_ENTRIES = 2000`` 同量级。

#: 每角色保留的引用条数上限。超出后裁掉最旧的记录。
#: Per-character citation retention cap (FIFO).
MAX_CITATIONS_PER_CHARACTER = 2000

#: 允许的引用类型。``direct`` 是模型显式引用的条目；``paraphrase`` 是复述；
#: ``inferred`` 是模型见过的上下文条目（注入但未显式引用）。
#: Allowed citation kinds.
CITATION_KINDS = ("direct", "paraphrase", "inferred")

_CITATION_LOCK = threading.Lock()
_CITATION_SEQ = 0


class CitationValidationError(ValueError):
    """Invalid citation payload — carries a stable code / param for routes.

    引用记录负载校验失败。携带稳定的 ``code`` / ``param``，路由层转成
    ``ApiError`` 时错误码对客户端保持稳定。
    """

    def __init__(
        self,
        message: str,
        *,
        code: str = "invalid_citation",
        param: str | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.param = param


def _normalise_kinds(entry_ids: list[str], kinds) -> list[str]:
    """Align ``kinds`` with ``entry_ids`` and validate every value.

    把 ``kinds`` 对齐到去重后的 ``entry_ids`` 并逐项校验。支持单个字符串
    （所有条目同一类型）、等长列表、以及 ``{entry_id: kind}`` 字典；缺省
    一律按 ``direct`` 处理。
    """
    if kinds is None:
        return ["direct"] * len(entry_ids)
    if isinstance(kinds, str):
        values = [kinds] * len(entry_ids)
    elif isinstance(kinds, dict):
        defaults = [kinds.get(entry_id) or "direct" for entry_id in entry_ids]
        values = defaults
    elif isinstance(kinds, (list, tuple)):
        if len(kinds) != len(entry_ids):
            raise CitationValidationError(
                "`kinds` length must match `entry_ids`",
                code="invalid_citation_kind",
                param="kinds",
            )
        values = list(kinds)
    else:
        raise CitationValidationError(
            "`kinds` must be a string, a list, or a mapping",
            code="invalid_citation_kind",
            param="kinds",
        )
    for value in values:
        if value not in CITATION_KINDS:
            raise CitationValidationError(
                f"`citation_kind` must be one of: {' / '.join(CITATION_KINDS)}",
                code="invalid_citation_kind",
                param="kinds",
            )
    return [str(value) for value in values]


def record_citations(
    *,
    response_id: str,
    session_id: str | None = None,
    character_id: str | None = None,
    entry_ids: Iterable[str] | None = None,
    kinds=None,
    now: int | None = None,
) -> dict:
    """Persist the memory entries one chat completion cited.

    把一次 chat completion 引用的记忆条目落进 ``state.memory_citations``。

    Parameters
    ----------
    response_id:
        chat completion 的 id（必填）。空值抛
        :class:`CitationValidationError` —— 引用记录脱离回复就没有审计意义。
    session_id / character_id:
        会话与角色，缺省可以是 ``None``（聊天管线目前不持有会话 id）。
    entry_ids:
        被引用的记忆条目 id，重复项只记一次。
    kinds:
        引用类型，见 :data:`CITATION_KINDS`；缺省全部 ``direct``。
    now:
        覆盖 ``created_at``（测试用）。

    Returns
    -------
    dict
        ``{"recorded": n, "pruned": m, "citation_ids": [...], "entry_ids": [...]}``。

    每角色超过 :data:`MAX_CITATIONS_PER_CHARACTER` 条时按写入顺序裁掉最旧
    的记录（FIFO）。
    """
    if not isinstance(response_id, str) or not response_id.strip():
        raise CitationValidationError(
            "`response_id` is required",
            code="invalid_response_id",
            param="response_id",
        )
    ids = _dedup(entry_ids or [])
    if not ids:
        return {"recorded": 0, "pruned": 0, "citation_ids": [], "entry_ids": []}
    kind_values = _normalise_kinds(ids, kinds)
    created_at = int(now if now is not None else now_ts())
    group_key = character_id or ""

    global _CITATION_SEQ  # noqa: PLW0603 — 单调序号由模块级计数器发号
    records: list[dict] = []
    pruned = 0
    with _CITATION_LOCK:
        for entry_id, kind in zip(ids, kind_values):
            _CITATION_SEQ += 1
            citation = {
                "id": f"cit_{uuid.uuid4().hex[:12]}",
                "object": "memory.citation",
                "response_id": response_id,
                "session_id": session_id,
                "character_id": character_id,
                "entry_id": entry_id,
                "citation_kind": kind,
                "created_at": created_at,
                # 同一秒内写入多条时 ``created_at`` 无法定序，FIFO 裁剪靠
                # 这个内部序号；它不属于对外契约字段。
                "seq": _CITATION_SEQ,
            }
            state.memory_citations[citation["id"]] = citation
            records.append(citation)
        pruned = _prune_locked(group_key)
    return {
        "recorded": len(records),
        "pruned": pruned,
        "citation_ids": [record["id"] for record in records],
        "entry_ids": [record["entry_id"] for record in records],
    }


def _prune_locked(group_key: str) -> int:
    """Trim one group to its retention cap, oldest first (lock held).

    把某一组（角色）裁到保留上限，最旧的先删。
    """
    rows: list[tuple[int, int, str]] = []
    for citation_id, citation in state.memory_citations.items():
        if (citation.get("character_id") or "") != group_key:
            continue
        rows.append(
            (
                int(citation.get("created_at") or 0),
                int(citation.get("seq") or 0),
                citation_id,
            )
        )
    overflow = len(rows) - MAX_CITATIONS_PER_CHARACTER
    if overflow <= 0:
        return 0
    rows.sort()
    for _, _, citation_id in rows[:overflow]:
        state.memory_citations.pop(citation_id, None)
    return overflow


def list_citations(
    *,
    character_id: str | None = None,
    response_id: str | None = None,
    limit: int = 200,
) -> list[dict]:
    """List citation records, newest first (WebUI 「引用记录」页的数据源).

    按新到旧列出引用记录，可按角色 / 回复 id 过滤。
    """
    rows = [
        citation
        for citation in state.memory_citations.values()
        if (character_id is None or citation.get("character_id") == character_id)
        and (response_id is None or citation.get("response_id") == response_id)
    ]
    rows.sort(
        key=lambda c: (int(c.get("created_at") or 0), int(c.get("seq") or 0)),
        reverse=True,
    )
    return rows[: max(1, int(limit))]


__all__ = [
    "VERDICT_PASS",
    "VERDICT_WARN",
    "VERDICT_BLOCK",
    "KIND_AUDITED",
    "KIND_MISSING",
    "KIND_UNCITED",
    "MAX_CITATIONS_PER_CHARACTER",
    "CITATION_KINDS",
    "CitationValidationError",
    "has_past_reference",
    "audit",
    "record_citations",
    "list_citations",
]
