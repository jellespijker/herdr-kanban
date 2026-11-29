"""Pure domain types, column mappings, and GitHub comment metadata codec (docs/spec.md §3-§4)."""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any, TypeVar

META_PREFIX = "<!-- herdr-kanban:v1 "
META_SUFFIX = " -->"
META_PATTERN = re.compile(r"<!--\s*herdr-kanban:v1\s+(\{.*?\})\s*-->", re.DOTALL)
TICKET_REF_RE = re.compile(r"^(?:([A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)?)#)?#?(\d+)$")


def parse_ticket_ref(raw: str) -> tuple[str | None, int]:
    """Parse `42`, `#42`, `cloud#42`, or `org/cloud#42` into `(repo_selector, number)`."""
    text = raw.strip()
    match = TICKET_REF_RE.match(text)
    if not match:
        raise ValueError(f"invalid ticket reference '{raw}' (expected e.g. `42` or `repo#42`)")
    repo_sel = match.group(1) or None
    num = int(match.group(2))
    if num < 1:
        raise ValueError(f"ticket number must be >= 1, got {num}")
    return repo_sel, num


# A dependency edge as written on a ticket: a bare number for a ticket of the same repository,
# `"<repo>#<number>"` for one of another repository.
DepRef = int | str
# A ticket's identity across the repositories of a board: `(owner, repo, number)`, lower case.
TicketKey = tuple[str, str, int]


def format_dep_ref(ref: DepRef) -> str:
    return ref if isinstance(ref, str) else f"#{ref}"


def sort_dep_refs(refs: Iterable[DepRef]) -> list[DepRef]:
    """Unique refs: same-repository numbers first, then qualified refs by repository and number."""

    def key(ref: DepRef) -> tuple[str, int]:
        if isinstance(ref, int):
            return ("", ref)
        repo, _, num = ref.rpartition("#")
        return (repo.lower(), int(num))

    return sorted(set(refs), key=key)


def _load_dep_refs(raw: dict[str, Any], name: str) -> list[DepRef]:
    refs: list[DepRef] = [int(x) for x in (raw.get(name) or []) if int(x) >= 1]
    refs.extend(str(x) for x in (raw.get(f"{name}_ext") or []) if parse_ticket_ref(str(x))[0])
    return sort_dep_refs(refs)


_Node = TypeVar("_Node", int, TicketKey)


class Column(StrEnum):
    TRIAGE = "triage"
    READY = "ready"
    IN_PROGRESS = "in_progress"
    BLOCKED = "blocked"
    REVIEW = "review"
    DONE = "done"


COLUMN_TITLES: dict[Column, str] = {
    Column.TRIAGE: "Triage",
    Column.READY: "Ready",
    Column.IN_PROGRESS: "In Progress",
    Column.BLOCKED: "Blocked",
    Column.REVIEW: "Review",
    Column.DONE: "Done",
}

DEFAULT_COLUMN_ALIASES: dict[Column, tuple[str, ...]] = {
    Column.TRIAGE: ("triage", "backlog", "inbox", "icebox", "new"),
    Column.READY: ("ready", "todo", "to do", "up next", "groomed"),
    Column.IN_PROGRESS: ("in progress", "in_progress", "doing", "active", "working"),
    Column.BLOCKED: ("blocked", "stuck", "on hold", "waiting"),
    Column.REVIEW: ("review", "in review", "needs review", "qa"),
    Column.DONE: ("done", "completed", "complete", "closed", "shipped"),
}


def match_column(status_name: str | None, explicit_map: dict[str, str] | None = None) -> Column:
    """Map a GitHub Project v2 Status option name to a logical Column."""
    if not status_name:
        return Column.TRIAGE
    lowered = status_name.strip().lower()
    if explicit_map:
        for col_key, configured_name in explicit_map.items():
            if configured_name and configured_name.strip().lower() == lowered:
                try:
                    return Column(col_key)
                except ValueError:
                    pass
    for col, aliases in DEFAULT_COLUMN_ALIASES.items():
        if lowered in aliases:
            return col
    return Column.TRIAGE


def utc_now() -> datetime:
    return datetime.now(UTC)


