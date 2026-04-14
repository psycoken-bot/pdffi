from __future__ import annotations

from abc import ABC, abstractmethod

from PySide6.QtCore import QObject, Signal


class EditCommand(ABC):
    @abstractmethod
    def execute(self) -> None: ...

    @abstractmethod
    def undo(self) -> None: ...

    @abstractmethod
    def description(self) -> str: ...


class CompoundCommand(EditCommand):
    """Wraps multiple commands into a single undoable unit."""

    def __init__(self, commands: list[EditCommand], desc: str = ""):
        self._commands = commands
        self._desc = desc

    def execute(self) -> None:
        for cmd in self._commands:
            cmd.execute()

    def undo(self) -> None:
        for cmd in reversed(self._commands):
            cmd.undo()

    def description(self) -> str:
        return self._desc or "; ".join(c.description() for c in self._commands)


class EditHistory(QObject):
    """Manages undo/redo stacks and emits signals on state changes."""

    changed = Signal()  # emitted when undo/redo availability changes

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._undo_stack: list[EditCommand] = []
        self._redo_stack: list[EditCommand] = []

    def execute(self, cmd: EditCommand) -> None:
        cmd.execute()
        self._undo_stack.append(cmd)
        self._redo_stack.clear()
        self.changed.emit()

    def undo(self) -> None:
        if self._undo_stack:
            cmd = self._undo_stack.pop()
            cmd.undo()
            self._redo_stack.append(cmd)
            self.changed.emit()

    def redo(self) -> None:
        if self._redo_stack:
            cmd = self._redo_stack.pop()
            cmd.execute()
            self._undo_stack.append(cmd)
            self.changed.emit()

    @property
    def can_undo(self) -> bool:
        return len(self._undo_stack) > 0

    @property
    def can_redo(self) -> bool:
        return len(self._redo_stack) > 0

    @property
    def undo_description(self) -> str:
        if self._undo_stack:
            return self._undo_stack[-1].description()
        return ""

    @property
    def redo_description(self) -> str:
        if self._redo_stack:
            return self._redo_stack[-1].description()
        return ""

    def clear(self) -> None:
        self._undo_stack.clear()
        self._redo_stack.clear()
        self.changed.emit()
