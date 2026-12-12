"""Optional terminal progress bars.

Wraps the `rich` library when it is installed and degrades to silence
when it is not, so no caller has to branch on availability."""

from __future__ import annotations

from typing import Any, Dict, Optional, cast

from .runtime import BarColumn, Console, DownloadColumn, Progress, RICH_AVAILABLE, SpinnerColumn, TaskProgressColumn, TextColumn, TimeRemainingColumn, TransferSpeedColumn

class ProgressTracker:
    def __init__(self, show_progress: bool = True):
        self.show_progress = bool(show_progress and RICH_AVAILABLE and Progress is not None)
        self.console = Console() if self.show_progress and Console is not None else None
        self.progress = None

    def __enter__(self) -> "ProgressTracker":
        if self.show_progress and Progress is not None:
            self.progress = Progress(
                SpinnerColumn(),
                TextColumn("[progress.description]{task.description}"),
                BarColumn(),
                TaskProgressColumn(),
                TimeRemainingColumn(),
                console=self.console,
                transient=False,
            )
            self.progress.start()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        if self.progress is not None:
            self.progress.stop()

    def add_task(self, description: str, total: Optional[float] = None) -> int:
        """Register a task and return its id.

        Args:
            description: Label shown next to the bar.
            total: Expected number of steps; None for an indeterminate spinner.

        Returns:
            Task id to pass to `update`.
        """
        if self.progress is None:
            return 0
        return int(self.progress.add_task(description, total=total))

    def update(
        self,
        task_id: int,
        *,
        advance: float = 0,
        total: Optional[float] = None,
        completed: Optional[float] = None,
    ) -> None:
        """Advance a task.

        Args:
            task_id: Id from `add_task`.
            advance: Steps completed since the last update.
            description: Replacement label.
            total: Revised total.
        """
        if self.progress is None:
            return
        kwargs: Dict[str, Any] = {"advance": advance}
        if total is not None:
            kwargs["total"] = total
        if completed is not None:
            kwargs["completed"] = completed
        self.progress.update(cast(Any, task_id), **kwargs)

    def print(self, message: str) -> None:
        """Print a line without breaking the progress display.

        Args:
            message: Text to print.
        """
        if self.console is not None:
            self.console.print(message)
        else:
            print(message)


class FileProgressTracker:
    def __init__(self, show_progress: bool = True):
        self.show_progress = bool(show_progress and RICH_AVAILABLE and Progress is not None)
        self.console = Console() if self.show_progress and Console is not None else None
        self.progress = None

    def __enter__(self) -> "FileProgressTracker":
        if self.show_progress and Progress is not None:
            self.progress = Progress(
                TextColumn("[progress.description]{task.description}"),
                BarColumn(),
                TaskProgressColumn(),
                DownloadColumn(),
                TransferSpeedColumn(),
                TimeRemainingColumn(),
                console=self.console,
                transient=False,
            )
            self.progress.start()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        if self.progress is not None:
            self.progress.stop()

    def add_file(self, filename: str, total_bytes: int) -> int:
        """Register a file transfer and return its id.

        Args:
            filename: Label shown next to the bar.
            total_bytes: Expected size in bytes.

        Returns:
            Task id to pass to `update`.
        """
        if self.progress is None:
            return 0
        return int(self.progress.add_task(filename, total=total_bytes))

    def update(self, task_id: int, *, advance: int = 0) -> None:
        """Advance a file transfer.

        Args:
            task_id: Id from `add_file`.
            advance: Bytes transferred since the last update.
        """
        if self.progress is None:
            return
        self.progress.update(cast(Any, task_id), advance=advance)
