"""Contract check for the 3-minute demo video artifact and README link (WBS 6.4, #37).

The README promises a working link to the published demo video; this test keeps
the link, the MP4 container header and the accompanying validation note in sync
so a rename or broken file fails CI immediately.
"""

from __future__ import annotations

from pathlib import Path
from typing import Final

REPO_ROOT: Final = Path(__file__).resolve().parents[2]
README: Final = REPO_ROOT / "README.md"
VIDEO_REL: Final = "docs/demo/hotspot-guard-demo.mp4"
VIDEO_PATH: Final = REPO_ROOT / VIDEO_REL
VALIDATION_DOC: Final = REPO_ROOT / "docs" / "validation" / "demo-6-4.md"

# Keep the repository artifact compact enough for normal git clones.
MAX_VIDEO_BYTES: Final = 10 * 1024 * 1024


def test_readme_links_to_the_demo_video_and_validation_note() -> None:
    text = README.read_text(encoding="utf-8")
    assert VIDEO_REL in text
    assert "docs/validation/demo-6-4.md" in text


def test_demo_video_exists_is_valid_mp4_and_bounded_in_size() -> None:
    assert VIDEO_PATH.is_file(), f"missing demo video at {VIDEO_PATH}"
    size = VIDEO_PATH.stat().st_size
    assert 100_000 < size <= MAX_VIDEO_BYTES, f"unexpected demo video size: {size} bytes"
    header = VIDEO_PATH.read_bytes()[:16]
    # ISO Base Media File Format (MP4) always starts with a size + 'ftyp' box.
    assert header[4:8] == b"ftyp", f"invalid MP4 header: {header!r}"


def test_demo_validation_note_exists_and_references_the_video() -> None:
    assert VALIDATION_DOC.is_file()
    content = VALIDATION_DOC.read_text(encoding="utf-8")
    assert "hotspot-guard-demo.mp4" in content
    assert "F-001" in content
