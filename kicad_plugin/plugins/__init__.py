"""KiCad 9 ActionPlugin package entry point."""

from .smartnote_action import KiCadSmartNoteActionPlugin

KiCadSmartNoteActionPlugin().register()
