"""Explicit, identity-checked selection of caller-authorized Brain locations."""

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from ._errors import UrdynError
from ._workspace import Urdyn


class BrainRoutingError(UrdynError):
    """The requested binding or handle cannot be resolved without fallback."""


@dataclass(frozen=True, slots=True)
class BrainBinding:
    """An expected canonical Brain identity at a fixed local location."""

    brain_id: str
    path: Path

    def __post_init__(self) -> None:
        if not isinstance(self.brain_id, str) or not self.brain_id.strip():
            raise ValueError("brain_id must be a nonempty string")
        object.__setattr__(self, "path", Path(self.path).resolve())


class BrainRouter:
    """Resolve exact allowlist keys; never infer a Brain from query text.

    This is local routing, not multiuser access control. Validation is a
    point-in-time check; normal Urdyn lifecycle guards protect later operations.
    """

    def __init__(self, bindings: Mapping[str, BrainBinding]) -> None:
        if not isinstance(bindings, Mapping):
            raise ValueError("bindings must be a mapping")
        copied = dict(bindings)
        if any(not isinstance(key, str) or not key.strip()
               or not isinstance(value, BrainBinding)
               for key, value in copied.items()):
            raise ValueError("bindings require nonempty string keys and BrainBinding values")
        self._bindings = copied

    def brain_id(self, brain: str) -> str | None:
        """Canonical identity bound to an allowlist key, or None if unknown."""
        binding = self._bindings.get(brain) if isinstance(brain, str) else None
        return binding.brain_id if binding is not None else None

    def resolve(self, brain: str, *, handle: Urdyn | None = None) -> Urdyn:
        """Open the registered Brain or validate an explicitly supplied handle.

        Unknown keys, identity/path/profile mismatches and invalid storage fail
        explicitly. An accepted handle retains its configured semantic backend.
        """
        if not isinstance(brain, str) or brain not in self._bindings:
            raise BrainRoutingError("Brain identifier is not authorized")
        binding = self._bindings[brain]
        if handle is not None and (
            not isinstance(handle, Urdyn)
            or handle.urdyn_id != binding.brain_id
            or handle.path.resolve() != binding.path
        ):
            raise BrainRoutingError("Handle does not match the authorized Brain binding")
        try:
            opened = Urdyn.open(binding.path)
        except (UrdynError, OSError, ValueError) as exc:
            raise BrainRoutingError("Authorized Brain cannot be opened and verified") from exc
        if opened.urdyn_id != binding.brain_id:
            raise BrainRoutingError("Opened Brain identity does not match its binding")
        if handle is not None and handle.profile != opened.profile:
            raise BrainRoutingError("Handle profile does not match the opened Brain")
        return opened if handle is None else handle