def format_iso(dt: datetime) -> str:
    return dt.astimezone(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def utc_now_iso() -> str:
    return format_iso(utc_now())


def lease_until_iso(ttl_minutes: int, now: datetime | None = None) -> str:
    base = now or utc_now()
    return format_iso(base + timedelta(minutes=max(1, ttl_minutes)))


def parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


def is_lease_expired(lease_until: str | None, now: datetime | None = None) -> bool:
    expiry = parse_iso(lease_until)
    if expiry is None:
        return True
    return (now or utc_now()) > expiry


@dataclass(slots=True)
class ClaimMeta:
    issue_number: int
    owner: str
    agent_kind: str
    state: str = "active"  # active | review_ready | released | completed
    started_at: str = ""
    heartbeat_at: str = ""
    lease_until: str = ""
    agent_name: str = ""
    herdr_session: str = ""
    pane_id: str = ""
    machine: str = ""
    branch: str = ""
    target_repo: str = ""
    risk_gate: bool = False
    touched_files: list[str] = field(default_factory=list)
    checklist: list[str] = field(default_factory=list)
    note: str = ""
    takeover_of: int | None = None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "v": 1,
            "type": "claim",
            "issue_number": self.issue_number,
            "owner": self.owner,
            "agent_kind": self.agent_kind,
            "state": self.state,
            "started_at": self.started_at,
            "heartbeat_at": self.heartbeat_at,
            "lease_until": self.lease_until,
            "agent_name": self.agent_name,
            "herdr_session": self.herdr_session,
            "pane_id": self.pane_id,
            "machine": self.machine,
            "branch": self.branch,
            "target_repo": self.target_repo,
            "risk_gate": self.risk_gate,
            "touched_files": list(self.touched_files),
            "checklist": list(self.checklist),
            "note": self.note,
            "takeover_of": self.takeover_of,
        }
        return data

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> ClaimMeta:
        return cls(
            issue_number=int(raw["issue_number"]),
            owner=str(raw["owner"]),
            agent_kind=str(raw.get("agent_kind") or "agent"),
            state=str(raw.get("state") or "active"),
            started_at=str(raw.get("started_at") or ""),
            heartbeat_at=str(raw.get("heartbeat_at") or ""),
            lease_until=str(raw.get("lease_until") or ""),
            agent_name=str(raw.get("agent_name") or ""),
            herdr_session=str(raw.get("herdr_session") or ""),
            pane_id=str(raw.get("pane_id") or ""),
            machine=str(raw.get("machine") or ""),
            branch=str(raw.get("branch") or ""),
            target_repo=str(raw.get("target_repo") or ""),
            risk_gate=bool(raw.get("risk_gate", False)),
            touched_files=[str(p) for p in raw.get("touched_files") or []],
            checklist=[str(c) for c in raw.get("checklist") or []],
            note=str(raw.get("note") or ""),
            takeover_of=int(raw["takeover_of"]) if raw.get("takeover_of") is not None else None,
        )


@dataclass(slots=True)
class RelayMeta:
    from_owner: str
    to_issue: int
    created_at: str
    from_agent: str = ""
    from_repo: str = ""
    from_issue: int | None = None
    to_owner: str = ""
    urgent: bool = False

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "v": 1,
            "type": "relay",
            "from_owner": self.from_owner,
            "from_agent": self.from_agent,
            "from_issue": self.from_issue,
            "to_issue": self.to_issue,
            "to_owner": self.to_owner,
            "created_at": self.created_at,
            "urgent": self.urgent,
        }
        if self.from_repo:
            data["from_repo"] = self.from_repo
        return data

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> RelayMeta:
        return cls(
            from_owner=str(raw["from_owner"]),
            to_issue=int(raw["to_issue"]),
            created_at=str(raw.get("created_at") or ""),
            from_agent=str(raw.get("from_agent") or ""),
            from_repo=str(raw.get("from_repo") or ""),
            from_issue=int(raw["from_issue"]) if raw.get("from_issue") is not None else None,
            to_owner=str(raw.get("to_owner") or ""),
            urgent=bool(raw.get("urgent", False)),
        )


@dataclass(slots=True)
class DepositMeta:
    deposited_by: str
    branch: str
    parent_issue: int | None = None
    parent_repo: str = ""
    target_repo: str = ""
    file_line: str = ""
    commit_sha: str = ""
    depends_on: list[DepRef] = field(default_factory=list)
    blocks: list[DepRef] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "v": 1,
            "type": "deposit",
            "deposited_by": self.deposited_by,
            "branch": self.branch,
            "parent_issue": self.parent_issue,
            "file_line": self.file_line,
            "commit_sha": self.commit_sha,
        }
        if self.parent_repo:
            data["parent_repo"] = self.parent_repo
        if self.target_repo:
            data["target_repo"] = self.target_repo
        # Qualified refs go under their own keys, so that older versions still read the numbers.
        for name, refs in (("depends_on", self.depends_on), ("blocks", self.blocks)):
            ordered = sort_dep_refs(refs)
            numbers = [r for r in ordered if isinstance(r, int) and r >= 1]
            qualified = [r for r in ordered if isinstance(r, str)]
            if numbers:
                data[name] = numbers
            if qualified:
                data[f"{name}_ext"] = qualified
        return data

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> DepositMeta:
        return cls(
            deposited_by=str(raw["deposited_by"]),
            branch=str(raw.get("branch") or ""),
            parent_issue=int(raw["parent_issue"]) if raw.get("parent_issue") is not None else None,
            parent_repo=str(raw.get("parent_repo") or ""),
            target_repo=str(raw.get("target_repo") or ""),
            file_line=str(raw.get("file_line") or ""),
            commit_sha=str(raw.get("commit_sha") or ""),
            depends_on=_load_dep_refs(raw, "depends_on"),
            blocks=_load_dep_refs(raw, "blocks"),
        )


