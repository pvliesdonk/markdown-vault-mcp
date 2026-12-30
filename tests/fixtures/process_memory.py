"""The figures the envelope's ``PeakSampler`` reads, set by the test (#3168).

A test that allocates memory and compares the process before and after shares that
process with every test its worker ran before, and with the system's swapping.
"""

from __future__ import annotations

import threading

MIB = 1 << 20


class FakeProcessMemory:
    """Stands in for ``scripts.envelope.probes.parse_status``.

    Attributes:
        anon: The process's own memory from the next read on, in bytes.
        text: What the last read was given to parse.
    """

    SHARED = 3 * MIB
    FILES = 5 * MIB

    def __init__(self) -> None:
        """Start small, with no read counted."""
        self.anon = 10 * MIB
        self.text = ""
        self._reads = 0
        self._read = threading.Condition()

    def __call__(self, text: str) -> dict[str, int]:
        """Return the figures in place of those in *text*, and count the read."""
        self.text = text
        figures = {
            "RssAnon": self.anon,
            "RssShmem": self.SHARED,
            "VmRSS": self.anon + self.SHARED + self.FILES,
        }
        with self._read:
            self._reads += 1
            self._read.notify_all()
        return figures

    def wait_for_reads(self, count: int) -> None:
        """Return once *count* reads were made in all."""
        with self._read:
            assert self._read.wait_for(lambda: self._reads >= count, 10), "no reads"

    def spike(self, anon: int) -> None:
        """Hold *anon* bytes until another thread has read them, then let go."""
        before, self.anon = self.anon, anon
        # The first read may have begun before the figure was set.
        self.wait_for_reads(self._reads + 2)
        self.anon = before