def encode_meta(payload: dict[str, Any]) -> str:
    compact = json.dumps(payload, separators=(",", ":"), sort_keys=True)
    return f"{META_PREFIX}{compact}{META_SUFFIX}"


def decode_meta(markdown: str | None) -> dict[str, Any] | None:
    if not markdown:
        return None
    match = META_PATTERN.search(markdown)
    if not match:
        return None
    try:
        parsed = json.loads(match.group(1))
    except ValueError:
        return None
    if isinstance(parsed, dict) and parsed.get("v") == 1 and isinstance(parsed.get("type"), str):
        return parsed
    return None


def strip_meta(markdown: str | None) -> str:
    if not markdown:
        return ""
    return META_PATTERN.sub("", markdown).strip()


def render_claim_comment(claim: ClaimMeta) -> str:
    badge = {
        "active": "Claimed & in progress",
        "review_ready": "Ready for human review gate",
        "released": "Released claim",
        "completed": "Completed & landed",
    }.get(claim.state, claim.state)
    agent_label = f"{claim.agent_kind}:{claim.agent_name}" if claim.agent_name else claim.agent_kind
    lines = [
        f"**[herdr-kanban]** {badge} by `@{claim.owner}` (`{agent_label}`)",
    ]
    if claim.branch:
        lines.append(f"- Target branch: `{claim.branch}`")
    if claim.state in ("active", "review_ready"):
        lines.append(f"- Heartbeat: `{claim.heartbeat_at}` (lease until `{claim.lease_until}`)")
    if claim.note:
        lines.append(f"- Status: {claim.note}")
    if claim.checklist:
        lines.append("- Progress:")
        for entry in claim.checklist:
            prefix = entry if entry.startswith(("[ ]", "[x]", "[X]")) else f"[ ] {entry}"
            lines.append(f"  - {prefix}")
    if claim.touched_files:
        shown = ", ".join(f"`{p}`" for p in claim.touched_files[:12])
        more = f" (+{len(claim.touched_files) - 12} more)" if len(claim.touched_files) > 12 else ""
        lines.append(f"- Touched files: {shown}{more}")
    lines.append("")
    lines.append(encode_meta(claim.to_dict()))
    return "\n".join(lines)


def render_relay_comment(relay: RelayMeta, message: str) -> str:
    if relay.from_issue:
        origin = f"{relay.from_repo}#{relay.from_issue}" if relay.from_repo else f"#{relay.from_issue}"
    else:
        origin = "board"
    sender = f"@{relay.from_owner}" + (f" ({relay.from_agent})" if relay.from_agent else "")
    header = f"**[herdr-kanban message from {sender} via {origin}]**"
    return f"{header}\n\n{message.strip()}\n\n{encode_meta(relay.to_dict())}"


def render_deposit_body(body: str, deposit: DepositMeta) -> str:
    parts = [body.strip()] if body.strip() else []
    context_lines = ["---", "**Deposited via `herdr-kanban`**"]
    if deposit.target_repo:
        context_lines.append(f"- Target repository: `{deposit.target_repo}`")
    if deposit.parent_issue:
        ref = (
            f"{deposit.parent_repo}#{deposit.parent_issue}"
            if deposit.parent_repo
            else f"#{deposit.parent_issue}"
        )
        context_lines.append(f"- Discovered while working on: {ref}")
    if deposit.depends_on:
        deps_str = ", ".join(format_dep_ref(r) for r in sort_dep_refs(deposit.depends_on))
        context_lines.append(f"- Depends on: {deps_str}")
    if deposit.blocks:
        blocks_str = ", ".join(format_dep_ref(r) for r in sort_dep_refs(deposit.blocks))
        context_lines.append(f"- Blocks: {blocks_str}")
    if deposit.file_line:
        context_lines.append(f"- Location: `{deposit.file_line}`")
    if deposit.branch:
        sha_note = f" (`{deposit.commit_sha[:8]}`)" if deposit.commit_sha else ""
        context_lines.append(f"- Branch: `{deposit.branch}`{sha_note}")
    parts.append("\n".join(context_lines))
    parts.append(encode_meta(deposit.to_dict()))
    return "\n\n".join(parts)


def resolve_winning_claim(comments: list[dict[str, Any]]) -> tuple[int, ClaimMeta] | None:
    """Resolve the canonical active claim from issue comments (ADR-0001).

    `comments` is any iterable of dicts with `id` (int) and `body` (str).
    Earliest active claim wins ties; explicit `takeover_of` supersedes a prior holder.
    """
    ordered = sorted(
        (c for c in comments if isinstance(c.get("id"), int)),
        key=lambda c: int(c["id"]),
    )
    winner: tuple[int, ClaimMeta] | None = None
    for entry in ordered:
        meta = decode_meta(entry.get("body"))
        if not meta or meta.get("type") != "claim":
            continue
        try:
            claim = ClaimMeta.from_dict(meta)
        except (KeyError, TypeError, ValueError):
            continue
        cid = int(entry["id"])
        if claim.state not in ("active", "review_ready"):
            if winner and winner[0] == cid:
                winner = None
            continue
        if winner is None:
            winner = (cid, claim)
            continue
        # An explicit takeover replaces the targeted prior claim when stale or matching ID.
        if claim.takeover_of == winner[0]:
            winner = (cid, claim)
    return winner


@dataclass(slots=True)
class FileOverlap:
    other_issue: int
    other_owner: str
    other_agent: str
    files: list[str]


_RELEASED_IN_RE = re.compile(
    r"Released-In:.*?\(\s*([A-Za-z0-9_-]+)\s*:\s*`?([0-9]+\.[0-9]+\.[0-9]+[^\s`)]*)`?\s*\)",
    re.IGNORECASE,
)
_SEMVER_TOKEN_RE = re.compile(r"(\d+\.\d+\.\d+(?:-[A-Za-z0-9.]+)?(?:\+[A-Za-z0-9.]+)?)")


def parse_semver_sort_key(version_str: str) -> tuple[int, int, int, int, str]:
    """Return a chronological sort key `(major, minor, patch, pre_num, raw)` for build versions."""
    raw = (version_str or "").strip().lstrip("vV")
    base_part, _, _ = raw.partition("+")
    core_part, _, pre_part = base_part.partition("-")
    nums = [int(x) for x in re.findall(r"\d+", core_part)]
    while len(nums) < 3:
        nums.append(0)
    pre_num = 999999
    if pre_part:
        pre_digits = [int(x) for x in re.findall(r"\d+", pre_part)]
        pre_num = pre_digits[-1] if pre_digits else 0
    return (nums[0], nums[1], nums[2], pre_num, raw)


def short_build_version(version_str: str) -> str:
    """Return compact human-readable SemVer without `+build` metadata suffix."""
    raw = (version_str or "").strip()
    if not raw:
        return ""
    return re.sub(r"\+[A-Za-z0-9._-]+$", "", raw)


def _normalize_trains_map(trains: dict[str, Any] | list[Any] | None) -> dict[str, Any]:
    if not trains:
        return {}
    if isinstance(trains, dict):
        return trains
    return {getattr(t, "id", str(t)): t for t in trains}


def _resolve_train_token(token: str, trains_map: dict[str, Any]) -> str:
    tok = (token or "").strip().lower()
    if not tok:
        return ""
    for tid, spec in trains_map.items():
        if hasattr(spec, "matches_token") and spec.matches_token(tok):
            return tid
        if isinstance(spec, dict):
            aliases = [str(a).lower() for a in (spec.get("aliases") or [])]
            candidates = (
                tid.lower(),
                str(spec.get("name") or "").lower(),
                str(spec.get("short_name") or "").lower(),
                *aliases,
            )
            if tok in candidates:
                return tid
        elif tok == tid.lower():
            return tid
    return tok


def _train_label_prefixes(tid: str, spec: Any, label_prefix: str) -> list[str]:
    if hasattr(spec, "effective_label_prefixes"):
        return list(spec.effective_label_prefixes(label_prefix))
    if isinstance(spec, dict):
        if spec.get("label_prefixes"):
            return [str(p).lower() for p in spec["label_prefixes"]]
        prefixes = [f"{label_prefix}{tid}-".lower()]
        for alias in spec.get("aliases") or []:
            p = f"{label_prefix}{alias}-".lower()
            if p not in prefixes:
                prefixes.append(p)
        return prefixes
    return [f"{label_prefix}{tid}-".lower()]


def _train_keywords(tid: str, spec: Any) -> list[str]:
    kws = [tid.lower()]
    if hasattr(spec, "keywords"):
        kws.extend(k.lower() for k in spec.keywords)
        kws.extend(a.lower() for a in spec.aliases)
        if spec.name:
            kws.append(spec.name.lower())
    elif isinstance(spec, dict):
        kws.extend(str(k).lower() for k in (spec.get("keywords") or []))
        kws.extend(str(a).lower() for a in (spec.get("aliases") or []))
        if spec.get("name"):
            kws.append(str(spec["name"]).lower())
    return [k for k in kws if k]


def extract_ticket_builds(
    labels: list[str] | None,
    body: str | None = "",
    title: str | None = "",
    *,
    project_fields: dict[str, str] | None = None,
    trains: dict[str, Any] | list[Any] | None = None,
    label_prefix: str = "release:",
    baseline_label: str = "release:baseline",
) -> dict[str, Any]:
    """Extract release-train build versions from labels, body, title, and Project fields."""
    lbl_list = [str(x).strip() for x in (labels or []) if str(x).strip()]
    body_text = str(body or "")
    title_text = str(title or "")
    trains_map = _normalize_trains_map(trains)
    lp_low = (label_prefix or "release:").lower()
    bl_low = (baseline_label or f"{lp_low}baseline").lower()

    sets_by_train: dict[str, set[str]] = {}
    other_releases: list[str] = []
    is_baseline = False
    is_release_ticket = (
        "[release]" in title_text.lower()
        or "release-ticket:true" in body_text.lower()
        or "type:release" in {x.lower() for x in lbl_list}
    )

    for lbl in lbl_list:
        low = lbl.lower()
        if low == bl_low:
            is_baseline = True
            continue
        matched_configured = False
        for tid, spec in trains_map.items():
            for pref in _train_label_prefixes(tid, spec, label_prefix):
                if low.startswith(pref):
                    ver = lbl[len(pref) :].strip()
                    if ver:
                        sets_by_train.setdefault(tid, set()).add(ver)
                    matched_configured = True
                    break
            if matched_configured:
                break
        if matched_configured:
            continue
        if low.startswith(lp_low):
            rest = lbl[len(lp_low) :].strip()
            if "-" in rest:
                train_tok, ver = rest.split("-", 1)
                if train_tok and _SEMVER_TOKEN_RE.match(ver.strip()):
                    resolved_tid = _resolve_train_token(train_tok, trains_map)
                    sets_by_train.setdefault(resolved_tid, set()).add(ver.strip())
                    continue
            if rest and rest not in other_releases:
                other_releases.append(rest)

    for match in _RELEASED_IN_RE.finditer(body_text):
        train_tok = match.group(1).strip()
        ver_tok = match.group(2).strip()
        if not train_tok or not ver_tok:
            continue
        resolved_tid = _resolve_train_token(train_tok, trains_map)
        sets_by_train.setdefault(resolved_tid, set()).add(ver_tok)

    if is_release_ticket:
        ver_m = _SEMVER_TOKEN_RE.search(title_text)
        if ver_m:
            ver_val = ver_m.group(1)
            t_low = title_text.lower()
            for tid, spec in trains_map.items():
                if any(kw in t_low for kw in _train_keywords(tid, spec)):
                    sets_by_train.setdefault(tid, set()).add(ver_val)
                    break

    for raw_key, raw_field in (project_fields or {}).items():
        cleaned = (raw_field or "").strip()
        if not cleaned or cleaned in ("-", "none", "N/A"):
            continue
        if cleaned.lower().startswith(("pending", "unreleased")):
            continue
        if cleaned.lower() == "baseline":
            is_baseline = True
            continue
        resolved_tid = _resolve_train_token(raw_key, trains_map)
        for part in cleaned.split(","):
            tok = part.strip()
            m = _SEMVER_TOKEN_RE.search(tok)
            if m:
                sets_by_train.setdefault(resolved_tid, set()).add(m.group(1))

    ordered_ids: list[str] = [tid for tid in trains_map if tid in sets_by_train]
    for tid in sorted(sets_by_train):
        if tid not in ordered_ids:
            ordered_ids.append(tid)

    builds: dict[str, list[str]] = {
        tid: sorted(sets_by_train[tid], key=parse_semver_sort_key) for tid in ordered_ids
    }
    primary_builds: dict[str, str] = {tid: vers[0] for tid, vers in builds.items() if vers}
    return {
        "builds": builds,
        "primary_builds": primary_builds,
        "is_baseline": is_baseline,
        "is_release_ticket": is_release_ticket,
        "other_releases": other_releases,
    }


@dataclass(slots=True)
class Ticket:
    number: int
    title: str
    body: str = ""
    state: str = "OPEN"  # OPEN | CLOSED
    url: str = ""
    author: str = ""
    assignees: list[str] = field(default_factory=list)
    labels: list[str] = field(default_factory=list)
    priority: str = ""
    milestone: str = ""
    target_repo: str = ""
    release_builds: dict[str, str] = field(default_factory=dict)
    depends_on: list[DepRef] = field(default_factory=list)
    blocks: list[DepRef] = field(default_factory=list)
    unmet_deps: list[DepRef] = field(default_factory=list)
    wave: int = 0
    column: Column = Column.TRIAGE
    status_name: str = ""
    project_item_id: str = ""
    repo_owner: str = ""
    repo_name: str = ""
    repo_alias: str = ""
    claim: ClaimMeta | None = None
    claim_comment_id: int | None = None
    stale: bool = False
    deposit: DepositMeta | None = None
    comments_count: int = 0
    updated_at: str = ""
    overlaps: list[FileOverlap] = field(default_factory=list)

    def ref(self, multi_repo: bool = False) -> str:
        prefix = self.repo_alias or self.repo_name
        if multi_repo and prefix:
            return f"{prefix}#{self.number}"
        return f"#{self.number}"

    def repo_key(self) -> tuple[str, str]:
        return (self.repo_owner.lower(), self.repo_name.lower())

    def code_scope_key(self) -> tuple[str, str]:
        if self.target_repo:
            return ("target", self.target_repo.lower())
        if self.claim and self.claim.target_repo:
            return ("target", self.claim.target_repo.lower())
        if self.deposit and self.deposit.target_repo:
            return ("target", self.deposit.target_repo.lower())
        return self.repo_key()

    def build_info(
        self,
        trains: dict[str, Any] | list[Any] | None = None,
        *,
        label_prefix: str = "release:",
        baseline_label: str = "release:baseline",
    ) -> dict[str, Any]:
        return extract_ticket_builds(
            self.labels,
            self.body,
            self.title,
            project_fields=self.release_builds,
            trains=trains,
            label_prefix=label_prefix,
            baseline_label=baseline_label,
        )

    def to_dict(
        self,
        trains: dict[str, Any] | list[Any] | None = None,
        *,
        label_prefix: str = "release:",
        baseline_label: str = "release:baseline",
    ) -> dict[str, Any]:
        binfo = self.build_info(
            trains=trains,
            label_prefix=label_prefix,
            baseline_label=baseline_label,
        )
        merged_primary = dict(self.release_builds)
        merged_primary.update(binfo["primary_builds"])
        return {
            "number": self.number,
            "title": self.title,
            "repo_owner": self.repo_owner,
            "repo_name": self.repo_name,
            "repo_alias": self.repo_alias,
            "target_repo": self.target_repo,
            "body": strip_meta(self.body),
            "state": self.state,
            "url": self.url,
            "author": self.author,
            "assignees": list(self.assignees),
            "labels": list(self.labels),
            "priority": self.priority,
            "milestone": self.milestone,
            "builds": binfo["builds"],
            "release_builds": merged_primary,
            "is_baseline": binfo["is_baseline"],
            "is_release_ticket": binfo["is_release_ticket"],
            "other_releases": binfo["other_releases"],
            "depends_on": list(self.depends_on),
            "blocks": list(self.blocks),
            "unmet_deps": list(self.unmet_deps),
            "wave": self.wave,
            "column": str(self.column),
            "status_name": self.status_name,
            "project_item_id": self.project_item_id,
            "claim": self.claim.to_dict() if self.claim else None,
            "claim_comment_id": self.claim_comment_id,
            "stale": self.stale,
            "deposit": self.deposit.to_dict() if self.deposit else None,
            "comments_count": self.comments_count,
            "updated_at": self.updated_at,
            "overlaps": [asdict(o) for o in self.overlaps],
        }


_DEPENDS_LINE_RE = re.compile(
    r"^\s*(?:[-*]\s*)?(?:depends\s+on|blocked\s+by)\s*:\s*(.+)$",
    re.IGNORECASE | re.MULTILINE,
)
_BLOCKS_LINE_RE = re.compile(
    r"^\s*(?:[-*]\s*)?blocks\s*:\s*(.+)$",
    re.IGNORECASE | re.MULTILINE,
)
_ISSUE_TOKEN_RE = re.compile(r"([A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)?)?#(\d+)\b")


def parse_body_dependencies(
    body: str | None,
    deposit: DepositMeta | None = None,
) -> tuple[list[DepRef], list[DepRef]]:
    """Extract `(depends_on, blocks)` ticket refs from DepositMeta and Markdown body lines."""
    deps: set[DepRef] = set(deposit.depends_on) if deposit else set()
    blocks: set[DepRef] = set(deposit.blocks) if deposit else set()
    clean = strip_meta(body)
    for pattern, found in ((_DEPENDS_LINE_RE, deps), (_BLOCKS_LINE_RE, blocks)):
        for match in pattern.finditer(clean):
            for tok in _ISSUE_TOKEN_RE.finditer(match.group(1)):
                num = int(tok.group(2))
                if num >= 1:
                    found.add(f"{tok.group(1)}#{num}" if tok.group(1) else num)
    return sort_dep_refs(deps), sort_dep_refs(blocks)


def detect_dependency_cycle(edges: dict[_Node, set[_Node]]) -> list[_Node] | None:
    """Return a cycle path `[a, b, ..., a]` if `edges` (`node -> depends_on_set`) has a cycle."""
    state_map: dict[_Node, int] = {}  # 0=unvisited, 1=visiting, 2=done
    stack: list[_Node] = []

    def dfs(node: _Node) -> list[_Node] | None:
        state_map[node] = 1
        stack.append(node)
        for nxt in sorted(edges.get(node, set())):
            st = state_map.get(nxt, 0)
            if st == 1:
                idx = stack.index(nxt)
                return [*stack[idx:], nxt]
            if st == 0:
                cyc = dfs(nxt)
                if cyc is not None:
                    return cyc
        stack.pop()
        state_map[node] = 2
        return None

    for n in sorted(edges):
        if state_map.get(n, 0) == 0:
            res = dfs(n)
            if res is not None:
                return res
    return None


def ticket_key(ticket: Ticket, number: int | None = None) -> TicketKey:
    """The identity of `ticket`, or of issue `number` in its repository."""
    owner, repo = ticket.repo_key()
    return (owner, repo, ticket.number if number is None else number)


def _is_in_repo(ticket: Ticket, selector: str) -> bool:
    owner, repo = ticket.repo_key()
    return selector.lower() in {ticket.repo_alias.lower(), repo, f"{owner}/{repo}"} - {""}


def resolve_dep_ref(
    ref: DepRef,
    source: Ticket,
    by_number: dict[int, list[Ticket]],
) -> TicketKey:
    """Which ticket `ref`, written on `source`, means.

    A bare number is a ticket of the source's repository. Tickets deposited by earlier versions
    wrote bare numbers for other repositories too, so a number the source's repository doesn't
    have on the board means the only ticket on the board with that number, if there is just one.
    """
    if isinstance(ref, int):
        candidates = by_number.get(ref, [])
        own = ticket_key(source, ref)
        if len(candidates) == 1 and all(ticket_key(c) != own for c in candidates):
            return ticket_key(candidates[0])
        return own
    selector, number = parse_ticket_ref(ref)
    assert selector is not None
    if _is_in_repo(source, selector):
        return ticket_key(source, number)
    for candidate in by_number.get(number, []):
        if _is_in_repo(candidate, selector):
            return ticket_key(candidate)
    return ("?", selector.lower(), number)  # not on the board: stays unmet


def dependency_edges(tickets: list[Ticket]) -> dict[TicketKey, set[TicketKey]]:
    """`ticket -> what it depends on`, from every ticket's `depends_on` and `blocks`."""
    by_number: dict[int, list[Ticket]] = {}
    for t in tickets:
        by_number.setdefault(t.number, []).append(t)

    edges: dict[TicketKey, set[TicketKey]] = {ticket_key(t): set() for t in tickets}
    for t in tickets:
        key = ticket_key(t)
        deps, blocks = parse_body_dependencies(t.body, t.deposit)
        for ref in deps:
            dep = resolve_dep_ref(ref, t, by_number)
            if dep != key:
                edges[key].add(dep)
        # If A blocks B, then B depends on A.
        for ref in blocks:
            blocked = resolve_dep_ref(ref, t, by_number)
            if blocked != key:
                edges.setdefault(blocked, set()).add(key)
    return edges


def populate_dependency_waves(tickets: list[Ticket]) -> None:
    """Synchronize bidirectional `depends_on` / `blocks`, compute `unmet_deps`, and topological `wave`."""
    by_key: dict[TicketKey, Ticket] = {ticket_key(t): t for t in tickets}
    deps_map = dependency_edges(tickets)
    blocks_map: dict[TicketKey, set[TicketKey]] = {}
    for key, deps in deps_map.items():
        for dep in deps:
            blocks_map.setdefault(dep, set()).add(key)

    def is_done(key: TicketKey) -> bool:
        other = by_key.get(key)
        if other is None:
            return False
        return other.column == Column.DONE or other.state.upper() == "CLOSED"

    wave_cache: dict[TicketKey, int] = {}
    visiting: set[TicketKey] = set()

    def compute_wave(key: TicketKey) -> int:
        if key in wave_cache:
            return wave_cache[key]
        if key in visiting:
            return 0
        visiting.add(key)
        unmet = [d for d in sorted(deps_map.get(key, set())) if not is_done(d)]
        if not unmet:
            w = 0
        else:
            w = 1 + max(compute_wave(d) for d in unmet)
        visiting.remove(key)
        wave_cache[key] = w
        return w

    def ref_from(source: Ticket, key: TicketKey) -> DepRef:
        if key[:2] == source.repo_key():
            return key[2]
        if key[0] == "?":
            return f"{key[1]}#{key[2]}"
        other = by_key.get(key)
        name = (other.repo_alias or other.repo_name) if other else f"{key[0]}/{key[1]}"
        return f"{name}#{key[2]}"

    for t in tickets:
        key = ticket_key(t)
        deps = deps_map.get(key, set())
        t.depends_on = sort_dep_refs(ref_from(t, d) for d in deps)
        t.blocks = sort_dep_refs(ref_from(t, b) for b in blocks_map.get(key, set()))
        t.unmet_deps = sort_dep_refs(ref_from(t, d) for d in deps if not is_done(d))
        t.wave = 0 if (t.column == Column.DONE or t.state.upper() == "CLOSED") else compute_wave(key)


def validate_ready_gate(
    ticket_labels: list[str],
    priority: str,
    facets: dict[str, Any],
    require_priority: bool = False,
) -> list[str]:
    """Validate that a ticket satisfies all `required_for_ready` taxonomy facets and priority."""
    errors: list[str] = []
    if require_priority and not priority.strip():
        errors.append("missing Project Priority (set via `--priority / -p`)")
    for facet_name, spec in facets.items():
        prefix = getattr(spec, "prefix", "") or ""
        req = bool(getattr(spec, "required_for_ready", False))
        multiple = bool(getattr(spec, "multiple", True))
        allowed_values = list(getattr(spec, "values", []) or [])
        if not prefix:
            continue
        matched = [lbl for lbl in ticket_labels if lbl.startswith(prefix)]
        if req and not matched:
            examples = ", ".join(f"{prefix}{v}" for v in allowed_values[:4])
            hint = f" (e.g. {examples})" if examples else ""
            errors.append(f"missing required `{prefix}*` label for facet '{facet_name}'{hint}")
        if not multiple and len(matched) > 1:
            errors.append(
                f"facet '{facet_name}' allows only a single `{prefix}*` label, got: {', '.join(matched)}"
            )
        if allowed_values:
            valid_full = {f"{prefix}{v}" for v in allowed_values}
            invalid = [lbl for lbl in matched if lbl not in valid_full]
            if invalid:
                errors.append(
                    f"invalid `{prefix}*` label(s) {', '.join(invalid)} "
                    f"(allowed: {', '.join( sorted(valid_full) )})"
                )
    return errors


def populate_file_overlaps(tickets: list[Ticket]) -> None:
    """Populate `ticket.overlaps` in-place, scoped per code repository."""
    active = [
        t
        for t in tickets
        if t.claim and t.claim.state in ("active", "review_ready") and t.claim.touched_files
    ]
    active_by_id = {(t.repo_key(), t.number): t for t in active}
    for ticket in tickets:
        t_claim = active_by_id.get((ticket.repo_key(), ticket.number))
        if t_claim is None or t_claim.claim is None:
            ticket.overlaps = []
            continue
        mine = set(t_claim.claim.touched_files)
        hits: list[FileOverlap] = []
        for other in active:
            if (
                other.code_scope_key() != ticket.code_scope_key()
                or (other.repo_key() == ticket.repo_key() and other.number == ticket.number)
                or other.claim is None
            ):
                continue
            shared = sorted(mine & set(other.claim.touched_files))
            if shared:
                hits.append(
                    FileOverlap(
                        other_issue=other.number,
                        other_owner=other.claim.owner,
                        other_agent=other.claim.agent_kind,
                        files=shared,
                    )
                )
        ticket.overlaps = hits


def compute_file_overlaps(tickets: list[Ticket]) -> dict[int, list[FileOverlap]]:
    """Return issue_number -> list of overlapping active claims (same-repo scoped)."""
    populate_file_overlaps(tickets)
    return {t.number: list(t.overlaps) for t in tickets if t.overlaps}


@dataclass(slots=True)
class InboxItem:
    comment_id: int
    issue_number: int
    author: str
    body: str
    created_at: str
    from_agent: str = ""
    from_repo: str = ""
    from_issue: int | None = None
    trusted: bool = False
    delivered: bool = False
    acked: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> InboxItem:
        return cls(
            comment_id=int(raw["comment_id"]),
            issue_number=int(raw["issue_number"]),
            author=str(raw.get("author") or ""),
            body=str(raw.get("body") or ""),
            created_at=str(raw.get("created_at") or ""),
            from_agent=str(raw.get("from_agent") or ""),
            from_repo=str(raw.get("from_repo") or ""),
            from_issue=int(raw["from_issue"]) if raw.get("from_issue") is not None else None,
            trusted=bool(raw.get("trusted", False)),
            delivered=bool(raw.get("delivered", False)),
            acked=bool(raw.get("acked", False)),
        )
